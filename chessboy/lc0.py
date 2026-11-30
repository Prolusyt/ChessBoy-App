"""Leela Chess Zero (Lc0): a neural-network engine that runs on the graphics card.

ChessBoy can use it instead of Stockfish. It needs two things, both kept in
``<data dir>/lc0`` unless the settings point elsewhere: the ``lc0`` program and
a network file (``*.pb.gz``) with the trained weights.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

from .config import Config, data_dir


@dataclass(frozen=True)
class Lc0Setup:
    exe: Path
    weights: Path

    @property
    def network_name(self) -> str:
        name = self.weights.name.removesuffix(".gz").removesuffix(".pb")
        # "BT4-1024x15x32h-swa-6147500-policytune-332" -> "BT4-it332"
        if name.startswith("BT4-") and name.endswith("-332"):
            return "BT4-it332"
        # "768x15x24h-t82-swa-7464000" -> "T82"
        run = re.search(r"(?:^|-)(t\d+|bt\d+)(?:-|$)", name, re.IGNORECASE)
        return run.group(1).upper() if run else name


def _version(exe: Path) -> tuple:
    """Version from the folder name ("lc0-v0.33.0-rc0" -> (0, 33, 0, 0)); newest wins.

    A release candidate counts as older than the final release of the same version.
    """
    m = re.search(r"v(\d+)\.(\d+)(?:\.(\d+))?(-rc(\d+))?", str(exe.parent.name))
    if not m:
        return (-1,)
    major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
    final = 1 if m.group(4) is None else 0
    return (major, minor, patch, final, int(m.group(5) or 0))


def lc0_dir() -> Path:
    return data_dir() / "lc0"


def find_lc0(cfg: Config) -> Lc0Setup | None:
    """The Lc0 program and network to use, or None if Lc0 is not set up."""
    exe = Path(cfg.lc0_path) if cfg.lc0_path else None
    if exe is None or not exe.is_file():
        name = "lc0.exe" if sys.platform == "win32" else "lc0"
        found = list(lc0_dir().rglob(name)) if lc0_dir().is_dir() else []
        exe = max(found, key=_version) if found else None
    if exe is None:
        return None
    weights = Path(cfg.lc0_weights) if cfg.lc0_weights else None
    if weights is None or not weights.is_file():
        nets = {p for pattern in ("*.pb.gz", "*.pb", "*.onnx") for p in exe.parent.glob(pattern)}
        if lc0_dir().is_dir():
            nets |= {p for pattern in ("*.pb.gz", "*.pb", "*.onnx") for p in lc0_dir().rglob(pattern)}
        # The biggest network is normally the strongest one (Lc0 itself ships a small one).
        weights = max(nets, key=lambda p: p.stat().st_size) if nets else None
    if weights is None:
        return None
    return Lc0Setup(exe, weights)
