"""A game on ChessBoy's own board: the moves played, taking them back, and how it ends."""

from __future__ import annotations

from . import chesscore as chess


class Game:
    """The moves played from a first position, which need not be the starting one."""

    def __init__(self, fen: str = chess.STARTING_FEN):
        self.start(fen)

    def start(self, fen: str) -> None:
        self.board = chess.Board(fen)
        self.first = chess.Board(fen)
        self.moves: list[chess.Move] = []
        self.sans: list[str] = []
        self.by_engine: list[bool] = []
        self._positions = [self._key()]

    def _key(self) -> str:
        """What makes two positions the same: pieces, side to move, castling and en passant."""
        return " ".join(self.board.fen().split(" ")[:4])

    def play(self, move: chess.Move, by_engine: bool = False) -> bool:
        if self.over() or not self.board.is_legal(move):
            return False
        self.sans.append(self.board.san(move))
        self.board.push(move)
        self.moves.append(move)
        self.by_engine.append(by_engine)
        self._positions.append(self._key())
        return True

    def take_back(self) -> None:
        if self.moves:
            self.board.pop()
            for played in (self.moves, self.sans, self.by_engine, self._positions):
                played.pop()

    def moved_by_hand(self) -> bool:
        return not all(self.by_engine)

    def problem(self) -> str | None:
        """Why nobody can play on from here, e.g. after a piece was read wrongly."""
        status = self.board.status()
        if status & (chess.STATUS_EMPTY | chess.STATUS_NO_WHITE_KING | chess.STATUS_NO_BLACK_KING
                     | chess.STATUS_TOO_MANY_KINGS):
            return "Each side needs exactly one king."
        if status & chess.STATUS_PAWNS_ON_BACKRANK:
            return "There is a pawn on the first or last rank."
        if status & chess.STATUS_OPPOSITE_CHECK:
            side, other = ("White", "Black") if self.board.turn == chess.WHITE else ("Black", "White")
            return f"{side} can't be to move: {other}'s king is in check."
        return "These pieces can't stand like this in a game." if status else None

    def over(self) -> str | None:
        """How the game ended, or None while it goes on."""
        if self.problem():
            return None
        if self.board.is_checkmate():
            return f"Checkmate: {'Black' if self.board.turn == chess.WHITE else 'White'} wins"
        if self.board.is_stalemate():
            return "Draw: stalemate"
        if self.board.is_insufficient_material():
            return "Draw: neither side can mate"
        if self._positions.count(self._positions[-1]) >= 3:
            return "Draw: the same position for the third time"
        if self.board.halfmove_clock >= 100:
            return "Draw: 50 moves without a capture or pawn move"
        return None

    def text(self) -> str:
        """The moves like "1. e4 e5 2. Nf3"."""
        number, white = self.first.fullmove_number, self.first.turn == chess.WHITE
        parts = []
        for i, san in enumerate(self.sans):
            if white:
                parts.append(f"{number}.")
            elif i == 0:
                parts.append(f"{number}…")
            parts.append(san)
            number += not white
            white = not white
        return " ".join(parts)


def with_turn(fen: str, turn: bool) -> str:
    """The same pieces with ``turn`` to move."""
    board = chess.Board(fen)
    if board.turn != turn:
        board.turn, board.ep_square = turn, None
    return board.fen()


def with_piece(fen: str, square: int, piece: chess.Piece | None) -> str:
    """The position with another piece, or none, on one square."""
    board = chess.Board(fen)
    board.set_piece_at(square, piece)
    board.ep_square = None
    # A king or rook put on its start square may castle; what was ruled out otherwise stays so.
    regained = {chess.parse_square("e1"): 0x81, chess.parse_square("e8"): 0x81 << 56}.get(
        square, chess.BB_SQUARES[square] & chess.BB_CORNERS)
    board.castling_rights |= regained
    board.castling_rights = board.clean_castling_rights()
    return board.fen()


def as_on_screen(fen: str) -> str:
    """The position without its move counters, like one read from the screen."""
    return " ".join(fen.split(" ")[:4]) + " 0 1"

