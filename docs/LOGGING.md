# Logs

## Files

All are in the `logs` folder next to the program (`C:\Program Files\OmenCooling\logs` when installed).

| File | Content |
|---|---|
| `omen-YYYY-MM-DD.csv` | One row per reading |
| `live.json` | The latest reading, for the window. The window only reads it |
| `omen-cooling.out.txt` | Start lines, state changes and errors of the background program. It is appended to and never trimmed |

The logs show when the computer was in use, and error texts can contain your user name. Every account on the computer can read them. Check them before you share them.

Each CSV row is written to disk at once, so after a power cut the file ends near the last reading. If new columns appear during a day, the log continues in `omen-YYYY-MM-DD-2.csv`, then `-3`. [`keep_days`](OPERATIONS.md#settings) limits how many days stay.

After an update that was cut off, saved logs can have names ending in `-saved-<time>.csv`. The report reads them, but `keep_days` never deletes them.

`live.json` has these keys:

| Key | Content |
|---|---|
| `time` | When it was written, in seconds since 1970 |
| `temp`, `temps` | The temperature used for control, and every sensor reading (`null` if not a number) |
| `state`, `target`, `mode` | `auto`, `curve` or `max`; the curve's speed; the tray mode (`policy`, `max`, `auto`) |
| `fans` | Fan speeds, RPM |
| `error`, `warning` | Current texts |
| `blocked` | Why the fans are not controlled, or empty |
| `settings` | The settings the program is running with |

## Columns

| Column | Meaning |
|---|---|
| `time` | Local time |
| `control_c` | The temperature used for control; empty if unknown |
| `state` | What the program wanted: `auto`, `curve` or `max`. Always `auto` on a board that is not allowed |
| `applied` | What the BIOS last accepted |
| `error` | Error of this reading, or else a warning |
| `cpu.*`, `gpunvidia.*` | Temperatures, °C. Names depend on the hardware |
| `load.*`, `power.*` | Load in %, power in W |
| `mem.*` | Free memory, committed memory and the commit limit, MB |
| `fan.1_rpm`, `fan.2_rpm` | Speeds the BIOS reports, read every 15 s |
| `fan.target_rpm` | Speed the curve asked for |
| `loop.pass_s` | Seconds this reading and its commands took |

## The report

In the program folder:

```
.\omen-cooling.cmd report --events
```

It covers the last 7 days; `--days 30` changes that, and `--days 0` reads everything. It shows:

- per day: first and last time, number of readings, temperatures, share of time at full speed, errors and peak values;
- **gaps**: more than 5 minutes without rows, with the last row before and the first row after;
- **slow samples**: pauses longer than about 30 seconds but not over 5 minutes, counted per day;
- with `--events`, the Windows events near each gap: unexpected shutdown (Kernel-Power 41, EventLog 6008), planned shutdown or restart (1074), a reason entered by the user (1076).

A gap with no event nearby usually means the program was stopped or the machine slept.

## Reading a sudden shutdown

1. Find the gap with an `UNEXPECTED SHUTDOWN` event.
2. Look at the rows before it: did the temperature climb steadily, did power or load jump, were the fans already at full speed?
3. A shutdown at low temperatures points away from CPU or GPU overheating. Look at power, drivers and hardware instead.
4. The last row can be up to one reading interval older than the shutdown.

The CSV files also open in Excel or pandas.
