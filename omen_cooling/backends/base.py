"""The only thing the rest of the program knows about the hardware.

A backend turns the platform's mechanisms into three operations. Windows and Linux differ only here.
Add a platform by implementing this class and registering it in backends/__init__.py.
"""

from typing import Dict, List


class BackendError(Exception):
    """A hardware operation failed (BIOS refused, helper died, sensor unavailable). The only exception a backend raises."""


class CommandRefused(BackendError):
    """The firmware answered and said no, as opposed to not answering. Repeating the command will not help."""


class Backend:
    name = "base"
    control_blocked = ""    # why this machine's fans must not be commanded; empty = they may be. Reading still works
    supports_speed = False  # True when set_fan_rpm works; the fan curve needs it

    def open(self) -> None:
        """Acquire resources (helper process, handles) without waiting for them to be ready; the first request that
        needs them reports a problem. Raise BackendError if they cannot be started at all."""

    def close(self) -> None:
        """Release resources. Must be safe to call twice and after a failed open()."""

    def read_temps(self) -> Dict[str, float]:
        """Return all available temperatures in degrees Celsius, keyed by a stable lowercase name,
        for example "cpu.cpu_package" or "gpunvidia.gpu_core". Sensors that cannot be read are omitted.
        Raise BackendError when there is no answer at all."""
        raise NotImplementedError

    def read_extra(self) -> Dict[str, float]:
        """Optional values worth logging but not used for control (power in W, load in %), keyed like
        "power.cpu.cpu_package". Belongs to the last read_temps(). Must not wait for hardware and must not raise."""
        return {}

    def set_fan_max(self, on: bool) -> None:
        """Switch the firmware's maximum fan speed mode on or off. Raise BackendError on failure.

        The call is idempotent, so the controller may repeat it. Do not read the state back to
        decide anything: on the OMEN 16-wf0xxx the BIOS read-back of this mode is unreliable
        (see docs/PROTOCOL.md)."""
        raise NotImplementedError

    def set_fan_rpm(self, rpm: int) -> None:
        """Run all fans at about this speed until told otherwise. The controller repeats it every resend_s."""
        raise BackendError("this backend cannot set a fan speed")

    def read_fan_rpm(self) -> List[int]:
        """Fan speeds as the firmware reports them, for display and the log. Raise BackendError when the reading
        fails; empty only on a platform that never reports speeds."""
        return []

    def restore_auto(self) -> None:
        """Hand the fans completely back to the firmware: max mode off and any fan speed set by
        another program cleared. The default is just max mode off; backends override it when they can do more."""
        self.set_fan_max(False)

    def info(self) -> Dict[str, object]:
        """Free-form facts for `status` and the log header (model, fan count, ...)."""
        return {}
