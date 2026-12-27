# HP BIOS WMI interface

How the fans are controlled on Windows.

Each fact below names its source:

- **OmenMon**: learned from the [OmenMon](https://github.com/OmenMon/OmenMon) project (GPL-3.0). No code is included here.
- **hp-wmi**: the Linux kernel's [`hp-wmi`](https://github.com/torvalds/linux/blob/master/drivers/platform/x86/hp/hp-wmi.c) driver (GPL-2.0-or-later).
- **8BAB**: measured on an HP OMEN 16-wf0xxx, board 8BAB, BIOS F.30.

Nothing here is documented by HP, and other models may differ.

## Transport

| Fact | Source |
|---|---|
| Namespace `root\wmi`, class `hpqBIntM` | OmenMon, 8BAB |
| Method `hpqBIOSInt<N>`, N = answer size in bytes: `0, 4, 128, 1024, 4096` | OmenMon; `0`, `4`, `128` used on 8BAB |
| Argument `InData`, class `hpqBDataIn`: `Sign`, `Command`, `CommandType`, `Size`, `hpqBData` | OmenMon, 8BAB |
| `Sign` is `53 45 43 55` (ASCII `SECU`) | OmenMon |
| `Command` is `0x20008` for the requests here | OmenMon, 8BAB |
| Result `OutData`: `rwReturnCode` (0 = success) and `Data` | OmenMon, 8BAB |
| Administrator rights are needed | 8BAB |

Return codes:

- `0`: success (8BAB)
- `2`: wrong signature (hp-wmi)
- `3`: unknown command (hp-wmi)
- `4`: unknown command type (hp-wmi)
- `5`: invalid parameters (hp-wmi); OmenMon reads it as "buffer too small"
- `1`, `6`, `46`: appear in OmenMon's notes, meaning unknown

## What the program sends

The BIOS helper compares each request in full (command, type, input bytes, answer size) and refuses everything else. The list is in [bridge.ps1](../helpers/bridge.ps1).

| Type | Input | Answer | Meaning | Source |
|---|---|---|---|---|
| `0x10` | `00 00 00 00` | 4 B, byte 0 | Number of fans | OmenMon, hp-wmi |
| `0x23` | `01 00 00 00` | 4 B, byte 0 | One BIOS temperature, °C; which sensor is unknown. Shown by `status`, not used for control | OmenMon |
| `0x2D` | `00 00 00 00` | 128 B, bytes 0 and 1 | Fan speeds in units of 100 RPM | hp-wmi, 8BAB |
| `0x27` | `01 00 00 00` or `00 00 00 00` | none | Full speed on or off | hp-wmi, 8BAB |
| `0x2E` | two levels, `00 00` | none | Speed of fan 1 and fan 2, units of 100 RPM. The program allows 15 to 60 | hp-wmi, 8BAB |
| `0x2E` | `FF FF 00 00` | none | Clear custom speeds | OmenMon |
| `0x1A` | `FF 30 00 00` | none | Performance mode Default | OmenMon; `0x1A` also in hp-wmi |

## Quirks measured on 8BAB

- **`0x10` comes first.** Without it, `0x27` returned success and did nothing; with it the levels rose to 60 and 63. It is needed before both `0x27` and `0x2E`, so the program sends it before each change. A report for board 8BAC describes this for `0x2E` only.
- **Full speed** reads as levels 60 and 63, about 6000 and 6300 RPM.
- **Success does not mean done.** The BIOS can answer `0` and ignore a command. Check fan speeds, not return codes.
- **The read-back of full speed (`0x26`, listed by OmenMon and hp-wmi) is unreliable.** The program does not use it.
- **`hpqBData` is sent as a true byte array.** Other .NET array types are accepted by Windows; whether the firmware then ignores them was not isolated.

## Order of operations

- Full speed: `0x10`, `0x27` on.
- A curve speed: `0x10`, `0x27` off (if full speed may be on), `0x2E` with the level.
- Back to the BIOS: `0x10`, `0x27` off, `0x2E` `FF FF`.
- At exit, `fan auto` and `selftest`: the same, then `0x1A` `FF 30`.

The firmware is reported to drop a set speed after about 120 seconds (hp-wmi and [OmenMon-Reborn](https://github.com/seakyy/OmenMon-Reborn/pull/223); not measured on 8BAB). The program repeats commands every 30 seconds by default. What the firmware does with full speed is unknown.

## Not used

Fan tables (`0x2C`, `0x2F`, `0x32`), other performance modes and GPU settings (OmenMon). The program does not write them.
