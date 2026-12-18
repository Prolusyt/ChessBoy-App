"""Hotkeys that work while another program, such as the browser, has the keyboard (Windows only)."""

from __future__ import annotations

import logging
import sys
from typing import Callable

from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication, QTimer

log = logging.getLogger(__name__)

# What a hotkey can do (keys of Config.hotkeys) and how the settings window calls it.
ACTIONS = {
    "arrows": "Show or hide the arrows",
    "hint": "Next hint",
    "engine": "Switch to the next engine",
    "learn": "Learn mode on or off",
    "bars": "ChessBoy on or off",
    "play": "Play on from the position on the screen",
}

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 1, 2, 4, 8, 0x4000
WM_HOTKEY = 0x0312
_MODIFIERS = {"alt": MOD_ALT, "ctrl": MOD_CONTROL, "shift": MOD_SHIFT, "meta": MOD_WIN}
_KEYS = {"space": 0x20, "pgup": 0x21, "pgdown": 0x22, "end": 0x23, "home": 0x24, "left": 0x25,
         "up": 0x26, "right": 0x27, "down": 0x28, "ins": 0x2D, "del": 0x2E, "pause": 0x13,
         **{f"f{n}": 0x6F + n for n in range(1, 25)}}


def _typed_key(char: str, shift: bool) -> int | None:
    """The key that types ``char``: Alt+Shift+1 is written "Alt+Shift+!" (or what Shift+1 types)."""
    if sys.platform != "win32" or ord(char) > 0xFFFF:
        return None
    import ctypes
    found = ctypes.windll.user32.VkKeyScanW(ctypes.c_wchar(char)) & 0xFFFF
    key, state = found & 0xFF, found >> 8
    return key if found != 0xFFFF and (state == 0 or (state == 1 and shift)) else None


def parse(sequence: str) -> tuple[int, int] | None:
    """(modifiers, virtual key) of a hotkey written like "Alt+Shift+A".

    None if it can't be one. A key that types something needs Ctrl, Alt or the Windows key:
    a hotkey is taken away from every other program.
    """
    *names, key = [part.strip().lower() for part in sequence.split("+")]
    if not all(name in _MODIFIERS for name in names):
        return None
    mods = 0
    for name in names:
        mods |= _MODIFIERS[name]
    if len(key) == 1 and key.isascii() and key.isalnum():
        code = ord(key.upper())
    elif key in _KEYS:
        code = _KEYS[key]
    elif len(key) == 1 and (code := _typed_key(key, bool(mods & MOD_SHIFT))):
        pass
    else:
        return None
    if not mods & (MOD_ALT | MOD_CONTROL | MOD_WIN) and not (key[0] == "f" and len(key) > 1):
        return None
    return mods, code


class Hotkeys(QAbstractNativeEventFilter):
    """Registers hotkeys with Windows and calls ``pressed(action)`` when one is pressed."""

    available = sys.platform == "win32"

    def __init__(self, pressed: Callable[[str], None]):
        super().__init__()
        self._pressed = pressed
        self._registered: dict[int, str] = {}    # id -> action
        if self.available:
            QCoreApplication.instance().installNativeEventFilter(self)

    def set(self, sequences: dict[str, str]) -> dict[str, str]:
        """Replace all hotkeys; returns what is wrong with those that don't work."""
        self.clear()
        problems = {}
        used: dict[tuple[int, int], str] = {}
        for number, action in enumerate(ACTIONS, 1):
            sequence = sequences.get(action, "")
            if not sequence:
                continue
            parsed = parse(sequence)
            if parsed is None:
                problems[action] = "can't be used, take Ctrl or Alt with a letter, digit or F key"
            elif parsed in used:
                problems[action] = f"is already used for “{ACTIONS[used[parsed]]}”"
            elif self.available:
                if self._register(number, *parsed):
                    self._registered[number] = action
                    used[parsed] = action
                else:
                    problems[action] = "is already taken by another program"
        if problems:
            log.info("hotkeys that don't work: %s", problems)
        return problems

    def clear(self) -> None:
        for number in self._registered:
            self._unregister(number)
        self._registered.clear()

    def close(self) -> None:
        self.clear()
        if self.available:
            QCoreApplication.instance().removeNativeEventFilter(self)

    @staticmethod
    def _register(number: int, mods: int, key: int) -> bool:
        import ctypes
        return bool(ctypes.windll.user32.RegisterHotKey(None, number, mods | MOD_NOREPEAT, key))

    @staticmethod
    def _unregister(number: int) -> None:
        import ctypes
        ctypes.windll.user32.UnregisterHotKey(None, number)

    def nativeEventFilter(self, event_type, message):  # noqa: N802 - Qt naming
        if self._registered:
            from ctypes import wintypes
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam in self._registered:
                # Outside of the event filter, where everything may be done.
                action = self._registered[msg.wParam]
                QTimer.singleShot(0, lambda: self._pressed(action))
                return True, 0
        return False, 0
