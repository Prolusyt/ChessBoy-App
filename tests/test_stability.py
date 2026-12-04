import chessboy.chesscore as chess

from chessboy.recognizer import plausible_material
from chessboy.stability import (CONFIRM_S, HOLD_S, PositionFilter, follows_by_move, next_fen,
                                turns_after)

START = chess.STARTING_FEN
AFTER_E4 = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1"
AFTER_E4_E5 = "rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2"
NO_QUEEN = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNB1KBNR b KQkq - 0 1"  # d1 queen vanished


def test_follows_by_move():
    assert follows_by_move(START, AFTER_E4)
    assert follows_by_move(START, AFTER_E4_E5)          # a scan missed one move
    assert not follows_by_move(AFTER_E4, NO_QUEEN)      # pieces don't just disappear
    # the side to move of the old reading may have been guessed wrong
    assert follows_by_move(AFTER_E4.replace(" b ", " w "), AFTER_E4_E5)
    # the same pieces with the other side to move is no move
    assert not follows_by_move(AFTER_E4, AFTER_E4.replace(" b ", " w "))


def test_moves_show_at_once():
    f = PositionFilter()
    assert f.update(START, True, False, 0.0)[0] == START
    assert f.update(AFTER_E4, True, False, 0.3)[0] == AFTER_E4
    assert f.update(AFTER_E4_E5, True, False, 0.6)[0] == AFTER_E4_E5


def test_glitch_is_ignored_and_real_change_shown_later():
    f = PositionFilter()
    f.update(AFTER_E4, True, False, 0.0)
    assert f.update(NO_QUEEN, True, False, 0.3)[0] == AFTER_E4    # one odd frame
    assert f.update(AFTER_E4, True, False, 0.6)[0] == AFTER_E4
    # A jump to another position (e.g. clicking through a study) shows once it is stable.
    assert f.update(NO_QUEEN, True, False, 1.0)[0] == AFTER_E4
    assert f.update(NO_QUEEN, True, False, 1.0 + CONFIRM_S / 2)[0] == AFTER_E4
    assert f.update(NO_QUEEN, True, False, 1.0 + CONFIRM_S + 0.01)[0] == NO_QUEEN


def test_side_to_move_flicker_needs_confirmation():
    f = PositionFilter()
    f.update(AFTER_E4, True, False, 0.0)
    flipped = AFTER_E4.replace(" b ", " w ")
    assert f.update(flipped, False, False, 0.3)[0] == AFTER_E4
    assert f.update(AFTER_E4, True, False, 0.6)[0] == AFTER_E4


def test_unreadable_board_keeps_its_position_for_a_while():
    f = PositionFilter()
    f.update(AFTER_E4, True, False, 0.0)
    assert f.update(None, False, False, 0.3) == (AFTER_E4, True, False)
    assert f.update(None, False, False, 0.3 + HOLD_S - 0.01)[0] == AFTER_E4
    assert f.update(None, False, False, 0.3 + HOLD_S)[0] is None
    assert f.update(START, True, False, 5.0)[0] == START


def test_plausible_material():
    assert plausible_material(chess.Board())
    assert plausible_material(chess.Board("4k3/8/8/8/8/8/8/QQQQKQQQ w - - 0 1"))  # 7 promoted queens
    # what arrows read as pieces used to produce: more knights than pawns could promote to
    assert not plausible_material(chess.Board(
        "r1b2nk1/pp2nNpp/2p1nn2/4NN2/4Nn2/5N2/PPPnNrPP/2KR1B1R w - - 0 1"))
    assert not plausible_material(chess.Board("rnbqkbnr/pppppppp/8/8/8/5B2/PPPPPPPP/RNBQKBNR w - - 0 1"))


def test_the_position_thought_ahead_is_the_one_that_will_be_shown():
    """Through a game with both castlings, a promotion and captured rooks."""
    moves = ("e2e4 e7e5 g1f3 b8c6 f1c4 f8c5 e1g1 d7d6 d2d4 c8g4 d4c5 d8f6 c5d6 e8c8 d6c7 g4f3 "
             "c7d8q c6d8 g2f3 f6f3 d1f3 g8f6").split()
    board = chess.Board()
    filt = PositionFilter()
    shown, _, _ = filt.update(board.fen(), False, False, 0.0)
    for i, move in enumerate(moves, 1):
        expected = next_fen(shown, move)
        board.push(chess.Move.from_uci(move))
        read = chess.Board(None)                 # what a screenshot tells: only the pieces
        for square in chess.SQUARES:
            if board.piece_at(square):
                read.set_piece_at(square, board.piece_at(square))
        shown, _, _ = filt.update(read.fen(), False, False, float(i))
        assert shown == expected, move
    assert next_fen(shown, "a1a8") is None


def read(board):
    """What a screenshot tells about ``board``: only the pieces."""
    seen = chess.Board(None)
    for square in chess.SQUARES:
        if board.piece_at(square):
            seen.set_piece_at(square, board.piece_at(square))
    return seen.fen()


def follow(moves, skip=(), start=START):
    """Every position shown while ``moves`` are played; ``skip``: moves no scan was in time for."""
    board, filt, shown = chess.Board(start), PositionFilter(), []
    filt.update(board.fen(), True, False, 0.0)
    for i, move in enumerate(moves.split(), 1):
        board.push(chess.Move.from_uci(move))
        if i not in skip:
            shown.append(filt.update(read(board), False, False, i * 0.3)[0])
    return shown


def test_en_passant_is_possible_right_after_the_pawn_went_two_squares():
    *_, before, two_squares, captured = follow("e2e4 a7a6 e4e5 d7d5 e5d6")
    assert before.split()[3] == "-"
    assert two_squares.split()[1:4] == ["w", "KQkq", "d6"]
    assert chess.Move.from_uci("e5d6") in chess.Board(two_squares).legal_moves
    assert next_fen(two_squares, "e5d6") == captured        # shown at once, like any move
    assert captured.split()[:2] == ["rnbqkbnr/1pp1pppp/p2P4/8/8/8/PPPP1PPP/RNBQKBNR", "b"]
    black = follow("a2a3 d7d5 a3a4 d5d4 e2e4 d4e3")
    assert black[-2].split()[3] == "e3"
    assert next_fen(black[-2], "d4e3") == black[-1]
    assert black[-1].split()[0] == "rnbqkbnr/ppp1pppp/8/8/P7/4p3/1PPP1PPP/RNBQKBNR"


def test_en_passant_is_gone_one_move_later():
    shown = follow("e2e4 a7a6 e4e5 d7d5 h2h3 h7h6")
    assert [f.split()[3] for f in shown[-3:]] == ["d6", "-", "-"]


def test_en_passant_is_kept_while_the_position_stays():
    f = PositionFilter()
    board = chess.Board()
    f.update(START, True, False, 0.0)
    for i, move in enumerate("e2e4 a7a6 e4e5 d7d5".split(), 1):
        board.push(chess.Move.from_uci(move))
        f.update(read(board), False, False, i * 0.3)
    for now in (2.0, 3.0, 4.0):
        assert f.update(read(board), False, False, now)[0].split()[3] == "d6"
    assert f.update(None, False, False, 4.5)[0].split()[3] == "d6"


def test_en_passant_when_a_move_was_missed():
    assert follow("e2e4 a7a6 e4e5 d7d5", skip={3})[-1].split()[3] == "d6"      # e4e5 and d7d5 in one
    captured = follow("e2e4 a7a6 e4e5 d7d5 e5d6", skip={4})[-1]                 # d7d5 and e5d6 in one
    assert captured.split()[:2] == ["rnbqkbnr/1pp1pppp/p2P4/8/8/8/PPPP1PPP/RNBQKBNR", "b"]


def test_a_single_step_allows_no_en_passant():
    assert follow("e2e4 d7d6 e4e5 a7a6 a2a3 d6d5")[-1].split()[3] == "-"
    # nor does a capture that would leave the king in check
    pinned = follow("c7c5", start="4k3/2p5/8/KP5r/8/8/8/8 b - - 0 1")[-1]
    assert pinned.split()[3] == "-"


def test_the_shown_position_with_en_passant_does_not_confuse_whose_turn_it_is():
    fen = "rnbqkbnr/1pp1pppp/p7/3pP3/8/8/PPPP1PPP/RNBQKBNR w KQkq d6 0 1"
    after = "rnbqkbnr/1pp1ppp1/p6p/3pP3/8/8/PPPP1PPP/RNBQKBNR w KQkq - 0 1"
    assert turns_after(fen, after) == {chess.WHITE}          # Black moved: the shown turn was wrong
