"""Tray application: scans the screen and keeps evaluation bars next to every board."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from dataclasses import replace

from . import chesscore as chess
from PySide6.QtCore import QObject, QPoint, QRect, QThread, QUrl, Signal, Slot
from PySide6.QtGui import QAction, QActionGroup, QColor, QDesktopServices, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from . import autostart, stockfish_fetch, style_engines
from .lc0 import find_lc0, lc0_dir
from .config import Config, data_dir
from .engine import AHEAD_DEPTH, EvalService, Evaluation
from .learn_panel import LearnPanel
from .overlay import BarState, OverlayManager
from .privacy import RedactingFormatter
from .scanner import FoundBoard, Scanner, ScreenGeometry
from .stability import PositionFilter, next_fen
from .teacher import Explanation, explain, threat_fen

log = logging.getLogger(__name__)

PEEK_PAUSE_MS = 20   # between two quick looks at the known boards (never less than one took)
SETTLE_S = 0.15      # how long a scan that is due waits for a moving piece
BOARD_GRACE_S = 0.9  # a board missed by a scan or two (e.g. while an arrow is drawn) keeps its bar

# Choices for the strength of the suggested move (Elo; 0 = full strength).
STRENGTH_LEVELS = [
    (0, "Full strength"),
    (2800, "2800 Elo – world class"),
    (2500, "2500 Elo – grandmaster"),
    (2200, "2200 Elo – master"),
    (2000, "2000 Elo – expert"),
    (1800, "1800 Elo – strong club player"),
    (1500, "1500 Elo – club player"),
    (1320, "1320 Elo – beginner (weakest)"),
]


class ScanThread(QThread):
    boards_found = Signal(list)        # list[FoundBoard]
    learned = Signal(int)              # number of piece sets learned on request

    def __init__(self, cfg: Config):
        super().__init__()
        self.cfg = cfg
        self.screens: list[ScreenGeometry] = []
        self.enabled = True
        self.learn_requested = False
        self.forget_requested = False
        self._stop = False

    def stop(self) -> None:
        self._stop = True
        self.wait(3000)

    def run(self) -> None:
        scanner = Scanner(self.cfg.min_board_px)
        while not self._stop:
            started = time.monotonic()
            scanner.orientation = self.cfg.orientation
            scanner.default_turn = {"white": chess.WHITE, "black": chess.BLACK}.get(self.cfg.default_turn)
            if self.forget_requested:
                self.forget_requested = False
                scanner.forget_learned()
            if self.enabled and self.screens:
                learn = self.learn_requested
                self.learn_requested = False
                try:
                    boards, learned = scanner.scan(list(self.screens), learn=learn)
                except Exception:  # noqa: BLE001 - keep scanning after odd frames
                    log.exception("scan failed")
                    boards, learned = [], 0
                self.boards_found.emit(boards)
                if learn:
                    self.learned.emit(learned)
            self._watch(scanner, started + self.cfg.scan_interval_ms / 1000)
        scanner.close()

    def _watch(self, scanner: Scanner, until: float) -> None:
        """Wait for the next scan at ``until``, but report a move on a known board at once."""
        pause = PEEK_PAUSE_MS / 1000
        while not self._stop:
            if not (self.enabled and self.screens):
                self.msleep(50)
                if (self.enabled and self.screens) or time.monotonic() >= until:
                    return       # switched on again: scan first, the boards may have changed
                continue
            if self.learn_requested:
                return
            self.msleep(int(pause * 1000))
            started = time.monotonic()
            try:
                boards = scanner.peek(list(self.screens))
            except Exception:  # noqa: BLE001 - the next scan meets it again and logs it
                self.msleep(max(30, int((until - started) * 1000)))
                return
            if boards is not None:
                self.boards_found.emit(boards)
            now = time.monotonic()
            # A piece that is moving when the scan is due is waited for a little: in between
            # it seems to stand on squares it only passes.
            if now >= (until + SETTLE_S if scanner.unsettled else until):
                return
            # Something moved: look again at once, reading it took long enough. Otherwise
            # never spend most of the time looking, however big the boards are.
            pause = 0.005 if scanner.unsettled else max(PEEK_PAUSE_MS / 1000, now - started)


class EngineBridge(QObject):
    """Moves engine results (from worker threads) onto the GUI thread."""
    result = Signal(str, object)
    ready = Signal(str, str, str)      # path, engine name, kind ("stockfish" / "lc0" / "style")
    style_failed = Signal(str, str)    # aggressive engine key, error
    failed = Signal(str)
    status = Signal(str)


def _tells_next_moves(ev: Evaluation) -> bool:
    return ev.final or ev.depth >= AHEAD_DEPTH


def tray_icon() -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(QColor(0, 0, 0, 0))
    p = QPainter(pix)
    p.fillRect(8, 4, 48, 56, QColor(40, 40, 40))
    p.fillRect(12, 30, 40, 26, QColor(245, 245, 245))
    p.fillRect(12, 8, 40, 22, QColor(70, 66, 62))
    p.end()
    return QIcon(pix)


class App(QObject):
    def __init__(self, qapp: QApplication):
        super().__init__()
        self.qapp = qapp
        self.cfg = Config.load()
        self.engine: EvalService | None = None
        self.engine_name = "Stockfish (starting…)"
        self._engine_path = ""
        self._engine_kind = "stockfish"
        self._engine_gen = 0
        self.evals: dict[str, Evaluation] = {}
        self.boards: dict[int, FoundBoard] = {}   # stable id -> board
        self.filters: dict[int, PositionFilter] = {}
        self._seen: dict[int, float] = {}          # id -> when the board was last found
        self._last_eval: dict[int, Evaluation] = {}
        self._next_id = 0
        self.overlay = OverlayManager(self.cfg.bar_width, self.cfg.show_numbers)
        self.panel: LearnPanel | None = None
        self._panel_board: int | None = None

        self.bridge = EngineBridge()
        self.bridge.result.connect(self._on_result)
        self.bridge.ready.connect(self._on_engine_ready)
        self.bridge.failed.connect(self._on_engine_failed)
        self.bridge.status.connect(lambda msg: self._notify(msg))
        self.bridge.style_failed.connect(self._on_style_failed)
        self._engine_actions: dict[str, QAction] = {}

        self.scan = ScanThread(self.cfg)
        self.scan.enabled = self.cfg.enabled_on_start
        self.scan.boards_found.connect(self._on_boards)
        self.scan.learned.connect(self._on_learned)

        self._build_tray()
        self._update_screens()
        qapp.screenAdded.connect(lambda _s: self._update_screens())
        qapp.screenRemoved.connect(lambda _s: self._update_screens())
        qapp.primaryScreenChanged.connect(lambda _s: self._update_screens())
        self.scan.start()
        self._start_engine()

    # -- engine --------------------------------------------------------------
    def _start_engine(self, update: bool = False) -> None:
        if self.cfg.engine == "lc0" and not update:
            setup = find_lc0(self.cfg)
            if setup is not None:
                self.engine_name = "Leela (starting on the graphics card…)"
                self._update_status()
                name = f"Lc0 · {setup.network_name}"
                self.bridge.ready.emit(str(setup.exe), name, "lc0")
                return
            self._notify("Leela (Lc0) is not set up, so Stockfish is used. Put lc0 and a "
                         f"network file into {lc0_dir()}.")
        style = style_engines.ENGINES.get(self.cfg.engine)
        if style is not None and not update:
            self._start_style_engine(style)
            return

        def work():
            try:
                if update and stockfish_fetch.is_newest_installed():
                    self.bridge.status.emit("Stockfish is already the newest release.")
                    return
                path = stockfish_fetch.ensure_engine(self.cfg.engine_path, self.bridge.status.emit,
                                                     update=update)
                name = stockfish_fetch.engine_works(path) or "Stockfish"
                if update and self.cfg.engine != "stockfish" and self._engine_kind != "stockfish":
                    # The chosen engine stays in charge; the new Stockfish is used once
                    # switched to.
                    self.bridge.status.emit(f"Updated to {name}. Pick it in the Engine menu to use it.")
                    return
                self.bridge.ready.emit(path, name, "stockfish")
            except Exception as exc:  # noqa: BLE001
                log.exception("no engine")
                self.bridge.failed.emit(str(exc))
        threading.Thread(target=work, daemon=True).start()

    def _start_style_engine(self, style: "style_engines.StyleEngine") -> None:
        """Start an aggressive engine, downloading it the first time it is picked."""
        first = style_engines.installed(style) is None
        self.engine_name = f"{style.name} ({'downloading' if first else 'starting'}…)"
        self._update_status()

        def work():
            try:
                path, _uci_name = style_engines.ensure(style, self.bridge.status.emit)
                if first:
                    self.bridge.status.emit(f"{style.name} is installed and analysing.")
                self.bridge.ready.emit(path, style.name, "style")
            except Exception as exc:  # noqa: BLE001
                log.exception("could not start %s", style.name)
                self.bridge.style_failed.emit(style.key, str(exc))
        threading.Thread(target=work, daemon=True).start()

    @Slot(str, str)
    def _on_style_failed(self, key: str, message: str) -> None:
        name = style_engines.ENGINES[key].name
        self._notify(f"Could not set up {name}: {message}\nStockfish is used instead.")
        if self.cfg.engine == key:
            self._set_cfg("engine", "stockfish")
            if "stockfish" in self._engine_actions:
                self._engine_actions["stockfish"].setChecked(True)
            self._start_engine()

    @Slot(str, str, str)
    def _on_engine_ready(self, path: str, name: str, kind: str = "stockfish") -> None:
        if kind != "style" and self.cfg.engine in style_engines.ENGINES:
            # A Stockfish start or update that finished after an aggressive engine was
            # picked: that engine replaces the running one once it is ready.
            return
        if kind == "style":
            key = next((k for k, e in style_engines.ENGINES.items() if e.name == name), "")
            if self.cfg.engine != key:   # another engine was picked while this one downloaded
                return
            act = self._engine_actions.get(key)
            if act is not None:
                act.setText(self._style_menu_text(style_engines.ENGINES[key]))
        if self.engine is not None:
            self.engine.close()
        self.engine_name = name
        self._engine_path = path
        self._engine_kind = kind
        self._engine_gen += 1
        gen = self._engine_gen

        def on_result(fen: str, ev: Evaluation) -> None:
            if gen == self._engine_gen:  # drop late results of a replaced engine pool
                self.bridge.result.emit(fen, ev)

        if kind == "lc0":
            setup = find_lc0(self.cfg)
            extra = {"WeightsFile": str(setup.weights)} if setup else {}
            if self.cfg.lc0_backend:
                extra["Backend"] = self.cfg.lc0_backend
            self.engine = EvalService(path, on_result, workers=self.cfg.lc0_engines,
                                      max_time=self.cfg.max_time, kind="lc0", extra_options=extra,
                                      multipv=2 if self.cfg.show_second_move else 1)
        else:
            # The aggressive engines have no Elo limit: they always play their own style.
            self.engine = EvalService(path, on_result,
                                      workers=self.cfg.engines, threads=self.cfg.engine_threads,
                                      hash_mb=self.cfg.hash_mb, depth=self.cfg.depth,
                                      max_time=self.cfg.max_time,
                                      elo=self.cfg.engine_elo if kind == "stockfish" else 0,
                                      multipv=2 if self.cfg.show_second_move else 1)
        self.evals.clear()
        self._last_eval.clear()
        self._update_status()
        self._push_wanted()
        self._refresh_overlays()
        log.info("using %s at %s (strength %s)", name, path, self.cfg.engine_elo or "full")

    def _set_strength(self, elo: int) -> None:
        self._set_cfg("engine_elo", elo)
        if self.engine is not None:  # restart the pool so cached moves of the old strength go
            self._on_engine_ready(self._engine_path, self.engine_name, self._engine_kind)

    def _set_engine_kind(self, kind: str) -> None:
        if kind == self.cfg.engine:
            return
        self._set_cfg("engine", kind)
        self._start_engine()

    @Slot(str)
    def _on_engine_failed(self, message: str) -> None:
        if self.engine is None:  # a failed update keeps the engine that already works
            self.engine_name = "Stockfish unavailable"
        self._update_status()
        self._notify(f"{message}\nSet \"engine_path\" in the settings file to a Stockfish binary.")

    @Slot(str, object)
    def _on_result(self, fen: str, ev: Evaluation) -> None:
        self.evals[fen] = ev
        self._refresh_overlays()
        if self.engine is not None and _tells_next_moves(ev):
            self.engine.set_ahead(self._likely_fens())   # now it is known what will probably be played

    def _push_wanted(self) -> None:
        if self.engine is not None:
            self.engine.set_wanted(self._wanted_fens())

    def _likely_fens(self) -> list[str]:
        """Positions after the engine's favourite moves on the biggest board."""
        readable = [b for b in self.boards.values() if b.fen]
        if not self.cfg.think_ahead or not readable:
            return []
        fen = max(readable, key=lambda b: b.size).fen
        ev = self.evals.get(fen)
        if ev is None or not _tells_next_moves(ev):
            return []
        moves = dict.fromkeys(m for m in (ev.best_move, ev.second_move, *ev.pv[:1]) if m)
        return [f for f in (next_fen(fen, m) for m in moves) if f]

    def _wanted_fens(self) -> list[str]:
        """Positions to analyse: every board, then (learn mode) the opponent's threat."""
        fens = [b.fen for b in self.boards.values() if b.fen]
        learn = self._learn_board()
        if learn is not None and self._is_mine(learn[1]):
            threat = threat_fen(learn[1].fen)
            if threat:
                fens.append(threat)
        return fens

    # -- learn mode ------------------------------------------------------------
    def _learn_board(self) -> tuple[int, FoundBoard] | None:
        """The board learn mode explains: the biggest readable one on screen."""
        if not self.cfg.learn_mode or not self.scan.enabled:
            return None
        readable = [(bid, b) for bid, b in self.boards.items() if b.fen]
        return max(readable, key=lambda item: item[1].size) if readable else None

    def _user_color(self, b: FoundBoard) -> bool:
        return chess.BLACK if b.flipped else chess.WHITE

    def _is_mine(self, b: FoundBoard) -> bool:
        """Is it the user's turn? The user plays the side at the bottom, unless the arrow
        is set to show the move for whoever is to move."""
        if self.cfg.best_move_for == "to_move":
            return True
        return chess.Board(b.fen).turn == self._user_color(b)

    def _explanation(self, b: FoundBoard) -> Explanation | None:
        ev = self.evals.get(b.fen)
        if ev is None:
            return None
        if self._is_mine(b):
            if not ev.best_move:
                return None
            threat = threat_fen(b.fen)
            tev = self.evals.get(threat) if threat else None
            return explain(b.fen, ev.best_move, ev.pv, ev.cp, ev.mate,
                           tev.pv[0] if tev is not None and tev.pv else None,
                           tev.cp if tev is not None else None, tev.mate if tev is not None else None)
        # The opponent's turn: explain what they will most likely play (full strength).
        move = ev.pv[0] if ev.pv else ev.best_move
        return explain(b.fen, move, ev.pv, ev.cp, ev.mate) if move else None

    def _update_panel(self, learn: tuple[int, FoundBoard] | None,
                      ex: Explanation | None) -> None:
        if learn is None or not self.overlay.visible:
            if self.panel is not None:
                self.panel.hide()
            return
        bid, b = learn
        if self.panel is None:
            self.panel = LearnPanel()
            self.panel.close_requested.connect(lambda: self.learn_action.setChecked(False))
        if bid != self._panel_board:   # a different board: forget where the panel was dragged
            self._panel_board = bid
            self.panel.drag_offset = QPoint(0, 0)
        ev = self.evals.get(b.fen) or self._last_eval.get(bid)
        if ev is None:
            eval_text = "…"
        else:
            sign = "" if ev.label() == "0.0" else ("+" if ev.white_share() >= 0.5 else "-")
            eval_text = sign + ev.label()
        second_san = None
        ev_now = self.evals.get(b.fen)
        if self._is_mine(b) and self.cfg.show_second_move and ev_now is not None and ev_now.second_move:
            board = chess.Board(b.fen)
            move = chess.Move.from_uci(ev_now.second_move)
            if board.is_legal(move):
                second_san = board.san(move)
        self.panel.set_content(b.fen, b.flipped, ex, self._is_mine(b), eval_text, second_san)
        self.panel.move(self._panel_spot(bid, b) + self.panel.drag_offset)
        if not self.panel.isVisible():
            self.panel.show()

    def _panel_spot(self, bid: int, b: FoundBoard) -> QPoint:
        """Right of the board, or left of it (and its bar) when the screen ends there."""
        gap = 10
        w, h = self.panel.width(), self.panel.sizeHint().height()
        screen = self.qapp.screenAt(QPoint(int(b.x + b.size / 2), int(b.y + b.size / 2)))
        area = screen.availableGeometry() if screen else QRect(0, 0, 10**5, 10**5)
        x = int(b.x + b.size + gap)
        bar = self.overlay.bar_rect(bid)
        if bar is not None and bar.left() >= b.x + b.size - 1:   # the bar sits on the right
            x = bar.right() + gap
        if x + w > area.right():
            left = min(b.x, bar.left() if bar is not None else b.x)
            x = int(left - gap - w)
        y = int(min(max(b.y, area.top()), area.bottom() - h))
        return QPoint(max(x, area.left()), y)

    def _in_panel(self, b: FoundBoard) -> bool:
        """The panel's own mini board must not be taken for a board on the page."""
        if self.panel is None or not self.panel.isVisible():
            return False
        return self.panel.geometry().contains(int(b.x + b.size / 2), int(b.y + b.size / 2))

    def _set_learn_mode(self, on: bool) -> None:
        self._set_cfg("learn_mode", on)
        self._push_wanted()
        self._refresh_overlays()

    # -- boards --------------------------------------------------------------
    @Slot(list)
    def _on_boards(self, found: list) -> None:
        now = time.monotonic()
        if not self.scan.enabled:
            found = []
        found = [b for b in found if not self._in_panel(b)]
        # Keep the id of a board that only moved a little (scrolling, re-detection
        # jitter) so its bar window is reused instead of recreated.
        new: dict[int, FoundBoard] = {}
        unclaimed = dict(self.boards)
        for b in found:
            match = None
            for bid, old in unclaimed.items():
                if abs(old.size - b.size) < 0.1 * b.size and \
                        abs(old.x - b.x) < 0.5 * b.size and abs(old.y - b.y) < 0.5 * b.size:
                    match = bid
                    break
            if match is None:
                match = self._next_id
                self._next_id += 1
            else:
                del unclaimed[match]
            # Misreads, half-finished animations, highlight flicker and orientation
            # guesses must not reach the bar: the filter follows the game instead.
            fen, turn_known, flipped = self.filters.setdefault(match, PositionFilter()).update(
                b.fen, b.turn_known, b.flipped, now)
            new[match] = replace(b, fen=fen, turn_known=turn_known, flipped=flipped)
            self._seen[match] = now
        if self.scan.enabled:
            for bid, old in unclaimed.items():
                if now - self._seen.get(bid, 0.0) < BOARD_GRACE_S:
                    new[bid] = old
        for bid in list(self.filters):
            if bid not in new:
                del self.filters[bid]
                self._seen.pop(bid, None)
                self._last_eval.pop(bid, None)
        changed = sorted((k, b.fen) for k, b in new.items()) != \
            sorted((k, b.fen) for k, b in self.boards.items())
        self.boards = new
        if changed:
            self._push_wanted()
            live = set(self._wanted_fens())
            self.evals = {f: e for f, e in self.evals.items() if f in live}
            self._update_status()
        self._refresh_overlays()

    def _refresh_overlays(self) -> None:
        states = {}
        learn = self._learn_board()
        ex = None
        for bid, b in self.boards.items():
            ev = self.evals.get(b.fen) if b.fen else None
            # Only a result for exactly this position may draw an arrow: the previous
            # position's move would point at the wrong pieces.
            best = ev.best_move if ev is not None and self.cfg.show_best_move else None
            if best and self.cfg.best_move_for != "to_move" and \
                    chess.Board(b.fen).turn != (chess.BLACK if b.flipped else chess.WHITE):
                best = None   # only suggest moves for the side at the bottom (you)
            if ev is not None:
                self._last_eval[bid] = ev
            elif b.fen:
                # A new position keeps the previous number until its first result
                # arrives, instead of the bar sliding back to the middle in between.
                ev = self._last_eval.get(bid)
            threat, rings = None, ()
            if learn is not None and bid == learn[0]:
                # Learn mode: your best move in blue, the opponent's threat (or, on their
                # turn, their likely move) in red, and rings around pieces that can be won.
                ex = self._explanation(b)
                best = None
                if ex is not None:
                    if self._is_mine(b):
                        best, threat = ex.move_uci, ex.threat_uci
                    else:
                        threat = ex.move_uci
                    user = self._user_color(b) if self.cfg.best_move_for != "to_move" \
                        else chess.Board(b.fen).turn
                    rings = tuple((sq, color == user) for sq, color in ex.loose)
            # The engine's second choice, in red, wherever the best move is shown for the
            # side to move (not on the opponent's turn in learn mode).
            second = None
            if best and self.cfg.show_second_move and ev is not None and ev.best_move == best:
                second = ev.second_move
            states[bid] = BarState(b.x, b.y, b.size, b.flipped, b.fen, b.turn_known, ev,
                                   best_move=best, second_move=second, threat_move=threat,
                                   rings=rings)
        self.overlay.update(states, self._screen_left)
        self._update_panel(learn, ex)

    def _screen_left(self, state: BarState) -> float:
        screen = self.qapp.screenAt(QPoint(int(state.x + state.size / 2), int(state.y + state.size / 2)))
        return screen.geometry().x() if screen else 0

    def _update_screens(self) -> None:
        self.scan.screens = [ScreenGeometry(g.x(), g.y(), g.width(), g.height())
                             for g in (s.geometry() for s in self.qapp.screens())]

    # -- tray ----------------------------------------------------------------
    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(tray_icon(), self)
        self.tray.setToolTip("ChessBoy – evaluation bars")
        menu = QMenu()
        self.status_action = menu.addAction("")
        self.status_action.setEnabled(False)
        menu.addSeparator()

        self.enabled_action = QAction("Show evaluation bars", menu, checkable=True)
        self.enabled_action.setChecked(self.scan.enabled)
        self.enabled_action.toggled.connect(self._set_enabled)
        menu.addAction(self.enabled_action)

        best_action = QAction("Show best move as an arrow", menu, checkable=True)
        best_action.setChecked(self.cfg.show_best_move)
        best_action.toggled.connect(self._set_show_best_move)
        menu.addAction(best_action)

        second_action = QAction("Also show the second-best move (red)", menu, checkable=True)
        second_action.setChecked(self.cfg.show_second_move)
        second_action.toggled.connect(self._set_show_second_move)
        menu.addAction(second_action)

        self.learn_action = QAction("Learn mode: explain moves and threats", menu, checkable=True)
        self.learn_action.setChecked(self.cfg.learn_mode)
        self.learn_action.toggled.connect(self._set_learn_mode)
        menu.addAction(self.learn_action)

        ahead_action = QAction("Think ahead (faster arrows, more processor use)", menu, checkable=True)
        ahead_action.setChecked(self.cfg.think_ahead)
        ahead_action.toggled.connect(self._set_think_ahead)
        menu.addAction(ahead_action)

        whose_menu = menu.addMenu("Best move for")
        group_w = QActionGroup(whose_menu)
        for value, text in (("bottom", "The side at the bottom (my moves)"),
                            ("to_move", "Whoever is to move")):
            act = QAction(text, whose_menu, checkable=True)
            act.setChecked(self.cfg.best_move_for == value)
            act.triggered.connect(lambda _c=False, v=value: self._set_best_move_for(v))
            group_w.addAction(act)
            whose_menu.addAction(act)

        engine_menu = menu.addMenu("Engine")
        group_e = QActionGroup(engine_menu)
        lc0 = find_lc0(self.cfg)
        for value, text in (("stockfish", "Stockfish (processor)"),
                            ("lc0", "Leela Chess Zero (graphics card)" if lc0 else
                             "Leela Chess Zero (not set up)")):
            act = QAction(text, engine_menu, checkable=True)
            act.setChecked(self.cfg.engine == value)
            act.setEnabled(value != "lc0" or lc0 is not None)
            act.triggered.connect(lambda _c=False, v=value: self._set_engine_kind(v))
            group_e.addAction(act)
            engine_menu.addAction(act)
            self._engine_actions[value] = act
        engine_menu.addSection("Aggressive, loves sacrifices")
        for style in style_engines.ENGINES.values():
            act = QAction(self._style_menu_text(style), engine_menu, checkable=True)
            act.setChecked(self.cfg.engine == style.key)
            act.setEnabled(style.available)
            act.triggered.connect(lambda _c=False, v=style.key: self._set_engine_kind(v))
            group_e.addAction(act)
            engine_menu.addAction(act)
            self._engine_actions[style.key] = act

        strength_menu = menu.addMenu("Best-move strength")
        levels = list(STRENGTH_LEVELS)
        if self.cfg.engine_elo and all(v != self.cfg.engine_elo for v, _ in levels):
            levels.append((self.cfg.engine_elo, f"{self.cfg.engine_elo} Elo (from settings)"))
        group0 = QActionGroup(strength_menu)
        for value, text in levels:
            act = QAction(text, strength_menu, checkable=True)
            act.setChecked(self.cfg.engine_elo == value)
            act.triggered.connect(lambda _c=False, v=value: self._set_strength(v))
            group0.addAction(act)
            strength_menu.addAction(act)

        menu.addAction("Learn piece set (show a starting position first)", self._request_learn)
        menu.addAction("Forget learned piece sets", self._forget_learned)
        menu.addSeparator()

        turn_menu = menu.addMenu("Side to move if it can't be seen")
        group = QActionGroup(turn_menu)
        for value, text in (("auto", "The side at the bottom"), ("white", "White"), ("black", "Black")):
            act = QAction(text, turn_menu, checkable=True)
            act.setChecked(self.cfg.default_turn == value)
            act.triggered.connect(lambda _c=False, v=value: self._set_cfg("default_turn", v))
            group.addAction(act)
            turn_menu.addAction(act)

        orient_menu = menu.addMenu("Board orientation")
        group2 = QActionGroup(orient_menu)
        for value, text in (("auto", "Detect automatically"), ("white", "White at the bottom"),
                            ("black", "Black at the bottom")):
            act = QAction(text, orient_menu, checkable=True)
            act.setChecked(self.cfg.orientation == value)
            act.triggered.connect(lambda _c=False, v=value: self._set_cfg("orientation", v))
            group2.addAction(act)
            orient_menu.addAction(act)

        menu.addSeparator()
        autostart_action = QAction("Start when I log in", menu, checkable=True)
        autostart_action.setChecked(autostart.is_enabled())
        autostart_action.toggled.connect(self._set_autostart)
        menu.addAction(autostart_action)
        menu.addAction("Update Stockfish to the newest release", lambda: self._start_engine(update=True))
        menu.addAction("Open settings file", self._open_settings)
        menu.addSeparator()
        menu.addAction("Quit", self.quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()
        self._menu = menu
        self._update_status()

    @staticmethod
    def _style_menu_text(style: "style_engines.StyleEngine") -> str:
        text = f"{style.name} ({style.style})"
        if not style.available:
            return f"{style.name} (not available for this computer)"
        if style_engines.installed(style) is None:
            text += f" · downloads {style.download().size_mb} MB"
        return text

    def _update_status(self) -> None:
        n = len(self.boards)
        boards = "no boards" if n == 0 else f"{n} board" + ("s" if n != 1 else "")
        state = boards if self.scan.enabled else "paused"
        strength = f" · moves at {self.cfg.engine_elo} Elo" \
            if self.cfg.engine_elo and self._engine_kind == "stockfish" else ""
        self.status_action.setText(f"{self.engine_name} · {state}{strength}")

    def _on_tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.Trigger:
            self.enabled_action.toggle()

    def _set_enabled(self, on: bool) -> None:
        self.scan.enabled = on
        self.overlay.set_visible(on)
        if not on:
            self._on_boards([])
        self._update_status()

    def _set_show_best_move(self, on: bool) -> None:
        self._set_cfg("show_best_move", on)
        self._refresh_overlays()

    def _set_show_second_move(self, on: bool) -> None:
        self._set_cfg("show_second_move", on)
        if self.engine is not None:   # searching two lines is a different search: restart
            self._on_engine_ready(self._engine_path, self.engine_name, self._engine_kind)

    def _set_think_ahead(self, on: bool) -> None:
        self._set_cfg("think_ahead", on)
        if self.engine is not None:
            self.engine.set_ahead(self._likely_fens())

    def _set_best_move_for(self, value: str) -> None:
        self._set_cfg("best_move_for", value)
        self._refresh_overlays()

    def _set_cfg(self, key: str, value) -> None:
        setattr(self.cfg, key, value)
        self.cfg.save()

    def _set_autostart(self, on: bool) -> None:
        try:
            autostart.set_enabled(on)
        except OSError as exc:
            self._notify(f"Could not change autostart: {exc}")

    def _request_learn(self) -> None:
        self.scan.learn_requested = True

    @Slot(int)
    def _on_learned(self, count: int) -> None:
        if count:
            self._notify(f"Learned the piece set from {count} board(s).")
        else:
            self._notify("No board in the starting position was found. "
                         "Open one (all 32 pieces on their initial squares) and try again.")

    def _forget_learned(self) -> None:
        self.scan.forget_requested = True
        self._notify("Learned piece sets removed.")

    def _open_settings(self) -> None:
        path = Config.path()
        if sys.platform == "win32":
            os.startfile(path)  # noqa: S606 - opens the JSON in the user's editor
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-t", str(path)])
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _notify(self, message: str) -> None:
        log.info(message)
        if QSystemTrayIcon.supportsMessages():
            self.tray.showMessage("ChessBoy", message, QSystemTrayIcon.Information, 4000)

    def quit(self) -> None:
        self.scan.stop()
        self.overlay.close()
        if self.panel is not None:
            self.panel.close()
        if self.engine is not None:
            self.engine.close()
        self.qapp.quit()


def main() -> int:
    # The log never contains the account name: paths are written as "~\..." (see privacy.py).
    formatter = RedactingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    handlers = [logging.StreamHandler(), logging.FileHandler(data_dir() / "chessboy.log", encoding="utf-8")]
    for handler in handlers:
        handler.setFormatter(formatter)
    logging.basicConfig(level=logging.INFO, handlers=handlers)
    qapp = QApplication(sys.argv)
    qapp.setQuitOnLastWindowClosed(False)
    qapp.setApplicationName("ChessBoy")
    if not QSystemTrayIcon.isSystemTrayAvailable():
        log.warning("no system tray available; quit with Ctrl+C")
    app = App(qapp)  # noqa: F841 - keeps the app alive
    return qapp.exec()
