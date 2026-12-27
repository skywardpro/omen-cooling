import csv
import datetime as dt
import os
import tempfile
import unittest

from omen_cooling.backends.base import Backend, BackendError
from omen_cooling import config as config_mod
from omen_cooling.config import Config
from omen_cooling.state import AUTO, MAX, Control, Status
from omen_cooling.controller import CsvLog, control_temperature, run
from omen_cooling.curve import CurveConfig
from omen_cooling.policy import PolicyConfig


class FakeBackend(Backend):
    """Temperatures come from a script indexed by loop iteration; records every fan command."""

    def __init__(self, script, fail_set=False):
        self.script, self.i, self.sent, self.fail_set = script, 0, [], fail_set

    def read_temps(self):
        value = self.script[min(self.i, len(self.script) - 1)]
        if value == "error":
            raise BackendError("sensor read failed")
        return {} if value is None else {"cpu.cpu_package": value, "gpunvidia.gpu_core": value - 10}

    def set_fan_max(self, on):
        if self.fail_set:
            raise BackendError("bios refused")
        self.sent.append(on)


class FakeStop:
    """Event stand-in: wait() advances the fake clock and ends the run after `ticks` iterations."""

    def __init__(self, backend, clock, ticks):
        self.backend, self.clock, self.ticks, self.n = backend, clock, ticks, 0

    def is_set(self):
        return self.n >= self.ticks

    def wait(self, seconds):
        self.n += 1
        self.backend.i += 1
        self.clock[0] += seconds


CFG = Config(policy=PolicyConfig(on_c=85, off_c=75, hard_c=92, min_on_s=10, min_off_s=0, failsafe_misses=2),
             interval_s=5, resend_s=20)


def drive(script, ticks, fail_set=False, log=None, **kw):
    backend = FakeBackend(script, fail_set)
    clock = [0.0]
    stop = FakeStop(backend, clock, ticks)
    messages = []
    run(backend, kw.pop("config", CFG), stop, clock=lambda: clock[0], log=log, say=messages.append,
        wall=lambda: dt.datetime(2026, 1, 1, 12, 0, 0) + dt.timedelta(seconds=clock[0]), **kw)
    return backend, messages


class ControllerTest(unittest.TestCase):
    def test_control_temperature_is_max_of_present_sensors(self):
        self.assertEqual(control_temperature({"a": 50, "b": 70}, ["a", "b", "c"]), 70)
        self.assertIsNone(control_temperature({"x": 50}, ["a"]))

    def test_heat_up_and_cool_down(self):
        backend, _ = drive([60, 90, 90, 90, 70, 70, 70, 70], ticks=8)
        # AUTO sent at start, MAX when hot (resent while in MAX), AUTO when cool, AUTO again on exit
        self.assertEqual(backend.sent[0], False)
        self.assertIn(True, backend.sent)
        self.assertEqual(backend.sent[-2:], [False, False])
        self.assertEqual(backend.sent.index(True) > 0, True)

    def test_resends_max_while_hot(self):
        backend, _ = drive([90] * 12, ticks=12)  # 60 s at 5 s steps, resend_s = 20
        self.assertGreaterEqual(backend.sent.count(True), 3)

    def test_sensor_error_triggers_failsafe(self):
        backend, messages = drive(["error"] * 4, ticks=4)
        self.assertIn(True, backend.sent)
        self.assertTrue(any("failsafe" in m for m in messages))

    def test_exit_hands_fans_back(self):
        backend, messages = drive([90, 90], ticks=2)
        self.assertIs(backend.sent[-1], False)
        self.assertIn("fan AUTO (exit)", messages)

    def test_bios_failure_does_not_crash_the_loop(self):
        status, errors = Status(), []
        backend, messages = drive([95] * 6, ticks=6, fail_set=True, status=status,
                                  on_sample=lambda s: errors.append(s.error))
        self.assertEqual(backend.i, 6, "every sample ran")
        self.assertEqual(errors, ["set: bios refused"] * 6)
        self.assertEqual(status.applied, "")
        self.assertEqual(messages.count("set: bios refused"), 1, "printed, but not with every sample")
        self.assertIn("could not hand the fans back to the BIOS on exit: bios refused", messages)

    def test_restore_auto_defaults_to_max_off(self):
        backend = FakeBackend([60])
        backend.restore_auto()
        self.assertEqual(backend.sent, [False])

    def test_csv_log_rows_and_restart_keeps_header(self):
        with tempfile.TemporaryDirectory() as d:
            drive([60, 90, 90], ticks=3, log=CsvLog(d))
            drive([60], ticks=1, log=CsvLog(d))  # a second process the same day appends to the same file
            path = os.path.join(d, "omen-2026-01-01.csv")
            with open(path, newline="", encoding="utf-8") as f:
                rows = list(csv.reader(f))
            self.assertEqual(rows[0][:5], ["time", "control_c", "state", "applied", "error"])
            self.assertEqual(len(rows), 1 + 3 + 1)
            self.assertEqual({len(r) for r in rows}, {len(rows[0])})
            self.assertEqual(rows[2][2], "max")

    def test_status_is_published(self):
        status = Status()
        drive([60, 60], ticks=2, status=status)
        self.assertEqual((status.temp, status.state, status.applied, status.error), (60 - 0, "auto", "auto", ""))

    def test_forced_max_overrides_a_cool_temperature(self):
        control = Control(); control.set(MAX)
        backend, _ = drive([50] * 3, ticks=3, control=control)
        self.assertIn(True, backend.sent)

    def test_forced_auto_holds_fans_down_until_a_safety_limit(self):
        control = Control(); control.set(AUTO)
        backend, _ = drive([88, 88, 88], ticks=3, control=control)   # above on_c, below hard_c
        self.assertNotIn(True, backend.sent[:-1])
        backend, _ = drive([95, 95], ticks=2, control=control)       # hard limit wins over the override
        self.assertIn(True, backend.sent)

    def test_override_ending_hands_back_to_policy_without_a_flap(self):
        control = Control(); control.set(MAX)
        backend = FakeBackend([50] * 6)
        clock = [0.0]

        class Stop(FakeStop):
            def wait(self_inner, seconds):
                super().wait(seconds)
                if self_inner.n == 2:
                    control.set("policy")

        run(backend, CFG, Stop(backend, clock, 6), clock=lambda: clock[0], say=lambda m: None, control=control)
        # forced MAX for 2 samples, then the policy (50 degrees, min_on_s = 10) releases it: True then False
        self.assertEqual(backend.sent[:1], [True])
        self.assertIn(False, backend.sent[1:])

    def test_settings_reload_applies_without_restart(self):
        new = Config(policy=PolicyConfig(on_c=60, off_c=50, hard_c=92, min_on_s=10, min_off_s=0, failsafe_misses=2),
                     interval_s=5, resend_s=20)
        calls = []

        def reload():
            calls.append(1)
            return new if len(calls) == 2 else None

        backend, messages = drive([65] * 4, ticks=4, reload=reload)   # 65 is below the old on_c (85), above the new one (60)
        self.assertIn(True, backend.sent)
        self.assertIn("settings reloaded", messages)

    def test_csv_log_rotates_when_a_new_sensor_appears(self):
        with tempfile.TemporaryDirectory() as d:
            log, t = CsvLog(d), dt.datetime(2026, 1, 1, 12, 0, 0)
            log.write(t, {"a": 1.0}, {"state": "auto"})
            log.write(t, {"a": 2.0, "b": 3.0}, {"state": "auto"})   # b is new: continue in file -2
            log.write(t, {"a": 4.0}, {"state": "auto"})             # a subset still fits file -2
            names = sorted(os.listdir(d))
            self.assertEqual(names, ["omen-2026-01-01-2.csv", "omen-2026-01-01.csv"])
            with open(os.path.join(d, names[0]), newline="", encoding="utf-8") as f:
                rows = list(csv.reader(f))
            self.assertEqual(rows[0], ["time", "state", "a", "b"])
            self.assertEqual([r[-1] for r in rows[1:]], ["3.0", ""])
            log2 = CsvLog(d)                                         # a restart with the wider set reuses file -2
            log2.write(t, {"a": 5.0, "b": 6.0}, {"state": "max"})
            with open(os.path.join(d, names[0]), newline="", encoding="utf-8") as f:
                self.assertEqual(len(list(csv.reader(f))), 4)

    def test_csv_log_keeps_the_newest_days_that_have_logs(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("2025-10-01", "2025-10-01-2", "2025-12-30"):
                open(os.path.join(d, "omen-%s.csv" % name), "w").close()
            CsvLog(d, keep_days=2).write(dt.datetime(2026, 1, 1), {"a": 1.0}, {"state": "auto"})
            self.assertEqual(sorted(os.listdir(d)), ["omen-2025-12-30.csv", "omen-2026-01-01.csv"])

    def test_a_clock_jump_deletes_nothing_extra(self):
        with tempfile.TemporaryDirectory() as d:
            for day in ("2025-12-01", "2025-12-02"):
                open(os.path.join(d, "omen-%s.csv" % day), "w").close()
            CsvLog(d, keep_days=60).write(dt.datetime(2030, 1, 1), {"a": 1.0}, {"state": "auto"})
            self.assertEqual(len(os.listdir(d)), 3)
            CsvLog(d, keep_days=2).write(dt.datetime(1999, 1, 1), {"a": 1.0}, {"state": "auto"})
            self.assertIn("omen-1999-01-01.csv", os.listdir(d), "the file just written stays")

    def test_half_written_row_then_restart_loses_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            t, path = dt.datetime(2026, 1, 1, 12, 0, 0), os.path.join(d, "omen-2026-01-01.csv")
            CsvLog(d).write(t, {"a": 1.0}, {"state": "auto"})
            with open(path, "ab") as f:
                f.write(b"2026-01-01 12:0\xff")  # power cut: half a row, not even valid text
            CsvLog(d).write(t, {"a": 2.0}, {"state": "max"})
            with open(path, newline="", encoding="utf-8", errors="replace") as f:
                rows = list(csv.reader(f))
            self.assertEqual([r[-1] for r in (rows[1], rows[3])], ["1.0", "2.0"])
            self.assertEqual(len(rows), 4)

    def test_empty_file_gets_a_header_and_damaged_one_is_left_alone(self):
        with tempfile.TemporaryDirectory() as d:
            t, path = dt.datetime(2026, 1, 1), os.path.join(d, "omen-2026-01-01.csv")
            open(path, "w").close()
            CsvLog(d).write(t, {"a": 1.0}, {"state": "auto"})
            with open(path, newline="", encoding="utf-8") as f:
                self.assertEqual(next(csv.reader(f)), ["time", "state", "a"])
            with open(path, "wb") as f:
                f.write(b"\xff\xfe\x00garbage\r\n")
            CsvLog(d).write(t, {"a": 1.0}, {"state": "auto"})
            self.assertIn("omen-2026-01-01-2.csv", os.listdir(d))

    def test_log_that_cannot_be_written_does_not_stop_full_speed(self):
        class Full:
            calls = 0

            def write(self, *args):
                self.calls += 1
                raise OSError(28, "No space left on device")

        log, status, seen = Full(), Status(), []

        def live(s):
            seen.append(s.warning)
            raise PermissionError("locked")

        backend, messages = drive([60, 60, 95, 95], ticks=4, log=log, status=status, on_sample=live)
        self.assertIn(True, backend.sent)
        self.assertEqual(log.calls, 4)
        self.assertEqual(len([m for m in messages if m.startswith("log: ")]), 1, "printed once")
        self.assertEqual(len([m for m in messages if m.startswith("live: ")]), 1)
        self.assertIn("No space left", status.warning)
        self.assertEqual(status.error, "")

    def test_long_error_texts_are_cut(self):
        class Long(FakeBackend):
            def read_temps(self):
                raise BackendError("x" * 5000)

        with tempfile.TemporaryDirectory() as d:
            backend, status, messages = Long([60], fail_set=True), Status(), []
            clock = [0.0]
            run(backend, CFG, FakeStop(backend, clock, 3), clock=lambda: clock[0], say=messages.append, status=status,
                log=CsvLog(d), wall=lambda: dt.datetime(2026, 1, 1), config_warning="y" * 5000)
            self.assertLessEqual(max(map(len, [status.error, status.warning] + messages)), 300)
            self.assertLess(os.path.getsize(os.path.join(d, os.listdir(d)[0])), 3000)

    def test_a_header_cut_by_a_full_disk_is_written_again_in_the_same_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "omen-2026-01-01.csv")
            log = CsvLog(d)
            for _ in range(3):
                with open(path, "wb") as f:
                    f.write(b"time,sta")
                log.write(dt.datetime(2026, 1, 1), {"a": 1.0}, {"state": "auto"})
            self.assertEqual(os.listdir(d), ["omen-2026-01-01.csv"])
            with open(path, newline="", encoding="utf-8") as f:
                self.assertEqual([r[-1] for r in csv.reader(f)], ["a", "1.0"])

    def test_log_recovers_after_a_failed_write(self):
        with tempfile.TemporaryDirectory() as d:
            sub = os.path.join(d, "logs")
            with open(sub, "w"):
                pass  # a file where the folder should be
            log, t = CsvLog(sub), dt.datetime(2026, 1, 1)
            with self.assertRaises(OSError):
                log.write(t, {"a": 1.0}, {"state": "auto"})
            os.remove(sub)
            log.write(t, {"a": 1.0}, {"state": "auto"})
            self.assertEqual(os.listdir(sub), ["omen-2026-01-01.csv"])

    def test_pass_duration_and_warning_are_logged(self):
        with tempfile.TemporaryDirectory() as d:
            run_cfg = Config(policy=CFG.policy, interval_s=5, resend_s=20,
                             sensors=["cpu.cpu_package", "gpu.absent"])
            drive([60], ticks=1, log=CsvLog(d), config=run_cfg)
            with open(os.path.join(d, "omen-2026-01-01.csv"), newline="", encoding="utf-8") as f:
                row = next(csv.DictReader(f))
            self.assertEqual(row["loop.pass_s"], "0.0")
            self.assertEqual(row["error"], "sensor missing: gpu.absent")


class Temps(FakeBackend):
    """The script holds whole sensor dictionaries."""

    supports_speed = True

    def read_temps(self):
        return dict(self.script[min(self.i, len(self.script) - 1)])

    def set_fan_rpm(self, rpm):
        self.sent.append(rpm)


CPU, GPU = "cpu.cpu_package", "gpunvidia.gpu_core"


def watch(script, config=CFG, backend=None, ticks=None):
    backend = backend or Temps(script)
    clock, seen, messages = [0.0], [], []
    run(backend, config, FakeStop(backend, clock, ticks or len(script)), clock=lambda: clock[0], say=messages.append,
        on_sample=lambda s: seen.append((s.state, s.error, s.warning, list(s.fans))))
    return backend, seen, messages


class SensorTest(unittest.TestCase):
    CURVE = Config(policy=CFG.policy, curve=CurveConfig(True), interval_s=5, resend_s=20)

    def test_cpu_under_an_unknown_name_is_full_speed(self):
        for config in (CFG, self.CURVE):
            _, seen, messages = watch([{"cpu.tctl": 97.0, GPU: 45.0}] * 4, config)
            self.assertEqual(seen[-1][:2], ("max", "sensor missing: %s" % CPU))
            self.assertEqual(len([m for m in messages if m.startswith("missing sensors")]), 1)
            self.assertIn("available: cpu.tctl, %s" % GPU, messages[0])

    def test_cpu_lost_while_hot_is_full_speed(self):
        for config in (CFG, self.CURVE):
            _, seen, _ = watch([{CPU: 88.0, GPU: 57.0}] + [{GPU: 57.0}] * 4, config)
            self.assertEqual(seen[-1][0], "max")

    def test_a_missing_gpu_only_warns(self):
        _, seen, _ = watch([{CPU: 60.0}] * 4)
        self.assertEqual(seen[-1][:3], ("auto", "", "sensor missing: %s" % GPU))

    def test_impossible_values_are_not_temperatures(self):
        for value in (0.0, -60.0, 121.0, float("nan"), float("inf")):
            self.assertIsNone(control_temperature({CPU: value, GPU: 45.0}, [CPU, GPU]), value)
            self.assertEqual(control_temperature({CPU: 50.0, GPU: value}, [CPU, GPU]), 50.0)
        self.assertEqual(control_temperature({CPU: 1.0}, [CPU]), 1.0)
        self.assertEqual(control_temperature({CPU: 120.0}, [CPU]), 120.0)


class FanCommandTest(unittest.TestCase):
    def test_failed_speeds_give_two_steps(self):
        class NoSpeed(Temps):
            asked = 0

            def set_fan_rpm(self, rpm):
                self.asked += 1
                raise BackendError("no answer")

        config = SensorTest.CURVE
        backend, seen, _ = watch(None, config, NoSpeed([{CPU: 70.0, GPU: 45.0}]), ticks=8)
        self.assertEqual((backend.asked, seen[-1][0]), (3, "auto"))
        self.assertIn("two steps are used", seen[-1][2])   # stays visible

    def test_new_settings_end_the_two_steps_warning(self):
        class NoSpeed(Temps):
            def set_fan_rpm(self, rpm):
                raise BackendError("no answer")

        backend, clock, seen = NoSpeed([{CPU: 70.0, GPU: 45.0}]), [0.0], []
        run(backend, SensorTest.CURVE, FakeStop(backend, clock, 6), clock=lambda: clock[0], say=lambda m: None,
            on_sample=lambda s: seen.append(s.warning), reload=lambda: SensorTest.CURVE if backend.i == 5 else None)
        self.assertIn("two steps are used", seen[4])
        self.assertEqual(seen[5], "")

    def test_only_failures_in_a_row_end_the_curve(self):
        class Shaky(Temps):
            asked = 0

            def set_fan_rpm(self, rpm):
                self.asked += 1
                if self.asked != 3:
                    raise BackendError("no answer")

        # fails twice, works at 10 s, is repeated at 30 s and fails twice more
        backend, seen, _ = watch(None, SensorTest.CURVE, Shaky([{CPU: 70.0, GPU: 45.0}]), ticks=8)
        self.assertEqual((backend.asked, seen[-1][0]), (5, "curve"))

    def test_when_nothing_gets_through_the_curve_is_kept(self):
        class Dead(Temps):
            asked = 0

            def set_fan_rpm(self, rpm):
                self.asked += 1
                raise BackendError("no answer")

            def set_fan_max(self, on):
                raise BackendError("no answer")

        backend, seen, _ = watch(None, SensorTest.CURVE, Dead([{CPU: 70.0, GPU: 45.0}]), ticks=8)
        self.assertEqual((backend.asked, seen[-1][0]), (8, "curve"))

    def test_fan_speeds_are_read_without_sensors_but_not_after_a_failed_command(self):
        class Fans(FakeBackend):
            def read_fan_rpm(self):
                return [3000, 3100]

        _, seen, _ = watch(None, backend=Fans(["error"]), ticks=1)
        self.assertEqual(seen[0][3], [3000, 3100])
        _, seen, _ = watch(None, backend=Fans([60], fail_set=True), ticks=2)
        self.assertEqual([s[3] for s in seen], [[], []])

    def test_failed_fan_speed_read_is_a_warning(self):
        class Mute(FakeBackend):
            def read_fan_rpm(self):
                raise BackendError("no answer")

        _, seen, _ = watch(None, backend=Mute([60] * 2), ticks=2)
        self.assertEqual(seen[-1], ("auto", "", "fan speed: no answer", []))

    def test_config_warning_lasts_until_a_good_file(self):
        changes = [None, ValueError("boom"), None, CFG]

        def reload():
            change = changes.pop(0)
            if isinstance(change, Exception):
                raise change
            return change

        seen = []
        backend = FakeBackend([60] * 4)
        clock = [0.0]
        run(backend, CFG, FakeStop(backend, clock, 4), clock=lambda: clock[0], say=lambda m: None, reload=reload,
            on_sample=lambda s: seen.append(s.warning), config_warning="config broken")
        self.assertEqual(seen, ["config broken", "settings not applied: boom", "settings not applied: boom", ""])


class ConfigTest(unittest.TestCase):
    def test_update_keeps_other_keys_and_validates(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "c.json")
            with open(path, "w", encoding="utf-8") as f:
                f.write('{"policy": {"on_c": 80, "off_c": 70}, "keep_days": 7, "tray": false}')
            cfg = config_mod.update(path, policy={"on_c": 82}, interval_s=10)
            self.assertEqual((cfg.policy.on_c, cfg.policy.off_c, cfg.interval_s, cfg.tray), (82, 70, 10, False))
            with open(path, encoding="utf-8") as f:
                self.assertIn('"keep_days": 7', f.read())   # other keys stay as written
            with self.assertRaises(ValueError):
                config_mod.update(path, policy={"on_c": 60})      # not above off_c
            self.assertEqual(config_mod.load(path).policy.on_c, 82)   # the bad edit did not reach the file
            self.assertFalse(os.path.exists(path + ".tmp"))

    def test_reloader_detects_change_and_survives_a_broken_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "c.json")
            config_mod.update(path, interval_s=5)
            reload = config_mod.make_reloader(path)
            self.assertIsNone(reload())
            config_mod.update(path, interval_s=7)   # may share a timestamp with the previous save
            self.assertEqual(reload().interval_s, 7)
            with open(path, "w", encoding="utf-8") as f:
                f.write("{ broken")
            with self.assertRaises(ValueError):
                reload()
            self.assertIsNone(reload(), "a broken file is reported once, not on every sample")


class FollowTest(unittest.TestCase):
    """C11: the BIOS accepted a speed, do the fans reach it?"""

    class Stuck(FakeBackend):
        supports_speed = True
        rpm = 2500

        def read_fan_rpm(self):
            return [self.rpm, self.rpm]

        def set_fan_rpm(self, rpm):
            self.sent.append(rpm)

    def seen(self, backend, ticks, config=CFG):
        clock, out = [0.0], []
        run(backend, config, FakeStop(backend, clock, ticks), clock=lambda: clock[0], say=lambda m: None,
            on_sample=lambda s: out.append((clock[0], s.warning, s.state)))
        return out

    def test_stuck_fans_warn_after_30_seconds_and_control_goes_on(self):
        backend = self.Stuck([95])
        out = self.seen(backend, 9)
        self.assertEqual([t for t, warning, _ in out if warning], [30.0, 35.0, 40.0])
        self.assertEqual(out[-1][1:], ("the fans do not follow", "max"))

    def test_no_warning_when_they_follow_or_nothing_is_read(self):
        class Fine(self.Stuck):
            rpm = 5800

        class Silent(self.Stuck):
            def read_fan_rpm(self):
                return []

        for kind in (Fine, Silent):
            self.assertEqual({w for _, w, _ in self.seen(kind([95]), 12)}, {""})

    def test_the_slower_fan_counts(self):
        class OneStuck(self.Stuck):
            def read_fan_rpm(self):
                return [5800, 2500]

        self.assertIn("the fans do not follow", [w for _, w, _ in self.seen(OneStuck([95]), 9)])

    def test_a_speed_that_has_just_gone_up_gets_30_seconds(self):
        class Lagging(self.Stuck):
            rpm = 3000  # enough for the 3400 asked at 60 °C, not for the speed asked at 89 °C

        config = Config(policy=CFG.policy, curve=CurveConfig(True), interval_s=5, resend_s=20)
        warned = [t for t, w, _ in self.seen(Lagging([60] * 8 + [89]), 24, config) if w]
        self.assertGreaterEqual(min(warned), 70.0)  # the speed went up at 40 s

    def test_on_the_curve_the_speed_asked_for_counts(self):
        config = Config(policy=CFG.policy, curve=CurveConfig(True), interval_s=5, resend_s=20)
        self.assertEqual({w for _, w, _ in self.seen(self.Stuck([60]), 10, config)}, {""})    # about 3400 asked
        self.assertIn("the fans do not follow", [w for _, w, _ in self.seen(self.Stuck([80]), 10, config)])


class BlockedTest(unittest.TestCase):
    def test_a_blocked_backend_gets_no_command_and_is_still_logged(self):
        backend = FakeBackend([95] * 4)
        backend.control_blocked = "untested model"
        status, messages = Status(), []
        with tempfile.TemporaryDirectory() as d:
            clock = [0.0]
            run(backend, CFG, FakeStop(backend, clock, 4), clock=lambda: clock[0], say=messages.append,
                status=status, log=CsvLog(d), wall=lambda: dt.datetime(2026, 1, 1))
            with open(os.path.join(d, "omen-2026-01-01.csv"), newline="", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
        self.assertEqual(backend.sent, [])
        self.assertEqual((len(rows), rows[0]["applied"], rows[0]["error"]), (4, "", "untested model"))
        self.assertEqual(status.warning, "untested model")
        self.assertNotIn("fan AUTO (exit)", messages)


class BlockedViewTest(unittest.TestCase):
    def test_a_blocked_machine_shows_and_logs_automatic(self):
        backend = FollowTest.Stuck([96] * 3)
        backend.control_blocked = "untested model"
        config = Config(policy=CFG.policy, curve=CurveConfig(True), interval_s=5, resend_s=20)
        control, seen, clock = Control(), [], [0.0]
        control.set(MAX)
        with tempfile.TemporaryDirectory() as d:
            run(backend, config, FakeStop(backend, clock, 3), clock=lambda: clock[0], say=lambda m: None,
                control=control, log=CsvLog(d), wall=lambda: dt.datetime(2026, 1, 1),
                on_sample=lambda s: seen.append((s.state, s.target_rpm, s.blocked)))
            with open(os.path.join(d, "omen-2026-01-01.csv"), newline="", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
        self.assertEqual(seen, [("auto", None, "untested model")] * 3)
        self.assertEqual([r["state"] for r in rows], ["auto"] * 3)
        self.assertEqual(backend.sent, [])


class KeepDaysTest(unittest.TestCase):
    def test_a_changed_keep_days_applies_without_a_restart(self):
        new = Config(policy=CFG.policy, interval_s=5, resend_s=20, keep_days=1)
        changes = iter([None, new])
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "omen-2025-12-30.csv"), "w").close()
            log, clock = CsvLog(d, keep_days=60), [0.0]
            backend = FakeBackend([60] * 3)
            days = iter([1, 1, 2])
            run(backend, CFG, FakeStop(backend, clock, 3), clock=lambda: clock[0], say=lambda m: None, log=log,
                reload=lambda: next(changes, None), wall=lambda: dt.datetime(2026, 1, next(days)))
            self.assertEqual(os.listdir(d), ["omen-2026-01-02.csv"])


class SafetyHoldTest(unittest.TestCase):
    def test_forced_automatic_does_not_flap_at_the_emergency_limit(self):
        control = Control()
        control.set(AUTO)
        for config in (CFG, Config(policy=CFG.policy, curve=CurveConfig(True), interval_s=5, resend_s=60)):
            backend = FollowTest.Stuck([92, 91, 92, None, 88])
            clock = [0.0]
            run(backend, config, FakeStop(backend, clock, 5), clock=lambda: clock[0], say=lambda m: None,
                control=control)
            self.assertEqual(set(backend.sent[:-1]), {True})          # one change: full speed, held
        backend, _ = drive([92, 87], ticks=2, control=control)        # 5 below the limit: given back
        self.assertEqual(backend.sent, [True, False, False])


class StaleTest(unittest.TestCase):
    """R5: no reading for 15 s means full speed, at every sampling period."""

    def test_hung_sensors_give_full_speed_within_15_seconds(self):
        for interval in (1, 2, 3, 4, 4.9, 5):
            clock, full_at = [0.0], []

            class Hung(FollowTest.Stuck):
                def read_temps(self):
                    if self.i:
                        clock[0] += 10  # the request limit of a silent helper
                        raise BackendError("no answer")
                    return super().read_temps()

                def set_fan_max(self, on):
                    super().set_fan_max(on)
                    if on:
                        full_at.append(clock[0])

            backend = Hung([60])
            config = Config(policy=PolicyConfig(75, 65, 90, 20, 0, 3), curve=CurveConfig(True), interval_s=interval)
            run(backend, config, FakeStop(backend, clock, 4), clock=lambda: clock[0], say=lambda m: None)
            self.assertLessEqual(full_at[0], 15.0 if interval + 10 <= 15 else interval + 10, interval)


if __name__ == "__main__":
    unittest.main()
