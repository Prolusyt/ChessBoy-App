"""Names the opening of the game on a board, and tells when it leaves the known lines.

The list of openings is the one lichess uses (https://github.com/lichess-org/chess-openings,
CC0), prepared by tools/build_openings.py. A position is looked up by its pieces and the side
to move, so a game that gets there by another order of moves has the same name.
"""

from __future__ import annotations

import gzip
import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from . import chesscore as chess

log = logging.getLogger(__name__)

DATA = Path(__file__).resolve().parent / "openings.tsv.gz"
REMEMBERED = 600     # positions per board whose opening is kept for stepping back


@dataclass(frozen=True)
class Opening:
    eco: str
    name: str
    in_book: bool = True          # the position itself is part of a known line
    left_by: str | None = None    # the move that left the known lines, e.g. "White's Nh3"

    def status(self) -> str:
        if self.in_book:
            return "Known theory"
        return f"Out of theory since {self.left_by}" if self.left_by else "Out of theory"


def position_key(fen: str) -> str:
    return " ".join(fen.split(" ", 2)[:2])


@lru_cache(maxsize=1)
def _table() -> dict[str, tuple[str, str]]:
    try:
        lines = gzip.decompress(DATA.read_bytes()).decode("utf-8").splitlines()
    except (OSError, EOFError, ValueError):
        log.exception("no opening names")
        return {}
    table = {}
    for line in lines:
        key, eco, name = line.split("\t")
        table[key] = (eco, name)
    return table


def lookup(fen: str) -> Opening | None:
    found = _table().get(position_key(fen))
    return Opening(*found) if found else None


def _move_between(old_fen: str, new_fen: str) -> str | None:
    """The single move that leads from one position to the next, like "White's Nh3"."""
    board = chess.Board(old_fen)
    side = "White" if board.turn == chess.WHITE else "Black"
    target = position_key(new_fen)
    for move in board.legal_moves:
        board.push(move)
        arrived = position_key(board.fen()) == target
        board.pop()
        if arrived:
            return f"{side}'s {board.san(move)}"
    return None


class OpeningTracker:
    """The opening of the game on one board."""

    def __init__(self) -> None:
        self.current: Opening | None = None
        self._fen: str | None = None
        self._game = 0
        self._seen: dict[str, Opening | None] = {}

    def update(self, fen: str, game: int) -> Opening | None:
        """``game`` changes whenever the position did not come from the last one by a move."""
        if fen == self._fen:
            return self.current
        found = lookup(fen)
        if found is None:
            before = self.current
            if self._fen is None or game != self._game:
                found = self._seen.get(position_key(fen))     # stepped back to a known position
            elif before is not None:
                left_by = _move_between(self._fen, fen) if before.in_book else before.left_by
                found = Opening(before.eco, before.name, False, left_by)
        self.current, self._fen, self._game = found, fen, game
        if len(self._seen) >= REMEMBERED:
            self._seen.clear()
        self._seen[position_key(fen)] = found
        return found
