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
from PySide6.QtCore import QObject, QPoint, QRect, Qt, QThread, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QAction, QActionGroup, QColor, QDesktopServices, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from . import autostart, stockfish_fetch, style_engines
from .lc0 import find_lc0, lc0_dir
from .config import Config, data_dir
from .engine import AHEAD_DEPTH, EvalService, Evaluation
from .hotkeys import ACTIONS, Hotkeys
from .learn_panel import LearnPanel
from .openings import Opening, OpeningTracker
from .overlay import BarState, OverlayManager, exclude_from_capture, is_in_front
from .play import as_on_screen
from .play_window import NOBODY, PlayWindow
from .privacy import RedactingFormatter
from .scanner import FoundBoard, Scanner, ScreenGeometry
from .settings_window import SettingsWindow
from .stability import PositionFilter, next_fen, rotated
from .teacher import Explanation, explain, threat_fen

log = logging.getLogger(__name__)

PEEK_PAUSE_MS = 20   # between two quick looks at the known boards (never less than one took)
SETTLE_S = 0.15      # how long a scan that is due waits for a moving piece
OUT_OF_BOOK_S = 12   # how long the line above the board still tells that known theory was left
RESTART_MS = 700     # engine settings apply once the slider has rested this long
BOARD_GRACE_S = 0.9  # a board missed by a scan or two (e.g. while an arrow is drawn) keeps its bar

PLAY_ID = -1         # the play board's id among the boards
REPLY_S = 1.0        # how long the opponent on the play board thinks about a move
PLACE_S = 1.0        # a scan may still show the play board where it was this long ago
UNCOVER_MS = 150     # how long the play board takes to be gone from screenshots, or back in them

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
    looked = Signal(list)              # list[FoundBoard], the answer to ``look_requested``

    def __init__(self, cfg: Config):
        super().__init__()
        self.cfg = cfg
        self.screens: list[ScreenGeometry] = []
        self.enabled = True
        self.learn_requested = False
        self.forget_requested = False
        self.look_requested = False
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
            if self.look_requested:             # also while paused
                self.look_requested = False
                try:
                    boards = scanner.look_once(list(self.screens))
                except Exception:  # noqa: BLE001 - e.g. a locked screen
                    log.exception("could not look at the screen")
                    boards = []
                self.looked.emit(boards)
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
        while not self._stop and not self.look_requested:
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
    reply = Signal(str, str)           # the play board: position, the opponent's move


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
        self._engine_label = ""                  # name of the engine that is running
        self._engine_kind = "stockfish"
        self._engine_gen = 0
        self.evals: dict[str, Evaluation] = {}
        self.boards: dict[int, FoundBoard] = {}   # stable id -> board
        self.filters: dict[int, PositionFilter] = {}
        self._seen: dict[int, float] = {}          # id -> when the board was last found
        self._last_eval: dict[int, Evaluation] = {}
        self._next_id = 0
        self._openings: dict[int, OpeningTracker] = {}
        self._left_book: dict[int, float] = {}     # id -> when its game left known theory
        self._revealed: set[str] = set()           # positions whose full move was asked for
        self.overlay = OverlayManager(self.cfg.bar_width, self.cfg.show_numbers, self.cfg.colors)
        self.settings: SettingsWindow | None = None
        self._engine_timer = QTimer(self, singleShot=True, interval=RESTART_MS)
        self._engine_timer.timeout.connect(self._apply_engine_settings)
        self._restart_needed = False
        self.panel: LearnPanel | None = None
        self._panel_board: int | None = None
        self.play: PlayWindow | None = None
        self._opponent: EvalService | None = None     # the engine that plays on the play board
        self._opponent_gone = False                   # it crashed, and no other one was picked yet
        self._no_engine = False                       # no engine could be started
        self._places: list[tuple[float, QRect]] = []  # where the play board's board was lately
        self._taking = False                          # a position is being read for the play board
        self._taken: tuple = ((), 0)                  # boards seen then, and which one was taken
        self._opponent_timer = QTimer(self, interval=1000)
        self._opponent_timer.timeout.connect(self._check_opponent)
        self._placed_timer = QTimer(self, singleShot=True, interval=40)
        self._placed_timer.timeout.connect(self._show_play_board)

        self.bridge = EngineBridge()
        self.bridge.result.connect(self._on_result)
        self.bridge.ready.connect(self._on_engine_ready)
        self.bridge.failed.connect(self._on_engine_failed)
        self.bridge.status.connect(lambda msg: self._notify(msg))
        self.bridge.style_failed.connect(self._on_style_failed)
        self.bridge.reply.connect(self._on_reply, Qt.QueuedConnection)
        self._engine_actions: dict[str, QAction] = {}

        self.scan = ScanThread(self.cfg)
        self.scan.enabled = self.cfg.enabled_on_start
        self.scan.boards_found.connect(self._on_boards)
        self.scan.learned.connect(self._on_learned)
        self.scan.looked.connect(self._on_looked)

        self._hotkey_actions: dict[str, tuple[QAction, str]] = {}
        self._hotkey_problems: dict[str, str] = {}
        self._typing = False             # a hotkey is being typed into the settings window
        self._build_tray()
        self.hotkeys = Hotkeys(self._on_hotkey)
        self._set_hotkeys(tell=True)
        self._update_screens()
        qapp.screenAdded.connect(lambda _s: self._update_screens())
        qapp.screenRemoved.connect(lambda _s: self._update_screens())
        qapp.primaryScreenChanged.connect(lambda _s: self._update_screens())
        self.scan.start()
        self._start_engine()

    # -- engine --------------------------------------------------------------
    def _start_engine(self, update: bool = False) -> None:
        self._no_engine = False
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
        if kind == "stockfish" and self.cfg.engine == "lc0" and find_lc0(self.cfg) is not None:
            return                       # the same, after Leela was picked
        if kind == "style":
            key = next((k for k, e in style_engines.ENGINES.items() if e.name == name), "")
            if self.cfg.engine != key:   # another engine was picked while this one downloaded
                return
            act = self._engine_actions.get(key)
            if act is not None:
                act.setText(self._style_menu_text(style_engines.ENGINES[key]))
        self._launch(path, name, kind)

    def _launch(self, path: str, name: str, kind: str) -> None:
        """Let this engine analyse from now on."""
        if self.engine is not None:
            self.engine.close()
        self.engine_name = self._engine_label = name
        self._engine_path = path
        self._engine_kind = kind
        self._engine_gen += 1
        gen = self._engine_gen

        def on_result(fen: str, ev: Evaluation) -> None:
            if gen == self._engine_gen:  # drop late results of a replaced engine pool
                self.bridge.result.emit(fen, ev)

        self.engine = self._service(
            on_result, self.cfg.lc0_engines if kind == "lc0" else self.cfg.engines, self.cfg.max_time,
            self.cfg.engine_elo, multipv=2 if self.cfg.show_second_move else 1)
        self._new_opponent()
        self.evals.clear()
        self._last_eval.clear()
        self._update_status()
        self._push_wanted()
        self._refresh_overlays()
        log.info("using %s at %s (strength %s)", name, path, self.cfg.engine_elo or "full")

    def _service(self, on_result, workers: int, max_time: float, elo: int, multipv: int = 1) -> EvalService:
        """The chosen engine, ready to work on positions."""
        if self._engine_kind == "lc0":
            setup = find_lc0(self.cfg)
            extra = {"WeightsFile": str(setup.weights)} if setup else {}
            if self.cfg.lc0_backend:
                extra["Backend"] = self.cfg.lc0_backend
            return EvalService(self._engine_path, on_result, workers=workers, max_time=max_time, kind="lc0",
                               extra_options=extra, multipv=multipv)
        # The aggressive engines have no Elo limit: they always play their own style.
        return EvalService(self._engine_path, on_result, workers=workers, threads=self.cfg.engine_threads,
                           hash_mb=self.cfg.hash_mb, depth=self.cfg.depth, max_time=max_time,
                           elo=elo if self._engine_kind == "stockfish" else 0, multipv=multipv)

    def _set_strength(self, elo: int) -> None:
        self._set_cfg("engine_elo", elo)
        self._restart_engine()           # so that cached moves of the old strength go

    def _restart_engine(self) -> None:
        """Start the engines anew with the current settings."""
        self._restart_needed = False
        if self.engine is not None:
            self._launch(self._engine_path, self._engine_label, self._engine_kind)

    def _apply_engine_settings(self) -> None:
        if self._restart_needed:
            self._restart_engine()
        elif self.engine is not None:
            self.engine.set_limits(self.cfg.depth, self.cfg.max_time)

    def _set_engine_kind(self, kind: str) -> None:
        if kind == self.cfg.engine:
            return
        self._set_cfg("engine", kind)
        self._start_engine()

    def _next_engine(self) -> None:
        """Switch to the next engine that is installed."""
        ready = ["stockfish"] + (["lc0"] if find_lc0(self.cfg) is not None else []) + \
            [key for key, e in style_engines.ENGINES.items() if style_engines.installed(e) is not None]
        if len(ready) == 1 and self.cfg.engine in ready:
            self._notify("Only Stockfish is installed. Pick another engine in the tray menu to add it.")
            return
        here = ready.index(self.cfg.engine) if self.cfg.engine in ready else -1
        kind = ready[(here + 1) % len(ready)]
        self._engine_actions[kind].setChecked(True)
        self._notify("Engine: " + {"stockfish": "Stockfish", "lc0": "Leela Chess Zero"}.get(
            kind, style_engines.ENGINES[kind].name if kind in style_engines.ENGINES else kind))
        self._set_engine_kind(kind)

    @Slot(str)
    def _on_engine_failed(self, message: str) -> None:
        if self.engine is None:  # a failed update keeps the engine that already works
            self.engine_name = "Stockfish unavailable"
            self._no_engine = True
            self._ask_opponent()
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
        """Positions after the engine's favourite moves on the main board."""
        main = self._main_board()
        if not self.cfg.think_ahead or main is None:
            return []
        fen = self.boards[main].fen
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

    def _main_board(self) -> int | None:
        """The board the user is most likely busy with: the play board, else the biggest one."""
        readable = [bid for bid, b in self.boards.items() if b.fen]
        return max(readable, key=lambda bid: (bid == PLAY_ID, self.boards[bid].size), default=None)

    # -- learn mode ------------------------------------------------------------
    def _learn_board(self) -> tuple[int, FoundBoard] | None:
        """The board learn mode explains."""
        bid = self._main_board()
        if not self.cfg.learn_mode or not self.scan.enabled or bid is None:
            return None
        return bid, self.boards[bid]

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
            self.panel.set_colors(self.overlay.colors)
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
        hint = None
        if self.cfg.hint_steps and not self._is_mine(b):
            if ex is not None:
                ex = replace(ex, line=ex.line[:1])     # what comes next is your best move
        elif self.cfg.hint_steps and b.fen not in self._revealed:
            key = self._working_hotkey("hint")
            hint = f"{key} shows the move." if key else "“Next hint” in the tray menu shows the move."
        self.panel.set_content(b.fen, b.flipped, ex, self._is_mine(b), eval_text, second_san,
                               self._opening(bid), hint)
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

    # -- hints, openings and hotkeys -------------------------------------------
    def _opening(self, bid: int) -> Opening | None:
        tracker = self._openings.get(bid)
        return tracker.current if tracker is not None else None

    def _follow_openings(self, now: float) -> None:
        for bid, b in self.boards.items():
            if not b.fen:
                continue
            game = self.play.number if bid == PLAY_ID else self.filters[bid].game
            opening = self._openings.setdefault(bid, OpeningTracker()).update(b.fen, game)
            if opening is None or opening.in_book:
                self._left_book.pop(bid, None)
            else:
                self._left_book.setdefault(bid, now)
        for bid in [bid for bid in self._openings if bid not in self.boards]:
            del self._openings[bid]
            self._left_book.pop(bid, None)

    def _caption(self, bid: int) -> str:
        """The line above the board: its opening, until the game has left it for a while."""
        opening = self._opening(bid)
        if not self.cfg.show_opening or self.cfg.learn_mode or opening is None:
            return ""
        if opening.in_book:
            return opening.name
        if time.monotonic() - self._left_book.get(bid, 0.0) >= OUT_OF_BOOK_S:
            return ""
        return f"{opening.name} · {opening.status()}"

    def _next_hint(self) -> None:
        """Show the full move where only the piece to move is marked, or hide it again."""
        if not self.cfg.hint_steps:
            self._notify("Hints in steps are off. Turn them on in the tray menu first.")
            return
        shown = {b.fen for b in self.boards.values() if b.fen}
        self._revealed = set() if shown <= self._revealed else shown
        self._refresh_overlays()

    def _set_hint_steps(self, on: bool) -> None:
        self._set_cfg("hint_steps", on)
        self._revealed.clear()
        self.hint_action.setEnabled(on)
        self._refresh_overlays()

    def _set_show_opening(self, on: bool) -> None:
        self._set_cfg("show_opening", on)
        self._refresh_overlays()

    def _on_hotkey(self, action: str) -> None:
        {"arrows": self.best_action.toggle, "hint": self._next_hint, "engine": self._next_engine,
         "learn": self.learn_action.toggle, "bars": self.enabled_action.toggle,
         "play": self._take_position}[action]()

    def _working_hotkey(self, action: str) -> str:
        """The hotkey for ``action``, or "" if there is none that works."""
        if not Hotkeys.available or action in self._hotkey_problems:
            return ""
        return self.cfg.hotkeys.get(action, "")

    def _set_hotkeys(self, tell: bool = False) -> None:
        problems = self._hotkey_problems = self.hotkeys.set(self.cfg.hotkeys)
        if self._typing:
            self.hotkeys.clear()         # only tried out: the next one may be typed right away
        for action, (item, text) in self._hotkey_actions.items():
            key = self._working_hotkey(action)
            item.setText(f"{text}\t{key}" if key else text)
        if self.settings is not None:
            self.settings.show_hotkey_problems(problems)
        if problems and tell:
            self._notify("Some hotkeys don't work; change them in the settings:\n" + "\n".join(
                f"{self.cfg.hotkeys[a]} ({ACTIONS[a]}) {why}." for a, why in problems.items()))

    def _typing_hotkey(self, on: bool) -> None:
        self._typing = on
        if on:
            self.hotkeys.clear()
        else:
            self._set_hotkeys()

    # -- boards --------------------------------------------------------------
    @Slot(list)
    def _on_boards(self, found: list) -> None:
        if self._taking and self.scan.enabled:
            return               # the play board is missing in these pictures
        now = time.monotonic()
        if not self.scan.enabled:
            found = []
        found = [b for b in found if not self._in_panel(b)]
        self._note_place(now)
        others = [b for b in found if not self._is_play_board(b)]
        if len(others) < len(found):
            self._seen[PLAY_ID] = now
        found = [b for b in others if not self._was_play_board(b)]
        # Keep the id of a board that only moved a little (scrolling, re-detection
        # jitter) so its bar window is reused instead of recreated.
        new: dict[int, FoundBoard] = {}
        unclaimed = {bid: b for bid, b in self.boards.items() if bid != PLAY_ID}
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
            played = self._played_board()
            if played is not None and now - self._seen.get(PLAY_ID, -BOARD_GRACE_S) < BOARD_GRACE_S:
                new = {PLAY_ID: played, **new}         # first: its analysis comes first too
        self._show_boards(new, now)

    def _show_boards(self, new: dict[int, FoundBoard], now: float) -> None:
        for bid in list(self._seen):
            if bid not in new:
                self.filters.pop(bid, None)
                self._seen.pop(bid, None)
                self._last_eval.pop(bid, None)
        changed = sorted((k, b.fen) for k, b in new.items()) != \
            sorted((k, b.fen) for k, b in self.boards.items())
        self.boards = new
        self._follow_openings(now)
        if changed:
            self._push_wanted()
            self._revealed &= {b.fen for b in new.values()}
            live = set(self._wanted_fens())
            self.evals = {f: e for f, e in self.evals.items() if f in live}
            self._update_status()
        self._refresh_overlays()

    # -- play board ----------------------------------------------------------
    def _show_play(self) -> PlayWindow:
        """The play board's window, in front of the others."""
        if self.play is None:
            self.play = PlayWindow(self.cfg.play_help)
            self.play.setWindowIcon(tray_icon())
            self.play.changed.connect(self._on_played)
            self.play.placed.connect(self._on_placed)
            self.play.closed.connect(self._on_play_closed)
            self.play.take_requested.connect(self._take_position)
            self.play.new_game.connect(lambda: self._opponent and self._opponent.forget())
            self.play.opponent_changed.connect(self._set_opponent)
            self.play.help_changed.connect(self._set_play_help)
            self._offer_opponents()
        if self.play.isMinimized():
            self.play.showNormal()
        self.play.show()
        self.play.raise_()
        self.play.activateWindow()
        return self.play

    def _open_play(self) -> None:
        self._show_play()
        self._on_played()

    def _played_board(self) -> FoundBoard | None:
        """The play board as if it had been read from the screen, if it is to have a bar."""
        if self.play is None or not self.play.isVisible() or not self.cfg.play_help:
            return None
        rect, fen = self.play.board_rect(), self.play.fen()
        return FoundBoard(rect.x(), rect.y(), rect.width(), as_on_screen(fen) if fen else None,
                          self.play.flipped, True)

    def _is_play_board(self, b: FoundBoard) -> bool:
        """Is this the play board, as the scan found it, and not something in front of it?"""
        if self.play is None or not self.play.isVisible():
            return False
        rect = self.play.board_rect()
        return self._fits(b, rect) and is_in_front(self.play.board)

    @staticmethod
    def _fits(b: FoundBoard, rect: QRect) -> bool:
        center = rect.center()
        return abs(b.size - rect.width()) < 0.1 * b.size and \
            abs(b.x + b.size / 2 - center.x()) < 0.25 * b.size and \
            abs(b.y + b.size / 2 - center.y()) < 0.25 * b.size

    def _note_place(self, now: float) -> None:
        self._places = [(at, rect) for at, rect in self._places if now - at < PLACE_S]
        if self.play is not None and self.play.isVisible() and not self.play.isMinimized():
            self._places.append((now, self.play.board_rect()))

    def _was_play_board(self, b: FoundBoard) -> bool:
        """Is this the play board in a picture from before it was moved, closed or minimised?"""
        here = self.play.board_rect() if self.play is not None and self.play.isVisible() \
            and not self.play.isMinimized() else None
        return any(rect != here and self._fits(b, rect) for _, rect in self._places)

    def _left_place(self) -> None:
        """The play board was still where it was noted last, until just now."""
        if self._places:
            self._places[-1] = (time.monotonic(), self._places[-1][1])

    def _on_placed(self) -> None:
        self._left_place()
        self._note_place(time.monotonic())
        self._placed_timer.start()

    def _show_play_board(self) -> None:
        """Bring the bar and the arrows to what the play board shows now, without a scan."""
        if PLAY_ID not in self.boards:
            return
        new = {bid: b for bid, b in self.boards.items() if bid != PLAY_ID}
        played = self._played_board()
        if played is not None:
            new = {PLAY_ID: played, **new}
        self._show_boards(new, time.monotonic())

    def _on_played(self) -> None:
        self._show_play_board()
        self._ask_opponent()

    def _on_play_closed(self) -> None:
        self._left_place()
        self._opponent_gone = False
        self._new_opponent()
        self._show_play_board()

    def _set_play_help(self, on: bool) -> None:
        self._set_cfg("play_help", on)
        self._show_play_board()          # switched on, it comes with the next scan

    # its opponent
    def _offer_opponents(self) -> None:
        if self.play is None:
            return
        name = self._engine_label or self.engine_name
        choices = [(0, name)]             # only Stockfish can play weaker than it is
        if self._engine_kind == "stockfish":
            levels, own = list(STRENGTH_LEVELS), self.cfg.play_elo
            if all(elo != own for elo, _ in levels):
                levels.append((own, f"{own} Elo (from settings)"))
            choices = [(elo, f"{name}: {text}") for elo, text in levels]
        self.play.set_opponents(choices, self.cfg.play_elo if self.cfg.play_engine and
                                not self._opponent_gone else NOBODY)

    def _set_opponent(self, elo: int) -> None:
        self._opponent_gone = False
        self._set_cfg("play_engine", elo != NOBODY)
        if elo != NOBODY and self._engine_kind == "stockfish":
            self._set_cfg("play_elo", elo)
        self._close_opponent()

    def _new_opponent(self) -> None:
        """The engine was switched, or the play board closed."""
        self._close_opponent()
        self._offer_opponents()
        self._ask_opponent()

    def _close_opponent(self) -> None:
        self._opponent_timer.stop()
        service, self._opponent = self._opponent, None
        if service is not None:
            service.close(wait=False)

    def _ask_opponent(self) -> None:
        """Have the opponent think, if it is its turn (an answer comes to ``_on_reply``)."""
        if self.play is None or not self.play.isVisible() or not self.play.engine_to_move():
            self._opponent_timer.stop()
            if self._opponent is not None:
                self._opponent.set_wanted([])
            return
        if self.engine is None:
            if self._no_engine:
                self._lose_opponent()
            return                       # else it is still starting, and _launch asks again
        if self._opponent is None:
            def on_result(fen: str, ev: Evaluation) -> None:
                if ev.final and ev.best_move:
                    self.bridge.reply.emit(fen, ev.best_move)
            self._opponent = self._service(on_result, 1, REPLY_S, max(0, self.play.opponent))
        self._opponent.set_wanted([self.play.fen()])
        self._opponent_timer.start()

    @Slot(str, str)
    def _on_reply(self, fen: str, move: str) -> None:
        if self.play is not None and self.play.isVisible():
            self.play.engine_move(fen, move)

    def _check_opponent(self) -> None:
        if self._opponent is not None and self.play.engine_to_move() and \
                self._opponent.gave_up(self.play.fen()):
            self._lose_opponent()

    def _lose_opponent(self) -> None:
        self._opponent_gone = True
        self._close_opponent()
        self.play.opponent_failed()

    # taking over a position
    def _take_position(self) -> None:
        """Read the boards on the screen, also what the play board hides, to play on from one."""
        if self._taking:
            return
        self._taking = True
        if self.play is not None and self.play.isVisible():
            self.play.say("Looking at the screen…")
            if not exclude_from_capture(self.play):
                self.play.hide()
        QTimer.singleShot(UNCOVER_MS, self._look_at_screen)

    def _look_at_screen(self) -> None:
        self.scan.look_requested = True

    @Slot(list)
    def _on_looked(self, boards: list) -> None:
        if not self._taking:
            return
        play = self._show_play()
        exclude_from_capture(play, False)
        QTimer.singleShot(2 * UNCOVER_MS, self._end_taking)
        boards = [b for b in boards if not self._in_panel(b)]
        readable = sorted((b for b in boards if b.fen), key=lambda b: -b.size)
        if not readable:
            play.say("There is a chessboard on the screen, but its pieces can't be read. Try showing it bigger."
                     if boards else "There is no chessboard to be seen on the screen.")
            self._on_played()            # the game goes on
            return
        seen = tuple(b.fen.split(" ")[0] for b in readable)
        number = (self._taken[1] + 1) % len(seen) if seen == self._taken[0] else 0
        self._taken = (seen, number)
        b = self._as_followed(readable[number])
        notes = []
        if not b.turn_known:
            notes.append("A picture doesn't show whose turn it is: change it below if it's wrong.")
        if len(seen) > 1:
            notes.append(f"Board {number + 1} of {len(seen)} on the screen; take again for the next one.")
        play.start(b.fen, b.flipped, " ".join(notes) or "Position taken from the screen.")

    def _end_taking(self) -> None:
        self._taking = False

    def _as_followed(self, b: FoundBoard) -> FoundBoard:
        """What following the game on this board told about it, such as whose turn it is."""
        # A single look can also take the board to be the other way around.
        looks = [fen.split(" ")[0] for fen in (b.fen, rotated(b.fen)) if fen]
        for bid, known in self.boards.items():
            if bid != PLAY_ID and known.fen and known.fen.split(" ")[0] in looks and \
                    abs(known.x - b.x) < b.size / 8 and abs(known.y - b.y) < b.size / 8:
                return known
        return b

    def _refresh_overlays(self) -> None:
        states = {}
        learn = self._learn_board()
        ex = None
        main = self._main_board()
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
            hint = None
            if not self.cfg.show_best_move:      # learn mode then only explains, in its panel
                best = second = threat = None
                rings = ()
            elif best and self.cfg.hint_steps and b.fen not in self._revealed:
                hint = chess.parse_square(best[:2])
                best = second = None
                rings = tuple((sq, mine) for sq, mine in rings if mine)   # the others may be its target
            states[bid] = BarState(b.x, b.y, b.size, b.flipped, b.fen, b.turn_known, ev,
                                   best_move=best, second_move=second, threat_move=threat,
                                   rings=rings, hint=hint,
                                   caption=self._caption(bid) if bid == main else "")
        self.overlay.update(states, self._screen_corner)
        self._update_panel(learn, ex)

    def _screen_corner(self, state: BarState) -> tuple[float, float]:
        screen = self.qapp.screenAt(QPoint(int(state.x + state.size / 2), int(state.y + state.size / 2)))
        return (screen.geometry().x(), screen.geometry().y()) if screen else (0, 0)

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
        menu.addAction("Play board…", self._open_play)
        play_action = menu.addAction("Play on from the position on the screen", self._take_position)
        menu.addSeparator()

        self.enabled_action = QAction("Show evaluation bars", menu, checkable=True)
        self.enabled_action.setChecked(self.scan.enabled)
        self.enabled_action.toggled.connect(self._set_enabled)
        menu.addAction(self.enabled_action)

        self.best_action = QAction("Show best move as an arrow", menu, checkable=True)
        self.best_action.setChecked(self.cfg.show_best_move)
        self.best_action.toggled.connect(self._set_show_best_move)
        menu.addAction(self.best_action)

        second_action = QAction("Also show the second-best move", menu, checkable=True)
        second_action.setChecked(self.cfg.show_second_move)
        second_action.toggled.connect(self._set_show_second_move)
        menu.addAction(second_action)

        steps_action = QAction("Hints in steps: first the piece, then the move", menu, checkable=True)
        steps_action.setChecked(self.cfg.hint_steps)
        steps_action.toggled.connect(self._set_hint_steps)
        menu.addAction(steps_action)
        self.hint_action = menu.addAction("Next hint", self._next_hint)
        self.hint_action.setEnabled(self.cfg.hint_steps)

        opening_action = QAction("Show the opening's name above the board", menu, checkable=True)
        opening_action.setChecked(self.cfg.show_opening)
        opening_action.toggled.connect(self._set_show_opening)
        menu.addAction(opening_action)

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
        engine_menu.addSeparator()
        next_action = engine_menu.addAction("Switch to the next installed engine", self._next_engine)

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
        menu.addAction("Settings…", self._show_settings)
        menu.addAction("Open settings file", self._open_settings)
        menu.addSeparator()
        menu.addAction("Quit", self.quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()
        self._menu = menu
        self._hotkey_actions = {name: (item, item.text()) for name, item in (
            ("arrows", self.best_action), ("hint", self.hint_action), ("engine", next_action),
            ("learn", self.learn_action), ("bars", self.enabled_action), ("play", play_action))}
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
        self._restart_engine()        # searching two lines is a different search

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

    def _show_settings(self) -> None:
        if self.settings is None:
            self.settings = SettingsWindow(self.cfg, self._on_setting, self._typing_hotkey)
            self._set_hotkeys()
        self.settings.show()
        self.settings.raise_()
        self.settings.activateWindow()

    def _on_setting(self, key: str, value) -> None:
        """A change in the settings window."""
        self._set_cfg(key, value)
        if key in ("colors", "bar_width", "show_numbers"):
            self.overlay.set_style(self.cfg.bar_width, self.cfg.show_numbers, self.cfg.colors)
            if self.panel is not None:
                self.panel.set_colors(self.overlay.colors)
            self._refresh_overlays()
        elif key == "hotkeys":
            self._set_hotkeys()
        elif key in ("max_time", "depth", "engines", "engine_threads", "hash_mb"):
            if key not in ("max_time", "depth") and self._engine_kind != "lc0":
                self._restart_needed = True
            self._engine_timer.start()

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
        if self.play is not None:
            self.play.close()
        self.overlay.close()
        if self.panel is not None:
            self.panel.close()
        if self.settings is not None:
            self.settings.close()
        self.hotkeys.close()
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
