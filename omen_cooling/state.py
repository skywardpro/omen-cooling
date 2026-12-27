"""State shared between the control loop and user interfaces (tray, later maybe others).

The loop writes `Status` and reads `Control`; a UI thread does the opposite. Plain attribute reads and
writes of small values are atomic in CPython, so no lock is needed for this use.
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional

# Control.mode values
POLICY = "policy"  # the policy decides (normal operation)
MAX = "max"        # the user forces maximum fans
AUTO = "auto"      # the user forces the BIOS fan curve (safety rules still apply)
MODES = (POLICY, MAX, AUTO)

TITLE = "Omen-Cooling"  # of the window; the tray finds it by this, without loading tkinter


TEXT_MAX = 300


def short(text: str) -> str:
    """Error and warning texts go into every row of the log: a huge key in the settings must not fill the disk."""
    return text if len(text) <= TEXT_MAX else text[:TEXT_MAX - 3] + "..."


class Control:
    """Manual override, set from a UI thread, read by the loop once per sample."""

    def __init__(self) -> None:
        self.mode = POLICY

    def set(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError("mode must be one of %s" % (MODES,))
        self.mode = mode


@dataclass
class Status:
    """Latest sample, written by the loop."""
    temp: Optional[float] = None   # control temperature, None if unknown
    state: str = "starting"        # what the loop wants: "auto", "curve" or "max"
    applied: str = ""              # what the BIOS last accepted
    mode: str = POLICY             # Control.mode at the last sample
    blocked: str = ""              # why this machine's fans are not commanded at all; empty = they are
    error: str = ""                # last error text, empty when the sample was clean
    warning: str = ""              # something is wrong but the fans are controlled: a sensor, the log, the settings
    target_rpm: Optional[int] = None  # speed asked for while the state is "curve"
    fans: List[int] = field(default_factory=list)  # speeds the firmware reports, RPM; empty if unknown
    temps: Dict[str, float] = field(default_factory=dict)  # every sensor reading of the sample
    settings: dict = field(default_factory=dict)  # the settings in use, so a window can see its save arrive
