"""The scanning thread reports moves at once, and rests when there is nothing to do."""

import os
import time
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytest.importorskip("PySide6.QtWidgets")

import chessboy.app as app_mod  # noqa: E402
from chessboy.config import Config  # noqa: E402


class FakeScanner:
    """Counts what the thread asks for. ``moves`` are what the next peeks return."""

    def __init__(self, *_):
        self.scans, self.peeks, self.moves, self.unsettled, self.broken = [], [], [], False, False
        FakeScanner.last = self

    def scan(self, screens, learn=False):
        self.scans.append((time.monotonic(), learn))
        return [], 0

    def peek(self, screens):
        self.peeks.append(time.monotonic())
        if self.broken:
            raise OSError("locked screen")
        return self.moves.pop(0) if self.moves else None

    def close(self):
        pass


@pytest.fixture
def thread(monkeypatch):
    monkeypatch.setattr(app_mod, "Scanner", FakeScanner)
    t = app_mod.ScanThread(Config(scan_interval_ms=200))
    t.screens = [SimpleNamespace()]
    yield t
    t.stop()


def run_for(t, seconds):
    t.start()
    time.sleep(seconds)
    t.stop()
    return FakeScanner.last


def test_boards_are_watched_between_scans(thread):
    s = run_for(thread, 1.0)
    assert 3 <= len(s.scans) <= 6
    assert len(s.peeks) >= 3 * len(s.scans)


def test_learning_asked_for_while_paused_does_not_spin(thread, monkeypatch):
    rounds = []
    real = thread._watch
    monkeypatch.setattr(thread, "_watch", lambda *a: rounds.append(1) or real(*a))
    thread.enabled = False
    thread.learn_requested = True
    s = run_for(thread, 0.7)
    assert len(rounds) <= 6 and not s.scans and not s.peeks
    assert thread.learn_requested                  # done once it is switched on again


def test_a_piece_that_keeps_moving_holds_a_scan_up_only_briefly(thread):
    thread.start()
    time.sleep(0.1)
    FakeScanner.last.unsettled = True
    time.sleep(1.2)
    thread.stop()
    times = [t for t, _ in FakeScanner.last.scans]
    gaps = [b - a for a, b in zip(times, times[1:])]
    assert gaps and max(gaps) < 0.2 + app_mod.SETTLE_S + 0.15


def test_a_screen_that_cannot_be_captured_is_not_tried_again_and_again(thread):
    thread.start()
    time.sleep(0.1)
    FakeScanner.last.broken = True
    time.sleep(1.0)
    thread.stop()
    assert len(FakeScanner.last.scans) <= 7


def test_switched_on_again_it_scans_before_it_watches(thread):
    thread.cfg.scan_interval_ms = 2000
    thread.enabled = False
    thread.start()
    time.sleep(0.2)
    thread.enabled = True
    time.sleep(0.3)
    thread.stop()
    s = FakeScanner.last
    assert s.scans and (not s.peeks or s.scans[0][0] < s.peeks[0])
