import json
import os
import tempfile
import unittest

from omen_cooling import config as config_mod, ui_model as model
from omen_cooling.messages import plain

POINTS = [[55, 3000], [65, 3800], [75, 4800], [85, 6000]]


class LiveTest(unittest.TestCase):
    def read(self, content, now=1000.0):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "live.json")
            if content is not None:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(content)
            return model.read_live(path, now)

    def test_missing_broken_stale_and_fresh(self):
        self.assertEqual(self.read(None)[0], "missing")
        for text in ("{ half", "[]", "{}", '{"time": "x"}', "[" * 100000):
            self.assertEqual(self.read(text)[0], "broken", text[:20])
        self.assertEqual(self.read('{"time": 900}')[0], "stale")
        self.assertEqual(self.read('{"time": 990}')[0], "ok")

    def test_wrong_types_are_dropped(self):
        kind, data = self.read(json.dumps({"time": 999, "temp": "hot", "fans": [4300, None, "x"], "state": 3,
                                           "temps": {"cpu.cpu_package": None}, "settings": []}))
        self.assertEqual((kind, data["temp"], data["fans"], data["state"], data["settings"]),
                         ("ok", None, [4300], "", None))
        self.assertEqual(model.headline(kind, data)[:2], ("-- °C", "4300 RPM"))

    def test_header_says_who_controls(self):
        data = {"time": 999.0, "temp": 93.0, "fans": [], "state": "max", "mode": "auto", "target": None, "blocked": ""}
        self.assertEqual(model.headline("ok", data)[2:], ("Forced by you: BIOS", "full speed: too hot"))
        data.update(mode="policy", state="curve", target=4300.0)
        self.assertEqual(model.headline("ok", data)[2:], ("Fan curve", "target 4300 RPM"))
        data.update(blocked="board")
        self.assertEqual(model.headline("ok", data)[2], "BIOS controls the fans")
        self.assertEqual(model.headline("missing", {})[2], "Not running")

    def test_plain_words(self):
        self.assertEqual(plain("set: WMI error 5; other"), "The BIOS did not accept a fan command. It is sent again.")
        self.assertEqual(plain("sensor missing: cpu.cpu_package"), "No CPU temperature. Full speed follows.")
        self.assertEqual(plain("something new"), "something new")


class DraftTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "config.json")
        self.draft = model.Draft(config_mod.Config())

    def test_errors_are_per_field_and_nothing_is_dirty_at_first(self):
        self.assertEqual((self.draft.errors(), self.draft.dirty), ({}, False))
        self.draft.fields.update(on_c="abc", interval_s="99", off_c="1e999")
        self.draft.sensors = []
        self.assertEqual(sorted(self.draft.errors()), ["interval_s", "off_c", "on_c", "sensors"])
        self.assertTrue(self.draft.dirty)

    def test_save_writes_everything_and_cleans(self):
        self.draft.fields["on_c"] = "80"
        self.draft.enabled, self.draft.points = True, [list(p) for p in POINTS]
        saved = self.draft.save(self.path)
        self.assertFalse(self.draft.dirty)
        loaded = config_mod.load(self.path)
        self.assertEqual((loaded.policy.on_c, loaded.curve.enabled), (80, True))
        self.assertEqual(model.as_settings(saved), model.as_settings(loaded))

    def test_saved_message_waits_for_the_program(self):
        wanted = model.as_settings(config_mod.Config())
        old = {"settings": {}, "time": 101.0}
        self.assertNotIn("applied it at", model.saved_message(wanted, 100.0, "ok", old, None)[0])
        before = {"settings": wanted, "time": 99.0}
        self.assertIsNone(model.saved_message(wanted, 100.0, "ok", before, None)[1])
        text, at = model.saved_message(wanted, 100.0, "ok", {"settings": wanted, "time": 101.0}, None)
        self.assertEqual((at, "applied it at" in text), (101.0, True))
        self.assertIn("not running", model.saved_message(wanted, 100.0, "missing", {}, None)[0])


class FixesTest(unittest.TestCase):
    def test_salvage_keeps_what_is_valid_together(self):
        good, bad = model.salvage(json.dumps({"policy": {"on_c": 50, "off_c": 40, "min_on_s": -1, "typo": 1},
                                              "curve": [], "interval_s": 99, "keep_days": 7}).encode())
        self.assertEqual(good, {"policy": {"on_c": 50, "off_c": 40}, "keep_days": 7})
        self.assertEqual(sorted(bad), ["curve", "interval_s", "policy.min_on_s", "policy.typo"])
        self.assertEqual(model.salvage(b"{ broken"), ({}, []))

    def test_an_older_program_is_not_said_to_ignore_the_save(self):
        text, _ = model.saved_message({}, 0.0, "ok", {"settings": None, "time": 1.0}, None)
        self.assertIn("does not confirm", text)

    def test_texts_that_depend_on_the_case(self):
        self.assertNotIn("Full speed", plain("read: no answer", blocked=True))
        self.assertIn("cannot be opened", plain("settings not applied: [Errno 13] Permission denied"))
        self.assertIn("is gone", plain("config file is gone: the last settings are kept"))
        self.assertIn("mistake", plain("config broken, last settings kept: on_c"))

    def test_impossible_numbers_in_the_live_file(self):
        read = LiveTest().read
        for stamp in ("1" + "0" * 400, "1e300", "-1e300"):
            self.assertEqual(read('{"time": %s}' % stamp)[0], "broken", stamp[:10])
        kind, data = read('{"time": 999, "temp": 1%s, "fans": [1%s]}' % ("0" * 400, "0" * 400))
        self.assertEqual((kind, data["temp"], data["fans"]), ("ok", None, []))


class CurveEditTest(unittest.TestCase):
    def test_a_moved_point_stays_between_neighbours_and_above_the_floor(self):
        self.assertEqual(model.move_point(POINTS, 1, 90, 9000)[1], [74, 4800])
        low = model.move_point(POINTS, 3, 85, 1000)
        self.assertEqual(low[3], [85, 4800])  # not below the point before it
        config_mod.CurveConfig(True, tuple(map(tuple, low)))

    def test_add_and_remove_say_why_not(self):
        points, i, why = model.add_point(POINTS, after=0)
        self.assertEqual((i, why, len(points)), (1, "", 5))
        self.assertIn("already a point", model.add_point(POINTS, 65, 4000)[2])
        self.assertIn("needed", model.remove_point(POINTS[2:], 0)[1])

    def test_sensors_keep_a_cpu_choice(self):
        shown, more = model.sensor_lists([], {"cpu.core_1": 1, "gpunvidia.gpu_core": 2})
        self.assertTrue(any(s.startswith("cpu.") for s in shown))
        self.assertNotIn(shown[0], more)


if __name__ == "__main__":
    unittest.main()
