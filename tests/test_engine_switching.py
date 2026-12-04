"""A new position must get the processor at once, and the engines must not slow everything else."""

import sys
import threading
import time
from dataclasses import replace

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


def test_likely_positions_wait_until_the_one_on_screen_is_done(silent_service):
    svc, seen = silent_service
    svc.set_wanted([OLD])
    svc.set_ahead([NEW])
    assert wait_for(lambda: bool(seen), 10)
    time.sleep(0.1)
    assert svc._busy == {OLD}
    final = replace(svc._cache[OLD], final=True)
    svc._store(OLD, final)                       # the search of OLD came to its end
    svc._running[OLD].stop_search()
    assert wait_for(lambda: NEW in svc._cache, 3)
    assert all(f == OLD for f, _ in seen)        # nobody asked for NEW yet
    svc.set_wanted([NEW])
    assert seen[-1][0] == NEW                    # already known: there at once
    assert svc._busy == {NEW}                    # and its search just goes on


def test_a_position_on_screen_stops_thinking_ahead(silent_service):
    svc, seen = silent_service
    svc.set_ahead([OLD])
    assert wait_for(lambda: OLD in svc._cache, 10)
    svc.set_wanted([NEW])
    assert wait_for(lambda: any(f == NEW for f, _ in seen), 3)
    assert wait_for(lambda: svc._busy == {NEW}, 3)


def test_new_limits_apply_to_the_position_on_screen(silent_service):
    svc, seen = silent_service
    svc.set_wanted([OLD])
    assert wait_for(lambda: OLD in svc._cache, 10)
    svc.set_limits(40, 90)                       # while it is searched: it is taken up again
    assert wait_for(lambda: svc._running.get(OLD) is not None and not svc._cache[OLD].final, 3)
    svc._store(OLD, replace(svc._cache[OLD], final=True))
    svc.set_limits(30, 10)
    assert svc._cache[OLD].final                 # less than it had: nothing to do
    assert (svc.depth, svc.max_time) == (30, 10)
    svc.set_limits(50, 10)
    assert not svc._cache[OLD].final
    assert wait_for(lambda: svc._busy == {OLD}, 3)


def test_the_next_position_goes_to_the_engine_that_knows_the_game():
    svc = EvalService("none", lambda f, e: None, workers=1)
    svc.close()
    svc._stopping = False
    svc._order, svc._on = [1, 0], {}             # engine 1 searched last
    svc._wanted = [OLD, NEW]
    assert svc._next_job(0) == OLD               # two positions: both engines are needed
    assert svc._next_job(1) == NEW
    svc._busy.clear()
    svc._order, svc._on, svc._wanted = [1, 0], {1: OLD}, [NEW]
    svc._running[OLD] = None
    taken = []
    other = threading.Thread(target=lambda: taken.append(svc._next_job(0)), daemon=True)
    other.start()
    time.sleep(0.1)
    assert not taken                             # engine 1 was told to stop OLD: it gets NEW
    with svc._cv:
        del svc._on[1], svc._running[OLD]
    assert svc._next_job(1) == NEW
    with svc._cv:
        svc._stopping = True
        svc._cv.notify_all()
    other.join(2)
    assert taken == [None]


def test_a_position_does_not_wait_for_an_engine_that_is_still_starting():
    svc = EvalService("none", lambda f, e: None, workers=1)
    svc.close()
    svc._stopping = False
    svc._order, svc._on, svc._wanted = [1, 0], {1: OLD}, [NEW]    # nothing runs in engine 1 yet
    assert svc._next_job(0) == NEW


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

# Answers every search with its full depth limit at once.
QUICK_ENGINE = SILENT_ENGINE.replace("""print("info depth 12 score cp 20 nodes 100 pv e2e4")""",
                                     """d = line.split()[line.split().index("depth") + 1]
        print("info depth", d, "score cp", d, "nodes 100 pv e2e4")
        print("bestmove e2e4")""")


def test_lower_limits_keep_the_deeper_result_and_late_ones_search_on(tmp_path, monkeypatch):
    script = tmp_path / "engine.py"
    script.write_text(QUICK_ENGINE, encoding="utf-8")
    real = uci.subprocess.Popen
    monkeypatch.setattr(uci.subprocess, "Popen",
                        lambda cmd, **kw: real([sys.executable, "-u", str(script)], **kw))
    svc = EvalService("quick", lambda f, e: None, workers=1, max_time=60, depth=10)
    try:
        # known up to depth 18 when the search is taken up again with a lower limit
        svc._cache[OLD] = engine_mod.Evaluation(18, None, 18, False, "e2e4", ("e2e4",))
        svc.set_wanted([OLD])
        assert wait_for(lambda: svc._cache[OLD].final, 10)
        assert svc._cache[OLD].depth == 18
        # raised between the end of a search and its last word
        store, raised = svc._store, []

        def late(fen, ev):
            if fen == NEW and not raised:
                raised.append(1)
                svc.depth = 20
            store(fen, ev)
        monkeypatch.setattr(svc, "_store", late)
        svc.set_wanted([NEW])
        assert wait_for(lambda: NEW in svc._cache and svc._cache[NEW].final, 10)
        assert svc._cache[NEW].depth == 20
    finally:
        svc.close()
