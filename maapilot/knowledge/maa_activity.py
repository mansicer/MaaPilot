"""MAA 认得的活动关（SideStory / 复刻）：读 maa-cli 缓存的 MAA 活动列表 StageActivityV2.json。只读，不碰模拟器。

MAA 每期活动开始后一两天，在资源热更新里加上这期活动：StageActivityV2.json 的 `<服务器>.sideStoryStage.<前缀>`
（活动名、开始 / 结束时间、推荐关卡 Stages），同时在 resource/tasks/tasks.json 里给这些关卡加导航任务（`YW-8`、`YW-8@SideStoryStage`……）。
MAA 只能导航有任务的关：一般就是 Stages 列出的那几关（例如昨日海只有 YW-8/7/6/4，YW-3 没有）。所以：
- 列表里有、正在开放、关卡列出来了（或 tasks.json 里有它的导航任务）→ 可导航（ss_current / 复刻 ss_reopen）；
- 其余活动关 → 不可导航，why_not() 给出原因（MAA 还没加这期活动 / 只支持哪几关 / 活动没开始或已结束）。

时间：文件里的 "UtcStartTime" 其实是 TimeZone 时区（官服 8）的本地时间，MAA 自己也是减去 TimeZone 小时换成 UTC。
文件位置：MAAPILOT_MAA_ACTIVITY_FILE（测试用）；否则 maa-cli 的缓存目录：先问 `maa dir cache`，问不到按系统猜
（macOS ~/Library/Caches/com.loong.maa，Windows %LOCALAPPDATA%\\loong\\maa\\cache，其他 $XDG_CACHE_HOME/maa）。
导航任务表在同目录 resource/tasks/tasks.json（MAAPILOT_MAA_TASKS_FILE）。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from functools import cached_property, lru_cache
from pathlib import Path

from maapilot.knowledge import sources
from maapilot.knowledge._json import version
from maapilot.knowledge.sources import UpstreamFormat, need, need_keys

ACTIVITY_FILE_ENV = "MAAPILOT_MAA_ACTIVITY_FILE"
TASKS_FILE_ENV = "MAAPILOT_MAA_TASKS_FILE"
REOPEN_PREFIX = "SSReopen"
SRC, TASKS_SRC = "maa_activity", "maa_tasks"
SERVER_ALIAS = {"Bilibili": "Official"}      # B 服和官服用同一份活动列表（文件里没有 Bilibili 这一节）


def _guess_cache_dir() -> Path:
    """maa-cli（Rust directories 库，ProjectDirs("com", "loong", "maa")）在各系统上的缓存目录。"""
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "com.loong.maa"
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
        return Path(base) / "loong" / "maa" / "cache"
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "maa"


def _ask_cache_dir() -> Path | None:
    """`maa dir cache` 的输出；maa-cli 没装、跑不起来就 None。"""
    try:
        from maapilot import config
        exe = shutil.which(config.tool("maa"))
        if not exe:
            return None
        r = subprocess.run([exe, "dir", "cache"], capture_output=True, encoding="utf-8", errors="replace", timeout=15)
    except Exception:                                    # noqa: BLE001 - 问不到就按系统猜
        return None
    lines = [l.strip() for l in (r.stdout or "").splitlines() if l.strip()]
    return Path(lines[-1]) if r.returncode == 0 and lines else None


@lru_cache(maxsize=1)
def _cache_dir() -> Path:
    return _ask_cache_dir() or _guess_cache_dir()


def activity_file() -> Path:
    v = os.environ.get(ACTIVITY_FILE_ENV)
    return Path(v) if v else _cache_dir() / "StageActivityV2.json"


def tasks_file() -> Path:
    v = os.environ.get(TASKS_FILE_ENV)
    if v:
        return Path(v)
    return activity_file().parent / "resource" / "tasks" / "tasks.json"


def _server() -> str:
    try:
        from maapilot import config
        return config.server()
    except Exception:                                    # noqa: BLE001 - 没配置：按官服
        return "Official"


@dataclass(frozen=True)
class Activity:
    key: str                     # 文件里的键：YW、SSReopen……
    name: str                    # 活动名（昨日海）
    tip: str
    start: datetime
    end: datetime
    listed: tuple[str, ...]      # MAA 列出的关（给 MAA 的值：YW-8……；复刻还有 SSReopen-AT 这种整段代理）
    reopen: bool
    min_maa: str | None
    stages: tuple[str, ...] = ()     # 能导航的关在 stage_table 里的 stageId（map_stages 之后才有）
    zone_ids: tuple[str, ...] = ()   # 故意留空：同一活动里没列出的关不能导航

    @cached_property
    def prefixes(self) -> frozenset[str]:
        """关卡编号前缀（YW）。复刻的键是 SSReopen，前缀从列出的关里取。"""
        out = {v.split("-", 1)[0] for v in self.listed if not v.startswith(REOPEN_PREFIX)}
        if not self.reopen:
            out.add(self.key)
        return frozenset(out)

    def open_at(self, at: datetime) -> bool:
        return self.start <= at < self.end

    def to_dict(self) -> dict:
        return {"prefix": sorted(self.prefixes)[0] if self.prefixes else self.key, "key": self.key,
                "name": self.name, "start": self.start.isoformat(timespec="minutes"),
                "end": self.end.isoformat(timespec="minutes"), "listed": list(self.listed),
                "reopen": self.reopen, "min_maa": self.min_maa}


def _time(s: str, tz_h: float) -> datetime:
    return datetime.strptime(s, "%Y/%m/%d %H:%M:%S").replace(tzinfo=timezone(timedelta(hours=tz_h)))


def check(doc, server: str = "Official") -> dict:
    """核对 StageActivityV2.json 里程序用到的字段，返回这个服务器的 sideStoryStage。对不上抛 UpstreamFormat：
    `<服务器>.sideStoryStage` 是对象；每期活动有 Activity.UtcStartTime / UtcExpireTime（"2026/08/22 04:00:00"）、
    Stages[].Value。"""
    if not isinstance(doc, dict):
        raise UpstreamFormat(SRC, "最外层", "type")
    srv = SERVER_ALIAS.get(server, server) if SERVER_ALIAS.get(server) in doc and server not in doc else server
    ss = need(doc, f"{srv}.sideStoryStage", dict, source=SRC)
    for key, a in ss.items():
        where = f"{srv}.sideStoryStage.{key}"
        act = need(a, "Activity", dict, source=SRC, label=f"{where}.Activity")
        for f in ("UtcStartTime", "UtcExpireTime"):
            v = need(act, f, str, source=SRC, label=f"{where}.Activity.{f}")
            try:
                _time(v, 8)
            except ValueError:
                raise UpstreamFormat(SRC, f"{where}.Activity.{f}", f"时间写法认不出（{v}）") from None
        for st in need(a, "Stages", list, source=SRC, label=f"{where}.Stages"):
            need_keys(st, ("Value",), source=SRC, where=f"{where}.Stages[]")
    return ss


def parse(doc: dict, server: str = "Official") -> list[Activity]:
    """StageActivityV2.json → 这个服务器的活动关（sideStoryStage）。写法不对的条目跳过（格式核对见 check）。"""
    out = []
    if server not in doc and SERVER_ALIAS.get(server) in doc:
        server = SERVER_ALIAS[server]
    for key, a in ((doc.get(server) or {}).get("sideStoryStage") or {}).items():
        try:
            act = a.get("Activity") or {}
            tz_h = float(act.get("TimeZone", 8))
            start, end = _time(act["UtcStartTime"], tz_h), _time(act["UtcExpireTime"], tz_h)
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        listed = tuple(str(s.get("Value")) for s in a.get("Stages") or [] if isinstance(s, dict) and s.get("Value"))
        tip = str(act.get("Tip") or "")
        out.append(Activity(key=key, name=str(act.get("StageName") or key), tip=tip, start=start, end=end,
                            listed=listed, reopen=key.startswith(REOPEN_PREFIX) or "复刻" in tip,
                            min_maa=a.get("MinimumRequired")))
    return out


def _mtime(p: Path) -> tuple[int, int, int] | None:
    try:
        return version(p)
    except OSError:
        return None


@lru_cache(maxsize=4)
def _load(path: str, mtime: tuple[int, int, int], server: str) -> tuple[tuple[Activity, ...], str | None]:
    """→ (活动, 格式问题)。格式对不上：记进 sources.json，能解析的条目照样给（why_not 会带上这条问题）。"""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError:
        return (), None
    except ValueError:
        e = UpstreamFormat(SRC, "整个文件", "不是 JSON")
        sources.bad(SRC, e, effect="认不出哪些活动关 MAA 能导航")
        return (), e.message
    problem = None
    try:
        check(doc, server)
        sources.ok(SRC)
    except UpstreamFormat as e:
        sources.bad(SRC, e, effect="认不出哪些活动关 MAA 能导航")
        problem = e.message
    return tuple(parse(doc if isinstance(doc, dict) else {}, server)), problem


def check_tasks(doc) -> frozenset[str]:
    """resource/tasks/tasks.json：{任务名: 对象}。对不上抛 UpstreamFormat。"""
    if not isinstance(doc, dict):
        raise UpstreamFormat(TASKS_SRC, "最外层", "type")
    for k, v in doc.items():
        if not isinstance(v, dict):
            raise UpstreamFormat(TASKS_SRC, k, "type")
    return frozenset(doc)


@lru_cache(maxsize=4)
def _task_names(path: str, mtime: tuple[int, int, int]) -> frozenset[str]:
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
        names = check_tasks(doc)
    except OSError:
        return frozenset()
    except (ValueError, UpstreamFormat) as e:      # UpstreamFormat 也是 ValueError
        err = e if isinstance(e, UpstreamFormat) else UpstreamFormat(TASKS_SRC, "整个文件", "不是 JSON")
        sources.bad(TASKS_SRC, err, effect="活动关只认 MAA 列表里写明的几关")
        return frozenset()
    sources.ok(TASKS_SRC)
    return names


def available() -> bool:
    return _mtime(activity_file()) is not None


def _activities(server: str | None) -> tuple[Activity, ...]:
    p = activity_file()
    m = _mtime(p)
    return () if m is None else _load(str(p), m, server or _server())[0]


def activities(server: str | None = None) -> list[Activity]:
    """文件里这个服务器的全部活动关（不管开没开），已对上 stage_table。没有文件 → []。"""
    return [map_stages(a) for a in _activities(server)]


def problem(server: str | None = None) -> str | None:
    """活动列表文件的格式问题（没有问题、没有文件 → None）。"""
    p = activity_file()
    m = _mtime(p)
    return None if m is None else _load(str(p), m, server or _server())[1]


def _now() -> datetime:
    from maapilot.knowledge.calendar import GAME_TZ
    return datetime.now(GAME_TZ)


def _at(at) -> datetime:
    if at is None:
        return _now()
    if at.tzinfo is None:
        from maapilot.knowledge.calendar import GAME_TZ
        return at.replace(tzinfo=GAME_TZ)
    return at


@lru_cache(maxsize=4)
def _tasks_by_prefix(path: str, stamp: tuple[int, int, int]) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for name in _task_names(path, stamp):
        code, _, tail = name.partition("@")
        if tail == "SideStoryStage":
            out.setdefault(code.split("-", 1)[0], set()).add(code)
    return out


def supported_values(a: Activity) -> frozenset[str]:
    """MAA 能导航的关：列出的 + tasks.json 里有 `<编号>@SideStoryStage` 导航任务的同前缀关。"""
    out = set(a.listed)
    tp = tasks_file()
    m = _mtime(tp)
    if m is not None:
        index = _tasks_by_prefix(str(tp), m)
        for prefix in a.prefixes:
            out.update(index.get(prefix, ()))
    return frozenset(out)


def _zone_activity() -> dict[str, str]:
    """zoneId → 活动名（activity_table）。"""
    from maapilot.knowledge import stages
    return stages._activity_names()


def _matches(a: Activity, s: dict) -> bool:
    """stage_table 的一条活动关是不是这期活动的：编号前缀一样，或所在区域的活动名一样。"""
    code = s.get("code") or ""
    return code.split("-", 1)[0] in a.prefixes or _zone_activity().get(s.get("zoneId")) == a.name


def map_stages(a: Activity) -> Activity:
    """填上 stages：这期活动里 MAA 能导航的关在 stage_table 里的 stageId（只要普通难度的那份）。"""
    from maapilot.knowledge import stages
    try:
        by_code = stages._by_code()
    except Exception:                                    # noqa: BLE001 - 没有数据表
        return a
    sids = sorted(s["stageId"] for code in supported_values(a) for s in by_code.get(code, ())
                  if s.get("stageType") == "ACTIVITY" and s.get("difficulty") == "NORMAL"
                  and "#" not in s["stageId"] and _matches(a, s))
    return replace(a, stages=tuple(sids))


def current(at=None, server: str | None = None) -> list[Activity]:
    at = _at(at)
    return [map_stages(a) for a in _activities(server) if a.open_at(at)]


def for_stage(s: dict, server: str | None = None) -> Activity | None:
    """一条 stage_table 活动关属于文件里的哪期活动（不管开没开；有多个取最近开始的）。"""
    hits = (a for a in _activities(server) if _matches(a, s))
    latest = max(hits, key=lambda a: a.start, default=None)
    return map_stages(latest) if latest else None


def _short(t: datetime) -> str:
    return f"{t.month}月{t.day}日 {t:%H:%M}"


def why_not(s: dict, at=None, server: str | None = None) -> str:
    """活动关不能导航的原因（给人看）。"""
    at = _at(at)
    code = s.get("code") or s.get("stageId")
    name = _zone_activity().get(s.get("zoneId"))
    a = for_stage(s, server)
    bad = problem(server)
    if a is None and bad:
        return f"{bad}，判断不了 MAA 认不认这关"
    if a is None:
        return f"MAA 还不认这个活动的关卡（MAA 的活动列表里还没有「{name or code.split('-', 1)[0]}」）"
    if at < a.start:
        return f"「{a.name}」还没开始（{_short(a.start)} 开始）"
    if at >= a.end:
        return f"「{a.name}」已经结束（{_short(a.end)}），MAA 不再导航"
    vals = sorted(v for v in supported_values(a) if not v.startswith(REOPEN_PREFIX))
    return f"MAA 只支持「{a.name}」的 {'、'.join(vals) or '（没有列出关卡）'}，{code} 不在里面"


class MaaEvents:
    """给 stages._nav / _event_hit 用的 events（鸭子类型）：current(at) → 带 .stages / .zone_ids / .reopen 的活动。"""

    def __init__(self, server: str | None = None):
        self.server = server

    def current(self, at=None) -> list[Activity]:
        return current(at, self.server)

    def why_not(self, s: dict, at=None) -> str:
        return why_not(s, at, self.server)


def events() -> MaaEvents | None:
    """有 MAA 活动列表文件 → MaaEvents；没有 → None。"""
    return MaaEvents() if available() else None
