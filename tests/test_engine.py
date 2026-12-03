import os
import shutil
import time

import chessboy.chesscore as chess
from chessboy import uci
import pytest

from chessboy.engine import (MAX_FAILURES, EvalService, Evaluation, evaluation_from_score,
                             terminal_evaluation)


def test_white_share_and_label():
    assert Evaluation(0, None, 20, True).white_share() == pytest.approx(0.5)
    assert Evaluation(300, None, 20, True).white_share() > 0.7
    assert Evaluation(-300, None, 20, True).white_share() < 0.3
    assert Evaluation(None, 3, 20, True).white_share() == 1.0
    assert Evaluation(None, -2, 20, True).white_share() == 0.0
    assert Evaluation(None, -2, 20, True).label() == "M2"
    assert Evaluation(-150, None, 20, True).label() == "1.5"


def test_score_is_from_whites_point_of_view():
    pov = uci.PovScore(uci.Cp(120), chess.BLACK)  # black is better
    assert evaluation_from_score(pov, 10, False).cp == -120
    mated = uci.PovScore(uci.Mate(0), chess.WHITE)  # white is mated
    assert evaluation_from_score(mated, 10, True).mate < 0


def test_terminal_positions():
    mate = chess.Board("7k/6Q1/6K1/8/8/8/8/8 b - - 0 1")
    assert terminal_evaluation(mate).mate == 1
    stalemate = chess.Board("7k/5Q2/6K1/8/8/8/8/8 b - - 0 1")
    assert terminal_evaluation(stalemate).cp == 0
    assert terminal_evaluation(chess.Board()) is None


def test_position_that_kills_the_engine_is_not_retried_forever(tmp_path):
    fen = chess.STARTING_FEN
    svc = EvalService(str(tmp_path / "no-such-engine"), lambda f, e: None, workers=1)
    svc.set_wanted([fen])
    deadline = time.time() + 5
    while time.time() < deadline and svc._failures.get(fen, 0) < MAX_FAILURES:
        time.sleep(0.02)
    time.sleep(0.3)
    svc.close()
    assert svc._failures[fen] == MAX_FAILURES


ENGINE = os.environ.get("STOCKFISH") or shutil.which("stockfish")


@pytest.mark.skipif(not ENGINE, reason="set STOCKFISH or put stockfish on PATH")
def test_service_evaluates_several_positions():
    results = {}
    svc = EvalService(ENGINE, lambda f, e: results.__setitem__(f, e), workers=2, depth=12, max_time=2)
    fens = ["6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1",      # back-rank mate in 1
            "4k3/8/8/8/8/8/8/R3K3 w Q - 0 1",              # white rook up
            "r3k3/8/8/8/8/8/8/4K3 b q - 0 1"]              # black rook up
    svc.set_wanted(fens)
    deadline = time.time() + 20
    while time.time() < deadline and not all(f in results and results[f].final for f in fens):
        time.sleep(0.05)
    svc.close()
    assert results[fens[0]].mate == 1
    assert results[fens[1]].cp > 300
    assert results[fens[2]].cp < -300


@pytest.mark.skipif(not ENGINE, reason="set STOCKFISH or put stockfish on PATH")
def test_service_reports_the_best_move():
    results = {}
    svc = EvalService(ENGINE, lambda f, e: results.__setitem__(f, e), workers=1, depth=12, max_time=2)
    fen = "6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1"   # Rd8# is the only mate in 1
    svc.set_wanted([fen])
    deadline = time.time() + 20
    while time.time() < deadline and not (fen in results and results[fen].final):
        time.sleep(0.05)
    svc.close()
    assert results[fen].best_move == "d1d8"


class _FakeAnalysis:
    stopped = False

    def __init__(self, infos):
        self.infos = infos
        # python-chess keeps the latest info of every line, best line first
        latest = {}
        for info in infos:
            latest[info.get("multipv", 1)] = info
        self.multipv = [latest[k] for k in sorted(latest)]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        return iter(self.infos)

    def stop(self):
        pass


def test_best_move_is_taken_from_the_principal_variation():
    fen = chess.STARTING_FEN
    pov = uci.PovScore(uci.Cp(30), chess.WHITE)
    infos = [{"depth": 9, "score": pov, "pv": [chess.Move.from_uci("d2d4")]},
             {"depth": 10, "score": pov, "pv": [chess.Move.from_uci("e2e4"), chess.Move.from_uci("e7e5")]},
             {"depth": 11, "score": pov}]   # no pv: keep the last known move

    class FakeEngine:
        def analysis(self, board, limit, multipv=None):
            return _FakeAnalysis(infos)

    results = []
    svc = EvalService.__new__(EvalService)
    svc.kind, svc.multipv = "stockfish", 1   # no worker threads needed
    svc.on_result = lambda f, e: results.append(e)
    svc.depth, svc.max_time, svc.elo = 12, 1.0, 0
    svc._cv = __import__("threading").Condition()
    svc._wanted, svc._stopping = [fen], False
    from collections import OrderedDict
    svc._cache = OrderedDict()
    svc._analyse(FakeEngine(), fen)
    assert [e.best_move for e in results] == ["d2d4", "e2e4", "e2e4", "e2e4"]
    assert results[-1].final and results[-1].depth == 11


class _Opt:
    def __init__(self, lo, hi):
        self.min, self.max = lo, hi


def test_strength_limit_is_clamped_to_what_the_engine_allows():
    from chessboy.engine import engine_options
    available = {"Threads": _Opt(1, 1024), "Hash": _Opt(1, 33554432),
                 "UCI_LimitStrength": _Opt(None, None), "UCI_Elo": _Opt(1320, 3190)}
    base = {"Threads": 1, "Hash": 64, "Unknown": 3}
    assert engine_options(available, base, 0) == {"Threads": 1, "Hash": 64}
    assert engine_options(available, base, 1800)["UCI_Elo"] == 1800
    assert engine_options(available, base, 800)["UCI_Elo"] == 1320
    assert engine_options(available, base, 4000)["UCI_Elo"] == 3190
    assert engine_options(available, base, 1800)["UCI_LimitStrength"] is True
    assert "UCI_Elo" not in engine_options({"Threads": _Opt(1, 8)}, base, 1800)   # old engine


def test_limited_strength_shows_the_engines_final_pick_not_the_pv():
    fen = chess.STARTING_FEN
    pov = uci.PovScore(uci.Cp(30), chess.WHITE)
    infos = [{"depth": 9, "multipv": 1, "score": pov, "pv": [chess.Move.from_uci("e2e4")]},
             {"depth": 9, "multipv": 2, "score": pov, "pv": [chess.Move.from_uci("d2d4")]},
             {"depth": 10, "multipv": 1, "score": pov, "pv": [chess.Move.from_uci("e2e4")]}]

    class Analysis(_FakeAnalysis):
        def wait(self):
            return uci.BestMove(chess.Move.from_uci("a2a3"), None)

    class FakeEngine:
        def analysis(self, board, limit, multipv=None):
            return Analysis(infos)

    results = []
    svc = EvalService.__new__(EvalService)
    svc.kind, svc.multipv = "stockfish", 1
    svc.on_result = lambda f, e: results.append(e)
    svc.depth, svc.max_time, svc.elo = 12, 1.0, 1500
    svc._cv = __import__("threading").Condition()
    svc._wanted, svc._stopping = [fen], False
    from collections import OrderedDict
    svc._cache = OrderedDict()
    svc._analyse(FakeEngine(), fen)
    assert [e.depth for e in results] == [9, 10, 10]            # multipv 2 lines are skipped
    assert [e.best_move for e in results] == [None, None, "a2a3"]
    assert results[-1].final


def test_second_best_move_comes_from_the_second_line():
    fen = chess.STARTING_FEN
    pov = uci.PovScore(uci.Cp(30), chess.WHITE)
    mv = chess.Move.from_uci
    infos = [{"depth": 9, "multipv": 1, "score": pov, "pv": [mv("e2e4")]},
             {"depth": 9, "multipv": 2, "score": pov, "pv": [mv("d2d4")]},
             {"depth": 10, "multipv": 1, "score": pov, "pv": [mv("e2e4")]},
             {"depth": 10, "multipv": 2, "score": pov, "pv": [mv("g1f3")]}]
    asked = []

    class FakeEngine:
        def analysis(self, board, limit, multipv=None):
            asked.append(multipv)
            return _FakeAnalysis(infos)

    results = []
    svc = EvalService.__new__(EvalService)
    svc.kind, svc.multipv, svc.elo, svc.depth, svc.max_time = "stockfish", 2, 0, 12, 1.0
    svc.on_result = lambda f, e: results.append(e)
    svc._cv = __import__("threading").Condition()
    svc._wanted, svc._stopping = [fen], False
    from collections import OrderedDict
    svc._cache = OrderedDict()
    svc._analyse(FakeEngine(), fen)
    assert asked == [2]
    assert [e.best_move for e in results] == ["e2e4", "e2e4", "e2e4"]
    assert [e.second_move for e in results] == [None, "d2d4", "g1f3"]   # latest second line
    assert [e.depth for e in results] == [9, 10, 10]                      # line 2 isn't a new result


def test_second_best_survives_the_top_two_swapping():
    fen = "r1bqkb1r/pppp1ppp/2n2n2/4p3/2B1P3/5N2/PPPP1PPP/RNBQK2R w KQkq - 4 4"
    pov = uci.PovScore(uci.Cp(20), chess.WHITE)
    mv = chess.Move.from_uci
    infos = [{"depth": 9, "nodes": 100, "multipv": 1, "score": pov, "pv": [mv("d2d3")]},
             {"depth": 9, "nodes": 100, "multipv": 2, "score": pov, "pv": [mv("f3g5")]},
             {"depth": 10, "nodes": 500, "multipv": 1, "score": pov, "pv": [mv("f3g5")]}]   # swapped, then stopped

    class FakeEngine:
        def analysis(self, board, limit, multipv=None):
            a = _FakeAnalysis(infos)
            a.multipv = []    # an engine that stopped without a final ranking
            return a

    results = []
    svc = EvalService.__new__(EvalService)
    svc.kind, svc.multipv, svc.elo, svc.depth, svc.max_time = "lc0", 2, 0, 12, 1.0
    svc.on_result = lambda f, e: results.append(e)
    svc._cv = __import__("threading").Condition()
    svc._wanted, svc._stopping = [fen], False
    from collections import OrderedDict
    svc._cache = OrderedDict()
    svc._analyse(FakeEngine(), fen)
    assert (results[-1].best_move, results[-1].second_move) == ("f3g5", "d2d3")
