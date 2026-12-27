# Contributing

## Set-up

You need Python 3.11 or newer. There is nothing to `pip install`. Run the tests from the repository folder:

```
python -m unittest discover -s tests
```

The tests need no administrator rights and no HP hardware: the BIOS helper is replaced by a fake. Some check the PowerShell scripts, so run them on Windows.

To run a clone on a real laptop, put the nine LibreHardwareMonitor 0.9.6 DLLs listed in [tools/install.ps1](tools/install.ps1) into a folder `lhm` at the top of the clone. Stop the installed program, then start from an administrator PowerShell:

```
python -m omen_cooling status
python -m omen_cooling run
```

The tray menu of a clone starts the installed window, if there is one; open the clone's with `python -m omen_cooling curve` from a normal PowerShell.

Logs go to `logs` in the clone. A clone run as administrator executes files that any program of yours can change, so use it for development only.

[Architecture](docs/ARCHITECTURE.md) explains the code; [PROTOCOL](docs/PROTOCOL.md) explains the BIOS calls.

## Rules

- Standard library only. No new dependencies.
- Keep the code small and easy to read.
- Hardware access stays in `omen_cooling/backends/` and `helpers/`; the policy stays free of hardware.
- Change a control rule together with its test.
- A new BIOS request needs three things: the allow-list in `helpers/bridge.ps1`, its test, and a line in PROTOCOL with its source. Do not send commands whose effect you do not know.
- Do not copy code from GPL projects into this MIT project.
- Never attach a self-hosted CI runner to a computer that runs the program.

## Report another laptop model

Open an issue with the **Another laptop model** template. Fan commands on an untested model are at your own risk; [the steps are here](docs/OPERATIONS.md#a-laptop-that-has-not-been-tested). A report without fan commands is useful too.
