"""Talk to a chess engine (Stockfish, Lc0, ...) over the UCI protocol.

Only what ChessBoy needs: start the engine, set options, analyse one position
at a time and read its ``info`` lines while it thinks. Every call blocks the
calling thread; one :class:`Engine` belongs to one worker thread. Only
:meth:`Engine.stop_search` may be called from another thread.
"""

from __future__ import annotations

import logging
import queue
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field

from .chesscore import Board, Move, WHITE

log = logging.getLogger(__name__)


class EngineError(RuntimeError):
    """The engine answered something unusable."""


class EngineTerminatedError(EngineError):
    """The engine process ended."""


# -- scores ----------------------------------------------------------------------

@dataclass(frozen=True)
class Score:
    """A score from one side's point of view: centipawns or moves to mate."""
    cp: int | None = None
    mate_in: int | None = None    # > 0: this side mates, < 0: this side gets mated

    def is_mate(self) -> bool:
        return self.mate_in is not None

    def mate(self) -> int | None:
        return self.mate_in

    def score(self) -> int | None:
        return self.cp

    def __neg__(self) -> "Score":
        if self.mate_in is not None:
            return Score(None, -self.mate_in)
        return Score(-self.cp if self.cp is not None else None, None)


def Cp(value: int) -> Score:  # noqa: N802 - reads like a constructor
    return Score(cp=value)


def Mate(moves: int) -> Score:  # noqa: N802
    return Score(mate_in=moves)


@dataclass(frozen=True)
class PovScore:
    """A score as the engine reports it: from the side to move's point of view."""
    relative: Score
    turn: bool

    def white(self) -> Score:
        return self.relative if self.turn == WHITE else -self.relative

    def pov(self, color: bool) -> Score:
        return self.white() if color == WHITE else -self.white()


# -- limits and results ------------------------------------------------------------

@dataclass(frozen=True)
class Limit:
    depth: int | None = None
    time: float | None = None       # seconds
    nodes: int | None = None


@dataclass(frozen=True)
class BestMove:
    move: Move | None
    ponder: Move | None = None


@dataclass
class Option:
    name: str
    type: str
    default: str | None = None
    min: int | None = None
    max: int | None = None
    var: list[str] = field(default_factory=list)


def parse_option(line: str) -> Option | None:
    """``option name Skill Level type spin default 20 min 0 max 20`` -> Option."""
    words = line.split()
    if len(words) < 5 or words[0] != "option" or words[1] != "name" or "type" not in words:
        return None
    t = words.index("type")
    name = " ".join(words[2:t])
    opt = Option(name, words[t + 1] if t + 1 < len(words) else "")
    keys = {"default", "min", "max", "var"}
    i = t + 2
    while i < len(words):
        key = words[i]
        j = i + 1
        while j < len(words) and words[j] not in keys:
            j += 1
        value = " ".join(words[i + 1:j])
        if key == "default":
            opt.default = value
        elif key in ("min", "max"):
            try:
                setattr(opt, key, int(value))
            except ValueError:
                pass
        elif key == "var":
            opt.var.append(value)
        i = j
    return opt


INFO_INTS = {"depth", "seldepth", "time", "nodes", "nps", "hashfull", "tbhits", "multipv",
             "currmovenumber", "cpuload"}


def parse_info(line: str, board: Board) -> dict:
    """Turn an ``info ...`` line into a dict.

    ``score`` becomes a :class:`PovScore`, ``pv`` a list of moves (cut at the first
    move that is not legal in its position), and bound flags ``lowerbound`` /
    ``upperbound`` are set to True when present.
    """
    words = line.split()
    info: dict = {}
    i = 1
    while i < len(words):
        key = words[i]
        if key in INFO_INTS and i + 1 < len(words):
            try:
                info[key] = int(words[i + 1])
            except ValueError:
                pass
            i += 2
        elif key == "score" and i + 2 < len(words):
            kind, value = words[i + 1], words[i + 2]
            try:
                number = int(value)
            except ValueError:
                number = None
            if number is not None:
                rel = Cp(number) if kind == "cp" else Mate(number) if kind == "mate" else None
                if rel is not None:
                    info["score"] = PovScore(rel, board.turn)
            i += 3
            while i < len(words) and words[i] in ("lowerbound", "upperbound"):
                info[words[i]] = True
                i += 1
        elif key == "wdl" and i + 3 < len(words):
            try:
                info["wdl"] = tuple(int(w) for w in words[i + 1:i + 4])
            except ValueError:
                pass
            i += 4
        elif key == "pv":
            pv, b = [], board.copy(stack=False)
            for text in words[i + 1:]:
                try:
                    move = Move.from_uci(text)
                except ValueError:
                    break
                if not b.is_legal(move):
                    break
                pv.append(move)
                b.push(move)
            info["pv"] = pv
            break                      # the pv runs to the end of the line
        elif key == "string":
            info["string"] = " ".join(words[i + 1:])
            break
        elif key == "currmove" and i + 1 < len(words):
            info["currmove"] = words[i + 1]
            i += 2
        else:
            i += 1
    return info


# -- the engine ----------------------------------------------------------------------

class Engine:
    """One running engine process."""

    def __init__(self, process: subprocess.Popen, timeout: float):
        self.process = process
        self.timeout = timeout
        self.options: dict[str, Option] = {}
        self.name = ""
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._stderr: deque[str] = deque(maxlen=20)   # last error lines, for messages
        self._search_lock = threading.Lock()
        self._search: Analysis | None = None          # the search that is running
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()

    @classmethod
    def popen(cls, path: str, timeout: float = 10.0, **popen_args) -> "Engine":
        """Start the engine and do the UCI handshake."""
        process = subprocess.Popen([path], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True, bufsize=1,
                                   encoding="utf-8", errors="replace", **popen_args)
        engine = cls(process, timeout)
        try:
            engine._handshake()
        except BaseException:
            engine.close()
            raise
        return engine

    def _read_stdout(self) -> None:
        for line in self.process.stdout:
            self._lines.put(line.rstrip("\r\n"))
        self._lines.put(None)                    # the process ended

    def _read_stderr(self) -> None:
        for line in self.process.stderr:
            self._stderr.append(line.rstrip("\r\n"))

    def _send(self, text: str) -> None:
        try:
            self.process.stdin.write(text + "\n")
            self.process.stdin.flush()
        except (OSError, ValueError) as exc:
            raise EngineTerminatedError(self._died_message()) from exc

    def _died_message(self) -> str:
        detail = " | ".join(list(self._stderr)[-3:])
        return "engine process ended" + (f": {detail}" if detail else "")

    def _read(self, timeout: float | None) -> str:
        try:
            line = self._lines.get(timeout=timeout)
        except queue.Empty:
            raise TimeoutError("the engine did not answer in time") from None
        if line is None:
            self._lines.put(None)                # keep reporting the end
            raise EngineTerminatedError(self._died_message())
        return line

    def _handshake(self) -> None:
        self._send("uci")
        deadline = time.monotonic() + self.timeout
        while True:
            line = self._read(max(0.01, deadline - time.monotonic()))
            if line.startswith("id name "):
                self.name = line[len("id name "):].strip()
            elif line.startswith("option "):
                opt = parse_option(line)
                if opt is not None:
                    self.options[opt.name] = opt
            elif line.strip() == "uciok":
                return

    def configure(self, options: dict) -> None:
        for name, value in options.items():
            if isinstance(value, bool):
                value = "true" if value else "false"
            self._send(f"setoption name {name} value {value}")

    def ping(self) -> None:
        """Wait until the engine is ready (Lc0 loads its network here)."""
        self._send("isready")
        deadline = time.monotonic() + self.timeout
        while self._read(max(0.01, deadline - time.monotonic())).strip() != "readyok":
            pass

    def analysis(self, board: Board, limit: Limit, multipv: int | None = None) -> "Analysis":
        if "MultiPV" in self.options:
            self._send(f"setoption name MultiPV value {multipv or 1}")
        self._send(f"position fen {board.fen()}")
        go = ["go"]
        if limit.depth is not None:
            go += ["depth", str(limit.depth)]
        if limit.nodes is not None:
            go += ["nodes", str(limit.nodes)]
        if limit.time is not None:
            go += ["movetime", str(max(1, int(limit.time * 1000)))]
        if len(go) == 1:
            go.append("infinite")
        budget = (limit.time or 0) + self.timeout
        with self._search_lock:
            self._send(" ".join(go))
            self._search = Analysis(self, board.copy(stack=False), budget)
            return self._search

    def stop_search(self) -> None:
        """End the running search, if any. May be called from any thread.

        A deep search can be silent for a second or more, so the thread reading it
        would notice only then that nobody wants its result any more.
        """
        with self._search_lock:
            if self._search is not None:
                try:
                    self._search.send_stop()
                except EngineTerminatedError:
                    pass                     # the reading thread notices and reports it

    def quit(self) -> None:
        try:
            self._send("quit")
            self.process.wait(timeout=2)
        except (EngineError, subprocess.TimeoutExpired, OSError):
            pass
        self.close()

    def close(self) -> None:
        if self.process.poll() is None:
            try:
                self.process.kill()
            except OSError:
                pass
        for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
            try:
                stream.close()
            except (OSError, ValueError):
                pass


class Analysis:
    """A running search: iterate over its info dicts until the engine picks its move."""

    def __init__(self, engine: Engine, board: Board, budget: float):
        self.engine = engine
        self.board = board
        self._deadline = time.monotonic() + budget
        self._best: BestMove | None = None
        self._lines: dict[int, dict] = {}         # latest info per line (multipv rank)
        self.stopped = False                      # cut off before it was done

    def __enter__(self) -> "Analysis":
        return self

    def __exit__(self, *exc) -> bool:
        if self._best is None:
            try:
                self.stop()
                self.wait()
            except (EngineError, TimeoutError):
                pass
        return False

    def __iter__(self):
        while self._best is None:
            line = self.engine._read(max(0.01, self._deadline - time.monotonic()))
            if line.startswith("bestmove"):
                words = line.split()
                with self.engine._search_lock:    # from here on "stop" would hit the next search
                    self.engine._search = None
                    self._best = BestMove(_move_or_none(words[1] if len(words) > 1 else None),
                                          _move_or_none(words[3] if len(words) > 3 else None))
                return
            if line.startswith("info "):
                info = parse_info(line, self.board)
                if "string" in info and len(info) == 1:
                    continue
                if "pv" in info or "score" in info:
                    self._lines[info.get("multipv", 1)] = info
                yield info

    def stop(self) -> None:
        with self.engine._search_lock:
            self.send_stop()

    def send_stop(self) -> None:
        """Ask the engine to finish now. The caller holds the engine's search lock."""
        if not self.stopped and self._best is None:
            self.stopped = True
            self.engine._send("stop")
            # A stopped search still runs to "bestmove"; give it a fresh moment.
            self._deadline = time.monotonic() + self.engine.timeout

    def wait(self) -> BestMove:
        for _ in self:
            pass
        return self._best or BestMove(None)

    @property
    def multipv(self) -> list[dict]:
        """The latest info of every line, best line first."""
        return [self._lines[k] for k in sorted(self._lines)]


def _move_or_none(text: str | None) -> Move | None:
    if not text or text in ("(none)", "0000"):
        return None
    try:
        return Move.from_uci(text)
    except ValueError:
        return None
