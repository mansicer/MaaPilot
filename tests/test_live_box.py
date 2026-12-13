"""现场练度（live_box）：森空岛滞后时用我们在游戏里读到 / 做成的练度补上，按项取高；一天后还对不上的当可能读错。"""
import json
from datetime import timedelta

import pytest

from maapilot import cli, paths
from maapilot.tools import calc, common, copilot_cmd, doctor, live_box

from test_goals_remove import goal, needs_items, run, write


def box(at=None, **ops):
    common.write_json(paths.STATE / "box.json", {"at": at or common.iso(), "source": "skland", "operators": ops})


def skills(*m):
    return [{"index": i + 1, "mastery": v} for i, v in enumerate(m)]


# 10-14 的真事：专3 04:58 练完，05:13 森空岛还是专2
SAKIKO = {"elite": 2, "level": 60, "skill_level": 7, "skills": skills(0, 2, 3)}


def test_overlay_takes_higher_per_part():
    box(丰川祥子=SAKIKO, 能天使={"elite": 1, "level": 80, "skill_level": 7, "skills": skills(0, 0, 0)})
    live_box.record("丰川祥子", source="op progress", mastery={2: 3})
    live_box.record("能天使", source="op progress", elite=2, level=1)
    ops, _ = calc.box_snapshot()
    s = ops["丰川祥子"]
    assert [x["mastery"] for x in s["skills"]] == [0, 3, 3] and s["level"] == 60
    assert s["live"]["source"] == "op progress" and s["live"]["parts"] == ["mastery2"]
    a = ops["能天使"]
    assert (a["elite"], a["level"]) == (2, 1) and a["live"]["parts"] == ["elite"]
    assert calc.raw_box_snapshot()[0]["丰川祥子"]["skills"][1]["mastery"] == 2     # 原快照不动


def test_snapshot_ahead_wins():
    box(能天使={"elite": 2, "level": 40, "skill_level": 7, "skills": skills(0, 0, 2)})
    live_box.record("能天使", source="state op", elite=2, level=1, skill_level=6)
    a = calc.box_snapshot()[0]["能天使"]
    assert (a["elite"], a["level"], a["skill_level"]) == (2, 40, 7) and "live" not in a


def test_record_keeps_max_and_prunes_caught_up():
    old = (common.now() - timedelta(minutes=30)).isoformat(timespec="seconds")
    box(at=old, 丰川祥子=SAKIKO)
    live_box.record("丰川祥子", source="op progress", mastery={2: 3})
    live_box.record("丰川祥子", source="state op", elite=2, level=50, skill_level=7)   # 低于快照的不算数
    e = live_box.load()["丰川祥子"]
    assert e["mastery"] == {"2": 3} and e["source"] == "state op"
    box(丰川祥子={**SAKIKO, "skills": skills(0, 3, 3)})                     # 森空岛追上来了
    live_box.record("能天使", source="op progress", skill_level=7)
    assert set(live_box.load()) == {"能天使"}


def test_old_reading_snapshot_still_lower_is_suspect(capsys):
    then = common.now() - timedelta(hours=30)
    common.write_json(paths.STATE / "live.json", {"operators": {"丰川祥子": {
        "mastery": {"2": 3}, "at": then.isoformat(timespec="seconds"), "source": "op progress"}}})
    box(丰川祥子=SAKIKO)
    assert calc.box_snapshot()[0]["丰川祥子"]["skills"][1]["mastery"] == 2                 # 不再采用
    (s,) = live_box.suspects()
    assert s["name"] == "丰川祥子" and s["parts"] == ["mastery2"]
    lines = doctor.brief_lines({**_brief_base(), "live_suspects": [s]})
    assert any("练度可能读错了：丰川祥子" in l for l in lines)


def test_partial_read_does_not_revive_suspect_module():
    # 旧格式只有整名干员的时间。更晚的快照已明确否定专精和 X 模组。
    old = common.iso(common.now() - timedelta(days=3))
    common.write_json(paths.STATE / "live.json", {"operators": {"泥岩": {
        "at": old, "source": "state op", "modules": {"X": 3}, "mastery": {"2": 3}}}})
    box(at=common.iso(common.now() - timedelta(hours=1)), 泥岩={
        "elite": 2, "level": 90, "skills": skills(0, 2),
        "modules": [{"type": "X", "level": 1, "locked": True}]})
    req = {"name": "泥岩", "requirements": {"module": 1, "module_level": 3}}

    def gaps():
        return copilot_cmd.annotate_oper(req, copilot_cmd.load_box(), {})["gaps"]

    assert gaps() == ["要χ模组，现在没有"]
    live_box.record("泥岩", source="state op", elite=2, level=90, skill_level=7)
    assert gaps() == ["要χ模组，现在没有"]
    live_box.record("泥岩", source="state op", modules={"X": 1, "Y": 2})
    live_box.record("泥岩", source="op progress", mastery={1: 3, 2: 2})
    assert gaps() == ["要χ模组，现在没有"]
    assert live_box.suspects() == [{"name": "泥岩", "at": old, "source": "state op", "parts": ["mastery2", "moduleX"]}]
    op = copilot_cmd.load_box()["泥岩"]
    assert op["skills"] == skills(3, 2)
    assert {m["type"]: m["level"] for m in op["modules"]} == {"X": 1, "Y": 2}

    live_box.record("泥岩", source="state op", modules={"X": 3})  # 确实重读了 X，只有 X 恢复采用
    assert gaps() == []
    assert live_box.suspects()[0]["parts"] == ["mastery2"]


def test_later_snapshot_ages_only_the_parts_not_reconfirmed(monkeypatch):
    now = common.now()
    live_box.record("泥岩", source="state op", elite=2, level=90, skill_level=7, modules={"X": 3, "Y": 3})
    monkeypatch.setattr(common, "now", lambda: now + timedelta(days=2))
    live_box.record("泥岩", source="state op", elite=2, level=None, modules={"Y": 3})
    box(泥岩={"elite": 2, "level": 60, "skill_level": 6,
            "modules": [{"type": "X", "level": 2}, {"type": "Y", "level": 2}]})
    op = copilot_cmd.load_box()["泥岩"]
    assert op["level"] == 60 and op["skill_level"] == 6
    assert {m["type"]: m["level"] for m in op["modules"]} == {"X": 2, "Y": 3}
    assert live_box.suspects()[0]["parts"] == ["elite", "skill_level", "moduleX"]


@pytest.mark.parametrize("snapshot", [{"elite": 2, "level": None}, {"elite": 1, "level": 80}])
def test_unread_level_remains_unknown_until_confirmed(snapshot):
    box(at=common.iso(common.now() - timedelta(hours=1)), 泥岩=snapshot)
    live_box.record("泥岩", source="state op", elite=2, level=None)
    req = {"name": "泥岩", "requirements": {"elite": 2, "level": 60}}
    op = copilot_cmd.annotate_oper(req, copilot_cmd.load_box(), {})
    assert op["current"]["elite"] == 2 and op["current"]["level"] is None
    assert op["gaps"] == [] and op["unknown"] == ["等级"]

    live_box.record("泥岩", source="state op", elite=2, level=1)
    live_box.record("泥岩", source="state op", elite=2, level=None)
    assert live_box.load()["泥岩"]["level"] == 1
    op = copilot_cmd.annotate_oper(req, copilot_cmd.load_box(), {})
    assert op["gaps"] == ["要精2 60级，现在精2 1级"] and not op["unknown"]


@needs_items
def test_unknown_level_is_an_estimate_only_for_costs():
    from maapilot.flows import goals
    box(泥岩={"elite": 2, "level": None})
    check = goals.verify("干员 泥岩 → 精2 60级")
    assert check["verified"] is None and not check["short"]
    ops, _ = calc.box_snapshot()
    _, frm, assumed = calc.operator_need("泥岩", {"elite": 2, "level": 60}, {}, ops)
    assert frm["level"] == 1 and any("等级不知道" in reason for reason in assumed)
    assert ops["泥岩"]["level"] is None


def test_later_maa_snapshot_does_not_contradict_missing_fields():
    live_box.record("泥岩", source="state op", elite=2, level=90, skill_level=7,
                    mastery={2: 3}, modules={"X": 3, "Y": 1})
    live_box.record("泥岩", source="state op", modules={"X": 0, "Y": 2})
    live_box.record("泥岩", source="state op", modules={})
    assert live_box.load()["泥岩"]["modules"] == {"X": 3, "Y": 2}
    later = (common.now() + timedelta(days=3)).isoformat()
    maa = {"泥岩": {"elite": 2, "level": 90}}
    common.write_json(paths.STATE / "box.json", {"at": later, "source": "maa", "operators": maa})
    live_box.record("能天使", source="state op", skill_level=7)  # 顺带清理追上的条目
    op = calc.box_snapshot()[0]["泥岩"]
    assert op["skills"] == [{"index": 2, "mastery": 3}] and op["skill_level"] == 7
    assert {m["type"]: m["level"] for m in op["modules"]} == {"X": 3, "Y": 2}
    assert calc.raw_box_snapshot()[0] == maa
    assert not live_box.suspects()

    box(at=later, 泥岩={**maa["泥岩"], "skills": skills(0, 2)})
    assert live_box.suspects()[0]["parts"] == ["mastery2"]
    op = calc.box_snapshot()[0]["泥岩"]
    assert op["skills"] == skills(0, 2) and len(op["modules"]) == 2


@needs_items
def test_partial_modules_only_verify_the_read_type():
    from maapilot.flows import goals
    box(泥岩={"elite": 2, "level": 90})
    live_box.record("泥岩", source="state op", modules={"X": 2})
    op = calc.box_snapshot()[0]["泥岩"]
    assert calc.current_module_level("泥岩", "X", op) == 2
    assert calc.current_module_level("泥岩", "Y", op) is None
    assert goals.verify("干员 泥岩 → 模组X 2级")["verified"] is True
    assert goals.verify("干员 泥岩 → 模组Y 1级")["verified"] is None
    current = calc._current_from_box("泥岩", {"module": {"X": 3, "Y": 1}}, {}, op)
    assert current["module"] == {"X": 2}
    box(泥岩={"elite": 2, "level": 90, "modules": [
        {"id": "uniequip_002_mudrok", "level": 3}, {"id": "uniequip_003_mudrok", "level": 1, "locked": True}]})
    op = calc.box_snapshot()[0]["泥岩"]
    assert calc.current_module_level("泥岩", "X", op) == 3
    assert calc.current_module_level("泥岩", "Y", op) == 0
    assert goals.verify("干员 泥岩 → 模组Y 1级")["verified"] is False


def test_unknown_level_does_not_erase_known_unlock():
    live_box.record("泥岩", source="state op", modules={"X": 0})
    current = {"elite": 2, "modules": [{"type": "X", "locked": False, "level": None}]}
    assert live_box.overlay({"泥岩": current}, None)["泥岩"] == current


@needs_items
def test_locked_module_expires_even_without_a_new_box(monkeypatch):
    from maapilot.flows import goals
    now = common.now().replace(microsecond=0)
    monkeypatch.setattr(common, "now", lambda: now)
    box(泥岩={"elite": 2, "level": 90})
    live_box.record("泥岩", source="state op", modules={"X": 3, "Y": 0})
    req = {"name": "泥岩", "requirements": {"module": 2}}

    def check():
        op = copilot_cmd.annotate_oper(req, copilot_cmd.load_box(), {})
        return op["gaps"], op["unknown"], goals.verify("干员 泥岩 → 模组Y 1级")["verified"]

    now += timedelta(hours=23)
    assert check() == (["要γ模组，现在没有"], [], False)
    live_box.record("泥岩", source="state op", modules={"X": 3})
    now += timedelta(hours=1)
    assert check() == ([], ["γ模组"], None)
    assert copilot_cmd.load_box()["泥岩"]["live"]["parts"] == ["moduleX"]
    assert not live_box.suspects()
    live_box.record("泥岩", source="state op", modules={"Y": 0})
    assert check() == (["要γ模组，现在没有"], [], False)
    live_box.record("泥岩", source="state op", modules={"Y": 1})
    assert check() == ([], [], True)


def test_legacy_locked_module_expires_after_maa_refresh():
    then = common.iso(common.now() - timedelta(days=2))
    common.write_json(paths.STATE / "live.json", {"operators": {"泥岩": {
        "at": then, "source": "state op", "modules": {"Y": 0}}}})
    maa = {"泥岩": {"elite": 2, "level": 90}}
    common.write_json(paths.STATE / "box.json", {"source": "maa", "at": common.iso(), "operators": maa})
    assert copilot_cmd.load_box() == maa
    assert live_box.overlay(maa, None) == maa
    assert not live_box.suspects()


@needs_items
@pytest.mark.parametrize("level", [1, 2])
def test_old_unlocked_module_proves_only_a_minimum(monkeypatch, level):
    from maapilot.flows import goals
    now = common.now()
    box(泥岩={"elite": 2, "level": 90})
    live_box.record("泥岩", source="state op", modules={"X": level, "Y": 3})
    monkeypatch.setattr(common, "now", lambda: now + timedelta(days=2))

    def check(required):
        req = {"name": "泥岩", "requirements": {"module": 1, "module_level": required}}
        op = copilot_cmd.annotate_oper(req, copilot_cmd.load_box(), {})
        return op["gaps"], op["unknown"], goals.verify(f"干员 泥岩 → 模组X {required}级")["verified"]

    assert check(level) == ([], [], True)
    assert check(3) == ([], ["χ模组等级"], None)
    assert goals.verify("干员 泥岩 → 模组Y 3级")["verified"] is True
    ops, _ = calc.box_snapshot()
    target = {"module": {"X": 3}}
    _, frm, assumed = calc.operator_need("泥岩", target, {}, ops)
    assert frm["module"]["X"] == level and any("模组X" in why for why in assumed)
    assert not calc.operator_need("泥岩", target, {"module": {"X": 2}}, ops)[2]
    live_box.record("泥岩", source="state op", modules={"X": level})
    assert check(3) == ([f"要χ模组 3级，现在 {level}级"], [], False)


def _brief_base():
    return {"setup_done": True, "guard_stop": None, "goals": [], "goals_active": 0, "last_daily": None,
            "schedule": {"installed": False, "times": []}, "news": {}, "sources": [], "unseen_problems": []}


@pytest.mark.parametrize("plan,rows,want", [
    ({"skill_mastery": [0, 3, 0]},
     [{"step": "技能2 专3", "result": "Success", "detail": "AlreadySatisfied", "skill_mastery": [0, 3, 0]}],
     {"mastery": {"2": 3}}),
    ({"skill_mastery": [0, 0, 3]},                                            # 开了专2：现在至少专1
     [{"step": "技能3 专3", "result": "Success", "detail": "PrerequisiteTraining", "skill_mastery": [0, 0, 2]}],
     {"mastery": {"3": 1}}),
    ({"elite": 2, "skill_level": 7},
     [{"step": "精英化到精2", "result": "Success", "detail": "Completed", "elite": 2},
      {"step": "技能升到 7 级", "result": "Success", "detail": "AlreadySatisfied"}],
     {"elite": 2, "level": 1, "skill_level": 7}),
    ({"elite": 2}, [{"step": "精英化到精2", "result": "Failed", "detail": "ResourceInsufficient"}], None),
])
def test_from_progress(plan, rows, want):
    live_box.from_progress("能天使", plan, rows)
    e = live_box.load().get("能天使")
    if want is None:
        assert e is None
    else:
        assert {k: e[k] for k in want} == want and e["source"] == "op progress"


def test_goal_done_with_live_reading(capsys):
    box(丰川祥子=SAKIKO)
    write(goal("丰川祥子 技能2专3", "干员 丰川祥子 → 技能2 专3"))
    code, env = run(capsys, "goals", "remove", "丰川祥子 技能2专3", "--status", "完成", "--reason", "专3 练完")
    assert code == 3 and env["error"]["code"] == "not_achieved"
    live_box.record("丰川祥子", source="op progress", mastery={2: 3})
    code, env = run(capsys, "goals", "remove", "丰川祥子 技能2专3", "--status", "完成", "--reason", "专3 练完")
    assert code == 0, env
    assert "op progress 的现场读数）" in paths.GOALS_DONE.read_text(encoding="utf-8")


@needs_items
def test_calc_need_uses_live_reading(capsys):
    box(丰川祥子=SAKIKO)
    live_box.record("丰川祥子", source="op progress", mastery={2: 3})
    assert cli.main(["calc", "need", "干员 丰川祥子 → 技能2 专3"]) == 0
    d = json.loads(capsys.readouterr().out)["data"]
    assert not d["need"]["items"] and d["need"]["lmd"] == 0
