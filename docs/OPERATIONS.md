# Operations

Settings, commands and troubleshooting for the installed program on Windows. To install, update or remove it, see the [README](../README.md#install).

## Commands

Open PowerShell (as administrator for commands marked Yes) and go to the program folder:

```
cd "$env:ProgramFiles\OmenCooling"
.\omen-cooling.cmd --help
```

| Command | What it does | Administrator | While the program runs |
|---|---|---|---|
| `status` | Board, fan count and all temperatures | Yes | Yes |
| `selftest` | Checks that the fans follow full speed, then hands them back. About 30 s | Yes | No |
| `fan on`, `fan off` | Switches full speed by hand | Yes | No |
| `fan auto` | Hands everything back to the BIOS | Yes | No |
| `run` | The control loop with the tray icon; Ctrl+C stops it | Yes | No |
| `settings`, `curve` | Opens the window on that tab | No | Yes |
| `report` | Summarises the logs ([LOGGING](LOGGING.md#the-report)) | No | Yes |

`--config <file>` before the command uses another settings file. `selftest --pause 20` makes each step 20 seconds instead of 10; 1 to 60 is allowed.

`selftest` passes when both fans reach at least 4200 RPM and rise by at least 500 RPM. If they were already fast, let the laptop cool down and repeat.

Exit codes: `0` done, `1` selftest failed, `2` error, `3` the program is already running.

## Stop and start

- Stop: tray menu, **Exit (fans back to BIOS)**. Without the icon: `Stop-ScheduledTask OmenCooling`, then `.\omen-cooling.cmd fan auto`, both as administrator.
- Start: `Start-ScheduledTask OmenCooling` as administrator, or sign out and in.

A tray mode (**Full speed now**, **Leave to BIOS**) lasts until the program stops.

## Settings

Change them in the window. **Save** writes both tabs; the window then shows when the running program applied the change. **Revert** drops unsaved edits. Values it does not show (`keep_days`, `tray`, `allow_untested_model`) are edited in the file `%LOCALAPPDATA%\OmenCooling\config.json`. If the file does not exist, the defaults apply, and **Save** creates it. [config.example.json](../config.example.json) shows every key.

The window notices when the file is changed outside it. With no unsaved edits it loads the file by itself. Otherwise **Save** asks before it writes: **Load the file**, **Save over it** or **Cancel**.

| Key | Meaning | Default | Allowed |
|---|---|---|---|
| `policy.on_c` | Two steps: full speed at or above, °C | 85 | above `off_c`, below `hard_c` |
| `policy.off_c` | Two steps: back to the BIOS at or below, °C | 75 | above 0, below `on_c` |
| `policy.hard_c` | Full speed at once, in both modes, °C | 92 | above `on_c`, at most 95 |
| `policy.min_on_s` | Shortest time at full speed, s | 60 | 0 to 600 |
| `policy.min_off_s` | Shortest time on the BIOS before full speed again, s | 30 | 0 to 600 |
| `policy.failsafe_misses` | Readings without a temperature before full speed (in the window: **Missed readings to full speed**) | 3 | 1 to 10 |
| `curve.enabled` | Use the curve instead of two steps | `false` | `true`, `false` |
| `curve.points` | `[°C, RPM]` pairs | Balanced preset | see below |
| `sensors` | The hottest of these drives the fans | `cpu.cpu_package`, `gpunvidia.gpu_core` | at least one `cpu.*` |
| `interval_s` | Time between readings, s | 5 | 1 to 10 |
| `resend_s` | Repeat of the fan command, s | 30 | 5 to 60 |
| `keep_days` | Days of logs to keep, counting days that have logs; `0` keeps all | 60 | 0 to 3650 |
| `tray` | Show the tray icon | `true` | `true`, `false` |
| `allow_untested_model` | Control the fans of an untested board | `false` | `true`, `false` |

A curve has 2 to 8 points, from 30 to 100 °C and 1500 to 6000 RPM. Temperatures must rise from point to point, and speeds must not fall. From its first point up, a curve must give at least 2800 RPM at 70 °C, 3600 at 80 °C and 4000 at 85 °C, with straight lines between these.

On the **Fan curve** tab, drag a point to move it, double-click to add one, right-click to remove one. You can also type the selected point's values, or use **Add** and **Remove**. The line under the graph lists the keys.

Most changes apply within a few seconds. `keep_days` acts when the next log file starts. `tray` and `allow_untested_model` need a [restart](#stop-and-start).

A mistake in the file, such as an unknown key or a value out of range, never stops the program. At start it uses the defaults; while running it keeps the last good settings. Both show a warning.

### Sensor names

On the **Settings** tab, tick the sensors that drive the fans. **More sensors** lists the others while the program runs. In a terminal, `status` prints every name and marks the chosen ones with `<- controls the fans`.

If a chosen CPU sensor gives no value from 1 to 120 °C, the temperature counts as unknown and the fans go to full speed. Another missing sensor, such as a sleeping GPU, only causes a warning.

Only the chosen sensors are watched. If you leave out the GPU, a hot GPU does not raise the fans.

## A laptop that has not been tested

On a board other than 8BAB the program reads and logs, but sends no fan command. Other models may use the same commands differently.

To try it at your own risk:

1. In an administrator PowerShell in the program folder run `.\omen-cooling.cmd status` and check the temperatures.
2. [Stop](#stop-and-start) the program.
3. Run `New-Item -ItemType Directory -Force "$env:LOCALAPPDATA\OmenCooling"`, then `notepad "$env:LOCALAPPDATA\OmenCooling\config.json"`.
4. In a new file, type `{"allow_untested_model": true}`. In a file with settings, add `"allow_untested_model": true,` right after the first `{`. Save.
5. Run `.\omen-cooling.cmd selftest` and listen.
6. If it passes, run `Start-ScheduledTask OmenCooling`.
7. If it fails or behaves oddly, run `.\omen-cooling.cmd fan auto`, then set the value to `false` and restart the laptop.

Please [report the result](../CONTRIBUTING.md#report-another-laptop-model).

## Other fan tools

The program sets the BIOS performance mode to Default when it exits, and on `fan auto` and `selftest`. It clears custom fan speeds whenever it hands the fans back. Do not run it together with OMEN Gaming Hub or another fan tool; the combination has not been tested.

## Troubleshooting

The tray menu and the window describe an error or warning in plain words. The full text is in the log: the `error` column and `logs\omen-cooling.out.txt`.

| The menu or window says | Meaning and what to do |
|---|---|
| `The sensors do not answer. Full speed follows.` | A helper process is slow or failed. A reading waits 10 s, and a silent helper is replaced. If it stays, stop the program and report it |
| `No CPU temperature. Full speed follows.` | Check that PawnIO is installed. Check the sensor names |
| `A ticked sensor gives no reading.` | Often a sleeping GPU. Otherwise untick it on the **Settings** tab |
| `The BIOS did not accept a fan command. It is sent again.` | If it stays, report the text from the log and your model |
| `Fan speeds are refused: two steps are used.` | The BIOS refused or did not answer a speed three times in a row. Full speed and automatic still work |
| `The fans do not reach the asked speed.` | The speed stayed far below the request for 30 s. Stop the program, run `selftest`, report the model |
| `The fan speeds cannot be read.` | Control goes on. Report it if it stays |
| `The settings file has a mistake. Open the window.` | The window names what is wrong. It shows the values it could keep, and defaults for the rest. **Save** first copies the old file to `config.json.bak` (later `.bak2`, `.bak3`, never over an earlier copy), then writes what the window shows. If the copy fails, nothing is written |
| `The settings file cannot be opened.` | Another program may hold the file, or your account may not read it. Close that program. The window saves nothing until it can read the file |
| `The settings file is gone. The last settings are kept.` | The file was deleted or moved. The program keeps the last settings until it restarts. The window may show the defaults, and **Save** creates the file from what the window shows |
| `The log cannot be written. Is the disk full?` | Free some disk space. Control goes on |
| `Live readings cannot be written.` | The window shows old values. Control goes on |
| `The program hit an error and is starting again.` | Report the lines from `omen-cooling.out.txt` if it repeats |
| `Not controlling the fans on this laptop` (window: `This laptop model is not tested`) | See [above](#a-laptop-that-has-not-been-tested) |
| `Not running` (window) | Start the program ([Stop and start](#stop-and-start)) |

Other problems:

| You see | Meaning and what to do |
|---|---|
| No tray icon | Look under the **^** arrow near the clock. Then check for `tray: started` in `omen-cooling.out.txt`. If the file says `Omen-Cooling is already running` and you have no other copy, another program holds its lock name ([security](../SECURITY.md#known-limits)) |
| `Omen-Cooling is already running` in a terminal | Stop it first ([Stop and start](#stop-and-start)) |
| `HP BIOS WMI interface: ... (run as administrator?)` | Use an administrator PowerShell |
| `HP BIOS WMI class hpqBIntM not found` | Your laptop does not offer this interface; the program cannot control it |
| `... .dll not found` in the log | Run the installer again |
| Nothing opens on a click (`could not open the window` in `omen-cooling.out.txt`) | In a normal, not administrator, PowerShell in the program folder run `.\omen-cooling.cmd curve` |

Installer messages:

| You see | What to do |
|---|---|
| `No usable Python found` or a Microsoft Store message | Install 64-bit Python from python.org, or pass `-Python <path to python.exe>` |
| `cannot be run because it contains a "#requires" statement` | Open PowerShell as administrator |
| `is an Anaconda or Miniconda Python` | Install Python from python.org, or pass `-Python <path to python.exe>` |
| `can be changed by every account on this computer` | Move the named folder into your user folder, or install Python for your account, and try again |
| `has no Lib\tkinter` | Run the Python installer again with tcl/tk included |
| `LibreHardwareMonitor.zip is not the expected file` | Run the installer again. If you passed `-LhmZip`, download version 0.9.6 again first |
| `The installation failed. Everything is as it was before.` | Close programs that use the folder and try again |
| `The installation failed and going back failed too` | Restart the laptop and run the installer again. The message says where your logs are |

The installer also has `-NoStart`, which installs without starting the program.
