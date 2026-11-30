import logging
from pathlib import Path

import chessboy.privacy as privacy


def test_home_folder_and_user_names_are_hidden(monkeypatch):
    monkeypatch.setattr(privacy.Path, "home", classmethod(lambda cls: Path(r"C:\Users\alice")))
    monkeypatch.setenv("USERNAME", "alice")
    monkeypatch.delenv("USER", raising=False)
    text = (r"using Stockfish at C:\Users\alice\Downloads\sf.exe; settings C:/Users/alice/AppData/x.json; "
            r"other D:\Users\bob\lc0.exe and /home/carol/lc0; hello alice")
    out = privacy.redact(text)
    assert "alice" not in out and "bob" not in out and "carol" not in out
    assert r"~\Downloads\sf.exe" in out and "~/AppData/x.json" in out
    assert r"D:\Users\<user>\lc0.exe" in out and "/home/<user>/lc0" in out


def test_formatter_also_cleans_tracebacks(monkeypatch):
    monkeypatch.setattr(privacy.Path, "home", classmethod(lambda cls: Path(r"C:\Users\alice")))
    formatter = privacy.RedactingFormatter("%(message)s")
    try:
        raise FileNotFoundError(r"C:\Users\alice\AppData\Roaming\ChessBoy\lc0\lc0.exe")
    except FileNotFoundError:
        record = logging.LogRecord("x", logging.ERROR, __file__, 1, "engine failed", None,
                                   __import__("sys").exc_info())
    out = formatter.format(record)
    assert "alice" not in out and r"~\AppData\Roaming\ChessBoy" in out
