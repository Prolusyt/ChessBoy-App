import threading
from collections import OrderedDict

import chessboy.chesscore as chess
from chessboy import uci

import chessboy.lc0 as lc0mod
from chessboy.config import Config
from chessboy.engine import EvalService, engine_options


def test_finds_program_and_biggest_network(tmp_path, monkeypatch):
    monkeypatch.setattr(lc0mod, "data_dir", lambda: tmp_path)
    assert lc0mod.find_lc0(Config()) is None
    folder = tmp_path / "lc0" / "lc0-v0.32.1"
    folder.mkdir(parents=True)
    exe = folder / "lc0.exe"
    exe.write_bytes(b"")
    (tmp_path / "lc0" / "lc0").write_bytes(b"")          # non-Windows name, also found elsewhere
    assert lc0mod.find_lc0(Config()) is None              # no network yet
    small = folder / "791556.pb.gz"    # the small network packed with Lc0, next to the program
    big = tmp_path / "lc0" / "BT4-1024x15x32h-swa-6147500-policytune-332.pb.gz"
    small.write_bytes(b"x" * 10)
    big.write_bytes(b"x" * 100)
    setup = lc0mod.find_lc0(Config())
    assert setup.weights == big and setup.network_name == "BT4-it332"
    # explicit settings win
    cfg = Config(lc0_weights=str(small))
    assert lc0mod.find_lc0(cfg).weights == small


class _Opt:
    def __init__(self, lo=None, hi=None):
        self.min, self.max = lo, hi


def test_lc0_gets_its_own_options_and_no_strength_limit():
    svc = EvalService.__new__(EvalService)
    available = {"WeightsFile": _Opt(), "Backend": _Opt(), "Threads": _Opt(1, 128)}
    base = {"WeightsFile": "net.pb.gz", "Backend": "cuda-fp16"}
    assert engine_options(available, base, 1500) == base   # UCI_Elo unsupported: ignored
    del svc


class _Analysis:
    stopped = False

    def __init__(self, infos):
        self.infos = infos

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        return iter(self.infos)

    def stop(self):
        pass


def test_lc0_updates_are_shown_although_its_depth_grows_slowly():
    fen = chess.STARTING_FEN
    pov = uci.PovScore(uci.Cp(25), chess.WHITE)
    e4, d4 = chess.Move.from_uci("e2e4"), chess.Move.from_uci("d2d4")
    infos = [{"depth": 3, "nodes": 100, "score": pov, "pv": [d4]},
             {"depth": 3, "nodes": 900, "score": pov, "pv": [e4]},     # same depth, more nodes
             {"depth": 3, "nodes": 900, "score": pov, "pv": [e4]},     # nothing new
             {"depth": 4, "nodes": 2000, "score": pov, "pv": [e4]},
             {"depth": 3, "nodes": 3000, "score": pov, "pv": [d4]}]    # depth drops, still newer
    seen = []

    class Engine:
        def analysis(self, board, limit, multipv=None):
            assert limit.depth is None and limit.time == 1.0      # time only for Lc0
            return _Analysis(infos)

    svc = EvalService.__new__(EvalService)
    svc.kind, svc.elo, svc.depth, svc.max_time, svc.multipv = "lc0", 0, 22, 1.0, 1
    svc.on_result = lambda f, e: seen.append(e)
    svc._cv, svc._wanted, svc._stopping, svc._cache = threading.Condition(), [fen], False, OrderedDict()
    svc._analyse(Engine(), fen)
    assert [e.best_move for e in seen] == ["d2d4", "e2e4", "e2e4", "d2d4", "d2d4"]
    assert seen[-1].final


def test_newest_lc0_version_is_used(tmp_path, monkeypatch):
    monkeypatch.setattr(lc0mod, "data_dir", lambda: tmp_path)
    for folder in ("lc0-v0.32.1", "lc0-v0.33.0-rc0", "lc0-v0.31.2", "custom"):
        (tmp_path / "lc0" / folder).mkdir(parents=True)
        for name in ("lc0.exe", "lc0"):                  # Windows and Linux/macOS program names
            (tmp_path / "lc0" / folder / name).write_bytes(b"")
    (tmp_path / "lc0" / "net.pb.gz").write_bytes(b"x")
    assert lc0mod.find_lc0(Config()).exe.parent.name == "lc0-v0.33.0-rc0"
    assert lc0mod._version(tmp_path / "lc0-v0.33.0" / "lc0.exe") > \
        lc0mod._version(tmp_path / "lc0-v0.33.0-rc0" / "lc0.exe")    # final beats its rc


def test_network_names_are_short():
    def name(file):
        return lc0mod.Lc0Setup(lc0mod.Path("lc0.exe"), lc0mod.Path(file)).network_name
    assert name("768x15x24h-t82-swa-7464000.pb.gz") == "T82"
    assert name("BT4-1024x15x32h-swa-6147500-policytune-332.pb.gz") == "BT4-it332"
    assert name("BT3-768x15x24h-swa-2790000.pb.gz") == "BT3"
    assert name("791556.pb.gz") == "791556"
