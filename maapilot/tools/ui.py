"""`maapilot ui`：只读看板（原型）。在本机起一个网页服务，浏览器里看：游戏画面、正在跑的命令、最近的命令、日常进度、进行中的目标。

只读：不点、不改任何东西，也不拿模拟器的锁。画面首选视频流（`ui_stream`：scrcpy 的服务端在模拟器里编 H.264，
不开控制通道，每秒 10 帧）；浏览器解不了视频（不是本机地址打开时浏览器不给 WebCodecs）、服务端取不到时退回截图：
只读连接截图（`Game(readonly=True)`：不在设备上起输入服务，和 `screen shot` 一样，日常在跑时也能截），
有人在看视频流时暂停截图；连不上模拟器时退回最近一张截图文件。`--demo <文件夹>` 循环播放一个文件夹里的截图（开发、演示用）。

右侧是 agent（`ui_agent`：后台起的 DSH 网页版，嵌在看板里）：用户在看板里直接和 agent 对话、让它干活；
没装 DSH、起不来时右侧照旧是最近的命令。看板本身还是只读，操作游戏的是 agent（照旧通过 maapilot 命令）。

默认只监听本机（127.0.0.1），不用口令，但只认本机地址的 Host（挡住 DNS 重绑定：别的网站借本机地址读看板和 agent 的口令）。`--host` 改成别的地址时自动生成一个口令，地址里带着它才能看
（看板上有游戏画面、目标原话，不能谁都能看）。

数据都从现有的文件读：
- 正在跑的命令：模拟器锁（private/lock.json）的持有者；
- 最近的命令：命令记录（private/log/<日期>.jsonl）；
- 日常：正在跑的日常（标记里的当前步骤）、没收尾的日常；
- 目标：private/goals.md 里进行中的。
"""
from __future__ import annotations

import io
import ipaddress
import json
import secrets
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from maapilot import paths
from maapilot.cliutil import BAD_REQUEST, CliError

PAGE = Path(__file__).resolve().parent.parent / "ui" / "index.html"
DEFAULT_PORT = 8790
JOURNAL_ROWS = 60
FRAME_INTERVAL = 1.0                      # 每秒截一张
RECONNECT_AFTER = 10.0                    # 连不上模拟器时，隔这么久再试
IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png")
JPEG_QUALITY = 80
FRAME_WIDTH = 1280


# --- 画面 ----------------------------------------------------------------------------------

class Screen:
    """后台线程不停地取最新一帧，存成 JPEG 字节。source：live（模拟器）/ file（最近的截图文件）/ demo / none。"""

    def __init__(self, demo: Path | None = None, interval: float = FRAME_INTERVAL, paused=lambda: False):
        self.demo = sorted(p for p in demo.iterdir() if p.suffix.lower() in IMAGE_SUFFIXES) if demo else None
        self.interval = interval
        self.frame: bytes | None = None
        self.source = "none"
        self.at: str | None = None
        self.detail: str | None = None
        self._game = None
        self._next_try = 0.0
        self._i = 0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._paused = paused                   # () → True：有人在看视频流，不用截图（省模拟器的 CPU）

    def start(self) -> None:
        threading.Thread(target=self._loop, name="ui-screen", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def snapshot(self) -> tuple[bytes | None, dict]:
        with self._lock:
            return self.frame, {"source": self.source, "at": self.at, "detail": self.detail}

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as e:                      # noqa: BLE001 - 画面取不到不影响看板别的部分
                with self._lock:
                    self.detail = f"{type(e).__name__}: {e}"
            self._stop.wait(self.interval)

    def tick(self) -> None:
        if self.demo is not None:
            if not self.demo:
                self._set(None, "demo", "演示文件夹里没有图片")
                return
            p = self.demo[self._i % len(self.demo)]
            self._i += 1
            self._set(_encode_file(p), "demo", p.name)
            return
        if self._paused():
            return
        img = self._live()
        if img is not None:
            self._set(_encode_array(img), "live", None)
            return
        shot = latest_shot()
        if shot is not None:
            self._set(_encode_file(shot), "file", shot.name)
        else:
            self._set(None, "none", self.detail)

    def _live(self):
        """模拟器上的一帧；连不上 → None（隔 RECONNECT_AFTER 秒再试）。"""
        if self._game is None:
            if time.monotonic() < self._next_try:
                return None
            self._next_try = time.monotonic() + RECONNECT_AFTER
            try:
                from maapilot import config
                if not ((config.raw() or {}).get("emulator") or {}).get("address"):
                    self.detail = "还没设置模拟器"
                    return None
                from maapilot.crew.core import Game
                from maapilot.tools import common
                common.ensure_device()                  # 按 config.yaml 设好连接（不经 cliutil.device()，没人替我们设）
                self._game = Game(debug=False, ocr=False, readonly=True)
            except Exception as e:                      # noqa: BLE001 - 没装、没开模拟器
                self.detail = f"连不上模拟器：{e}"
                return None
        try:
            return self._game.screencap()
        except Exception as e:                          # noqa: BLE001 - 模拟器关了：下次重连
            self._game = None
            self.detail = f"截图失败：{e}"
            return None

    def _set(self, frame: bytes | None, source: str, detail: str | None) -> None:
        with self._lock:
            if frame is not None:
                self.frame = frame
                self.at = datetime.now().astimezone().isoformat(timespec="seconds")
            self.source = source
            self.detail = detail


def latest_shot() -> Path | None:
    """最近的一张截图（`screen shot` 存的、失败取证存的）。"""
    found: list[Path] = []
    for d in (paths.SHOTS, paths.DEBUG_DIR):
        try:
            found += [p for p in d.iterdir() if p.suffix.lower() in IMAGE_SUFFIXES and p.is_file()]
        except OSError:
            continue
    return max(found, key=lambda p: p.stat().st_mtime) if found else None


def _encode_image(im) -> bytes:
    if im.width > FRAME_WIDTH:
        im = im.resize((FRAME_WIDTH, round(im.height * FRAME_WIDTH / im.width)))
    buf = io.BytesIO()
    im.convert("RGB").save(buf, "JPEG", quality=JPEG_QUALITY)
    return buf.getvalue()


def _encode_array(img) -> bytes:
    from PIL import Image
    return _encode_image(Image.fromarray(img[:, :, ::-1]))


def _encode_file(p: Path) -> bytes:
    from PIL import Image
    with Image.open(p) as im:
        return _encode_image(im)


# --- 状态 ----------------------------------------------------------------------------------

def _safe(fn, default=None):
    try:
        return fn()
    except Exception:                                   # noqa: BLE001 - 一项读不到不影响别的
        return default


def recent_commands(limit: int = JOURNAL_ROWS) -> list[dict]:
    """最近的命令记录（新的在前），从最近几天的 private/log/<日期>.jsonl 里取。"""
    rows: list[dict] = []
    try:
        files = sorted(paths.LOGS.glob("????-??-??.jsonl"), reverse=True)
    except OSError:
        return rows
    for f in files:
        try:
            lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for ln in reversed(lines):
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if isinstance(r, dict) and r.get("command"):
                rows.append(_row(r))
                if len(rows) >= limit:
                    return rows
    return rows


def _row(r: dict) -> dict:
    err = r.get("error")
    code = err.get("code") if isinstance(err, dict) else (err if isinstance(err, str) else None)
    return {"at": r.get("at"), "command": r.get("command"), "args": _args_text(r.get("args")),
            "ok": r.get("ok"), "exit": r.get("exit"), "duration_s": r.get("duration_s"),
            "error": code or r.get("code"), "run_id": r.get("run_id")}


def _args_text(args) -> str:
    if not isinstance(args, dict):
        return ""
    parts = []
    for k, v in args.items():
        if k in ("command", "func", "group", "sub"):
            continue
        v = " ".join(map(str, v)) if isinstance(v, list) else v
        parts.append(str(v) if k in ("stage", "name", "target", "item", "title", "url") else f"--{k.replace('_', '-')} {v}")
    text = " ".join(parts)
    return text[:120] + ("…" if len(text) > 120 else "")


def running_command() -> dict | None:
    """正在用模拟器的命令（锁的持有者）：{job, step, owner, since}；没有 → None。"""
    from maapilot.crew import lock
    d = lock.holder()
    if not d:
        return None
    if d.get("external_maa_pids"):                      # 用户自己在终端里跑的 maa
        return {"job": "maa（MaaPilot 之外启动的）", "step": None, "owner": None, "run_id": None, "since": None}
    return {"job": d.get("job"), "step": d.get("step"), "owner": d.get("owner"), "run_id": d.get("run_id"),
            "since": d.get("acquired_at")}


def daily_state() -> dict:
    from maapilot.flows import daily
    run = _safe(daily.running)
    return {"running": {k: run.get(k) for k in ("run_id", "trigger", "started_at", "step")} if run else None,
            "open": _safe(daily.open_brief)}


def goals_state() -> list[dict]:
    from maapilot.flows import goals
    return [{k: g.get(k) for k in ("title", "status", "object", "priority", "deadline", "days_left")}
            for g in goals.active_goals()]


def state(screen: Screen, streamer=None, agent=None) -> dict:
    from maapilot import version
    _, shot = screen.snapshot()
    shot["stream"] = streamer.status() if streamer is not None else None
    return {"now": datetime.now().astimezone().isoformat(timespec="seconds"),
            "version": _safe(lambda: version.info()["text"]),
            "running": _safe(running_command),
            "daily": _safe(daily_state, {"running": None, "open": None}),
            "goals": _safe(goals_state, []),
            "commands": _safe(recent_commands, []),
            "screen": shot,
            "agent": agent.status() if agent is not None else None}


# --- 网页服务 --------------------------------------------------------------------------------

def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


LOOPBACK_NAMES = ("127.0.0.1", "localhost", "[::1]", "::1")


def _host_name(host_header: str | None) -> str:
    """Host 头 → 主机名（去掉端口；IPv6 保留方括号）。"""
    h = (host_header or "").strip().lower()
    if h.startswith("["):
        return h[: h.find("]") + 1] if "]" in h else h
    return h.rsplit(":", 1)[0] if ":" in h else h


def make_handler(screen: Screen, token: str | None, streamer=None, agent=None):
    class Handler(BaseHTTPRequestHandler):
        server_version = "MaaPilotUI"

        def log_message(self, *a) -> None:              # 不往终端刷每个请求
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:                       # noqa: N802 - http.server 的接口名
            u = urlsplit(self.path)
            if token is None and _host_name(self.headers.get("Host")) not in LOOPBACK_NAMES:
                self._send(403, b"forbidden host", "text/plain; charset=utf-8")    # DNS 重绑定
                return
            if token is not None and parse_qs(u.query).get("token", [""])[0] != token:
                self._send(403, b"forbidden", "text/plain; charset=utf-8")
                return
            if u.path in ("/", "/index.html"):
                self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            elif u.path == "/api/state":
                body = json.dumps(state(screen, streamer, agent), ensure_ascii=False, default=str).encode("utf-8")
                self._send(200, body, "application/json; charset=utf-8")
            elif u.path == "/api/screen.jpg":
                frame, _ = screen.snapshot()
                if frame is None:
                    self._send(404, b"no frame", "text/plain; charset=utf-8")
                else:
                    self._send(200, frame, "image/jpeg")
            elif u.path == "/api/stream":
                self._stream()
            else:
                self._send(404, b"not found", "text/plain; charset=utf-8")

        def _stream(self) -> None:
            """H.264（Annex B）一直往下写，直到浏览器断开或模拟器那边断了。开不了 → 503 + 原因（网页退回截图）。"""
            from maapilot.tools.ui_stream import StreamError
            if streamer is None:
                self._send(503, "这个看板没开视频流".encode(), "text/plain; charset=utf-8")
                return
            try:
                session = streamer.open()
            except (StreamError, OSError) as e:
                self._send(503, str(e).encode(), "text/plain; charset=utf-8")
                return
            try:
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                for chunk in session.iter_chunks():
                    self.wfile.write(chunk)
                    self.wfile.flush()
            except OSError:                             # 浏览器关了页面 / 模拟器断了
                pass
            finally:
                streamer.release(session)

    return Handler


def _connection():
    """视频流用的模拟器连接（config.yaml 的 emulator）。"""
    from maapilot.crew import device
    from maapilot.tools import common
    common.ensure_device()
    return device.current()


def cmd_ui(args) -> dict:
    demo = Path(args.demo).expanduser() if args.demo else None
    if demo is not None and not demo.is_dir():
        raise CliError("bad_arguments", f"--demo 要是一个文件夹：{args.demo}", exit=BAD_REQUEST)
    token = None if _is_loopback(args.host) else secrets.token_urlsafe(16)
    streamer = None
    if demo is None and args.fps > 0:
        from maapilot.tools.ui_stream import Streamer
        streamer = Streamer(_connection, fps=args.fps)
    screen = Screen(demo, interval=args.interval, paused=(lambda: streamer.viewers > 0) if streamer else (lambda: False))
    agent = None
    if args.agent == "dsh":
        from maapilot.tools.ui_agent import DshWeb
        agent = DshWeb(port=args.agent_port, patches=args.agent_patch or _agent_patches())
    try:
        httpd = ThreadingHTTPServer((args.host, args.port), make_handler(screen, token, streamer, agent))
    except OSError as e:
        raise CliError("port_busy", f"{args.host}:{args.port} 用不了：{e}", hint="换一个端口：--port <端口>",
                       exit=BAD_REQUEST) from e
    host = f"[{args.host}]" if ":" in args.host else args.host
    url = f"http://{host}:{httpd.server_address[1]}/" + (f"?token={token}" if token else "")
    import sys
    print(f"MaaPilot 看板：{url}（Ctrl+C 停止）", file=sys.stderr, flush=True)
    if args.open:
        import webbrowser
        webbrowser.open(url)
    screen.start()
    if agent is not None:
        agent.start()
    if streamer is not None:
        threading.Thread(target=streamer.prepare, name="ui-stream-prepare", daemon=True).start()
    started = time.monotonic()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        screen.stop()
        if streamer is not None:
            streamer.close_all()
        if agent is not None:
            agent.stop()
        httpd.server_close()
    return {"url": url, "stopped": True, "ran_s": round(time.monotonic() - started, 1)}


def _agent_patches() -> list:
    """config.yaml 的 ui.agent_patches（DSH 网页版额外叠加的配置层）；没配置文件或写错 → 空。"""
    try:
        from maapilot import config
        got = (config.load().get("ui") or {}).get("agent_patches") or []
    except CliError:
        return []
    return [str(p) for p in got] if isinstance(got, list) else []


def register(sub) -> None:
    p = sub.add_parser("ui", help="只读看板：在浏览器里看游戏画面、正在跑的命令、日常和目标（原型）")
    p.add_argument("--host", default="127.0.0.1", help="监听的地址（默认只在本机；改成别的会生成口令）")
    p.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"端口（默认 {DEFAULT_PORT}）")
    p.add_argument("--open", action="store_true", help="启动后用默认浏览器打开")
    p.add_argument("--demo", help="演示用：循环播放这个文件夹里的截图，不连模拟器")
    p.add_argument("--interval", type=float, default=FRAME_INTERVAL, help="截图时多久取一帧画面（秒）")
    p.add_argument("--agent", choices=("dsh", "none"), default="dsh",
                   help="右侧嵌哪个 agent：dsh（后台起 DSH 网页版，默认；没装就不嵌）/ none（只显示最近的命令）")
    p.add_argument("--agent-patch", action="append", metavar="FILE",
                   help="DSH 网页版额外叠加的配置层（dsh web --patch，可写多次；不写就用 config.yaml 的 ui.agent_patches）")
    p.add_argument("--agent-port", type=int, default=8791,
                   help="DSH 网页版的端口（默认 8791；固定端口下次打开能接上上次的对话，0 = 随机）")
    p.add_argument("--fps", type=int, default=10, help="视频流每秒几帧（默认 10；0 不用视频流、只截图）")
    p.set_defaults(func=cmd_ui, command="ui")
