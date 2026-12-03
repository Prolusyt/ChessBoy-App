"""A new position must get the processor at once, and the engines must not slow everything else."""

import sys
import time

import pytest

import chessboy.chesscore as chess
import chessboy.engine as engine_mod
from chessboy import uci
from chessboy.engine import EvalService

OLD = chess.STARTING_FEN
NEW = "rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2"

# Reports one line, then thinks silently until it is told to stop.
SILENT_ENGINE = """
import sys
for line in sys.stdin:
    word = (line.split() or [""])[0]
    if word == "uci":
        print("id name Silent")
        print("uciok")
    elif word == "isready":
        print("readyok")
    elif word == "go":
        print("info depth 12 score cp 20 nodes 100 pv e2e4")
    elif word == "stop":
        print("bestmove e2e4")
    elif word == "quit":
        break
"""


def wait_for(condition, seconds):
    deadline = time.time() + seconds
    while time.time() < deadline and not condition():
        time.sleep(0.005)
    return condition()


@pytest.fixture
def silent_service(tmp_path, monkeypatch):
    script = tmp_path / "engine.py"
    script.write_text(SILENT_ENGINE, encoding="utf-8")
    real = uci.subprocess.Popen
    monkeypatch.setattr(uci.subprocess, "Popen",
                        lambda cmd, **kw: real([sys.executable, "-u", str(script)], **kw))
    seen = []
    svc = EvalService("silent", lambda f, e: seen.append((f, e)), workers=1, max_time=60)
    yield svc, seen
    svc.close()


def test_a_search_nobody_wants_any_more_stops_at_once(silent_service):
    svc, seen = silent_service
    svc.set_wanted([OLD])
    assert wait_for(lambda: any(f == OLD for f, _ in seen), 10)
    svc.set_wanted([NEW])
    # The only engine can take the new position only once the old search ended.
    assert wait_for(lambda: any(f == NEW for f, _ in seen), 3)


def test_a_search_that_was_cut_off_is_not_final(silent_service):
    svc, seen = silent_service
    svc.set_wanted([OLD])
    assert wait_for(lambda: any(f == OLD for f, _ in seen), 10)
    svc.set_wanted([NEW])
    assert wait_for(lambda: any(f == NEW for f, _ in seen), 3)
    svc.set_wanted([OLD])           # back again: what there is so far, then search on
    assert wait_for(lambda: OLD in svc._busy, 3)
    assert not any(e.final for _, e in seen)


def test_closing_does_not_wait_for_a_silent_search(silent_service):
    svc, seen = silent_service
    svc.set_wanted([OLD])
    assert wait_for(lambda: bool(seen), 10)
    started = time.time()
    svc.close()
    assert time.time() - started < 2.5
    assert not any(t.is_alive() for t in svc._threads)


def test_engines_leave_the_processor_to_the_screen_reader_and_other_programs(monkeypatch):
    started = []

    def popen(path, timeout, **kw):
        started.append(kw)
        raise OSError("not really started")

    monkeypatch.setattr(engine_mod.sys, "platform", "win32")
    monkeypatch.setattr(engine_mod.uci.Engine, "popen", popen)
    svc = EvalService("engine", lambda f, e: None, workers=1)
    svc.set_wanted([OLD])
    assert wait_for(lambda: bool(started), 5)
    svc.close()
    flags = started[0]["creationflags"]
    assert flags & 0x08000000      # no console window
    assert flags & 0x00004000      # below-normal priority
