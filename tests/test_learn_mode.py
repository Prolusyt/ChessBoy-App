"""Learn mode end to end in the real app (offscreen, no engine, no screen capture)."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

import chessboy.app as appmod  # noqa: E402
import chessboy.config as config  # noqa: E402
from chessboy.engine import Evaluation  # noqa: E402
from chessboy.scanner import FoundBoard  # noqa: E402
from chessboy.teacher import threat_fen  # noqa: E402

SCHOLAR = "r1bqkbnr/pppp1ppp/2n5/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR b KQkq - 3 3"
AFTER_G6 = "r1bqkbnr/pppp1p1p/2n3p1/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR w KQkq - 0 4"


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(appmod, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(appmod.App, "_start_engine", lambda self, update=False: None)
    monkeypatch.setattr(appmod.ScanThread, "start", lambda self: None)
    qapp = QApplication.instance() or QApplication([])
    a = appmod.App(qapp)
    clock = [1.0]
    monkeypatch.setattr(appmod.time, "monotonic", lambda: clock[0])
    a.clock = clock
    yield a
    a.overlay.close()
    if a.panel is not None:
        a.panel.close()


def marks(a):
    """(best move, threat move, rings, second-best move) drawn on the board."""
    (window,) = a.overlay.marks.values()
    return window._key[4:]


def test_learn_mode_explains_the_move_and_shows_the_threat(app):
    app.learn_action.setChecked(True)
    app._on_boards([FoundBoard(20, 20, 400, SCHOLAR, True, True)])   # Black at the bottom
    assert threat_fen(SCHOLAR) in app._wanted_fens()   # the threat is analysed too
    app._on_result(SCHOLAR, Evaluation(-30, None, 22, True, "g7g6", ("g7g6", "h5f3", "g8f6")))
    app._on_result(threat_fen(SCHOLAR), Evaluation(None, 1, 22, True, "h5f7", ("h5f7",)))
    assert marks(app)[:2] == ("g7g6", "h5f7")
    panel = app.panel
    assert panel.isVisible()
    assert panel.move_label.text().startswith("Best move: g6")
    assert "Qxf7#" in panel.threat.text()
    assert "Stops the threat Qxf7#." in panel.reasons.text()
    panel.next_btn.click()
    assert panel.step_label.text() == "1/3"
    assert panel.mini.board.fen().split()[0] == AFTER_G6.split()[0]
    # A deeper result with the same start of the line keeps the step.
    app._on_result(SCHOLAR, Evaluation(-25, None, 23, True, "g7g6", ("g7g6", "h5f3", "g8f6", "g1e2")))
    assert panel.step_label.text() == "1/4"


def test_on_the_opponents_turn_their_likely_move_is_shown_in_red(app):
    app.learn_action.setChecked(True)
    app._on_boards([FoundBoard(20, 20, 400, AFTER_G6, True, True)])
    assert app._wanted_fens() == [AFTER_G6]            # no threat analysis on their turn
    app._on_result(AFTER_G6, Evaluation(-20, None, 22, True, "h5f3", ("h5f3", "g8f6")))
    assert marks(app)[:2] == (None, "h5f3")
    assert app.panel.move_label.text().startswith("White will likely play Qf3")


def test_learn_mode_can_be_turned_off(app):
    app.learn_action.setChecked(True)
    app._on_boards([FoundBoard(20, 20, 400, SCHOLAR, True, True)])
    app._on_result(SCHOLAR, Evaluation(-30, None, 22, True, "g7g6", ("g7g6",)))
    assert app.panel.isVisible()
    app.panel.close_requested.emit()                   # the panel's ✕
    assert not app.cfg.learn_mode and not app.panel.isVisible()
    assert marks(app)[1:3] == (None, ())               # only the normal best-move arrow is left


def test_the_panels_own_board_is_not_read_as_a_board(app):
    app.learn_action.setChecked(True)
    app._on_boards([FoundBoard(20, 20, 400, SCHOLAR, True, True)])
    app._on_result(SCHOLAR, Evaluation(-30, None, 22, True, "g7g6", ("g7g6",)))
    g = app.panel.mini.geometry()
    mini = FoundBoard(app.panel.x() + g.x(), app.panel.y() + g.y(), g.width(), SCHOLAR, True, True)
    app.clock[0] += 0.4
    app._on_boards([FoundBoard(20, 20, 400, SCHOLAR, True, True), mini])
    assert len(app.boards) == 1


def test_second_best_move_is_drawn_in_red_and_named_in_the_panel(app):
    app.learn_action.setChecked(True)
    app._on_boards([FoundBoard(20, 20, 400, SCHOLAR, True, True)])
    app._on_result(SCHOLAR, Evaluation(-30, None, 22, True, "g7g6", ("g7g6", "h5f3"),
                                       second_move="d8e7"))
    assert marks(app)[0] == "g7g6" and marks(app)[3] == "d8e7"
    assert app.panel.second.text() == "Second best (red arrow): Qe7"
    # On the opponent's turn there is no second best for you.
    app.clock[0] += 0.4
    app._on_boards([FoundBoard(20, 20, 400, AFTER_G6, True, True)])
    app._on_result(AFTER_G6, Evaluation(-20, None, 22, True, "h5f3", ("h5f3",), second_move="h5e5"))
    assert marks(app)[3] is None and not app.panel.second.isVisible()


def test_second_best_move_can_be_turned_off(app):
    app._set_cfg("show_second_move", False)
    app._on_boards([FoundBoard(20, 20, 400, SCHOLAR, True, True)])
    app._on_result(SCHOLAR, Evaluation(-30, None, 22, True, "g7g6", ("g7g6",), second_move="d8e7"))
    assert marks(app)[0] == "g7g6" and marks(app)[3] is None
