# Linux

Fan control on Linux is **not implemented**, and nothing here has run on real hardware.

## What the code has

[backends/linux.py](../omen_cooling/backends/linux.py) reads the CPU package temperature from the Intel `coretemp` hwmon and the GPU temperature from `nvidia-smi`, under the same names as on Windows. It sets `control_blocked`, so no fan command is sent. There is no tray icon and no installer.

## What is known about the kernel driver

- The mainline `hp-wmi` driver lists board 8BAB (read 2026-12-26), first proposed in a [patch of February 2026](https://lkml.iu.edu/hypermail/linux/kernel/2602.2/00043.html) tested on an OMEN 16-wf0xxx. Which released kernel first includes it was not checked.
- A [user report](https://github.com/ublue-os/bazzite/issues/5433) on kernel 7.1.5 shows `fan1_input`, `fan2_input`, `pwm1` and `pwm1_enable`, where 2 means automatic. The meaning of 0 and 1 is not confirmed.

Check what your own kernel exposes. Do not assume these files exist.

## What a backend needs

1. `set_fan_max` through the driver's hwmon files.
2. Optionally `set_fan_rpm` and `read_fan_rpm`.
3. A root service (for example a systemd unit) running `python3 -m omen_cooling run`.
4. Clear `control_blocked` and set `supports_speed`; while `control_blocked` is set, no fan command is sent.
5. Add a single-copy lock: the existing one works only on Windows.

The policy, loop and log need no change. See [Architecture](ARCHITECTURE.md#the-backend).
