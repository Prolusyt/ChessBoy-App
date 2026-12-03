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
from chessboy.scanner import FULL_SCAN_S, MOVE_S, SEARCH_S, Scanner, ScreenGeometry  # noqa: E402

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
    d.peek = lambda: scanner.peek(d.screens)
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


def test_a_quick_look_reports_a_move_once_it_has_come_to_rest(desk):
    before = desk.scan()
    assert desk.peek() is None and not desk.scanner.unsettled
    paste(desk.img, render_board(AFTER_D3, 60), 300, 100)
    assert desk.peek() is None and desk.scanner.unsettled     # may still be moving
    after = desk.peek()
    assert placements(after) == [AFTER_D3.split()[0]]
    assert (after[0].x, after[0].y, after[0].size) == (before[0].x, before[0].y, before[0].size)
    assert desk.peek() is None and not desk.scanner.unsettled   # reported once
    w, h = desk.screen.areas[-1]
    assert w < 500 and h < 500                                  # only the board itself (480 px)
    assert placements(desk.scan()) == [AFTER_D3.split()[0]]


def test_a_piece_sliding_past_other_squares_is_not_reported_there(desk):
    start, passing, end = ("6k1/5ppp/8/8/8/8/5PPP/R5K1 w - - 0 1", "6k1/5ppp/8/8/R7/8/5PPP/6K1 b - - 0 1",
                           "R5k1/5ppp/8/8/8/8/5PPP/6K1 b - - 0 1")
    paste(desk.img, render_board(start, 60), 300, 100)
    desk.scan()
    seen = []
    for fen in (passing, end, end):
        paste(desk.img, render_board(fen, 60), 300, 100)
        seen += desk.peek() or []
    assert placements(seen) == [end.split()[0]]


def test_a_quick_look_ignores_what_changes_around_the_board(desk):
    desk.scan()
    desk.img[:90, :] = 0
    desk.img[100:580, 800:] = 30
    assert desk.peek() is None and not desk.scanner.unsettled


def test_a_quick_look_leaves_a_board_it_cannot_read_to_the_next_scan(desk):
    desk.scan()
    desk.img[90:590, 290:790] = 128        # closed
    assert desk.peek() is None
    assert desk.peek() is None and not desk.scanner.unsettled
    assert desk.scan() == []
    assert desk.peek() is None             # nothing to look at


def test_a_quick_look_sees_moves_on_either_of_two_boards(desk):
    paste(desk.img, render_board(ENDGAME, 30), 20, 100)
    desk.scan()
    paste(desk.img, render_board(AFTER_D3, 60), 300, 100)
    desk.peek()
    assert placements(desk.peek()) == sorted([ENDGAME.split()[0], AFTER_D3.split()[0]])


def test_a_board_that_never_rests_does_not_hold_up_another_one(desk, monkeypatch):
    paste(desk.img, render_board(ENDGAME, 30), 20, 100)
    desk.scan()
    for i in range(5):                                     # a video on the small board
        desk.img[200:220, 20:40] = i * 20
        desk.clock[0] += MOVE_S / 3.5
        assert desk.peek() is None
        assert desk.scanner.unsettled == (i < 4)           # then it is no move any more
    paste(desk.img, render_board(AFTER_D3, 60), 300, 100)
    desk.img[200:220, 20:40] = 150
    desk.peek()
    reads = []
    real = scanner_mod.recognize
    monkeypatch.setattr(scanner_mod, "recognize", lambda *a: reads.append(1) or real(*a))
    desk.img[200:220, 20:40] = 200
    assert placements(desk.peek()) == sorted([ENDGAME.split()[0], AFTER_D3.split()[0]])
    assert not reads                                       # no effort for the video


def test_a_video_on_a_board_stays_known_as_one_over_scans(desk, monkeypatch):
    desk.scan()
    reads = []
    real = scanner_mod.recognize
    monkeypatch.setattr(scanner_mod, "recognize", lambda *a: reads.append(1) or real(*a))
    for i in range(12):
        desk.img[330:350, 530:550] = i * 20
        desk.clock[0] += MOVE_S / 5
        if i % 4 == 3:                                     # a scan before MOVE_S is over
            desk.scan()
            reads.clear()
        else:
            desk.peek()
    assert not reads and not desk.scanner.unsettled
    desk.peek()                                            # at rest: now it is read
    assert len(reads) <= 1
    desk.img[330:350, 530:550] = 5                         # and the next change is a move again
    desk.peek()
    assert desk.scanner.unsettled


def test_a_board_that_cannot_be_read_does_not_slow_down_another_one(desk):
    paste(desk.img, render_board("8/8/8/2p5/3P4/8/8/8 w - - 0 1", 30), 20, 100)   # no kings
    assert [b.fen is None for b in desk.scan()].count(True) == 1
    paste(desk.img, render_board(AFTER_D3, 60), 300, 100)
    desk.peek()
    boards = desk.peek()
    assert sorted(b.fen.split()[0] if b.fen else "" for b in boards) == ["", AFTER_D3.split()[0]]


def test_a_piece_set_is_learned_by_a_scan_and_never_from_a_quick_look(desk, monkeypatch):
    start = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
    desk.scan()
    learned = []
    monkeypatch.setattr(desk.scanner, "learn", lambda crop, region: learned.append(1) and False)
    monkeypatch.setattr(scanner_mod, "_reads_as_start", lambda rec: False)   # an unfamiliar set
    paste(desk.img, render_board(start, 60), 300, 100)
    desk.peek()
    desk.peek()
    assert not learned
    desk.scan()
    assert len(learned) == 1
    desk.scan()
    assert len(learned) == 1                               # tried once, not in every scan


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
