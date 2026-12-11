"""`maapilot ui`：只读看板的数据和网页服务。"""
from __future__ import annotations

import json
import socket
import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta

import pytest
from PIL import Image

from maapilot import paths
from maapilot.tools import ui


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
    rows = ui.recent_commands()
    assert [r["command"] for r in rows] == ["screen shot", "maa copilot", "daily run"]
    assert rows[1]["error"] == "battle_lost" and rows[1]["args"] == "prts://1"
    assert rows[2]["args"] == "--trigger schedule"
    assert len(ui.recent_commands(limit=2)) == 2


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
    st = ui.state(ui.Screen())
    assert st["running"]["job"] == "maa copilot" and "token" not in json.dumps(st)
    assert st["daily"]["running"]["step"] == "goals" and "pid" not in st["daily"]["running"]
    assert [g["title"] for g in st["goals"]] == ["打完悖论模拟"]
    assert st["screen"]["source"] == "none" and st["commands"] == []


def test_outside_maa_process_counts_as_running(private, monkeypatch):
    from maapilot.crew import lock
    monkeypatch.setattr(lock, "holder", lambda: {"external_maa_pids": [123]})
    assert ui.running_command()["job"].startswith("maa")


def test_screen_demo_cycles_and_falls_back_to_latest_shot(private, tmp_path):
    demo = tmp_path / "demo"
    demo.mkdir()
    for i, color in enumerate(("red", "blue")):
        Image.new("RGB", (2560, 1440), color).save(demo / f"{i}.png")
    (demo / "notes.txt").write_text("x", encoding="utf-8")
    s = ui.Screen(demo)
    s.tick()
    first, info = s.snapshot()
    s.tick()
    second, _ = s.snapshot()
    assert info["source"] == "demo" and info["detail"] == "0.png" and first != second
    with Image.open(__import__("io").BytesIO(first)) as im:
        assert im.format == "JPEG" and im.width == ui.FRAME_WIDTH

    s = ui.Screen()                                       # 没有设置模拟器：退回最近一张截图
    paths.SHOTS.mkdir(parents=True)
    Image.new("RGB", (1280, 720), "green").save(paths.SHOTS / "shot.jpg")
    s.tick()
    frame, info = s.snapshot()
    assert info["source"] == "file" and frame is not None


def _serve(screen, token):
    httpd = ui.ThreadingHTTPServer(("127.0.0.1", 0), ui.make_handler(screen, token))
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
    screen = ui.Screen(demo)
    httpd, base = _serve(screen, None)
    try:
        code, ctype, body = _get(base + "/api/screen.jpg")
        assert code == 404                                # 还没有画面
        screen.tick()
        code, ctype, body = _get(base + "/")
        assert code == 200 and ctype.startswith("text/html") and "MaaPilot 看板".encode() in body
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
    assert ui._is_loopback("127.0.0.1") and ui._is_loopback("localhost") and ui._is_loopback("::1")
    assert not ui._is_loopback("0.0.0.0") and not ui._is_loopback("192.168.1.5")


def test_busy_port_is_reported(private, capsys):
    from maapilot import cli
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen()
    try:
        code = cli.main(["ui", "--port", str(s.getsockname()[1])])
    finally:
        s.close()
    env = json.loads(capsys.readouterr().out)
    assert code == 2 and env["error"]["code"] == "port_busy"
