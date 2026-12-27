---
name: Another laptop model
about: Report how the program behaves on a model other than OMEN 16-wf0xxx (board 8BAB)
---

**Before you attach anything:** logs and the report show when your computer was used. Remove what you do not want to publish.

**Model name, CPU, GPU**

**Mainboard code** (`(Get-CimInstance Win32_BaseBoard).Product`)

**BIOS version** (`(Get-CimInstance Win32_BIOS).SMBIOSBIOSVersion`)

**Windows version**

**Output of `status`** (administrator PowerShell: `cd "$env:ProgramFiles\OmenCooling"`, then `.\omen-cooling.cmd status`)

**Did you set `allow_untested_model` to true?** If yes, paste the output of `.\omen-cooling.cmd selftest` and say what you heard.

**Anything unusual** (fans stuck, wrong speeds, other fan tools installed)
