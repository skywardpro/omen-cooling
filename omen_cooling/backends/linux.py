"""Linux backend. Temperatures work in principle; fan control is NOT implemented and NOT tested.

Written ahead of a possible move to Linux so the interface stays honest. Nothing here has run on the
OMEN 16-wf0xxx. What is known and what must be checked on the machine is listed in docs/LINUX.md.
"""

import glob
import os
import subprocess
from typing import Dict

from .base import Backend, BackendError


class LinuxBackend(Backend):
    name = "linux"
    control_blocked = "fan control is not implemented for Linux yet (see docs/LINUX.md)"

    def read_temps(self) -> Dict[str, float]:
        temps: Dict[str, float] = {}
        # CPU: the coretemp hwmon exposes "Package id 0". Mapped to the same key the Windows backend uses.
        for hwmon in glob.glob("/sys/class/hwmon/hwmon*"):
            try:
                with open(os.path.join(hwmon, "name")) as f:
                    chip = f.read().strip()
                if chip != "coretemp":
                    continue
                for label_file in glob.glob(os.path.join(hwmon, "temp*_label")):
                    with open(label_file) as f:
                        label = f.read().strip()
                    if label == "Package id 0":
                        with open(label_file.replace("_label", "_input")) as f:
                            temps["cpu.cpu_package"] = int(f.read()) / 1000.0
            except (OSError, ValueError):
                continue
        # NVIDIA GPU core via nvidia-smi (also used on Windows installs without LibreHardwareMonitor).
        try:
            out = subprocess.run(["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=10, check=True).stdout.strip()
            temps["gpunvidia.gpu_core"] = float(out.splitlines()[0])
        except (OSError, subprocess.SubprocessError, ValueError, IndexError):
            pass
        return temps

    def set_fan_max(self, on: bool) -> None:
        raise BackendError(self.control_blocked)
