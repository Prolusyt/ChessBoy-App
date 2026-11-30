"""Build chessboy/templates.npz from the SVG piece sets in assets/pieces.

Usage: python tools/build_templates.py [--exclude SET ...] [--out PATH]
Needs cairosvg (development only; the app itself only reads the .npz).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from chessboy.recognizer import (CELL, TEMPLATE_FILE, TYPES, cell_feature,  # noqa: E402
                                 relative_heights, save_templates)
from synth import BOARD_THEMES, _blend, piece_sets, render_piece  # noqa: E402

import cv2  # noqa: E402
import numpy as np  # noqa: E402


def _render_tile(piece_set: str, code: str, square_color, cell: int, scale: float) -> np.ndarray:
    """Render one square at ``cell`` px and bring it to CELL px like the app's crop does."""
    size = max(4, int(round(cell * scale)))
    tile = np.zeros((cell, cell, 3), np.uint8)
    tile[:] = square_color
    off = (cell - size) // 2
    _blend(tile[off:off + size, off:off + size], render_piece(piece_set, code, size))
    if cell != CELL:
        tile = cv2.resize(tile, (CELL, CELL), interpolation=cv2.INTER_LINEAR)
    return tile


# (cell size on screen, piece scale within the square)
RENDER_CONFIGS = [(64, 1.0), (64, 0.85), (36, 1.0), (22, 1.0), (15, 1.0)]


def build(exclude: set[str]) -> tuple[list, list, list, np.ndarray]:
    feats, types, colors, relh = [], [], [], []
    for piece_set in piece_sets():
        if piece_set in exclude:
            continue
        for color in "wb":
            for theme in ("lichess-brown", "chesscom-green"):
                for square_color in BOARD_THEMES[theme]:
                    for cell, scale in RENDER_CONFIGS:
                        group = []
                        for t, letter in enumerate(TYPES):
                            f = cell_feature(_render_tile(piece_set, color + letter, square_color, cell, scale))
                            if not f.occupied:
                                print(f"warning: {piece_set} {color}{letter} @{cell} not detected",
                                      file=sys.stderr)
                                continue
                            group.append((f, t))
                        if not group:
                            continue
                        rel = relative_heights([f for f, _ in group])
                        for (f, t), r in zip(group, rel):
                            feats.append(f)
                            types.append(t)
                            colors.append(1 if color == "w" else 0)
                            relh.append(r)
    return feats, types, colors, np.array(relh, np.float32)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--exclude", nargs="*", default=[])
    ap.add_argument("--out", type=Path, default=TEMPLATE_FILE)
    args = ap.parse_args()
    feats, types, colors, relh = build(set(args.exclude))
    save_templates(args.out, feats, types, colors, relh)
    print(f"wrote {len(feats)} templates to {args.out}")


if __name__ == "__main__":
    main()
