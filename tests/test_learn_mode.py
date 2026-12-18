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
    monkeypatch.setattr(appmod.Hotkeys, "_register", staticmethod(lambda *a: True))   # leave the real keys alone
    monkeypatch.setattr(appmod.Hotkeys, "_unregister", staticmethod(lambda *a: None))
    qapp = QApplication.instance() or QApplication([])
    a = appmod.App(qapp)
    clock = [1.0]
    monkeypatch.setattr(appmod.time, "monotonic", lambda: clock[0])
    a.clock = clock
    yield a
    a.hotkeys.close()
    if a.settings is not None:
        a.settings.close()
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
    assert app.panel.second.text() == "Second best: Qe7"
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

# -- hints, openings, hotkeys and settings ------------------------------------------------
START = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
AFTER_E4 = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1"
AFTER_E4_A5 = "rnbqkbnr/1ppppppp/8/p7/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 1"
AFTER_E4_A5_A4 = "rnbqkbnr/1ppppppp/8/p7/P3P3/8/1PPP1PPP/RNBQKBNR b KQkq - 0 1"


def hint(a):
    (window,) = a.overlay.marks.values()
    return window._key[8]


def show(a, fen, flipped=False):
    a.clock[0] += 0.4
    a._on_boards([FoundBoard(20, 60, 400, fen, flipped, True)])


def test_hints_come_in_steps(app):
    app._set_hint_steps(True)
    show(app, SCHOLAR, True)
    app._on_result(SCHOLAR, Evaluation(-30, None, 22, True, "g7g6", ("g7g6",), second_move="d8e7"))
    assert marks(app)[0] is None and marks(app)[3] is None and hint(app) == 54     # only g7
    app._on_hotkey("hint")
    assert marks(app)[0] == "g7g6" and marks(app)[3] == "d8e7" and hint(app) is None
    app._on_hotkey("hint")                                  # and hidden again
    assert marks(app)[0] is None and hint(app) == 54
    app._on_hotkey("hint")
    show(app, AFTER_G6, True)
    assert not app._revealed                                # the next position starts with the first step


def test_without_steps_the_whole_move_is_shown(app):
    app._set_hint_steps(True)
    show(app, SCHOLAR, True)
    app._on_result(SCHOLAR, Evaluation(-30, None, 22, True, "g7g6", ("g7g6",)))
    app._set_hint_steps(False)
    assert marks(app)[0] == "g7g6" and hint(app) is None
    app._on_hotkey("hint")                                  # only says that hints are off
    assert marks(app)[0] == "g7g6"


def test_the_panel_does_not_give_the_move_away_before_it_is_asked_for(app):
    app._set_hint_steps(True)
    app.learn_action.setChecked(True)
    show(app, SCHOLAR, True)
    app._on_result(SCHOLAR, Evaluation(-30, None, 22, True, "g7g6", ("g7g6", "h5f3"), second_move="d8e7"))
    app._on_result(threat_fen(SCHOLAR), Evaluation(None, 1, 22, True, "h5f7", ("h5f7",)))
    p = app.panel
    said = " ".join(x.text() for x in (p.move_label, p.reasons, p.second, p.line_label, p.step_label))
    assert "pawn on g7" in said and "g6" not in said and "Qe7" not in said
    assert p.mini.next_move is None and not p.next_btn.isEnabled()
    assert "Qxf7#" in p.threat.text() and marks(app)[1] == "h5f7"     # the threat is shown as always
    app._on_hotkey("hint")
    assert p.move_label.text().startswith("Best move: g6") and p.next_btn.isEnabled()


def test_the_opponents_line_does_not_tell_your_next_move(app):
    app._set_hint_steps(True)
    app.learn_action.setChecked(True)
    show(app, AFTER_G6, True)                                # White to move, you are Black
    app._on_result(AFTER_G6, Evaluation(-20, None, 22, True, "h5f3", ("h5f3", "g8f6", "g1e2")))
    assert "Qf3" in app.panel.line_label.text() and "Nf6" not in app.panel.line_label.text()
    app.panel.next_btn.click()
    assert app.panel.step_label.text() == "1/1" and app.panel.mini.next_move is None
    app._set_hint_steps(False)
    assert "Nf6" in app.panel.line_label.text()


def test_a_ring_does_not_tell_where_the_piece_goes(app):
    fen = "4k3/8/8/3n4/8/8/8/3QK3 w - - 0 1"
    app.learn_action.setChecked(True)
    show(app, fen)
    app._on_result(fen, Evaluation(900, None, 22, True, "d1d5", ("d1d5",)))
    assert (35, False) in marks(app)[2]                      # the knight on d5 can be won
    app._set_hint_steps(True)
    assert hint(app) == 3 and marks(app)[2] == ()


def test_the_panel_only_names_a_hotkey_that_works(app, monkeypatch):
    monkeypatch.setattr(appmod.Hotkeys, "available", True)
    app._set_hint_steps(True)
    app.learn_action.setChecked(True)
    show(app, SCHOLAR, True)
    app._set_hotkeys()
    app._on_result(SCHOLAR, Evaluation(-30, None, 22, True, "g7g6", ("g7g6",)))
    assert "Alt+Shift+H shows" in app.panel.reasons.text()
    monkeypatch.setattr(appmod.Hotkeys, "_register", staticmethod(lambda *a: False))
    app._set_hotkeys()
    app._refresh_overlays()
    assert "tray menu" in app.panel.reasons.text()


def test_the_arrows_can_be_hidden_with_a_hotkey(app):
    app.learn_action.setChecked(True)
    show(app, SCHOLAR, True)
    app._on_result(SCHOLAR, Evaluation(-30, None, 22, True, "g7g6", ("g7g6",)))
    assert marks(app)[0] == "g7g6"
    app._on_hotkey("arrows")
    assert not app.overlay.marks and not app.best_action.isChecked() and app.panel.isVisible()
    app._on_hotkey("arrows")
    assert marks(app)[0] == "g7g6"
    app._on_hotkey("learn")
    assert not app.cfg.learn_mode
    app._on_hotkey("bars")
    assert not app.scan.enabled and not app.overlay.windows


def test_the_opening_is_named_above_the_board(app):
    def caption():
        return [w.text for w in app.overlay.captions.values()]

    show(app, START)
    assert caption() == []
    show(app, AFTER_E4)
    assert caption() == ["King's Pawn Game"]
    show(app, AFTER_E4_A5)
    assert caption() == ["Ware Defense"]
    app._set_show_opening(False)
    assert caption() == []
    app._set_show_opening(True)
    show(app, AFTER_E4_A5_A4)
    assert caption()[0].startswith("Ware Defense · Out of theory")     # cut off to the board's width
    app.clock[0] += appmod.OUT_OF_BOOK_S
    show(app, AFTER_E4_A5_A4)
    assert caption() == []                                  # said long enough
    app.learn_action.setChecked(True)                       # the panel keeps saying it
    assert "Ware Defense" in app.panel.opening.text() and "White's a4" in app.panel.opening.text().replace(
        "&#x27;", "'")


def test_the_engine_hotkey_only_switches_between_installed_engines(app, monkeypatch):
    started = []
    monkeypatch.setattr(app, "_start_engine", lambda update=False: started.append(app.cfg.engine))
    monkeypatch.setattr(appmod, "find_lc0", lambda cfg: None)
    installed = set()
    monkeypatch.setattr(appmod.style_engines, "installed", lambda e: "x" if e.key in installed else None)
    app._on_hotkey("engine")
    assert started == []                                    # nothing else there, nothing downloaded
    installed.add("patricia")
    app._on_hotkey("engine")
    assert started == ["patricia"] and app._engine_actions["patricia"].isChecked()
    app._on_hotkey("engine")
    assert started == ["patricia", "stockfish"]


def test_a_late_stockfish_does_not_replace_leela(app, monkeypatch):
    monkeypatch.setattr(appmod, "find_lc0", lambda cfg: object())
    monkeypatch.setattr(appmod, "EvalService", lambda *a, **k: pytest.fail("started"))
    app.cfg.engine = "lc0"
    app._on_engine_ready("sf", "Stockfish", "stockfish")
    assert app.engine is None


def test_the_settings_window_changes_everything_at_once(app, monkeypatch):
    done = []

    class Engine:
        set_wanted = set_ahead = close = lambda self, *a: None

        def set_limits(self, *limits):
            done.append(limits)
    app.engine = Engine()
    monkeypatch.setattr(app, "_launch", lambda *a: done.append("restart"))
    app._show_settings()
    w = app.settings
    show(app, SCHOLAR, True)
    app._on_result(SCHOLAR, Evaluation(-30, None, 22, True, "g7g6", ("g7g6",)))
    w.set_colors({**app.cfg.colors, "best": "#ff00ff00"})
    (window,) = app.overlay.marks.values()
    assert window.shapes[-1][1].name() == "#00ff00"
    w.choices["depth"].slider.setValue(0)
    assert app._engine_timer.isActive() and not done         # once, when the sliders rest
    app._apply_engine_settings()
    assert done == [(8, 4.0)]                                # the engine just goes on
    w.choices["hash_mb"].slider.setValue(0)
    w.choices["max_time"].slider.setValue(0)
    app._apply_engine_settings()
    app._apply_engine_settings()
    assert done[1:] == ["restart", (8, 0.5)]
    app.engine = None
    w.bar_width.slider.setValue(3)
    (bar,) = app.overlay.windows.values()
    assert bar.width() == app.cfg.bar_width == 12
    again = config.Config.load()
    assert again.depth == 8 and again.colors["best"] == "#ff00ff00" and again.bar_width == 12


def test_values_set_by_hand_are_kept_by_the_settings_window(app):
    app.cfg.hash_mb, app.cfg.max_time, app.cfg.engine_threads = 3000, 45.5, 200
    app._show_settings()
    for key in ("hash_mb", "max_time", "engine_threads"):
        assert app.settings.choices[key].value() == getattr(app.cfg, key)


def test_hotkeys_can_be_changed_and_problems_are_shown(app, monkeypatch):
    from PySide6.QtGui import QKeySequence
    monkeypatch.setattr(appmod.Hotkeys, "available", True)
    taken = {(3, ord("E"))}                                  # Ctrl+Alt+E
    monkeypatch.setattr(appmod.Hotkeys, "_register",
                        staticmethod(lambda n, mods, key: (mods, key) not in taken))
    app._show_settings()
    w = app.settings
    w.key_edits["engine"].setKeySequence(QKeySequence("Ctrl+Alt+E"))
    assert app.cfg.hotkeys["engine"] == "Ctrl+Alt+E" and "taken" in w.key_problems["engine"].text()
    assert "engine" not in app.hotkeys._registered.values()
    w.key_edits["hint"].setKeySequence(QKeySequence("H"))
    assert "can't be used" in w.key_problems["hint"].text()
    w.key_edits["learn"].setKeySequence(QKeySequence("Alt+Shift+A"))
    assert "Show or hide the arrows" in w.key_problems["learn"].text()
    w.key_edits["learn"].setKeySequence(QKeySequence("Alt+Shift+L"))
    w.remove_hotkey("bars")
    assert app.cfg.hotkeys["bars"] == "" and not w.key_problems["bars"].text()
    app._typing_hotkey(True)
    assert not app.hotkeys._registered                       # or the key would not reach the field
    w.key_edits["hint"].setKeySequence(QKeySequence("Ctrl+F5"))
    assert not app.hotkeys._registered and not w.key_problems["hint"].text()
    app._typing_hotkey(False)
    assert set(app.hotkeys._registered.values()) == {"arrows", "hint", "learn", "play"}
    w._reset_hotkeys()
    assert app.cfg.hotkeys == config.DEFAULT_HOTKEYS


def test_holding_only_shift_does_not_lose_a_hotkey(app):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QFocusEvent
    from PySide6.QtTest import QTest
    app._show_settings()
    edit = app.settings.key_edits["learn"]
    QTest.keyPress(edit, Qt.Key_Shift, Qt.ShiftModifier)
    assert app.cfg.hotkeys["learn"] == "Alt+Shift+L"
    QApplication.sendEvent(edit, QFocusEvent(QEvent.FocusOut))
    assert edit.keySequence().toString() == "Alt+Shift+L"


def test_the_settings_window_fits_on_a_small_screen(app):
    app._show_settings()
    assert app.settings.height() <= app.settings.screen().availableGeometry().height()
    assert app.settings.minimumSizeHint().height() < 400


def test_the_wheel_scrolls_the_settings_and_changes_none(app):
    from PySide6.QtCore import QPoint, QPointF
    from PySide6.QtTest import QTest
    app._show_settings()
    app.settings.resize(app.settings.width(), 300)
    QApplication.processEvents()
    slider = app.settings.choices["depth"].slider
    QTest.wheelEvent(app.settings.windowHandle(), QPointF(slider.mapTo(app.settings, QPoint(5, 5))),
                     QPoint(0, -120))
    QApplication.processEvents()
    assert app.cfg.depth == 22 and app.settings.scroll.verticalScrollBar().value() > 0


def test_settings_reach_stockfish_while_it_stands_in_for_leela(app, monkeypatch):
    started = []
    monkeypatch.setattr(appmod, "EvalService", lambda path, *a, **k: started.append(k["depth"]) or Engine())

    class Engine:
        set_wanted = set_ahead = close = lambda self, *a: None
    monkeypatch.setattr(appmod, "find_lc0", lambda cfg: None)
    app.cfg.engine = "lc0"
    app._on_engine_ready("sf", "Stockfish", "stockfish")
    monkeypatch.setattr(appmod, "find_lc0", lambda cfg: object())    # put there while it runs
    app.cfg.depth = 30
    app._restart_engine()
    assert started == [22, 30]


def test_hotkeys_are_read_like_they_are_written():
    from chessboy.hotkeys import MOD_ALT, MOD_CONTROL, MOD_SHIFT, parse
    assert parse("Alt+Shift+A") == (MOD_ALT | MOD_SHIFT, 0x41)
    assert parse("Ctrl+F12") == (MOD_CONTROL, 0x7B) and parse("F9") == (0, 0x78)
    assert parse("Ctrl+PgUp") == (MOD_CONTROL, 0x21)
    for bad in ("", "A", "Shift+A", "Ctrl+", "Ctrl++", "Ctrl+A, Ctrl+B", "Foo+A", "Shift+Space", "Ctrl+日", "Ctrl+😀"):
        assert parse(bad) is None, bad


def test_a_digit_with_shift_is_written_as_what_it_types(monkeypatch):
    from chessboy import hotkeys
    monkeypatch.setattr(hotkeys, "_typed_key", lambda char, shift: 0x31 if (char, shift) == ("!", True) else None)
    assert hotkeys.parse("Alt+Shift+!") == (5, 0x31) and hotkeys.parse("Alt+!") is None


def test_odd_entries_in_the_settings_file_do_no_harm(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "data_dir", lambda: tmp_path)
    (tmp_path / "config.json").write_text(
        '{"config_version": 2, "colors": {"best": "nonsense", "x": "#fff"}, "hotkeys": {"hint": "", "arrows": 5}}')
    cfg = config.Config.load()
    assert cfg.hotkeys == {**config.DEFAULT_HOTKEYS, "hint": ""}
    from chessboy.overlay import palette
    assert palette(cfg.colors) == palette({}) and "x" not in cfg.colors
    assert config.Config().colors == config.DEFAULT_COLORS   # loading never changes the defaults
