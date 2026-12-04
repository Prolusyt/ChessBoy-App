"""Keep a board's position, side to move and orientation steady over a game.

A single screenshot says little about whose turn it is (only a last-move
highlight hints at it, and a clicked piece lights up a square too), and an
orientation guess can flip in sparse endgames. So each board keeps what it
has learned:

- A reading that follows from the shown position by a move (or two, when a
  scan missed one) is taken at once, and the move itself tells whose turn it
  is now. That beats any highlight or guess.
- With the same pieces on the board, the side to move only changes when a
  guess is replaced by a highlight, or when a highlight-based turn is
  contradicted by highlights for a while. A turn learned from a move never
  changes without a move.
- A reading that is the shown position turned around (the orientation was
  misjudged) is turned back. The same pieces seen with the other side at the
  bottom mean the board was really flipped on the page.
- Castling stays ruled out for the rest of the game once a king or rook has
  been seen off its start square, even after it walks back.
- A pawn seen to go two squares can be captured en passant, until the next move.
- Any other change, such as pieces vanishing while being dragged or animated
  or a misread, must be read the same way for a moment before it is shown. A
  board that can't be read keeps its last position for a while instead of
  turning grey.
"""

from __future__ import annotations

from functools import lru_cache

from . import chesscore as chess

CONFIRM_S = 0.9   # an unexplained change must be read this long before it is shown
HOLD_S = 2.5      # an unreadable board keeps showing its last position this long

# How the side to move of the shown position is known, weakest first.
GUESS, HIGHLIGHT, MOVE = 0, 1, 2


def _placement(fen: str) -> str:
    return fen.split(" ", 1)[0]


def _turn(fen: str) -> bool:
    return fen.split(" ")[1] == "w"


@lru_cache(maxsize=512)
def turns_after(old_fen: str, new_fen: str, plies: int = 2, trust_turn: bool = False) -> frozenset:
    """Who can be to move once ``new_fen``'s pieces arise from ``old_fen`` within ``plies`` moves.

    Empty when no legal sequence leads there. Unless ``trust_turn``, the side to move
    of ``old_fen`` may itself be a wrong guess, so both sides are tried; the result
    then holds both colours only when both readings explain the change.
    """
    new = chess.Board(new_fen)
    target = (new.occupied, new.board_fen())
    old = chess.Board(old_fen)
    if old.board_fen() == target[1]:
        return frozenset()  # same pieces, only the side to move differs: not a move
    found = set()
    for turn in ((old.turn,) if trust_turn else (old.turn, not old.turn)):
        board = old.copy(stack=False)
        if turn != old.turn:
            board.turn, board.ep_square = turn, None
        if not board.is_valid():
            continue
        plies_used = _reaches(board, target, plies)
        if plies_used:
            # After an odd number of moves the other side is to move.
            found.add(turn if plies_used % 2 == 0 else not turn)
    return frozenset(found)


def next_fen(fen: str, move: str) -> str | None:
    """The position as :class:`PositionFilter` will show it once ``move`` (UCI) is played.

    None if the move is not legal. Like every position read from the screen it has no
    move counters.
    """
    board = chess.Board(fen)
    played = chess.Move.from_uci(move)
    if not board.is_legal(played):
        return None
    board.push(played)
    board.halfmove_clock, board.fullmove_number = 0, 1
    return board.fen()


@lru_cache(maxsize=512)
def with_en_passant(old_fen: str, new_fen: str) -> str:
    """``new_fen`` with the en passant capture that the last move made possible, if it did.

    ``new_fen`` arose from ``old_fen`` by one or two moves and its side to move is right.
    So a pawn went two squares last exactly when the pieces with that pawn put back are
    those of ``old_fen``, or one move away from them.
    """
    board = chess.Board(new_fen)
    us, them = board.turn, not board.turn
    for file in range(8):
        target = chess.square(file, 5 if us == chess.WHITE else 2)     # where a pawn would capture
        pawn, start = (target - 8, target + 8) if us == chess.WHITE else (target + 8, target - 8)
        board.ep_square = target
        if not (board.has_legal_en_passant() and board.is_valid()):
            continue
        before = chess.Board(new_fen)
        before.set_piece_at(start, before.piece_at(pawn))
        before.remove_piece_at(pawn)
        before.turn = them
        if before.board_fen() == _placement(old_fen) or \
                them in turns_after(old_fen, before.fen(), plies=1):
            return board.fen()
    return new_fen


def follows_by_move(old_fen: str, new_fen: str, plies: int = 2) -> bool:
    """True if ``new_fen``'s placement arises from ``old_fen`` within ``plies`` legal moves."""
    return bool(turns_after(old_fen, new_fen, plies))


def _reaches(board: chess.Board, target: tuple[int, str], plies: int) -> int:
    """Fewest moves (up to ``plies``) that lead to ``target``, 0 if none do."""
    for move in board.legal_moves:
        board.push(move)
        try:
            if board.occupied == target[0] and board.board_fen() == target[1]:
                return 1
        finally:
            board.pop()
    if plies > 1:
        for move in board.legal_moves:
            board.push(move)
            try:
                used = _reaches(board, target, plies - 1)
                if used:
                    return used + 1
            finally:
                board.pop()
    return 0


def _with_turn(fen: str, turn: bool) -> str:
    """``fen`` with ``turn`` to move, or unchanged if that would be illegal (a side in check)."""
    if _turn(fen) == turn:
        return fen
    board = chess.Board(fen)
    board.turn = turn
    board.ep_square = None
    return board.fen() if board.is_valid() else fen


@lru_cache(maxsize=256)
def rotated(fen: str) -> str | None:
    """The position turned by 180°: what a reading with the wrong orientation gives."""
    board = chess.Board(fen)
    board = board.transform(chess.flip_vertical).transform(chess.flip_horizontal)
    board.ep_square = None
    board.castling_rights = chess.BB_CORNERS
    board.castling_rights = board.clean_castling_rights()
    return board.fen() if board.is_valid() else None


class PositionFilter:
    """The position to show for one board, updated with every scan's reading."""

    def __init__(self) -> None:
        self.fen: str | None = None
        self.flipped = False
        self.source = GUESS                       # how the side to move is known
        self.game = 0                             # counts up when a position did not come from a move
        self._pending: tuple[str, bool] | None = None
        self._pending_since = 0.0
        self._turn_pending: bool | None = None
        self._turn_pending_since = 0.0
        self._lost_since: float | None = None
        self._no_castling = 0                     # corners that can't castle any more this game

    @property
    def turn_known(self) -> bool:
        return self.source > GUESS

    def _result(self) -> tuple[str | None, bool, bool]:
        return self.fen, self.turn_known, self.flipped

    def update(self, fen: str | None, turn_known: bool, flipped: bool,
               now: float) -> tuple[str | None, bool, bool]:
        """Feed one reading; returns the (fen, side to move known, flipped) to show."""
        if fen is None:
            if self.fen is not None:
                if self._lost_since is None:
                    self._lost_since = now
                if now - self._lost_since < HOLD_S:
                    return self._result()
            self.fen, self._pending = None, None
            return None, False, self.flipped
        self._lost_since = None
        source = HIGHLIGHT if turn_known else GUESS

        if self.fen is None:
            self._accept(fen, source, flipped)
            return self._result()

        if flipped != self.flipped:
            if _placement(fen) == _placement(self.fen):
                self.flipped = flipped          # the board was turned around on the page
            else:
                turned = rotated(fen)
                if turned is not None and (_placement(turned) == _placement(self.fen)
                                           or self._moves_to(turned)):
                    fen, flipped = turned, self.flipped   # orientation misjudged in this frame

        if _placement(fen) == _placement(self.fen):
            self._pending = None
            self._same_pieces(_turn(fen), source, now)
            return self._result()

        turns = self._moves_to(fen)
        if turns:
            if len(turns) == 1:
                turn = next(iter(turns))
                fen = _with_turn(fen, turn)
                if _turn(fen) == turn:
                    fen = with_en_passant(self.fen, fen)
                self._accept(fen, MOVE, flipped, by_move=True)
            else:
                self._accept(fen, source, flipped, by_move=True)
            return self._result()

        key = (_placement(fen), flipped)
        if key != self._pending:
            self._pending, self._pending_since = key, now
        elif now - self._pending_since >= CONFIRM_S:
            self._accept(fen, source, flipped)
        return self._result()

    def _moves_to(self, fen: str) -> frozenset:
        if self.source > GUESS:
            turns = turns_after(self.fen, fen, trust_turn=True)
            if turns:
                return turns
        return turns_after(self.fen, fen)

    def _same_pieces(self, turn: bool, source: int, now: float) -> None:
        if turn == _turn(self.fen):
            self._turn_pending = None
            self.source = max(self.source, source)
            return
        if source == GUESS or self.source == MOVE:
            # A guess never overrides anything, and without a move the turn can't change
            # (a clicked piece lights up its square and looks like a last move).
            return
        if self.source == GUESS:
            self._set_turn(turn, HIGHLIGHT)
            return
        # Highlight against highlight: believe the page once it keeps saying so.
        if self._turn_pending != turn:
            self._turn_pending, self._turn_pending_since = turn, now
        elif now - self._turn_pending_since >= CONFIRM_S:
            self._set_turn(turn, HIGHLIGHT)

    def _set_turn(self, turn: bool, source: int) -> None:
        fen = _with_turn(self.fen, turn)
        if _turn(fen) == turn:
            self.fen, self.source = fen, source
        self._turn_pending = None

    def _accept(self, fen: str, source: int, flipped: bool, by_move: bool = False) -> None:
        if _placement(fen) == chess.STARTING_BOARD_FEN:
            fen, source = _with_turn(fen, chess.WHITE), MOVE   # nobody has moved yet
        if not by_move:
            # A new game or a position jumped to: only its pieces tell what may castle.
            self._no_castling = 0
            self.game += 1
        fen = self._castling(fen)
        self.fen, self.source, self.flipped = fen, source, flipped
        self._pending = self._turn_pending = None

    def _castling(self, fen: str) -> str:
        """``fen`` without the castling that a king or rook move earlier in this game ruled out.

        A screenshot only shows where the pieces stand now: a king that went e1-f1-e1
        looks like it never moved. So every corner whose king or rook has been seen off
        its start square is remembered, and stays without castling for the rest of the game.
        """
        board = chess.Board(fen)
        board.castling_rights = chess.BB_CORNERS
        possible = board.clean_castling_rights()
        self._no_castling |= chess.BB_CORNERS & ~possible
        board.castling_rights = possible & ~self._no_castling
        return board.fen()
