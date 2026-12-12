"""看板的面板数据（`GET /api/panels`，给 DSH 插件的「游戏画面」）和 agent 建的面板（`maapilot panel add / list / remove`）。

内置面板（builtin）：理智与剿灭、官方活动、卫戍协议，从现有的只读数据算：
- 理智：private/state/sanity.json 的快照（每 6 分钟回 1 点，`full_at` 是按快照算的回满时间）；
  剿灭：本周的记录（`maa_cmd.annihilation_week()`，跨周清零）。
- 官方活动：公告缓存（private/state/news.json，`knowledge.news`）里还没结束的活动和维护，开始早的在前。
- 卫戍协议：private/stronghold/<开局时间>.jsonl 每局的记录（"game" 一行是开局，"end" 里 event=result 是结算画面上读到的字）。

agent 建的面板（custom）存在 private/panels.json：`{panels: [{id, title, rows: [{label, source, arg}], ask, at}]}`。
每一行的值只从白名单（SOURCES）里的现成数据取，定义里不放代码、命令、文件路径。值是排好版的一句中文，取不到是 None。
一项数据读不到不影响别的（那一项 / 那一行是 None）。
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta

from maapilot import paths
from maapilot.cliutil import BAD_REQUEST, FAILED, CliError
from maapilot.tools import common

SANITY_MINUTES = 6                      # 理智每 6 分钟回 1 点
EVENTS_MAX = 6
GAMES_MAX = 5
MAX_PANELS = 12
MAX_ROWS = 8
TITLE_MAX = 12
LABEL_MAX = 8
ASK_MAX = 60
NOTE_MAX = 40
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,23}$")
_GAME_FILE = re.compile(r"^\d{8}-\d{6}\.jsonl$")


def _safe(fn, default=None):
    try:
        return fn()
    except Exception:                                   # noqa: BLE001 - 一项读不到不影响别的
        return default


def _now() -> datetime:
    return datetime.now().astimezone()


def _when(t: datetime, now: datetime | None = None) -> str:
    """几点：今天 18:30 / 明天 04:10 / 12月14日 04:10（按本机时区）。"""
    now = now or _now()
    t = t.astimezone(now.tzinfo)
    days = (t.date() - now.date()).days
    day = {0: "今天", 1: "明天", -1: "昨天"}.get(days, f"{t.month} 月 {t.day} 日")
    return f"{day} {t:%H:%M}"


def _count(n: int) -> str:
    if n >= 10000:
        return f"{n / 10000:.1f}".rstrip("0").rstrip(".") + " 万"
    return str(n)


def _short(s: str, n: int) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1] + "…"


# --- 内置面板 ------------------------------------------------------------------------------------------------------

def _sanity_snapshot() -> dict | None:
    d = common.read_json(paths.STATE / "sanity.json")
    if not isinstance(d, dict):
        return None
    cur, mx, at = d.get("current"), d.get("max"), common.parse_iso(d.get("at"))
    if not isinstance(cur, int) or not isinstance(mx, int) or mx <= 0 or at is None:
        return None
    return {"current": cur, "max": mx, "at": at}


def _full_at(s: dict) -> datetime | None:
    return None if s["current"] >= s["max"] else s["at"] + timedelta(minutes=SANITY_MINUTES * (s["max"] - s["current"]))


def annihilation() -> dict | None:
    """本周剿灭：{orundum, cap, runs, capped, week}；从来没记过 → None。"""
    if not (paths.STATE / "annihilation.json").exists():
        return None
    from maapilot.tools.maa_cmd import ORUNDUM_WEEKLY_CAP, annihilation_week
    w = annihilation_week()
    prog = w.get("progress") if isinstance(w.get("progress"), dict) else {}
    cap = int(prog.get("total") or ORUNDUM_WEEKLY_CAP)
    return {"orundum": int(w.get("orundum") or 0), "cap": cap, "runs": int(w.get("runs") or 0),
            "capped": bool(w.get("capped")), "week": w.get("week")}


def sanity() -> dict | None:
    s = _sanity_snapshot()
    if s is None:
        return None
    full = _full_at(s)
    return {"current": s["current"], "max": s["max"], "at": s["at"].isoformat(timespec="seconds"),
            "full_at": full.isoformat(timespec="seconds") if full else None,
            "annihilation": _safe(annihilation)}


def _event_title(title: str) -> str:
    t = re.sub(r"(活动)?即将开启|现已开启", "", title or "")
    t = re.sub(r"[【】]", " ", t)
    return _short(t, 24)


def events(now: datetime | None = None) -> dict | None:
    """官方日程里还没结束的活动和维护（开始早的在前，最多 6 条）；没有缓存或一条都没有 → None。"""
    from maapilot.knowledge import news
    d = news.load()
    if not d.get("items"):
        return None
    if not _safe(news.applies, True):                   # 这台的服务器不跟国服的日程
        return None
    now = now or _now()
    out = []
    for i in d["items"]:
        if not isinstance(i, dict):
            continue
        if i.get("kind") == "维护" and isinstance(i.get("maintenance"), dict):
            spans, kind = [i["maintenance"]], "maintenance"
        else:
            spans, kind = [w for w in i.get("windows") or [] if isinstance(w, dict)], "event"
        spans = [w for w in spans if common.parse_iso(w.get("end"))]
        if not spans:
            continue
        end = max(common.parse_iso(w["end"]) for w in spans)
        if end <= now:
            continue
        starts = [t for t in (common.parse_iso(w.get("start")) for w in spans) if t]
        start = min(starts) if starts else None
        out.append({"title": _event_title(i.get("title") or ""), "start": start.isoformat(timespec="seconds") if start else None,
                    "end": end.isoformat(timespec="seconds"), "kind": kind, "_key": start or end})
    if not out:
        return None
    out.sort(key=lambda e: e.pop("_key"))
    return {"at": d.get("at"), "items": out[:EVENTS_MAX]}


def _game(path) -> dict:
    """一局的记录 → {at, title, result}。"""
    head, result = None, None
    for ln in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(r, dict):
            continue
        if r.get("kind") == "game" and head is None:
            head = r
        elif r.get("kind") == "end" and r.get("event") == "result":
            result = r
    at = (head or {}).get("at") or datetime.strptime(path.stem, "%Y%m%d-%H%M%S").astimezone().isoformat(timespec="seconds")
    mode = (head or {}).get("mode")
    return {"at": at, "title": _short(mode, 16) if isinstance(mode, str) and mode.strip() else "卫戍协议",
            "result": _result(result)}


def _result(r: dict | None) -> str | None:
    """结算画面上读到的字 → 一句话；读到的不是这几种（或这局还没结算）→ None。"""
    if not r:
        return None
    seen = str(r.get("seen") or "")
    if "完成" in seen:
        return "通关"
    if "中断" in seen:
        return f"第 {r['round']} 回合失败" if isinstance(r.get("round"), int) else "失败"
    return None


def stronghold() -> dict | None:
    """最近几局卫戍协议（新的在前，最多 5 局）；没打过 → None。"""
    folder = paths.PRIVATE / "stronghold"
    if not folder.is_dir():
        return None
    files = sorted((p for p in folder.iterdir() if _GAME_FILE.match(p.name)), key=lambda p: p.name, reverse=True)
    games = [g for g in (_safe(lambda p=p: _game(p)) for p in files[:GAMES_MAX]) if g]
    return {"games": games} if games else None


# --- 白名单：agent 建的面板每一行能取的数据 ---------------------------------------------------------------------------

def src_sanity(_arg=None) -> str | None:
    s = _sanity_snapshot()
    if s is None:
        return None
    now = _now()
    cur = s["current"]
    if cur < s["max"]:
        cur = min(s["max"], cur + int((now - s["at"]).total_seconds() // (SANITY_MINUTES * 60)))
    if cur >= s["max"]:
        return f"{cur} / {s['max']}，已回满"
    full = _full_at(s)
    return f"约 {cur} / {s['max']}，预计{_when(full, now)} 回满" if full else f"约 {cur} / {s['max']}"


def src_annihilation(_arg=None) -> str | None:
    a = annihilation()
    if a is None:
        return None
    if a["capped"] or a["orundum"] >= a["cap"]:
        return f"本周已拿满（{a['orundum']}/{a['cap']} 合成玉）"
    if not a["runs"] and not a["orundum"]:
        return "本周还没打"
    return f"本周 {a['orundum']}/{a['cap']} 合成玉"


def _find_goal(title: str) -> tuple[dict, bool] | None:
    """标题（完整或唯一的前缀）→ (目标, 是不是还在清单里)；进行中的清单里找不到再找已结束的。"""
    from maapilot.flows import goals
    for path, current in ((paths.GOALS, True), (paths.GOALS_DONE, False)):
        if not path.exists():
            continue
        gf = goals.load(path)
        try:
            return goals.to_dict(goals.find(gf, title)), current
        except CliError:
            continue
    return None


def src_goal(title: str) -> str | None:
    found = _find_goal(title)
    if found is None:
        return None
    g, current = found
    status = (g.get("status") or "").strip()
    status = re.split(r"[（(，,；;\s]", status, maxsplit=1)[0] or None
    if not current:
        return f"已{status}" if status in ("完成", "放弃", "到期") else (status or "已结束")
    if g.get("expired"):
        return "已到期"
    out = status or "进行中"
    if g.get("days_left") is not None:
        d = g["days_left"]
        out += f"，剩 {d:g} 天" if d >= 1 else f"，今天到期（{_when(datetime.fromisoformat(g['deadline']))}）"
    return out


def src_goal_note(title: str) -> str | None:
    found = _find_goal(title)
    if found is None:
        return None
    notes = [ln.strip() for ln in (found[0].get("notes") or "").splitlines() if ln.strip().startswith(("-", "*"))]
    if not notes:
        return None
    text = re.sub(r"^[-*]\s*", "", notes[-1])
    m = re.match(r"(\d{1,2}-\d{1,2})[：:]\s*", text)             # 进展笔记开头的日期（goals update --note 加的）
    if m:
        text = text[m.end():]
        if text.startswith(m.group(1)):                             # agent 自己又写了一遍日期（可带时刻）
            text = re.sub(r"^\d{1,2}-\d{1,2}(?:\s+\d{1,2}:\d{2})?\s*[：:]?\s*", "", text)
    return _short(text, NOTE_MAX) or None


def _item_id(name: str) -> str:
    from maapilot.knowledge.items import resolve_item
    return resolve_item(name)


def src_depot(name: str) -> str | None:
    from maapilot.knowledge.items import depot_recognizable
    snap = common.read_json(paths.STATE / "depot.json")
    if not isinstance(snap, dict) or not isinstance(snap.get("items"), dict):
        return None
    iid = _item_id(name)
    n = snap["items"].get(iid)
    if n is None:
        return "0" if _safe(lambda: depot_recognizable(iid), False) else None
    return _count(int(n))


_CN = "零一二三四五六"


def src_operator(name: str) -> str | None:
    from maapilot.tools.calc import box_snapshot
    box, _ = box_snapshot()
    o = box.get(name)
    if not isinstance(o, dict) or o.get("elite") is None:
        return None
    parts = [f"精{o['elite']}" + (f" {o['level']}级" if o.get("level") else "")]
    if o.get("skill_level"):
        parts.append(f"技能 {o['skill_level']} 级")
    for s in sorted((s for s in o.get("skills") or [] if isinstance(s, dict)), key=lambda s: s.get("index") or 0):
        k, m = s.get("index"), s.get("mastery")
        if isinstance(k, int) and isinstance(m, int) and 0 < m <= 3 and 0 < k < len(_CN):
            parts.append(f"{_CN[k]}技能专{_CN[m]}")
    return "，".join(parts)


def src_daily(_arg=None) -> str | None:
    from maapilot.flows import daily
    from maapilot.tools import monitor
    if _safe(daily.running):
        return "正在进行"
    if _safe(daily.open_brief):
        return "跑完了，还没收尾"
    last = monitor.last_daily()
    if not last:
        return None
    at = common.parse_iso(last.get("at"))
    when = _when(at) if at else "上一次"
    if last.get("failed"):
        return f"{when}，有 {last['failed']} 项没做成"
    return f"{when}，没做完" if last.get("ok") is False else f"{when}，已完成"


def src_stronghold(_arg=None) -> str | None:
    s = stronghold()
    if not s:
        return None
    g = s["games"][0]
    at = common.parse_iso(g["at"])
    return "，".join(x for x in (_when(at) if at else None, g["title"], g["result"] or "没有结算") if x)


# 名字 → (取值的函数, 要不要参数, 说明)。说明会进 `panel add` 出错时的提示和 `panel list`。
SOURCES: dict[str, tuple] = {
    "sanity": (src_sanity, False, "理智：现在约多少、几点回满"),
    "annihilation": (src_annihilation, False, "本周剿灭拿了多少合成玉"),
    "daily": (src_daily, False, "上一次日常的结果"),
    "stronghold": (src_stronghold, False, "最近一局卫戍协议"),
    "goal": (src_goal, True, "goal:<目标标题>：目标的状态、剩几天"),
    "goal-note": (src_goal_note, True, "goal-note:<目标标题>：目标最新的一条进展"),
    "depot": (src_depot, True, "depot:<物品名>：仓库里有多少"),
    "operator": (src_operator, True, "operator:<干员名>：精英化、等级、技能、专精"),
}


def sources_text() -> str:
    return "；".join(f"{k}（{v[2]}）" for k, v in SOURCES.items())


def resolve(source: str, arg: str | None) -> str | None:
    spec = SOURCES.get(source)
    if spec is None:
        return None
    fn, needs, _ = spec
    if needs and not arg:
        return None
    v = _safe(lambda: fn(arg))
    return v if isinstance(v, str) and v else None


# --- private/panels.json --------------------------------------------------------------------------------------------

def _file():
    return paths.PRIVATE / "panels.json"


def load() -> list[dict]:
    """面板定义；文件没有 → []；读不了、格式不对 → CliError（panels_unreadable）。"""
    p = _file()
    if not p.exists():
        return []
    d = common.read_json(p)
    if not isinstance(d, dict) or not isinstance(d.get("panels"), list):
        raise CliError("panels_unreadable", "面板设置的文件读不了", hint=f"文件坏了：删掉 {common.rel(p)} 再重新加面板",
                       exit=FAILED)
    return [x for x in d["panels"] if isinstance(x, dict) and isinstance(x.get("id"), str)]


def _save(panels: list[dict]) -> None:
    paths.PRIVATE.mkdir(parents=True, exist_ok=True)
    common.write_json(_file(), {"panels": panels})


def resolved(panel: dict, *, with_source: bool = False) -> dict:
    rows = []
    for r in panel.get("rows") or []:
        if not isinstance(r, dict):
            continue
        row = {"label": str(r.get("label") or ""), "value": resolve(str(r.get("source") or ""), r.get("arg"))}
        if with_source:
            row["source"] = str(r.get("source") or "") + (f":{r['arg']}" if r.get("arg") else "")
        rows.append(row)
    return {"id": panel["id"], "title": str(panel.get("title") or ""), "rows": rows,
            "ask": panel.get("ask") if isinstance(panel.get("ask"), str) and panel.get("ask") else None}


def custom() -> list[dict]:
    return [resolved(p) for p in load()]


def api(now: datetime | None = None) -> dict:
    """`GET /api/panels` 的内容（契约见 docs/cli.md「monitor」、plugins/dsh/README.md）。"""
    return {"builtin": {"sanity": _safe(sanity), "events": _safe(lambda: events(now)), "stronghold": _safe(stronghold)},
            "custom": _safe(custom, [])}


# --- 命令 -------------------------------------------------------------------------------------------------------------

def _bad(code: str, message: str, hint: str | None = None) -> CliError:
    return CliError(code, message, hint=hint or f"每行写成 `名字=数据`，能用的数据：{sources_text()}", exit=BAD_REQUEST,
                    data={"sources": list(SOURCES)})


def _validate_arg(source: str, arg: str) -> None:
    """参数写的东西认不认得（认不出的名字退出码 2）；没有游戏数据时不核对。"""
    if source == "depot":
        from maapilot.knowledge.gamedata import UnknownNameError
        try:
            _item_id(arg)
        except UnknownNameError:
            raise _bad("unknown_item", f"认不出物品「{arg}」", hint="用游戏里的中文全名（如 聚合剂、龙门币）") from None
        except (OSError, ValueError):
            pass
    elif source == "operator":
        from maapilot.flows._common import check_operator
        try:
            check_operator(arg)
        except CliError as e:
            if e.code == "unknown_name":
                raise _bad("unknown_operator", f"认不出干员「{arg}」", hint="用游戏里的中文全名") from None
    elif source in ("goal", "goal-note"):
        if _find_goal(arg) is None:
            raise _bad("unknown_goal", f"没有叫「{arg}」的目标", hint="写目标清单里的标题（`goals list`）")


def parse_row(text: str) -> dict:
    """`名字=数据[:参数]` → {label, source, arg}。"""
    label, sep, spec = str(text).partition("=")
    label, spec = label.strip(), spec.strip()
    if not sep or not label or not spec:
        raise _bad("bad_row", f"这一行写错了：{text}")
    if len(label) > LABEL_MAX:
        raise _bad("label_too_long", f"行名「{label}」太长（最多 {LABEL_MAX} 个字）", hint="写短一点")
    source, _, arg = spec.partition(":")
    source, arg = source.strip(), arg.strip()
    if source not in SOURCES:
        raise _bad("unknown_source", f"没有「{source}」这种数据")
    if SOURCES[source][1] and not arg:
        raise _bad("missing_arg", f"「{source}」要写成 {source}:<…>")
    if not SOURCES[source][1] and arg:
        raise _bad("unexpected_arg", f"「{source}」后面不用写参数")
    if arg:
        _validate_arg(source, arg)
    return {"label": label, "source": source, "arg": arg or None}


def _new_id(panels: list[dict]) -> str:
    used = {p["id"] for p in panels}
    n = 1
    while f"p{n}" in used:
        n += 1
    return f"p{n}"


def add(title: str, rows: list[str], ask: str | None = None, panel_id: str | None = None) -> dict:
    title = " ".join(str(title or "").split())
    if not title:
        raise _bad("bad_title", "面板要有标题", hint="--title 写一个短标题")
    if len(title) > TITLE_MAX:
        raise _bad("title_too_long", f"标题太长（最多 {TITLE_MAX} 个字）", hint="写短一点")
    if not rows:
        raise _bad("no_rows", "面板至少要有一行")
    if len(rows) > MAX_ROWS:
        raise _bad("too_many_rows", f"一个面板最多 {MAX_ROWS} 行", hint="拆成两个面板，或去掉几行")
    ask = " ".join(str(ask).split()) if ask else None
    if ask and len(ask) > ASK_MAX:
        raise _bad("ask_too_long", f"问的话太长（最多 {ASK_MAX} 个字）", hint="写短一点")
    if panel_id is not None and not _ID.match(panel_id):
        raise _bad("bad_id", f"编号「{panel_id}」不对", hint="编号只用小写字母、数字、连字符，最多 24 个字符")
    parsed = [parse_row(r) for r in rows]
    panels = load()
    old = next((p for p in panels if p["id"] == panel_id), None) if panel_id else \
        next((p for p in panels if p.get("title") == title), None)
    if old is None and len(panels) >= MAX_PANELS:
        raise _bad("too_many_panels", f"最多 {MAX_PANELS} 个面板", hint="先 `panel remove` 不要的")
    panel = {"id": old["id"] if old else (panel_id or _new_id(panels)), "title": title, "rows": parsed, "ask": ask,
             "at": common.iso()}
    if old:
        panels[panels.index(old)] = panel
    else:
        panels.append(panel)
    _save(panels)
    return {"panel": resolved(panel, with_source=True), "replaced": old is not None, "count": len(panels)}


def remove(panel_id: str) -> dict:
    panels = load()
    keep = [p for p in panels if p["id"] != panel_id]
    if len(keep) == len(panels):
        raise CliError("unknown_panel", f"没有编号是「{panel_id}」的面板", hint="`panel list` 看现有的编号",
                       exit=BAD_REQUEST, data={"ids": [p["id"] for p in panels]})
    _save(keep)
    return {"removed": panel_id, "count": len(keep)}


def cmd_add(args) -> dict:
    return add(args.title, args.row or [], ask=args.ask, panel_id=args.id)


def cmd_list(args) -> dict:
    return {"panels": [resolved(p, with_source=True) for p in load()],
            "sources": [{"name": k, "arg": v[1], "about": v[2]} for k, v in SOURCES.items()]}


def cmd_remove(args) -> dict:
    return remove(args.id)


def register(sub) -> None:
    g = sub.add_parser("panel", help="「游戏画面」下面用户要的面板（不碰模拟器）")
    gs = g.add_subparsers(dest="sub", metavar="<子命令>")
    p = gs.add_parser("add", help="加一个面板（同编号或同标题的就改它）")
    p.add_argument("--title", required=True, help="面板标题")
    p.add_argument("--row", action="append", help="一行：名字=数据[:参数]，可写多次（最多 8 行）")
    p.add_argument("--ask", help="点面板上的提问按钮时填进输入框的一句话")
    p.add_argument("--id", help="面板编号（改已有的面板时写；不写就新编一个）")
    p.set_defaults(func=cmd_add, command="panel add")
    p = gs.add_parser("list", help="现有的面板和每行现在的值")
    p.set_defaults(func=cmd_list, command="panel list")
    p = gs.add_parser("remove", help="删掉一个面板")
    p.add_argument("id", help="面板编号")
    p.set_defaults(func=cmd_remove, command="panel remove")
