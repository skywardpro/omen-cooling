"""The control loop: read temperatures, ask the policy, drive the backend, write the log."""

import csv
import dataclasses
import datetime as dt
import math
import os
import re
import threading
import time
from typing import Callable, Dict, List, Optional

from .backends.base import Backend, BackendError
from .config import Config
from .curve import CurvePolicy
from .policy import FanState, Policy
from .state import AUTO, MAX, POLICY, Control, Status, short


TEMP_VALID_C = (1.0, 120.0)  # outside this a value is a sensor that cannot be read, not a temperature


def missing_sensors(temps: Dict[str, float], sensors: List[str]) -> List[str]:
    """The configured sensors that gave no usable temperature."""
    low, high = TEMP_VALID_C
    return [s for s in sensors if s not in temps or not (math.isfinite(temps[s]) and low <= temps[s] <= high)]


def control_temperature(temps: Dict[str, float], sensors: List[str]) -> Optional[float]:
    """The hottest of the usable configured sensors. None when none is, or when a CPU sensor is missing:
    a cool GPU must not hide a CPU that nobody watches."""
    missing = missing_sensors(temps, sensors)
    if any(s.startswith("cpu.") for s in missing):
        return None
    return max((temps[s] for s in sensors if s not in missing), default=None)


class CsvLog:
    """Daily CSV files, safe against a power cut: each row is written, flushed and fsynced, and the file closed.

    The columns of a file are fixed by its first row. If a row brings a sensor the file does not have
    (a new sensor, or a restart with a different set), the log continues in `omen-DATE-2.csv`, `-3`, ...
    so no value is dropped and no row ever has a different width from its header."""

    def __init__(self, directory: str, keep_days: int = 60):
        self.directory = directory
        self.keep_days = keep_days
        self._day: Optional[str] = None
        self._path: Optional[str] = None
        self._columns: List[str] = []

    @staticmethod
    def _has_header(path: str) -> bool:
        """False for no file, an empty one, and one whose first line was cut off by a full disk: nothing in it to keep."""
        if not os.path.exists(path):
            return False
        with open(path, "rb") as f:
            return f.readline().endswith(b"\n")

    def _header_columns(self, path: str, n_extra: int) -> List[str]:
        with open(path, newline="", encoding="utf-8", errors="replace") as f:
            try:
                header = next(csv.reader(f), None) or []
            except csv.Error:  # damaged beyond reading: leave it alone and start the next file
                header = []
        return header[1 + n_extra:]

    def _select(self, day: str, keys, n_extra: int):
        """The first file of the day whose columns cover `keys`; a new file if there is none."""
        n = 1
        while True:
            path = os.path.join(self.directory, "omen-%s%s.csv" % (day, "" if n == 1 else "-%d" % n))
            if not self._has_header(path):
                return path, sorted(keys)
            columns = self._header_columns(path, n_extra)
            if set(keys) <= set(columns):
                return path, columns
            n += 1

    def write(self, now: dt.datetime, temps: Dict[str, float], extra: Dict[str, object]) -> None:
        try:
            self._write(now, temps, extra)
        except Exception:
            self._day = None  # the file may be gone or half written: choose it again next time
            raise

    def _write(self, now: dt.datetime, temps: Dict[str, float], extra: Dict[str, object]) -> None:
        day = now.strftime("%Y-%m-%d")
        if day != self._day or not set(temps) <= set(self._columns):
            os.makedirs(self.directory, exist_ok=True)
            self._path, self._columns = self._select(day, temps.keys(), len(extra))
            self._day = day
        new_file, broken_line = not self._has_header(self._path), False
        if not new_file:
            with open(self._path, "rb") as f:
                f.seek(-1, os.SEEK_END)
                broken_line = f.read(1) not in (b"\n", b"\r")  # a power cut in the middle of a row
        row = [now.strftime("%Y-%m-%d %H:%M:%S")] + [extra[k] for k in extra] + [
            ("%.1f" % temps[c]) if c in temps else "" for c in self._columns]
        with open(self._path, "w" if new_file else "a", newline="", encoding="utf-8") as f:
            if broken_line:
                f.write("\r\n")
            w = csv.writer(f)
            if new_file:
                w.writerow(["time"] + list(extra) + self._columns)
            w.writerow(row)
            f.flush()
            os.fsync(f.fileno())  # to the disk, not just the OS cache: the last rows before a power cut matter most
        if new_file:
            self._prune(day)

    def _prune(self, today: str) -> None:
        """Keep the keep_days newest days that have logs (checked when a new file is started). Counted by
        files, not from today's date: a clock that jumps ahead must not delete everything."""
        if self.keep_days <= 0:
            return
        files = {}
        for name in os.listdir(self.directory):
            match = re.fullmatch(r"omen-(\d{4}-\d{2}-\d{2})(-\d+)?\.csv", name)
            if match:
                files.setdefault(match.group(1), []).append(name)
        for day in sorted(files)[:-self.keep_days]:
            if day == today:
                continue
            for name in files[day]:
                try:
                    os.remove(os.path.join(self.directory, name))
                except OSError:
                    pass


FAN_READ_S = 15.0  # how often the firmware is asked for the real fan speeds
SPEED_FAILS_MAX = 3  # after this many failed speeds in a row the curve gives way to two steps
FULL_RPM = 6000      # about what full speed gives
FOLLOW_S = 30.0      # fans get this long to reach a speed
FOLLOW_SHARE = 0.7   # below this share of the speed asked for they are not following


def make_policy(backend: Backend, config: Config, now: float):
    """The curve when it is on and the backend can set speeds, otherwise two steps (BIOS automatic, full speed)."""
    if config.curve.enabled and backend.supports_speed:
        return CurvePolicy(config.policy, config.curve, now)
    return Policy(config.policy, now=now)


def replace_policy(old, new, now: float):
    """Switch between curve and two steps without losing the safety state (full speed, missed samples)."""
    new.misses, new.reason = old.misses, old.reason
    if old.state is FanState.CURVE:  # two steps have no such state: start in AUTO, free to go to MAX at once
        new.since = now - new.config.min_off_s
    else:
        new.state, new.since = old.state, old.since
    return new


def run(backend: Backend, config: Config, stop: threading.Event,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], dt.datetime] = dt.datetime.now,
        log: Optional[CsvLog] = None,
        say: Callable[[str], None] = print,
        status: Optional[Status] = None,
        control: Optional[Control] = None,
        reload: Optional[Callable[[], Optional[Config]]] = None,
        on_sample: Optional[Callable[[Status], None]] = None,
        config_warning: str = "") -> None:
    """Run until `stop` is set. On a normal exit the fans are handed back to the BIOS (AUTO).

    `config_warning` is shown until `reload` delivers a good config."""
    policy = make_policy(backend, config, clock())
    status = status if status is not None else Status()
    control = control if control is not None else Control()
    last_mode = POLICY
    applied = None  # (state, rpm) we last successfully told the BIOS; None = unknown, send again
    speed_fails = 0
    last_sent = float("-inf")
    last_fan_read = float("-inf")
    fan_warning = curve_warning = follow_warning = ""
    asked: List[tuple] = []  # (time, rpm) accepted by the BIOS during the last FOLLOW_S
    missing: List[str] = []
    broken: Dict[str, str] = {}  # outputs (log, live) that failed at their last use
    printed = set()

    def say_once(text: str) -> None:
        """For errors that can come back with every sample."""
        if text not in printed and len(printed) < 100:
            printed.add(text)
            say(text)

    def write_output(name: str, action: Callable[[], None]) -> None:
        """Logs and the live file are for people; no failure there may end fan control."""
        try:
            action()
            broken.pop(name, None)
        except Exception as exc:
            broken[name] = short("%s: %s" % (name, exc))
            say_once(broken[name])

    def warnings() -> str:
        others = [s for s in missing if not s.startswith("cpu.")]
        sensors = "sensor missing: %s" % ", ".join(others) if others else ""
        return short("; ".join(w for w in [backend.control_blocked, follow_warning, curve_warning, fan_warning,
                                           *broken.values(), sensors, config_warning] if w))

    try:
        while not stop.is_set():
            started = now = clock()
            error = ""
            new_config = None
            if reload is not None:
                try:
                    new_config = reload()
                except Exception as exc:
                    config_warning = short("settings not applied: %s" % exc)
                    say_once(config_warning)
            if new_config is not None:  # thresholds, sensors and timing apply at once; paths need a restart
                config, config_warning = new_config, ""
                new_policy = make_policy(backend, config, now)
                if type(new_policy) is type(policy):  # keep the state, change the numbers
                    policy.config = config.policy
                    if isinstance(policy, CurvePolicy):
                        policy.curve = config.curve
                else:
                    policy = replace_policy(policy, new_policy, now)
                speed_fails, curve_warning = 0, ""
                if log is not None:
                    log.keep_days = config.keep_days  # takes effect when the next file is started
                say("settings reloaded")
            try:
                temps = backend.read_temps()
            except BackendError as exc:
                temps, error = {}, short("read: %s" % exc)
                say_once(error)
            now = clock()  # a failing read can take half a minute
            temp = control_temperature(temps, config.sensors)
            if not error:
                lost = missing_sensors(temps, config.sensors)
                if lost != missing:
                    missing = lost
                    say("missing sensors: %s; available: %s" % (short(", ".join(lost)), ", ".join(sorted(temps)) or "none")
                        if lost else "all configured sensors are back")
                lost_cpu = [s for s in lost if s.startswith("cpu.")]
                if lost_cpu:
                    error = "sensor missing: %s" % ", ".join(lost_cpu)
            was_full = policy.state is FanState.MAX  # before this sample
            # after a failed reading the next one takes the sampling period and probably as long again as this one
            state = policy.step(temp, now, config.interval_s + now - started if temp is None else 0.0)

            # Manual override from a UI. Safety rules (hard limit, fail-safe) outrank a forced AUTO.
            mode = control.mode
            if mode == MAX:
                state = FanState.MAX
            elif mode == AUTO:
                state = FanState.MAX if policy.safety_max(temp, was_full) else FanState.AUTO
            if mode != POLICY:
                policy.force(state, now, "manual " + mode)
            elif last_mode != POLICY:
                policy.force(state, now, "manual override ended")
            last_mode = mode
            if backend.control_blocked:  # nothing will be commanded: show and log what really drives the fans
                state = FanState.AUTO

            # Send on a change, and repeat MAX and CURVE in case the firmware drops them on its own.
            # A curve speed is not repeated without a temperature: then the firmware may take over.
            rpm = policy.rpm if state is FanState.CURVE else None
            changed = (state, rpm) != applied
            repeat = state is FanState.MAX or (state is FanState.CURVE and temp is not None)
            command_failed = False
            if not backend.control_blocked and (changed or (repeat and now - last_sent >= config.resend_s)):
                try:
                    if state is FanState.CURVE:
                        backend.set_fan_rpm(rpm)
                        speed_fails = 0
                    else:
                        backend.set_fan_max(state is FanState.MAX)
                    if applied is None or applied[0] is not state:
                        say("%s fan %s (%s, temp=%s)" % (wall().strftime("%H:%M:%S"), state.value.upper(),
                                                         policy.reason, "n/a" if temp is None else "%.1f" % temp))
                    applied, last_sent = (state, rpm), now
                except BackendError as exc:
                    failure = short("set: %s" % exc)
                    say_once(failure)
                    error = (error + "; " if error else "") + failure
                    applied = None  # the command may have been carried out in part
                    command_failed = True
                    if state is FanState.CURVE:  # no speed set: full speed is the safe answer
                        try:
                            backend.set_fan_max(True)
                            speed_fails += 1
                        except BackendError:
                            speed_fails = 0  # nothing gets through, so this says nothing about speeds
                        if speed_fails >= SPEED_FAILS_MAX:
                            curve_warning = "fan speeds cannot be set: two steps are used until the settings change or a restart"
                            say(curve_warning)
                            policy = replace_policy(policy, Policy(config.policy, now=now), now)

            # Optional reads come after the fans are commanded.
            if command_failed:  # do not wait on a BIOS that just failed, and do not show old speeds
                status.fans, last_fan_read = [], float("-inf")
            elif now - last_fan_read >= FAN_READ_S:
                last_fan_read = now
                try:
                    status.fans, fan_warning = backend.read_fan_rpm(), ""
                except BackendError as exc:
                    status.fans, fan_warning = [], "fan speed: %s" % exc

            # Do the fans do what was accepted? Judged against the lowest speed of the last FOLLOW_S, so that a
            # speed that has just gone up is not held against them. Only a warning: other models may report otherwise.
            target = {FanState.MAX: FULL_RPM, FanState.CURVE: applied[1]}.get(applied[0]) if applied else None
            if target is None:
                asked = []
            else:
                asked.append((now, target))
                while len(asked) > 1 and asked[1][0] <= now - FOLLOW_S:
                    del asked[0]
            behind = (bool(status.fans) and bool(asked) and now - asked[0][0] >= FOLLOW_S
                      and min(status.fans) < FOLLOW_SHARE * min(rpm_then for _, rpm_then in asked))
            follow_warning = "the fans do not follow" if behind else ""
            if behind:
                say_once(follow_warning)

            extra = dict(backend.read_extra()) if log is not None else {}
            status.temp, status.state, status.mode = temp, state.value, mode
            status.blocked = backend.control_blocked
            status.temps, status.settings = dict(temps), dataclasses.asdict(config)
            status.applied = applied[0].value if applied else ""
            status.error, status.warning, status.target_rpm = short(error), warnings(), rpm
            if on_sample is not None:
                write_output("live", lambda: on_sample(status))
                status.warning = warnings()
            for i, speed in enumerate(status.fans, 1):
                extra["fan.%d_rpm" % i] = float(speed)
            if rpm is not None:
                extra["fan.target_rpm"] = float(rpm)

            if log is not None:
                extra["loop.pass_s"] = clock() - started
                row = {
                    "control_c": "" if temp is None else "%.1f" % temp,
                    "state": state.value,
                    "applied": status.applied,
                    "error": status.error or status.warning,
                }
                write_output("log", lambda: log.write(wall(), {**temps, **extra}, row))
                status.warning = warnings()
            stop.wait(config.interval_s)
    finally:
        if not backend.control_blocked:  # a machine whose fans must not be commanded gets no command at all
            try:
                backend.restore_auto()
                say("fan AUTO (exit)")
            except BackendError as exc:
                say("could not hand the fans back to the BIOS on exit: %s" % exc)
