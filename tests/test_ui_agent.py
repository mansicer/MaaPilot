"""看板右侧的 agent（后台的 DSH 网页版）与看板的 Host 检查。不真的起 DSH。"""
import io
import threading
import urllib.error
import urllib.request

from maapilot import paths
from maapilot.tools import ui, ui_agent


class Blocking:
    """像还开着的管道：给完这几行就一直等，直到 close()。"""
    def __init__(self, lines):
        self.lines, self.closed = lines, threading.Event()

    def __iter__(self):
        for line in self.lines:
            yield line + "\n"
        self.closed.wait(10)


class FakeProc:
    def __init__(self, lines, keep_open=False):
        self.stdout = Blocking(lines) if keep_open else io.StringIO("".join(line + "\n" for line in lines))
        self.killed = False

    def poll(self):
        return 0 if self.killed else None


def spawner(lines, seen=None, keep_open=False):
    def spawn(argv, **kw):
        if seen is not None:
            seen.append((argv, kw))
        return FakeProc(lines, keep_open)
    return spawn


def test_ready_when_dsh_prints_its_url(tmp_path, monkeypatch):
    seen = []
    a = ui_agent.DshWeb(program="dsh", cwd=tmp_path, spawn=spawner(["booting…", "dsh web: http://127.0.0.1:7193/?token=abc"], seen, keep_open=True))
    def kill(p, grace_s):
        p.killed = True
        p.stdout.closed.set()
    monkeypatch.setattr(ui_agent.procs, "kill_tree", kill)
    a.start()
    assert a.wait(5)
    assert a.status() == {"kind": "dsh", "state": "ready", "url": "http://127.0.0.1:7193/?token=abc", "detail": None}
    a.stop()
    assert a.status()["state"] == "stopped"
    assert seen[0][0] == ["dsh", "web", "--no-open", "--port", "0"] and seen[0][1]["cwd"] == str(tmp_path)


def test_url_must_be_local():
    assert ui_agent.URL_RE.search("dsh web: http://127.0.0.1:7193/?token=x").group(1) == "http://127.0.0.1:7193/?token=x"
    assert ui_agent.URL_RE.search("dsh web: http://10.0.0.7:7193/?token=x") is None


def test_exit_before_url_is_a_failure(tmp_path):
    a = ui_agent.DshWeb(program="dsh", cwd=tmp_path, spawn=spawner(["Error: profile web is broken"]))
    a.start()
    assert a.wait(5)
    st = a.status()
    assert st["state"] == "failed" and st["url"] is None and "profile web is broken" in st["detail"]


def test_not_installed(tmp_path):
    a = ui_agent.DshWeb(program="", cwd=tmp_path)
    a.start()
    assert a.status()["state"] == "off" and "DSH" in a.status()["detail"]


def test_spawn_error_is_reported(tmp_path):
    def boom(argv, **kw):
        raise OSError("not executable")
    a = ui_agent.DshWeb(program="dsh", cwd=tmp_path, spawn=boom)
    a.start()
    assert a.status()["state"] == "failed" and "not executable" in a.status()["detail"]


class ReadyAgent:
    def status(self):
        return {"kind": "dsh", "state": "ready", "url": "http://127.0.0.1:7193/?token=secret", "detail": None}


def _get(url, host=None):
    req = urllib.request.Request(url, headers={"Host": host} if host else {})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_state_carries_agent_and_host_is_checked(tmp_path):
    paths.set_private(tmp_path / "private")
    paths.PRIVATE.mkdir(parents=True)
    httpd = ui.ThreadingHTTPServer(("127.0.0.1", 0), ui.make_handler(ui.Screen(), None, None, ReadyAgent()))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    base = f"http://127.0.0.1:{port}"
    try:
        code, body = _get(base + "/api/state")
        assert code == 200 and b"token=secret" in body
        assert _get(base + "/api/state", host=f"localhost:{port}")[0] == 200
        assert _get(base + "/api/state", host=f"evil.example:{port}")[0] == 403     # DNS 重绑定
        assert _get(base + "/", host="evil.example")[0] == 403
    finally:
        httpd.shutdown()


def test_host_name_parsing():
    assert ui._host_name("127.0.0.1:8790") == "127.0.0.1"
    assert ui._host_name("[::1]:8790") == "[::1]"
    assert ui._host_name("LOCALHOST") == "localhost"
    assert ui._host_name(None) == ""
