import datetime as dt
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

from omen_cooling import config as config_mod
from omen_cooling.backends.base import BackendError, CommandRefused
from omen_cooling.config import Config
from omen_cooling.controller import run
from omen_cooling.curve import PRESETS, CurveConfig, CurvePolicy
from omen_cooling.policy import FanState, PolicyConfig
from omen_cooling.state import AUTO, MAX, Control, Status
from test_controller import FakeBackend, FakeStop

POLICY = PolicyConfig(on_c=75, off_c=65, hard_c=90, min_on_s=20, min_off_s=0, failsafe_misses=2)
CURVE = CurveConfig(True, ((55, 3000), (65, 4000), (75, 5000), (85, 6000)))


class CurveBackend(FakeBackend):
    supports_speed = True

    def __init__(self, script, fail_speed=False):
        super().__init__(script)
        self.fail_speed = fail_speed

    def set_fan_rpm(self, rpm):
        if self.fail_speed:
            raise BackendError("bios refused")
        self.sent.append(rpm)


def drive(script, ticks, backend=None, curve=CURVE, **kw):
    backend = backend or CurveBackend(script)
    clock = [0.0]
    run(backend, Config(policy=POLICY, curve=curve, interval_s=5, resend_s=20), FakeStop(backend, clock, ticks),
        clock=lambda: clock[0], wall=lambda: dt.datetime(2026, 1, 1) + dt.timedelta(seconds=clock[0]),
        say=lambda _: None, **kw)
    return backend


class CurveConfigTest(unittest.TestCase):
    def test_interpolates_and_clamps(self):
        self.assertEqual([CURVE.rpm_at(t) for t in (20, 55, 60, 85, 99)], [3000, 3000, 3500, 6000, 6000])

    def test_presets_are_valid(self):
        for points in PRESETS.values():
            CurveConfig(True, points)

    def test_rejects_bad_curves(self):
        for points in ([[60, 3000]], [[60, 3000], [60, 4000]], [[60, 4000], [70, 3000]], [[60, 3000], [70, 9000]],
                       [[60, 500], [70, 3000]], [[float("nan"), 3000], [70, 4000]], "ab", [[1, 2, 3], [4, 5, 6]], 5):
            with self.assertRaises(ValueError, msg=points):
                CurveConfig(True, points)

    def test_the_floor_holds_over_the_whole_curve(self):
        for points in (((55, 1500), (84, 1500), (85, 6000)), ((55, 3000), (75, 3000), (85, 6000)),
                       ((60, 3000), (70, 3000), (75, 3100), (85, 6000)), ((90, 1500), (100, 1500)),
                       ((55, 3000), (82, 3600)), ((60, 2500), (90, 4200))):
            with self.assertRaises(ValueError, msg=points):
                CurveConfig(True, points)
        CurveConfig(True, ((55, 3000), (65, 3800), (75, 4800), (85, 6000)))
        CurveConfig(True, ((70, 2800), (80, 3600), (85, 4000)))       # the floor itself
        CurveConfig(True, ((78, 3440), (85, 4000)))                   # below the first point the BIOS decides

    def test_config_file_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            config_mod.update(path, curve={"enabled": True, "points": [[50, 2000], [80, 6000]]})
            cfg = config_mod.load(path)
            self.assertTrue(cfg.curve.enabled)
            self.assertEqual(cfg.curve.points, ((50, 2000), (80, 6000)))
            with self.assertRaises(ValueError):
                config_mod.update(path, curve={"enabled": True, "points": [[80, 6000], [50, 2000]]})
            with self.assertRaises(ValueError):
                config_mod.update(path, curve={"enabled": True, "typo": 1})
            self.assertEqual(config_mod.load(path), cfg)  # the good file survived both

    def test_curve_is_off_without_a_setting(self):
        self.assertFalse(Config().curve.enabled)


class CurvePolicyTest(unittest.TestCase):
    def steps(self, temps, policy=None, start=0.0):
        policy = policy or CurvePolicy(POLICY, CURVE)
        out = []
        for i, t in enumerate(temps):
            out.append((policy.step(t, start + i * 5.0), policy.rpm))
        return policy, out

    def test_below_the_first_point_the_bios_decides(self):
        self.assertEqual(self.steps([40, 50, 54])[1][-1], (FanState.AUTO, None))

    def test_follows_heat_up_quickly_and_down_slowly(self):
        policy, out = self.steps([60] + [80] * 4)
        self.assertGreaterEqual(out[-1][1], 5300)
        _, down = self.steps([60] * 3, policy, start=25.0)
        self.assertGreater(down[0][1], 4900)
        self.assertLess(down[-1][1], out[-1][1])

    def test_small_jitter_does_not_change_the_speed(self):
        _, out = self.steps([70, 71, 70, 69, 70, 71, 70])
        self.assertEqual({rpm for _, rpm in out}, {4500})

    def test_hard_limit_is_immediate_and_held(self):
        policy, out = self.steps([60, 91, 80, 80, 80])
        self.assertEqual([s for s, _ in out], [FanState.CURVE] + [FanState.MAX] * 4)  # min_on_s = 20 s
        self.assertIs(self.steps([80], policy, start=25.0)[1][0][0], FanState.CURVE)

    def test_failsafe_and_recovery(self):
        policy, out = self.steps([60, None, None, None])
        self.assertEqual([s for s, _ in out], [FanState.CURVE, FanState.CURVE, FanState.MAX, FanState.MAX])
        self.assertIs(self.steps([60], policy, start=60.0)[1][0][0], FanState.CURVE)

    def test_returns_to_the_bios_with_a_gap(self):
        policy, _ = self.steps([60])
        self.assertIs(self.steps([53] * 30, policy, start=5.0)[1][-1][0], FanState.CURVE)
        self.assertIs(self.steps([45] * 30, policy, start=200.0)[1][-1][0], FanState.AUTO)


class CurveLoopTest(unittest.TestCase):
    def test_sends_speeds_resends_them_and_hands_back(self):
        backend = drive([70] * 10, 10)
        self.assertGreaterEqual(backend.sent.count(4500), 2)
        self.assertNotIn(True, backend.sent)
        self.assertIs(backend.sent[-1], False)

    def test_forced_modes_and_safety(self):
        control = Control(); control.set(MAX)
        self.assertEqual(drive([60] * 2, 2, control=control).sent[0], True)
        control.set(AUTO)
        self.assertEqual(set(drive([70] * 3, 3, control=control).sent), {False})
        self.assertIn(True, drive([95] * 2, 2, control=control).sent)

    def test_refused_speed_falls_back_to_full_speed(self):
        backend = drive(None, 4, backend=CurveBackend([70] * 4, fail_speed=True))
        self.assertIn(True, backend.sent)

    def test_backend_without_speeds_uses_two_steps(self):
        backend = drive(None, 3, backend=FakeBackend([80] * 3))
        self.assertIn(True, backend.sent)

    def test_switching_the_curve_on_and_off_while_running(self):
        two_step = Config(policy=POLICY, interval_s=5, resend_s=20)
        curve = Config(policy=POLICY, curve=CURVE, interval_s=5, resend_s=20)
        changes = iter([None, curve, None, two_step])
        backend = drive([70] * 6, 6, curve=CurveConfig(), reload=lambda: next(changes, None))
        self.assertEqual(backend.sent[:3], [False, 4500, False])

    def test_status_reports_the_target(self):
        status, seen = Status(), []
        drive([70] * 2, 2, status=status, on_sample=lambda s: seen.append((s.state, s.target_rpm)))
        self.assertEqual(seen, [("curve", 4500)] * 2)


class SafetyTest(unittest.TestCase):
    """Findings of the 2026-12-25 review."""

    def loop(self, backend, ticks, on_wait=None, resend_s=20, **kw):
        clock, seen, config = [0.0], [], Config(policy=POLICY, curve=CURVE, interval_s=5, resend_s=resend_s)

        class Stop(FakeStop):
            def wait(self, seconds):
                super().wait(seconds)
                if on_wait:
                    on_wait(self.n)

        run(backend, config, Stop(backend, clock, ticks), clock=lambda: clock[0], say=lambda _: None,
            on_sample=lambda s: seen.append(s.state), **kw)
        return seen, clock

    def test_slow_failing_sensors_end_the_curve_at_the_first_miss(self):
        clock = [0.0]

        class Slow(CurveBackend):
            def read_temps(self):
                if self.i >= 1:
                    clock[0] += 35
                    raise BackendError("helper did not answer")
                return super().read_temps()

        backend = Slow([60])
        run(backend, Config(policy=POLICY, curve=CURVE, interval_s=5, resend_s=20), FakeStop(backend, clock, 2),
            clock=lambda: clock[0], say=lambda _: None)
        self.assertEqual(backend.sent, [3500, True, False])

    def test_no_speed_is_repeated_without_a_temperature(self):
        backend = CurveBackend([60, "error", 60, 60])
        self.loop(backend, 2, resend_s=5)
        self.assertEqual(backend.sent, [3500, False])

    def test_a_partly_failed_command_is_sent_again(self):
        class Partly(CurveBackend):
            broken = True

            def set_fan_max(self, on):
                super().set_fan_max(on)
                if not on and self.broken:
                    raise BackendError("levels not cleared")

        backend, control = Partly([50, 50, 95]), Control()
        control.set(MAX)
        self.loop(backend, 3, control=control, resend_s=60, on_wait=lambda n: control.set("policy" if n == 2 else AUTO))
        self.assertEqual(backend.sent[:3], [True, False, True])

    def test_switching_the_curve_keeps_the_safety_state(self):
        two_step, curve = Config(policy=POLICY, interval_s=5, resend_s=20), Config(policy=POLICY, curve=CURVE, interval_s=5, resend_s=20)
        changes = iter([two_step, None, None, curve])
        seen, _ = self.loop(CurveBackend(["error"]), 6, reload=lambda: next(changes, None))
        self.assertEqual(seen[1:], ["max"] * 5)
        changes = iter([None, Config(policy=PolicyConfig(75, 65, 90, 20, 30, 2), interval_s=5, resend_s=20)])
        seen, _ = self.loop(CurveBackend([88]), 2, reload=lambda: next(changes, None))
        self.assertEqual(seen, ["curve", "max"])

    def test_failsafe_works_under_forced_automatic(self):
        for curve in (CURVE, CurveConfig()):
            control = Control(); control.set(AUTO)
            self.assertIn(True, drive(["error"] * 4, 4, curve=curve, control=control).sent)

    def test_nan_is_a_missing_temperature(self):
        seen, _ = self.loop(CurveBackend([70, float("nan"), 70, 70]), 4)
        self.assertEqual(seen, ["curve"] * 4)

    def test_a_bios_that_refuses_speeds_gets_two_steps(self):
        class Refuses(CurveBackend):
            asked = 0

            def set_fan_rpm(self, rpm):
                self.asked += 1
                raise CommandRefused("code 4")

        backend = Refuses([70])
        seen, _ = self.loop(backend, 8)
        self.assertEqual((backend.asked, seen[-1]), (3, "auto"))

    def test_unsafe_settings_are_rejected(self):
        for make in (lambda: CurveConfig(True, ((30, 1500), (100, 1500))), lambda: PolicyConfig(hard_c=500),
                     lambda: Config(resend_s=600), lambda: Config(resend_s=0), lambda: Config(interval_s=0)):
            self.assertRaises(ValueError, make)


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class WindowsSpeedTest(unittest.TestCase):
    def setUp(self):
        from omen_cooling.backends import windows
        self.w, self.backend = windows, windows.WindowsBackend()

    def calls(self, action, fail_at=None):
        out = []

        def bios(kind, data, size=0):
            out.append((kind, data[:2]))
            if kind == fail_at:
                raise BackendError("no answer")
            return [2]
        with mock.patch.object(self.backend, "_bios", side_effect=bios):
            try:
                action()
            except BackendError:
                pass
        return out

    def test_command_order(self):
        unlock, w = (0x10, [0, 0]), self.w
        flag_off, levels = (w.T_SET_MAX_FAN, [0, 0]), (w.T_SET_FAN_LEVELS, [44, 44])
        speed = lambda: self.backend.set_fan_rpm(4400)
        self.assertEqual(self.calls(speed, fail_at=w.T_SET_MAX_FAN), [unlock, flag_off])
        self.assertEqual(self.calls(speed), [unlock, flag_off, levels])   # the flag is still unknown: cleared again
        self.assertEqual(self.calls(speed), [unlock, levels])
        self.assertEqual(self.calls(lambda: self.backend.set_fan_max(True)), [unlock, (w.T_SET_MAX_FAN, [1, 0])])
        self.assertEqual(self.calls(speed), [unlock, flag_off, levels])
        self.assertEqual(self.calls(lambda: self.backend.set_fan_max(False)),
                         [unlock, flag_off, (w.T_SET_FAN_LEVELS, [0xFF, 0xFF])])

    def test_no_memory_for_the_helper_is_a_backend_error(self):
        with mock.patch.object(self.w.subprocess, "Popen", side_effect=OSError(1455, "paging file too small")):
            self.assertRaises(BackendError, self.backend.read_temps)


class LiveFileTest(unittest.TestCase):
    def test_writes_what_the_window_reads(self):
        from omen_cooling.cli import LiveFile
        with tempfile.TemporaryDirectory() as d:
            LiveFile(d)(Status(temp=61.5, state="curve", target_rpm=3600, fans=[3600, 3700]))
            with open(os.path.join(d, "live.json"), encoding="utf-8") as f:
                data = json.load(f)
        self.assertEqual((data["temp"], data["state"], data["target"], data["fans"]), (61.5, "curve", 3600, [3600, 3700]))
        self.assertIn("time", data)


if __name__ == "__main__":
    unittest.main()
