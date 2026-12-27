# Architecture

For people who want to read, change or port the program. The control rules are in the [README](../README.md#how-it-works).

```
            sensor helper (PowerShell)        BIOS helper (PowerShell)
            LibreHardwareMonitorLib           HP BIOS over WMI
                     │ temperatures                  ▲ fan commands
                     ▼                               │
config.json ──► controller ──► policy.step(temp) ──► backend
     ▲             │ CSV log, live.json, tray
     │             ▼
  window (separate process, normal rights)
```

## Code

| Path | What it holds |
|---|---|
| [omen_cooling/policy.py](../omen_cooling/policy.py), [curve.py](../omen_cooling/curve.py) | Two steps and the fan curve. Pure logic: no hardware, clock or files |
| [omen_cooling/controller.py](../omen_cooling/controller.py) | The loop, manual modes, reload, CSV log, the "fans do not follow" check |
| [omen_cooling/cli.py](../omen_cooling/cli.py) | Commands, the single-copy lock, restart of the loop |
| [omen_cooling/config.py](../omen_cooling/config.py), [paths.py](../omen_cooling/paths.py) | Settings and their checks; fixed locations |
| [omen_cooling/backends/](../omen_cooling/backends/) | Hardware backends: interface `base.py`, `windows.py`, `linux.py`. Other Windows-only code is in `tray_windows.py`, `cli.py`, `report.py`, `paths.py` and `settings_ui.py` |
| [helpers/bridge.ps1](../helpers/bridge.ps1) | The two Windows helpers, JSON lines on stdin and stdout |
| [omen_cooling/tray_windows.py](../omen_cooling/tray_windows.py) | Tray icon (ctypes) |
| [omen_cooling/settings_ui.py](../omen_cooling/settings_ui.py), [curve_ui.py](../omen_cooling/curve_ui.py) | The window (tkinter): header, both tabs, one Save |
| [omen_cooling/ui_model.py](../omen_cooling/ui_model.py) | What the window shows and edits, without tkinter |
| [omen_cooling/ui_theme.py](../omen_cooling/ui_theme.py) | Light and dark palettes, styles, scaling |
| [omen_cooling/messages.py](../omen_cooling/messages.py) | Plain wording of errors for the tray and window |
| [omen_cooling/report.py](../omen_cooling/report.py) | Log analysis |
| [tools/](../tools/) | Installer and uninstaller |

## Processes

| Process | Rights | Role |
|---|---|---|
| Task `OmenCooling`: `pythonw -m omen_cooling run` | Administrator | Loop and tray |
| `bridge.ps1 -Mode bios` | Administrator | BIOS requests from a fixed list; starts with the program |
| `bridge.ps1 -Mode sensors` | Administrator | CPU and GPU sensors |
| Task `OmenCooling window`: `... curve` | Normal | The window; started by the tray |

The window and the loop share only files: the window writes `config.json` and reads `logs/live.json`; the loop reads the settings each pass and writes the readings. The window shows a save as applied when `live.json` carries the same settings.

## The backend

A backend implements [`Backend`](../omen_cooling/backends/base.py): `read_temps()`, `set_fan_max(on)`, and optionally `set_fan_rpm(rpm)` with `supports_speed`, `read_fan_rpm()`, `restore_auto()`, `read_extra()`, `info()`. It raises only `BackendError`, or `CommandRefused` when the firmware said no. A non-empty `control_blocked` means the loop sends no fan command. Sensor names are lowercase, such as `cpu.cpu_package`.

To add a platform, implement the class and choose it in [backends/\_\_init\_\_.py](../omen_cooling/backends/__init__.py).

## When things fail

| Failure | Behaviour |
|---|---|
| A reading fails or the CPU sensor is missing | Counts as "no temperature"; full speed follows by the policy's rules |
| A helper is late | A reading waits 10 s, a fan command 30 s. A helper silent for 30 s (120 s while starting) is killed and started again |
| A fan speed command fails | Full speed is asked for instead. After three such failures in a row the loop uses two steps |
| A command fails | The fan state counts as unknown and the command is sent again |
| Any other error in the loop | The program restarts the loop after 10 s |
| Writing the log returns an error | A warning; control goes on |
| The main program is silent for 120 s, for example while another program holds one of its files | The BIOS helper hands the fans back to the BIOS |
| Writing `live.json` returns an error | Skipped silently; control goes on |
| The Python process dies | The BIOS helper sees its input end and hands the fans back, if it had changed them |
| A normal exit | The loop hands the fans back (not on an untested board, where it never changed them) |

On the curve, a speed is never repeated without a temperature, and after 15 s without one the fans go to full speed.

While at full speed or on the curve, the command is repeated every `resend_s`. The firmware's read-back of full speed is never used (see [PROTOCOL](PROTOCOL.md#quirks-measured-on-8bab)).

## Security model

The elevated program must not load anything an ordinary account can change. The installer puts code, helpers, sensor library, logs and a private Python under `Program Files`. It refuses to install from a folder, or with a Python, that every account can change.

An ordinary program can change two inputs of the elevated program:

- **The settings file.** Every number is range-checked. Of a sensor name, only the `cpu.` start of at least one is required.
- **Environment variables.** They must not make the program load other code. A `python3XX._pth` file makes the private Python ignore `PYTHONPATH`, the registry and per-user packages, the program avoids modules that read such variables on their own, and the helpers get a small environment built by the program.

See [SECURITY.md](../SECURITY.md) for what remains possible, including keeping fan control from starting or stalling it.
