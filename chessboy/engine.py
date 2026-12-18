"""Evaluate positions with a pool of Stockfish processes."""

from __future__ import annotations

import logging
import math
import os
import sys
import threading
from collections import OrderedDict
from dataclasses import dataclass, replace
from typing import Callable

from . import chesscore as chess
from . import uci

log = logging.getLogger(__name__)

MAX_FAILURES = 2  # a position that crashed the engine this often is not tried again
AHEAD_DEPTH = 14  # searched this deep, a position's best moves are good enough to think ahead from
PV_PLIES = 10     # how much of the engine's line is kept (learn mode steps through it)
LC0_START_TIMEOUT = 180.0   # seconds Lc0 may take to start and load its network

# Windows process flags for the engines. They are console programs: without the first
# flag, every engine started from the windowed app opens its own console window. The
# second one lets everything else go first: an engine uses every core it is given, and
# at normal priority reading the screen (and any game running) would wait in line.
CREATE_NO_WINDOW = 0x08000000
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000


@dataclass(frozen=True)
class Evaluation:
    cp: int | None      # centipawns from White's point of view
    mate: int | None    # moves to mate, positive = White mates
    depth: int
    final: bool         # search finished (no further updates for this position)
    best_move: str | None = None  # engine's preferred move for the side to move, in UCI
    pv: tuple[str, ...] = ()      # full-strength principal variation in UCI, best move first
    second_move: str | None = None   # the engine's second choice (needs multipv >= 2)

    def white_share(self) -> float:
        """Fraction of the bar that is white, 0..1 (lichess's win-probability curve)."""
        if self.mate is not None:
            return 1.0 if self.mate > 0 else 0.0
        cp = max(-2000, min(2000, self.cp or 0))
        return 1.0 / (1.0 + math.exp(-0.00368208 * cp))

    def label(self) -> str:
        if self.mate is not None:
            return f"M{abs(self.mate)}"
        pawns = (self.cp or 0) / 100.0
        return f"{abs(pawns):.1f}" if abs(pawns) >= 0.05 else "0.0"


def evaluation_from_score(score: uci.PovScore, depth: int, final: bool,
                          best_move: str | None = None, pv: tuple[str, ...] = ()) -> Evaluation:
    white = score.white()
    if white.is_mate():
        mate = white.mate()
        if mate == 0:  # side to move is checkmated
            mate = -1 if score.turn == chess.WHITE else 1
        return Evaluation(None, mate, depth, final, best_move, pv)
    return Evaluation(white.score(), None, depth, final, best_move, pv)


def terminal_evaluation(board: chess.Board) -> Evaluation | None:
    """Positions that need no engine: checkmate and stalemate."""
    if board.is_checkmate():
        return Evaluation(None, -1 if board.turn == chess.WHITE else 1, 0, True)
    if board.is_stalemate() or board.is_insufficient_material():
        return Evaluation(0, None, 0, True)
    return None


def engine_options(available, base: dict, elo: int) -> dict:
    """UCI options to set: ``base`` plus the strength limit, clamped to what the engine allows."""
    opts = {k: v for k, v in base.items() if k in available}
    if elo > 0 and "UCI_LimitStrength" in available and "UCI_Elo" in available:
        bounds = available["UCI_Elo"]
        lo = bounds.min if bounds.min is not None else elo
        hi = bounds.max if bounds.max is not None else elo
        opts["UCI_LimitStrength"] = True
        opts["UCI_Elo"] = max(lo, min(hi, elo))
    return opts


class EvalService:
    """Runs analyses on worker threads and reports results through ``on_result``.

    Only positions marked as wanted are analysed; when a board changes, the
    analysis of its old position is stopped at once. Idle engines work on positions
    that will probably come next, so that their result is there the moment they do.
    """

    def __init__(self, engine_path: str, on_result: Callable[[str, Evaluation], None],
                 workers: int = 2, threads: int = 1, hash_mb: int = 64,
                 depth: int = 22, max_time: float = 4.0, elo: int = 0,
                 kind: str = "stockfish", extra_options: dict | None = None, multipv: int = 1):
        self.engine_path = engine_path
        # "stockfish" or "lc0". Lc0 is a neural network on the graphics card: it has no
        # Hash/Threads/strength options, reports a different kind of depth, and needs
        # time to load its network the first time.
        self.kind = kind
        # Lines searched at once: 2 also yields the second-best move. It costs some
        # search speed, so the app only asks for it when the second move is shown.
        self.multipv = max(1, int(multipv))
        self.on_result = on_result
        self.depth = depth
        self.max_time = max_time
        # Playing strength of the suggested move; 0 = full strength. Stockfish still
        # searches at full strength (so the evaluation stays right) and only picks a
        # weaker move at the end, as a player of that rating would.
        self.elo = 0 if kind == "lc0" else max(0, int(elo))   # Lc0 has no strength limit
        self._options = {"Threads": threads, "Hash": hash_mb} if kind != "lc0" else {}
        self._options.update(extra_options or {})
        self._cv = threading.Condition()
        self._wanted: list[str] = []          # FENs in priority order
        self._ahead: list[str] = []           # likely next positions, for idle engines
        self._busy: set[str] = set()
        self._running: dict[str, uci.Engine] = {}   # which engine is on which position
        self._loading: set[uci.Engine] = set()      # started, but not ready yet
        self._failures: dict[str, int] = {}   # positions the engine crashed on
        self._cache: OrderedDict[str, Evaluation] = OrderedDict()
        self._stopping = False
        # Can all engines search at once without slowing each other down? Two threads that
        # share a core (there are usually half as many cores as processors) do.
        self._room = kind != "lc0" and workers * threads <= (os.cpu_count() or 1) // 2
        # Every engine remembers what it searched, which makes the next position of the same
        # game much quicker. So the engine used last gets the next position if it is free.
        self._order = list(range(max(1, workers)))           # engines, last used first
        self._on: dict[int, str] = {}                        # what each of them works on
        self._threads = [threading.Thread(target=self._run, args=(i,), name=f"engine-{i}", daemon=True)
                         for i in self._order]
        for t in self._threads:
            t.start()

    def set_wanted(self, fens: list[str]) -> None:
        """Positions currently on screen. Cached results are reported immediately."""
        with self._cv:
            self._wanted = list(dict.fromkeys(fens))
            self._ahead = []
            cached = [(f, self._cache[f]) for f in self._wanted if f in self._cache]
            self._stop_useless()
            self._cv.notify_all()
        for fen, ev in cached:
            self.on_result(fen, ev)

    def set_ahead(self, fens: list[str]) -> None:
        """Positions that will probably be on screen next, to work out in idle time."""
        with self._cv:
            self._ahead = list(dict.fromkeys(fens))
            self._stop_useless()
            self._cv.notify_all()

    def set_limits(self, depth: int, max_time: float) -> None:
        """Search this deep and long from now on, also the positions on screen."""
        with self._cv:
            if depth > self.depth or max_time > self.max_time:
                for fen, ev in self._cache.items():
                    if ev.final and ev.depth:              # there is more to find out now
                        self._cache[fen] = replace(ev, final=False)
            self.depth, self.max_time = depth, max_time
            for engine in self._running.values():
                engine.stop_search()                       # it goes on with the new limits
            self._cv.notify_all()

    def gave_up(self, fen: str) -> bool:
        """The engine crashed or hung on this position: no result will come."""
        with self._cv:
            return self._failures.get(fen, 0) >= MAX_FAILURES

    def forget(self) -> None:
        """Search every position anew, e.g. so that the next game is another one."""
        with self._cv:
            self._cache.clear()
            self._failures.clear()

    def _stop_useless(self) -> None:
        for fen, engine in self._running.items():
            if not self._has_use(fen):
                engine.stop_search()         # frees its cores for the new position

    def close(self, wait: bool = True) -> None:
        """End all engines. Without ``wait`` they do it on their own in a moment."""
        with self._cv:
            self._stopping = True
            for engine in self._running.values():
                engine.stop_search()
            for engine in self._loading:
                engine.process.kill()        # Lc0 can take minutes, and asks for graphics memory
            self._cv.notify_all()
        for t in self._threads if wait else ():
            t.join(timeout=3)

    def _done(self, fen: str) -> bool:
        return (fen in self._cache and self._cache[fen].final) or \
            self._failures.get(fen, 0) >= MAX_FAILURES

    def _has_use(self, fen: str) -> bool:
        """Should ``fen`` be searched now? Likely positions must not hold up those on screen."""
        return fen in self._wanted or \
            (fen in self._ahead and all(self._done(f) or self._well_under_way(f) for f in self._wanted))

    def _well_under_way(self, fen: str) -> bool:
        return self._room and fen in self._busy and fen in self._cache \
            and self._cache[fen].depth >= AHEAD_DEPTH

    def _open_jobs(self) -> list[str]:
        jobs = [f for f in self._wanted if not self._done(f) and f not in self._busy]
        ahead = [f for f in self._ahead if not self._done(f) and f not in self._busy and self._has_use(f)]
        if not self._room:           # one at a time, or they take the cores from each other
            ahead = [] if any(self._has_use(f) for f in self._busy) else ahead[:1]
        return jobs + [f for f in ahead if f not in jobs]

    def _next_job(self, worker: int) -> str | None:
        with self._cv:
            while not self._stopping:
                # An engine that was just told to stop is free in a moment, so it counts. One
                # that is still starting can take long, so it doesn't.
                free = [w for w in self._order if w not in self._on or
                        (self._on[w] in self._running and not self._has_use(self._on[w]))]
                jobs = self._open_jobs()
                if free.index(worker) < len(jobs):
                    fen = jobs[0]
                    self._busy.add(fen)
                    self._on[worker] = fen
                    self._order.remove(worker)
                    self._order.insert(0, worker)
                    return fen
                self._cv.wait()
        return None

    def _is_wanted(self, fen: str) -> bool:
        with self._cv:
            return not self._stopping and self._has_use(fen)

    def _store(self, fen: str, ev: Evaluation) -> None:
        with self._cv:
            self._cache[fen] = ev
            self._cache.move_to_end(fen)
            while len(self._cache) > 5000:
                self._cache.popitem(last=False)
            shown = fen in self._wanted      # otherwise set_wanted reports it once it is
        if shown:
            self.on_result(fen, ev)

    def _run(self, worker: int) -> None:
        engine = None
        while True:
            fen = self._next_job(worker)
            if fen is None:
                break
            try:
                if engine is None:
                    kwargs = {}
                    if sys.platform == "win32":
                        kwargs["creationflags"] = CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS
                    # Lc0 loads its network onto the graphics card when first asked:
                    # give it time, and do it now rather than inside the first search.
                    timeout = LC0_START_TIMEOUT if self.kind == "lc0" else 10.0
                    engine = uci.Engine.popen(self.engine_path, timeout=timeout,
                                                                 **kwargs)
                    with self._cv:
                        if self._stopping:
                            break
                        self._loading.add(engine)
                    engine.configure(engine_options(engine.options, self._options, self.elo))
                    engine.ping()
                with self._cv:
                    self._loading.discard(engine)
                    self._running[fen] = engine
                self._analyse(engine, fen)
            except (uci.EngineError, uci.EngineTerminatedError, OSError,
                    TimeoutError) as exc:
                if not self._stopping:
                    log.warning("engine failed on %s: %s", fen, exc)
                with self._cv:
                    self._loading.discard(engine)
                    if len(self._failures) > 1000:
                        self._failures.clear()
                    self._failures[fen] = self._failures.get(fen, 0) + 1
                try:
                    if engine is not None:
                        engine.close()
                except Exception:  # noqa: BLE001 - the process may already be gone
                    pass
                engine = None
            finally:
                with self._cv:
                    self._running.pop(fen, None)
                    self._busy.discard(fen)
                    self._on.pop(worker, None)
                    self._cv.notify_all()
        if engine is not None:
            engine.quit()

    def _analyse(self, engine: uci.Engine, fen: str) -> None:
        board = chess.Board(fen)
        terminal = terminal_evaluation(board)
        if terminal is not None:
            self._store(fen, terminal)
            return
        lc0 = self.kind == "lc0"
        # Lc0's depth is an average over its search tree and grows slowly: limit by time.
        depth_limit, time_limit = self.depth, self.max_time
        limit = uci.Limit(time=time_limit) if lc0 else uci.Limit(depth=depth_limit, time=time_limit)
        min_depth = 1 if lc0 else 8
        with self._cv:
            earlier = self._cache.get(fen)
        if earlier is not None and not lc0:
            # Searched before and cut off: what is known already is better than a new start.
            min_depth = max(min_depth, earlier.depth)
        last_nodes = 0
        last_depth = 0
        last: Evaluation | None = None
        final_move: str | None = None
        second: str | None = None
        # A strength-limited Stockfish picks a weaker first move; a "second best" next to
        # it would mean little, so only full-strength searches report one.
        want_second = self.multipv >= 2 and not self.elo
        multipv = self.multipv if self.multipv > 1 else None
        with engine.analysis(board, limit, multipv=multipv) as analysis:
            for info in analysis:
                if analysis.stopped or not self._is_wanted(fen):
                    analysis.stop()
                    return
                if info.get("multipv", 1) == 2:
                    pv2 = info.get("pv")
                    if want_second and pv2 and "upperbound" not in info and "lowerbound" not in info:
                        second = pv2[0].uci()
                    continue
                depth = info.get("depth", 0)
                score = info.get("score")
                nodes = info.get("nodes", 0)
                # Stockfish: one update per new depth. Lc0's depth is an average that can
                # even drop while it searches, so take any Lc0 update that searched more.
                newer = nodes > last_nodes if lc0 else depth > last_depth
                if score is None or not newer or info.get("multipv", 1) != 1 \
                        or "upperbound" in info or "lowerbound" in info:
                    continue
                last_depth, last_nodes = depth, nodes
                line = tuple(m.uci() for m in info.get("pv", ())[:PV_PLIES])
                if not line and last is not None:
                    line = last.pv
                if self.elo:
                    # The principal variation is the full-strength move; the weaker
                    # pick only comes with "bestmove", so show no arrow until then.
                    best = None
                else:
                    pv = info.get("pv")
                    best = pv[0].uci() if pv else (last.best_move if last else None)
                top = best or (line[0] if line else None)
                if want_second and second == top and last is not None and last.pv:
                    # The first two lines swapped places: the old best is now the second.
                    second = last.pv[0] if last.pv[0] != top else None
                last = evaluation_from_score(score, depth, final=False, best_move=best, pv=line)
                if second and second != top:
                    last = replace(last, second_move=second)
                if depth >= min_depth:  # very shallow scores are noisy; don't flash them
                    self._store(fen, last)
            if analysis.stopped:
                return                   # cut off: what it had so far is not its final word
            if self.elo:
                chosen = analysis.wait().move
                final_move = chosen.uci() if chosen else None
            if want_second:
                # The engine's final ranking of the lines (Lc0 may stop early, before it
                # reports the second line again).
                ranked = [i.get("pv") for i in analysis.multipv]
                if len(ranked) >= 2 and ranked[1]:
                    second = ranked[1][0].uci()
        if last is not None:
            best = final_move if self.elo else last.best_move
            result = replace(last, best_move=best, second_move=second if second and second != best else None)
            if earlier is not None and not lc0 and earlier.depth > last.depth and (earlier.best_move or not best):
                result = earlier         # the limits were lowered: what it knew before is better
            # Limits raised too late for this search: it is not the last word on the position.
            raised = self.max_time > time_limit or (not lc0 and self.depth > depth_limit)
            self._store(fen, replace(result, final=not raised))
