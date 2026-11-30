"""Entry point: ``python -m chessboy`` starts the tray app.

``python -m chessboy --image screenshot.png`` reads the boards in a saved
screenshot instead, which is handy for checking what the app sees.
"""

from __future__ import annotations

import argparse
import sys
import time


def analyse_image(path: str, annotate: str | None, depth: int) -> int:
    import cv2
    from . import chesscore as chess

    from . import stockfish_fetch
    from .config import Config
    from .engine import EvalService
    from .scanner import Scanner

    img = cv2.imread(path)
    if img is None:
        print(f"cannot read {path}", file=sys.stderr)
        return 1
    img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    cfg = Config.load()
    scanner = Scanner(cfg.min_board_px)
    scanner.orientation = cfg.orientation
    scanner.default_turn = {"white": chess.WHITE, "black": chess.BLACK}.get(cfg.default_turn)
    found = [(region, rec) for region, rec, _crop, _fresh in scanner.read_image(img)]
    print(f"{len(found)} board(s) found")

    results = {}
    engine = None
    fens = [rec.board.fen() for _, rec in found if rec.board]
    if fens:
        path_ = stockfish_fetch.ensure_engine(cfg.engine_path, print)
        engine = EvalService(path_, lambda f, e: results.__setitem__(f, e), workers=cfg.engines,
                             depth=depth, max_time=cfg.max_time)
        engine.set_wanted(fens)
        deadline = time.time() + cfg.max_time * len(fens) + 10
        while time.time() < deadline and not all(f in results and results[f].final for f in fens):
            time.sleep(0.1)
        engine.close()

    out = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
    for i, (region, rec) in enumerate(found, 1):
        x, y, s, _ = region.rect()
        if rec.board is None:
            text = "unreadable position"
        else:
            ev = results.get(rec.board.fen())
            sign = "" if ev is None or ev.white_share() >= 0.5 else "-"
            best = ""
            if ev is not None and ev.best_move:
                best = f"  best {rec.board.san(chess.Move.from_uci(ev.best_move))}"
            text = f"{rec.board.fen()}  eval {sign}{ev.label() if ev else '?'}{best}" + \
                ("" if rec.turn_known else "  (side to move guessed)")
        print(f"#{i} at x={x} y={y} size={s}: {text}")
        cv2.rectangle(out, (x, y), (x + s, y + s), (0, 0, 255), 2)
        cv2.putText(out, f"#{i}", (x + 4, y + 20), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
    if annotate:
        cv2.imwrite(annotate, out)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="chessboy", description="Evaluation bars next to every chessboard on screen.")
    ap.add_argument("--image", help="read boards from a screenshot file instead of the screen")
    ap.add_argument("--annotate", help="with --image: save a copy marking the boards found")
    ap.add_argument("--depth", type=int, default=20, help="with --image: search depth")
    args = ap.parse_args()
    if args.image:
        return analyse_image(args.image, args.annotate, args.depth)
    import signal

    from .app import main as run_app
    signal.signal(signal.SIGINT, signal.SIG_DFL)  # Ctrl+C quits when run from a terminal
    return run_app()


if __name__ == "__main__":
    sys.exit(main())
