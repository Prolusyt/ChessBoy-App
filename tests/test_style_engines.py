import hashlib
import io
import zipfile

import pytest

import chessboy.style_engines as se


def _engine(data: bytes, **download):
    d = se.Download("https://example/x", hashlib.sha256(data).hexdigest(), 1, **download)
    return se.StyleEngine("test", "Test Engine", "wild", {se.sys.platform: [d]})


@pytest.fixture
def fake_net(monkeypatch, tmp_path):
    """Serve ``payload`` instead of downloading, and keep engines in tmp_path."""
    monkeypatch.setattr(se, "data_dir", lambda: tmp_path)
    served = {}

    def fetch(url, dest, size_mb, progress):
        dest.write_bytes(served["payload"])
    monkeypatch.setattr(se, "_fetch", fetch)
    return served


def test_plain_program_is_installed(fake_net, tmp_path):
    fake_net["payload"] = b"ENGINE"
    engine = _engine(b"ENGINE", filename="wild.exe")
    path = se.install(engine)
    assert path == tmp_path / "engines" / "test" / "wild.exe" and path.read_bytes() == b"ENGINE"
    assert se.installed(engine) == path


def test_changed_file_is_refused_and_removed(fake_net, tmp_path):
    fake_net["payload"] = b"SOMETHING ELSE"
    engine = _engine(b"ENGINE", filename="wild.exe")
    with pytest.raises(RuntimeError, match="not the one"):
        se.install(engine)
    assert not (tmp_path / "engines" / "test").exists()
    assert se.installed(engine) is None


def test_zip_is_unpacked_with_its_books_only(fake_net, tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("Wild/Wild-avx2.exe", b"ENGINE")
        zf.writestr("Wild/books/Daring.bin", b"BOOK")
        zf.writestr("Other/evil.exe", b"NO")
        zf.writestr("Wild/../../evil.exe", b"NO")
    fake_net["payload"] = buf.getvalue()
    engine = _engine(buf.getvalue(), member="Wild/Wild-avx2.exe")
    path = se.install(engine)
    folder = tmp_path / "engines" / "test"
    assert path.read_bytes() == b"ENGINE"
    assert (folder / "Wild/books/Daring.bin").read_bytes() == b"BOOK"
    assert not (folder / "Other").exists() and not (tmp_path / "evil.exe").exists()
    assert not (folder / "download.part").exists()


def test_avx2_build_is_skipped_on_old_processors(monkeypatch):
    patricia = se.ENGINES["patricia"]
    monkeypatch.setattr(se.sys, "platform", "win32")
    monkeypatch.setattr(se, "_cpu_flags", lambda: {"avx2", "sse4_1", "popcnt"})
    assert patricia.download().filename == "patricia_v3.exe"
    monkeypatch.setattr(se, "_cpu_flags", lambda: {"sse4_1", "popcnt"})
    assert patricia.download().filename == "patricia_v2.exe"
    assert not se.ENGINES["rebel_maniac"].available     # only an AVX2 build exists


def test_windows_only_engines_are_unavailable_elsewhere(monkeypatch):
    monkeypatch.setattr(se.sys, "platform", "darwin")
    assert not any(e.available for e in se.ENGINES.values())
    monkeypatch.setattr(se.sys, "platform", "linux")
    monkeypatch.setattr(se, "_cpu_flags", lambda: {"avx2"})
    assert se.ENGINES["patricia"].available and not se.ENGINES["absurd"].available


def test_drive_virus_scan_page_leads_to_the_file():
    page = """<html><body>Google Drive can't scan this file for viruses.
    <form id="download-form" action="https://drive.usercontent.google.com/download" method="get">
    <input type="submit" id="uc-download-link" class="goog-inline-block" value="Download anyway"/>
    <input type="hidden" name="id" value="ABC"><input type="hidden" name="export" value="download">
    <input type="hidden" name="confirm" value="t"><input type="hidden" name="uuid" value="u-1&amp;2">
    </form></body></html>"""
    url = se.drive_confirm_url(page, "https://fallback")
    assert url == ("https://drive.usercontent.google.com/download"
                   "?id=ABC&export=download&confirm=t&uuid=u-1%262")


def test_drive_page_without_form_is_an_error():
    with pytest.raises(RuntimeError, match="did not offer"):
        se.drive_confirm_url("<html>Sorry, the file does not exist.</html>", "https://fallback")


def test_unfinished_install_is_not_used(fake_net, tmp_path):
    fake_net["payload"] = b"ENGINE"
    engine = _engine(b"ENGINE", filename="wild.exe")
    path = se.install(engine)
    (path.parent / se.VERIFIED).unlink()      # as if the app closed before the check
    assert se.installed(engine) is None
    (path.parent / se.VERIFIED).write_text("0" * 64)   # checked against another file
    assert se.installed(engine) is None
