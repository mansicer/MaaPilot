"""看板的视频流（scrcpy）：服务端的下载与核对、同时观看的上限、开不了时退回截图。不连设备、不联网。"""
import json
import threading
import urllib.error
import urllib.request

import pytest

from maapilot import paths
from maapilot.crew.device import Connection
from maapilot.tools import monitor, monitor_stream


@pytest.fixture
def tools(tmp_path, monkeypatch):
    monkeypatch.setattr(monitor_stream.toolchain, "tools_dir", lambda: tmp_path / ".tools")
    return tmp_path / ".tools"


def fake_jar(monkeypatch, data: bytes):
    import hashlib
    monkeypatch.setattr(monitor_stream, "SCRCPY_SHA256", hashlib.sha256(data).hexdigest())
    monkeypatch.setattr(monitor_stream, "SCRCPY_SIZE", len(data))
    calls = []

    def fetch(url, dest):
        calls.append(url)
        dest.write_bytes(data)
    return fetch, calls


def test_jar_is_downloaded_once_and_checked(tools, monkeypatch):
    fetch, calls = fake_jar(monkeypatch, b"jar-bytes")
    p = monitor_stream.ensure_jar(fetch)
    assert p.read_bytes() == b"jar-bytes" and calls == [monitor_stream.SCRCPY_URL]
    assert monitor_stream.ensure_jar(fetch) == p and len(calls) == 1          # 已经有了、对得上：不再下载


def test_bad_download_is_not_kept(tools, monkeypatch):
    fetch, _ = fake_jar(monkeypatch, b"jar-bytes")

    def tampered(url, dest):
        dest.write_bytes(b"jar-bytez")
    with pytest.raises(monitor_stream.StreamError):
        monitor_stream.ensure_jar(tampered)
    assert not monitor_stream.jar_path().exists() and not list(monitor_stream.jar_path().parent.glob("*.part"))
    monitor_stream.jar_path().write_bytes(b"old")                              # 本地坏了：删掉重下
    assert monitor_stream.ensure_jar(fetch).read_bytes() == b"jar-bytes"


def test_server_is_read_only():
    a = monitor_stream.server_args("0000abcd", 10, 2_000_000, 1280)
    assert "control=false" in a and "audio=false" in a and "power_on=false" in a and "send_frame_meta=true" in a
    assert "max_fps=10" in a and "scid=0000abcd" in a


CFG, KEY, D1, D2 = (0, b"\x00\x00\x00\x01\x67sps\x00\x00\x00\x01\x68pps"), (1, b"idr"), (2, b"p1"), (2, b"p2")


class FakeSession:
    """模拟器上的一路编码：按 gate 一帧一帧放（gate 为 None 就一口气放完 packets）。"""
    opened: list = []
    packets = [CFG, KEY, D1]

    def __init__(self, conn, jar, fps, bit_rate, max_size):
        self.closed = False
        self.gate = None
        FakeSession.opened.append(self)

    def iter_packets(self):
        for p in type(self).packets:
            if self.closed:
                return
            yield p

    def close(self):
        self.closed = True


class GatedSession(FakeSession):
    """测试里往 feed 放帧；None 表示模拟器那边断了。"""
    def __init__(self, *a):
        super().__init__(*a)
        import queue
        self.feed = queue.Queue()

    def iter_packets(self):
        while not self.closed:
            p = self.feed.get()
            if p is None:
                return
            yield p


def drain(v, n, timeout=3.0):
    import queue
    out = []
    for _ in range(n):
        try:
            out.append(v.q.get(timeout=timeout))
        except queue.Empty:
            break
    return out


def wait_for(cond, timeout=3.0):
    import time
    deadline = time.monotonic() + timeout
    while not cond() and time.monotonic() < deadline:
        time.sleep(0.01)
    return cond()


def test_frame_format():
    assert monitor_stream.frame(1, b"abc") == b"\x00\x00\x00\x03\x01abc"


def test_session_parses_scrcpy_frames():
    import socket
    import struct
    a, b = socket.socketpair()
    try:
        s = monitor_stream.Session.__new__(monitor_stream.Session)
        s.sock, s._first, s._buf = a, b"h264", bytearray()
        a.settimeout(2)
        b.sendall(struct.pack(">QII", 1 << 63, 1280, 720)[:12]                     # 会话包（宽高）：跳过
                  + struct.pack(">QI", 1 << 62, 3) + b"cfg"
                  + struct.pack(">QI", (1 << 61) | 5, 3) + b"idr"
                  + struct.pack(">QI", 6, 2) + b"p1")
        b.shutdown(socket.SHUT_WR)
        assert list(s.iter_packets()) == [(0, b"cfg"), (1, b"idr"), (2, b"p1")]
    finally:
        a.close()
        b.close()


def test_viewers_share_one_encoding(tools, monkeypatch):
    fetch, _ = fake_jar(monkeypatch, b"j")
    FakeSession.opened = []
    st = monitor_stream.Streamer(lambda: Connection("x"), fetch=fetch, session=GatedSession)
    with pytest.raises(monitor_stream.StreamError):
        st.open()                                                          # 还没准备好
    st.prepare()
    a = st.open()
    assert wait_for(lambda: FakeSession.opened)
    enc = FakeSession.opened[0]
    for p in (CFG, KEY, D1):
        enc.feed.put(p)
    assert drain(a, 3) == [monitor_stream.frame(*p) for p in (CFG, KEY, D1)]
    b = st.open()                                                          # 半路来的：先补发配置、关键帧和之后的帧
    assert drain(b, 3) == [monitor_stream.frame(*p) for p in (CFG, KEY, D1)]
    enc.feed.put(D2)
    assert drain(a, 1) == drain(b, 1) == [monitor_stream.frame(*D2)]
    assert len(FakeSession.opened) == 1 and st.viewers == 2                # 只有一路编码
    st.release(a)
    st.release(a)                                                          # 重复释放没事
    assert st.viewers == 1
    st.release(b)
    enc.feed.put(D1)                                                       # 没人看了：下一帧来时关掉这一路
    assert wait_for(lambda: enc.closed and st._thread is None)


def test_viewer_joining_between_config_and_key_gets_config(tools, monkeypatch):
    fetch, _ = fake_jar(monkeypatch, b"j")
    FakeSession.opened = []
    st = monitor_stream.Streamer(lambda: Connection("x"), fetch=fetch, session=GatedSession)
    st.prepare()
    a = st.open()
    assert wait_for(lambda: FakeSession.opened)
    enc = FakeSession.opened[0]
    enc.feed.put(CFG)
    assert drain(a, 1) == [monitor_stream.frame(*CFG)]
    b = st.open()
    try:
        enc.feed.put(KEY)
        assert drain(b, 2, timeout=0.5) == [monitor_stream.frame(*p) for p in (CFG, KEY)]
    finally:
        st.release(a)
        st.release(b)
        enc.feed.put(D1)
        assert wait_for(lambda: enc.closed and st._thread is None)


def test_late_viewer_restarts_a_long_encoding(tools, monkeypatch):
    fetch, _ = fake_jar(monkeypatch, b"j")
    monkeypatch.setattr(monitor_stream, "REPLAY_MAX", 2)
    FakeSession.opened = []
    st = monitor_stream.Streamer(lambda: Connection("x"), fetch=fetch, session=GatedSession)
    st.prepare()
    a = st.open()
    assert wait_for(lambda: FakeSession.opened)
    first = FakeSession.opened[0]
    for p in (CFG, KEY, D1, D2, D1):                                        # 关键帧以来超过 REPLAY_MAX：补发不了
        first.feed.put(p)
    assert len(drain(a, 5)) == 5
    b = st.open()
    assert b.q.empty()
    first.feed.put(D2)                                                     # 下一帧时发现要重来：关掉、开新的一路
    assert wait_for(lambda: len(FakeSession.opened) == 2 and first.closed)
    second = FakeSession.opened[1]
    for p in (CFG, KEY):
        second.feed.put(p)
    assert drain(b, 2) == [monitor_stream.frame(*p) for p in (CFG, KEY)]
    assert drain(a, 2) == [monitor_stream.frame(*p) for p in (CFG, KEY)]       # 正在看的也接上新的一路
    st.close_all()
    second.feed.put(D1)
    assert wait_for(lambda: second.closed)


def test_replay_does_not_count_as_live_backlog(tools, monkeypatch):
    fetch, _ = fake_jar(monkeypatch, b"j")
    monkeypatch.setattr(monitor_stream, "REPLAY_MAX", 4)
    monkeypatch.setattr(monitor_stream, "QUEUE_MAX", 2)
    FakeSession.opened = []
    st = monitor_stream.Streamer(lambda: Connection("x"), fetch=fetch, session=GatedSession)
    st.prepare()
    first = st.open()
    assert wait_for(lambda: FakeSession.opened)
    enc = FakeSession.opened[0]
    try:
        history = [CFG, KEY, D1, D2, D1]
        for p in history:
            enc.feed.put(p)
            assert drain(first, 1) == [monitor_stream.frame(*p)]
        late, slow = st.open(), st.open()
        for p in (D2, D1):                         # 补发还没读，仍可积压两帧实时画面
            enc.feed.put(p)
            assert drain(first, 1) == [monitor_stream.frame(*p)]
        assert st.viewers == 3
        frames = [monitor_stream.frame(*p) for p in history + [D2, D1]]
        assert drain(late, len(frames)) == frames
        enc.feed.put(D2)
        assert drain(first, 1) == drain(late, 1) == [monitor_stream.frame(*D2)]
        assert wait_for(lambda: st.viewers == 2)
        assert drain(slow, len(frames) + 1) == frames + [None]
        assert len(FakeSession.opened) == 1
    finally:
        enc.feed.put(None)
        assert wait_for(lambda: st._thread is None)


def test_slow_viewer_is_dropped_others_keep_watching(tools, monkeypatch):
    fetch, _ = fake_jar(monkeypatch, b"j")
    monkeypatch.setattr(monitor_stream, "QUEUE_MAX", 3)
    FakeSession.opened = []
    st = monitor_stream.Streamer(lambda: Connection("x"), fetch=fetch, session=GatedSession)
    st.prepare()
    slow, fast = st.open(), st.open()
    assert wait_for(lambda: FakeSession.opened)
    enc = FakeSession.opened[0]
    for p in (CFG, KEY, D1, D2):
        enc.feed.put(p)
        assert drain(fast, 1) == [monitor_stream.frame(*p)]
    assert st.viewers == 1 and drain(slow, 4)[-1] is None                  # 积压太多：断开（网页过会儿重连）
    st.close_all()
    enc.feed.put(D1)


def test_device_disconnect_ends_every_viewer(tools, monkeypatch):
    fetch, _ = fake_jar(monkeypatch, b"j")
    FakeSession.opened = []
    st = monitor_stream.Streamer(lambda: Connection("x"), fetch=fetch, session=GatedSession)
    st.prepare()
    a, b = st.open(), st.open()
    assert wait_for(lambda: FakeSession.opened)
    FakeSession.opened[0].feed.put(None)
    assert drain(a, 1) == drain(b, 1) == [None]
    assert wait_for(lambda: st.viewers == 0 and st._thread is None and FakeSession.opened[0].closed)


def test_failed_open_tells_the_viewer(tools, monkeypatch):
    fetch, _ = fake_jar(monkeypatch, b"j")

    def boom(*a):
        raise monitor_stream.StreamError("等不到 scrcpy 的画面")
    st = monitor_stream.Streamer(lambda: Connection("x"), fetch=fetch, session=boom)
    st.prepare()
    v = st.open()
    assert drain(v, 1) == [None]
    assert wait_for(lambda: st.viewers == 0) and st.status()["detail"] == "等不到 scrcpy 的画面"


def test_viewer_limit(tools, monkeypatch):
    fetch, _ = fake_jar(monkeypatch, b"j")
    monkeypatch.setattr(monitor_stream, "MAX_VIEWERS", 2)
    st = monitor_stream.Streamer(lambda: Connection("x"), fetch=fetch, session=GatedSession)
    st.prepare()
    st.open(), st.open()
    with pytest.raises(monitor_stream.StreamError):
        st.open()
    st.close_all()
    for s in FakeSession.opened:
        s.feed.put(None)


def test_prepare_failure_is_reported_not_raised(tools, monkeypatch):
    def offline(url, dest):
        raise OSError("no network")
    st = monitor_stream.Streamer(lambda: Connection("x"), fetch=offline)
    st.prepare()
    assert not st.status()["ready"] and "scrcpy" in st.status()["detail"]


def _serve(streamer, tmp_path):
    paths.set_private(tmp_path / "private")
    paths.PRIVATE.mkdir(parents=True, exist_ok=True)
    httpd = monitor.ThreadingHTTPServer(("127.0.0.1", 0), monitor.make_handler(monitor.Screen(), None, streamer))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{httpd.server_address[1]}"


def test_stream_route(tools, monkeypatch, tmp_path):
    fetch, _ = fake_jar(monkeypatch, b"j")
    st = monitor_stream.Streamer(lambda: Connection("x"), fetch=fetch, session=FakeSession)
    httpd, base = _serve(st, tmp_path)
    try:
        with pytest.raises(urllib.error.HTTPError) as e:                   # 没准备好：503 + 原因，网页退回截图
            urllib.request.urlopen(base + "/api/stream", timeout=5)
        assert e.value.code == 503
        st.prepare()
        FakeSession.opened = []
        with urllib.request.urlopen(base + "/api/stream", timeout=5) as r:     # 模拟器那边放完就断：流也结束
            assert r.headers["Content-Type"] == "application/octet-stream"
            assert r.read() == b"".join(monitor_stream.frame(*p) for p in (CFG, KEY, D1))
        assert wait_for(lambda: st.viewers == 0 and FakeSession.opened[-1].closed)
        with urllib.request.urlopen(base + "/api/state", timeout=5) as r:
            assert json.load(r)["screen"]["stream"]["ready"] is True
    finally:
        httpd.shutdown()


def test_screen_pauses_capture_while_someone_watches(tmp_path):
    paths.set_private(tmp_path / "private")
    calls = []
    s = monitor.Screen(paused=lambda: True)
    s._live = lambda: calls.append(1)
    s.tick()
    assert calls == [] and s.snapshot()[1]["source"] == "none"


def test_scid_carries_the_dashboard_pid():
    a, b = monitor_stream.make_scid(4321), monitor_stream.make_scid(4321)
    assert a != b and len(a) == 8 and int(a, 16) < 1 << 31                 # 同一进程的两路流名字不同
    assert monitor_stream.scid_owner(a) == monitor_stream.scid_owner(b) == 4321
    assert monitor_stream.scid_owner(monitor_stream.make_scid(1 << 30)) == 0        # 进程号放不下：记 0，不清


def test_sweep_removes_only_forwards_of_dead_dashboards(monkeypatch):
    import os
    conn = Connection("127.0.0.1:16384")
    dead, live = monitor_stream.make_scid(4000), monitor_stream.make_scid(5000)
    mine, unknown = monitor_stream.make_scid(), monitor_stream.make_scid(1 << 30)
    listing = "\n".join([
        f"127.0.0.1:16384 tcp:1001 localabstract:scrcpy_{dead}",
        f"127.0.0.1:16384 tcp:1002 localabstract:scrcpy_{live}",
        f"127.0.0.1:16384 tcp:1003 localabstract:scrcpy_{mine}",
        f"127.0.0.1:16384 tcp:1004 localabstract:scrcpy_{unknown}",
        f"emulator-5554 tcp:1005 localabstract:scrcpy_{dead}",               # 别的设备：不动
        "127.0.0.1:16384 tcp:1006 tcp:5555",                                  # 不是 scrcpy 的转发：不动
        "127.0.0.1:16384 tcp:1007 localabstract:scrcpy_nothex!",
    ])
    calls = []

    def adb(c, *args, timeout=0):
        calls.append(args)
        return listing if args == ("forward", "--list") else ""
    monkeypatch.setattr(monitor_stream, "_adb", adb)
    n = monitor_stream.sweep_forwards(conn, alive=lambda pid: pid in (5000, os.getpid()))
    assert n == 1 and ("forward", "--remove", "tcp:1001") in calls
    assert [c for c in calls if c[:2] == ("forward", "--remove")] == [("forward", "--remove", "tcp:1001")]


def test_prepare_sweeps_and_a_failing_sweep_is_harmless(tools, monkeypatch):
    fetch, _ = fake_jar(monkeypatch, b"j")
    seen = []
    st = monitor_stream.Streamer(lambda: Connection("x"), fetch=fetch, session=FakeSession, sweep=seen.append)
    st.prepare()
    assert st.status()["ready"] and len(seen) == 1

    def boom(conn):
        raise monitor_stream.StreamError("adb 不在")
    st = monitor_stream.Streamer(lambda: Connection("x"), fetch=fetch, session=FakeSession, sweep=boom)
    st.prepare()
    assert st.status()["ready"] and st.status()["detail"] is None


def test_silent_device_ends_the_stream(monkeypatch):
    import socket
    import struct
    monkeypatch.setattr(monitor_stream, "STALL_TIMEOUT", 0.2)
    a, b = socket.socketpair()
    try:
        s = monitor_stream.Session.__new__(monitor_stream.Session)
        s.sock, s._first, s._buf = a, b"h264" + struct.pack(">QI", 1 << 62, 3) + b"cfg", bytearray()
        a.settimeout(monitor_stream.STALL_TIMEOUT)
        assert list(s.iter_packets()) == [(0, b"cfg")]                       # 之后一直没数据：结束，不挂着
    finally:
        a.close()
        b.close()


class EndlessSession(FakeSession):
    def iter_packets(self):
        yield CFG
        yield KEY
        while not self.closed:
            yield 2, b"\x00" * 65536


def test_client_that_stops_reading_is_released(tools, monkeypatch, tmp_path):
    import socket
    monkeypatch.setattr(monitor, "STREAM_WRITE_TIMEOUT", 0.5)
    fetch, _ = fake_jar(monkeypatch, b"j")
    st = monitor_stream.Streamer(lambda: Connection("x"), fetch=fetch, session=EndlessSession)
    st.prepare()
    FakeSession.opened = []
    httpd, base = _serve(st, tmp_path)
    c = socket.create_connection(("127.0.0.1", httpd.server_address[1]))
    c.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    try:
        c.sendall(b"GET /api/stream HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")   # 发了请求就不再读
        assert wait_for(lambda: FakeSession.opened)                           # 有人看：开了一路编码
        assert wait_for(lambda: st.viewers == 0 and FakeSession.opened[-1].closed)   # 写不出去：放掉；没人看了关掉编码
    finally:
        c.close()
        httpd.shutdown()
