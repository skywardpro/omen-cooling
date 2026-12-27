"""Fan curve: temperature -> fan speed. Pure logic like policy.py: no hardware, no clock, no I/O.

Rules, in order of priority:
1. Temperature >= hard_c -> MAX at once; back only below hard_c - HARD_RELEASE_C and after min_on_s.
2. No valid temperature for `failsafe_misses` samples in a row -> MAX. On the curve also when the last valid
   temperature is STALE_S old: a fixed speed must not outlive the measurement it was chosen for.
3. Smoothed temperature at or above the first point -> CURVE, speed interpolated between the points.
4. Smoothed temperature FIRST_POINT_GAP_C below the first point -> AUTO (the BIOS curve).

CPU temperature jumps by 10 °C within seconds. It is smoothed with a short time constant upwards and a long
one downwards, and speed changes below STEP_RPM are skipped: the fans follow heat quickly and calm down slowly.
"""

import math
from dataclasses import dataclass
from typing import Optional, Tuple

from .policy import HARD_RELEASE_C, FanState, Policy, PolicyConfig

RPM_MIN, RPM_MAX = 1500, 6000     # what may be asked for on the curve; MAX mode can go higher
TEMP_MIN, TEMP_MAX = 30, 100
POINTS_MIN, POINTS_MAX = 2, 8
RISE_S, FALL_S = 6.0, 40.0        # smoothing time constants
STEP_RPM = 200
FIRST_POINT_GAP_C = 3.0
STALE_S = 15.0
# The lowest speed a curve may ask for at these temperatures (straight lines in between, flat above the last).
# Below the first point of a curve the BIOS decides, so the floor does not apply there.
FLOOR = ((70, 2800), (85, 4000))  # which is 3600 RPM at 80 °C

PRESETS = {
    "Quiet": ((60, 2800), (70, 3600), (80, 4600), (88, 6000)),
    "Balanced": ((55, 3000), (65, 3800), (75, 4800), (85, 6000)),
    "Cool": ((50, 3400), (60, 4400), (70, 5400), (78, 6000)),
}


def _interpolate(points, temp: float) -> float:
    """Straight lines between (temperature, rpm) points, flat outside them."""
    if temp <= points[0][0]:
        return points[0][1]
    for (t1, r1), (t2, r2) in zip(points, points[1:]):
        if temp <= t2:
            return r1 + (r2 - r1) * (temp - t1) / (t2 - t1)
    return points[-1][1]


@dataclass(frozen=True)
class CurveConfig:
    enabled: bool = False
    points: Tuple[Tuple[float, float], ...] = PRESETS["Balanced"]

    def __post_init__(self):
        if not isinstance(self.enabled, bool):
            raise ValueError("curve: enabled must be true or false")
        try:
            points = tuple((float(t), float(r)) for t, r in self.points)
        except (TypeError, ValueError):
            raise ValueError("curve: points must be a list of [temperature, rpm] pairs")
        if not POINTS_MIN <= len(points) <= POINTS_MAX:
            raise ValueError("curve: need %d to %d points" % (POINTS_MIN, POINTS_MAX))
        for t, r in points:
            if not (TEMP_MIN <= t <= TEMP_MAX and RPM_MIN <= r <= RPM_MAX):
                raise ValueError("curve: point %g °C / %g RPM is outside %d-%d °C, %d-%d RPM"
                                 % (t, r, TEMP_MIN, TEMP_MAX, RPM_MIN, RPM_MAX))
        for (t1, r1), (t2, r2) in zip(points, points[1:]):
            if t2 <= t1:
                raise ValueError("curve: temperatures must increase from point to point")
            if r2 < r1:
                raise ValueError("curve: a hotter point must not have a lower speed")
        object.__setattr__(self, "points", points)
        # Both lines bend only at their own points, so checking those is enough to find any dip.
        for temp in sorted({t for t, _ in FLOOR} | {t for t, _ in points}):
            lowest = _interpolate(FLOOR, temp)
            if temp >= max(points[0][0], FLOOR[0][0]) and self.rpm_at(temp) < lowest - 0.5:
                raise ValueError("curve: at %g °C the speed must be at least %d RPM" % (temp, round(lowest)))

    def rpm_at(self, temp: float) -> float:
        return _interpolate(self.points, temp)


class CurvePolicy:
    """Same interface as policy.Policy; `rpm` holds the wanted speed while the state is CURVE."""

    def __init__(self, config: PolicyConfig, curve: CurveConfig, now: float = 0.0):
        self.config, self.curve = config, curve
        self.state = FanState.AUTO
        self.since = now
        self.misses = 0
        self.reason = "start"
        self.rpm: Optional[int] = None
        self.smooth: Optional[float] = None
        self._last = now

    def step(self, temp: Optional[float], now: float, next_in: float = 0.0) -> FanState:
        """`next_in`: seconds until the next sample can arrive, so that STALE_S holds at any sampling period."""
        cfg = self.config
        if temp is None:
            self.misses += 1
            age = now - self._last
            stale = self.state is FanState.CURVE and (age >= STALE_S or age + next_in > STALE_S)
            if stale or self.misses >= cfg.failsafe_misses:
                self._enter(FanState.MAX, now, "failsafe: no temperature")
            return self.state
        self.misses = 0

        if self.smooth is None:
            self.smooth = temp
        else:
            tau = RISE_S if temp > self.smooth else FALL_S
            self.smooth += (temp - self.smooth) * (1 - math.exp(-max(0.0, now - self._last) / tau))
        self._last = now

        if temp >= cfg.hard_c:
            self._enter(FanState.MAX, now, "hard limit %.0f" % cfg.hard_c)
            return self.state
        if self.state is FanState.MAX and (temp > cfg.hard_c - HARD_RELEASE_C or now - self.since < cfg.min_on_s):
            return self.state

        first = self.curve.points[0][0]
        if self.smooth >= first or (self.state is not FanState.AUTO and self.smooth >= first - FIRST_POINT_GAP_C):
            self._enter(FanState.CURVE, now, "curve")
            self._update_rpm()
        else:
            self._enter(FanState.AUTO, now, "below the curve")
        return self.state

    def _update_rpm(self) -> None:
        wanted = int(round(self.curve.rpm_at(self.smooth) / 100.0)) * 100
        ends = (self.curve.points[0][1], self.curve.points[-1][1])
        if self.rpm is None or abs(wanted - self.rpm) >= STEP_RPM or wanted in ends:
            self.rpm = wanted

    def force(self, state: FanState, now: float, reason: str) -> None:
        self._enter(state, now, reason)

    safety_max = Policy.safety_max  # the same rule in both policies

    def _enter(self, state: FanState, now: float, reason: str) -> None:
        if state is not self.state:
            self.state, self.since, self.reason = state, now, reason
            self.rpm = None
