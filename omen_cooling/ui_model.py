"""What the window shows and edits, without tkinter: live.json, the draft of the settings, edits of the curve."""

import dataclasses
import itertools
import json
import math
import os
import time
from typing import Dict, List, Optional, Tuple

from . import config as config_mod
from .curve import POINTS_MAX, POINTS_MIN, RPM_MAX, RPM_MIN, TEMP_MAX, TEMP_MIN, CurveConfig
from .messages import plain
from .policy import PolicyConfig

LIVE_MAX_AGE_S = 60
TIME_MAX = 4e9  # seconds since 1970; far beyond this time.localtime() fails
MAIN_SENSORS = ("cpu.cpu_package", "cpu.core_max", "gpunvidia.gpu_core", "gpunvidia.gpu_hot_spot")

# key: (section of the file, what the field is called in a sentence, lowest, highest, whole number)
FIELDS = {
    "on_c": ("policy", "Full speed from", 1, 95, False),
    "off_c": ("policy", "Back to BIOS at", 1, 95, False),
    "min_off_s": ("policy", "Stay in BIOS at least", 0, 600, False),
    "hard_c": ("policy", "Emergency: full speed from", 1, 95, False),
    "min_on_s": ("policy", "Then hold at least", 0, 600, False),
    "failsafe_misses": ("policy", "Missed readings to full speed", 1, 10, True),
    "interval_s": ("top", "Read temperature every", 1, 10, False),
    "resend_s": ("top", "Repeat fan command every", 5, 60, False),
}


# -- live.json -------------------------------------------------------------------------------------
def _number(value) -> Optional[float]:
    try:
        ok = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
        return float(value) if ok else None
    except OverflowError:  # a whole number too large for a float
        return None


def read_live(path: str, now: float = None) -> Tuple[str, dict]:
    """("ok" | "missing" | "stale" | "broken", data). The data is cleaned: wrong types are dropped."""
    now = time.time() if now is None else now
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        stamp = _number(raw["time"])
        if stamp is None or not 0 <= stamp < TIME_MAX:  # no clock shows it
            return "broken", {}
    except FileNotFoundError:
        return "missing", {}
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return "broken", {}
    temps = raw.get("temps") if isinstance(raw.get("temps"), dict) else {}
    fans = raw.get("fans") if isinstance(raw.get("fans"), list) else []
    data = {"time": stamp, "temp": _number(raw.get("temp")), "target": _number(raw.get("target")),
            "temps": {str(k): _number(v) for k, v in temps.items()},
            "fans": [int(v) for v in map(_number, fans) if v is not None],
            "settings": raw.get("settings") if isinstance(raw.get("settings"), dict) else None}
    for key in ("state", "mode", "error", "warning", "blocked"):
        data[key] = raw[key] if isinstance(raw.get(key), str) else ""
    return ("stale" if now - stamp > LIVE_MAX_AGE_S else "ok"), data


def headline(kind: str, data: dict) -> Tuple[str, str, str, str]:
    """(temperature, fan speeds, state in bold, its detail) for the top of the window."""
    if kind != "ok":
        detail = {"missing": "start the OmenCooling task or sign in again", "broken": "live.json cannot be read",
                  "stale": "last reading at %s" % time.strftime("%H:%M:%S", time.localtime(data.get("time", 0)))}[kind]
        return "-- °C", "-- RPM", "Not running" if kind != "broken" else "No readings", detail
    temp = "-- °C" if data["temp"] is None else "%.0f °C" % data["temp"]
    fans = " / ".join("%d" % f for f in data["fans"]) + " RPM" if data["fans"] else "-- RPM"
    state, mode, target = data["state"], data["mode"], data["target"]
    if data["blocked"]:
        return temp, fans, "BIOS controls the fans", "not controlled on this laptop"
    if mode == "max":
        return temp, fans, "Forced by you: full speed", "change it in the tray menu"
    if mode == "auto":
        why = "no reading" if data["temp"] is None else "too hot"
        return temp, fans, "Forced by you: BIOS", "full speed: " + why if state == "max" else "change it in the tray menu"
    if state == "curve":
        return temp, fans, "Fan curve", "" if target is None else "target %.0f RPM" % target
    if state == "max":
        return temp, fans, "Full speed", ""
    if state == "auto":
        return temp, fans, "BIOS controls the fans", ""
    return temp, fans, "Starting", ""


def problem(kind: str, data: dict) -> Tuple[str, str]:
    """("error" | "warning" | "", sentence) from a fresh reading."""
    if kind != "ok":
        return "", ""
    if data["error"]:
        return "error", plain(data["error"], bool(data["blocked"]))
    if data["blocked"]:
        return "warning", "This laptop model is not tested: the program only reads. See the README."
    if data["warning"]:
        return "warning", plain(data["warning"])
    return "", ""


def as_settings(cfg: config_mod.Config) -> dict:
    """A config in the form live.json carries it."""
    return json.loads(json.dumps(dataclasses.asdict(cfg)))


def saved_message(saved: dict, saved_at: float, kind: str, data: dict, applied_at: Optional[float]) -> Tuple[str, Optional[float]]:
    """The line under the buttons after Save, and the time the program was first seen running these settings."""
    if applied_at is None and kind == "ok" and data["settings"] == saved and data["time"] >= saved_at:
        applied_at = data["time"]
    if applied_at is not None:
        return "✓ Saved. The program applied it at %s." % time.strftime("%H:%M:%S", time.localtime(applied_at)), applied_at
    if kind != "ok":
        return "Saved. The program is not running.", None
    if data["settings"] is None:  # a program from before the window could be told
        return "Saved. This version of the program does not confirm it.", None
    if time.time() - saved_at > 30:
        return "Saved, but the program has not applied it.", None
    return "Saved. Waiting for the program…", None


# -- sensors ---------------------------------------------------------------------------------------
def sensor_label(name: str) -> str:
    hardware, _, sensor = name.partition(".")
    words = sensor.replace("_", " ").strip()
    prefix = "GPU" if hardware.startswith("gpu") else "CPU" if hardware == "cpu" else hardware
    if words.lower().startswith(prefix.lower()):
        words = words[len(prefix):].strip()
    return ("%s %s" % (prefix, words)).strip()


def sensor_lists(configured: List[str], temps: Dict[str, object]) -> Tuple[List[str], List[str]]:
    """(shown as checkboxes, offered under "More sensors"): the usual ones and the ticked ones are shown."""
    shown = [s for s in MAIN_SENSORS if s in temps or s in configured]
    shown += [s for s in configured if s not in shown]
    if not any(s.startswith("cpu.") for s in shown):
        shown += sorted(s for s in temps if s.startswith("cpu."))[:1] or ["cpu.cpu_package"]
    return shown, sorted(s for s in temps if s not in shown)


# -- the draft of the settings ---------------------------------------------------------------------
def _text(value: float) -> str:
    return "%d" % value if float(value) == int(value) else "%s" % value


class Draft:
    """What is in the window and not yet saved. Fields are kept as typed."""

    def __init__(self, cfg: config_mod.Config):
        self.fields = {k: _text(getattr(cfg.policy if where == "policy" else cfg, k))
                       for k, (where, *_) in FIELDS.items()}
        self.enabled = cfg.curve.enabled
        self.points = [[int(t), int(r)] for t, r in cfg.curve.points]
        self.sensors = list(cfg.sensors)
        self._clean = self._snapshot()

    def _snapshot(self):
        return (dict(self.fields), self.enabled, [list(p) for p in self.points], sorted(self.sensors))

    @property
    def dirty(self) -> bool:
        return self._snapshot() != self._clean

    def saved(self) -> None:
        self._clean = self._snapshot()

    def value(self, key: str) -> Optional[float]:
        try:
            return _number(float(self.fields[key].strip().replace(",", ".")))
        except ValueError:
            return None

    def errors(self) -> Dict[str, str]:
        """field (or "sensors", "curve") -> one sentence in the words of the window."""
        out, values = {}, {}
        for key, (_, label, low, high, whole) in FIELDS.items():
            value = self.value(key)
            if value is None:
                out[key] = '"%s" must be a number.' % label
            elif not low <= value <= high or (whole and value != int(value)):
                out[key] = '"%s" must be %sfrom %d to %d.' % (label, "a whole number " if whole else "", low, high)
            else:
                values[key] = value
        if "off_c" in values and "on_c" in values and not values["off_c"] < values["on_c"]:
            out["off_c"] = '"Back to BIOS at" must be below "Full speed from".'
        if "on_c" in values and "hard_c" in values and not values["on_c"] < values["hard_c"]:
            out["hard_c"] = '"Emergency: full speed from" must be above "Full speed from" (%s °C).' % _text(values["on_c"])
        if not any(s.startswith("cpu.") for s in self.sensors):
            out["sensors"] = "Tick at least one CPU sensor."
        try:
            CurveConfig(self.enabled, tuple(map(tuple, self.points)))
        except ValueError as exc:
            out["curve"] = str(exc)
        return out

    def save(self, path: str, base: dict = None) -> config_mod.Config:
        """Write everything at once. Call only without errors(); may raise OSError or ValueError."""
        policy, top = {}, {}
        for key, (where, *_) in FIELDS.items():
            value = self.value(key)
            (policy if where == "policy" else top)[key] = int(value) if value == int(value) else value
        cfg = config_mod.update(path, policy=policy, base=base, sensors=list(self.sensors),
                                curve={"enabled": self.enabled, "points": [list(p) for p in self.points]}, **top)
        self.saved()
        return cfg


# -- the settings file -----------------------------------------------------------------------------
UNREADABLE = "unreadable"  # there is a file, but it could not be opened


def read_file(path: str, tries: int = 5, pause: float = 0.1) -> Tuple[object, str]:
    """(content, "") of the file; content is None when there is none, UNREADABLE with the reason when it cannot
    be opened. An editor or a virus scanner may hold it for a moment, hence the tries."""
    why = ""
    for attempt in range(tries):
        if attempt:
            time.sleep(pause)
        try:
            with open(path, "rb") as f:
                return f.read(), ""
        except FileNotFoundError:
            return None, ""
        except OSError as exc:
            why = exc.strerror or str(exc)
    return UNREADABLE, why


def _fits(policy=None, curve=None, **top) -> bool:
    try:
        config_mod.Config(policy=PolicyConfig(**(policy or {})), curve=CurveConfig(**(curve or {})), **top)
        return True
    except (TypeError, ValueError, OverflowError):
        return False


def salvage(data: bytes) -> Tuple[dict, List[str]]:
    """(what can be kept of a damaged file, the names of what cannot). No names: nothing in it can be read."""
    try:
        if len(data) > config_mod.SIZE_MAX:
            return {}, []
        raw = json.loads(data.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        return {}, []
    if not isinstance(raw, dict):
        return {}, []
    good, bad = {}, []
    for key, value in raw.items():
        if key not in ("policy", "curve"):
            if _fits(**{key: value}):
                good[key] = value
            else:
                bad.append(key)
        elif not isinstance(value, dict):
            bad.append(key)
        else:  # the values of a section depend on each other: keep the most that are valid together
            alone = {f.name for f in dataclasses.fields(PolicyConfig if key == "policy" else CurveConfig)}
            known = [n for n in value if n in alone]
            for size in range(len(known), -1, -1):
                kept = next((c for c in itertools.combinations(known, size)
                             if _fits(**{key: {n: value[n] for n in c}})), None)
                if kept is not None:
                    break
            good[key] = {n: value[n] for n in kept}
            bad += ["%s.%s" % (key, n) for n in value if n not in kept]
    return good, bad


@dataclasses.dataclass
class Loaded:
    cfg: config_mod.Config
    disk: object                 # the file as it was read: bytes, None or UNREADABLE
    base: Optional[dict] = None  # set for a damaged file: what is kept of it
    problem: str = ""            # for the banner, without what Save will do


def _why(exc: ValueError) -> str:
    if isinstance(exc, json.JSONDecodeError):
        return "the mistake is in line %d" % exc.lineno
    if isinstance(exc, UnicodeDecodeError):
        return "it is not a UTF-8 text file"
    return str(exc)[:120]


def load_settings(path: str) -> Loaded:
    disk, why = read_file(path)
    if disk is None:
        return Loaded(config_mod.Config(), None)
    if disk != UNREADABLE:
        try:
            return Loaded(config_mod.load(path), disk)
        except ValueError as exc:
            base, bad = salvage(disk)
            cfg = config_mod.Config(
                policy=PolicyConfig(**base.get("policy", {})), curve=CurveConfig(**base.get("curve", {})),
                **{k: v for k, v in base.items() if k not in ("policy", "curve")})
            if bad:
                names = ", ".join(bad)
                problem = "config.json has mistakes in: %s. Defaults are shown for these." % (
                    names if len(names) <= 120 else names[:117] + "...")
            else:
                problem = "config.json could not be read: %s. Defaults are shown." % _why(exc)
            return Loaded(cfg, disk, base, problem)
        except OSError as exc:
            why = exc.strerror or str(exc)
    return Loaded(config_mod.Config(), UNREADABLE, None,
                  "config.json cannot be opened: %s. Defaults are shown; nothing is saved until it can be read." % why)


def copy_name(path: str, data: bytes) -> str:
    """Where `data` will be kept: config.json.bak, then .bak2, .bak3… An earlier copy is never written over."""
    for i in itertools.count(1):
        name = path + (".bak" if i == 1 else ".bak%d" % i)
        if not os.path.lexists(name) or read_file(name, tries=1)[0] == data:
            return name


def keep_copy(path: str, data: bytes) -> str:
    """Keep `data`, the content of the file at `path`, beside it. May raise OSError."""
    name = copy_name(path, data)
    if not os.path.lexists(name):
        with open(name, "xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
    return name


# -- edits of the curve ----------------------------------------------------------------------------
def _valid(points) -> bool:
    try:
        CurveConfig(True, tuple(map(tuple, points)))
        return True
    except ValueError:
        return False


def move_point(points: List[List[int]], i: int, temp: float, rpm: float) -> List[List[int]]:
    """Point `i` as near (temp, rpm) as the curve stays valid: between its neighbours and above the floor."""
    before = points[i - 1] if i > 0 else (TEMP_MIN - 1, RPM_MIN)
    after = points[i + 1] if i + 1 < len(points) else (TEMP_MAX + 1, RPM_MAX)
    temp = int(min(max(round(temp), before[0] + 1), after[0] - 1))
    rpm = int(min(max(round(rpm / 100.0) * 100, before[1]), after[1]))
    for t in (temp, points[i][0]):  # if this temperature cannot be valid, keep the old one
        for r in range(rpm, int(after[1]) + 1, 100):  # raise the speed until the floor is met
            moved = points[:i] + [[t, r]] + points[i + 1:]
            if _valid(moved):
                return moved
    return points


def add_point(points, temp: int = None, rpm: int = None, after: int = None) -> Tuple[List[List[int]], Optional[int], str]:
    """(points, index of the new one, why nothing was added). Without a temperature: halfway after point `after`."""
    if len(points) >= POINTS_MAX:
        return points, None, "At most %d points." % POINTS_MAX
    if temp is None:
        i = min(max(after or 0, 0), len(points) - 1)
        if i == len(points) - 1:
            i -= 1
        temp = (points[i][0] + points[i + 1][0]) // 2
        rpm = int(round((points[i][1] + points[i + 1][1]) / 200.0)) * 100
    if not TEMP_MIN <= temp <= TEMP_MAX:
        return points, None, "Points go from %d to %d °C." % (TEMP_MIN, TEMP_MAX)
    if any(p[0] == temp for p in points):
        return points, None, "There is already a point at %d °C." % temp
    i = sum(1 for p in points if p[0] < temp)
    low = points[i - 1][1] if i > 0 else RPM_MIN
    high = points[i][1] if i < len(points) else RPM_MAX
    for r in range(int(min(max(round(rpm / 100.0) * 100, low), high)), int(high) + 1, 100):
        added = points[:i] + [[int(temp), r]] + points[i:]
        if _valid(added):
            return added, i, ""
    return points, None, "A point there would make the curve too slow when hot."


def remove_point(points, i: int) -> Tuple[List[List[int]], str]:
    if len(points) <= POINTS_MIN:
        return points, "At least %d points are needed." % POINTS_MIN
    left = points[:i] + points[i + 1:]
    if not _valid(left):
        return points, "Without this point the curve is too slow when hot."
    return left, ""


def short_path(path: str) -> str:
    return os.path.join("…", os.path.basename(os.path.dirname(path)), os.path.basename(path))
