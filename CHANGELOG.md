# Changelog

## 0.1.0 (unreleased)

First public version.

- Fan control for HP OMEN laptops on Windows: two steps (BIOS automatic and full speed) or a fan curve.
- Tray icon that shows the state by colour and shape, with the modes Program controls, Full speed now and Leave to BIOS.
- One window for the curve and settings, with live readings and light and dark themes.
- CSV logs and a report with Windows shutdown events.
- Installer into `Program Files` with a private Python and LibreHardwareMonitor 0.9.6; uninstaller.
- Safety: emergency limit, full speed without a temperature, curve minimum speeds, a fixed list of BIOS requests, read-only on untested boards, fans handed back when the program stops responding.

Tested on one model (OMEN 16-wf0xxx, board 8BAB) with the version before the protected install. The installer and uninstaller pass on GitHub's Windows machines. The protected install, its private Python, the current window and tray icons and the hand-back after 120 seconds of silence have not run on an HP laptop yet. No fan control on Linux.
