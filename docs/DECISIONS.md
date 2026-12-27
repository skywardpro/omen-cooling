# Technical decisions

Why the program is built this way.

## A small program of its own, Python and the standard library only

The goal is a few rules that are easy to read and change, with no build step and no packages. The cost: Python has no WMI, so BIOS calls go through a PowerShell helper.

## Fans through the HP BIOS, temperatures through LibreHardwareMonitor

The fan commands need no driver from this project. CPU temperature is not available that way, and the BIOS value `0x23` is one unidentified sensor. LibreHardwareMonitor reads CPU and GPU sensors, using the PawnIO driver.

## The fan-count query comes first

On the tested board, fan commands return success and do nothing unless the fan count (`0x10`) was asked first. The program asks before every change. Details are in [PROTOCOL](PROTOCOL.md#quirks-measured-on-8bab).

## Return codes and read-backs are not trusted

The full-speed read-back is unreliable, and success does not prove an effect. The loop remembers what it sent, repeats it, and compares real fan speeds with the request.

## Two steps by default, one curve on request

Full speed with hysteresis is the simplest rule that answers heat. The curve is off by default because only one model is tested. It is one curve for both fans, on the assumption that the CPU and GPU share cooling (not checked against a hardware document). The program runs the curve itself; writing the BIOS fan table could leave a mistake behind after the program stops.

## Safety rules

- The emergency limit cannot be set above 95 °C and is not smoothed.
- A curve has a minimum speed at 70, 80 and 85 °C.
- A curve speed never outlives its temperature reading.
- A missing CPU sensor counts as no temperature, so a cool GPU cannot hide it.
- A broken settings file starts the safe defaults with a warning: refusing to start would leave no control and no log.
- A write error on the log never stops fan control.

## Two helpers, and self-restart

BIOS commands have their own small process, so a hung sensor library cannot delay them. A late helper is not treated as dead, because restarting is slow on a loaded machine. The program restarts its own loop after errors and does not depend on the task's restart setting. There is no repeating trigger, which would undo **Exit**.

## The BIOS helper lets go when the program is silent

Windows lets a program that may only read a file delay whoever opens it next. The logs and settings can be held this way, and the control loop then stands still without an error. Only a separate process can notice. So if the main program is silent for 120 seconds, far longer than in normal work, the BIOS helper hands the fans back to the BIOS. This covers any other hang too.

## A protected install with a private Python

The program runs as administrator, so ordinary programs must not be able to change what it loads. The installer copies everything into `Program Files`, fixes LibreHardwareMonitor to version 0.9.6 by its SHA-256, and copies Python, at the cost of about 45 MB and a re-run after Python updates. Log and library paths are not settings. The settings file stays with the user and holds only range-checked values.

## Limits on what can be commanded

The BIOS helper sends only the listed requests. A board other than 8BAB is read-only until the user allows control. Only one copy of the program commands the fans.

## The window runs with normal rights

The tray starts it through a second scheduled task, so the interface does not run as administrator.
