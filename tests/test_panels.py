"""看板的面板数据（GET /api/panels）和 agent 建的面板（`maapilot panel add / list / remove`）。"""
from __future__ import annotations

import json
import threading
import urllib.request
from datetime import datetime, timedelta

import pytest

from maapilot import cli, paths
from maapilot.cliutil import CliError
from maapilot.knowledge.calendar import week_start
from maapilot.tools import monitor, panels

NOW = datetime(2026, 12, 12, 10, 0).astimezone()


def _iso(t: datetime) -> str:
    return t.astimezone().isoformat(timespec="seconds")


def _state(name: str, data) -> None:
    paths.STATE.mkdir(parents=True, exist_ok=True)
    (paths.STATE / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def now(monkeypatch):
    monkeypatch.setattr(panels, "_now", lambda: NOW)
    return NOW


@pytest.fixture
def names(monkeypatch):
    """不靠游戏数据表认物品和干员名。"""
    ids = {"聚合剂": "30115", "龙门币": "4001", "合成玉": "4003"}

    def item_id(name):
        from maapilot.knowledge.gamedata import UnknownNameError
        if name not in ids:
            raise UnknownNameError(name)
        return ids[name]

    def check_operator(name):
        if name not in ("遥", "重岳"):
            raise CliError("unknown_name", name, exit=2)
        return {}

    from maapilot.flows import _common
    from maapilot.knowledge import items
    monkeypatch.setattr(panels, "_item_id", item_id)
    monkeypatch.setattr(items, "depot_recognizable", lambda iid: iid != "4003")
    monkeypatch.setattr(_common, "check_operator", check_operator)


GOALS = """# 目标清单

## 遥 精2
- 状态：进行中
- 对象：干员 遥 → 精2 1级
- 原话：练遥
- 同意：2026-12-07 17:16，龙门币约 30 万
- 花合成玉/源石：否
- 期限：{deadline}

分解与进展（agent 自由写）：
- 12-07：12-07 17:38：刷了 1-7
- 12-11：还差聚合剂 4，等加工站
"""

DONE = """# 结束的目标

## 重岳 专三
- 状态：完成
- 对象：干员 重岳 → 技能3 专3
- 原话：练
- 同意：2026-12-01
- 花合成玉/源石：否
- 结束：2026-12-05
"""


def _goals(deadline: datetime) -> None:
    paths.PRIVATE.mkdir(parents=True, exist_ok=True)
    paths.GOALS.write_text(GOALS.format(deadline=f"{deadline:%Y-%m-%d %H:%M}"), encoding="utf-8")
    paths.GOALS_DONE.write_text(DONE, encoding="utf-8")


def _game(name: str, lines: list[dict]) -> None:
    d = paths.PRIVATE / "stronghold"
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in lines) + "坏行{\n", encoding="utf-8")


# --- 内置面板 ------------------------------------------------------------------------------------------------------

def test_sanity_and_annihilation():
    assert panels.sanity() is None
    at = datetime(2026, 12, 12, 8, 0).astimezone()
    _state("sanity.json", {"at": _iso(at), "current": 100, "max": 130, "source": "skland"})
    s = panels.sanity()
    assert s["current"] == 100 and s["max"] == 130 and s["at"] == _iso(at)
    assert datetime.fromisoformat(s["full_at"]) == at + timedelta(minutes=180)
    assert s["annihilation"] is None                                   # 没记过剿灭

    _state("sanity.json", {"at": _iso(at), "current": 135, "max": 130})
    assert panels.sanity()["full_at"] is None                         # 已经满（溢出）了

    wk = week_start().date().isoformat()
    _state("annihilation.json", {"week": wk, "runs": 2, "orundum": 800, "capped": False})
    assert panels.sanity()["annihilation"] == {"orundum": 800, "cap": 1800, "runs": 2, "capped": False, "week": wk}
    _state("annihilation.json", {"week": "2020-01-06", "runs": 5, "orundum": 1800, "capped": True})
    a = panels.sanity()["annihilation"]                               # 上周的记录：这周清零
    assert a["week"] == wk and a["orundum"] == 0 and a["capped"] is False


def _news(items):
    _state("news.json", {"at": "2026-12-12T01:00:00+08:00", "items": items, "told": {}})


def _w(label, start, end):
    return {"label": label, "start": start, "end": end}


def test_events_only_current_and_upcoming_soonest_first(now):
    assert panels.events() is None
    _news([
        {"cid": "1", "title": "旧活动 活动即将开启", "kind": "活动", "windows": [_w("关卡", "2026-11-01T04:00:00+08:00", "2026-11-20T03:59:00+08:00")]},
        {"cid": "2", "title": "【未许之地】 复刻即将开启", "kind": "其他",
         "windows": [_w("关卡", "2026-12-16T04:00:00+08:00", "2026-12-26T03:59:00+08:00"),
                     _w("商店", "2026-12-16T04:00:00+08:00", "2026-12-30T03:59:00+08:00")]},
        {"cid": "3", "title": "星星不愿入睡 活动即将开启", "kind": "活动",
         "windows": [_w("关卡", "2026-12-02T12:00:00+08:00", "2026-12-23T03:59:00+08:00")]},
        {"cid": "4", "title": "12月14日闪断更新公告", "kind": "维护",
         "maintenance": {"start": "2026-12-14T10:00:00+08:00", "end": "2026-12-14T10:10:00+08:00"}, "windows": []},
        {"cid": "5", "title": "制作组通讯", "kind": "其他", "windows": []},
    ])
    e = panels.events()
    assert e["at"] == "2026-12-12T01:00:00+08:00"
    assert [(i["title"], i["kind"]) for i in e["items"]] == [
        ("星星不愿入睡", "event"), ("12月14日闪断更新公告", "maintenance"), ("未许之地 复刻", "event")]
    assert e["items"][2]["start"] == "2026-12-16T04:00:00+08:00" and e["items"][2]["end"] == "2026-12-30T03:59:00+08:00"
    _news([{"cid": str(n), "title": f"活动{n}", "kind": "活动",
            "windows": [_w("关卡", f"2026-12-{13 + n}T04:00:00+08:00", "2026-12-31T03:59:00+08:00")]} for n in range(9)])
    assert [i["title"] for i in panels.events()["items"]] == [f"活动{n}" for n in range(6)]
    _news([{"cid": "1", "title": "旧", "kind": "活动", "windows": [_w("x", "2026-11-01T04:00:00+08:00", "2026-11-02T04:00:00+08:00")]}])
    assert panels.events() is None                                    # 全都结束了


def test_stronghold_games_newest_first():
    assert panels.stronghold() is None
    _game("20261210-110446.jsonl", [{"at": "2026-12-10T11:04:46+08:00", "kind": "game", "mode": "规程等级10"},
                                     {"kind": "end", "event": "disconnected", "seen": "重新同步", "round": 5},
                                     {"kind": "end", "event": "result", "seen": "模拟中断", "lives": 0, "round": 14}])
    _game("20261210-125148.jsonl", [{"at": "2026-12-10T12:51:48+08:00", "kind": "game", "mode": "规程等级10"},
                                     {"kind": "end", "event": "result", "seen": "模拟完成", "lives": 16, "round": 14}])
    _game("20261211-090000.jsonl", [{"at": "2026-12-11T09:00:00+08:00", "kind": "game", "mode": None},
                                     {"kind": "end", "event": "result", "seen": "看不懂的字", "round": 3}])
    _game("20261212-020725.jsonl", [{"kind": "round", "round": 1}])     # 没有开局那一行、还没结算
    (paths.PRIVATE / "stronghold" / "openings.json").write_text("{}", encoding="utf-8")
    (paths.PRIVATE / "stronghold" / "20261212-020725").mkdir()
    g = panels.stronghold()["games"]
    assert [x["result"] for x in g] == [None, None, "通关", "第 14 回合失败"]
    assert g[1]["title"] == "卫戍协议" and g[2]["title"] == "规程等级10"
    assert g[0]["title"] == "卫戍协议" and datetime.fromisoformat(g[0]["at"]).hour == 2
    for n in range(4):
        _game(f"20261209-0{n}0000.jsonl", [{"kind": "game", "at": "x", "mode": "m"}])
    assert len(panels.stronghold()["games"]) == 5
    assert ".jsonl" not in json.dumps(panels.stronghold(), ensure_ascii=False)


def test_api_shape_with_nothing():
    assert panels.api() == {"builtin": {"sanity": None, "events": None, "stronghold": None}, "custom": []}


def test_a_broken_source_does_not_break_the_others(monkeypatch, now, names):
    _state("sanity.json", {"at": _iso(NOW), "current": 10, "max": 130})
    _state("news.json", "不是对象")
    monkeypatch.setattr(panels, "stronghold", lambda: 1 / 0)
    panels.add("看板", ["理智=sanity", "卷=stronghold", "仓库=depot:聚合剂"])
    _state("depot.json", {"at": _iso(NOW), "items": "坏的"})
    out = panels.api()
    assert out["builtin"]["sanity"]["current"] == 10
    assert out["builtin"]["events"] is None and out["builtin"]["stronghold"] is None
    assert out["custom"][0]["rows"] == [{"label": "理智", "value": "约 10 / 130，预计今天 22:00 回满"},
                                        {"label": "卷", "value": None}, {"label": "仓库", "value": None}]
    (paths.PRIVATE / "panels.json").write_text("{坏", encoding="utf-8")
    assert panels.api()["custom"] == [] and panels.api()["builtin"]["sanity"] is not None


# --- 白名单里的数据 ----------------------------------------------------------------------------------------------------

def test_sources_sanity_and_annihilation(now):
    assert panels.resolve("sanity", None) is None
    _state("sanity.json", {"at": _iso(NOW - timedelta(hours=1)), "current": 50, "max": 130})
    assert panels.resolve("sanity", None) == "约 60 / 130，预计今天 17:00 回满"
    _state("sanity.json", {"at": _iso(NOW - timedelta(hours=20)), "current": 50, "max": 130})
    assert panels.resolve("sanity", None) == "130 / 130，已回满"
    assert panels.resolve("annihilation", None) is None
    wk = week_start().date().isoformat()
    _state("annihilation.json", {"week": wk, "runs": 0, "orundum": 0, "capped": False})
    assert panels.resolve("annihilation", None) == "本周还没打"
    _state("annihilation.json", {"week": wk, "runs": 2, "orundum": 800, "capped": False})
    assert panels.resolve("annihilation", None) == "本周 800/1800 合成玉"
    _state("annihilation.json", {"week": wk, "runs": 5, "orundum": 1800, "capped": True})
    assert panels.resolve("annihilation", None) == "本周已拿满（1800/1800 合成玉）"


def test_sources_goals(now):
    assert panels.resolve("goal", "遥 精2") is None
    _goals(datetime.now().astimezone() + timedelta(days=3, hours=2))
    assert panels.resolve("goal", "遥 精2").startswith("进行中，剩 3")
    assert panels.resolve("goal", "遥").startswith("进行中")              # 唯一的前缀
    assert panels.resolve("goal-note", "遥 精2") == "还差聚合剂 4，等加工站"
    assert panels.resolve("goal", "重岳 专三") == "已完成"
    assert panels.resolve("goal", "没有这个") is None
    _goals(datetime.now().astimezone() - timedelta(hours=1))
    assert panels.resolve("goal", "遥 精2") == "已到期"


def test_goal_note_strips_dates_but_not_stage_names():
    _goals(datetime.now().astimezone() + timedelta(days=3))
    text = paths.GOALS.read_text(encoding="utf-8").replace("- 12-11：还差聚合剂 4，等加工站\n", "")
    paths.GOALS.write_text(text, encoding="utf-8")
    assert panels.resolve("goal-note", "遥 精2") == "刷了 1-7"


def test_sources_depot_operator_daily_stronghold(now, names):
    assert panels.resolve("depot", "聚合剂") is None                       # 没有仓库快照
    _state("depot.json", {"at": _iso(NOW), "items": {"30115": 8, "4001": 3156000}})
    assert panels.resolve("depot", "聚合剂") == "8"
    assert panels.resolve("depot", "龙门币") == "315.6 万"
    _state("depot.json", {"at": _iso(NOW), "items": {}})
    assert panels.resolve("depot", "聚合剂") == "0"                        # 仓库识别认得、没有 → 0
    assert panels.resolve("depot", "合成玉") is None                       # 仓库识别不认 → 不知道

    assert panels.resolve("operator", "遥") is None
    _state("box.json", {"at": _iso(NOW), "operators": {
        "遥": {"elite": 2, "level": 1, "skill_level": 7, "skills": [{"index": 1, "mastery": 0}, {"index": 3, "mastery": 3}]},
        "重岳": {"elite": 0, "level": 1}}})
    assert panels.resolve("operator", "遥") == "精2 1级，技能 7 级，三技能专三"
    assert panels.resolve("operator", "重岳") == "精0 1级"
    assert panels.resolve("operator", "没有") is None

    assert panels.resolve("daily", None) is None
    paths.REPORTS.mkdir(parents=True)
    (paths.REPORTS / "2026-12-12-0440.json").write_text(json.dumps(
        {"started_at": _iso(NOW.replace(hour=4, minute=40)), "ok": True, "failed": [], "lines": ["好"]}), encoding="utf-8")
    assert panels.resolve("daily", None) == "今天 04:40，已完成"
    (paths.REPORTS / "2026-12-12-0500.json").write_text(json.dumps(
        {"started_at": _iso(NOW.replace(hour=5)), "ok": False, "failed": [{"task": "mall"}, {"task": "recruit"}]}),
        encoding="utf-8")
    assert panels.resolve("daily", None) == "今天 05:00，有 2 项没做成"

    _game("20261212-020725.jsonl", [{"at": _iso(NOW.replace(hour=2)), "kind": "game", "mode": "规程等级10"},
                                     {"kind": "end", "event": "result", "seen": "模拟完成", "round": 14}])
    assert panels.resolve("stronghold", None) == "今天 02:00，规程等级10，通关"
    assert panels.resolve("nope", None) is None and panels.resolve("depot", None) is None


# --- panel add / list / remove ---------------------------------------------------------------------------------------

def _run(capsys, *argv):
    code = cli.main(list(argv))
    return code, json.loads(capsys.readouterr().out)


def test_add_replace_list_remove(capsys, names, now):
    _goals(datetime.now().astimezone() + timedelta(days=3))
    code, env = _run(capsys, "panel", "add", "--title", "遥的进度", "--row", "目标=goal:遥 精2", "--row", "聚合剂=depot:聚合剂",
                     "--ask", "遥还差什么？")
    assert code == 0 and env["ok"] and env["command"] == "panel add"
    p = env["data"]["panel"]
    assert p["id"] == "p1" and p["ask"] == "遥还差什么？" and env["data"]["replaced"] is False
    assert p["rows"][0]["source"] == "goal:遥 精2" and p["rows"][1]["value"] is None
    stored = json.loads((paths.PRIVATE / "panels.json").read_text(encoding="utf-8"))
    assert stored["panels"][0]["rows"][0] == {"label": "目标", "source": "goal", "arg": "遥 精2"}

    code, env = _run(capsys, "panel", "add", "--title", "遥的进度", "--row", "理智=sanity")       # 同标题：改它
    assert env["data"]["replaced"] is True and env["data"]["count"] == 1
    code, env = _run(capsys, "panel", "add", "--title", "资源", "--row", "剿灭=annihilation", "--id", "res")
    assert env["data"]["panel"]["id"] == "res" and env["data"]["count"] == 2
    code, env = _run(capsys, "panel", "add", "--title", "资源 2", "--row", "日常=daily", "--id", "res")   # 同编号：改它
    assert env["data"]["replaced"] is True

    code, env = _run(capsys, "panel", "list")
    assert code == 0 and [p["title"] for p in env["data"]["panels"]] == ["遥的进度", "资源 2"]
    assert {s["name"] for s in env["data"]["sources"]} == set(panels.SOURCES)
    assert panels.custom()[1] == {"id": "res", "title": "资源 2", "rows": [{"label": "日常", "value": None}], "ask": None}

    code, env = _run(capsys, "panel", "remove", "p1")
    assert code == 0 and env["data"] == {"removed": "p1", "count": 1}
    code, env = _run(capsys, "panel", "remove", "p1")
    assert code == 2 and env["error"]["code"] == "unknown_panel"


@pytest.mark.parametrize("rows, code", [
    (["理智"], "bad_row"),
    (["=sanity"], "bad_row"),
    (["理智=mana"], "unknown_source"),
    (["理智=sanity:1"], "unexpected_arg"),
    (["仓库=depot"], "missing_arg"),
    (["仓库=depot:不存在的东西"], "unknown_item"),
    (["干员=operator:不存在"], "unknown_operator"),
    (["目标=goal:没有这个目标"], "unknown_goal"),
    (["一个很长很长的名字=sanity"], "label_too_long"),
    ([f"行{n}=sanity" for n in range(9)], "too_many_rows"),
    ([], "no_rows"),
])
def test_add_rejects_bad_rows(capsys, names, rows, code):
    argv = ["panel", "add", "--title", "看板"]
    for r in rows:
        argv += ["--row", r]
    exit_code, env = _run(capsys, *argv)
    assert exit_code == 2 and env["error"]["code"] == code
    assert not (paths.PRIVATE / "panels.json").exists()
    if code in ("unknown_source", "bad_row", "missing_arg"):
        assert all(name in env["error"]["hint"] for name in panels.SOURCES)


def test_add_limits(capsys):
    assert _run(capsys, "panel", "add", "--title", "一二三四五六七八九十一二三", "--row", "a=sanity")[1]["error"]["code"] == "title_too_long"
    assert _run(capsys, "panel", "add", "--title", "x", "--row", "a=sanity", "--id", "坏 编号")[1]["error"]["code"] == "bad_id"
    assert _run(capsys, "panel", "add", "--title", "x", "--row", "a=sanity", "--ask", "问" * 61)[1]["error"]["code"] == "ask_too_long"
    for n in range(panels.MAX_PANELS):
        assert _run(capsys, "panel", "add", "--title", f"面板{n}", "--row", "a=sanity")[0] == 0
    code, env = _run(capsys, "panel", "add", "--title", "再来一个", "--row", "a=sanity")
    assert code == 2 and env["error"]["code"] == "too_many_panels"
    assert _run(capsys, "panel", "add", "--title", "面板3", "--row", "b=daily")[0] == 0     # 改已有的不算多


def test_corrupt_file_is_reported_not_overwritten(capsys):
    paths.PRIVATE.mkdir(parents=True, exist_ok=True)
    (paths.PRIVATE / "panels.json").write_text("{坏", encoding="utf-8")
    code, env = _run(capsys, "panel", "add", "--title", "x", "--row", "a=sanity")
    assert code == 1 and env["error"]["code"] == "panels_unreadable"
    assert (paths.PRIVATE / "panels.json").read_text(encoding="utf-8") == "{坏"


# --- HTTP ---------------------------------------------------------------------------------------------------------

def test_http_api_panels(now):
    _state("sanity.json", {"at": _iso(NOW), "current": 10, "max": 130})
    panels.add("资源", ["理智=sanity"], ask="理智怎么安排？")
    httpd = monitor.ThreadingHTTPServer(("127.0.0.1", 0), monitor.make_handler(monitor.Screen(), None))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{httpd.server_address[1]}/api/panels"
        with urllib.request.urlopen(url, timeout=5) as r:
            assert r.status == 200 and r.headers.get("Content-Type").startswith("application/json")
            body = json.loads(r.read().decode("utf-8"))
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert set(body) == {"builtin", "custom"} and set(body["builtin"]) == {"sanity", "events", "stronghold"}
    assert body["builtin"]["sanity"]["current"] == 10 and body["builtin"]["events"] is None
    assert body["custom"] == [{"id": "p1", "title": "资源", "rows": [{"label": "理智", "value": "约 10 / 130，预计今天 22:00 回满"}],
                               "ask": "理智怎么安排？"}]
