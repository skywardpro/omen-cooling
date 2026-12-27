"""Error and warning texts of the loop in plain words, for the tray and the window. The originals stay in the log.

No imports: the elevated program loads this."""

# (start of the loop's text, what to say). The first match wins.
_PLAIN = (
    ("read: ", "The sensors do not answer. Full speed follows."),
    ("set: ", "The BIOS did not accept a fan command. It is sent again."),
    ("sensor missing: cpu.", "No CPU temperature. Full speed follows."),
    ("sensor missing: ", "A ticked sensor gives no reading."),
    ("restarting: ", "The program hit an error and is starting again."),
    ("the fans do not follow", "The fans do not reach the asked speed."),
    ("fan speeds cannot be set", "Fan speeds are refused: two steps are used."),
    ("fan speed: ", "The fan speeds cannot be read."),
    ("log: ", "The log cannot be written. Is the disk full?"),
    ("live: ", "Live readings cannot be written."),
    ("config file is gone", "The settings file is gone. The last settings are kept."),
    ("config", "The settings file has a mistake. Open the window."),
    ("settings not applied", "The settings file has a mistake. Open the window."),
)


def plain(text: str, blocked: bool = False) -> str:
    """The first problem in `text` (several are joined with "; ") in one short sentence. `blocked`: the fans of
    this laptop are not commanded, so nothing follows."""
    for start, said in _PLAIN:
        if text.startswith(start):
            if start.startswith(("config", "settings")) and ("[Errno" in text or "[WinError" in text):
                return "The settings file cannot be opened."
            if blocked:
                said = said.replace(" Full speed follows.", "")
            return said
    return text
