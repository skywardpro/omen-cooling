"""Windows backend: HP BIOS over WMI for the fans, LibreHardwareMonitorLib for temperatures.

Each has its own long-lived PowerShell process (helpers/bridge.ps1), so a hung sensor library cannot keep a fan
command from the BIOS. Needs administrator rights.
"""

import ctypes
import json
import os
import queue
import subprocess
import threading
import time
from typing import Dict, List, Optional

from .. import paths
from .base import Backend, BackendError, CommandRefused

# BIOS command identifiers and types (docs/PROTOCOL.md)
CMD_DEFAULT = 0x20008
T_FAN_COUNT = 0x10
T_TEMPERATURE = 0x23
T_SET_MAX_FAN = 0x27
T_GET_FAN_LEVELS = 0x2D
T_SET_FAN_LEVELS = 0x2E   # two bytes, fan 1 and fan 2 speed; 0xFF clears a custom speed
T_SET_FAN_MODE = 0x1A     # input FF <mode>
FAN_MODE_DEFAULT = 0x30

RPM_MIN, RPM_MAX = 1500, 6000
TESTED_BOARDS = ("8BAB",)  # OMEN 16-wf0xxx. Other models may use the same commands differently

BRIDGE = os.path.join(paths.APP_DIR, "helpers", "bridge.ps1")

# A late helper is not a dead one: on a machine short of memory a restart is slower than waiting.
REQUEST_S = 10   # sensors and the fan speed reading wait this long, then fail; the helper lives on
SILENT_S = 30    # no answer for this long: the helper is killed, the next request starts a new one. Fan commands
                 # wait until then: a BIOS that needs 12 s for each answer must still get the command
START_S = 120    # the same for a helper that is still starting


def board_name() -> str:
    """The product code of the mainboard; empty when Windows does not know it."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\BIOS") as key:
            return str(winreg.QueryValueEx(key, "BaseBoardProduct")[0]).strip()
    except OSError:
        return ""


def blocked_board(board: str) -> str:
    if board in TESTED_BOARDS:
        return ""
    return ("the fans are left to the BIOS: board %s is not tested (tested: %s). To control them at your own risk, "
            "set allow_untested_model to true and start the program again" % (board[:40] or "unknown", ", ".join(TESTED_BOARDS)))


def _helper_environment() -> Dict[str, str]:
    """Only what PowerShell needs, and from Windows itself: a user can change the variables of his own account,
    also for programs that run with administrator rights."""
    root = os.path.dirname(paths.system32())
    temp = os.path.join(root, "Temp")
    return {"SystemRoot": root, "SystemDrive": os.path.splitdrive(root)[0], "TEMP": temp, "TMP": temp}


class _MemoryStatus(ctypes.Structure):  # MEMORYSTATUSEX
    _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32)] + [
        (n, ctypes.c_uint64) for n in ("total_phys", "avail_phys", "total_commit", "avail_commit",
                                       "total_virtual", "avail_virtual", "avail_extended")]


def memory_status() -> Dict[str, float]:
    """RAM and commit charge in MB, straight from Windows: needs neither the helper nor administrator rights,
    so it is logged even when the machine is too starved for the helper to answer."""
    st = _MemoryStatus()
    st.length = ctypes.sizeof(st)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
        return {}
    mb = 1024.0 * 1024.0
    return {"mem.available_mb": st.avail_phys / mb, "mem.commit_mb": (st.total_commit - st.avail_commit) / mb,
            "mem.commit_limit_mb": st.total_commit / mb}


class _Helper:
    """One bridge.ps1 process: JSON lines, each answer repeats the id of its request.

    There is never more than one request on the way. If its answer is late, the next request first waits for it and
    drops it, so commands reach the BIOS in order and never pile up. The first line (id 0) says that the start is done.
    """

    def __init__(self, argv: List[str], patient: bool):
        self._argv, self._patient = argv, patient
        self._proc: Optional[subprocess.Popen] = None
        self._lines: "queue.Queue[Optional[str]]" = queue.Queue()
        self._id = 0
        self._since: Optional[float] = None  # when the unanswered request was sent; None = nothing is on the way

    def start(self) -> None:
        """Start the process if it is not running. Does not wait for its first line."""
        if self._proc is not None and self._proc.poll() is None:
            return
        self.kill()
        self._lines, self._id = queue.Queue(), 0
        try:
            self._proc = subprocess.Popen(self._argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                          stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
                                          bufsize=1, creationflags=0x08000000,  # CREATE_NO_WINDOW
                                          cwd=paths.system32(), env=_helper_environment())
            threading.Thread(target=self._pump, args=(self._proc, self._lines), daemon=True).start()
        except (OSError, RuntimeError, ValueError) as exc:  # often: Windows is out of memory; the next request tries again
            self.kill()
            raise BackendError("cannot start the helper: %s" % exc)
        self._since = time.monotonic()

    @staticmethod
    def _pump(proc: subprocess.Popen, lines: "queue.Queue[Optional[str]]") -> None:
        with proc.stdout:
            for line in proc.stdout:
                lines.put(line)
        lines.put(None)  # the helper exited

    def ask(self, request: dict, must: bool = False) -> dict:
        """Send a request and return its answer. `must`: a fan command, it gets the full SILENT_S for itself."""
        wait_s = SILENT_S if must else REQUEST_S
        deadline = time.monotonic() + (START_S if self._patient else wait_s)
        if self._proc is None or (self._since is None and self._proc.poll() is not None):
            self.start()
        if self._since is not None:  # the first line, or a late answer
            starting = self._id == 0
            reply = self._receive(deadline)
            if starting and reply.get("ok") is not True:
                self.kill()
                raise BackendError("cannot start the helper: %s" % reply.get("error"))
        self._id += 1
        try:
            self._proc.stdin.write(json.dumps({"id": self._id, **request}) + "\n")
            self._proc.stdin.flush()
        except (OSError, ValueError) as exc:
            self.kill()
            raise BackendError("the helper exited: %s" % exc)
        self._since = time.monotonic()
        reply = self._receive(self._since + wait_s if must or self._patient else deadline)
        if reply.get("ok") is not True:
            raise BackendError(str(reply.get("error")))
        return reply

    def _receive(self, deadline: float) -> dict:
        """The answer to the request on the way. Lines that are something else are skipped."""
        silent_s = START_S if self._id == 0 else SILENT_S
        while True:
            left = min(deadline, self._since + silent_s) - time.monotonic()
            try:
                line = self._lines.get(timeout=max(left, 0))
            except queue.Empty:
                line = ""
            if line is None:
                self.kill()
                raise BackendError("the helper exited")
            try:
                reply = json.loads(line)
            except (ValueError, RecursionError):
                reply = None
            if isinstance(reply, dict) and reply.get("id") == self._id:
                self._since = None
                return reply
            if left <= 0:
                break
        # The texts hold no measured time: the loop prints each different text once.
        if time.monotonic() >= self._since + silent_s:
            self.kill()
            raise BackendError("no answer from the helper in %g s, stopped it" % silent_s)
        raise BackendError("the helper is still starting" if self._id == 0 else "no answer from the helper yet")

    def kill(self) -> None:
        proc, self._proc, self._since = self._proc, None, None
        if proc is not None:
            try:
                proc.kill()
                proc.stdin.close()
            except OSError:
                pass

    def close(self) -> None:
        """The polite end. Without the word "exit" the BIOS helper takes the end of its input for a crash of this
        program and hands the fans back."""
        if self._proc is not None:
            try:
                self._proc.stdin.write('{"op": "exit"}\n')
                self._proc.stdin.close()
                self._proc.wait(timeout=5)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                pass
            self.kill()


def _numbers(reply: dict, key: str) -> Dict[str, float]:
    values = reply.get(key)
    if not isinstance(values, dict) or not all(type(v) in (int, float) for v in values.values()):
        raise BackendError("bad answer from the helper: %s = %.100r" % (key, values))
    return {k: float(v) for k, v in values.items()}


class WindowsBackend(Backend):
    name = "windows"
    supports_speed = True

    def __init__(self, patient: bool = False, board: str = "", control_blocked: str = ""):
        self.board, self.control_blocked = board, control_blocked
        argv = [paths.system32("WindowsPowerShell", "v1.0", "powershell.exe"),
                "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", BRIDGE, "-Mode"]
        self._bios_helper = _Helper(argv + ["bios"], patient)
        self._sensor_helper = _Helper(argv + ["sensors"], patient)
        self._extra: Dict[str, float] = {}  # power and load from the last read_temps()
        self._max_flag = True  # unknown at start: assume it is on, so the first speed command clears it

    def open(self) -> None:
        self._bios_helper.start()  # the sensor helper starts with the first read_temps()

    def close(self) -> None:
        self._bios_helper.close()
        self._sensor_helper.close()

    def _bios(self, command_type: int, data: List[int], out: int = 0) -> List[int]:
        reply = self._bios_helper.ask({"op": "bios", "cmd": CMD_DEFAULT, "type": command_type, "data": data, "out": out},
                                      must=command_type != T_GET_FAN_LEVELS)  # that one is only for display
        rc, answer = reply.get("rc"), reply.get("data") or []
        if type(rc) is not int or not isinstance(answer, list) or not all(type(b) is int for b in answer):
            raise BackendError("bad answer from the helper: rc = %.50r, data = %.100r" % (rc, answer))
        if rc != 0:
            raise CommandRefused("BIOS command 0x%02X returned code %d" % (command_type, rc))
        return answer

    def _bios_bytes(self, command_type: int, data: List[int], out: int, count: int) -> List[int]:
        answer = self._bios(command_type, data, out)[:count]
        if len(answer) < count:
            raise BackendError("BIOS command 0x%02X returned no data" % command_type)
        return answer

    # -- Backend ----------------------------------------------------------------------------------
    def read_temps(self) -> Dict[str, float]:
        self._extra = {}  # nothing old in the log when this fails
        reply = self._sensor_helper.ask({"op": "sample"})
        temps, self._extra = _numbers(reply, "temps"), _numbers(reply, "extra")
        return temps

    def read_extra(self) -> Dict[str, float]:
        return {**memory_status(), **self._extra}

    def _unlock_fans(self) -> None:
        """Asking for the fan count makes this BIOS honour the fan commands that follow. Without it they return
        rc=0 and do nothing (docs/PROTOCOL.md, "Quirks"). Sent before every command: the BIOS forgets it."""
        if self.control_blocked:
            raise BackendError(self.control_blocked)
        self._bios(T_FAN_COUNT, [0, 0, 0, 0], 4)

    def set_fan_max(self, on: bool) -> None:
        """MAX = the BIOS max-fan flag. AUTO = flag off and custom levels cleared, else the levels stay pinned."""
        self._unlock_fans()
        self._max_flag = True  # until the BIOS has confirmed "off"
        self._bios(T_SET_MAX_FAN, [1 if on else 0, 0, 0, 0])
        self._max_flag = on
        if not on:
            self._bios(T_SET_FAN_LEVELS, [0xFF, 0xFF, 0, 0])

    def set_fan_rpm(self, rpm: int) -> None:
        if not RPM_MIN <= rpm <= RPM_MAX:
            raise BackendError("a fan speed must be %d-%d RPM, not %s" % (RPM_MIN, RPM_MAX, rpm))
        self._unlock_fans()
        if self._max_flag:  # the max-fan flag outranks the levels
            self._bios(T_SET_MAX_FAN, [0, 0, 0, 0])
            self._max_flag = False
        level = int(round(rpm / 100.0))
        self._bios(T_SET_FAN_LEVELS, [level, level, 0, 0])

    def read_fan_rpm(self) -> List[int]:
        return [b * 100 for b in self._bios_bytes(T_GET_FAN_LEVELS, [0, 0, 0, 0], 128, 2)]

    def restore_auto(self) -> None:
        """What OmenMon's "Auto" did, over the BIOS only: max off, custom speeds cleared, mode Default.
        Tried three times: it is the last command before the program ends."""
        for attempt in range(3):
            try:
                self.set_fan_max(False)
                self._bios(T_SET_FAN_MODE, [0xFF, FAN_MODE_DEFAULT, 0, 0])
                return
            except BackendError:
                if attempt == 2:
                    raise

    def info(self) -> Dict[str, object]:
        out: Dict[str, object] = {"backend": self.name, "board": self.board or "unknown"}
        try:
            out["fan_count"] = self._bios_bytes(T_FAN_COUNT, [0, 0, 0, 0], 4, 1)[0]
            out["bios_temperature_c"] = self._bios_bytes(T_TEMPERATURE, [1, 0, 0, 0], 4, 1)[0]
        except BackendError as exc:
            out["error"] = str(exc)
        return out
