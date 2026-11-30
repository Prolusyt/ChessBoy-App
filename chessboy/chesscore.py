"""The rules of chess, as much as ChessBoy needs: positions, legal moves, FEN,
standard notation (SAN), check, mate and sanity checks for positions read
from the screen.

Squares are numbered 0..63 from a1 (0) to h8 (63); colours are booleans
(``WHITE`` is True) and piece types are 1..6 (pawn..king).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable, Iterator

WHITE, BLACK = True, False
COLORS = (WHITE, BLACK)
PAWN, KNIGHT, BISHOP, ROOK, QUEEN, KING = 1, 2, 3, 4, 5, 6
PIECE_TYPES = (PAWN, KNIGHT, BISHOP, ROOK, QUEEN, KING)
PIECE_LETTERS = " pnbrqk"
FILE_NAMES = "abcdefgh"
RANK_NAMES = "12345678"

STARTING_BOARD_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR"
STARTING_FEN = STARTING_BOARD_FEN + " w KQkq - 0 1"

SQUARES = range(64)


def square(file: int, rank: int) -> int:
    return rank * 8 + file


def square_file(sq: int) -> int:
    return sq & 7


def square_rank(sq: int) -> int:
    return sq >> 3


def square_name(sq: int) -> str:
    return FILE_NAMES[sq & 7] + RANK_NAMES[sq >> 3]


def parse_square(name: str) -> int:
    if len(name) != 2 or name[0] not in FILE_NAMES or name[1] not in RANK_NAMES:
        raise ValueError(f"not a square: {name!r}")
    return square(FILE_NAMES.index(name[0]), RANK_NAMES.index(name[1]))


# Named squares: A1 = 0 ... H8 = 63.
for _sq in SQUARES:
    globals()[square_name(_sq).upper()] = _sq

BB_SQUARES = [1 << sq for sq in SQUARES]
BB_CORNERS = BB_SQUARES[0] | BB_SQUARES[7] | BB_SQUARES[56] | BB_SQUARES[63]


def flip_vertical(sq: int) -> int:
    """Mirror a square top to bottom (a1 <-> a8). For :meth:`Board.transform`."""
    return sq ^ 56


def flip_horizontal(sq: int) -> int:
    """Mirror a square left to right (a1 <-> h1). For :meth:`Board.transform`."""
    return sq ^ 7


# -- pieces and moves --------------------------------------------------------

@dataclass(frozen=True)
class Piece:
    piece_type: int
    color: bool

    def symbol(self) -> str:
        letter = PIECE_LETTERS[self.piece_type]
        return letter.upper() if self.color == WHITE else letter

    @classmethod
    def from_symbol(cls, symbol: str) -> "Piece":
        return cls(PIECE_LETTERS.index(symbol.lower()), symbol.isupper())


@dataclass(frozen=True)
class Move:
    from_square: int
    to_square: int
    promotion: int | None = None

    def uci(self) -> str:
        if not self:
            return "0000"
        promo = PIECE_LETTERS[self.promotion] if self.promotion else ""
        return square_name(self.from_square) + square_name(self.to_square) + promo

    @classmethod
    def from_uci(cls, text: str) -> "Move":
        if text == "0000":
            return cls.null()
        if len(text) not in (4, 5):
            raise ValueError(f"not a UCI move: {text!r}")
        promo = None
        if len(text) == 5:
            if text[4] not in "nbrq":
                raise ValueError(f"not a UCI move: {text!r}")
            promo = PIECE_LETTERS.index(text[4])
        move = cls(parse_square(text[:2]), parse_square(text[2:4]), promo)
        if move.from_square == move.to_square:
            raise ValueError(f"not a UCI move: {text!r}")
        return move

    @classmethod
    def null(cls) -> "Move":
        return cls(0, 0)

    def __bool__(self) -> bool:
        return self.from_square != self.to_square

    def __str__(self) -> str:
        return self.uci()


class SquareSet:
    """A set of squares stored as a 64-bit mask."""

    __slots__ = ("mask",)

    def __init__(self, mask: int = 0):
        self.mask = mask

    def __iter__(self) -> Iterator[int]:
        mask = self.mask
        while mask:
            low = mask & -mask
            yield low.bit_length() - 1
            mask ^= low

    def __len__(self) -> int:
        return bin(self.mask).count("1")

    def __bool__(self) -> bool:
        return bool(self.mask)

    def __contains__(self, sq: int) -> bool:
        return bool(self.mask >> sq & 1)

    def __or__(self, other: "SquareSet") -> "SquareSet":
        return SquareSet(self.mask | other.mask)

    def __and__(self, other: "SquareSet") -> "SquareSet":
        return SquareSet(self.mask & other.mask)

    def __eq__(self, other) -> bool:
        return isinstance(other, SquareSet) and other.mask == self.mask

    def __hash__(self) -> int:
        return hash(self.mask)

    def __repr__(self) -> str:
        return "SquareSet(" + ", ".join(square_name(s) for s in self) + ")"


# -- move tables ---------------------------------------------------------------

def _steps(deltas: Iterable[tuple[int, int]]) -> list[list[int]]:
    table = []
    for sq in SQUARES:
        f, r = square_file(sq), square_rank(sq)
        table.append([square(f + df, r + dr) for df, dr in deltas
                      if 0 <= f + df < 8 and 0 <= r + dr < 8])
    return table


def _rays(deltas: Iterable[tuple[int, int]]) -> list[list[list[int]]]:
    table = []
    for sq in SQUARES:
        rays = []
        for df, dr in deltas:
            ray, f, r = [], square_file(sq) + df, square_rank(sq) + dr
            while 0 <= f < 8 and 0 <= r < 8:
                ray.append(square(f, r))
                f, r = f + df, r + dr
            if ray:
                rays.append(ray)
        table.append(rays)
    return table


KNIGHT_STEPS = _steps([(1, 2), (2, 1), (2, -1), (1, -2), (-1, -2), (-2, -1), (-2, 1), (-1, 2)])
KING_STEPS = _steps([(1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)])
DIAGONAL_RAYS = _rays([(1, 1), (-1, 1), (-1, -1), (1, -1)])
STRAIGHT_RAYS = _rays([(1, 0), (0, 1), (-1, 0), (0, -1)])
# Squares a pawn of each colour attacks from each square.
PAWN_ATTACKS = {WHITE: _steps([(-1, 1), (1, 1)]), BLACK: _steps([(-1, -1), (1, -1)])}
PROMOTIONS = (QUEEN, ROOK, BISHOP, KNIGHT)

# Castling: (king from, king to, rook from, rook to, squares that must be empty,
# squares the king passes that must not be attacked).
CASTLES = {
    (WHITE, "K"): (4, 6, 7, 5, (5, 6), (4, 5, 6)),
    (WHITE, "Q"): (4, 2, 0, 3, (1, 2, 3), (4, 3, 2)),
    (BLACK, "K"): (60, 62, 63, 61, (61, 62), (60, 61, 62)),
    (BLACK, "Q"): (60, 58, 56, 59, (57, 58, 59), (60, 59, 58)),
}
CASTLE_ROOK_SQUARE = {(WHITE, "K"): 7, (WHITE, "Q"): 0, (BLACK, "K"): 63, (BLACK, "Q"): 56}

# Board.status() flags: 0 means the position is legal.
STATUS_VALID = 0
STATUS_NO_WHITE_KING = 1 << 0
STATUS_NO_BLACK_KING = 1 << 1
STATUS_TOO_MANY_KINGS = 1 << 2
STATUS_TOO_MANY_WHITE_PAWNS = 1 << 3
STATUS_TOO_MANY_BLACK_PAWNS = 1 << 4
STATUS_PAWNS_ON_BACKRANK = 1 << 5
STATUS_TOO_MANY_WHITE_PIECES = 1 << 6
STATUS_TOO_MANY_BLACK_PIECES = 1 << 7
STATUS_BAD_CASTLING_RIGHTS = 1 << 8
STATUS_INVALID_EP_SQUARE = 1 << 9
STATUS_OPPOSITE_CHECK = 1 << 10
STATUS_EMPTY = 1 << 11
STATUS_TOO_MANY_CHECKERS = 1 << 12
STATUS_IMPOSSIBLE_CHECK = 1 << 13


def _collinear(a: int, b: int, c: int) -> bool:
    """Do three squares lie on one rank, file or diagonal?"""
    (fa, ra), (fb, rb), (fc, rc) = ((square_file(x), square_rank(x)) for x in (a, b, c))
    return (fb - fa) * (rc - ra) == (fc - fa) * (rb - ra) and         ((fa == fb == fc) or (ra == rb == rc) or abs(fb - fa) == abs(rb - ra))


class Board:
    """A chess position with the moves played on it (so moves can be taken back)."""

    def __init__(self, fen: str | None = STARTING_FEN):
        self._squares: list[Piece | None] = [None] * 64
        self.turn = WHITE
        self.castling_rights = 0        # mask of the rook squares that may still castle
        self.ep_square: int | None = None
        self.halfmove_clock = 0
        self.fullmove_number = 1
        self._stack: list[tuple] = []
        if fen is not None:
            self.set_fen(fen)

    # -- reading and writing -------------------------------------------------
    def set_fen(self, fen: str) -> None:
        parts = fen.split()
        if not parts:
            raise ValueError("empty FEN")
        self.set_board_fen(parts[0])
        turn = parts[1] if len(parts) > 1 else "w"
        if turn not in ("w", "b"):
            raise ValueError(f"bad side to move in FEN: {fen!r}")
        self.turn = turn == "w"
        rights = parts[2] if len(parts) > 2 else "-"
        mask = 0
        if rights != "-":
            for ch in rights:
                key = {"K": (WHITE, "K"), "Q": (WHITE, "Q"), "k": (BLACK, "K"), "q": (BLACK, "Q")}.get(ch)
                if key is None:
                    raise ValueError(f"bad castling rights in FEN: {fen!r}")
                mask |= BB_SQUARES[CASTLE_ROOK_SQUARE[key]]
        self.castling_rights = mask
        ep = parts[3] if len(parts) > 3 else "-"
        self.ep_square = None if ep == "-" else parse_square(ep)
        self.halfmove_clock = int(parts[4]) if len(parts) > 4 else 0
        self.fullmove_number = max(1, int(parts[5])) if len(parts) > 5 else 1
        self._stack.clear()

    def set_board_fen(self, placement: str) -> None:
        rows = placement.split("/")
        if len(rows) != 8:
            raise ValueError(f"bad piece placement: {placement!r}")
        squares: list[Piece | None] = [None] * 64
        for i, row in enumerate(rows):
            rank, f = 7 - i, 0
            for ch in row:
                if ch.isdigit():
                    f += int(ch)
                elif ch.lower() in "pnbrqk":
                    if f > 7:
                        raise ValueError(f"bad piece placement: {placement!r}")
                    squares[square(f, rank)] = Piece.from_symbol(ch)
                    f += 1
                else:
                    raise ValueError(f"bad piece placement: {placement!r}")
            if f != 8:
                raise ValueError(f"bad piece placement: {placement!r}")
        self._squares = squares

    def board_fen(self) -> str:
        rows = []
        for rank in range(7, -1, -1):
            row, empty = "", 0
            for f in range(8):
                piece = self._squares[square(f, rank)]
                if piece is None:
                    empty += 1
                    continue
                if empty:
                    row += str(empty)
                    empty = 0
                row += piece.symbol()
            rows.append(row + (str(empty) if empty else ""))
        return "/".join(rows)

    def castling_fen(self) -> str:
        text = ""
        for letter, key in (("K", (WHITE, "K")), ("Q", (WHITE, "Q")), ("k", (BLACK, "K")),
                            ("q", (BLACK, "Q"))):
            if self.castling_rights & BB_SQUARES[CASTLE_ROOK_SQUARE[key]]:
                text += letter
        return text or "-"

    def fen(self) -> str:
        """The FEN. The en passant square is only given when that capture is possible."""
        ep = square_name(self.ep_square) if self.has_legal_en_passant() else "-"
        return (f"{self.board_fen()} {'w' if self.turn else 'b'} {self.castling_fen()} {ep} "
                f"{self.halfmove_clock} {self.fullmove_number}")

    def copy(self, stack: bool = True) -> "Board":
        board = Board(None)
        board._squares = list(self._squares)
        board.turn = self.turn
        board.castling_rights = self.castling_rights
        board.ep_square = self.ep_square
        board.halfmove_clock = self.halfmove_clock
        board.fullmove_number = self.fullmove_number
        if stack:
            board._stack = list(self._stack)
        return board

    def __repr__(self) -> str:
        return f"Board({self.fen()!r})"

    # -- pieces --------------------------------------------------------------
    def piece_at(self, sq: int) -> Piece | None:
        return self._squares[sq]

    def piece_type_at(self, sq: int) -> int | None:
        piece = self._squares[sq]
        return piece.piece_type if piece else None

    def color_at(self, sq: int) -> bool | None:
        piece = self._squares[sq]
        return piece.color if piece else None

    def set_piece_at(self, sq: int, piece: Piece | None) -> None:
        self._squares[sq] = piece

    def remove_piece_at(self, sq: int) -> Piece | None:
        piece, self._squares[sq] = self._squares[sq], None
        return piece

    def piece_map(self) -> dict[int, Piece]:
        return {sq: p for sq, p in enumerate(self._squares) if p is not None}

    def pieces(self, piece_type: int, color: bool) -> SquareSet:
        mask = 0
        for sq, p in enumerate(self._squares):
            if p is not None and p.piece_type == piece_type and p.color == color:
                mask |= 1 << sq
        return SquareSet(mask)

    def king(self, color: bool) -> int | None:
        for sq, p in enumerate(self._squares):
            if p is not None and p.piece_type == KING and p.color == color:
                return sq
        return None

    @property
    def occupied(self) -> int:
        mask = 0
        for sq, p in enumerate(self._squares):
            if p is not None:
                mask |= 1 << sq
        return mask

    def transform(self, fn: Callable[[int], int]) -> "Board":
        """A copy with every piece moved to ``fn(square)`` (e.g. :func:`flip_vertical`).

        Castling rights and the en passant square are dropped; the side to move stays.
        """
        board = self.copy(stack=False)
        board._squares = [None] * 64
        for sq, p in self.piece_map().items():
            board._squares[fn(sq)] = p
        board.castling_rights = 0
        board.ep_square = None
        return board

    # -- attacks -------------------------------------------------------------
    def attacks(self, sq: int) -> SquareSet:
        """Squares the piece on ``sq`` attacks (pins are ignored)."""
        piece = self._squares[sq]
        if piece is None:
            return SquareSet()
        mask = 0
        for target in self._attack_squares(sq, piece):
            mask |= 1 << target
        return SquareSet(mask)

    def _attack_squares(self, sq: int, piece: Piece) -> list[int]:
        kind = piece.piece_type
        if kind == PAWN:
            return PAWN_ATTACKS[piece.color][sq]
        if kind == KNIGHT:
            return KNIGHT_STEPS[sq]
        if kind == KING:
            return KING_STEPS[sq]
        out = []
        rays = (DIAGONAL_RAYS[sq] if kind == BISHOP else STRAIGHT_RAYS[sq] if kind == ROOK
                else DIAGONAL_RAYS[sq] + STRAIGHT_RAYS[sq])
        squares = self._squares
        for ray in rays:
            for target in ray:
                out.append(target)
                if squares[target] is not None:
                    break
        return out

    def attackers(self, color: bool, sq: int) -> SquareSet:
        """Pieces of ``color`` that attack ``sq`` (pins are ignored)."""
        mask = 0
        squares = self._squares
        for src in PAWN_ATTACKS[not color][sq]:   # a white pawn attacks sq from below it
            p = squares[src]
            if p is not None and p.color == color and p.piece_type == PAWN:
                mask |= 1 << src
        for src in KNIGHT_STEPS[sq]:
            p = squares[src]
            if p is not None and p.color == color and p.piece_type == KNIGHT:
                mask |= 1 << src
        for src in KING_STEPS[sq]:
            p = squares[src]
            if p is not None and p.color == color and p.piece_type == KING:
                mask |= 1 << src
        for rays, kinds in ((DIAGONAL_RAYS[sq], (BISHOP, QUEEN)), (STRAIGHT_RAYS[sq], (ROOK, QUEEN))):
            for ray in rays:
                for src in ray:
                    p = squares[src]
                    if p is None:
                        continue
                    if p.color == color and p.piece_type in kinds:
                        mask |= 1 << src
                    break
        return SquareSet(mask)

    def is_attacked_by(self, color: bool, sq: int) -> bool:
        return bool(self.attackers(color, sq))

    def checkers(self) -> SquareSet:
        king = self.king(self.turn)
        return self.attackers(not self.turn, king) if king is not None else SquareSet()

    def is_check(self) -> bool:
        return bool(self.checkers())

    def was_into_check(self) -> bool:
        """True if the side that just moved left its own king in check."""
        king = self.king(not self.turn)
        return king is not None and self.is_attacked_by(self.turn, king)

    # -- moves ---------------------------------------------------------------
    def _pseudo_legal_moves(self) -> Iterator[Move]:
        us, squares = self.turn, self._squares
        for sq, piece in enumerate(squares):
            if piece is None or piece.color != us:
                continue
            kind = piece.piece_type
            if kind == PAWN:
                yield from self._pawn_moves(sq)
            elif kind == KNIGHT or kind == KING:
                for target in (KNIGHT_STEPS if kind == KNIGHT else KING_STEPS)[sq]:
                    other = squares[target]
                    if other is None or other.color != us:
                        yield Move(sq, target)
            else:
                rays = (DIAGONAL_RAYS[sq] if kind == BISHOP else STRAIGHT_RAYS[sq] if kind == ROOK
                        else DIAGONAL_RAYS[sq] + STRAIGHT_RAYS[sq])
                for ray in rays:
                    for target in ray:
                        other = squares[target]
                        if other is None:
                            yield Move(sq, target)
                            continue
                        if other.color != us:
                            yield Move(sq, target)
                        break
        yield from self._castling_moves()

    def _pawn_moves(self, sq: int) -> Iterator[Move]:
        us, squares = self.turn, self._squares
        step = 8 if us == WHITE else -8
        start_rank, last_rank = (1, 7) if us == WHITE else (6, 0)
        targets = []
        one = sq + step
        if 0 <= one < 64 and squares[one] is None:
            targets.append(one)
            two = one + step
            if square_rank(sq) == start_rank and squares[two] is None:
                targets.append(two)
        for target in PAWN_ATTACKS[us][sq]:
            other = squares[target]
            if (other is not None and other.color != us) or target == self.ep_square:
                targets.append(target)
        for target in targets:
            if square_rank(target) == last_rank:
                for promo in PROMOTIONS:
                    yield Move(sq, target, promo)
            else:
                yield Move(sq, target)

    def _castling_moves(self) -> Iterator[Move]:
        us = self.turn
        for side in ("K", "Q"):
            king_from, king_to, rook_from, _, empty, safe = CASTLES[(us, side)]
            if not self.castling_rights & BB_SQUARES[rook_from]:
                continue
            if self._squares[king_from] != Piece(KING, us) or self._squares[rook_from] != Piece(ROOK, us):
                continue
            if any(self._squares[s] is not None for s in empty):
                continue
            if any(self.is_attacked_by(not us, s) for s in safe):
                continue
            yield Move(king_from, king_to)

    def _is_safe(self, move: Move) -> bool:
        """Does ``move`` (pseudo-legal) keep the mover's own king out of check?"""
        self.push(move)
        try:
            return not self.was_into_check()
        finally:
            self.pop()

    def generate_legal_moves(self) -> Iterator[Move]:
        for move in list(self._pseudo_legal_moves()):
            if self._is_safe(move):
                yield move

    @property
    def legal_moves(self) -> list[Move]:
        return list(self.generate_legal_moves())

    def is_pseudo_legal(self, move: Move) -> bool:
        return bool(move) and move in set(self._pseudo_legal_moves())

    def is_legal(self, move: Move) -> bool:
        return self.is_pseudo_legal(move) and self._is_safe(move)

    def is_castling(self, move: Move) -> bool:
        piece = self._squares[move.from_square]
        return piece is not None and piece.piece_type == KING and \
            abs(square_file(move.to_square) - square_file(move.from_square)) == 2

    def is_en_passant(self, move: Move) -> bool:
        piece = self._squares[move.from_square]
        return (piece is not None and piece.piece_type == PAWN and move.to_square == self.ep_square
                and square_file(move.from_square) != square_file(move.to_square)
                and self._squares[move.to_square] is None)

    def is_capture(self, move: Move) -> bool:
        target = self._squares[move.to_square]
        return (target is not None and target.color != self.turn) or self.is_en_passant(move)

    def push(self, move: Move) -> None:
        """Play ``move`` (assumed legal; the null move passes the turn)."""
        self._stack.append((list(self._squares), self.turn, self.castling_rights, self.ep_square,
                            self.halfmove_clock, self.fullmove_number))
        squares = self._squares
        if self.turn == BLACK:
            self.fullmove_number += 1
        if not move:
            self.turn = not self.turn
            self.ep_square = None
            self.halfmove_clock += 1
            return
        piece = squares[move.from_square]
        captured = squares[move.to_square]
        ep = self.ep_square
        self.ep_square = None
        reset_clock = piece is not None and piece.piece_type == PAWN or captured is not None
        if piece is not None and piece.piece_type == KING and \
                abs(square_file(move.to_square) - square_file(move.from_square)) == 2:
            side = "K" if move.to_square > move.from_square else "Q"
            _, _, rook_from, rook_to, _, _ = CASTLES[(piece.color, side)]
            squares[rook_to], squares[rook_from] = squares[rook_from], None
        elif piece is not None and piece.piece_type == PAWN:
            if move.to_square == ep and captured is None and \
                    square_file(move.from_square) != square_file(move.to_square):
                squares[move.to_square + (-8 if piece.color == WHITE else 8)] = None
            if abs(move.to_square - move.from_square) == 16:
                self.ep_square = (move.from_square + move.to_square) // 2
        squares[move.to_square] = Piece(move.promotion, piece.color) if move.promotion and piece else piece
        squares[move.from_square] = None
        # Moving a king or rook, or capturing a rook on its corner, ends that castling.
        for sq in (move.from_square, move.to_square):
            self.castling_rights &= ~BB_SQUARES[sq]
        if piece is not None and piece.piece_type == KING:
            back = 0 if piece.color == WHITE else 56
            self.castling_rights &= ~(BB_SQUARES[back] | BB_SQUARES[back + 7])
        self.halfmove_clock = 0 if reset_clock else self.halfmove_clock + 1
        self.turn = not self.turn

    def pop(self) -> None:
        (self._squares, self.turn, self.castling_rights, self.ep_square,
         self.halfmove_clock, self.fullmove_number) = self._stack.pop()

    def has_legal_en_passant(self) -> bool:
        if self.ep_square is None:
            return False
        for src in PAWN_ATTACKS[not self.turn][self.ep_square]:
            p = self._squares[src]
            if p is not None and p.color == self.turn and p.piece_type == PAWN:
                if self._is_safe(Move(src, self.ep_square)):
                    return True
        return False

    # -- notation ------------------------------------------------------------
    def san(self, move: Move) -> str:
        """Standard algebraic notation of a legal ``move``, e.g. "Nbd7", "exd5", "O-O", "e8=Q+"."""
        if not move:
            return "--"
        piece = self._squares[move.from_square]
        if piece is None:
            raise ValueError(f"no piece on {square_name(move.from_square)}")
        if self.is_castling(move):
            text = "O-O" if square_file(move.to_square) == 6 else "O-O-O"
        else:
            capture = self.is_capture(move)
            target = square_name(move.to_square)
            if piece.piece_type == PAWN:
                text = (FILE_NAMES[square_file(move.from_square)] + "x" if capture else "") + target
                if move.promotion:
                    text += "=" + PIECE_LETTERS[move.promotion].upper()
            else:
                text = PIECE_LETTERS[piece.piece_type].upper()
                rivals = [m.from_square for m in self.generate_legal_moves()
                          if m.to_square == move.to_square and m.from_square != move.from_square
                          and self._squares[m.from_square] == piece]
                if rivals:
                    same_file = any(square_file(r) == square_file(move.from_square) for r in rivals)
                    same_rank = any(square_rank(r) == square_rank(move.from_square) for r in rivals)
                    if not same_file:
                        text += FILE_NAMES[square_file(move.from_square)]
                    elif not same_rank:
                        text += RANK_NAMES[square_rank(move.from_square)]
                    else:
                        text += square_name(move.from_square)
                text += ("x" if capture else "") + target
        self.push(move)
        try:
            if self.is_checkmate():
                text += "#"
            elif self.is_check():
                text += "+"
        finally:
            self.pop()
        return text

    # -- game state ------------------------------------------------------------
    def is_checkmate(self) -> bool:
        return self.is_check() and not any(True for _ in self.generate_legal_moves())

    def is_stalemate(self) -> bool:
        return not self.is_check() and not any(True for _ in self.generate_legal_moves())

    def is_insufficient_material(self) -> bool:
        """Neither side can ever mate: K v K, K+minor v K, or K+B v K+B on one square colour."""
        others = [(sq, p) for sq, p in self.piece_map().items() if p.piece_type != KING]
        if any(p.piece_type in (PAWN, ROOK, QUEEN) for _, p in others):
            return False
        if len(others) <= 1:
            return True
        if all(p.piece_type == BISHOP for _, p in others):
            colors = {(square_file(sq) + square_rank(sq)) % 2 for sq, _ in others}
            return len(colors) == 1
        return False

    def clean_castling_rights(self) -> int:
        """The castling rights that fit the pieces: king on its start square, rook in its corner."""
        rights = 0
        for (color, side), rook_sq in CASTLE_ROOK_SQUARE.items():
            king_sq = 4 if color == WHITE else 60
            if self.castling_rights & BB_SQUARES[rook_sq] and \
                    self._squares[king_sq] == Piece(KING, color) and \
                    self._squares[rook_sq] == Piece(ROOK, color):
                rights |= BB_SQUARES[rook_sq]
        return rights

    def status(self) -> int:
        """Flags describing why the position is illegal; ``STATUS_VALID`` (0) if it is fine."""
        errors = 0
        pieces = self.piece_map()
        if not pieces:
            errors |= STATUS_EMPTY
        kings = {WHITE: 0, BLACK: 0}
        counts = {WHITE: 0, BLACK: 0}
        pawns = {WHITE: 0, BLACK: 0}
        for sq, p in pieces.items():
            counts[p.color] += 1
            if p.piece_type == KING:
                kings[p.color] += 1
            elif p.piece_type == PAWN:
                pawns[p.color] += 1
                if square_rank(sq) in (0, 7):
                    errors |= STATUS_PAWNS_ON_BACKRANK
        if kings[WHITE] == 0:
            errors |= STATUS_NO_WHITE_KING
        if kings[BLACK] == 0:
            errors |= STATUS_NO_BLACK_KING
        if kings[WHITE] > 1 or kings[BLACK] > 1:
            errors |= STATUS_TOO_MANY_KINGS
        if pawns[WHITE] > 8:
            errors |= STATUS_TOO_MANY_WHITE_PAWNS
        if pawns[BLACK] > 8:
            errors |= STATUS_TOO_MANY_BLACK_PAWNS
        if counts[WHITE] > 16:
            errors |= STATUS_TOO_MANY_WHITE_PIECES
        if counts[BLACK] > 16:
            errors |= STATUS_TOO_MANY_BLACK_PIECES
        if self.castling_rights != self.clean_castling_rights():
            errors |= STATUS_BAD_CASTLING_RIGHTS
        if self.ep_square is not None and not self._plausible_ep():
            errors |= STATUS_INVALID_EP_SQUARE
        # The side that just moved may not stand in check (with any of its kings, on
        # boards that wrongly have several).
        if any(self.is_attacked_by(self.turn, sq) for sq in self.pieces(KING, not self.turn)):
            errors |= STATUS_OPPOSITE_CHECK
        if kings[self.turn] == 1:
            checkers = list(self.checkers())
            if len(checkers) > 2:
                errors |= STATUS_TOO_MANY_CHECKERS
            elif len(checkers) == 2 and _collinear(self.king(self.turn), *checkers):
                # One move can't give check twice along the same line through the king.
                errors |= STATUS_IMPOSSIBLE_CHECK
        return errors

    def _plausible_ep(self) -> bool:
        """The en passant square sits behind a pawn that just moved two squares."""
        ep = self.ep_square
        rank = 5 if self.turn == WHITE else 2
        if square_rank(ep) != rank or self._squares[ep] is not None:
            return False
        pawn_sq = ep - 8 if self.turn == WHITE else ep + 8
        origin = ep + 8 if self.turn == WHITE else ep - 8
        return self._squares[pawn_sq] == Piece(PAWN, not self.turn) and self._squares[origin] is None

    def is_valid(self) -> bool:
        return self.status() == STATUS_VALID
