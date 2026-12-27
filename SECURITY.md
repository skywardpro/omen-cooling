# Security

## Report a problem

Please do not open a public issue for a security problem. On the repository page, open **Security** and choose **Report a vulnerability**. Say what an attacker needs, what they get, and how to reproduce it. This is a hobby project with no promised response time.

Only the latest version gets fixes.

## What the program protects

The loop and its two helpers run as administrator. The program's code, its Python and the sensor library are loaded from `C:\Program Files\OmenCooling`, which ordinary accounts cannot change; the rest comes from Windows and the installed drivers. The BIOS helper sends only a fixed list of fan requests. If the main program is silent for 120 seconds, the helper hands the fans back to the BIOS. The window runs with normal rights.

## Known limits

- The settings file belongs to you, so any program in your account can change it. It cannot switch off the CPU emergency limit or send other BIOS requests. It can weaken cooling: a curve as low as 1500 RPM below 70 °C, an emergency limit of 95 °C, the GPU left out (then a hot GPU gets no reaction), control of an untested board allowed. It can also shorten the log history.
- Any program on the computer, also from another account, can keep fan control from starting by taking its lock name. The fans stay with the BIOS, and nothing on screen shows it; only `omen-cooling.out.txt` has a line.
- Any account can stall the program by holding one of the files it opens. After 120 seconds of silence the fans go back to the BIOS, but the program does not control them while the file is held. This gives no administrator rights.
- The installer trusts the folder it runs from and the Python it copies: whoever can change them can become administrator. It refuses a folder that every account can change, but it checks only the rights of the folder itself, not of each file inside. Unpack inside your user folder, not directly on `C:\` or on another drive, and download from this repository only.
- Every account on the computer can read the logs.
- The private Python gets security updates only when you run the installer again.
- LibreHardwareMonitor and the PawnIO driver are third-party software. Report their problems to their projects.
