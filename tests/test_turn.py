"""Side to move and orientation must stay right over a game, whatever single frames show."""
import chessboy.chesscore as chess

from chessboy.stability import CONFIRM_S, PositionFilter, turns_after

START = chess.STARTING_FEN
AFTER_E4 = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1"
AFTER_E4_E5 = "rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2"
AFTER_E4_E5_NF3 = "rnbqkbnr/pppp1ppp/8/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R b KQkq - 1 2"


def turn(fen):
    return fen.split()[1]


def other(fen):
    parts = fen.split()
    parts[1] = "w" if parts[1] == "b" else "b"
    return " ".join(parts)


def rotated(fen):
    """What the reader produces when it gets the board's orientation wrong."""
    b = chess.Board(fen)
    b = b.transform(chess.flip_vertical).transform(chess.flip_horizontal)
    return b.fen()


def test_turns_after_a_move():
    assert turns_after(START, AFTER_E4) == {chess.BLACK}
    assert turns_after(START, AFTER_E4_E5, trust_turn=True) == {chess.WHITE}   # two plies
    # with an untrusted turn, "e4 e5" and "e5 e4" can't be told apart
    assert turns_after(START, AFTER_E4_E5) == {chess.WHITE, chess.BLACK}


def test_the_starting_position_is_always_white_to_move():
    f = PositionFilter()
    fen, known, _ = f.update(other(START), False, False, 0.0)
    assert fen == START and known
    fen, known, _ = f.update(other(AFTER_E4_E5), False, False, 0.3)   # a scan missed e4
    assert turn(fen) == "w" and known
    assert turns_after(other(AFTER_E4), AFTER_E4_E5) == {chess.WHITE}  # old turn was a wrong guess
    assert turns_after(AFTER_E4, other(AFTER_E4)) == set()            # same pieces: no move


def test_a_move_decides_whose_turn_it_is_even_when_the_page_shows_no_highlight():
    f = PositionFilter()
    f.update(START, False, False, 0.0)
    # the reader guessed "white to move" for every frame (no highlight on the page)
    fen, known, _ = f.update(other(AFTER_E4), False, False, 0.3)
    assert turn(fen) == "b" and known
    fen, known, _ = f.update(other(AFTER_E4_E5), False, False, 0.6)
    assert turn(fen) == "w" and known
    fen, known, _ = f.update(other(AFTER_E4_E5_NF3), False, False, 0.9)
    assert turn(fen) == "b" and known


def test_selecting_a_piece_does_not_flip_the_turn():
    f = PositionFilter()
    f.update(START, False, False, 0.0)
    f.update(AFTER_E4, False, False, 0.3)
    # Black clicks a piece: its square lights up too, and the frame reads "white to move".
    for t in (0.6, 1.0, 1.5, 2.5, 4.0):
        fen, known, _ = f.update(other(AFTER_E4), True, False, t)
        assert fen == AFTER_E4 and known


def test_a_wrong_highlight_reading_is_corrected_by_the_next_move():
    f = PositionFilter()
    f.update(other(AFTER_E4), True, False, 0.0)   # first sight: highlight read wrongly
    fen, _, _ = f.update(other(AFTER_E4_E5), True, False, 0.3)
    assert turn(fen) == "w"


def test_turn_guess_is_upgraded_by_a_highlight():
    f = PositionFilter()
    f.update(other(AFTER_E4), False, False, 0.0)   # guessed white
    fen, known, _ = f.update(AFTER_E4, True, False, 0.3)
    assert fen == AFTER_E4 and known


def test_one_frame_with_the_wrong_orientation_changes_nothing():
    f = PositionFilter()
    f.update(START, False, False, 0.0)
    f.update(AFTER_E4, False, False, 0.3)
    fen, _, flipped = f.update(rotated(AFTER_E4), False, True, 0.6)
    assert fen == AFTER_E4 and flipped is False
    # even a move read with the wrong orientation is understood
    fen, _, flipped = f.update(rotated(AFTER_E4_E5), False, True, 0.9)
    assert fen == AFTER_E4_E5 and flipped is False


def castling(fen):
    return fen.split()[2]


def play(f, fen, *sans, t=0.0):
    """Feed the positions after each move, the way a scan reads them (castling from the pieces)."""
    board = chess.Board(fen)
    for san in sans:
        board.push(next(m for m in board.legal_moves if board.san(m) == san))
        reading = board.copy(stack=False)
        reading.castling_rights = chess.BB_CORNERS
        reading.castling_rights = reading.clean_castling_rights()
        t += 0.3
        fen_shown, _, _ = f.update(reading.fen(), False, False, t)
    return fen_shown, board


def test_a_king_that_walked_back_can_not_castle():
    f = PositionFilter()
    open_files = "r3k2r/pppqbppp/2n2n2/3pp3/3PP3/2N2N2/PPPQBPPP/R3K2R w KQkq - 0 1"
    f.update(open_files, True, False, 0.0)
    fen, board = play(f, open_files, "Kf1", "Kf8", "Ke1", "Ke8")
    assert castling(fen) == "-"
    engine = chess.Board(fen)
    assert not any(engine.is_castling(m) for m in engine.legal_moves)


def test_a_rook_that_moved_ends_only_its_own_side():
    f = PositionFilter()
    open_files = "r3k2r/pppqbppp/2n2n2/3pp3/3PP3/2N2N2/PPPQBPPP/R3K2R w KQkq - 0 1"
    f.update(open_files, True, False, 0.0)
    fen, _ = play(f, open_files, "Rg1", "Rb8", "Rh1", "Ra8")
    assert castling(fen) == "Qk"


def test_castling_comes_back_with_a_new_game():
    f = PositionFilter()
    f.update(START, False, False, 0.0)
    play(f, START, "e4", "e5", "Ke2", "Ke7", "Ke1", "Ke8")
    assert castling(f.fen) == "-"
    f.update(START, False, False, 10.0)
    fen, _, _ = f.update(START, False, False, 10.0 + CONFIRM_S + 0.01)
    assert castling(fen) == "KQkq"


def test_a_real_new_position_still_shows_after_confirmation():
    f = PositionFilter()
    f.update(START, False, False, 0.0)
    other_game = "4k3/8/8/8/8/8/4P3/4K3 w - - 0 1"
    assert f.update(other_game, True, True, 0.3)[0] == START
    fen, _, flipped = f.update(other_game, True, True, 0.3 + CONFIRM_S + 0.01)
    assert fen == other_game and flipped is True
