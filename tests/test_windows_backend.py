import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from omen_cooling.backends.base import BackendError, CommandRefused

FAKE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_helper.py")


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class HelperTest(unittest.TestCase):
    """The backend against real processes that misbehave. fake_helper.py plays bridge.ps1."""

    def setUp(self):
        from omen_cooling.backends import windows
        self.w = windows
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = os.path.realpath(tmp.name)  # a long path: %TEMP% can be a short 8.3 name
        self.limits()
        self.procs = []
        popen = subprocess.Popen

        def start(*args, **kwargs):
            self.procs.append(popen(*args, **kwargs))
            return self.procs[-1]
        self.patch(windows.subprocess, "Popen", start)

    def patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def backend(self, sensors="ok", bios="ok", patient=False):
        backend = self.w.WindowsBackend(patient=patient)
        for name, behaviour in (("_sensor_helper", sensors), ("_bios_helper", bios)):
            getattr(backend, name)._argv = [sys.executable, FAKE, behaviour, self.marker(name)]
        self.addCleanup(self.stop, backend)
        return backend

    def stop(self, backend):
        backend._sensor_helper.kill()  # close() would wait politely for the ones that hang on purpose
        backend._bios_helper.kill()
        for proc in self.procs:  # nothing may be left behind
            proc.wait(timeout=60)

    def ready(self, helper):
        """Wait for the first line, so that a short limit in a test does not measure how fast this computer starts Python."""
        helper.start()
        helper._receive(time.monotonic() + 60)

    def marker(self, name):
        return os.path.join(self.dir, name)

    def starts(self, name):
        with open(self.marker(name)) as f:
            return f.read().count("started")

    def commands(self):
        with open(self.marker("_bios_helper")) as f:
            return [line.strip() for line in f if line.startswith("bios")]

    def limits(self, request=60.0, silent=60.0, start=120.0):
        for name, value in (("REQUEST_S", request), ("SILENT_S", silent), ("START_S", start)):
            self.patch(self.w, name, value)

    def fails(self, text, action, *args):
        with self.assertRaises(BackendError) as caught:
            action(*args)
        self.assertIn(text, str(caught.exception))

    # -- the reason for two helpers ---------------------------------------------------------------
    def test_full_speed_does_not_wait_for_a_hung_sensor_library(self):
        backend = self.backend(sensors="hang")
        self.ready(backend._sensor_helper)
        self.limits(request=0.5)
        self.fails("no answer", backend.read_temps)
        backend.set_fan_max(True)
        self.assertEqual(["bios 0x10 0", "bios 0x27 1"], self.commands())
        self.assertIsNone(self.procs[0].poll())   # the sensor helper still hangs: nobody waited for it
        self.assertEqual(2, len(self.procs))

    def test_a_bios_that_is_always_slow_still_gets_the_commands(self):
        backend = self.backend(bios="slow")
        self.ready(backend._bios_helper)
        self.limits(request=0.1)
        backend.set_fan_max(True)
        self.fails("no answer", backend.read_fan_rpm)   # only for display: it does not wait, and its late answer
        backend.set_fan_rpm(3000)                       # does not cost the next command anything
        backend.restore_auto()
        self.assertEqual(["bios 0x10 0", "bios 0x27 1", "bios 0x2D 0", "bios 0x10 0", "bios 0x27 0", "bios 0x2E 30",
                          "bios 0x10 0", "bios 0x27 0", "bios 0x2E 255", "bios 0x1A 255"], self.commands())
        self.assertEqual(1, self.starts("_bios_helper"))

    def test_open_starts_only_the_bios_helper_and_returns_at_once(self):
        backend = self.backend(bios="slow_start")
        backend.open()
        backend.open()
        self.assertIsNotNone(backend._bios_helper._since)   # its first line was not waited for
        self.assertEqual(1, len(self.procs))

    # -- late is not dead -------------------------------------------------------------------------
    def test_a_slow_start_is_reported_and_then_used(self):
        self.limits(request=0.5)
        backend = self.backend(sensors="slow_start")
        self.fails("still starting", backend.read_temps)
        self.limits()
        self.assertEqual({"cpu.cpu_package": 51.0}, backend.read_temps())
        self.assertEqual(1, self.starts("_sensor_helper"))

    def test_a_patient_backend_waits_for_the_start(self):
        backend = self.backend(sensors="slow_start", patient=True)
        self.limits(request=0.8)   # shorter than the start; an answer itself takes milliseconds
        self.assertEqual({"cpu.cpu_package": 51.0}, backend.read_temps())

    def test_a_late_answer_is_dropped_and_the_helper_kept(self):
        backend = self.backend(sensors="late")
        self.ready(backend._sensor_helper)
        self.limits(request=0.2)
        self.fails("no answer", backend.read_temps)
        self.limits()
        self.assertEqual({"cpu.cpu_package": 52.0}, backend.read_temps())
        self.assertEqual(1, self.starts("_sensor_helper"))

    def test_long_silence_kills_and_the_next_request_restarts(self):
        backend = self.backend(bios="hang")
        self.ready(backend._bios_helper)
        self.limits(request=0.2, silent=1.5)
        self.fails("no answer", backend.read_fan_rpm)
        self.assertIsNone(self.procs[0].poll())   # late, still alive
        self.fails("stopped", backend.set_fan_max, True)
        self.procs[0].wait(timeout=60)
        self.limits()
        backend.set_fan_max(True)
        self.assertEqual(2, self.starts("_bios_helper"))

    def test_a_start_that_never_ends_is_killed(self):
        self.limits(start=1.5)
        backend = self.backend(sensors="dead_start")
        self.fails("stopped", backend.read_temps)
        self.procs[0].wait(timeout=60)
        self.limits()
        # the fake may have been killed before it left its marker: count processes, not markers
        with open(self.marker("_sensor_helper"), "a"):
            pass
        backend.read_temps()
        self.assertEqual(2, len(self.procs))

    # -- bad answers ------------------------------------------------------------------------------
    def test_foreign_lines_are_skipped(self):
        backend = self.backend(sensors="noise", bios="noise")
        self.assertEqual({"cpu.cpu_package": 51.0}, backend.read_temps())
        self.assertEqual({"cpu.cpu_package": 52.0}, backend.read_temps())
        backend.set_fan_max(True)
        self.assertEqual([self.w.T_GET_FAN_LEVELS * 100, 300], backend.read_fan_rpm())

    def test_endless_noise_does_not_extend_the_limit(self):
        backend = self.backend(sensors="flood")
        self.ready(backend._sensor_helper)
        self.limits(request=0.5)
        began = time.monotonic()
        self.fails("no answer", backend.read_temps)
        self.assertLess(time.monotonic() - began, 30)

    def test_malformed_answers_are_backend_errors(self):
        for behaviour in ("empty", "wrong_types"):
            with self.subTest(behaviour):
                for name in ("_sensor_helper", "_bios_helper"):
                    if os.path.exists(self.marker(name)):
                        os.remove(self.marker(name))
                backend = self.backend(sensors=behaviour, bios=behaviour)
                self.fails("bad answer", backend.read_temps)
                self.fails("bad answer", backend.set_fan_max, True)
                self.fails("bad answer", backend.read_fan_rpm)
                self.assertIn("error", backend.info())
                backend.close()

    def test_an_error_answer_drops_the_old_extras(self):
        backend = self.backend(sensors="error")
        backend._extra = {"power.cpu.cpu_package": 1.0}
        self.fails("sensor broke", backend.read_temps)
        self.assertNotIn("power.cpu.cpu_package", backend.read_extra())

    # -- exits ------------------------------------------------------------------------------------
    def test_restarts_after_an_exit(self):
        backend = self.backend(sensors="exit")
        self.fails("exited", backend.read_temps)
        self.assertEqual({"cpu.cpu_package": 51.0}, backend.read_temps())

    def test_an_exit_between_requests_costs_no_answer(self):
        backend = self.backend(sensors="exit_after")
        backend.read_temps()
        self.procs[0].wait(timeout=60)
        self.assertEqual({"cpu.cpu_package": 51.0}, backend.read_temps())

    def test_a_helper_that_cannot_start_says_why(self):
        backend = self.backend(bios="no_start")
        backend.open()
        self.fails("cannot start the helper: init: no such class", backend.set_fan_max, True)
        backend.set_fan_max(True)

    def test_close_says_exit_and_can_be_repeated(self):
        backend = self.backend()
        backend.close()
        backend.set_fan_max(True)
        backend.close()
        backend.close()
        self.assertIsNotNone(self.procs[0].poll())
        with open(self.marker("_bios_helper")) as f:
            self.assertEqual("exit", f.read().split()[-1])   # else the helper would take the end for a crash

    def test_a_helper_killed_for_silence_gets_no_chance_to_command_the_fans(self):
        backend = self.w.WindowsBackend()
        proc, calls = mock.Mock(), []
        proc.kill.side_effect = lambda: calls.append("kill")
        proc.stdin.close.side_effect = lambda: calls.append("end of input")
        backend._bios_helper._proc = proc
        backend._bios_helper.kill()
        self.assertEqual(["kill", "end of input"], calls)

    # -- what the helper is started with, and what is refused ----------------------------------------
    def test_helpers_start_by_full_path_with_a_small_environment(self):
        with mock.patch.dict(os.environ, {"SystemRoot": r"C:\evil", "TEMP": r"C:\evil", "PSModulePath": r"C:\evil"}), \
                mock.patch.object(self.w.subprocess, "Popen", side_effect=OSError) as popen:
            self.assertRaises(BackendError, self.w.WindowsBackend().open)
        argv, options = popen.call_args.args[0], popen.call_args.kwargs
        self.assertRegex(argv[0], r"(?i)^[a-z]:\\windows\\system32\\WindowsPowerShell\\v1\.0\\powershell\.exe$")
        self.assertTrue(os.path.isfile(argv[0]))
        self.assertEqual({"SystemRoot", "SystemDrive", "TEMP", "TMP"}, set(options["env"]))
        self.assertNotIn("evil", str(options["env"]) + options["cwd"])

    def test_speeds_outside_the_range_are_refused(self):
        backend = self.w.WindowsBackend()
        with mock.patch.object(backend, "_bios", return_value=[2]) as bios:
            for rpm in (0, 1499, 6001, 25500):
                self.assertRaises(BackendError, backend.set_fan_rpm, rpm)
            self.assertEqual(0, bios.call_count)
            for rpm in (1500, 6000):
                backend.set_fan_rpm(rpm)

    def test_an_untested_board_is_not_commanded(self):
        from omen_cooling import backends
        for board, allow, blocked in (("8BAB", False, False), ("8BAC", False, True), ("", False, True), ("8BAC", True, False)):
            with self.subTest(board=board, allow=allow), mock.patch.object(self.w, "board_name", return_value=board):
                backend = backends.create(allow_untested_model=allow)
                self.assertEqual(blocked, bool(backend.control_blocked))
                with mock.patch.object(backend, "_bios", return_value=[2, 2]) as bios:
                    for command in (lambda: backend.set_fan_max(True), lambda: backend.set_fan_rpm(3000), backend.restore_auto):
                        if blocked:
                            self.assertRaisesRegex(BackendError, "allow_untested_model", command)
                        else:
                            command()
                    self.assertEqual(blocked, bios.call_count == 0)
                    self.assertEqual(board or "unknown", backend.info()["board"])

    # -- handing the fans back --------------------------------------------------------------------
    def test_restore_auto_tries_again(self):
        backend = self.backend(bios="exit")
        backend.restore_auto()
        self.assertEqual(2, self.starts("_bios_helper"))

    def test_restore_auto_gets_a_new_helper_when_the_old_one_hangs_at_the_exit(self):
        backend = self.backend(bios="hang")
        self.ready(backend._bios_helper)
        self.limits(request=0.2, silent=2.5)
        backend.restore_auto()
        self.assertEqual(2, self.starts("_bios_helper"))
        self.assertEqual(["bios 0x10 0", "bios 0x27 0", "bios 0x2E 255", "bios 0x1A 255"], self.commands())

    def test_full_speed_that_may_have_got_through_is_cleared_before_a_speed(self):
        w, backend, sent = self.w, self.w.WindowsBackend(), []

        def bios(kind, data, out=0):
            sent.append((kind, data[0]))
            if (kind, data[0]) == (w.T_SET_MAX_FAN, 1):
                raise BackendError("no answer")
            return [2]
        with mock.patch.object(backend, "_bios", side_effect=bios):
            backend.set_fan_rpm(3000)
            self.assertRaises(BackendError, backend.set_fan_max, True)
            sent.clear()
            backend.set_fan_rpm(3000)
        self.assertEqual([(w.T_FAN_COUNT, 0), (w.T_SET_MAX_FAN, 0), (w.T_SET_FAN_LEVELS, 30)], sent)

    def test_restore_auto_order_and_number_of_attempts(self):
        w, backend = self.w, self.w.WindowsBackend()
        with mock.patch.object(backend, "_bios", return_value=[2]) as bios:
            backend.restore_auto()
        self.assertEqual([mock.call(w.T_FAN_COUNT, [0, 0, 0, 0], 4),
                          mock.call(w.T_SET_MAX_FAN, [0, 0, 0, 0]),
                          mock.call(w.T_SET_FAN_LEVELS, [0xFF, 0xFF, 0, 0]),
                          mock.call(w.T_SET_FAN_MODE, [0xFF, w.FAN_MODE_DEFAULT, 0, 0])], bios.call_args_list)
        with mock.patch.object(backend, "_bios", side_effect=BackendError("no")) as bios:
            self.assertRaises(BackendError, backend.restore_auto)
        self.assertEqual(3, bios.call_count)

    def test_a_refusal_is_told_apart(self):
        backend = self.w.WindowsBackend()
        with mock.patch.object(backend._bios_helper, "ask", return_value={"rc": 3, "data": None}):
            self.assertRaises(CommandRefused, backend.set_fan_max, True)

    # -- the real script --------------------------------------------------------------------------
    def test_real_helper_names_the_missing_library(self):
        copy = os.path.join(self.dir, "no [such] folder", "helpers", "bridge.ps1")
        os.makedirs(os.path.dirname(copy))
        shutil.copy(self.w.BRIDGE, copy)
        self.patch(self.w, "BRIDGE", copy)
        backend = self.w.WindowsBackend(patient=True)
        self.addCleanup(self.stop, backend)
        self.fails("dll not found in " + os.path.join(self.dir, "no [such] folder", "lhm"), backend.read_temps)


class AfterSilenceTest(unittest.TestCase):
    """After 120 s without a request the BIOS helper hands the fans back. The loop does not know that."""

    def test_a_loop_that_stood_still_sends_its_command_again_at_once(self):
        from omen_cooling import controller
        from omen_cooling.backends.base import Backend
        from omen_cooling.config import Config
        from omen_cooling.curve import CurveConfig
        for resend_s, temperature, command in ((60, 60.0, "speed"), (60, 99.0, "max"), (30, 60.0, "speed")):
            sent, passes, now = [], [], [1000.0]

            class Fake(Backend):
                supports_speed = True

                def read_temps(self):
                    return {"cpu.cpu_package": temperature, "gpunvidia.gpu_core": 50.0}

                def set_fan_max(self, on):
                    sent.append((len(passes), "max" if on else "auto"))

                def set_fan_rpm(self, rpm):
                    sent.append((len(passes), "speed"))

            def reload():
                passes.append(None)
                now[0] += 121 if len(passes) == 3 else 1  # the third pass hangs on a file

            class Stop:
                def is_set(self):
                    return len(passes) == 4

                def wait(self, _):
                    pass

            with self.subTest(resend_s=resend_s, command=command):
                controller.run(Fake(), Config(curve=CurveConfig(enabled=True), resend_s=resend_s), Stop(),
                               clock=lambda: now[0], say=lambda _: None, reload=reload)
                self.assertEqual([(1, command), (3, command), (4, "auto")], sent)


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class ElevatedImportsTest(unittest.TestCase):
    def test_openssl_is_not_loaded(self):
        """It loads a DLL named by OPENSSL_CONF, a variable the user can set, into the program with administrator rights."""
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import omen_cooling.cli, omen_cooling.report, "
                "omen_cooling.tray_windows, omen_cooling.backends.windows; "
                "print([m for m in ('_hashlib', '_ssl', '_tkinter', 'omen_cooling.settings_ui') if m in sys.modules])")
        done = subprocess.run([sys.executable, "-I", "-c", code, root], capture_output=True, text=True, timeout=60)
        self.assertEqual("[]", done.stdout.strip(), done.stderr)


if __name__ == "__main__":
    unittest.main()
