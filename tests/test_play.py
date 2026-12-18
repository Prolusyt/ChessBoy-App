"""The play board: a game from any position, taken from the screen or not, with an engine or without."""

import os
import sys
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import chessboy.app as appmod  # noqa: E402
import chessboy.chesscore as chess  # noqa: E402
from chessboy.app import PLAY_ID  # noqa: E402
from chessboy.engine import Evaluation  # noqa: E402
from chessboy.play import Game, as_on_screen, with_piece, with_turn  # noqa: E402
from chessboy.play_window import NOBODY, PlayWindow  # noqa: E402
from chessboy.scanner import FoundBoard  # noqa: E402
from test_learn_mode import AFTER_E4, AFTER_E4_A5, START, app  # noqa: E402, F401 - app is a fixture

STOCKFISH = os.environ.get("STOCKFISH")
KINGS = "4k3/8/8/8/8/8/8/4K2R w K - 0 1"
MIDDLE = "r1bqkb1r/pppp1ppp/2n2n2/4p3/2B1P3/5N2/PPPP1PPP/RNBQK2R w KQkq - 0 1"


def sq(name):
    return chess.parse_square(name)


def play(game, *moves):
    for uci in moves:
        assert game.play(chess.Move.from_uci(uci)), uci


# -- the game -----------------------------------------------------------------------------
def test_moves_are_written_and_taken_back():
    game = Game(AFTER_E4)
    play(game, "e7e5", "g1f3")
    assert game.text() == "1… e5 2. Nf3"
    game.take_back()
    assert game.text() == "1… e5" and game.board.turn == chess.WHITE and game.moved_by_hand()
    game.take_back()
    game.take_back()                                        # nothing left: no harm
    assert game.board.fen() == AFTER_E4 and not game.moved_by_hand()
    assert not game.play(chess.Move.from_uci("e2e4"))       # not a legal move here


def test_how_a_game_ends():
    game = Game()
    play(game, "f2f3", "e7e5", "g2g4", "d8h4")
    assert game.over() == "Checkmate: Black wins" and not game.play(chess.Move.from_uci("a2a3"))
    game.take_back()
    assert game.over() is None                              # and it goes on from there
    assert Game("7k/5Q2/6K1/8/8/8/8/8 b - - 0 1").over() == "Draw: stalemate"
    assert Game("7k/8/6K1/8/8/8/8/6B1 w - - 0 1").over() == "Draw: neither side can mate"
    game = Game("7k/8/8/8/8/8/8/K6R w - - 99 80")
    play(game, "h1h2")
    assert game.over().startswith("Draw: 50 moves")


def test_the_third_time_is_a_draw_unless_it_is_taken_back():
    game = Game(KINGS)
    back_and_forth = ("h1h2", "e8d8", "h2h1", "d8e8")
    play(game, *back_and_forth, *back_and_forth)
    assert game.over() is None                              # could still castle the first time
    play(game, "h1h2")
    assert game.over() == "Draw: the same position for the third time"
    game.take_back()
    assert game.over() is None


def test_a_position_that_is_not_possible_says_why():
    assert "one king" in Game("8/8/8/8/8/8/8/K7 w - - 0 1").problem()
    assert Game("4k3/8/8/8/8/8/4R3/4K3 w - - 0 1").problem() == "White can't be to move: Black's king is in check."
    assert "pawn" in Game("P3k3/8/8/8/8/8/8/4K3 w - - 0 1").problem()
    assert Game(START).problem() is None


def test_changed_pieces_and_turn():
    assert with_turn("4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 1", chess.BLACK) == "4k3/8/8/3pP3/8/8/8/4K3 b - - 0 1"
    without = with_piece(KINGS, sq("h1"), None)
    assert without == "4k3/8/8/8/8/8/8/4K3 w - - 0 1"
    assert with_piece(without, sq("h1"), chess.Piece(chess.ROOK, chess.WHITE)) == KINGS   # castling is back
    moved = "4k3/pppppppp/8/8/8/8/PPPPPPPP/R3K2R w k - 0 1"  # White's king had moved before
    assert with_piece(moved.replace(" k ", " - "), sq("a2"), None).split()[2] == "-"
    assert with_piece(moved, sq("a1"), chess.Piece(chess.ROOK, chess.WHITE)).split()[2] == "Q"
    assert as_on_screen("4k3/8/8/8/8/8/8/4K2R w K - 12 34") == KINGS


# -- the window ---------------------------------------------------------------------------
@pytest.fixture
def window():
    QApplication.instance() or QApplication([])
    w = PlayWindow()
    w.set_opponents([(0, "Engine")], NOBODY)
    w.show()
    yield w
    w.close()


def drag(w, start, end):
    b = w.board
    QTest.mousePress(b, Qt.LeftButton, Qt.NoModifier, b.center_of(sq(start)))
    QTest.mouseMove(b, b.center_of(sq(end)))
    QTest.mouseRelease(b, Qt.LeftButton, Qt.NoModifier, b.center_of(sq(end)))


def click(w, *squares):
    for name in squares:
        QTest.mouseClick(w.board, Qt.LeftButton, Qt.NoModifier, w.board.center_of(sq(name)))


def test_pieces_are_dragged_or_clicked(window):
    drag(window, "e2", "e4")
    click(window, "e7", "e5")
    assert window.game.text() == "1. e4 e5"
    drag(window, "g1", "g3")                                # no such move: the knight stays, still picked up
    assert window.game.text() == "1. e4 e5" and window.board.selected == sq("g1")
    click(window, "g1")                                     # clicked again: put down
    assert window.board.selected is None
    click(window, "b1", "g1", "f3")                         # the other knight after all
    assert window.game.text() == "1. e4 e5 2. Nf3"
    click(window, "a2")                                     # it is Black's turn
    assert window.board.selected is None


def test_the_board_can_be_turned_around(window):
    window.switch_sides()
    assert window.board.center_of(sq("h8")).x() < window.board.width() / 8     # bottom left
    assert window.board.center_of(sq("h8")).y() > window.board.height() * 7 / 8
    drag(window, "e2", "e4")
    assert window.game.text() == "1. e4"


def test_a_pawn_becomes_what_is_picked(window):
    window.start("8/P6k/8/8/8/8/8/K7 w - - 0 1")
    click(window, "a7", "a8")
    assert window.game.text() == ""
    names = [a.text() for a in window.board._menu.actions()]
    assert sorted(names) == ["Bishop", "Knight", "Queen", "Rook"]
    window.board._menu.actions()[names.index("Knight")].trigger()
    assert window.game.text() == "1. a8=N"


def test_a_misread_piece_can_be_corrected(window):
    window.start("4k3/8/8/8/8/8/8/4K2B w - - 0 1")
    assert window.state.text() == "Draw: neither side can mate"
    window.board.offer_pieces(sq("h1"))
    next(a for a in window.board._menu.actions() if a.text() == "White rook").trigger()
    assert window.fen() == KINGS and window.state.text() == "White to move"
    window.board.offer_pieces(sq("e1"))
    next(a for a in window.board._menu.actions() if a.text() == "Empty square").trigger()
    assert window.fen() is None and "one king" in window.state.text()
    click(window, "h1")                                     # nobody can move, and nothing breaks
    assert window.board.selected is None


def test_the_menu_of_an_old_position_goes_away(window):
    window.start("8/P6k/8/8/8/8/8/K7 w - - 0 1")
    click(window, "a7", "a8")
    menu = window.board._menu
    window.start(START)
    assert not menu.isVisible()


def with_engine(w, flipped=False):
    w.flipped = flipped
    w.opponents.setCurrentIndex(0)
    w._pick_opponent(0)


def test_against_an_engine_only_your_own_pieces_move(window):
    with_engine(window)
    drag(window, "e2", "e4")
    assert window.engine_to_move() and "thinking" in window.state.text()
    drag(window, "e7", "e5")
    assert window.game.text() == "1. e4"
    window.engine_move(START, "e7e5")                       # an answer to another position
    window.engine_move(window.fen(), "e7e6")
    window.engine_move(window.fen(), "d2d4")                # it is not its turn any more
    assert window.game.text() == "1. e4 e6" and window.state.text() == "Your move (White)"


def test_taking_back_goes_to_your_last_move(window):
    with_engine(window, flipped=True)                       # the engine begins
    window.engine_move(window.fen(), "e2e4")
    assert not window.back_button.isEnabled()               # you have not moved yet
    drag(window, "e7", "e5")
    window.take_back()                                      # while it thinks
    assert window.game.text() == "1. e4" and not window.engine_to_move()
    drag(window, "c7", "c5")
    window.engine_move(window.fen(), "g1f3")
    window.take_back()
    assert window.game.text() == "1. e4"


def test_the_side_to_move_can_be_corrected_until_you_move(window):
    with_engine(window)
    window.start(with_turn(MIDDLE, chess.BLACK), False)     # read as Black's turn, so the engine moved
    window.engine_move(window.fen(), "f6e4")
    assert window.black_button.isChecked() and window.white_button.isEnabled()
    window.white_button.click()
    assert window.game.text() == "" and window.fen() == MIDDLE and not window.engine_to_move()
    drag(window, "d2", "d3")
    assert not window.white_button.isEnabled() and window.black_button.isChecked()


def test_correcting_a_piece_undoes_the_engines_first_move(window):
    with_engine(window)
    window.start(with_turn(MIDDLE, chess.BLACK), False)
    window.board.offer_pieces(sq("a2"))
    window.engine_move(window.fen(), "f6e4")
    assert window.board._menu.isVisible()                   # still about that square
    next(a for a in window.board._menu.actions() if a.text() == "White knight").trigger()
    assert window.game.text() == "" and window.game.board.piece_at(sq("f6")) and window.engine_to_move()
    assert window.game.board.piece_at(sq("a2")).symbol() == "N"
    window.engine_move(window.fen(), "f6e4")                # "that knight is a bishop"
    window._correct(sq("e4"), chess.Piece(chess.BISHOP, chess.BLACK))
    assert window.game.board.piece_at(sq("f6")).symbol() == "b"
    assert window.game.board.piece_at(sq("e4")).symbol() == "P" and not window.game.problem()


def test_without_an_opponent_its_moves_can_be_taken_back_too(window):
    with_engine(window, flipped=True)
    window.engine_move(window.fen(), "e2e4")
    window._pick_opponent(1)
    window.back_button.click()
    assert window.fen() == START


def test_the_wrong_side_to_move_is_refused(window):
    window.start("4k3/8/8/8/8/8/4R3/4K3 b - - 0 1")
    window.white_button.click()
    assert "in check" in window.note.text() and window.black_button.isChecked()
    assert window.state.text() == "Black to move"


def test_it_fits_on_a_small_screen(window):
    assert window.minimumSizeHint().height() < 700
    window.resize(560, 640)
    QApplication.processEvents()
    assert window.board.width() == window.board.height() and window.board.width() % 8 == 0
    assert window.board.x() >= 34                           # the bar's place


# -- in the app -----------------------------------------------------------------------------
class Service:
    """Stands in for the engine; ``all`` lists every one that was started."""
    all = []

    def __init__(self, path, on_result, **options):
        self.options, self.on_result = options, on_result
        self.wanted, self.closed, self.failed, self.forgot = [], False, False, 0
        Service.all.append(self)

    def set_wanted(self, fens):
        self.wanted = fens

    def set_ahead(self, fens):
        pass

    def gave_up(self, fen):
        return self.failed

    def forget(self):
        self.forgot += 1

    def close(self, wait=True):
        self.closed = True


@pytest.fixture
def desk(app, monkeypatch):  # noqa: F811
    """The app with its play board open and an engine running."""
    Service.all = []
    monkeypatch.setattr(appmod, "EvalService", Service)
    app._engine_label = ""
    app._launch("sf", "Stockfish 19", "stockfish")
    app._open_play()
    app.play.move(30, 30)
    QApplication.processEvents()
    yield app
    app.play.close()


def seen(a, *others, fen=START):
    """A scan that finds the play board (its reading does not matter) and ``others``."""
    a.clock[0] += 0.4
    r = a.play.board_rect()
    a._on_boards([FoundBoard(r.x() + 1, r.y() - 1, r.width(), fen, False, False), *others])


def test_the_play_board_has_a_bar_and_arrows(desk):
    seen(desk)
    assert list(desk.boards) == [PLAY_ID] and desk.boards[PLAY_ID].fen == START
    desk._on_result(START, Evaluation(30, None, 22, True, "e2e4", ("e2e4",)))
    (marks,) = desk.overlay.marks.values()
    assert marks._key[4] == "e2e4"
    drag(desk.play, "e2", "e4")
    # At once, without another scan; what the scan reads (here: an old picture) is not asked.
    assert desk.boards[PLAY_ID].fen == AFTER_E4 and AFTER_E4 in desk.engine.wanted
    seen(desk)
    assert desk.boards[PLAY_ID].fen == AFTER_E4 and not desk.overlay.marks
    (caption,) = desk.overlay.captions.values()
    assert caption.text == "King's Pawn Game"


def test_the_bar_follows_the_window(desk):
    seen(desk)
    desk.play.move(200, 90)
    QApplication.processEvents()
    QTest.qWait(80)
    rect = desk.play.board_rect()
    assert (desk.boards[PLAY_ID].x, desk.boards[PLAY_ID].y) == (rect.x(), rect.y())
    desk.play.close()
    assert not desk.boards and not desk.overlay.windows


def test_the_help_can_be_turned_off_on_this_board(desk):
    seen(desk)
    desk.play.help_box.setChecked(False)
    assert not desk.boards and not desk.cfg.play_help
    seen(desk, FoundBoard(900, 60, 300, MIDDLE, False, True))
    assert [b.fen for b in desk.boards.values()] == [MIDDLE]      # others still have it
    desk.play.help_box.setChecked(True)
    seen(desk)
    assert PLAY_ID in desk.boards


def test_the_play_board_counts_more_than_a_bigger_board(desk):
    desk.learn_action.setChecked(True)
    seen(desk, FoundBoard(700, 60, 900, MIDDLE, False, True))
    assert len(desk.boards) == 2 and desk._learn_board()[0] == PLAY_ID


def test_a_window_in_front_of_the_play_board_is_not_taken_for_it(desk, monkeypatch):
    monkeypatch.setattr(appmod, "is_in_front", lambda widget: False)
    seen(desk, fen=MIDDLE)
    (b,) = desk.boards.values()
    assert b.fen == MIDDLE and PLAY_ID not in desk.boards


def test_the_engine_answers_at_the_chosen_strength(desk):
    drag(desk.play, "e2", "e4")
    opponent = Service.all[-1]
    assert opponent is desk._opponent and opponent.options["elo"] == 1500 and opponent.options["workers"] == 1
    assert opponent.wanted == [desk.play.fen()]
    opponent.on_result(desk.play.fen(), Evaluation(30, None, 12, False, "e7e5"))      # still thinking
    QApplication.processEvents()
    assert desk.play.game.text() == "1. e4"
    opponent.on_result(desk.play.fen(), Evaluation(30, None, 22, True, "a7a5"))
    QApplication.processEvents()
    assert desk.play.game.text() == "1. e4 a5" and opponent.wanted == []
    texts = [desk.play.opponents.itemText(i) for i in range(desk.play.opponents.count())]
    assert texts[0] == "Stockfish 19: Full strength" and "Nobody" in texts[-1]
    desk.play.opponents.setCurrentIndex(1)
    desk.play._pick_opponent(1)
    drag(desk.play, "d2", "d4")
    assert opponent.closed and desk._opponent.options["elo"] == 2800 and desk.cfg.play_elo == 2800
    desk.play.start_new()
    assert desk._opponent.forgot == 1


def test_switching_the_engine_switches_the_opponent(desk):
    drag(desk.play, "e2", "e4")
    old = desk._opponent
    desk._launch("rebel", "Rebel Maniac", "style")
    assert old.closed and desk._opponent.wanted == [desk.play.fen()]
    assert desk._opponent.options["elo"] == 0 and desk.play.opponents.itemText(0) == "Rebel Maniac"
    assert desk.play.opponents.count() == 2
    desk.play._pick_opponent(1)
    desk.play._pick_opponent(0)
    assert desk.cfg.play_elo == 1500                        # for when Stockfish is back


def test_an_engine_that_is_still_starting_is_waited_for(desk):
    desk.engine = None
    desk._close_opponent()
    drag(desk.play, "e2", "e4")
    assert desk._opponent is None
    desk._launch("sf", "Stockfish 19", "stockfish")
    assert desk._opponent.wanted == [desk.play.fen()]


def test_an_engine_that_crashes_hands_its_side_over(desk):
    drag(desk.play, "e2", "e4")
    desk._opponent.failed = True
    desk._check_opponent()
    assert "does not answer" in desk.play.note.text() and desk._opponent is None
    drag(desk.play, "e7", "e5")
    assert desk.play.game.text() == "1. e4 e5" and desk.cfg.play_engine
    desk._restart_engine()                                  # it only comes back when it is picked
    assert desk.play.opponent == NOBODY
    desk.play._pick_opponent(0)
    assert desk.play.opponent == 0 and not desk._opponent_gone


def test_the_engine_stops_when_the_window_closes_and_goes_on_later(desk):
    drag(desk.play, "e2", "e4")
    old, count = desk._opponent, len(Service.all)
    desk.play.close()
    assert old.closed and desk._opponent is None and len(Service.all) == count
    desk._open_play()
    assert desk.play.game.text() == "1. e4" and desk._opponent.wanted == [desk.play.fen()]


def test_an_opponent_that_can_not_start_is_not_waited_for(app):  # noqa: F811
    app._open_play()
    drag(app.play, "e2", "e4")
    assert "thinking" in app.play.state.text()
    app._on_engine_failed("no internet")
    assert "does not answer" in app.play.note.text() and app.play.opponent == NOBODY
    app.play.close()


def test_a_strength_from_the_settings_file_is_used(app):  # noqa: F811
    app.cfg.play_elo = 1600
    app._open_play()
    assert app.play.opponent == 1600 and "1600 Elo" in app.play.opponents.currentText()
    app.play.close()


def test_a_scan_from_before_the_window_moved_leaves_no_second_bar(desk):
    seen(desk)
    r = desk.play.board_rect()
    old = FoundBoard(r.x(), r.y(), r.width(), START, False, False)
    desk.play.move(210, 30)
    QApplication.processEvents()
    desk._on_boards([old])                                  # a picture taken before
    assert list(desk.boards) == [PLAY_ID]
    seen(desk)
    r = desk.play.board_rect()
    old = FoundBoard(r.x(), r.y(), r.width(), START, False, False)
    desk.clock[0] += appmod.PLACE_S + 1                     # scans can be far apart
    desk.play.close()
    desk._on_boards([old])
    assert not desk.boards
    desk.clock[0] += appmod.PLACE_S + 0.1
    desk._on_boards([old])                                  # by now it is another board
    assert len(desk.boards) == 1


def test_switched_off_while_taking_nothing_is_left(desk):
    seen(desk)
    desk._on_hotkey("play")
    desk._set_enabled(False)
    assert not desk.boards
    desk._on_looked([])


def test_quitting_leaves_no_windows(desk, monkeypatch):
    desk.learn_action.setChecked(True)
    seen(desk, FoundBoard(900, 60, 300, MIDDLE, False, True))
    monkeypatch.setattr(desk, "qapp", type("Q", (), {"quit": lambda self: None, "screenAt": lambda self, p: None})())
    desk.quit()
    assert not desk.overlay.windows and not (desk.panel and desk.panel.isVisible()) and not desk.play.isVisible()


@pytest.mark.parametrize("ready_after_s", [0, 60])
def test_an_engine_that_is_loading_is_ended_at_once(tmp_path, monkeypatch, ready_after_s):
    from chessboy import uci
    from chessboy.engine import EvalService
    script = tmp_path / "engine.py"
    script.write_text("import sys, time\nfor line in sys.stdin:\n"
                      "    if line.startswith('uci'): print('uciok', flush=True)\n"
                      f"    if line.startswith('isready'): time.sleep({ready_after_s}); print('readyok', flush=True)\n"
                      "    if line.startswith('quit'): break\n")
    real, started = uci.subprocess.Popen, []
    monkeypatch.setattr(uci.subprocess, "Popen", lambda cmd, **kw: started.append(
        real([sys.executable, "-u", str(script)], **kw)) or started[-1])
    service = EvalService("x", lambda *a: None, workers=1)
    service.set_wanted([START])
    deadline = time.time() + 10
    while not (service._running or service._loading and ready_after_s) and time.time() < deadline:
        time.sleep(0.02)
    begun = time.time()
    service.close(wait=False)
    assert time.time() - begun < 0.2
    if ready_after_s:
        assert started[0].wait(timeout=5) is not None and len(started) == 1
    else:
        started[0].kill()


# -- taking over a position -------------------------------------------------------------------
def take(a, *boards):
    a._on_hotkey("play")
    QTest.qWait(appmod.UNCOVER_MS + 60)
    assert a.scan.look_requested
    a.scan.look_requested = False
    a.scan.looked.emit(list(boards))
    assert a.play.isVisible()
    QTest.qWait(2 * appmod.UNCOVER_MS + 60)


def test_a_position_is_taken_from_the_screen(app):  # noqa: F811
    assert app.play is None
    take(app, FoundBoard(20, 60, 400, with_turn(MIDDLE, chess.BLACK), True, False))
    w = app.play
    assert w.fen() == with_turn(MIDDLE, chess.BLACK) and w.flipped and not w.engine_to_move()
    assert "whose turn" in w.note.text()
    drag(w, "f6", "e4")
    assert w.game.text() == "1… Nxe4"
    app.play.close()


def test_what_following_the_game_told_is_kept(desk):
    # The picture alone says White is to move; the game seen before says otherwise.
    known = with_turn(MIDDLE, chess.BLACK)
    app_board = FoundBoard(700, 60, 400, known, False, True)
    seen(desk, app_board)
    take(desk, FoundBoard(702, 61, 400, MIDDLE, False, False))
    assert desk.play.game.first.fen() == known and "whose turn" not in desk.play.note.text()


def test_taking_again_takes_the_next_board(desk):
    boards = [FoundBoard(20, 60, 200, AFTER_E4, False, True), FoundBoard(400, 60, 400, MIDDLE, False, True),
              FoundBoard(900, 60, 300, None, False, False)]
    take(desk, *boards)
    assert desk.play.fen() == MIDDLE and "1 of 2" in desk.play.note.text()
    take(desk, *boards)
    assert desk.play.game.first.fen() == AFTER_E4
    take(desk, *boards)
    assert desk.play.fen() == MIDDLE
    take(desk, boards[0])
    assert desk.play.game.first.fen() == AFTER_E4            # other boards: from the biggest again


def test_nothing_to_take_keeps_the_game(desk):
    drag(desk.play, "e2", "e4")
    take(desk)
    assert "no chessboard" in desk.play.note.text() and desk.play.game.text() == "1. e4"
    take(desk, FoundBoard(900, 60, 300, None, False, False))
    assert "can't be read" in desk.play.note.text() and desk.play.game.text() == "1. e4"


def test_a_game_goes_on_when_there_is_nothing_to_take(desk):
    drag(desk.play, "e2", "e4")
    desk.play.close()                                       # while the engine is thinking
    take(desk)
    assert desk._opponent.wanted == [desk.play.fen()] and "no chessboard" in desk.play.note.text()
    desk.play.engine_move(desk.play.fen(), "e7e5")
    assert "no chessboard" in desk.play.note.text()         # it can still be read
    drag(desk.play, "g1", "f3")
    assert desk.play.note.text() == ""


def test_a_board_that_was_read_upside_down_is_taken_the_right_way(desk):
    fen = "8/5pk1/6p1/3R4/8/6PP/r4PK1/8 w - - 0 1"
    seen(desk, FoundBoard(700, 60, 400, fen, False, True))
    take(desk, FoundBoard(700, 60, 400, appmod.rotated(fen), True, False))
    assert desk.play.game.first.fen() == fen and not desk.play.flipped


def test_pictures_without_the_play_board_do_not_count(desk):
    seen(desk)
    desk._on_hotkey("play")
    desk._on_boards([FoundBoard(60, 60, 500, MIDDLE, False, True)])   # what is behind the window
    assert list(desk.boards) == [PLAY_ID]
    desk._on_looked([])
    QTest.qWait(2 * appmod.UNCOVER_MS + 60)
    assert not desk._taking


def test_the_screen_is_looked_at_while_chessboy_is_paused(monkeypatch):
    class Scanner:
        def __init__(self, *_):
            pass

        def look_once(self, screens):
            return ["board"]

        def scan(self, *a, **k):
            pytest.fail("paused")

        def close(self):
            pass
    monkeypatch.setattr(appmod, "Scanner", Scanner)
    thread = appmod.ScanThread(appmod.Config(scan_interval_ms=3000))
    thread.enabled = False
    got = []
    thread.looked.connect(got.append, Qt.DirectConnection)
    thread.start()
    time.sleep(0.1)
    thread.look_requested = True
    time.sleep(0.4)
    thread.stop()
    assert got == [["board"]]


# -- for real ---------------------------------------------------------------------------------
@pytest.mark.parametrize("flipped", [False, True])
def test_from_a_picture_to_the_board(desk, tmp_path, monkeypatch, flipped):
    """The whole way: a drawn board is found, read and set up, and the play board itself is readable."""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
    synth = pytest.importorskip("synth")
    import chessboy.scanner as scanner_mod
    from test_scanner import FakeScreen
    monkeypatch.setattr(scanner_mod, "data_dir", lambda: tmp_path)
    img = synth.page()
    synth.paste(img, synth.render_board(MIDDLE, 60, flipped=flipped), 300, 100)
    scanner = scanner_mod.Scanner()
    scanner._sct = FakeScreen(img, left=0)
    h, w = img.shape[:2]
    (found,) = scanner.look_once([scanner_mod.ScreenGeometry(0, 0, w, h)])
    assert not scanner._watched and not scanner._known       # nothing is followed because of it
    take(desk, found)
    assert desk.play.game.board.board_fen() == MIDDLE.split()[0] and desk.play.flipped == flipped

    import numpy as np
    from PySide6.QtGui import QImage
    shot = desk.play.grab().toImage().convertToFormat(QImage.Format_RGB888)
    pixels = np.frombuffer(shot.constBits(), np.uint8).reshape(shot.height(), shot.bytesPerLine())
    pixels = pixels[:, :shot.width() * 3].reshape(shot.height(), shot.width(), 3).copy()
    ((region, rec, _, _),) = scanner.read_image(pixels)
    assert rec.board.board_fen() == MIDDLE.split()[0] and abs(region.size - desk.play.board.width()) < 3


@pytest.mark.skipif(not STOCKFISH, reason="set STOCKFISH to a Stockfish binary")
@pytest.mark.parametrize("elo", [0, 1320])
def test_a_game_against_stockfish(app, elo):  # noqa: F811
    app.cfg.play_elo = elo
    app.cfg.depth = 10
    app._open_play()
    app._launch(STOCKFISH, "Stockfish", "stockfish")
    app.play.start(MIDDLE, False)
    for n in range(1, 4):
        app.play._user_move(app.play.game.board.legal_moves[0])
        deadline = time.time() + 20
        while len(app.play.game.moves) < 2 * n and time.time() < deadline:
            QTest.qWait(20)
        assert len(app.play.game.moves) == 2 * n
    app.play.close()
    app.engine.close()
