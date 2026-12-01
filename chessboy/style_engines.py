"""Aggressive engines that sacrifice material, downloaded the first time they are picked.

All three are free UCI programs that ChessBoy does not include. Each download is
checked against the SHA-256 of the file that was tested with ChessBoy, so a changed
or damaged file is never run.

- Patricia 5.1 (Adam Kulju, MIT): open source, strong, sacrifices it believes in.
- Rebel Maniac (Ed Schröder / Chris Whittington, freeware): second on Schröder's
  playing-style list, plays "like a maniac" at about 3300 Elo.
- Absurd 1.0 (Ed Schröder / Chris Whittington, freeware): top of every playing-style
  list; sacrifices the most and attacks recklessly, at about 2700-2800 Elo.
"""

from __future__ import annotations

import hashlib
import html
import io
import logging
import re
import shutil
import stat
import sys
import threading
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

from .config import data_dir
from .stockfish_fetch import _cpu_flags, engine_works

log = logging.getLogger(__name__)

_install_lock = threading.Lock()   # one download at a time
DRIVE_URL = "https://drive.usercontent.google.com/download?id={id}&export=download"


@dataclass(frozen=True)
class Download:
    url: str
    sha256: str
    size_mb: int
    # Inside a zip archive: the engine program. Empty when the download is the program.
    member: str = ""
    # Name the program is saved under (for a plain download).
    filename: str = ""
    # Built for processors with AVX2 (most made since about 2015).
    needs_avx2: bool = False


@dataclass(frozen=True)
class StyleEngine:
    key: str            # value of Config.engine
    name: str           # shown in the menu and status line
    style: str          # short description for the menu
    downloads: dict     # platform ("win32" / "linux") -> list of Download, best first

    def download(self) -> Download | None:
        """The build for this computer, or None if there is none."""
        builds = self.downloads.get(sys.platform, [])
        if not builds:
            return None
        flags = _cpu_flags()
        for d in builds:
            if d.needs_avx2 and flags and "avx2" not in flags:   # no flags: detection failed
                continue
            return d
        return None

    @property
    def available(self) -> bool:
        return self.download() is not None

    def folder(self) -> Path:
        return data_dir() / "engines" / self.key


ENGINES: dict[str, StyleEngine] = {e.key: e for e in (
    StyleEngine("patricia", "Patricia 5.1", "aggressive, sound sacrifices", {
        "win32": [
            Download("https://github.com/Adam-Kulju/Patricia/releases/download/5.1/patricia_v3.exe",
                     "86390f3bd328eb6d2de6e3ad07d139f719cad5187df8d6cb52f84815244ab2fb", 5,
                     filename="patricia_v3.exe", needs_avx2=True),
            Download("https://github.com/Adam-Kulju/Patricia/releases/download/5.1/patricia_v2.exe",
                     "5b3e90932771c218babf2c12ea55af8389f7bef1e5fc6c391d9415f86b4fff51", 5,
                     filename="patricia_v2.exe"),
        ],
        "linux": [
            Download("https://github.com/Adam-Kulju/Patricia/releases/download/5.1/patricia_v3",
                     "29b946070d5482090b68d63b95f5bcd149e9febc58b988bea3f2282d304cfa18", 5,
                     filename="patricia_v3", needs_avx2=True),
            Download("https://github.com/Adam-Kulju/Patricia/releases/download/5.1/patricia_v2",
                     "33f7800a7febe76ba31e2e7ae39e56c17d2f7eefa24e332c866c4c1d178a7889", 5,
                     filename="patricia_v2"),
        ],
    }),
    StyleEngine("rebel_maniac", "Rebel Maniac", "very aggressive", {
        "win32": [
            Download(DRIVE_URL.format(id="1M3h-he_Bk-AXxK71tpVvTfbfw9o4CUC7"),
                     "7d098573ab306cac5d0c305df03be893fa499f86b6b0d556e04ac84d21757489", 57,
                     member="Rebel-Maniac/Rebel-Maniac-avx2.exe", needs_avx2=True),
        ],
    }),
    StyleEngine("absurd", "Absurd 1.0", "sacrifices the most, reckless", {
        "win32": [
            Download(DRIVE_URL.format(id="1GEfB_4dzexpkKoHJxXimdjI0qy_3dXnd"),
                     "f07b87aa53116137c28cec459a9b7b3350e6e3e02bd008dee7b3168af58c0e20", 135,
                     filename="Absurd-1.0.exe"),
        ],
    }),
)}


def _open(url: str, timeout: float = 60):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (ChessBoy)"})
    return urllib.request.urlopen(req, timeout=timeout)


def drive_confirm_url(page: str, fallback: str) -> str:
    """Google Drive answers big files with a "can't scan for viruses" page whose form
    leads to the file itself. Build that form's address."""
    form = re.search(r'<form[^>]*id="download-form"[^>]*action="([^"]+)"(.*?)</form>', page, re.S) \
        or re.search(r'<form[^>]*action="([^"]+)"(.*?)</form>', page, re.S)
    if not form:
        raise RuntimeError("Google Drive did not offer the file (it may have been moved)")
    fields = re.findall(r'<input[^>]*name="([^"]+)"[^>]*value="([^"]*)"', form.group(2))
    action = html.unescape(form.group(1)) or fallback
    query = urllib.parse.urlencode([(k, html.unescape(v)) for k, v in fields])
    return action + ("&" if "?" in action else "?") + query


VERIFIED = ".verified"   # written last: the install was checked and is complete


def _fetch(url: str, dest: Path, size_mb: int, progress) -> None:
    """Download ``url`` to ``dest``, following Google Drive's virus-scan page."""
    resp = _open(url)
    if "text/html" in resp.headers.get("Content-Type", ""):
        page = resp.read().decode("utf-8", "replace")
        resp.close()
        resp = _open(drive_confirm_url(page, url))
        if "text/html" in resp.headers.get("Content-Type", ""):
            resp.close()
            raise RuntimeError("the download page changed; the file was not offered")
    total = int(resp.headers.get("Content-Length") or 0) or size_mb * 1024 * 1024
    done, shown = 0, -1
    with resp, open(dest, "wb") as out:
        while chunk := resp.read(1 << 20):
            out.write(chunk)
            done += len(chunk)
            percent = min(99, done * 100 // total) // 25 * 25
            if percent != shown and percent:
                shown = percent
                progress(f"Downloading… {percent}%")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _program_path(engine: StyleEngine, d: Download) -> Path:
    return engine.folder() / (d.member or d.filename)


def installed(engine: StyleEngine) -> Path | None:
    d = engine.download()
    if d is None:
        return None
    path = _program_path(engine, d)
    marker = engine.folder() / VERIFIED
    try:
        complete = marker.read_text().strip() == d.sha256
    except OSError:
        complete = False
    # Without the marker the download was cut off or failed its check: never run it.
    return path if complete and path.is_file() else None


def install(engine: StyleEngine, progress=lambda msg: None) -> Path:
    """Download, check and unpack the engine; returns its program."""
    d = engine.download()
    if d is None:
        raise RuntimeError(f"{engine.name} has no build for this computer")
    folder = engine.folder()
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    progress(f"Downloading {engine.name} ({d.size_mb} MB, only this once)…")
    file = folder / "download.part"   # gets its real name only once it is checked
    try:
        _fetch(d.url, file, d.size_mb, lambda msg: progress(f"{engine.name}: {msg}"))
        if _sha256(file) != d.sha256:
            raise RuntimeError("the downloaded file is not the one ChessBoy was tested with, "
                               "so it was not run")
        if not d.member:
            file.replace(folder / d.filename)
        else:
            with zipfile.ZipFile(file) as zf:
                root = d.member.split("/", 1)[0] + "/"
                for info in zf.infolist():   # the program and its opening books
                    name = info.filename
                    if not name.startswith(root) or ".." in name or name.startswith("/"):
                        continue
                    target = folder / name
                    if info.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                    else:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(zf.read(info))
            file.unlink()
        program = _program_path(engine, d)
        program.chmod(program.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        (folder / VERIFIED).write_text(d.sha256)
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return program


def ensure(engine: StyleEngine, progress=lambda msg: None) -> tuple[str, str]:
    """Path and UCI name of a working copy, downloading it the first time."""
    with _install_lock:
        path = installed(engine)
        if path is None:
            path = install(engine, progress)
    name = engine_works(path)
    if name is None:
        raise RuntimeError(f"{engine.name} was downloaded but does not start. An antivirus "
                           f"program may have blocked it; it is in {engine.folder()}.")
    return str(path), name
