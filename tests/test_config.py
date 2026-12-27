import json
import os
import tempfile
import unittest
from unittest import mock

from omen_cooling import config as config_mod
from omen_cooling.config import Config

# The config in use on 2026-12-26, without the two folder settings that stage 2 removed.
IN_USE = r"""{
  "policy": {"on_c": 75, "off_c": 65, "hard_c": 90, "min_on_s": 60, "min_off_s": 30, "failsafe_misses": 3},
  "sensors": ["cpu.cpu_package", "gpunvidia.gpu_core"],
  "interval_s": 5,
  "resend_s": 30,
  "curve": {"enabled": true, "points": [[55, 3000], [65, 3800], [75, 4800], [85, 6000]]}
}
"""

BAD = [  # (file content, a word the message must hold)
    ("[]", "object"), ("null", "object"), ('"text"', "object"), ("{ broken", ""),
    ('{"log_dir": "x"}', "log_dir"), ('{"lhm_dir": "x"}', "lhm_dir"), ('{"allow_untested_model": 1}', "allow_untested_model"),
    ('{"sensors": null}', "sensors"), ('{"sensors": "cpu.cpu_package"}', "sensors"), ('{"sensors": []}', "sensors"),
    ('{"sensors": ["gpunvidia.gpu_core"]}', "sensors"), ('{"sensors": ["cpu.cpu_package", ""]}', "sensors"),
    ('{"sensors": ["cpu.cpu_package", 5]}', "sensors"),
    ('{"policy": []}', "policy"), ('{"curve": null}', "curve"), ('{"policy": {"typo": 1}}', "typo"),
    ('{"policy": {"min_off_s": null}}', "min_off_s"), ('{"policy": {"min_on_s": "60"}}', "min_on_s"),
    ('{"policy": {"min_off_s": NaN}}', "min_off_s"), ('{"policy": {"min_off_s": 1e9}}', "min_off_s"),
    ('{"policy": {"failsafe_misses": 1000000}}', "failsafe_misses"),
    ('{"policy": {"failsafe_misses": NaN}}', "failsafe_misses"),
    ('{"policy": {"failsafe_misses": 2.5}}', "failsafe_misses"),
    ('{"policy": {"failsafe_misses": true}}', "failsafe_misses"),
    ('{"policy": {"on_c": "80"}}', "on_c"), ('{"policy": {"off_c": 0}}', "off_c"),
    ('{"policy": {"off_c": -5}}', "off_c"), ('{"policy": {"hard_c": 96}}', "hard_c"),
    ('{"policy": {"hard_c": Infinity}}', "hard_c"), ('{"policy": {"on_c": 99}}', "on_c"),
    ('{"keep_days": "60"}', "keep_days"), ('{"keep_days": 1000000}', "keep_days"), ('{"keep_days": -1}', "keep_days"),
    ('{"tray": "false"}', "tray"), ('{"tray": 0}', "tray"),
    ('{"interval_s": 15}', "interval_s"), ('{"interval_s": "5"}', "interval_s"), ('{"interval_s": true}', "interval_s"),
    ('{"resend_s": NaN}', "resend_s"), ('{"curve": {"enabled": true, "points": [[50, 1e999], [80, 6000]]}}', "curve"),
]


class LoadTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = folder.name
        self.path = os.path.join(self.dir, "config.json")

    def write(self, text, encoding="utf-8"):
        with open(self.path, "w", encoding=encoding) as f:
            f.write(text)

    def test_the_config_in_use_loads(self):
        self.write(IN_USE)
        cfg = config_mod.load(self.path)
        self.assertEqual((cfg.policy.on_c, cfg.policy.hard_c, cfg.interval_s, cfg.keep_days, cfg.tray),
                         (75, 90, 5, 60, True))
        self.assertTrue(cfg.curve.enabled)
        self.assertFalse(cfg.allow_untested_model)

    def test_the_example_loads(self):
        config_mod.load(os.path.join(os.path.dirname(__file__), "..", "config.example.json"))

    def test_bad_values_are_refused_and_named(self):
        for text, word in BAD:
            with self.subTest(text):
                self.write(text)
                with self.assertRaises(ValueError) as caught:
                    config_mod.load(self.path)
                self.assertIn(word, str(caught.exception))

    def test_a_bom_is_accepted_also_when_saving(self):
        self.write(IN_USE, "utf-8-sig")
        self.assertEqual(config_mod.load(self.path).policy.on_c, 75)
        self.assertEqual(config_mod.update(self.path, interval_s=7).interval_s, 7)

    def test_without_a_path_the_users_own_file_is_read_if_there_is_one(self):
        with mock.patch.object(config_mod.paths, "config_path", return_value=self.path):
            self.assertEqual(config_mod.load(), Config())
            self.write('{"interval_s": 6}')
            self.assertEqual(config_mod.load().interval_s, 6)

    def test_update_creates_the_folder(self):
        path = os.path.join(self.dir, "new", "folder", "config.json")
        config_mod.update(path, interval_s=6)
        self.assertEqual(config_mod.load(path).interval_s, 6)

    def test_update_keeps_a_broken_file_aside(self):
        for text in ("{ broken", "[]"):
            self.write(text)
            self.assertEqual(config_mod.update(self.path, interval_s=6).interval_s, 6)
            with open(self.path + ".bak") as f:
                self.assertEqual(f.read(), text)
        self.write("{ broken")
        self.assertRaises(ValueError, config_mod.update, self.path, interval_s=99)
        with open(self.path) as f:
            self.assertEqual(f.read(), "{ broken")   # a refused value changes nothing

    def test_a_failed_update_leaves_the_old_file_and_no_temporary_one(self):
        self.write('{"interval_s": 6}')
        for name in ("replace", "fsync"):
            with mock.patch.object(config_mod.os, name, side_effect=OSError(28, "No space left")):
                self.assertRaises(OSError, config_mod.update, self.path, interval_s=7)
            self.assertEqual(os.listdir(self.dir), ["config.json"])
            self.assertEqual(config_mod.load(self.path).interval_s, 6)
        self.write('{"policy": 5}')
        self.assertRaises(ValueError, config_mod.update, self.path, policy={"on_c": 80})

    def test_reload_of_a_list_raises_once_and_recovers(self):
        self.write("{}")
        reload = config_mod.make_reloader(self.path)
        self.write("[]")
        with self.assertRaises(ValueError):
            reload()
        self.assertIsNone(reload())
        self.write('{"interval_s": 6}')
        self.assertEqual(reload().interval_s, 6)

    def test_a_file_locked_while_it_is_read_is_tried_again(self):
        self.write("{}")
        reload = config_mod.make_reloader(self.path)
        self.write('{"interval_s": 6}')
        with mock.patch.object(config_mod, "load", side_effect=PermissionError("locked")):
            self.assertRaises(PermissionError, reload)
        self.assertEqual(reload().interval_s, 6)
        self.assertIsNone(reload())

    def test_a_huge_file_is_refused(self):
        self.write('{"interval_s": 6}' + " " * (64 * 1024))
        with self.assertRaisesRegex(ValueError, "larger than 64 KB"):
            config_mod.load(self.path)
        self.write('{"interval_s": 6}' + " " * (64 * 1024 - 17))
        self.assertEqual(config_mod.load(self.path).interval_s, 6)

    def test_deep_nesting_is_a_value_error(self):
        self.write("[" * 60000)
        self.assertRaises(ValueError, config_mod.load, self.path)


if __name__ == "__main__":
    unittest.main()
