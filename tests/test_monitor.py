"""`maapilot monitor`：只读看板的数据后端（DSH 插件在侧栏里画面板，从这里取数据）。"""
from __future__ import annotations

import json
import socket
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta

import pytest
from PIL import Image

from maapilot import paths
from maapilot.tools import monitor


def _iso(dt: datetime) -> str:
    return dt.astimezone().isoformat(timespec="seconds")


@pytest.fixture
def private(tmp_path, monkeypatch):
    paths.set_private(tmp_path / "private")
    paths.PRIVATE.mkdir(parents=True)
    yield paths.PRIVATE


def write_log(day: str, rows: list[dict]) -> None:
    paths.LOGS.mkdir(parents=True, exist_ok=True)
    (paths.LOGS / f"{day}.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows) + "坏行{\n",
                                             encoding="utf-8")


def test_recent_commands_newest_first_across_days(private):
    write_log("2026-12-10", [{"at": "2026-12-10T04:40:00+08:00", "command": "daily run", "args": {"trigger": "schedule"},
                              "ok": True, "exit": 0, "duration_s": 1500.0}])
    write_log("2026-12-11", [{"at": "2026-12-11T10:00:00+08:00", "command": "maa copilot", "args": {"url": "prts://1"},
                              "ok": False, "exit": 1, "duration_s": 12.0, "error": {"code": "battle_lost"}},
                             {"at": "2026-12-11T10:05:00+08:00", "command": "screen shot", "args": {}, "ok": True,
                              "exit": 0, "duration_s": 3.0}])
    rows = monitor.recent_commands()
    assert [r["command"] for r in rows] == ["screen shot", "maa copilot", "daily run"]
    assert rows[1]["error"] == "battle_lost" and rows[1]["args"] == "prts://1"
    assert rows[2]["args"] == "--trigger schedule"
    assert len(monitor.recent_commands(limit=2)) == 2


def test_state_shows_the_lock_holder_daily_and_goals(private, monkeypatch):
    from maapilot.crew import lock
    from maapilot.flows import daily
    now = datetime.now()
    monkeypatch.setattr(lock, "holder", lambda: {"job": "maa copilot", "step": "亲身经历", "owner": "maapilot",
                                                 "acquired_at": _iso(now), "token": "secret"})
    monkeypatch.setattr(daily, "running", lambda: {"run_id": "2026-12-11-0440", "trigger": "schedule", "pid": 1,
                                                   "started_at": _iso(now - timedelta(minutes=30)), "step": "goals"})
    paths.GOALS.write_text("# 目标\n\n## 打完悖论模拟\n- 状态：进行中\n- 对象：关卡\n- 原话：打完\n- 同意：理智\n- 花合成玉/源石：否\n",
                           encoding="utf-8")
    st = monitor.state(monitor.Screen())
    assert st["running"]["job"] == "maa copilot" and "token" not in json.dumps(st)
    assert st["daily"]["running"]["step"] == "goals" and "pid" not in st["daily"]["running"]
    assert [g["title"] for g in st["goals"]] == ["打完悖论模拟"]
    assert st["screen"]["source"] == "none" and st["commands"] == []


def test_outside_maa_process_counts_as_running(private, monkeypatch):
    from maapilot.crew import lock
    monkeypatch.setattr(lock, "holder", lambda: {"external_maa_pids": [123]})
    assert monitor.running_command()["job"].startswith("maa")


def test_screen_demo_cycles_and_falls_back_to_latest_shot(private, tmp_path):
    demo = tmp_path / "demo"
    demo.mkdir()
    for i, color in enumerate(("red", "blue")):
        Image.new("RGB", (2560, 1440), color).save(demo / f"{i}.png")
    (demo / "notes.txt").write_text("x", encoding="utf-8")
    s = monitor.Screen(demo)
    s.tick()
    first, info = s.snapshot()
    s.tick()
    second, _ = s.snapshot()
    assert info["source"] == "demo" and info["detail"] == "0.png" and first != second
    with Image.open(__import__("io").BytesIO(first)) as im:
        assert im.format == "JPEG" and im.width == monitor.FRAME_WIDTH

    s = monitor.Screen()                                       # 没有设置模拟器：退回最近一张截图
    paths.SHOTS.mkdir(parents=True)
    Image.new("RGB", (1280, 720), "green").save(paths.SHOTS / "shot.jpg")
    s.tick()
    frame, info = s.snapshot()
    assert info["source"] == "file" and frame is not None


def _serve(screen, token):
    httpd = monitor.ThreadingHTTPServer(("127.0.0.1", 0), monitor.make_handler(screen, token))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{httpd.server_address[1]}"


def _get(url):
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            return r.status, r.headers.get("Content-Type"), r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Content-Type"), e.read()


def test_server_routes_and_token(private, tmp_path):
    demo = tmp_path / "demo"
    demo.mkdir()
    Image.new("RGB", (1280, 720), "red").save(demo / "a.png")
    screen = monitor.Screen(demo)
    httpd, base = _serve(screen, None)
    try:
        code, ctype, body = _get(base + "/api/screen.jpg")
        assert code == 404                                # 还没有画面
        screen.tick()
        code, ctype, body = _get(base + "/")              # 不出网页了：只回一段说明
        assert code == 200 and ctype.startswith("application/json")
        assert json.loads(body) == {"service": "maapilot-monitor", "api": ["api/state", "api/panels", "api/events", "api/screen.jpg", "api/stream"]}
        assert _get(base + "/index.html")[0] == 404
        code, ctype, body = _get(base + "/api/state")
        assert code == 200 and json.loads(body)["screen"]["source"] == "demo"
        code, ctype, body = _get(base + "/api/screen.jpg")
        assert code == 200 and ctype == "image/jpeg" and body[:2] == b"\xff\xd8"
        assert _get(base + "/../private/config.yaml")[0] == 404
    finally:
        httpd.shutdown()
    httpd, base = _serve(screen, "s3cret")
    try:
        assert _get(base + "/api/state")[0] == 403
        assert _get(base + "/api/state?token=wrong")[0] == 403
        assert _get(base + "/api/state?token=s3cret")[0] == 200
    finally:
        httpd.shutdown()


def test_loopback_needs_no_token_but_other_hosts_do():
    assert monitor._is_loopback("127.0.0.1") and monitor._is_loopback("localhost") and monitor._is_loopback("::1")
    assert not monitor._is_loopback("0.0.0.0") and not monitor._is_loopback("192.168.1.5")


def test_busy_port_is_reported(private, capsys):
    from maapilot import cli
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen()
    try:
        code = cli.main(["monitor", "--port", str(s.getsockname()[1])])
    finally:
        s.close()
    env = json.loads(capsys.readouterr().out)
    assert code == 2 and env["error"]["code"] == "port_busy"


def test_second_server_on_the_same_port_fails(private):
    """Windows 上 HTTPServer 默认的 SO_REUSEADDR 会让第二个看板也绑上同一个端口：MonitorServer 不许。"""
    first = monitor.MonitorServer(("127.0.0.1", 0), monitor.make_handler(monitor.Screen(), None))
    try:
        with pytest.raises(OSError):
            monitor.MonitorServer(("127.0.0.1", first.server_address[1]), monitor.make_handler(monitor.Screen(), None))
    finally:
        first.server_close()


def test_busy_port_from_another_dashboard_is_reported(private, capsys):
    from maapilot import cli
    first = monitor.MonitorServer(("127.0.0.1", 0), monitor.make_handler(monitor.Screen(), None))
    try:
        code = cli.main(["monitor", "--fps", "0", "--port", str(first.server_address[1])])
    finally:
        first.server_close()
    env = json.loads(capsys.readouterr().out)
    assert code == 2 and env["error"]["code"] == "port_busy"


def _run_ui(argv):
    """在线程里跑 `maapilot monitor`，返回 (线程, 结果)；结果里放 cmd_monitor 的返回值。"""
    from maapilot import cli
    args = cli.build_parser().parse_args(["monitor", *argv])
    out: dict = {}
    t = threading.Thread(target=lambda: out.update(monitor.cmd_monitor(args)), daemon=True)
    t.start()
    return t, out


def test_idle_exit_stops_when_nobody_asks(private, tmp_path, monkeypatch):
    """--idle-exit：这么久没有请求就自己停，正常返回；中间来的请求会把闲的时间重新算。"""
    demo = tmp_path / "demo"
    demo.mkdir()
    Image.new("RGB", (64, 36), "red").save(demo / "a.png")
    monkeypatch.setattr(monitor, "IDLE_CHECK", 0.05)
    ports: list[int] = []
    real = monitor.MonitorServer.server_bind

    def bind(self):
        real(self)
        ports.append(self.server_address[1])
    monkeypatch.setattr(monitor.MonitorServer, "server_bind", bind)
    started = time.monotonic()
    t, out = _run_ui(["--demo", str(demo), "--fps", "0", "--port", "0", "--idle-exit", "1"])
    while not ports and time.monotonic() - started < 5:
        time.sleep(0.02)
    base = f"http://127.0.0.1:{ports[0]}"
    for _ in range(4):                                    # 一直有人问：2 秒多了还没停
        time.sleep(0.5)
        assert _get(base + "/api/state")[0] == 200
    assert t.is_alive()
    t.join(5)
    assert not t.is_alive() and out["stopped"] is True and out["ran_s"] >= 2.5


def test_last_daily_reads_the_newest_run_report(private):
    assert monitor.last_daily() is None
    paths.REPORTS.mkdir(parents=True)
    old = {"started_at": "2026-12-10T04:40:00+08:00", "trigger": "schedule", "ok": True, "failed": [], "lines": ["旧的"]}
    new = {"started_at": "2026-12-11T17:38:15+08:00", "trigger": "manual", "ok": False,
           "failed": [{"task": "mall"}], "lines": ["12 月 11 日 17:38 的日常跑完了，有一项没做成。"]}
    (paths.REPORTS / "2026-12-10-0440.json").write_text(json.dumps(old), encoding="utf-8")
    (paths.REPORTS / "2026-12-11-1738.json").write_text(json.dumps(new), encoding="utf-8")
    (paths.REPORTS / "notes.json").write_text("{}", encoding="utf-8")        # 不是运行的汇报
    assert monitor.last_daily() == {"at": "2026-12-11T17:38:15+08:00", "trigger": "manual", "ok": False, "failed": 1,
                               "line": "12 月 11 日 17:38 的日常跑完了，有一项没做成。"}
    assert monitor.daily_state()["last"]["trigger"] == "manual"


def _get_host(url, host=None):
    req = urllib.request.Request(url, headers={"Host": host} if host else {})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_only_loopback_host_headers_are_served(tmp_path):
    """没用口令时只认本机地址的 Host（挡住 DNS 重绑定）。"""
    paths.set_private(tmp_path / "private")
    paths.PRIVATE.mkdir(parents=True)
    httpd = monitor.MonitorServer(("127.0.0.1", 0), monitor.make_handler(monitor.Screen(), None, None))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    base = f"http://127.0.0.1:{port}"
    try:
        code, body = _get_host(base + "/api/state")
        assert code == 200 and "agent" not in json.loads(body)
        assert _get_host(base + "/api/state", host=f"localhost:{port}")[0] == 200
        assert _get_host(base + "/api/state", host=f"evil.example:{port}")[0] == 403
        assert _get_host(base + "/", host="evil.example")[0] == 403
    finally:
        httpd.shutdown()


def test_host_name_parsing():
    assert monitor._host_name("127.0.0.1:8790") == "127.0.0.1"
    assert monitor._host_name("[::1]:8790") == "[::1]"
    assert monitor._host_name("LOCALHOST") == "localhost"
    assert monitor._host_name(None) == ""


def test_follow_config_switches_when_the_emulator_changes(monkeypatch):
    from maapilot import config
    from maapilot.crew import device
    addr = ["127.0.0.1:16384"]
    monkeypatch.setattr(config, "connection", lambda: device.Connection(address=addr[0]))
    monkeypatch.setattr(device, "_current", None)
    assert monitor.follow_config() is True
    assert monitor.follow_config() is False
    addr[0] = "127.0.0.1:5555"
    assert monitor.follow_config() is True
    assert device.current().address == "127.0.0.1:5555"


def test_watch_emulator_reconnects_screen_and_stream(monkeypatch):
    import threading
    seen = []
    flips = iter([True, False])
    stop = threading.Event()

    def follow():
        try:
            return next(flips)
        except StopIteration:
            stop.set()
            return False
    monkeypatch.setattr(monitor, "follow_config", follow)
    screen = type("S", (), {"reconnect": lambda self: seen.append("screen")})()
    streamer = type("T", (), {"restart": lambda self: seen.append("stream")})()
    monitor.watch_emulator(screen, streamer, stop, every=0.001)
    assert seen == ["screen", "stream"]


def test_stream_restart_only_when_running():
    from maapilot.tools.monitor_stream import Streamer
    s = Streamer(lambda: None)
    s.restart()
    assert s._restart is False
    s._thread = object()
    s.restart()
    assert s._restart is True


# --- 要用户处理的事（提示条）、目标进度 ---------------------------------------------------------------------------------

def _alerts_env(monkeypatch, *, stop=None, open_=None, running=None, low=None, goals_=(), news=None, update=None):
    from maapilot.flows import daily, goals
    from maapilot.tools import doctor, guard
    monkeypatch.setattr(guard, "stopped", lambda: stop)
    monkeypatch.setattr(daily, "open_brief", lambda: open_)
    monkeypatch.setattr(daily, "running", lambda: running)
    monkeypatch.setattr(doctor, "low_integrity_brief", lambda: low)
    monkeypatch.setattr(goals, "active_goals", lambda: list(goals_))
    monkeypatch.setattr(doctor, "news_brief", lambda: news)
    monkeypatch.setattr(doctor, "update_brief", lambda: update)


def test_alerts_nothing_to_do(private, monkeypatch):
    _alerts_env(monkeypatch)
    assert monitor.alerts() == []


def test_alerts_daily_handoff_and_open(private, monkeypatch):
    paths.REPORTS.mkdir(parents=True)
    (paths.REPORTS / "2026-12-12-0440.json").write_text(json.dumps({"handoff": {"task": "infrast", "error": "x"}}),
                                                       encoding="utf-8")
    _alerts_env(monkeypatch, open_={"run_id": "20261212-0440", "stale": False})
    [a] = monitor.alerts()
    assert a["kind"] == "handoff" and a["text"] == "日常停在「基建」，还没接着跑" and "基建" in a["ask"]
    _alerts_env(monkeypatch, open_={"run_id": "20261212-0500", "stale": True})
    [a] = monitor.alerts()
    assert a["kind"] == "daily_open" and "超过 6 小时" in a["text"]
    _alerts_env(monkeypatch, open_={"run_id": "20261212-0500"}, running={"run_id": "20261212-0500"})
    assert monitor.alerts() == []                                   # 还在跑：不算要处理


def test_alerts_guard_and_low_integrity(private, monkeypatch):
    _alerts_env(monkeypatch, stop={"unexplained": {"orundum": -600}}, open_={"run_id": "20261212-0440"},
                low={"folder": True})
    kinds = [a["kind"] for a in monitor.alerts()]
    assert kinds == ["guard", "low_integrity"]                      # 对账停机时不再另说"没收尾"
    assert all("orundum" not in a["text"] and "guard" not in a["text"] for a in monitor.alerts())


def test_state_carries_alerts(private, monkeypatch):
    _alerts_env(monkeypatch, stop={"x": 1})
    assert [a["kind"] for a in monitor.state(monitor.Screen())["alerts"]] == ["guard"]


def test_goal_progress_operator(monkeypatch):
    from maapilot.flows import goals
    from maapilot.tools import calc
    monkeypatch.setattr(calc, "need", lambda *a, **k: {"short": {"items": [{"name": "a"}, {"name": "b"}]}})
    monkeypatch.setattr(goals, "verify", lambda o: {
        "box_at": "t", "why": [], "current": {"elite": 2, "level": 40, "skill_level": 7, "skills": [{"index": 3, "mastery": 1}]},
        "short": [{"part": "技能3专精", "target": "专3", "current": "专1"}]})
    p = monitor._goal_progress("干员 遥 → 精2 80级，技能 7级，技能3 专3")
    assert p["total"] == 3 + 7 + 3 and p["done"] == 2.5 + 7 + 1
    assert p["gap"] == "技能3专精 专1→专3" and p["materials_short"] == 2
    monkeypatch.setattr(goals, "verify", lambda o: {"box_at": "t", "why": ["快照里没有技能3的专精"], "short": [],
                                                    "current": {"elite": 2, "level": 80}})
    p = monitor._goal_progress("干员 遥 → 技能3 专3")
    assert p["done"] is None and p["total"] is None                 # 快照里没有专精：不说完成度，不当成 0
    assert p["unknown"] == "技能3专精"
    # 没到精2（或技能没到 7 级）时专精、模组一定是 0：不用读也知道
    monkeypatch.setattr(goals, "verify", lambda o: {"box_at": "t", "why": ["快照里没有技能3的专精"], "short": [],
                                                    "current": {"elite": 0, "level": 1}})
    p = monitor._goal_progress("干员 遥 → 技能3 专3")
    assert (p["done"], p["total"], p["unknown"]) == (0, 3, None)
    assert p["gap"] == "技能3专精 专0→专3"
    monkeypatch.setattr(goals, "verify", lambda o: {"box_at": "t", "why": [], "short": [],
                                                    "current": {"elite": 2, "level": 30, "skill_level": 4}})
    assert monitor._goal_progress("干员 遥 → 技能3 专3")["done"] == 0
    monkeypatch.setattr(goals, "verify", lambda o: {"why": ["还没有干员识别的快照"], "short": [], "current": {}})
    assert monitor._goal_progress("干员 遥 → 技能3 专3") is None
    assert monitor._goal_progress("活动 星星不愿入睡") is None
    assert monitor._goal_progress(None) is None


def test_goal_progress_material(private, monkeypatch):
    from maapilot.flows import goals
    from maapilot.tools import panels
    monkeypatch.setattr(goals, "verify", lambda o: {"verified": False, "short": [{"name": "聚合剂", "count": 6}]})
    monkeypatch.setattr(panels, "_item_id", lambda name: "30115")
    assert monitor._goal_progress("材料 聚合剂 × 10") is None           # 没有仓库快照
    paths.STATE.mkdir(parents=True)
    (paths.STATE / "depot.json").write_text(json.dumps({"at": "t", "items": {"30115": 4}}), encoding="utf-8")
    assert monitor._goal_progress("材料 聚合剂 × 10") == {
        "done": 4, "total": 10, "gap": "聚合剂 4/10", "materials_short": 1, "unknown": None}


def test_goal_progress_is_cached_until_snapshots_change(private, monkeypatch):
    calls = []
    monkeypatch.setattr(monitor, "_goal_progress", lambda o: calls.append(o) or {"done": 1})
    monitor._PROGRESS_CACHE.clear()
    monitor.goal_progress("干员 遥 → 精2")
    monitor.goal_progress("干员 遥 → 精2")
    assert len(calls) == 1
    paths.STATE.mkdir(parents=True, exist_ok=True)
    (paths.STATE / "box.json").write_text("{}", encoding="utf-8")
    monitor.goal_progress("干员 遥 → 精2")
    assert len(calls) == 2


def test_alerts_things_worth_knowing(private, monkeypatch):
    _alerts_env(monkeypatch, stop={"x": 1}, news={"due": ["a"]}, update={"due": ["maapilot"]},
                goals_=[{"title": "换完商店", "days_left": 2.6}, {"title": "今天的", "days_left": 0.4},
                        {"title": "还早", "days_left": 9}, {"title": "没期限", "days_left": None}])
    got = monitor.alerts()
    assert [(a["kind"], a["level"]) for a in got] == [("guard", "warn"), ("goal_due", "info"), ("goal_due", "info"),
                                                      ("news", "info"), ("update", "info")]
    assert [a["text"] for a in got[1:3]] == ["目标「换完商店」还剩 2 天", "目标「今天的」今天到期"]
    _alerts_env(monkeypatch, news={"due": []}, update={"due": [], "lost": True})
    assert monitor.alerts() == []


def test_offline_frame_cache(private, monkeypatch):
    screen = monitor.Screen(interval=0)
    monkeypatch.setattr(screen, "_live", lambda: None)
    calls = []
    monkeypatch.setattr(monitor, "_encode_file", lambda path: calls.append(path) or path.read_bytes())
    paths.SHOTS.mkdir(parents=True)
    shot = paths.SHOTS / "old.PNG"
    shot.write_bytes(b"old")

    def capture():
        screen.tick()
        return screen.snapshot()

    first = capture()
    assert first[0] == b"old" and first[1]["source"] == "file"
    assert capture() == first and calls == [shot]
    shot.write_bytes(b"changed")
    assert capture()[0] == b"changed"
    screen.reconnect()
    assert capture()[0] == b"changed" and len(calls) == 3
    shot.unlink()
    assert capture()[1]["source"] == "none"
    paths.DEBUG_DIR.mkdir(parents=True, exist_ok=True)
    other = paths.DEBUG_DIR / "new.jpg"
    other.write_bytes(b"new")
    assert capture()[0] == b"new" and calls[-1] == other


def test_poll_samples_expire_independently(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from maapilot.tools import panels

    clock = SimpleNamespace(now=0)
    clock.monotonic = lambda: clock.now
    monkeypatch.setattr(monitor, "time", clock)
    monkeypatch.setattr(monitor, "state", lambda *_: {"screen": {}, "now": clock.now})
    monkeypatch.setattr(panels, "api", lambda: {"now": clock.now})
    handler = monitor.make_handler(monitor.Screen(), None)

    def poll(endpoint):
        request = handler.__new__(handler)  # 只测分派和采样，不开端口
        request.headers = {"Host": "localhost"}
        request.path = "/api/" + endpoint
        replies = []
        request._send = lambda code, body, mime: replies.append(json.loads(body))
        request.do_GET()
        return replies[0]["now"]

    assert poll("state") == poll("panels") == 0
    clock.now = 0.5
    assert poll("state") == poll("panels") == 0
    # 同一服务新开的推送连接也应复用轮询样本；只运行一轮。
    stream = Mock(server=SimpleNamespace(closing=False))
    clock.sleep = lambda _: setattr(stream.server, "closing", True)
    handler._events(stream)
    assert [json.loads(call.args[0].splitlines()[1][6:])["now"]
            for call in stream.wfile.write.call_args_list] == [0, 0]
    clock.now = monitor.EVENTS_STATE_EVERY
    assert poll("state") == clock.now and poll("panels") == 0
    clock.now = monitor.EVENTS_PANELS_EVERY
    assert poll("state") == poll("panels") == clock.now


def test_events_push_state_and_panels_then_only_changes(private, tmp_path, monkeypatch):
    _alerts_env(monkeypatch)
    monkeypatch.setattr(monitor, "EVENTS_STATE_EVERY", 0.05)
    monkeypatch.setattr(monitor, "EVENTS_PANELS_EVERY", 0.05)
    monkeypatch.setattr(monitor, "EVENTS_PING_EVERY", 0.2)
    httpd, base = _serve(monitor.Screen(tmp_path), None)
    try:
        r = urllib.request.urlopen(base + "/api/events", timeout=5)
        assert r.headers.get("Content-Type").startswith("text/event-stream")

        def event():
            name, data = None, None
            while True:
                line = r.readline().decode("utf-8").rstrip("\n")
                if line.startswith("event: "):
                    name = line[7:]
                elif line.startswith("data: "):
                    data = json.loads(line[6:])
                elif not line and name:
                    return name, data
        first = [event(), event()]
        assert [n for n, _ in first] == ["state", "panels"]
        assert first[0][1]["alerts"] == [] and "builtin" in first[1][1]
        assert event()[0] == "ping"                                 # 没变化：只有保活，不重发
        _alerts_env(monkeypatch, stop={"x": 1})
        name, data = event()
        while name == "ping":
            name, data = event()
        assert name == "state" and data["alerts"][0]["kind"] == "guard"
        httpd.closing = True                                        # 看板要停：推送自己收
        assert r.read() is not None
    finally:
        httpd.shutdown()
