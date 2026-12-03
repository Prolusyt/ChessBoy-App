"""The scanner must stay quick on big screens without missing anything."""

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from synth import page, paste, render_board, renderer  # noqa: E402

if renderer() is None:
    pytest.skip("no SVG renderer (cairosvg or PySide6)", allow_module_level=True)

import chessboy.recognizer as recognizer  # noqa: E402
import chessboy.scanner as scanner_mod  # noqa: E402
from chessboy.scanner import FULL_SCAN_S, SEARCH_S, Scanner, ScreenGeometry  # noqa: E402

ITALIAN = "r1bqkb1r/pppp1ppp/2n2n2/4p3/2B1P3/5N2/PPPP1PPP/RNBQK2R w KQkq - 4 4"
AFTER_D3 = "r1bqkb1r/pppp1ppp/2n2n2/4p3/2B1P3/3P1N2/PPP2PPP/RNBQK2R b KQkq - 0 4"
ENDGAME = "8/5pk1/6p1/3R4/8/6PP/r4PK1/8 w - - 0 40"


class FakeScreen:
    """Stands in for mss: one monitor at (1920, 0), and a record of what was captured."""

    def __init__(self, img, left=1920, top=0):
        self.img, self.left, self.top = img, left, top
        h, w = img.shape[:2]
        mon = {"left": left, "top": top, "width": w, "height": h}
        self.monitors = [mon, mon]
        self.areas = []

    def grab(self, area):
        self.areas.append((area["width"], area["height"]))
        x, y = area["left"] - self.left, area["top"] - self.top
        assert x >= 0 and y >= 0
        part = self.img[y:y + area["height"], x:x + area["width"]]
        assert part.shape[:2] == (area["height"], area["width"])
        alpha = np.full(part.shape[:2] + (1,), 255, np.uint8)
        return np.ascontiguousarray(np.concatenate([part[:, :, ::-1], alpha], axis=2))

    def was_full(self):
        h, w = self.img.shape[:2]
        return self.areas[-1] == (w, h)


@pytest.fixture
def desk(tmp_path, monkeypatch):
    """A scanner looking at a page with one board. ``desk.clock[0]`` is the time."""
    monkeypatch.setattr(scanner_mod, "data_dir", lambda: tmp_path)
    img = page()
    paste(img, render_board(ITALIAN, 60), 300, 100)
    scanner = Scanner()
    scanner._sct = FakeScreen(img)
    clock = [100.0]
    monkeypatch.setattr(scanner_mod, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    h, w = img.shape[:2]
    d = SimpleNamespace(scanner=scanner, screen=scanner._sct, img=img, clock=clock,
                        screens=[ScreenGeometry(1920, 0, w // 2, h // 2)])   # 200 % scaling
    d.scan = lambda **kw: scanner.scan(d.screens, **kw)[0]
    return d


def placements(boards):
    return sorted(b.fen.split()[0] for b in boards)


def test_a_known_board_is_followed_without_reading_the_whole_screen(desk):
    first = desk.scan()
    assert desk.screen.was_full()
    desk.clock[0] += 0.3
    again = desk.scan()
    assert not desk.screen.was_full()
    w, h = desk.screen.areas[-1]
    assert w * h < 0.5 * desk.img.shape[0] * desk.img.shape[1]
    assert again == first                      # same place (in logical units), same reading
    assert abs(first[0].x - (1920 + 150)) < 1 and abs(first[0].size - 240) < 1


def test_a_move_is_seen_in_the_part_that_is_followed(desk):
    desk.scan()
    paste(desk.img, render_board(AFTER_D3, 60), 300, 100)
    desk.clock[0] += 0.3
    assert placements(desk.scan()) == [AFTER_D3.split()[0]]
    assert not desk.screen.was_full()


def test_a_board_that_moved_away_is_found_in_the_same_scan(desk):
    desk.scan()
    desk.img[:] = page()
    paste(desk.img, render_board(ITALIAN, 60), 700, 120)
    desk.clock[0] += 0.3
    boards = desk.scan()
    assert desk.screen.was_full()
    assert abs(boards[0].x - (1920 + 350)) < 1


def test_a_board_that_scrolled_a_little_is_reported_at_its_new_place(desk):
    desk.scan()
    desk.img[:] = page()
    paste(desk.img, render_board(ITALIAN, 60), 300, 112)
    desk.clock[0] += 0.3
    assert abs(desk.scan()[0].y - 56) < 1


def test_a_closed_board_is_gone_in_the_same_scan(desk):
    desk.scan()
    desk.img[:] = page()
    desk.clock[0] += 0.3
    assert desk.scan() == []


def test_a_second_board_is_found_by_the_next_full_look(desk):
    desk.scan()
    paste(desk.img, render_board(ENDGAME, 30), 20, 100)
    desk.clock[0] += FULL_SCAN_S + 0.01
    assert len(desk.scan()) == 2
    desk.clock[0] += 0.3
    assert len(desk.scan()) == 2


def test_a_board_missed_for_one_frame_is_back_in_the_next_although_another_is_followed(desk):
    paste(desk.img, render_board(ENDGAME, 30), 20, 100)
    assert len(desk.scan()) == 2
    good = desk.img.copy()
    desk.img[100:340, 20:260] = 128            # something covers the small board for a moment
    desk.clock[0] += 0.3
    assert len(desk.scan()) == 1
    desk.img[:] = good
    desk.clock[0] += 0.3
    assert len(desk.scan()) == 2


def test_a_board_that_stays_closed_does_not_keep_the_scans_slow(desk):
    paste(desk.img, render_board(ENDGAME, 30), 20, 100)
    desk.scan()
    desk.img[100:340, 20:260] = 128
    desk.clock[0] += 0.3
    desk.scan()
    desk.clock[0] += SEARCH_S + 0.01
    desk.scan()
    desk.clock[0] += 0.3
    assert len(desk.scan()) == 1
    assert not desk.screen.was_full()


def test_a_failed_capture_does_not_count_as_a_full_look(desk, monkeypatch):
    desk.scan()
    paste(desk.img, render_board(ENDGAME, 30), 20, 100)
    desk.clock[0] += FULL_SCAN_S + 0.01
    with monkeypatch.context() as m:
        m.setattr(desk.screen, "grab", lambda area: (_ for _ in ()).throw(OSError("locked screen")))
        with pytest.raises(OSError):
            desk.scan()
    desk.clock[0] += 0.3
    assert len(desk.scan()) == 2


def test_learning_and_a_changed_screen_layout_look_at_everything(desk):
    desk.scan()
    desk.clock[0] += 0.1
    desk.scan(learn=True)
    assert desk.screen.was_full()
    desk.clock[0] += 0.1
    desk.screens = [ScreenGeometry(1920, 0, desk.img.shape[1], desk.img.shape[0])]
    desk.scan()
    assert desk.screen.was_full()


def test_after_a_move_only_the_changed_squares_are_read_again(desk, monkeypatch):
    read = []
    real = recognizer.cell_feature

    def counting(*args):
        read.append(1)
        return real(*args)

    monkeypatch.setattr(recognizer, "cell_feature", counting)
    desk.scan()
    assert 1 <= len(read) <= 64
    read.clear()
    paste(desk.img, render_board(AFTER_D3, 60), 300, 100)
    desk.clock[0] += 0.3
    assert placements(desk.scan()) == [AFTER_D3.split()[0]]
    assert 1 <= len(read) <= 8
