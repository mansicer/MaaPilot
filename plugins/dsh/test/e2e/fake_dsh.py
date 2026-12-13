"""假的 DSH 外壳，给 tests/test_dsh_e2e.py 用：一个本地服务器，出 index.html（最小的宿主页面）、DSH 自带的 React、
本仓库的 plugins/dsh/lib/client.js，并按 FakeDsh 上的数据回答界面要的 /maapilot/api/* 和 /maapilot/_dsh/*。

手动看界面：python plugins/dsh/test/e2e/fake_dsh.py（打印地址，Ctrl+C 结束）。不连模拟器、不读 private/。
"""
from __future__ import annotations

import io
import json
import os
import shutil
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
CLIENT_JS = HERE.parent.parent / "lib" / "client.js"
REACT_ENV = "MAAPILOT_E2E_REACT_DIR"
REACT_PACKAGE = "@deepseek-ai/dsh-client-ui-react"
REACT_FILES = ("client.rolldown-runtime.js", "client.react.js", "client.react-dom.js", "client.react-dom-client.js")


def find_react_dir() -> Path | None:
    """DSH 自带的 React 在哪（@deepseek-ai/dsh-client-ui-react 的 lib/）：环境变量指定的，或本机全局装的 DSH 里的。找不到回 None。"""
    seen: list[Path] = []
    if os.environ.get(REACT_ENV):
        seen.append(Path(os.environ[REACT_ENV]))
    roots: list[Path] = []
    dsh = shutil.which("dsh")
    if dsh:
        roots += [Path(dsh).resolve().parent / "node_modules", Path(dsh).resolve().parent.parent / "lib" / "node_modules"]
    if os.environ.get("APPDATA"):
        roots.append(Path(os.environ["APPDATA"]) / "npm" / "node_modules")
    roots += [Path("/usr/local/lib/node_modules"), Path("/usr/lib/node_modules"), Path("/opt/homebrew/lib/node_modules")]
    for root in roots:
        seen.append(root / "@deepseek-ai" / "dsh" / "node_modules" / REACT_PACKAGE / "lib")
        seen.append(root / REACT_PACKAGE / "lib")
    for d in seen:
        if all((d / name).is_file() for name in REACT_FILES):
            return d
    return None


def screen_jpeg(text: str = "") -> bytes:
    """一张 320×180 的小图，当作游戏画面。"""
    from PIL import Image, ImageDraw

    im = Image.new("RGB", (320, 180), (24, 60, 110))
    d = ImageDraw.Draw(im)
    d.rectangle((20, 20, 300, 160), outline=(240, 200, 60), width=3)
    if text:
        d.text((30, 30), text, fill=(255, 255, 255))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=70)
    return buf.getvalue()


def _iso(minutes_ago: float = 0) -> str:
    return (datetime.now().astimezone() - timedelta(minutes=minutes_ago)).isoformat(timespec="seconds")


def default_state() -> dict:
    """/api/state 的一份样例（格式见 plugins/dsh/README.md）。"""
    return {
        "now": _iso(), "version": "0.0.0-e2e", "running": None,
        "daily": {"running": None, "open": False, "last": {"at": _iso(90), "ok": True, "failed": 0}},
        "goals": [
            {"title": "遥 精英2", "status": "进行中", "days_left": 3,
             "progress": {"done": 1, "total": 4, "gap": "精英化 1→2", "materials_short": 2}},
            {"title": "打通 14-21", "status": "进行中", "days_left": None, "progress": None},
        ],
        "alerts": [],
        "commands": [
            {"command": "maa fight", "args": "1-7 --times 3", "at": _iso(20), "ok": True, "duration_s": 95},
            {"command": "op upgrade", "args": "遥 --level 60", "at": _iso(40), "ok": False, "duration_s": 12},
        ],
        "screen": {"source": "live", "at": _iso(), "detail": "", "stream": {"ready": True}},
    }


def default_panels() -> dict:
    """/api/panels 的一份样例。"""
    return {
        "builtin": {
            "sanity": {"current": 210, "max": 210, "at": _iso(5), "full_at": None,
                       "annihilation": {"orundum": 1200, "cap": 1800, "runs": 3, "capped": False, "week": "2026-W50"}},
            "events": {"at": _iso(60), "items": [{"title": "测试活动·假日", "start": _iso(60 * 24), "end": None, "kind": "event"}]},
        },
        "custom": [{"id": "stock", "title": "库存速览", "rows": [{"label": "龙门币", "value": "123 万"}, {"label": "芯片", "value": None}],
                    "ask": "帮我看看库存够不够"}],
    }


def default_schedules() -> dict:
    return {"available": True, "items": [{"status": "active", "kind": "daily", "time": "04:40"}]}


class FakeDsh:
    """服务器和它回答用的数据。测试直接改 state / panels / schedules / backend（下一次轮询生效）。"""

    def __init__(self, react_dir: Path, client_js: Path = CLIENT_JS):
        self.react_dir = Path(react_dir)
        self.client_js = Path(client_js)
        self.lock = threading.Lock()
        self.requests: list[str] = []       # 收到过的路径（不带查询串）
        self.jpeg = screen_jpeg("fake screen")
        self.server: ThreadingHTTPServer | None = None
        self.reset()

    def reset(self) -> None:
        with self.lock:
            self.state = default_state()
            self.panels = default_panels()
            self.schedules = default_schedules()
            self.backend = "up"             # up / down（没启动、也启动不了）/ starting（正在启动）
            self.push = False               # True：/api/events 推送 state、panels（变了才发）；False：404，界面走轮询
            self.requests.clear()

    def count(self, path: str) -> int:
        with self.lock:
            return self.requests.count(path)

    def start(self) -> str:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):       # 不往测试输出里打访问日志
                pass

            def _send(self, status: int, body: bytes, ctype: str) -> None:
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def _json(self, obj, status: int = 200) -> None:
                self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

            def do_GET(self) -> None:
                path = self.path.split("?", 1)[0]
                with fake.lock:
                    fake.requests.append(path)
                    backend = fake.backend
                    state, panels, schedules = (json.loads(json.dumps(x)) for x in (fake.state, fake.panels, fake.schedules))
                try:
                    if path in ("/", "/index.html"):
                        return self._send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
                    if path == "/plugin/client.js":
                        return self._send(200, fake.client_js.read_bytes(), "text/javascript; charset=utf-8")
                    if path.startswith("/react/") and path[7:] in REACT_FILES:
                        return self._send(200, (fake.react_dir / path[7:]).read_bytes(), "text/javascript; charset=utf-8")
                    if path == "/maapilot/_dsh/backend":
                        detail = {"up": "", "down": "没有配置启动命令", "starting": "正在启动"}[backend]
                        return self._json({"state": backend, "launchable": backend == "starting", "detail": detail})
                    if path == "/maapilot/_dsh/schedules":
                        return self._json(schedules)
                    if path.startswith("/maapilot/api/"):
                        name = path[len("/maapilot/api/"):]
                        if name == "events":
                            if not fake.push or backend != "up":   # 没有推送：界面应当退回轮询
                                return self._json({"error": "not_found"}, 404)
                            return self._events()
                        if backend != "up":
                            return self._json({"error": backend, "detail": "fake backend is " + backend}, 503)
                        if name == "state":
                            return self._json(state)
                        if name == "panels":
                            return self._json(panels)
                        if name == "screen.jpg":
                            return self._send(200, fake.jpeg, "image/jpeg")
                        if name == "stream":            # 视频开不了：界面走截图
                            return self._send(503, b"fake shell has no video", "text/plain; charset=utf-8")
                    return self._json({"error": "not_found"}, 404)
                except (BrokenPipeError, ConnectionError):      # 页面关了、请求被取消
                    pass

            def _events(self) -> None:
                """和真后端一样：连上时 state、panels 各发一次，之后变了才发；推送关了 / 后端不在了就断开。"""
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True                # 这个处理函数返回 = 推送断开
                last: dict = {}
                while True:
                    with fake.lock:
                        if not fake.push or fake.backend != "up":
                            return
                        now = {"state": json.dumps(fake.state, ensure_ascii=False),
                               "panels": json.dumps(fake.panels, ensure_ascii=False)}
                    for name, body in now.items():
                        if last.get(name) != body:
                            last[name] = body
                            self.wfile.write(f"event: {name}\ndata: {body}\n\n".encode())
                    self.wfile.write(b"event: ping\ndata: {}\n\n")
                    self.wfile.flush()
                    time.sleep(0.1)

            do_HEAD = do_GET

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, name="fake-dsh", daemon=True).start()
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def stop(self) -> None:
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None


if __name__ == "__main__":
    import time

    react = find_react_dir()
    if react is None:
        raise SystemExit(f"找不到 DSH 自带的 React（{REACT_PACKAGE}）：装 DSH，或把 {REACT_ENV} 设成它的 lib 目录")
    fake_dsh = FakeDsh(react)
    fake_dsh.state["alerts"] = [{"kind": "handoff", "text": "日常停在公开招募，等你处理", "ask": "日常停下了，帮我看看怎么回事"}]
    print(fake_dsh.start() + "/?w=420&h=900")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        fake_dsh.stop()
