"""Command line: status, fan on|off, selftest, run.   python -m omen_cooling --help"""

import argparse
import contextlib
import datetime
import json
import math
import os
import signal
import sys
import threading
import time
import traceback

from . import backends, config as config_mod, paths, tray as tray_mod
from .backends.base import BackendError
from .controller import CsvLog, control_temperature, missing_sensors, run
from .state import Control, Status, short


RESTART_S = 10  # pause before the loop starts again after an unexpected error


RUNNING_CODE = 3
MUTEX = "Global\\OmenCooling"
FULL_SPEED_MIN, FULL_SPEED_GAIN = 4200, 500  # RPM; what selftest expects of full speed


@contextlib.contextmanager
def only_one():
    """True inside the `with` when no other copy of the program commands the fans of this computer."""
    if sys.platform != "win32":
        yield True
        return
    import ctypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    ctypes.set_last_error(0)
    handle = kernel32.CreateMutexW(None, False, MUTEX)
    error = ctypes.get_last_error()
    try:
        # 183: it exists; 5: it exists and belongs to a program with administrator rights. Any other error, such as
        # no memory, must not keep the fans uncontrolled.
        yield error not in (183, 5)
    finally:
        if handle:
            kernel32.CloseHandle(handle)  # Windows does this by itself when the program dies


def _commands_fans(command):
    """For the commands that must not run beside the program."""
    def guarded(cfg, args) -> int:
        with only_one() as alone:
            if not alone:
                print("Omen-Cooling is already running. Use its tray icon, or stop the task OmenCooling first.")
                return RUNNING_CODE
            return command(cfg, args)
    return guarded


def _backend(cfg):
    backend = backends.create(patient=True, allow_untested_model=cfg.allow_untested_model)
    backend.open()
    return backend


def cmd_status(cfg, args) -> int:
    backend = _backend(cfg)
    try:
        print("info:", backend.info())
        temps = backend.read_temps()
        for key in sorted(temps):
            mark = "  <- controls the fans" if key in cfg.sensors else ""
            print("  %-32s %5.1f C%s" % (key, temps[key], mark))
        print("control temperature:", control_temperature(temps, cfg.sensors))
        if missing_sensors(temps, cfg.sensors):
            print("missing sensors:", ", ".join(missing_sensors(temps, cfg.sensors)))
    finally:
        backend.close()
    return 0


@_commands_fans
def cmd_fan(cfg, args) -> int:
    if cfg is None:  # handing the fans back must work whatever the settings file looks like
        cfg = _load_for_run(args.config, None)[0]
    backend = _backend(cfg)
    try:
        if args.state == "auto" and backend.control_blocked:
            print("nothing to hand back:", backend.control_blocked)
        elif args.state == "auto":
            backend.restore_auto()
            print("fans handed back to the BIOS: max off, custom speeds cleared, mode Default")
        else:
            backend.set_fan_max(args.state == "on")
            print("max fan %s command sent (the BIOS read-back is not trusted; check by ear or temperature)" % args.state)
    finally:
        backend.close()
    return 0


def _pause_s(text: str) -> int:
    """Below the 120 s of silence after which the BIOS helper hands the fans back (helpers/bridge.ps1)."""
    value = int(text)
    if not 1 <= value <= 60:
        raise argparse.ArgumentTypeError("must be 1-60 seconds")
    return value


@_commands_fans
def cmd_selftest(cfg, args) -> int:
    """Hardware check: does the speed follow the commands? A BIOS can answer "ok" and do nothing."""
    backend = _backend(cfg)
    try:
        if backend.control_blocked:
            raise BackendError(backend.control_blocked)
        failures = []

        def speeds(when: str):
            fans = backend.read_fan_rpm()
            print("%-28s %s RPM" % (when, ", ".join(map(str, fans))))
            return fans

        try:
            print("info:", backend.info())
            temps = backend.read_temps()
            print("temperatures read:", len(temps), "sensors;", "control temperature =",
                  control_temperature(temps, cfg.sensors))
            if control_temperature(temps, cfg.sensors) is None:
                failures.append("no usable temperature, missing sensors: %s" % ", ".join(missing_sensors(temps, cfg.sensors)))
            speeds("now:")
            backend.restore_auto()   # the last program may have left them fast: compare with what the BIOS does
            print("handed to the BIOS for %d s" % args.pause)
            time.sleep(args.pause)
            before = speeds("before:")
            backend.set_fan_max(True)
            print("full speed for %d s, it should be loud" % args.pause)
            time.sleep(args.pause)
            full = speeds("full speed:")
            if min(full) < FULL_SPEED_MIN or any(b < a + FULL_SPEED_GAIN for a, b in zip(before, full)):
                failures.append("the fans do not follow: expected at least %d RPM and %d more than before. If they were "
                                "fast already, let the laptop cool down and repeat" % (FULL_SPEED_MIN, FULL_SPEED_GAIN))
        except BackendError as exc:
            failures.append(str(exc))
        finally:
            try:
                backend.restore_auto()
                print("handed back to the BIOS")
                time.sleep(args.pause)
                speeds("after:")
            except BackendError as exc:
                failures.append("handing the fans back: %s" % exc)
    finally:
        backend.close()
    for text in failures:
        print("FAIL:", text)
    print("selftest:", "FAILED" if failures else "PASS")
    return 1 if failures else 0


class _SafeStream:
    """A print() that fails (full disk, closed pipe) must not end fan control."""

    def __init__(self, stream):
        self.stream = stream

    def write(self, text: str) -> int:
        try:
            self.stream.write(text)
        except Exception:  # also MemoryError
            pass
        return len(text)

    def flush(self) -> None:
        try:
            self.stream.flush()
        except Exception:
            pass


def _guard_output():
    """Make print() safe for the loop. Under pythonw (the scheduled task) there is no console: output goes
    to logs/omen-cooling.out.txt next to the program, so a failed start can still be diagnosed.
    Returns a function that puts the old streams back."""
    old = sys.stdout, sys.stderr
    out = None
    if None in old:
        try:
            os.makedirs(paths.LOG_DIR, exist_ok=True)
            out = open(os.path.join(paths.LOG_DIR, "omen-cooling.out.txt"), "a", buffering=1, encoding="utf-8",
                       errors="replace")
        except OSError:
            out = open(os.devnull, "w", encoding="utf-8")
    sys.stdout, sys.stderr = [_SafeStream(stream or out) for stream in old]
    if out is not None:
        print("\n--- start %s ---" % datetime.datetime.now().isoformat(timespec="seconds"))

    def restore():
        sys.stdout, sys.stderr = old
        if out is not None:
            try:
                out.close()
            except OSError:
                pass

    return restore


class LiveFile:
    """Rewrites live.json with the latest sample, for the window with the fan curve (a separate process)."""

    def __init__(self, log_dir: str):
        self.path = os.path.join(log_dir, "live.json")

    def __call__(self, status: Status) -> None:
        data = {"time": time.time(), "temp": status.temp, "state": status.state, "target": status.target_rpm,
                "fans": status.fans, "mode": status.mode, "error": status.error, "warning": status.warning,
                "blocked": status.blocked, "settings": status.settings,
                # a sensor can report NaN, which is not JSON
                "temps": {k: v if math.isfinite(v) else None for k, v in status.temps.items()}}
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path + ".tmp", "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(self.path + ".tmp", self.path)
        except OSError:
            pass  # the window may be reading it right now; the next sample is seconds away


def _load_for_run(path, last_good):
    """(config, warning, came from the file). Never fails: a running program beats a correct file."""
    if not os.path.exists(path):
        if last_good is None:
            print("no config file %s: using the defaults" % path)
            return config_mod.Config(), "", False
        return last_good, "config file is gone: the last settings are kept", False
    try:
        return config_mod.load(path), "", True
    except Exception as exc:
        warning = short("config broken, %s: %s" % ("using defaults" if last_good is None else "last settings kept", exc))
        print(warning)
        return last_good or config_mod.Config(), warning, False


def _print_traceback() -> None:
    try:
        traceback.print_exc()
    except Exception:  # without memory even this can fail, and it must not end the supervisor
        pass


def _show_failure(status, exc, last_failure) -> str:
    """Put an unexpected error where people look; the traceback once per kind of failure. Never raises."""
    try:
        status.temp, status.applied, status.fans = None, "", []
        status.error = short("restarting: %s: %s" % (type(exc).__name__, exc))
        if status.error != last_failure:  # the disk may be the problem
            _print_traceback()
        return status.error
    except Exception:
        return last_failure


def _pause(stop) -> None:
    try:
        stop.wait(RESTART_S)  # returns at once after a normal end
    except Exception:  # waiting needs a new lock, and that needs memory
        time.sleep(1)


def _start_tray(cfg, status, control, stop):
    try:
        tray = tray_mod.create(status, control, stop) if cfg.tray else None
    except Exception:  # the tray is optional
        _print_traceback()
        tray = None
    print("tray: %s" % ("started" if tray is not None else ("off in settings" if not cfg.tray else "not available")))
    return tray


def cmd_run(cfg, args) -> int:
    """The supervisor: whatever goes wrong, the loop starts again. `cfg` is unused, the file is read here."""
    restore_output = _guard_output()
    try:
        return _commands_fans(_supervise)(cfg, args)
    finally:
        restore_output()


def _supervise(cfg, args) -> int:
    stop = threading.Event()
    status, control = Status(), Control()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, lambda *_: stop.set())
    tray, tray_tried, last_good, last_failure = None, False, None, ""
    try:
        while not stop.is_set():
            backend = None
            try:
                reload = config_mod.make_reloader(args.config)  # before the load
                cfg, warning, from_file = _load_for_run(args.config, last_good)
                if from_file:
                    last_good = cfg

                def remembering_reload(reload=reload):
                    nonlocal last_good
                    new = reload()
                    last_good = new or last_good
                    return new

                print("running: on>=%s off<=%s hard>=%s, sensors=%s, log=%s" % (
                    cfg.policy.on_c, cfg.policy.off_c, cfg.policy.hard_c, cfg.sensors, paths.LOG_DIR))
                print("fan curve: %s" % (list(cfg.curve.points) if cfg.curve.enabled else "off, two steps"))
                if not tray_tried:
                    tray_tried = True
                    tray = _start_tray(cfg, status, control, stop)
                backend = backends.create(patient=False, allow_untested_model=cfg.allow_untested_model)
                backend.open()
                run(backend, cfg, stop, log=CsvLog(paths.LOG_DIR, cfg.keep_days), status=status, control=control,
                    reload=remembering_reload, on_sample=LiveFile(paths.LOG_DIR),
                    config_warning=warning)
            except Exception as exc:
                last_failure = _show_failure(status, exc, last_failure)
            finally:
                if backend is not None:
                    try:
                        backend.close()
                    except Exception:
                        _print_traceback()
            _pause(stop)
    finally:
        if tray is not None:
            tray.close()
    return 0


def cmd_report(cfg, args) -> int:
    from . import report
    print(report.run(paths.LOG_DIR, args.days, args.events))
    return 0


def cmd_settings(cfg, args) -> int:
    from .settings_ui import open_window
    open_window(args.config, tab=args.command)
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="omen_cooling", description="Temperature-driven fan control for HP OMEN laptops")
    parser.add_argument("--config", help="JSON settings file (default: %s)" % paths.config_path().replace("%", "%%"))
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="show backend info and all temperatures").set_defaults(func=cmd_status)
    p = sub.add_parser("fan", help="switch the maximum fan mode by hand")
    p.add_argument("state", choices=["on", "off", "auto"],
                   help="on/off: max fan mode only; auto: hand everything back to the BIOS")
    p.set_defaults(func=cmd_fan)
    p = sub.add_parser("selftest", help="check that the fans follow: full speed for a moment, then back to the BIOS")
    p.add_argument("--pause", type=_pause_s, default=10, help="seconds to wait before each speed reading, 1-60 (default: 10)")
    p.set_defaults(func=cmd_selftest)
    sub.add_parser("run", help="run the control loop (with the tray icon on Windows) until interrupted").set_defaults(func=cmd_run)
    sub.add_parser("settings", help="open the settings window").set_defaults(func=cmd_settings)
    sub.add_parser("curve", help="open the fan curve window").set_defaults(func=cmd_settings)
    p = sub.add_parser("report", help="analyse the logs: temperatures per day, gaps, matching Windows shutdown events")
    p.add_argument("--days", type=int, default=7, help="how many days back (0 = all)")
    p.add_argument("--events", action="store_true", help="match gaps with Windows shutdown events (Windows only)")
    p.set_defaults(func=cmd_report)
    args = parser.parse_args(argv)
    try:
        # the windows, the loop and `fan` cope with a bad file themselves
        cfg = None if args.command in ("settings", "curve", "run", "fan") else config_mod.load(args.config)
        args.config = args.config or paths.config_path()
        return args.func(cfg, args)
    except (BackendError, ValueError, OSError) as exc:
        print("error:", exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
