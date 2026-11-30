"""Learn mode: explain in plain words why a move is good and what the opponent threatens.

Stockfish only says *which* move is best. The reasons given here come from
simple chess rules (captures, forks, loose pieces, checks, threats stopped,
development) applied to the engine's move, and the threat is the engine's
best move for the opponent if it were their turn again (a "null move").
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from . import chesscore as chess

VALUE = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 100}
NAME = {chess.PAWN: "pawn", chess.KNIGHT: "knight", chess.BISHOP: "bishop", chess.ROOK: "rook",
        chess.QUEEN: "queen", chess.KING: "king"}
COLOR_NAME = {chess.WHITE: "White", chess.BLACK: "Black"}
THREAT_MIN_CP = 150     # a threat must cost at least this much to be worth mentioning
MAX_REASONS = 4


@dataclass(frozen=True)
class LineMove:
    uci: str
    san: str            # with move number, e.g. "12. Nf3" or "12... Nc6"


@dataclass(frozen=True)
class Explanation:
    mover: bool                     # colour that plays the explained move
    move_uci: str
    move_san: str
    reasons: tuple[str, ...]
    threat_uci: str | None          # the other side's threat (its best move if it could move)
    threat_text: str | None
    line: tuple[LineMove, ...]      # engine line starting with the explained move
    loose: tuple[tuple[int, bool], ...]   # (square, colour) of pieces that can be won


def threat_fen(fen: str) -> str | None:
    """The position with the other side to move: its best move there is its threat.

    None when that is illegal (the side to move is in check).
    """
    board = chess.Board(fen)
    if board.is_check():
        return None
    board.push(chess.Move.null())
    board.ep_square = None
    return board.fen() if board.is_valid() else None


def _piece(board: chess.Board, square: int) -> str:
    piece = board.piece_at(square)
    return f"{NAME[piece.piece_type]} on {chess.square_name(square)}" if piece else chess.square_name(square)


def is_loose(board: chess.Board, square: int) -> bool:
    """True if the piece on ``square`` can be won: attacked and undefended, or attacked
    by something cheaper. Kings never count."""
    piece = board.piece_at(square)
    if piece is None or piece.piece_type == chess.KING:
        return False
    attackers = board.attackers(not piece.color, square)
    if not attackers:
        return False
    if not board.attackers(piece.color, square):
        return True
    cheapest = min(VALUE[board.piece_type_at(a)] for a in attackers)
    return cheapest < VALUE[piece.piece_type]


def loose_pieces(board: chess.Board) -> tuple[tuple[int, bool], ...]:
    return tuple((sq, board.color_at(sq)) for sq in chess.SQUARES if is_loose(board, sq))


def _targets(board: chess.Board, square: int, enemy: bool) -> set[int]:
    return {sq for sq in board.attacks(square) if board.color_at(sq) == enemy}


def _worth_attacking(board: chess.Board, target: int, attacker_value: int) -> bool:
    piece = board.piece_at(target)
    if piece is None:
        return False
    return piece.piece_type == chess.KING or VALUE[piece.piece_type] > attacker_value \
        or not board.attackers(piece.color, target)


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def move_reasons(board: chess.Board, move: chess.Move, mate_in: int | None = None,
                 threat: chess.Move | None = None) -> list[str]:
    """Plain-language reasons why ``move`` is good for the side to move in ``board``."""
    us, them = board.turn, not board.turn
    mover = board.piece_at(move.from_square)
    if mover is None:
        return []
    after = board.copy(stack=False)
    after.push(move)
    if after.is_checkmate():
        return ["Checkmate!"]
    reasons: list[str] = []
    if mate_in:
        reasons.append(f"Forces mate in {mate_in}.")

    mover_value = VALUE[mover.piece_type]
    if move.promotion:
        reasons.append(f"Promotes the pawn to a {NAME[move.promotion]}.")
    if board.is_castling(move):
        reasons.append("Castles: the king gets safe and the rook comes into play.")

    if board.is_capture(move):
        if board.is_en_passant(move):
            taken, taken_value = "pawn en passant", 1
        else:
            victim = board.piece_at(move.to_square)
            taken, taken_value = _piece(board, move.to_square), VALUE[victim.piece_type]
        defended = bool(after.attackers(them, move.to_square))
        if not defended:
            reasons.append(f"Takes the {taken} for free.")
        elif taken_value > mover_value:
            reasons.append(f"Wins material: the {NAME[mover.piece_type]} takes the {taken}.")
        elif taken_value == mover_value:
            reasons.append(f"Trades on {chess.square_name(move.to_square)}.")
        else:
            reasons.append(f"Takes the {taken}; the line below shows why giving up the "
                           f"{NAME[mover.piece_type]} works.")

    # New attacks by the piece that moved (forks, attacks on loose pieces).
    moved = move.to_square
    piece_after = after.piece_at(moved)
    new = _targets(after, moved, them) - (_targets(board, move.from_square, them)
                                         if mover.piece_type == piece_after.piece_type else set())
    worth = sorted((t for t in new if _worth_attacking(after, t, VALUE[piece_after.piece_type])),
                   key=lambda t: -VALUE[after.piece_type_at(t)])
    names = [("king" if after.piece_type_at(t) == chess.KING else _piece(after, t)) for t in worth]
    if len(worth) >= 2:
        reasons.append(f"Forks the {_join(names[:3])}.")
    elif after.is_check():
        reasons.append("Gives check.")
    elif worth:
        loose = not after.attackers(them, worth[0])
        reasons.append(f"Attacks the {names[0]}" + (", which is undefended." if loose else "."))

    # Discovered attacks: our other pieces that now see something new.
    for sq in after.pieces(chess.BISHOP, us) | after.pieces(chess.ROOK, us) | after.pieces(chess.QUEEN, us):
        if sq == moved:
            continue
        fresh = _targets(after, sq, them) - _targets(board, sq, them)
        good = [t for t in fresh if _worth_attacking(after, t, VALUE[after.piece_type_at(sq)])]
        if good:
            t = max(good, key=lambda x: VALUE[after.piece_type_at(x)])
            what = "check" if after.piece_type_at(t) == chess.KING else f"an attack on the {_piece(after, t)}"
            reasons.append(f"Uncovers {what} by the {NAME[after.piece_type_at(sq)]}.")
            break

    if is_loose(board, move.from_square) and not is_loose(after, moved):
        reasons.append(f"Gets the attacked {NAME[mover.piece_type]} to safety.")
    saved = [sq for sq in chess.SQUARES if sq != move.from_square and board.color_at(sq) == us
             and is_loose(board, sq) and not is_loose(after, sq) and after.piece_at(sq)]
    if saved:
        reasons.append(f"Protects the {_piece(after, saved[0])}.")

    if threat is not None and _stops(after, threat):
        reasons.append(f"Stops the threat {board.san(threat) if board.is_legal(threat) else _san_null(board, threat)}.")

    if is_loose(after, moved) and not board.is_capture(move) and not after.is_check():
        reasons.append(f"The {NAME[mover.piece_type]} can be taken on {chess.square_name(moved)}, "
                       "but the line below shows why that doesn't work for the opponent.")

    if not reasons or (len(reasons) == 1 and mate_in):
        if board.fullmove_number <= 12 and mover.piece_type in (chess.KNIGHT, chess.BISHOP) \
                and chess.square_rank(move.from_square) in (0, 7):
            reasons.append(f"Develops the {NAME[mover.piece_type]} towards the centre.")
        elif mover.piece_type == chess.PAWN and moved in (chess.D4, chess.E4, chess.D5, chess.E5):
            reasons.append("Takes space in the centre.")
        elif not mate_in:
            reasons.append("A quiet move that improves the position; step through the line "
                           "below to see the idea.")
    return reasons[:MAX_REASONS]


def _san_null(board: chess.Board, move: chess.Move) -> str:
    nb = board.copy(stack=False)
    nb.push(chess.Move.null())
    return nb.san(move) if nb.is_legal(move) else move.uci()


def _stops(after: chess.Board, threat: chess.Move) -> bool:
    """True if the threat no longer works in ``after`` (the opponent is to move there)."""
    if not after.is_legal(threat):
        return True
    test = after.copy(stack=False)
    test.push(threat)
    if test.is_checkmate():
        return False
    if after.is_capture(threat) and not after.is_en_passant(threat):
        victim = after.piece_at(threat.to_square)
        return not is_loose(after, threat.to_square) and \
            VALUE[victim.piece_type] <= VALUE[after.piece_type_at(threat.from_square)]
    return False


def _numbered(board: chess.Board, moves: list[chess.Move]) -> tuple[LineMove, ...]:
    out = []
    b = board.copy(stack=False)
    for i, move in enumerate(moves):
        if not b.is_legal(move):
            break
        num = f"{b.fullmove_number}." if b.turn == chess.WHITE else f"{b.fullmove_number}..."
        out.append(LineMove(move.uci(), f"{num} {b.san(move)}" if i == 0 or b.turn == chess.WHITE
                            else b.san(move)))
        b.push(move)
    return tuple(out)


def _mate_for(mate: int | None, side: bool) -> int | None:
    if mate is None:
        return None
    if (mate > 0) == (side == chess.WHITE):
        return abs(mate)
    return None


def _cp_for(cp: int | None, mate: int | None, side: bool) -> int:
    """Score from ``side``'s point of view, with mates as big numbers."""
    if mate is not None:
        value = 100000 - abs(mate) if mate > 0 else -100000 + abs(mate)
    else:
        value = cp or 0
    return value if side == chess.WHITE else -value


@lru_cache(maxsize=128)
def explain(fen: str, move_uci: str, pv: tuple[str, ...] = (), cp: int | None = None,
            mate: int | None = None, threat_uci: str | None = None,
            threat_cp: int | None = None, threat_mate: int | None = None) -> Explanation | None:
    """Explain ``move_uci`` in ``fen``.

    ``cp``/``mate`` are the engine score of ``fen`` (White's point of view);
    ``threat_*`` describe the opponent's best move in :func:`threat_fen` and its score.
    """
    board = chess.Board(fen)
    try:
        move = chess.Move.from_uci(move_uci)
    except ValueError:
        return None
    if not board.is_legal(move):
        return None
    us, them = board.turn, not board.turn

    threat_move = None
    threat_text = None
    if threat_uci:
        null = chess.Board(threat_fen(fen)) if threat_fen(fen) else None
        try:
            tm = chess.Move.from_uci(threat_uci)
        except ValueError:
            tm = None
        if null is not None and tm is not None and null.is_legal(tm):
            now = _cp_for(cp, mate, us)
            if_they_moved = _cp_for(threat_cp, threat_mate, us)
            if now - if_they_moved >= THREAT_MIN_CP:
                threat_move = tm
                threat_text = describe_threat(null, tm, _mate_for(threat_mate, them))
            else:
                threat_text = f"{COLOR_NAME[them]} has no direct threat right now."

    line_moves = [move]
    if pv and pv[0] == move_uci:
        line_moves += [chess.Move.from_uci(u) for u in pv[1:]]
    return Explanation(
        mover=us, move_uci=move_uci, move_san=board.san(move),
        reasons=tuple(move_reasons(board, move, _mate_for(mate, us), threat_move)),
        threat_uci=threat_move.uci() if threat_move else None, threat_text=threat_text,
        line=_numbered(board, line_moves), loose=loose_pieces(board))


def describe_threat(null: chess.Board, move: chess.Move, mate_in: int | None) -> str:
    """What the side to move in ``null`` (the opponent) threatens with ``move``."""
    who = COLOR_NAME[null.turn]
    san = null.san(move)
    test = null.copy(stack=False)
    test.push(move)
    if test.is_checkmate():
        return f"{who} threatens {san}, checkmate!"
    if mate_in:
        return f"{who} threatens mate in {mate_in}, starting with {san}."
    why = move_reasons(null, move)
    if why and not why[0].startswith("A quiet move"):
        first = why[0][0].lower() + why[0][1:]
        return f"{who} threatens {san}: {first}"
    return f"{who} threatens {san}."
