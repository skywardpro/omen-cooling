"""Fan policy: decides when to switch the BIOS "max fan" mode on and off.

Pure logic: no hardware, no clock, no I/O. The caller passes the temperature and the current time,
which makes it testable and the same on every platform. See docs/ARCHITECTURE.md.

Rules, in order of priority:
1. Hard limit: temperature >= hard_c  -> MAX at once, regardless of any dwell time.
2. Fail-safe: no valid temperature for `failsafe_misses` samples in a row -> MAX.
3. AUTO -> MAX when temperature >= on_c and the policy has been in AUTO for at least min_off_s.
4. MAX -> AUTO when temperature <= off_c and the policy has been in MAX for at least min_on_s.
   (Never leaves MAX while the temperature is unknown.)
The gap between on_c and off_c is the hysteresis; min_on_s / min_off_s stop rapid toggling.
"""

from dataclasses import dataclass
from enum import Enum
from typing import Optional


HARD_MAX_C = 95  # the emergency limit cannot be switched off by setting it out of reach
HARD_RELEASE_C = 5.0  # full speed for safety ends only this far below the emergency limit


def check_number(name: str, value, low: float, high: float, whole: bool = False) -> None:
    """The one check for numbers from the settings file. NaN and infinity fail the range; true is not a number."""
    kinds = int if whole else (int, float)
    if isinstance(value, bool) or not isinstance(value, kinds) or not low <= value <= high:
        raise ValueError("%s must be a %snumber from %g to %g, got %.40r"
                         % (name, "whole " if whole else "", low, high, value))


class FanState(Enum):
    AUTO = "auto"  # the BIOS decides (its own fan curve)
    MAX = "max"    # the BIOS runs the fans at full speed
    CURVE = "curve"  # this program sets the speed (curve.py)


@dataclass(frozen=True)
class PolicyConfig:
    on_c: float = 85.0           # switch to MAX at or above this temperature
    off_c: float = 75.0          # switch back to AUTO at or below this temperature
    hard_c: float = 92.0         # MAX immediately at or above this temperature, ignoring dwell times
    min_on_s: float = 60.0       # stay in MAX at least this long
    min_off_s: float = 30.0      # stay in AUTO at least this long before going to MAX again
    failsafe_misses: int = 3     # consecutive samples without a temperature that force MAX

    def __post_init__(self):
        for name in ("on_c", "off_c", "hard_c"):
            check_number(name, getattr(self, name), 0, HARD_MAX_C)
        if not 0 < self.off_c < self.on_c < self.hard_c:
            raise ValueError("need 0 < off_c < on_c < hard_c, got %r < %r < %r" % (self.off_c, self.on_c, self.hard_c))
        check_number("min_on_s", self.min_on_s, 0, 600)
        check_number("min_off_s", self.min_off_s, 0, 600)
        check_number("failsafe_misses", self.failsafe_misses, 1, 10, whole=True)


class Policy:
    """Hysteresis state machine. Call step() once per sample."""

    def __init__(self, config: PolicyConfig, now: float = 0.0, state: FanState = FanState.AUTO):
        self.config = config
        self.state = state
        self.since = now      # when the current state was entered
        self.misses = 0       # consecutive samples without a temperature
        self.reason = "start"  # why the last transition happened (for the log)

    def step(self, temp: Optional[float], now: float, next_in: float = 0.0) -> FanState:
        """`next_in` matters to the curve only (curve.py)."""
        cfg = self.config

        if temp is None:
            self.misses += 1
            if self.misses >= cfg.failsafe_misses:
                self._enter(FanState.MAX, now, "failsafe: no temperature")
            return self.state
        self.misses = 0

        if temp >= cfg.hard_c:
            self._enter(FanState.MAX, now, "hard limit %.0f" % cfg.hard_c)
        elif self.state is FanState.AUTO:
            if temp >= cfg.on_c and now - self.since >= cfg.min_off_s:
                self._enter(FanState.MAX, now, "temp >= %.0f" % cfg.on_c)
        else:  # MAX
            if temp <= cfg.off_c and now - self.since >= cfg.min_on_s:
                self._enter(FanState.AUTO, now, "temp <= %.0f" % cfg.off_c)
        return self.state

    def force(self, state: FanState, now: float, reason: str) -> None:
        """Adopt a state decided elsewhere (manual override), so the policy continues from it.
        Missed samples stay counted: the sensor fail-safe must work under an override too."""
        self._enter(state, now, reason)

    def safety_max(self, temp: Optional[float], full: bool = False) -> bool:
        """True when a safety rule (hard limit, fail-safe) demands MAX whatever anyone asked for. `full`: the
        fans were at full speed before this sample; then they stay there until the temperature is known and
        HARD_RELEASE_C below the limit."""
        if temp is None:
            return full or self.misses >= self.config.failsafe_misses
        return temp >= self.config.hard_c or (full and temp > self.config.hard_c - HARD_RELEASE_C)

    def _enter(self, state: FanState, now: float, reason: str) -> None:
        if state is not self.state:
            self.state = state
            self.since = now
            self.reason = reason
