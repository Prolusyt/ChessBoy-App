"""Start ChessBoy when the user logs in (Windows, macOS, Linux desktops)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

NAME = "ChessBoy"


def launch_command() -> list[str]:
    if getattr(sys, "frozen", False):  # packaged .exe / app
        return [sys.executable]
    python = Path(sys.executable)
    if sys.platform == "win32" and python.name.lower() == "python.exe":
        pythonw = python.with_name("pythonw.exe")  # no console window
        if pythonw.exists():
            python = pythonw
    return [str(python), "-m", "chessboy"]


def _project_dir() -> str:
    return str(Path(__file__).resolve().parent.parent)


def _linux_file() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "autostart" / "chessboy.desktop"


def _mac_file() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / "com.chessboy.app.plist"


def is_enabled() -> bool:
    if sys.platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
                winreg.QueryValueEx(key, NAME)
            return True
        except OSError:
            return False
    if sys.platform == "darwin":
        return _mac_file().exists()
    return _linux_file().exists()


def set_enabled(on: bool) -> None:
    cmd = launch_command()
    if sys.platform == "win32":
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Run", 0,
                            winreg.KEY_SET_VALUE) as key:
            if on:
                # cmd /c cd lets "-m chessboy" find the package when run from source
                line = " ".join(f'"{c}"' for c in cmd)
                if not getattr(sys, "frozen", False):
                    line = f'cmd /c cd /d "{_project_dir()}" && start "" {line}'
                winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, line)
            else:
                try:
                    winreg.DeleteValue(key, NAME)
                except OSError:
                    pass
    elif sys.platform == "darwin":
        path = _mac_file()
        if on:
            args = "".join(f"<string>{c}</string>" for c in cmd)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
                '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
                '<plist version="1.0"><dict>'
                '<key>Label</key><string>com.chessboy.app</string>'
                f'<key>ProgramArguments</key><array>{args}</array>'
                f'<key>WorkingDirectory</key><string>{_project_dir()}</string>'
                '<key>RunAtLoad</key><true/></dict></plist>\n', encoding="utf-8")
        else:
            path.unlink(missing_ok=True)
    else:
        path = _linux_file()
        if on:
            path.parent.mkdir(parents=True, exist_ok=True)
            exec_line = " ".join(f'"{c}"' for c in cmd)
            path.write_text("[Desktop Entry]\nType=Application\nName=ChessBoy\n"
                            f"Path={_project_dir()}\nExec={exec_line}\n"
                            "X-GNOME-Autostart-enabled=true\n", encoding="utf-8")
        else:
            path.unlink(missing_ok=True)
