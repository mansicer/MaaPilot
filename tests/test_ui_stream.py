"""看板的视频流（scrcpy）：服务端的下载与核对、同时观看的上限、开不了时退回截图。不连设备、不联网。"""
import json
import threading
import urllib.error
import urllib.request

import pytest

from maapilot import paths
from maapilot.crew.device import Connection
from maapilot.tools import ui, ui_stream


@pytest.fixture
def tools(tmp_path, monkeypatch):
    monkeypatch.setattr(ui_stream.toolchain, "tools_dir", lambda: tmp_path / ".tools")
    return tmp_path / ".tools"


def fake_jar(monkeypatch, data: bytes):
    import hashlib
    monkeypatch.setattr(ui_stream, "SCRCPY_SHA256", hashlib.sha256(data).hexdigest())
    monkeypatch.setattr(ui_stream, "SCRCPY_SIZE", len(data))
    calls = []

    def fetch(url, dest):
        calls.append(url)
        dest.write_bytes(data)
    return fetch, calls


def test_jar_is_downloaded_once_and_checked(tools, monkeypatch):
    fetch, calls = fake_jar(monkeypatch, b"jar-bytes")
    p = ui_stream.ensure_jar(fetch)
    assert p.read_bytes() == b"jar-bytes" and calls == [ui_stream.SCRCPY_URL]
    assert ui_stream.ensure_jar(fetch) == p and len(calls) == 1          # 已经有了、对得上：不再下载


def test_bad_download_is_not_kept(tools, monkeypatch):
    fetch, _ = fake_jar(monkeypatch, b"jar-bytes")

    def tampered(url, dest):
        dest.write_bytes(b"jar-bytez")
    with pytest.raises(ui_stream.StreamError):
        ui_stream.ensure_jar(tampered)
    assert not ui_stream.jar_path().exists() and not list(ui_stream.jar_path().parent.glob("*.part"))
    ui_stream.jar_path().write_bytes(b"old")                              # 本地坏了：删掉重下
    assert ui_stream.ensure_jar(fetch).read_bytes() == b"jar-bytes"


def test_server_is_read_only():
    a = ui_stream.server_args("0000abcd", 10, 2_000_000, 1280)
    assert "control=false" in a and "audio=false" in a and "power_on=false" in a and "raw_stream=true" in a
    assert "max_fps=10" in a and "scid=0000abcd" in a


class FakeSession:
    opened: list = []

    def __init__(self, conn, jar, fps, bit_rate, max_size):
        self.closed = False
        FakeSession.opened.append(self)

    def iter_chunks(self):
        yield b"\x00\x00\x00\x01\x67"

    def close(self):
        self.closed = True


def test_viewer_limit_and_release(tools, monkeypatch):
    fetch, _ = fake_jar(monkeypatch, b"j")
    st = ui_stream.Streamer(lambda: Connection("x"), fetch=fetch, session=FakeSession)
    with pytest.raises(ui_stream.StreamError):
        st.open()                                                          # 还没准备好
    st.prepare()
    assert st.status()["ready"]
    opened = [st.open() for _ in range(ui_stream.MAX_VIEWERS)]
    with pytest.raises(ui_stream.StreamError):
        st.open()
    st.release(opened[0])
    st.release(opened[0])                                                  # 重复释放不多减
    assert st.viewers == ui_stream.MAX_VIEWERS - 1 and opened[0].closed
    st.close_all()
    assert st.viewers == 0 and all(s.closed for s in opened)


def test_failed_open_does_not_count_as_viewer(tools, monkeypatch):
    fetch, _ = fake_jar(monkeypatch, b"j")

    def boom(*a):
        raise ui_stream.StreamError("等不到 scrcpy 的画面")
    st = ui_stream.Streamer(lambda: Connection("x"), fetch=fetch, session=boom)
    st.prepare()
    with pytest.raises(ui_stream.StreamError):
        st.open()
    assert st.viewers == 0 and st.status()["detail"] == "等不到 scrcpy 的画面"


def test_prepare_failure_is_reported_not_raised(tools, monkeypatch):
    def offline(url, dest):
        raise OSError("no network")
    st = ui_stream.Streamer(lambda: Connection("x"), fetch=offline)
    st.prepare()
    assert not st.status()["ready"] and "scrcpy" in st.status()["detail"]


def _serve(streamer, tmp_path):
    paths.set_private(tmp_path / "private")
    paths.PRIVATE.mkdir(parents=True, exist_ok=True)
    httpd = ui.ThreadingHTTPServer(("127.0.0.1", 0), ui.make_handler(ui.Screen(), None, streamer))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{httpd.server_address[1]}"


def test_stream_route(tools, monkeypatch, tmp_path):
    fetch, _ = fake_jar(monkeypatch, b"j")
    st = ui_stream.Streamer(lambda: Connection("x"), fetch=fetch, session=FakeSession)
    httpd, base = _serve(st, tmp_path)
    try:
        with pytest.raises(urllib.error.HTTPError) as e:                   # 没准备好：503 + 原因，网页退回截图
            urllib.request.urlopen(base + "/api/stream", timeout=5)
        assert e.value.code == 503
        st.prepare()
        with urllib.request.urlopen(base + "/api/stream", timeout=5) as r:
            assert r.headers["Content-Type"] == "application/octet-stream" and r.read() == b"\x00\x00\x00\x01\x67"
        assert st.viewers == 0 and FakeSession.opened[-1].closed
        with urllib.request.urlopen(base + "/api/state", timeout=5) as r:
            assert json.load(r)["screen"]["stream"]["ready"] is True
    finally:
        httpd.shutdown()


def test_screen_pauses_capture_while_someone_watches(tmp_path):
    paths.set_private(tmp_path / "private")
    calls = []
    s = ui.Screen(paused=lambda: True)
    s._live = lambda: calls.append(1)
    s.tick()
    assert calls == [] and s.snapshot()[1]["source"] == "none"
