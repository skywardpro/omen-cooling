# Omen-Cooling

![Omen-Cooling: your fan curve for HP OMEN laptops. A sketch of the Balanced curve: the BIOS below 52 °C, 3000 RPM at 55 °C rising to 6000 RPM at 85 °C, full speed from 92 °C. Tested on one model, OMEN 16-wf0xxx.](docs/images/hero.webp)

A small fan controller for HP OMEN laptops on Windows. It reads the CPU and GPU temperatures and runs the fans at full speed, or on a curve you draw, when the laptop gets hot. When it cools down, the BIOS takes the fans back.

It is free and open source (MIT), written in Python (no extra packages) with a small PowerShell helper, and small enough to read.

> Unofficial project. Not affiliated with, endorsed by or supported by HP Inc. HP and OMEN are trademarks of HP Inc. or its affiliates, used here only to say which laptops this program works with.
>
> **Use at your own risk.** This program changes how your laptop is cooled. You are responsible for your hardware.

## Will it work on my laptop?

**Only one model has been tested:** HP OMEN 16-wf0xxx, mainboard 8BAB, BIOS F.30, Windows 11.

To see your mainboard code, run this in PowerShell:

```
(Get-CimInstance Win32_BaseBoard).Product
```

| Your laptop | What happens |
|---|---|
| Board 8BAB | The program controls the fans |
| Another HP OMEN board | The program only reads and logs. It sends no fan command until you [allow it](docs/OPERATIONS.md#a-laptop-that-has-not-been-tested) |
| No HP BIOS interface for the fans | The program reports an error and cannot control anything |
| Linux | Fan control is not implemented ([Linux notes](docs/LINUX.md)) |

If you try another model, please [report what you saw](CONTRIBUTING.md#report-another-laptop-model).

## Is it safe?

![Safety rules. At 92 °C or more: full speed; on the curve for at least 60 seconds, until 87 °C or lower. No CPU temperature for 3 readings (15 seconds on the curve): full speed for at least 60 seconds. A fan speed command fails on the curve: full speed; after 3 failures in a row, two steps. The program exits, crashes or is silent for 120 seconds: fans back to the BIOS, unless both its processes are killed at once. Firmware shutdown limits are never changed.](docs/images/safety.webp)

- **The BIOS stays in charge** below the temperatures you set. On exit, or when the main program is silent for 120 seconds, the fans are handed back.
- **Too hot means full speed**, for the sensors you chose (CPU and GPU by default). At 92 °C (you can change this, up to 95 °C) the fans go to full speed at once. A sensor you leave out is not watched.
- **No temperature means full speed.** By default this happens after three readings without a CPU temperature. While your curve drives the fans, it takes about 15 seconds.
- **Minimum curve speeds:** from its first point up, a curve must give at least 2800 RPM at 70 °C, 3600 at 80 °C and 4000 at 85 °C. Below the first point the BIOS decides.
- **Few commands.** The program can send the BIOS only the requests listed in [PROTOCOL](docs/PROTOCOL.md#what-the-program-sends). It does not change firmware shutdown limits or write fan tables.
- **It warns** in the tray menu and the window (the icon does not change) if the fans stay below 70% of the requested speed for 30 seconds.

**What has been verified.** The installer and uninstaller passed automated tests on GitHub's Windows machines, which have no HP hardware. On the tested laptop, temperatures, the fan curve and full speed on real heat worked with the version before the protected install. At 90 °C the program asked for full speed, and about 6 seconds later the fans reported 6000 and 6300 RPM.

**What has not been verified.** The protected install, its private Python, the current window and tray icons and the hand-back after 120 seconds of silence have not run on an HP laptop yet. Sleep, sign-out, AMD models and a laptop without the PawnIO driver have not been tried.

### Known issues

- A sensor that freezes at one value is not detected.
- If the program and the small process that talks to the BIOS are killed at the same moment, the fans keep the last command. The firmware is reported to drop a set speed after about 120 seconds. What it does with full speed is unknown.
- Install while signed in to an account that is itself an administrator. If you type another account's password at the prompt, the program is installed for that account and will not start when you sign in.
- A frozen BIOS or a laptop very short of memory can delay a fan command.
- Any program on the computer can keep fan control from starting, and nothing on screen shows it ([security](SECURITY.md#known-limits)).

## Why it needs administrator rights

Windows lets only an administrator read HP's BIOS interface and the CPU sensors. With these rights the program:

- reads temperatures through [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor);
- reads fan speeds and sends fan commands to the HP BIOS;
- writes logs into its own folder;
- starts at your logon as a scheduled task.

The window with the curve and settings runs **without** administrator rights. The program's own code opens no network connections. Only the installer downloads one file.

Because the program runs as administrator, the installer copies everything, including its own copy of Python, into `C:\Program Files\OmenCooling`. Ordinary programs cannot change files there. Do not run a downloaded folder as administrator for daily use.

**PawnIO** is a kernel driver that LibreHardwareMonitor uses to read the CPU. This project does not include or install it. Get it from [pawnio.eu](https://pawnio.eu) before you install. Without it the CPU temperature is probably missing (not tested), and then the fans run at full speed.

## Install

You need:

- Windows 10 or 11 (only Windows 11 is tested);
- [Python](https://www.python.org/downloads/) 3.11 or newer, 64-bit, from python.org, not from the Microsoft Store (3.11.9 is tested);
- the [PawnIO](https://pawnio.eu) driver;
- an internet connection, to download LibreHardwareMonitor 0.9.6;
- about 45 MB of disk space for the copy of Python, plus logs.

**Other fan tools.** Do not run this program together with OMEN Gaming Hub or another fan tool: the combination has not been tried. On exit the program sets the BIOS performance mode to Default.

Steps:

1. Download this repository (**Code > Download ZIP**) and unpack it inside your user folder (for example in Downloads), not directly on `C:\` or on another drive. Open the folders until you see the one that contains `tools`, then hold Shift, right-click it and choose **Copy as path**.
2. Right-click **Start**, choose **Terminal (Admin)** or **Windows PowerShell (Admin)**.
3. Run the installer. In the first line, replace `"C:\path\to\the\unpacked\folder"`, quotes included, with the copied path.

   ```
   cd "C:\path\to\the\unpacked\folder"
   powershell -ExecutionPolicy Bypass -File tools\install.ps1
   ```

   The installer checks the downloaded file, installs and starts the program, and reports `Omen-Cooling is installed and running.` With `(not started)` instead, read the warning above it. If it stops with an error, fix what the message says and run it again; a failed update puts the previous version back. See [troubleshooting](docs/OPERATIONS.md#troubleshooting).

4. On board 8BAB, check that the fans follow (other boards: see [untested laptops](docs/OPERATIONS.md#a-laptop-that-has-not-been-tested)). In the tray menu choose **Exit** (no icon: `Stop-ScheduledTask OmenCooling`), then run:

   ```
   cd "$env:ProgramFiles\OmenCooling"
   .\omen-cooling.cmd selftest
   Start-ScheduledTask OmenCooling
   ```

   The fans get loud for about 10 seconds. The last line of the test must be `selftest: PASS`. If it says `FAILED`, let the laptop cool down and repeat. If it fails again, run `Stop-ScheduledTask OmenCooling`, then `.\omen-cooling.cmd fan auto`, then `Disable-ScheduledTask OmenCooling`, and open an issue.

To update, download the new version and run the installer again. Settings and logs stay. Run it after a Python update too, to refresh the private copy.

## Use

The program starts at logon and shows an icon near the clock with the temperature. On Windows 11 it may be hidden under the **^** arrow. The icon's colour and shape show the state.

![Six tray icons. 1: green, number 62. 2: blue, 70 with a rising wedge. 3: orange, 92 between two dark bars. 4: red warning triangle. 5: grey, three dots. 6: icon 3 with a white flag in its top right corner.](docs/images/tray.png)

| Icon, left to right | Meaning |
|---|---|
| Green, temperature only | The BIOS controls the fans, also on a board you have not allowed (the menu says so) |
| Blue, rising wedge | Your curve controls the fans |
| Orange, bars above and below | Full speed |
| Red, triangle with `!` | An error; open the menu to read it |
| Grey, three dots | Starting |
| White flag in the top right corner | You forced a mode in the menu |

- **Left click** opens the window.
- **Right click** opens the menu: the readings, the three modes, **Fan curve and settings…** and **Exit (fans back to BIOS)**. On a board you have not allowed, the modes are greyed out and the last item is **Exit**.

The modes are **Program controls**, **Full speed now** and **Leave to BIOS**. **Leave to BIOS** still gives full speed when it is too hot or the temperature is unknown.

![The window on the Fan curve tab, with test data. It shows 70 °C and both fans at 4300 RPM. The Balanced curve runs from 3000 RPM at 55 °C to 6000 RPM at 85 °C. The BIOS zone is below 52 °C and full speed starts at 92 °C. A note says Unsaved changes.](docs/images/window.png)

The window has two tabs, **Fan curve** and **Settings**, with one **Save** button for both. The top line shows the temperature, the fan speeds and who controls the fans. The **Settings** tab shows a reading beside each sensor. The window follows the light or dark app theme of Windows. After **Save** it shows when the running program applied the change.

## How it works

![Every 5 seconds the policy takes the hotter of the CPU and GPU temperatures, read through LibreHardwareMonitor, and applies two steps (the default) or your curve plus safety rules. The HP BIOS gets a fan speed, full speed or control back, for both fans. The window writes config.json, which is read on every pass. Each reading goes to a CSV log and the tray icon.](docs/images/how-it-works.webp)

Every 5 seconds the program takes the hotter of the CPU and GPU temperatures and decides what the fans should do. It writes each reading to a log.

**Two steps** (the default):

- At 85 °C or more: full speed.
- At 75 °C or less, after at least 60 seconds at full speed: back to the BIOS.
- After going back, full speed waits at least 30 seconds, except at 92 °C.

**Fan curve** (tick **Control the fans with this curve** and press **Save**):

![The Balanced curve: 3000 RPM at 55 °C, 3800 at 65 °C, 4800 at 75 °C, 6000 at 85 °C. The BIOS takes over again below 52 °C. Full speed from 92 °C for at least 60 seconds, until 87 °C or lower. The temperature is smoothed: speed goes up fast and down slowly.](docs/images/curve.webp)

- From the first point up, the fans run at the speed on your curve.
- 3 °C below the first point, the BIOS takes over.
- The temperature is smoothed: fans speed up quickly and slow down slowly.
- At 92 °C the fans go to full speed for at least 60 seconds and until the temperature is 5 °C lower.
- There is one curve for both fans. Presets: **Quiet**, **Balanced**, **Cool**.

## Remove

In an administrator PowerShell:

```
powershell -ExecutionPolicy Bypass -File "$env:ProgramFiles\OmenCooling\tools\uninstall.ps1"
```

This hands the fans back to the BIOS and removes the program and both scheduled tasks. Logs and settings stay. To delete them too:

```
cd ~
Remove-Item -Recurse "$env:ProgramFiles\OmenCooling"
Remove-Item -Recurse "$env:LOCALAPPDATA\OmenCooling"
```

The last command reports an error if you never saved settings; that is harmless.

PawnIO and Python were installed separately and stay. Remove them only if nothing else needs them.

## If something goes wrong

If the fans behave badly: choose **Exit** in the tray menu. If there is no icon, run in an administrator PowerShell:

```
Stop-ScheduledTask OmenCooling
& "$env:ProgramFiles\OmenCooling\omen-cooling.cmd" fan auto
```

If the fans still stay loud or quiet, run `Disable-ScheduledTask OmenCooling` in an administrator PowerShell, so the program does not start again, then restart the laptop.

More help: [troubleshooting](docs/OPERATIONS.md#troubleshooting).

## Where the files are

| What | Where |
|---|---|
| Program, private Python, LibreHardwareMonitor | `C:\Program Files\OmenCooling` |
| Logs | `C:\Program Files\OmenCooling\logs` |
| Settings (created when you first save) | `%LOCALAPPDATA%\OmenCooling\config.json` |
| Scheduled tasks | `OmenCooling`, `OmenCooling window` |

The logs show when your computer was in use, and every account on the computer can read them. Check them before you share them.

## Other tools

These projects also control fans on HP laptops. Licences and notes come from their own pages.

- [OmenMon](https://github.com/OmenMon/OmenMon), GPL-3.0
- [OmenMon-Reborn](https://github.com/seakyy/OmenMon-Reborn), GPL-3.0
- [OmenCore](https://github.com/theantipopau/omencore), MIT, a larger interface with RGB
- [Ohman](https://github.com/P4R1H/Ohman), GPL-3.0, Windows and Linux

## Documentation

- [Operations](docs/OPERATIONS.md): settings, commands, troubleshooting
- [Logs](docs/LOGGING.md): columns, the report, reading a sudden shutdown
- [Architecture](docs/ARCHITECTURE.md), [BIOS protocol](docs/PROTOCOL.md), [decisions](docs/DECISIONS.md)
- [Contributing](CONTRIBUTING.md), [security](SECURITY.md), [changelog](CHANGELOG.md)

## Licence and credit

[MIT](LICENSE), © 2026 Mikita Plotnikau.

The BIOS command numbers were learned from [OmenMon](https://github.com/OmenMon/OmenMon) (© Piotr Szczepański, GPL-3.0) and the Linux kernel's [`hp-wmi`](https://github.com/torvalds/linux/blob/master/drivers/platform/x86/hp/hp-wmi.c) driver (GPL-2.0-or-later). No code from either project is included. Temperatures are read at run time with [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) (MPL-2.0), which is installed separately: the installer downloads it from its own releases.
