import contextlib
import ctypes
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock

from omen_cooling import cli
from omen_cooling import ui_model
from omen_cooling.backends.base import Backend, BackendError

CPU, GPU = "cpu.cpu_package", "gpunvidia.gpu_core"


class Stop(threading.Event):
    """wait() returns at once and the event is set after `ticks` of them."""

    def __init__(self, ticks):
        super().__init__()
        self.ticks = ticks

    def wait(self, timeout=None):
        self.ticks -= 1
        if self.ticks <= 0:
            self.set()
        return self.is_set()


class Fake(Backend):
    def __init__(self, temp=60.0, on_read=None):
        self.temp, self.on_read, self.sent, self.closed, self.reads = temp, on_read, [], 0, 0

    def read_temps(self):
        self.reads += 1
        if self.on_read:
            self.on_read(self)
        return {CPU: self.temp, GPU: 45.0}

    def set_fan_max(self, on):
        self.sent.append(on)

    def close(self):
        self.closed += 1


class Broken(io.StringIO):
    def write(self, text):
        raise OSError(28, "No space left on device")

    def flush(self):
        raise OSError(28, "No space left on device")


class RunTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = folder.name
        self.path = os.path.join(self.dir, "config.json")
        self.write({"tray": False})
        for target, name, value in ((cli.paths, "LOG_DIR", os.path.join(self.dir, "logs")),
                                    (cli, "MUTEX", "Local\\OmenCooling test %d" % os.getpid())):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def write(self, content):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(content if isinstance(content, str) else json.dumps(content))

    def run_program(self, backend, ticks, stdout=io.StringIO, argv=None):
        out = stdout() if stdout else None
        with mock.patch.object(cli.backends, "create", return_value=backend) as create, \
                mock.patch.object(cli.threading, "Event", lambda: Stop(ticks)), \
                mock.patch.object(cli.signal, "signal"), \
                mock.patch.object(sys, "stdout", out), mock.patch.object(sys, "stderr", out):
            code = cli.main(argv or ["--config", self.path, "run"])
        self.create = create
        return code, out

    def out_file(self):
        with open(os.path.join(self.dir, "logs", "omen-cooling.out.txt"), encoding="utf-8") as f:
            return f.read()

    def live(self):
        with open(os.path.join(self.dir, "logs", "live.json"), encoding="utf-8") as f:
            return json.load(f)

    def test_printing_that_fails_does_not_stop_the_fans(self):
        backend = Fake(95.0)
        code, _ = self.run_program(backend, ticks=3, stdout=Broken)
        self.assertEqual((code, backend.reads), (0, 3))
        self.assertIn(True, backend.sent)
        self.assertIs(backend.sent[-1], False)
        self.assertFalse(self.create.call_args.kwargs["patient"])

    def test_an_unexpected_error_restarts_the_loop_with_the_newest_config(self):
        def once(backend):
            if backend.reads == 1:
                self.write({"tray": False, "policy": {"on_c": 50, "off_c": 40}, "interval_s": 6})
                raise RuntimeError("unexpected")

        backend = Fake(95.0, once)
        code, out = self.run_program(backend, ticks=3)
        self.assertEqual(code, 0)
        self.assertGreaterEqual(backend.reads, 2)
        self.assertEqual(backend.closed, 2)
        self.assertIn(True, backend.sent)
        self.assertIn("RuntimeError: unexpected", out.getvalue())
        self.assertIn("running: on>=50", out.getvalue())

    def test_lack_of_memory_in_the_error_handler_does_not_end_the_program(self):
        class NoMemory(io.StringIO):
            def write(self, text):
                raise MemoryError()

        def once(backend):
            if backend.reads == 1:
                raise MemoryError()

        class Unclosable(Fake):
            def close(self):
                super().close()
                raise MemoryError()

        def wait(stop, timeout=None):  # fails the first time, then ends the run
            if not wait.failed:
                wait.failed = True
                raise MemoryError()
            stop.set()
        wait.failed = False

        for name, patch, stdout in (("print", None, NoMemory),
                                    ("traceback", mock.patch.object(cli.traceback, "print_exc", side_effect=MemoryError), io.StringIO),
                                    ("wait", mock.patch.object(Stop, "wait", wait), io.StringIO)):
            with self.subTest(name), patch or contextlib.nullcontext(), mock.patch.object(cli.time, "sleep"):
                backend = Unclosable(95.0, once)
                code, _ = self.run_program(backend, ticks=3, stdout=stdout)
                self.assertEqual((code, backend.closed), (0, 2))

    def test_a_huge_key_in_the_settings_does_not_fill_the_log(self):
        self.write({"tray": False, "k" * 50000: 1})
        self.run_program(Fake(), ticks=3)
        logs = os.path.join(self.dir, "logs")
        self.assertLess(sum(os.path.getsize(os.path.join(logs, n)) for n in os.listdir(logs)), 5000)

    def test_a_restart_keeps_the_last_good_settings_when_the_file_broke(self):
        self.write({"tray": False, "policy": {"on_c": 50, "off_c": 40}})

        def once(backend):
            if backend.reads == 1:
                self.write("[]")
                raise RuntimeError("unexpected")

        _, out = self.run_program(Fake(60.0, once), ticks=3)
        self.assertEqual(out.getvalue().count("running: on>=50"), 2)
        self.assertIn("last settings kept", self.live()["warning"])

    def test_broken_config_starts_on_defaults_without_a_console(self):
        self.write("{ broken")
        backend = Fake(95.0)
        code, _ = self.run_program(backend, ticks=2, stdout=None)
        self.assertEqual(code, 0)
        self.assertIn(True, backend.sent)
        self.assertIn("config broken, using defaults", self.out_file())
        self.assertIn("config broken", self.live()["warning"])

    def test_missing_config_starts_on_defaults(self):
        os.remove(self.path)
        with mock.patch.object(cli.tray_mod, "create", return_value=None):
            code, out = self.run_program(Fake(), ticks=2)
        self.assertEqual(code, 0)
        self.assertIn("no config file", out.getvalue())
        self.assertEqual(self.live()["warning"], "")
        live = self.live()  # what the window reads besides the sample itself
        self.assertEqual(live["temps"], {CPU: 60.0, GPU: 45.0})
        self.assertEqual(live["settings"], ui_model.as_settings(cli.config_mod.Config()))
        self.assertEqual(live["blocked"], "")

    def test_tray_that_fails_does_not_stop_the_fans(self):
        self.write({})
        backend = Fake()
        with mock.patch.object(cli.tray_mod, "create", side_effect=RuntimeError("no shell")):
            self.run_program(backend, ticks=2)
        self.assertEqual(backend.reads, 2)

    def test_the_task_arguments_start_the_program(self):
        self.write({"tray": False})
        code, _ = self.run_program(Fake(), ticks=1, stdout=None, argv=["--config", self.path, "run"])
        self.assertEqual(code, 0)
        self.assertIn("running:", self.out_file())

    def test_the_settings_reach_the_backend(self):
        self.write({"tray": False, "allow_untested_model": True})
        self.run_program(Fake(), ticks=1)
        self.assertTrue(self.create.call_args.kwargs["allow_untested_model"])
        for allow in (True, False):
            self.write({"allow_untested_model": allow})
            for command in (["status"], ["fan", "on"], ["selftest"]):
                with self.subTest(command=command, allow=allow), mock.patch.object(cli.time, "sleep"):
                    self.run_program(Fake(), ticks=1, argv=["--config", self.path] + command)
                    self.assertIs(self.create.call_args.kwargs["allow_untested_model"], allow)

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_only_one_program_commands_the_fans(self):
        with cli.only_one() as first:
            self.assertTrue(first)
            for command in (["run"], ["fan", "on"], ["selftest"]):
                backend = Fake()
                code, out = self.run_program(backend, ticks=1, argv=["--config", self.path] + command)
                self.assertEqual((code, backend.sent), (3, []))
                self.assertIn("already running", out.getvalue())
        self.assertEqual(self.run_program(Fake(), ticks=1, argv=["--config", self.path, "fan", "on"])[0], 0)

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_a_program_we_may_not_look_at_counts_as_running(self):
        """The tray's program has administrator rights; an ordinary prompt gets error 5 for its mutex, not 183."""
        class Attributes(ctypes.Structure):
            _fields_ = [("length", ctypes.c_uint32), ("descriptor", ctypes.c_void_p), ("inherit", ctypes.c_int)]

        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        attributes = Attributes(ctypes.sizeof(Attributes))
        self.assertTrue(ctypes.WinDLL("advapi32").ConvertStringSecurityDescriptorToSecurityDescriptorW(
            "D:(D;;GA;;;WD)", 1, ctypes.byref(attributes, Attributes.descriptor.offset), None))   # nobody may open it
        handle = kernel32.CreateMutexW(ctypes.byref(attributes), False, cli.MUTEX)
        self.addCleanup(kernel32.CloseHandle, handle)
        with cli.only_one() as alone:
            self.assertFalse(alone)

    def test_fans_are_handed_back_with_a_broken_config(self):
        self.write("{ broken")
        backend = Fake()
        self.assertEqual(self.run_program(backend, ticks=1, argv=["--config", self.path, "fan", "auto"])[0], 0)
        self.assertEqual(backend.sent, [False])

    def test_nothing_to_hand_back_on_an_untested_model(self):
        backend = Fake()
        backend.control_blocked = "board X is not tested"
        code, out = self.run_program(backend, ticks=1, argv=["--config", self.path, "fan", "auto"])
        self.assertEqual((code, backend.sent), (0, []))   # so the uninstaller gives no false alarm
        self.assertIn("board X", out.getvalue())

    def selftest(self, *speeds, **attributes):
        backend = Fake()
        speeds = list(speeds)

        def read():
            if not speeds:
                raise BackendError("no answer")
            return speeds.pop(0)
        backend.read_fan_rpm = read
        for name, value in attributes.items():
            setattr(backend, name, value)
        with mock.patch.object(cli.time, "sleep"):
            code, out = self.run_program(backend, ticks=1, argv=["--config", self.path, "selftest"])
        return backend, code, out.getvalue()

    def test_selftest_judges_the_speeds(self):
        for before, full, code in (([2500, 2600], [6000, 6300], 0), ([2500, 2600], [2500, 2600], 1),
                                   ([0, 0], [4100, 4300], 1), ([4000, 4100], [4300, 4400], 1),
                                   ([2500, 2600], [6000, 2600], 1)):
            with self.subTest(before=before, full=full):
                backend, got, out = self.selftest([6000, 6300], before, full, [2500, 2600])
                self.assertEqual(got, code, out)
                self.assertIn("PASS" if code == 0 else "FAILED", out)
                self.assertEqual(backend.sent, [False, True, False])
                self.assertIn("after:", out)

    def test_selftest_never_pauses_as_long_as_the_helper_waits(self):
        for pause in ("0", "61", "-5", "x"):
            with self.subTest(pause), mock.patch("sys.stderr"), self.assertRaises(SystemExit):
                cli.main(["selftest", "--pause", pause])

    def test_selftest_refuses_an_untested_model(self):
        backend, code, out = self.selftest(control_blocked="board X is not tested")
        self.assertEqual((code, backend.sent), (2, []))
        self.assertIn("board X is not tested", out)

    def test_selftest_hands_back_after_an_error(self):
        backend, code, out = self.selftest()
        self.assertEqual((code, backend.sent), (1, [False]))
        self.assertIn("FAIL: no answer", out)

    def test_other_commands_still_refuse_a_broken_config_and_wait_for_helpers(self):
        self.write("[]")
        code, out = self.run_program(Fake(), ticks=1, argv=["--config", self.path, "status"])
        self.assertEqual(code, 2)
        self.assertIn("error:", out.getvalue())
        self.write({})
        code, _ = self.run_program(Fake(), ticks=1, argv=["--config", self.path, "status"])
        self.assertEqual(code, 0)
        self.assertTrue(self.create.call_args.kwargs["patient"])


if __name__ == "__main__":
    unittest.main()
