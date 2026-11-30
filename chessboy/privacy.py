"""Keep personal details out of the log file.

Paths such as ``C:\\Users\\<name>\\AppData\\...`` or ``/home/<name>/...`` would put
the account name into every log line that mentions a file (the engine, the
settings, error tracebacks). Before anything is written, the home folder is
replaced by ``~`` and any other user folder name by ``<user>``.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path

# "...\Users\<name>\..." (Windows), "/Users/<name>/" (macOS), "/home/<name>/" (Linux)
_USER_DIR = re.compile(r"(?i)([\\/](?:users|home)[\\/])[^\\/\s'\"<>|:]+")


def _home_variants() -> list[str]:
    try:
        home = str(Path.home())
    except RuntimeError:
        return []
    variants = {home, home.replace("\\", "/"), home.replace("/", "\\")}
    return sorted((v for v in variants if len(v) > 3), key=len, reverse=True)


def redact(text: str) -> str:
    """``text`` with the home folder shown as ``~`` and other account names hidden."""
    for home in _home_variants():
        text = re.sub(re.escape(home), "~", text, flags=re.IGNORECASE)
    text = _USER_DIR.sub(r"\1<user>", text)
    name = os.environ.get("USERNAME") or os.environ.get("USER")
    if name and len(name) >= 3:
        # The bare account name, wherever it is a word of its own (e.g. in a message).
        text = re.sub(rf"(?i)(?<![\w.-]){re.escape(name)}(?![\w.-])", "<user>", text)
    return text


class RedactingFormatter(logging.Formatter):
    """A log formatter that runs every finished line, tracebacks included, through :func:`redact`."""

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))
