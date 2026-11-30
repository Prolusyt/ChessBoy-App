"""Find or download the newest official Stockfish release."""

from __future__ import annotations

import io
import json
import logging
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

from .config import data_dir

log = logging.getLogger(__name__)

RELEASES_API = "https://api.github.com/repos/official-stockfish/Stockfish/releases?per_page=15"
# Used if the GitHub API is unreachable (rate limits); newest known good release.
FALLBACK_TAG = "sf_19"
DOWNLOAD_URL = "https://github.com/official-stockfish/Stockfish/releases/download/{tag}/{asset}"


def engines_dir() -> Path:
    path = data_dir() / "stockfish"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _cpu_flags() -> set[str]:
    flags: set[str] = set()
    try:
        if sys.platform.startswith("linux"):
            for line in Path("/proc/cpuinfo").read_text().splitlines():
                if line.startswith("flags"):
                    flags.update(line.split(":", 1)[1].split())
                    break
        elif sys.platform == "darwin":
            out = subprocess.run(["sysctl", "-a"], capture_output=True, text=True, timeout=5).stdout
            for line in out.splitlines():
                if line.startswith(("machdep.cpu.features", "machdep.cpu.leaf7_features")):
                    flags.update(f.lower() for f in line.split(":", 1)[1].split())
        elif sys.platform == "win32":
            import ctypes
            present = ctypes.windll.kernel32.IsProcessorFeaturePresent
            if present(40):  # PF_AVX2_INSTRUCTIONS_AVAILABLE
                flags.add("avx2")
            if present(37):  # PF_SSE4_1_INSTRUCTIONS_AVAILABLE
                flags.update({"sse4_1", "popcnt"})
    except Exception:  # noqa: BLE001 - detection is best effort
        pass
    return flags


def _per_cpu_candidates() -> list[str]:
    """Asset names of releases before Stockfish 19, best first."""
    machine = platform.machine().lower()
    arm = machine in ("arm64", "aarch64")
    if sys.platform == "darwin":
        if arm:
            return ["stockfish-macos-m1-apple-silicon.tar"]
        names = ["stockfish-macos-x86-64-avx2.tar", "stockfish-macos-x86-64-sse41-popcnt.tar",
                 "stockfish-macos-x86-64.tar"]
    elif sys.platform == "win32":
        if arm:
            return ["stockfish-windows-armv8-dotprod.zip", "stockfish-windows-armv8.zip"]
        names = ["stockfish-windows-x86-64-avx2.zip", "stockfish-windows-x86-64-sse41-popcnt.zip",
                 "stockfish-windows-x86-64.zip"]
    else:
        if arm:
            return ["stockfish-android-armv8-dotprod.tar", "stockfish-android-armv8.tar"]
        names = ["stockfish-ubuntu-x86-64-avx2.tar", "stockfish-ubuntu-x86-64-sse41-popcnt.tar",
                 "stockfish-ubuntu-x86-64.tar"]
    flags = _cpu_flags()
    if "avx2" not in flags:
        names = [n for n in names if "avx2" not in n]
    if not {"sse4_1", "popcnt"} <= flags and flags:
        names = [n for n in names if "sse41" not in n]
    return names


def asset_candidates() -> list[str]:
    """Release asset names for this machine, best first.

    Since Stockfish 19 there is one "universal" build per platform that picks the
    fastest code for the CPU itself; older releases have one build per CPU level.
    """
    machine = platform.machine().lower()
    arm = machine in ("arm64", "aarch64")
    if sys.platform == "darwin":
        universal = ["stockfish-macos-universal.tar.gz"]
    elif sys.platform == "win32":
        universal = ["stockfish-windows-arm64-universal.zip" if arm else
                     "stockfish-windows-x86-64-universal.zip"]
    else:
        universal = ["stockfish-linux-arm64-universal.tar.gz" if arm else
                     "stockfish-linux-x86-64-universal.tar.gz"]
    return universal + _per_cpu_candidates()


def _http_get(url: str, timeout: float = 60) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "ChessBoy"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def latest_release() -> tuple[str, dict[str, str]]:
    """Return (tag, {asset name: download url}) of the newest stable release."""
    try:
        releases = json.loads(_http_get(RELEASES_API, timeout=20))
        for rel in releases:
            if rel.get("draft") or rel.get("prerelease") or not rel["tag_name"].startswith("sf_"):
                continue
            assets = {a["name"]: a["browser_download_url"] for a in rel.get("assets", [])}
            if assets:
                return rel["tag_name"], assets
    except Exception as exc:  # noqa: BLE001
        log.warning("could not query Stockfish releases (%s); using %s", exc, FALLBACK_TAG)
    return FALLBACK_TAG, {name: DOWNLOAD_URL.format(tag=FALLBACK_TAG, asset=name)
                          for name in asset_candidates()}


def _extract_binary(archive: bytes, name: str, dest: Path) -> Path:
    """Pull the engine executable out of a release archive."""
    # The archive also holds the source code and documents: prefer the file named like
    # the archive ("stockfish-windows-x86-64-universal.exe" in "...-universal.zip").
    stem = name.removesuffix(".zip").removesuffix(".gz").removesuffix(".tar").lower()

    def rank(member: str) -> int:
        base = member.rsplit("/", 1)[-1].lower()
        if base in (stem, stem + ".exe"):
            return 2
        if base.startswith("stockfish") and not base.endswith((".md", ".txt", ".sh", ".cff", ".h", ".cpp")):
            return 1
        return 0

    dest.mkdir(parents=True, exist_ok=True)
    if name.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(archive)) as zf:
            files = [m for m in zf.namelist() if not m.endswith("/") and rank(m)]
            if not files:
                raise RuntimeError(f"no engine inside {name}")
            member = max(files, key=rank)
            target = dest / member.rsplit("/", 1)[-1]
            target.write_bytes(zf.read(member))
    else:
        with tarfile.open(fileobj=io.BytesIO(archive)) as tf:   # also reads .tar.gz
            files = [m for m in tf.getmembers() if m.isfile() and rank(m.name)]
            if not files:
                raise RuntimeError(f"no engine inside {name}")
            member = max(files, key=lambda m: rank(m.name))
            target = dest / member.name.rsplit("/", 1)[-1]
            target.write_bytes(tf.extractfile(member).read())
    target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return target


def engine_works(path: Path | str) -> str | None:
    """Run the UCI handshake; returns the engine's name, or None if it fails."""
    try:
        kwargs = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
        out = subprocess.run([str(path)], input="uci\nquit\n", capture_output=True, text=True,
                             timeout=15, **kwargs).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    for line in out.splitlines():
        if line.startswith("id name "):
            return line[len("id name "):].strip()
    return None


def installed_engine() -> Path | None:
    """The newest previously downloaded engine, if any."""
    found = []
    for path in engines_dir().glob("sf_*/*"):
        if path.is_file() and path.name.lower().startswith("stockfish"):
            found.append(path)

    def tag_key(p: Path):
        parts = p.parent.name[3:].split(".")
        return [int(x) if x.isdigit() else 0 for x in parts]

    return max(found, key=tag_key) if found else None


def download_latest(progress=lambda msg: None) -> Path:
    tag, assets = latest_release()
    errors = []
    for name in asset_candidates():
        if name not in assets:
            continue
        progress(f"Downloading Stockfish {tag[3:]} ({name})…")
        try:
            data = _http_get(assets[name], timeout=300)
            target_dir = engines_dir() / tag
            if target_dir.exists():
                shutil.rmtree(target_dir)
            path = _extract_binary(data, name, target_dir)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{name}: {exc}")
            continue
        if engine_works(path):
            return path
        errors.append(f"{name}: does not run on this CPU")
    raise RuntimeError("Could not install Stockfish: " + "; ".join(errors or ["no matching build"]))


def ensure_engine(configured: str = "", progress=lambda msg: None, update: bool = False) -> str:
    """Return a working engine path: configured > downloaded > on PATH > fresh download."""
    if configured and engine_works(configured):
        return configured
    if not update:
        existing = installed_engine()
        if existing and engine_works(existing):
            return str(existing)
        on_path = shutil.which("stockfish")
        if on_path and engine_works(on_path):
            return on_path
    return str(download_latest(progress))


def is_newest_installed() -> bool:
    installed = installed_engine()
    return installed is not None and installed.parent.name == latest_release()[0]
