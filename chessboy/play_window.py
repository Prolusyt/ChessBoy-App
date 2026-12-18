"""The play board: a window to play in, from the starting position or from one on the screen."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPixmap, QRadialGradient
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QHBoxLayout, QLabel, QMenu,
                               QPlainTextEdit, QPushButton, QRadioButton, QVBoxLayout, QWidget)

from . import chesscore as chess
from .learn_panel import MiniBoard
from .play import Game, with_piece, with_turn
from .teacher import NAME

NOBODY = -1          # no opponent: the user moves both sides
BAR_ROOM = 34        # beside the board, where ChessBoy puts the evaluation bar
CAPTION_ROOM = 26    # above it, where the opening's name goes


class PlayBoard(MiniBoard):
    """A board whose pieces are moved by dragging them or by clicking two squares."""

    move_chosen = Signal(object)                # chess.Move
    piece_chosen = Signal(int, object)          # square, the piece to put there (or None)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(0, 0)
        self.movable: tuple[bool, ...] = ()     # the colours the user may move
        self.selected: int | None = None
        self._targets: dict[int, list[chess.Move]] = {}
        self._drag: QPointF | None = None       # where the piece is held
        self._again = False                     # the selected piece was clicked again
        self._menu: QMenu | None = None
        self._promoting = False                 # the menu is about a move in this very position

    def show_game(self, board: chess.Board, flipped: bool, last_move: chess.Move | None,
                  movable: tuple[bool, ...]) -> None:
        same = board.fen() == self.board.fen() and flipped == self.flipped and movable == self.movable
        self.movable = movable
        self.set_position(board.copy(stack=False), flipped, None, last_move)
        if not same:
            self.select(None)
            if self._menu is not None and self._promoting:
                self._menu.close()

    def square_at(self, pos: QPointF) -> int | None:
        cell = self._cell()
        col, row = int(pos.x() // cell), int(pos.y() // cell)
        if not (0 <= col < 8 and 0 <= row < 8):
            return None
        return chess.square(7 - col, row) if self.flipped else chess.square(col, 7 - row)

    def center_of(self, square: int) -> QPoint:
        return self._rect(square, self._cell()).center().toPoint()

    def select(self, square: int | None) -> None:
        self.selected, self._drag, self._targets = square, None, {}
        if square is not None:
            for move in self.board.legal_moves:
                if move.from_square == square:
                    self._targets.setdefault(move.to_square, []).append(move)
        self.update()

    def _choose(self, square: int) -> None:
        moves = self._targets[square]
        self.select(None)
        if len(moves) == 1:
            self.move_chosen.emit(moves[0])
            return
        self._open_menu([(NAME[m.promotion].capitalize(), chess.Piece(m.promotion, self.board.turn),
                          lambda m=m: self.move_chosen.emit(m)) for m in moves], square, promoting=True)

    def _open_menu(self, entries: list, square: int, promoting: bool = False) -> None:
        if self._menu is not None:
            self._menu.deleteLater()
        self._menu, self._promoting = QMenu(self), promoting
        for text, piece, chosen in entries:
            if text is None:
                self._menu.addSeparator()
                continue
            action = self._menu.addAction(text)
            if piece is not None:
                action.setIcon(self.piece_icon(piece))
            action.triggered.connect(lambda _c=False, f=chosen: f())
        self._menu.popup(self.mapToGlobal(self.center_of(square)))

    def piece_icon(self, piece: chess.Piece) -> QIcon:
        pix = QPixmap(48, 48)
        pix.fill(QColor(0, 0, 0, 0))
        p = QPainter(pix)
        self._paint_piece(p, piece, QRectF(0, 0, 48, 48))
        p.end()
        return QIcon(pix)

    # -- mouse ---------------------------------------------------------------
    def mousePressEvent(self, event):  # noqa: N802 - Qt naming
        square = self.square_at(event.position())
        if event.button() != Qt.LeftButton or square is None:
            return
        if square in self._targets:
            self._choose(square)
            return
        color = self.board.color_at(square)
        if color is None or color != self.board.turn or color not in self.movable:
            self.select(None)
            return
        self._again = square == self.selected
        self.select(square)
        self._drag = event.position()

    def mouseMoveEvent(self, event):  # noqa: N802
        if self._drag is not None:
            self._drag = event.position()
            self.update()

    def mouseReleaseEvent(self, event):  # noqa: N802
        if event.button() != Qt.LeftButton or self._drag is None:
            return
        self._drag = None
        square = self.square_at(event.position())
        if square in self._targets:
            self._choose(square)
        elif square == self.selected and self._again:
            self.select(None)
        self.update()

    def contextMenuEvent(self, event):  # noqa: N802
        square = self.square_at(QPointF(event.pos()))
        if square is not None:
            self.offer_pieces(square)

    def offer_pieces(self, square: int) -> None:
        """Let the user correct what stands on ``square``."""
        entries = [("Empty square", None, lambda: self.piece_chosen.emit(square, None))]
        for color, side in ((chess.WHITE, "White"), (chess.BLACK, "Black")):
            entries.append((None, None, None))
            for kind in reversed(chess.PIECE_TYPES):
                piece = chess.Piece(kind, color)
                entries.append((f"{side} {NAME[kind]}", piece,
                                lambda piece=piece: self.piece_chosen.emit(square, piece)))
        self._open_menu(entries, square)

    # -- painting ------------------------------------------------------------
    def paint(self, p: QPainter, cell: float) -> None:
        self._paint_squares(p, cell)
        pieces = self.board.piece_map()
        if self.board.is_check():
            rect = self._rect(self.board.king(self.board.turn), cell)
            glow = QRadialGradient(rect.center(), cell * 0.7)
            glow.setColorAt(0, QColor(255, 0, 0, 220))
            glow.setColorAt(1, QColor(160, 0, 0, 0))
            p.fillRect(rect, glow)
        if self.selected is not None:
            p.fillRect(self._rect(self.selected, cell), QColor(20, 85, 30, 125))
        held = self.selected if self._drag is not None else None
        for sq, piece in pieces.items():
            if sq != held:
                self._paint_piece(p, piece, self._rect(sq, cell))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(20, 85, 30, 125))
        for sq in self._targets:
            rect = self._rect(sq, cell)
            size = cell * (0.16 if sq not in pieces else 0.24)
            p.drawEllipse(rect.center(), size, size)
        if held is not None:
            rect = QRectF(0, 0, cell, cell)
            rect.moveCenter(self._drag)
            self._paint_piece(p, pieces[held], rect)


class BoardFrame(QWidget):
    """Keeps the board square, with room around it for the bar and the opening's name."""

    def __init__(self, board: PlayBoard):
        super().__init__()
        self.board = board
        board.setParent(self)
        self.setMinimumSize(240 + 2 * BAR_ROOM, 240 + CAPTION_ROOM)

    def resizeEvent(self, event):  # noqa: N802 - Qt naming
        side = min(self.width() - 2 * BAR_ROOM, self.height() - CAPTION_ROOM) // 8 * 8
        self.board.setGeometry((self.width() - side) // 2, CAPTION_ROOM, side, side)


class PlayWindow(QWidget):
    """The user plays the side at the bottom; the opponent, if there is one, the other side.

    The opponent's moves are not worked out here: whenever ``changed`` is emitted and
    ``engine_to_move()``, its move is expected in ``engine_move``.
    """

    changed = Signal()                  # another position, another side or another opponent
    placed = Signal()                   # the window was moved or resized
    closed = Signal()
    new_game = Signal()
    take_requested = Signal()           # the position on the screen is to be taken over
    opponent_changed = Signal(int)
    help_changed = Signal(bool)

    def __init__(self, show_help: bool = True):
        super().__init__(None)
        self.setWindowTitle("ChessBoy play board")
        self.game = Game()
        self.flipped = False
        self.number = 0                 # counts up when a position does not come from a move
        self.opponent = NOBODY
        self._names: list[tuple[int, str]] = []

        self.board = PlayBoard()
        self.board.move_chosen.connect(self._user_move)
        self.board.piece_chosen.connect(self._correct)
        self.frame = BoardFrame(self.board)
        self.state = QLabel()
        self.state.setAlignment(Qt.AlignCenter)
        self.state.setStyleSheet("font-size: 15px; font-weight: bold;")
        self.note = QLabel()            # what the last button did or why it didn't work
        self.note.setAlignment(Qt.AlignCenter)
        self.note.setWordWrap(True)
        self.note.setStyleSheet("color: #d0661a;")

        self.take_button = QPushButton("Take position from the screen")
        self.take_button.setToolTip("Reads the biggest chessboard on the screen, also one behind this window "
                                    "or in a picture.\nPress it again for the next board.")
        self.take_button.clicked.connect(self.take_requested.emit)
        new_button = QPushButton("New game")
        new_button.clicked.connect(self.start_new)
        self.back_button = QPushButton("Take back")
        self.back_button.setShortcut(QKeySequence.Undo)
        self.back_button.clicked.connect(self.take_back)
        turn_button = QPushButton("Switch sides")
        turn_button.setToolTip("Turns the board around. You play the side at the bottom.")
        turn_button.clicked.connect(self.switch_sides)
        buttons = QHBoxLayout()
        for button in (self.take_button, new_button, self.back_button, turn_button):
            button.setFocusPolicy(Qt.NoFocus)
            buttons.addWidget(button)

        self.opponents = QComboBox()
        self.opponents.setMinimumContentsLength(24)
        self.opponents.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.opponents.activated.connect(self._pick_opponent)
        self.white_button, self.black_button = QRadioButton("White"), QRadioButton("Black")
        turns = QButtonGroup(self)
        options = QHBoxLayout()
        options.addWidget(QLabel("Opponent:"))
        options.addWidget(self.opponents, 1)
        options.addSpacing(12)
        options.addWidget(QLabel("To move:"))
        for button, color in ((self.white_button, chess.WHITE), (self.black_button, chess.BLACK)):
            turns.addButton(button)
            button.clicked.connect(lambda _c=False, color=color: self.set_turn(color))
            options.addWidget(button)

        self.help_box = QCheckBox("Show the evaluation bar and arrows on this board")
        self.help_box.setChecked(show_help)
        self.help_box.toggled.connect(self.help_changed.emit)
        self.moves = QPlainTextEdit()
        self.moves.setReadOnly(True)
        self.moves.setFixedHeight(52)
        self.moves.setPlaceholderText("The moves appear here.")
        tip = QLabel("Drag a piece or click it and its new square. "
                     "Right-click a square to correct a piece that was read wrongly.")
        tip.setWordWrap(True)
        tip.setStyleSheet("color: gray;")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 4, 10, 10)
        lay.addWidget(self.frame, 1)
        lay.addWidget(self.state)
        lay.addWidget(self.note)
        lay.addLayout(buttons)
        lay.addLayout(options)
        lay.addWidget(self.help_box)
        lay.addWidget(self.moves)
        lay.addWidget(tip)
        room = self.screen().availableGeometry().height() - 50       # the window's title bar
        self.resize(600, min(800, room))
        self._show()

    # -- what the app asks for -------------------------------------------------
    @property
    def user_color(self) -> bool:
        return chess.BLACK if self.flipped else chess.WHITE

    def fen(self) -> str | None:
        """The position, or None if it isn't a possible one."""
        return None if self.game.problem() else self.game.board.fen()

    def engine_to_move(self) -> bool:
        return self.opponent != NOBODY and self.game.board.turn != self.user_color \
            and not self.game.problem() and not self.game.over()

    def board_rect(self) -> QRect:
        """Where the board is on the screen."""
        return QRect(self.board.mapToGlobal(QPoint(0, 0)), self.board.size())

    def set_opponents(self, choices: list[tuple[int, str]], current: int) -> None:
        """``choices``: (strength, text) of every opponent there is."""
        self._names = [*choices, (NOBODY, "Nobody, I move both sides")]
        self.opponents.clear()
        self.opponents.addItems([text for _, text in self._names])
        values = [value for value, _ in self._names]
        # An engine without levels only has one entry, whatever strength was chosen before.
        index = values.index(current) if current in values else 0
        self.opponent = values[index]
        self.opponents.setCurrentIndex(index)
        self._show()

    def say(self, text: str) -> None:
        self.note.setText(text)

    # -- the game ----------------------------------------------------------------
    def start(self, fen: str, flipped: bool | None = None, note: str = "") -> None:
        """Play on from this position."""
        self.game.start(fen)
        self.number += 1
        if flipped is not None:
            self.flipped = flipped
        self._moved(note)

    def start_new(self) -> None:
        self.new_game.emit()
        self.start(chess.STARTING_FEN)

    def _user_move(self, move: chess.Move) -> None:
        if not self.engine_to_move() and self.game.play(move):
            self._moved()

    def engine_move(self, fen: str, uci: str) -> None:
        """The opponent's move in position ``fen``, if that is still the one on the board."""
        if self.engine_to_move() and fen == self.fen() and self.game.play(chess.Move.from_uci(uci), True):
            self._moved(self.note.text())        # the user hasn't done anything since it appeared

    def opponent_failed(self) -> None:
        """No move is coming: go on without an opponent."""
        self.opponent = NOBODY
        self.opponents.setCurrentIndex(len(self._names) - 1)
        self._moved("The engine does not answer. You can move both sides, or pick an opponent again.")

    def take_back(self) -> None:
        """Back to the user's last own move."""
        self.game.take_back()
        while self.engine_to_move() and self.game.moves:
            self.game.take_back()
        self.number += 1
        self._moved()

    def switch_sides(self) -> None:
        self.flipped = not self.flipped
        self._moved()

    def set_turn(self, color: bool) -> None:
        """The other side is to move in the position that was taken over."""
        if color == self.game.first.turn:
            return
        before = self.game.first.fen()
        self.game.start(with_turn(before, color))
        problem = self.game.problem()
        if problem:
            self.game.start(before)
        self.number += 1
        self._moved(problem or "")

    def _correct(self, square: int, piece: chess.Piece | None) -> None:
        # An engine that began at once answered a position that was never there.
        game = self.game
        wrong = game.board
        if not game.moved_by_hand():
            wrong = game.first
            if game.moves and square == game.moves[0].to_square:
                square = game.moves[0].from_square       # the piece it moved stood there
        self.start(with_piece(wrong.fen(), square, piece))

    def _pick_opponent(self, index: int) -> None:
        self.opponent = self._names[index][0]
        self.opponent_changed.emit(self.opponent)
        self._moved()

    def _moved(self, note: str = "") -> None:
        self.say(note)
        self._show()
        self.changed.emit()

    def _show(self) -> None:
        game = self.game
        side = "White" if game.board.turn == chess.WHITE else "Black"
        problem, over = game.problem(), game.over()
        if problem or over:
            movable = ()
            self.state.setText(problem or over)
        elif self.opponent == NOBODY:
            movable = (chess.WHITE, chess.BLACK)
            self.state.setText(f"{side} to move")
        else:
            movable = (self.user_color,)
            self.state.setText(f"The engine ({side}) is thinking…" if self.engine_to_move()
                               else f"Your move ({side})")
        self.board.show_game(game.board, self.flipped, game.moves[-1] if game.moves else None, movable)
        self.moves.setPlainText(game.text())
        self.moves.verticalScrollBar().setValue(self.moves.verticalScrollBar().maximum())
        self.back_button.setEnabled(game.moved_by_hand() or bool(game.moves) and self.opponent == NOBODY)
        turn = game.board.turn if game.moved_by_hand() else game.first.turn
        (self.white_button if turn == chess.WHITE else self.black_button).setChecked(True)
        for button in (self.white_button, self.black_button):
            button.setEnabled(not game.moved_by_hand())
            button.setToolTip("" if button.isEnabled() else "Known from the moves. Take them back to change it.")

    # -- window ------------------------------------------------------------------
    def moveEvent(self, event):  # noqa: N802 - Qt naming
        super().moveEvent(event)
        self.placed.emit()

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self.placed.emit()

    def closeEvent(self, event):  # noqa: N802
        super().closeEvent(event)
        self.hide()
        self.closed.emit()
