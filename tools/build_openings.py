"""Build chessboy/openings.tsv.gz from the lichess opening list (a.tsv … e.tsv, CC0).

    python tools/build_openings.py folder-with-the-tsv-files

Without a folder the files are downloaded from https://github.com/lichess-org/chess-openings.

The result has one line per position that one of the listed openings goes through:
the pieces and the side to move, the ECO code and the name of the opening it belongs to.
A position without a name of its own gets the last named one before it.
"""

from __future__ import annotations

import gzip
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import chessboy.chesscore as chess  # noqa: E402
from chessboy.openings import DATA, position_key  # noqa: E402

URL = "https://raw.githubusercontent.com/lichess-org/chess-openings/master/{}.tsv"


def rows(folder: Path | None) -> list[tuple[str, str, list[str]]]:
    """(ECO code, name, moves in SAN) of every listed opening."""
    out = []
    for volume in "abcde":
        if folder is not None:
            text = (folder / f"{volume}.tsv").read_text(encoding="utf-8")
        else:
            with urllib.request.urlopen(URL.format(volume), timeout=30) as response:
                text = response.read().decode("utf-8")
        for line in text.splitlines()[1:]:
            eco, name, pgn = line.split("\t")
            out.append((eco, name, re.sub(r"\d+\.+", " ", pgn).split()))
    return out


class Line:
    """Plays lines move by move, looking up each position's moves only once."""

    def __init__(self) -> None:
        self._moves: dict[str, dict[str, chess.Move]] = {}

    def positions(self, sans: list[str]) -> list[str]:
        board, keys = chess.Board(), []
        for san in sans:
            fen = board.fen()
            if fen not in self._moves:
                self._moves[fen] = {board.san(m).rstrip("+#"): m for m in board.legal_moves}
            board.push(self._moves[fen][san.rstrip("+#")])
            keys.append(position_key(board.fen()))
        return keys


def build(openings: list[tuple[str, str, list[str]]]) -> dict[str, tuple[str, str]]:
    line = Line()
    played = [(eco, name, line.positions(sans)) for eco, name, sans in openings]
    table = {keys[-1]: (eco, name) for eco, name, keys in played}
    before: dict[str, tuple[int, tuple[str, str]]] = {}   # unnamed position -> (ply, name before it)
    for _, _, keys in played:
        last = None
        for ply, key in enumerate(keys):
            if key in table:
                last = (ply, table[key])
            elif last is not None and last[0] > before.get(key, (-1, None))[0]:
                before[key] = last
    return table | {key: name for key, (_, name) in before.items()}


def main() -> None:
    openings = rows(Path(sys.argv[1]) if len(sys.argv) > 1 else None)
    table = build(openings)
    text = "".join(f"{key}\t{eco}\t{name}\n" for key, (eco, name) in sorted(table.items()))
    DATA.write_bytes(gzip.compress(text.encode("utf-8"), 9, mtime=0))
    print(f"{len(openings)} openings, {len(table)} positions, {DATA.stat().st_size // 1024} KB -> {DATA}")


if __name__ == "__main__":
    main()
