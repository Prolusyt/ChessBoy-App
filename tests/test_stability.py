import chessboy.chesscore as chess

from chessboy.recognizer import plausible_material
from chessboy.stability import CONFIRM_S, HOLD_S, PositionFilter, follows_by_move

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
