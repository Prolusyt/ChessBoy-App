"""Measure detection + recognition accuracy on synthetic screenshots.

With --holdout every piece set is tested against templates built without it,
which approximates an unseen website piece set.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from collections import Counter  # noqa: E402

import chessboy.chesscore as chess  # noqa: E402

from build_templates import build  # noqa: E402
from chessboy.detector import crop_board, detect_boards  # noqa: E402
from chessboy.recognizer import TemplateBank, recognize, save_templates  # noqa: E402
from synth import BOARD_THEMES, page, paste, piece_sets, render_board  # noqa: E402

POSITIONS = [
    ("rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1", ("e2", "e4")),
    ("r1bqkb1r/pppp1ppp/2n2n2/4p3/2B1P3/5N2/PPPP1PPP/RNBQK2R w KQkq - 4 4", ("g8", "f6")),
    ("r2q1rk1/pp2bppp/2n1bn2/3p4/3P4/2NBBN2/PP3PPP/R2Q1RK1 b - - 0 11", ("c1", "e3")),
    ("8/5pk1/6p1/3R4/8/6PP/r4PK1/8 w - - 0 40", ("a7", "a2")),
    ("4k3/8/8/8/8/8/4P3/4K3 w - - 0 1", ()),
    ("r3k2r/1bqnbppp/p2ppn2/1p6/3NPP2/P1N1B3/1PPQB1PP/2KR3R w kq - 1 12", ("d7", "d6")),
]


KINDS: Counter = Counter()


def run(sets: list[str], holdout: bool, cells=(64, 40, 24, 16)) -> None:
    total_sq = wrong_sq = boards_ok = boards_total = missed = turn_ok = 0
    themes = list(BOARD_THEMES)
    for si, piece_set in enumerate(sets):
        if holdout:
            tmp = Path(tempfile.mkdtemp()) / "t.npz"
            save_templates(tmp, *build({piece_set}))
            bank = TemplateBank(tmp)
        else:
            bank = TemplateBank()
        set_wrong = set_total = 0
        for pi, (fen, hl) in enumerate(POSITIONS):
            cell = cells[pi % len(cells)]
            flipped = pi % 3 == 2
            theme = themes[(pi + si) % len(themes)]
            img = page()
            paste(img, render_board(fen, cell, piece_set, theme, flipped, hl,
                                    coords=pi % 2 == 0), 100, 60)
            found = detect_boards(img)
            boards_total += 1
            if len(found) != 1:
                missed += 1
                print(f"  {piece_set} pos{pi}: detected {len(found)} boards")
                continue
            b = found[0]
            rec = recognize(crop_board(img, b), bank, b.light, b.dark)
            truth = chess.Board(fen)
            got = rec.board
            if got is None:
                print(f"  {piece_set} pos{pi}: invalid read")
                set_wrong += 64
                set_total += 64
                continue
            errors = [chess.square_name(s) for s in chess.SQUARES if got.piece_at(s) != truth.piece_at(s)]
            for s in chess.SQUARES:
                a, b = truth.piece_at(s), got.piece_at(s)
                if a == b:
                    continue
                if a is None or b is None:
                    KINDS["occupancy"] += 1
                elif a.color != b.color:
                    KINDS["color"] += 1
                else:
                    KINDS[f"type {a.symbol().upper()}->{b.symbol().upper()}"] += 1
            set_wrong += len(errors)
            set_total += 64
            if not errors:
                boards_ok += 1
            if got.turn == truth.turn:
                turn_ok += 1
            if errors or got.turn != truth.turn:
                print(f"  {piece_set} pos{pi} cell={cell}: wrong {errors[:6]} turn_ok={got.turn == truth.turn}")
        total_sq += set_total
        wrong_sq += set_wrong
        print(f"{piece_set:10s} square accuracy {(1 - set_wrong / max(1, set_total)):.3f}")
    print(f"\nboards detected {boards_total - missed}/{boards_total}, perfect positions "
          f"{boards_ok}/{boards_total}, side to move right {turn_ok}/{boards_total}, "
          f"square accuracy {(1 - wrong_sq / max(1, total_sq)):.4f}")
    print("error kinds:", dict(KINDS.most_common()))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--holdout", action="store_true")
    ap.add_argument("--sets", nargs="*", default=None)
    a = ap.parse_args()
    run(a.sets or piece_sets(), a.holdout)
