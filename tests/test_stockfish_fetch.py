import io
import tarfile
import zipfile

import chessboy.stockfish_fetch as sf


def test_universal_build_comes_first(monkeypatch):
    monkeypatch.setattr(sf.sys, "platform", "win32")
    monkeypatch.setattr(sf.platform, "machine", lambda: "AMD64")
    monkeypatch.setattr(sf, "_cpu_flags", lambda: {"avx2", "sse4_1", "popcnt"})
    names = sf.asset_candidates()
    assert names[0] == "stockfish-windows-x86-64-universal.zip"
    assert "stockfish-windows-x86-64-avx2.zip" in names          # older releases still work
    monkeypatch.setattr(sf.sys, "platform", "linux")
    assert sf.asset_candidates()[0] == "stockfish-linux-x86-64-universal.tar.gz"
    monkeypatch.setattr(sf.sys, "platform", "darwin")
    assert sf.asset_candidates()[0] == "stockfish-macos-universal.tar.gz"


def _zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def test_engine_is_picked_out_of_an_archive_with_sources(tmp_path):
    archive = _zip({"stockfish/README.md": b"x", "stockfish/Copying.txt": b"x",
                    "stockfish/src/stockfish.h": b"x", "stockfish/src/main.cpp": b"x",
                    "stockfish/stockfish-windows-x86-64-universal.exe": b"ENGINE"})
    path = sf._extract_binary(archive, "stockfish-windows-x86-64-universal.zip", tmp_path)
    assert path.name == "stockfish-windows-x86-64-universal.exe" and path.read_bytes() == b"ENGINE"


def test_tar_gz_archives_are_read(tmp_path):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in {"stockfish/AUTHORS": b"x",
                           "stockfish/stockfish-linux-x86-64-universal": b"ENGINE"}.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    path = sf._extract_binary(buf.getvalue(), "stockfish-linux-x86-64-universal.tar.gz", tmp_path)
    assert path.read_bytes() == b"ENGINE"


def test_newest_release_assets_match(monkeypatch):
    release = [{"tag_name": "sf_19", "draft": False, "prerelease": False, "assets": [
        {"name": "stockfish-windows-x86-64-universal.zip", "browser_download_url": "https://x/a.zip"},
        {"name": "stockfish-linux-x86-64-universal.tar.gz", "browser_download_url": "https://x/b"}]}]
    monkeypatch.setattr(sf, "_http_get", lambda url, timeout=60: __import__("json").dumps(release).encode())
    monkeypatch.setattr(sf.sys, "platform", "win32")
    monkeypatch.setattr(sf.platform, "machine", lambda: "AMD64")
    tag, assets = sf.latest_release()
    assert tag == "sf_19"
    assert any(name in assets for name in sf.asset_candidates())
