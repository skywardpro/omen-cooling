"""Settings: built-in defaults, optionally overridden by a JSON file (see config.example.json)."""

import json
import os
from dataclasses import dataclass, field, fields
from typing import List

from . import paths
from .curve import CurveConfig
from .policy import PolicyConfig, check_number

SIZE_MAX = 64 * 1024  # bytes; a real file has a few hundred
DEFAULT_SENSORS = ["cpu.cpu_package", "gpunvidia.gpu_core"]


@dataclass(frozen=True)
class Config:
    policy: PolicyConfig = field(default_factory=PolicyConfig)
    curve: CurveConfig = field(default_factory=CurveConfig)  # off: two steps, automatic and full speed
    sensors: List[str] = field(default_factory=lambda: list(DEFAULT_SENSORS))  # sensors that drive the policy
    interval_s: float = 5.0   # sampling period
    resend_s: float = 30.0    # in MAX and on the curve, repeat the command this often
    keep_days: int = 60       # daily log files older than this are deleted (0 = keep everything)
    tray: bool = True         # show the tray icon (Windows)
    allow_untested_model: bool = False  # command the fans of a laptop nobody has tested; read when the program starts

    def __post_init__(self):
        # The firmware is reported to drop a manual fan speed after about 2 minutes, so both stay well below that.
        # Above 10 s of sampling one missed reading would already count as a stale temperature on the curve.
        check_number("interval_s", self.interval_s, 1, 10)
        check_number("resend_s", self.resend_s, 5, 60)
        check_number("keep_days", self.keep_days, 0, 3650, whole=True)
        for name in ("tray", "allow_untested_model"):
            if not isinstance(getattr(self, name), bool):
                raise ValueError("%s must be true or false" % name)
        if not (isinstance(self.sensors, list) and all(isinstance(s, str) and s for s in self.sensors)
                and any(s.startswith("cpu.") for s in self.sensors)):
            raise ValueError("sensors must be a list of names with at least one cpu.* sensor")


def _read(path: str) -> dict:
    with open(path, "rb") as f:
        data = f.read(SIZE_MAX + 1)
    if len(data) > SIZE_MAX:
        raise ValueError("the config file is larger than %d KB" % (SIZE_MAX // 1024))
    try:
        raw = json.loads(data.decode("utf-8-sig"))  # Windows PowerShell and some editors add a BOM
    except RecursionError:
        raise ValueError("the config file is nested too deeply")
    if not isinstance(raw, dict):
        raise ValueError("the config file must hold a JSON object {...}")
    return raw


def load(path: str = None) -> Config:
    """Read a JSON file, by default the user's own one if there is one. Unknown keys are an error, so a typo does not
    silently change the behaviour."""
    if path is None:
        path = paths.config_path()
        if not os.path.exists(path):
            return Config()
    raw = _read(path)
    policy_raw = raw.pop("policy", {})
    curve_raw = raw.pop("curve", {})
    for name, part in (("policy", policy_raw), ("curve", curve_raw)):
        if not isinstance(part, dict):
            raise ValueError("%s must be a JSON object {...}" % name)
    allowed = {f.name for f in fields(Config)} - {"policy", "curve"}
    unknown = set(raw) - allowed
    if unknown:
        raise ValueError("unknown config keys: %s" % ", ".join(sorted(unknown)))
    try:
        return Config(policy=PolicyConfig(**policy_raw), curve=CurveConfig(**curve_raw), **raw)
    except (TypeError, OverflowError) as exc:  # an unknown key or an impossible value inside "policy" or "curve"
        raise ValueError(str(exc))


def update(path: str, policy: dict = None, base: dict = None, **top) -> Config:
    """Change keys in the JSON file, keep the rest as the user wrote it, and return the new settings.

    The result is validated before it replaces the file, so a bad value cannot break a running program. A file that
    is no JSON object is kept as `<path>.bak` and a new one is written. With `base` the file is not read: the
    caller has kept a copy of a damaged file and passes what could be saved from it."""
    raw, unreadable = dict(base or {}), False
    if base is None and os.path.exists(path):
        try:
            raw = _read(path)
        except ValueError:
            unreadable = True
    if policy:
        if not isinstance(raw.setdefault("policy", {}), dict):
            raise ValueError("policy must be a JSON object {...}")
        raw["policy"].update(policy)
    raw.update(top)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(raw, f, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())  # a power cut must not leave an empty file in place of the settings
        cfg = load(tmp)  # raises ValueError on anything load() would reject
        if unreadable:
            os.replace(path, path + ".bak")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    return cfg


def make_reloader(path: str):
    """Return a function that gives a new Config when the file's content changed since the last call, else None.

    Compares content, not the modification time: file times are coarse and two saves can share one.
    No hash: `hashlib` starts OpenSSL, which loads a DLL named by a variable the user can set (OPENSSL_CONF).
    The file is a few hundred bytes, so reading it every sample costs nothing.
    A changed but unusable file makes it raise ValueError, once per content: the caller keeps the running settings.
    A file that cannot be read makes it raise OSError until it can."""

    def signature():
        try:
            with open(path, "rb") as f:
                return f.read(SIZE_MAX + 1)
        except OSError:
            return None

    last = signature()

    def reload():
        nonlocal last
        now = signature()
        if now == last:
            return None
        last = None  # not read yet: a file that is locked right now is tried again next time
        if now is None:
            return None  # the file disappeared: keep what is running
        try:
            cfg = load(path)
        except ValueError:
            last = now  # read, and no good
            raise
        last = now
        return cfg

    return reload
