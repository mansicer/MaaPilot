"""`maapilot monitor`：只读看板的数据后端，给 DSH 插件（plugins/dsh）用：插件在 DSH 侧栏的「游戏画面」标签里
自己画整个面板（游戏画面，下面放日常、进行中的目标、最近的命令），把 DSH 的 /maapilot/api/* 代理到这里，没在跑时由插件按需启动。
这里不出网页，只给数据：GET /api/state（JSON）、/api/panels（面板的数据，maapilot.tools.panels）、/api/screen.jpg（最新一帧）、/api/stream（H.264 视频流）；GET / 只回一段说明。
`--idle-exit <秒>`：这么久没有请求、也没人在看视频流就自己停（插件启动时带 600）。

只读：不点、不改任何东西，也不拿模拟器的锁。画面首选视频流（`monitor_stream`：scrcpy 的服务端在模拟器里编 H.264，
不开控制通道，默认每秒 30 帧）；面板解不了视频（不是本机地址打开时浏览器不给 WebCodecs）、服务端取不到时退回截图：
只读连接截图（`Game(readonly=True)`：不在设备上起输入服务，和 `screen shot` 一样，日常在跑时也能截），
有人在看视频流时暂停截图；连不上模拟器时退回最近一张截图文件。`--demo <文件夹>` 循环播放一个文件夹里的截图（开发、演示用）。

默认只监听本机（127.0.0.1），不用口令，但只认本机地址的 Host（挡住 DNS 重绑定：别的网站借本机地址读看板）。`--host` 改成别的地址时自动生成一个口令，地址里带着它才能看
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
import os
import re
import secrets
import socket
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from maapilot import paths
from maapilot.cliutil import BAD_REQUEST, CliError
from maapilot.oscompat import WINDOWS

DEFAULT_PORT = 8790
JOURNAL_ROWS = 60
GOAL_SOON_DAYS = 3                        # 目标离期限这么几天以内 → 提示条里提一句
EVENTS_STATE_EVERY = 1.0                  # 推送（/api/events）：多久看一次 state 变了没有
EVENTS_PANELS_EVERY = 5.0                 # ……panels 变了没有
EVENTS_PING_EVERY = 15.0                  # 没变化时多久发一行保活
FRAME_INTERVAL = 1.0                      # 每秒截一张
RECONNECT_AFTER = 10.0                    # 连不上模拟器时，隔这么久再试
STREAM_WRITE_TIMEOUT = 10.0               # 视频流写给浏览器：这么久写不出去（对方不读也不关）就放掉这路流
IDLE_CHECK = 1.0                          # --idle-exit：多久看一次闲了没有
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
        self._file_stamp = None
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
        threading.Thread(target=self._loop, name="monitor-screen", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def reconnect(self) -> None:
        """模拟器换了：丢掉旧连接，下一帧马上按新的设置连。"""
        self._game = None
        self._next_try = 0.0
        self._file_stamp = None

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
            meta = shot.stat()
            stamp = (shot, meta.st_ino, meta.st_size, meta.st_mtime_ns)
            # 只复用当前帧；恢复实时截图、重连或文件消失都会清空标记。
            frame = self.frame if stamp == self._file_stamp else _encode_file(shot)
            self._set(frame, "file", shot.name, at=datetime.fromtimestamp(meta.st_mtime), file_stamp=stamp)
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
                follow_config()                         # 按 config.yaml 设好连接（不经 cliutil.device()，没人替我们设）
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

    def _set(self, frame: bytes | None, source: str, detail: str | None, at: datetime | None = None,
             *, file_stamp: tuple | None = None) -> None:
        """at：这张图是什么时候的（旧截图文件：文件的时间）；不给就是现在。"""
        with self._lock:
            self._file_stamp = file_stamp
            if frame is not None:
                self.frame = frame
                self.at = (at or datetime.now()).astimezone().isoformat(timespec="seconds")
            self.source = source
            self.detail = detail


def latest_shot() -> Path | None:
    """最近的一张截图（`screen shot` 存的、失败取证存的）。"""
    latest, newest = None, None
    for d in (paths.SHOTS, paths.DEBUG_DIR):
        try:
            with os.scandir(d) as entries:
                for entry in entries:
                    try:
                        if not entry.name.lower().endswith(IMAGE_SUFFIXES) or not entry.is_file():
                            continue
                        stamp = entry.stat().st_mtime_ns
                    except OSError:                     # 清理旧图时可能刚被删掉
                        continue
                    if newest is None or stamp > newest:
                        latest, newest = Path(entry.path), stamp
        except OSError:
            continue
    return latest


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
            "open": _safe(daily.open_brief), "last": _safe(last_daily)}


def last_daily() -> dict | None:
    """上一次日常（最新的 private/reports/<YYYY-MM-DD-HHMM>.json）：{at, trigger, ok, failed, line}。"""
    try:
        reports = sorted(r for r in paths.REPORTS.glob("*.json")
                         if re.fullmatch(r"\d{4}-\d{2}-\d{2}-\d{4}", r.stem))
    except OSError:
        return None
    if not reports:
        return None
    from maapilot.tools import common
    d = common.read_json(reports[-1]) or {}
    lines = d.get("lines")
    failed = d.get("failed")
    return {"at": d.get("started_at") or d.get("finished_at"), "trigger": d.get("trigger"), "ok": d.get("ok"),
            "failed": len(failed) if isinstance(failed, list) else 0,
            "line": lines[0] if isinstance(lines, list) and lines and isinstance(lines[0], str) else None}


def goals_state() -> list[dict]:
    from maapilot.flows import goals
    return [{**{k: g.get(k) for k in ("title", "status", "object", "priority", "deadline", "days_left")},
             "progress": _safe(lambda g=g: goal_progress(g.get("object")))}
            for g in goals.active_goals()]


# 目标进度：对着干员识别 / 仓库的快照算，快照和目标文件没变就不重算（日常一天才更新几次）。
_PROGRESS_CACHE: dict = {}


def _progress_key(object_text: str | None) -> tuple:
    def mt(p):
        try:
            return p.stat().st_mtime_ns
        except OSError:
            return None
    return (object_text, mt(paths.STATE / "box.json"), mt(paths.STATE / "depot.json"), mt(paths.GOALS))


def goal_progress(object_text: str | None) -> dict | None:
    """{done, total, gap, materials_short, unknown}：done/total 是按阶段数的完成度（精英化、技能等级、每级专精、每级模组各算一步；
    材料目标按件数），gap 是还没到的几项（"技能3专精 专1→专3"），materials_short 是还差几种材料（0：仓库够了；None：算不了），
    unknown 是快照里读不到的项（"技能3专精"；有它时 done/total 是 None）。
    关卡、活动这类没法按快照算的 → None。"""
    key = _progress_key(object_text)
    if key in _PROGRESS_CACHE:
        return _PROGRESS_CACHE[key]
    out = _goal_progress(object_text)
    if len(_PROGRESS_CACHE) > 64:
        _PROGRESS_CACHE.clear()
    _PROGRESS_CACHE[key] = out
    return out


def _goal_progress(object_text: str | None) -> dict | None:
    from maapilot.flows import goals
    from maapilot.tools import calc, common
    if not object_text:
        return None
    obj = calc.parse_object(object_text)
    v = goals.verify(object_text)
    if obj["kind"] == "材料":
        from maapilot.tools import panels
        snap = common.read_json(paths.STATE / "depot.json")
        if not isinstance(snap, dict) or not isinstance(snap.get("items"), dict) or obj["count"] <= 0:
            return None
        have = int(snap["items"].get(panels._item_id(obj["item"])) or 0)
        short = [x for x in v.get("short") or []]
        return {"done": min(have, obj["count"]), "total": obj["count"],
                "gap": None if have >= obj["count"] else f"{obj['item']} {have}/{obj['count']}",
                "materials_short": len(short) if v.get("verified") is not None else None, "unknown": None}
    if obj["kind"] != "干员" or not v.get("box_at") or not v.get("current"):
        return None
    tgt, cur = obj["target"], v["current"]
    done = total = 0.0
    known = True                                         # 快照里缺了要比的那一项 → 完成度不说（不当成 0）
    if "elite" in tgt or "level" in tgt:
        te, tl = int(tgt.get("elite", cur.get("elite") or 0)), int(tgt.get("level", 1))
        ce, cl = cur.get("elite"), cur.get("level")
        total += te + 1                                  # 每次精英化一步，到目标那一阶后的等级算一步
        if ce is None or cl is None:
            known = False
        else:
            done += min(int(ce), te) + (min(int(cl), tl) / tl if int(ce) >= te and tl else 0)
    if tgt.get("skill_level") is not None:
        total += int(tgt["skill_level"])
        if cur.get("skill_level") is None:
            known = False
        else:
            done += min(int(cur["skill_level"]), int(tgt["skill_level"]))
    skills = cur.get("skills") or []
    unknown: list[str] = []                              # 快照里读不到、按游戏规则也定不下来的项
    inferred: list[dict] = []                            # 快照里读不到、按游戏规则定得下来（还是 0）的项
    # 专精和模组都要精2，专精还要技能 7 级：没到的话一定是 0，不用读也知道。
    locked = (cur.get("elite") is not None and int(cur["elite"]) < 2)
    no_mastery = locked or (cur.get("skill_level") is not None and int(cur["skill_level"]) < 7)
    for k, m in (tgt.get("mastery") or {}).items():
        sk = next((x for x in skills if x.get("index") == k), None) or {}
        total += int(m)
        if sk.get("mastery") is not None:
            done += min(int(sk["mastery"]), int(m))
        elif no_mastery:
            inferred.append({"part": f"技能{k}专精", "target": f"专{int(m)}", "current": "专0"})
        else:
            known = False
            unknown.append(f"技能{k}专精")
    for t, n in (tgt.get("module") or {}).items():
        total += int(n)
        if locked:
            continue
        if any(f"模组{t}" in w or "没有模组" in w for w in v.get("why") or []):
            known = False
            unknown.append(f"模组{t}")
            continue
        hit = next((x for x in v.get("short") or [] if x.get("part") == f"模组{t}"), None)
        done += int(n) if hit is None else int(re.sub(r"\D", "", hit.get("current") or "") or 0)
    short_kinds = None
    try:
        short_kinds = len(calc.need(object_text, ignore_goals=True)["short"]["items"])
    except Exception:                                   # noqa: BLE001 - 没有仓库快照、游戏数据：材料这一项不说
        pass
    ok = known and total > 0
    short = list(v.get("short") or [])
    short += [x for x in inferred if all(y.get("part") != x["part"] for y in short)]
    return {"done": round(done, 2) if ok else None, "total": total if ok else None,
            "gap": goals._short_text(short) or None, "materials_short": short_kinds,
            "unknown": "、".join(unknown) or None}


def alerts() -> list[dict]:
    """面板最上面的提示条：{kind, level, text, ask}。text 是给玩家看的一句话，ask 是点了填进输入框的话。
    level "warn"：要用户处理的事（对账停机、日常停下 / 没收尾、文件夹权限）；"info"：该知道的事（快到期的目标、
    还没说过的官方消息和新版本）。warn 在前。"""
    out: list[dict] = []
    from maapilot.tools import guard
    stop = _safe(guard.stopped)
    if stop:
        out.append({"kind": "guard", "text": "合成玉或源石有一笔没经你同意的减少，日常已暂停",
                    "ask": "合成玉或源石有没经同意的减少，日常停了，帮我看看是怎么回事"})
    from maapilot.flows import daily
    op = _safe(daily.open_brief)
    if op and not _safe(daily.running):
        h = _daily_handoff(op.get("run_id"))
        if h:
            out.append({"kind": "handoff", "text": f"日常停在「{h}」，还没接着跑", "ask": f"日常停在「{h}」了，帮我处理一下再接着跑"})
        elif not stop:
            out.append({"kind": "daily_open", "text": "上一次日常跑完了，还没收尾" + ("（已超过 6 小时）" if op.get("stale") else ""),
                        "ask": "把上一次没收尾的日常做完"})
    from maapilot.tools import doctor
    li = _safe(doctor.low_integrity_brief)
    if li:
        out.append({"kind": "low_integrity", "text": "项目文件夹的权限被改过，游戏里的任务都会失败",
                    "ask": "MaaPilot 说项目文件夹的权限被改过、任务都会失败，怎么修？"})
    for a in out:
        a["level"] = "warn"
    from maapilot.flows import goals
    for g in _safe(goals.active_goals, []) or []:
        left = g.get("days_left")
        if isinstance(left, (int, float)) and 0 <= left <= GOAL_SOON_DAYS:
            when = "今天到期" if left < 1 else f"还剩 {int(left)} 天"
            out.append({"kind": "goal_due", "level": "info", "text": f"目标「{g.get('title')}」{when}",
                        "ask": f"「{g.get('title')}」这个目标快到期了，还来得及吗？"})
    news = _safe(doctor.news_brief)
    if news and news.get("due"):
        out.append({"kind": "news", "level": "info", "text": "官方有新的活动或维护消息", "ask": "最近有什么新的活动和维护？"})
    upd = _safe(doctor.update_brief)
    if upd and upd.get("due"):
        out.append({"kind": "update", "level": "info", "text": "有新版本可以更新", "ask": "有什么新版本？要不要更新？"})
    return out


def _daily_handoff(run_id) -> str | None:
    """没收尾的那次日常停下交回时，停在哪一项（玩家看的名字）；没交回 → None。"""
    from maapilot.flows import report
    from maapilot.tools import common
    if not run_id:
        return None
    d = common.read_json(report.json_path(str(run_id))) or {}
    h = d.get("handoff")
    if not isinstance(h, dict):
        return None
    return report.label(str(h.get("task") or "")) or None


def state(screen: Screen, streamer=None) -> dict:
    from maapilot import version
    _, shot = screen.snapshot()
    shot["stream"] = streamer.status() if streamer is not None else None
    return {"now": datetime.now().astimezone().isoformat(timespec="seconds"),
            "version": _safe(lambda: version.info()["text"]),
            "running": _safe(running_command),
            "daily": _safe(daily_state, {"running": None, "open": None}),
            "goals": _safe(goals_state, []),
            "alerts": _safe(alerts, []),
            "commands": _safe(recent_commands, []),
            "screen": shot}


# --- 数据服务 --------------------------------------------------------------------------------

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


class MonitorServer(ThreadingHTTPServer):
    """同一个端口只让一个看板占着。HTTPServer 默认开 SO_REUSEADDR：Windows 上这表示第二个进程也能绑上同一个端口
    （请求被两个看板随机分走），所以 Windows 上关掉它、改开 SO_EXCLUSIVEADDRUSE；macOS / Linux 上 SO_REUSEADDR
    只是让刚停的端口马上能再用，照旧开。"""
    allow_reuse_address = not WINDOWS
    allow_reuse_port = False
    closing = False                                     # 看板要停了：推送的连接据此收尾

    def server_bind(self) -> None:
        if WINDOWS:
            self.socket.setsockopt(socket.SOL_SOCKET, getattr(socket, "SO_EXCLUSIVEADDRUSE", -5), 1)
        super().server_bind()


INDEX = json.dumps({"service": "maapilot-monitor", "api": ["api/state", "api/panels", "api/events", "api/screen.jpg", "api/stream"]}).encode()


def _shared_sample(load, interval):
    """轮询和 SSE 共用一份样本。到期后由第一个请求刷新；无人访问不计算。"""
    lock = threading.Lock()
    expires, value = 0.0, None

    def sample():
        nonlocal expires, value
        with lock:
            now = time.monotonic()
            if now >= expires:
                value = load()
                expires = now + interval
            return value

    return sample


def make_handler(screen: Screen, token: str | None, streamer=None, touch=lambda: None):
    """touch()：每个请求开始和结束时调一次（--idle-exit 据此算闲了多久）。"""
    from maapilot.tools import panels

    def dumps(d) -> str:
        return json.dumps(d, ensure_ascii=False, default=str)

    def event_state():
        st = state(screen, streamer)
        return dumps({k: v for k, v in st.items() if k != "now"}), dumps(st)

    sample_state = _shared_sample(event_state, EVENTS_STATE_EVERY)
    sample_panels = _shared_sample(lambda: dumps(panels.api()), EVENTS_PANELS_EVERY)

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
            touch()
            try:
                self._get()
            finally:
                touch()                                 # 视频流看完时也算一次

        def _get(self) -> None:
            u = urlsplit(self.path)
            if token is None and _host_name(self.headers.get("Host")) not in LOOPBACK_NAMES:
                self._send(403, b"forbidden host", "text/plain; charset=utf-8")    # DNS 重绑定
                return
            if token is not None and parse_qs(u.query).get("token", [""])[0] != token:
                self._send(403, b"forbidden", "text/plain; charset=utf-8")
                return
            if u.path == "/":
                self._send(200, INDEX, "application/json; charset=utf-8")
            elif u.path == "/api/state":
                _, body = sample_state()
                self._send(200, body.encode(), "application/json; charset=utf-8")
            elif u.path == "/api/panels":
                self._send(200, sample_panels().encode(), "application/json; charset=utf-8")
            elif u.path == "/api/screen.jpg":
                frame, _ = screen.snapshot()
                if frame is None:
                    self._send(404, b"no frame", "text/plain; charset=utf-8")
                else:
                    self._send(200, frame, "image/jpeg")
            elif u.path == "/api/stream":
                self._stream()
            elif u.path == "/api/events":
                self._events()
            else:
                self._send(404, b"not found", "text/plain; charset=utf-8")

        def _events(self) -> None:
            """推送（Server-Sent Events）：连上时 state、panels 各发一次，之后变了才发（state 不比 now），没变化时定时发一个 ping 事件保活。
            到浏览器断开或看板要停为止。"""
            def write(text: str) -> None:
                self.wfile.write(text.encode("utf-8"))
                self.wfile.flush()
                touch()                                 # 有人连着推送就不算闲
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Accel-Buffering", "no")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.connection.settimeout(STREAM_WRITE_TIMEOUT)
                last_state = last_panels = None
                panels_at = wrote_at = 0.0
                while not getattr(self.server, "closing", False):
                    now = time.monotonic()
                    key, body = sample_state()
                    if key != last_state:
                        last_state = key
                        write(f"event: state\ndata: {body}\n\n")
                        wrote_at = now
                    if now - panels_at >= EVENTS_PANELS_EVERY or last_panels is None:
                        panels_at = now
                        pn = sample_panels()
                        if pn != last_panels:
                            last_panels = pn
                            write(f"event: panels\ndata: {pn}\n\n")
                            wrote_at = now
                    if now - wrote_at >= EVENTS_PING_EVERY:
                        write("event: ping\ndata: {}\n\n")
                        wrote_at = now
                    time.sleep(EVENTS_STATE_EVERY)
            except OSError:                             # 浏览器关了页面
                pass

        def _stream(self) -> None:
            """一帧一帧往下写（格式见 monitor_stream），直到浏览器断开或模拟器那边断了。开不了 → 503 + 原因（面板退回截图）。"""
            import queue

            from maapilot.tools.monitor_stream import CONNECT_TIMEOUT, STALL_TIMEOUT, StreamError
            if streamer is None:
                self._send(503, "这个看板没开视频流".encode(), "text/plain; charset=utf-8")
                return
            try:
                viewer = streamer.open()
            except (StreamError, OSError) as e:
                self._send(503, str(e).encode(), "text/plain; charset=utf-8")
                return
            try:
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.connection.settimeout(STREAM_WRITE_TIMEOUT)   # 浏览器那头不读也不关：写不出去就放掉这路流
                while True:
                    try:                                # 编码重来时要等它重新连上模拟器
                        f = viewer.q.get(timeout=CONNECT_TIMEOUT + STALL_TIMEOUT)
                    except queue.Empty:
                        break
                    if f is None:                       # 模拟器那边断了 / 积压太多被断开 / 看板要停
                        break
                    self.wfile.write(f)
                    self.wfile.flush()
            except OSError:                             # 浏览器关了页面
                pass
            finally:
                streamer.release(viewer)

    return Handler


def follow_config() -> bool:
    """按 config.yaml 的 emulator 设好连接；和现在用的不一样（用户换了模拟器）→ 换过去，返回 True。没填地址 → CliError。"""
    from maapilot import config
    from maapilot.crew import device
    conn = config.connection()
    try:
        same = device.current() == conn
    except device.NotConfigured:
        same = False
    if not same:
        device.configure(conn)
    return not same


def _connection():
    """视频流用的模拟器连接（config.yaml 的 emulator）。"""
    from maapilot.crew import device
    follow_config()
    return device.current()


def watch_emulator(screen, streamer, stop: threading.Event, every: float = 3.0) -> None:
    """设置里的模拟器换了（换模拟器、重新 setup）→ 截图和视频流都改连新的，不用重启。"""
    while not stop.wait(every):
        try:
            changed = follow_config()
        except Exception:                               # noqa: BLE001 - 没填地址、配置读不了：等它好
            continue
        if changed:
            screen.reconnect()
            if streamer is not None:
                streamer.restart()


def cmd_monitor(args) -> dict:
    demo = Path(args.demo).expanduser() if args.demo else None
    if demo is not None and not demo.is_dir():
        raise CliError("bad_arguments", f"--demo 要是一个文件夹：{args.demo}", exit=BAD_REQUEST)
    token = None if _is_loopback(args.host) else secrets.token_urlsafe(16)
    streamer = None
    if demo is None and args.fps > 0:
        from maapilot.tools.monitor_stream import Streamer, sweep_forwards
        streamer = Streamer(_connection, fps=args.fps, sweep=sweep_forwards)
    viewing = (lambda: streamer.viewers > 0) if streamer else (lambda: False)
    screen = Screen(demo, interval=args.interval, paused=viewing)
    last = [time.monotonic()]
    try:
        httpd = MonitorServer((args.host, args.port),
                         make_handler(screen, token, streamer, touch=lambda: last.__setitem__(0, time.monotonic())))
    except OSError as e:
        raise CliError("port_busy", f"{args.host}:{args.port} 用不了：{e}", hint="换一个端口：--port <端口>",
                       exit=BAD_REQUEST) from e
    host = f"[{args.host}]" if ":" in args.host else args.host
    url = f"http://{host}:{httpd.server_address[1]}/" + (f"?token={token}" if token else "")
    import sys
    print(f"MaaPilot 看板数据服务：{url}（Ctrl+C 停止）", file=sys.stderr, flush=True)
    screen.start()
    if streamer is not None:
        threading.Thread(target=streamer.prepare, name="monitor-stream-prepare", daemon=True).start()
    started = time.monotonic()
    idle = getattr(args, "idle_exit", 0) or 0
    stop_idle = threading.Event()
    if demo is None:
        try:
            follow_config()                             # 记下现在连的是哪台，之后换了才认得出
        except Exception:                               # noqa: BLE001 - 还没设置模拟器：截图那边会说
            pass
        threading.Thread(target=watch_emulator, args=(screen, streamer, stop_idle),
                         name="monitor-emulator", daemon=True).start()
    if idle > 0:
        def watch() -> None:                            # 闲够了 → 和 Ctrl+C 一样收拾、正常返回
            while not stop_idle.wait(min(IDLE_CHECK, idle / 4)):
                if time.monotonic() - last[0] >= idle and not viewing():
                    httpd.shutdown()
                    return
        threading.Thread(target=watch, name="monitor-idle-exit", daemon=True).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.closing = True                            # 推送的连接看到它就收
        stop_idle.set()
        screen.stop()
        if streamer is not None:
            streamer.close_all()
        httpd.server_close()
    return {"url": url, "stopped": True, "ran_s": round(time.monotonic() - started, 1)}


def register(sub) -> None:
    p = sub.add_parser("monitor", help="只读看板的数据后端：DSH 插件在侧栏「游戏画面」里画面板，从这里取画面、日常、目标、最近的命令")
    p.add_argument("--host", default="127.0.0.1", help="监听的地址（默认只在本机；改成别的会生成口令）")
    p.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"端口（默认 {DEFAULT_PORT}）")
    p.add_argument("--demo", help="演示用：循环播放这个文件夹里的截图，不连模拟器")
    p.add_argument("--interval", type=float, default=FRAME_INTERVAL, help="截图时多久取一帧画面（秒）")
    p.add_argument("--fps", type=int, default=30, help="视频流每秒几帧（默认 30；0 不用视频流、只截图）")
    p.add_argument("--idle-exit", type=float, default=0, metavar="S",
                   help="这么多秒没有请求、也没人在看视频流就自己停（默认 0：不停；DSH 插件启动时带 600）")
    p.set_defaults(func=cmd_monitor, command="monitor")
