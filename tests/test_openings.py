"""The names of openings, and when a game leaves the known lines."""
import chessboy.chesscore as chess
from chessboy.openings import OpeningTracker, lookup


def fens(moves):
    board = chess.Board()
    out = [board.fen()]
    for move in moves.split():
        board.push(chess.Move.from_uci(move))
        out.append(board.fen())
    return out


def test_openings_are_found_by_position():
    assert lookup(chess.STARTING_FEN) is None
    italian = lookup(fens("e2e4 e7e5 g1f3 b8c6 f1c4")[-1])
    assert (italian.eco, italian.name, italian.in_book) == ("C50", "Italian Game", True)
    assert lookup(fens("e2e4 b8c6 f1c4 e7e5 g1f3")[-1]) == italian      # another order of moves
    assert lookup(fens("e2e4 c7c5")[-1]).name == "Sicilian Defense"


def test_a_position_without_a_name_belongs_to_the_opening_it_comes_from():
    for fen in fens("e2e4 e7e5 g1f3 b8c6 f1c4 f8c5 c2c3 g8f6 d2d4 e5d4 c3d4")[5:]:
        assert lookup(fen).name.startswith("Italian Game")


def test_leaving_the_known_lines_is_reported_with_the_move():
    tracker = OpeningTracker()
    game = [tracker.update(f, 1) for f in fens("e2e4 e7e5 g1f3 b8c6 f1c4 h7h5 a2a4")]
    assert game[0] is None and game[5].status() == "Known theory"
    assert game[6].name == "Italian Game" and not game[6].in_book
    assert game[6].status() == game[7].status() == "Out of theory since Black's h5"


def test_a_missed_move_still_keeps_the_name():
    tracker = OpeningTracker()
    line = fens("e2e4 e7e5 g1f3 b8c6 f1c4 h7h5 a2a4")
    tracker.update(line[5], 1)
    assert tracker.update(line[7], 1).status() == "Out of theory"


def test_stepping_back_and_starting_again():
    tracker = OpeningTracker()
    line = fens("e2e4 e7e5 g1f3 b8c6 f1c4 h7h5 a2a4")
    for fen in line:
        tracker.update(fen, 1)
    assert tracker.update(line[6], 2).status() == "Out of theory since Black's h5"   # one move back
    assert tracker.update(line[3], 3).in_book
    assert tracker.update("6k1/5ppp/8/8/8/8/5PPP/6K1 w - - 0 1", 4) is None          # something else
    assert tracker.update("6k1/5ppp/8/8/8/5P2/6PP/6K1 b - - 0 1", 4) is None
