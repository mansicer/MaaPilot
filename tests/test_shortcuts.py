"""op upgrade / mastery、craft：快捷脚本换成假的，Game 换成假的，不碰模拟器。"""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from maapilot import cli, paths
from maapilot.crew import core, lock
from maapilot.crew import craft as crew_craft
from maapilot.crew import manufacture, mastery, shop, upgrade
from maapilot.flows import craft as craft_flow
from maapilot.flows import op
from maapilot.knowledge import items, recipes


def run(capsys, *argv):
    code = cli.main(list(argv))
    return code, json.loads(capsys.readouterr().out)


class FakeGame:
    def __init__(self, *a, **k):
        pass

    def save(self, name):
        paths.DEBUG_DIR.mkdir(parents=True, exist_ok=True)
        p = paths.DEBUG_DIR / f"{name}.png"
        p.write_bytes(b"png")
        return p


@pytest.fixture(autouse=True)
def device(monkeypatch):
    monkeypatch.setattr(lock, "external_maa_pids", lambda: [])
    monkeypatch.setattr(core, "Game", FakeGame)
    paths.PRIVATE.mkdir(parents=True, exist_ok=True)
    paths.CONFIG.write_text("emulator: {address: 'emu:1'}\n", encoding="utf-8")
    monkeypatch.setattr(op, "check_operator", lambda name: {"max_levels": [50, 80, 90], "skills": 3})


def journal_rows():
    return [json.loads(ln) for p in paths.LOGS.glob("*.jsonl") for ln in p.read_text(encoding="utf-8").splitlines()]


def test_upgrade_ok(capsys, monkeypatch):
    seen = {}

    def one(g, name, elite, level, skill):
        seen.update(name=name, elite=elite, level=level, skill=skill)
        return {"name": name, "elite": 2, "level": 1, "skill": 7, "reached": True, "start": {"elite": 1, "level": 70}}
    monkeypatch.setattr(upgrade, "upgrade_one", one)
    monkeypatch.setattr(upgrade, "leave_list_unfiltered", lambda g: None)
    code, out = run(capsys, "op", "upgrade", "遥", "--elite", "2", "--level", "1", "--skill", "7")
    assert code == 0, out
    assert seen == {"name": "遥", "elite": 2, "level": 1, "skill": 7}
    assert out["data"]["before"] == {"elite": 1, "level": 70} and out["data"]["after"]["elite"] == 2
    assert out["data"]["shot"].endswith("op_upgrade_遥.png")
    (row,) = journal_rows()
    assert row["command"] == "op upgrade" and row["ok"] is True
    assert lock.current() is None


def test_state_op_reads_max_and_cap_from_same_frame(monkeypatch):
    # Mon3tr: the full panel only saw MAX, the dial only saw /90.
    frame = object()
    g = FakeGame()
    g.screencap = lambda: frame

    def ocr(roi, img=None):
        assert img is frame
        if roi == upgrade.PANEL_ROI:
            return [core.OcrHit("MAX", (1186, 135, 47, 20), 1)]
        assert roi == (850, 80, 200, 135)
        return [core.OcrHit("/90", (967, 169, 50, 28), 1)]

    g.ocr = ocr
    monkeypatch.setattr(upgrade, "PANEL_TRIES", 1)
    assert upgrade.read_panel(g, [50, 80, 90], readonly=True) == (90, 90)
    with pytest.raises(upgrade.UpgradeError):
        upgrade.read_panel(g, [50, 80, 90])


@pytest.mark.parametrize("digits,score", [("", 1), ("70", 1), ("160", 1), ("60", .89), ("60", .9)])
def test_upgrade_requires_matching_cap(monkeypatch, digits, score):
    g = FakeGame()
    g.screencap = lambda: object()
    g.ocr = lambda roi, img=None: (
        [core.OcrHit("50", (879, 107, 100, 66), 1), core.OcrHit("160", (967, 169, 51, 29), .9)]
        if roi == upgrade.PANEL_ROI else [core.OcrHit(digits, (982, 166, 35, 33), score)])
    monkeypatch.setattr(upgrade, "PANEL_TRIES", 1)
    if digits == "60" and score >= .9:
        assert upgrade.read_panel(g, [45, 60, 70]) == (50, 60)
    else:
        with pytest.raises(upgrade.UpgradeError):
            upgrade.read_panel(g, [45, 60, 70])


def test_only_state_op_accepts_inferred_cap(capsys, monkeypatch):
    from maapilot.flows import _common
    from maapilot.tools import live_box
    info = {"max_levels": [50, 80, 90], "skills": 3}
    monkeypatch.setattr(_common, "check_operator", lambda name: info)
    monkeypatch.setattr(upgrade, "_open_operator_page", lambda g, name: info)
    frames = Mock(side_effect=object)
    monkeypatch.setattr(FakeGame, "screencap", frames, raising=False)
    monkeypatch.setattr(FakeGame, "ocr", lambda g, roi, img: [
        core.OcrHit("90", (877, 104, 102, 71), 1), core.OcrHit("MAX", (1188, 136, 44, 18), 1)], raising=False)
    monkeypatch.setattr("time.sleep", lambda _: None)
    monkeypatch.setattr(upgrade, "read_rank", lambda g, **kw: 7)
    monkeypatch.setattr(upgrade, "read_details", lambda *a: ([0, 3, None], None))
    monkeypatch.setattr(upgrade.opmodules, "read_modules", lambda *a: (None, []))
    monkeypatch.setattr(upgrade, "leave_list_unfiltered", lambda g: None)
    monkeypatch.setattr(upgrade, "upgrade_one", lambda *a: pytest.fail("不能使用推断的等级开始培养"))
    code, out = run(capsys, "state", "op", "遥", "--full")
    assert code == 0 and out["data"]["level"] == 90
    assert frames.call_count == 2
    assert out["data"]["unread"] == ["专精", "模组"]
    assert live_box.load()["遥"]["mastery"] == {"1": 0, "2": 3}
    assert run(capsys, "op", "upgrade", "遥", "--skill", "7")[0] == 1
    assert op._verify_upgrade(FakeGame(), "遥", 2, 90, 7, Exception()) is None


@pytest.mark.parametrize("frames, expected", [
    (["80", "70", "80"], None),      # 精一 70 被错认成 80；不连续的两次不算
    (["80", None, "80"], None),
    (["80", "80-no-max", "80"], None),
    (["80", "80-dial-70", "80"], None),
    (["80", "toast", "80", None], None),
    (["80", "/70"], (1, 70)),       # 后一帧明确读到上限
    (["70", "80", "80"], (2, 80)),
    (["/70"], (1, 70)),              # 直接读到上限不用等第二帧
])
def test_state_op_inferred_phase_needs_consecutive_frames(capsys, monkeypatch, frames, expected):
    from maapilot.flows import _common
    from maapilot.tools import live_box
    info = {"max_levels": [50, 70, 80], "skills": 2}
    monkeypatch.setattr(_common, "check_operator", lambda name: info)
    monkeypatch.setattr(upgrade, "_open_operator_page", lambda g, name: info)
    monkeypatch.setattr(upgrade, "read_rank", lambda *a, **kw: 7)
    monkeypatch.setattr(upgrade, "read_details", lambda *a: pytest.fail("精英化未知时不应读取专精和模组"))
    monkeypatch.setattr(upgrade, "leave_list_unfiltered", lambda g: None)
    monkeypatch.setattr("time.sleep", lambda _: None)
    capture = Mock(side_effect=frames)
    monkeypatch.setattr(FakeGame, "screencap", capture, raising=False)

    def ocr(g, roi, img):
        if img is None:
            return []
        if img == "toast":
            return [core.OcrHit("等级提升", (910, 100, 80, 42), 1)]
        if img == "80-dial-70" and roi == upgrade.LEVEL_BADGE_ROI:
            return [core.OcrHit("70", (877, 104, 102, 71), 1)]
        if img.startswith("/"):
            hit = core.OcrHit(img, (967, 169, 50, 28), 1)
        else:
            hit = core.OcrHit(img[:2], (877, 104, 102, 71), 1)
        # 同一帧换区域再识别一遍，仍只能算一次。
        if roi != upgrade.PANEL_ROI or img.endswith("no-max"):
            return [hit]
        return [hit, core.OcrHit("MAX", (1188, 136, 44, 18), 1)]

    monkeypatch.setattr(FakeGame, "ocr", ocr, raising=False)
    live_box.record("拉普兰德", source="state op", elite=1, level=70)
    before = live_box.load()
    flags = ["--full"] if expected is None else []
    code, out = run(capsys, "state", "op", "拉普兰德", *flags)
    assert code == 0 and capture.call_count == len(frames)
    data = out["data"]
    if expected is None:
        assert data["elite"] is None and data["level"] is None
        assert {"精英化", "等级"} <= set(data["unread"]) and data["shot"]
        assert data["skill_level"] == 7 and live_box.load() == before
    else:
        assert (data["elite"], data["level"]) == expected


@pytest.mark.parametrize("levels,want", [(["70", "70"], 70), (["70", "80", "70"], None)])
def test_readonly_level_and_cap_from_separate_regions(monkeypatch, levels, want):
    # 拉普兰德：主区域看清 /70，小区域才看清等级。不能把 170 当成上限。
    g = FakeGame()
    g.screencap = Mock(side_effect=levels)
    g.ocr = lambda roi, img: (
        [core.OcrHit("(70)", (877, 105, 103, 71), .85), core.OcrHit("/70", (971, 170, 46, 27), .89)]
        if roi == upgrade.PANEL_ROI else
        [core.OcrHit(img, (878, 105, 103, 72), 1), core.OcrHit("170", (969, 169, 48, 28), .85)])
    monkeypatch.setattr("time.sleep", lambda _: None)
    assert upgrade.read_panel(g, [50, 70, 80], readonly=True) == (want, 70)
    assert g.screencap.call_count == len(levels)


@pytest.mark.parametrize("elite, flags", [(2, ()), (1, ()), (1, ("--full",)), (0, ("--full",))])
def test_state_op_skips_extra_recognition(capsys, monkeypatch, elite, flags):
    from maapilot.flows import _common
    from maapilot.tools import live_box
    monkeypatch.setattr(_common, "check_operator", lambda name: {"skills": 3})
    monkeypatch.setattr(upgrade, "read_operator", lambda g, name, **kw: {"elite": elite, "level": 50, "skill": 7})
    monkeypatch.setattr(upgrade, "read_details", lambda *a: pytest.fail("不应读取额外练度"))
    monkeypatch.setattr(upgrade, "leave_list_unfiltered", lambda g: None)
    code, out = run(capsys, "state", "op", "遥", *flags)
    assert code == 0 and out["data"]["unread"] == ([] if flags else ["专精", "模组"])
    assert "mastery" not in out["data"] and "equipped_module" not in out["data"]
    assert "mastery" not in live_box.load()["遥"]


@pytest.mark.parametrize("available", [True, False])
def test_state_op_full_no_modules_vs_missing_table(capsys, monkeypatch, available):
    from maapilot.flows import _common
    from maapilot.knowledge import gamedata

    def entries(name):
        if not available:
            raise gamedata.ModuleDataUnavailable()
        return []

    monkeypatch.setattr(gamedata, "modules_of", entries)
    monkeypatch.setattr(_common, "check_operator", lambda name: {"skills": 2})
    monkeypatch.setattr(upgrade, "read_operator", lambda *a, **kw: {"elite": 2, "level": 70, "skill": 7})
    monkeypatch.setattr(upgrade, "read_details", lambda *a: ([0, 2], None))
    monkeypatch.setattr(upgrade, "leave_list_unfiltered", lambda g: None)
    code, out = run(capsys, "state", "op", "遥", "--full")
    assert code == 0
    assert out["data"]["modules"] == ([] if available else None)
    assert out["data"]["unread"] == ([] if available else ["模组"])


def test_state_op_full_caches_inventory_not_selection(capsys, monkeypatch):
    from maapilot.flows import _common
    from maapilot.tools import common, copilot_cmd, live_box
    monkeypatch.setattr(_common, "check_operator", lambda name: {"skills": 3})
    monkeypatch.setattr(upgrade, "read_operator", lambda *a, **kw: {"elite": 2, "level": 90, "skill": 7})
    monkeypatch.setattr(upgrade, "leave_list_unfiltered", lambda g: None)
    equipped = {"type": "Y", "level": 2}
    monkeypatch.setattr(upgrade, "read_details", lambda *a: ([0, 3, 2], equipped))
    modules = [{"type": "X", "level": 3, "unlocked": True}, {"type": "Y", "level": 2, "unlocked": True}]
    monkeypatch.setattr(upgrade.opmodules, "read_modules", lambda *a: (modules, []))
    args = ("state", "op", "泥岩", "--full")
    code, out = run(capsys, *args)
    assert code == 0 and out["data"]["unread"] == []
    assert out["data"]["equipped_module"] == equipped and out["data"]["modules"] == modules
    modules[0].update(level=None, unlocked=None)
    assert run(capsys, *args)[1]["data"]["unread"] == ["模组"]
    saved = live_box.load()["泥岩"]
    assert saved["modules"] == {"X": 3, "Y": 2} and "equipped_module" not in saved
    common.write_json(paths.STATE / "box.json", {"source": "maa", "operators": {"泥岩": {"elite": 2}}})
    req = {"name": "泥岩", "requirements": {"module": 1, "module_level": 3}}
    result = copilot_cmd.annotate_oper(req, copilot_cmd.load_box(), {})
    assert result["have"] and not result["gaps"] and not result["unknown"]


@pytest.fixture
def full_op(monkeypatch):
    from maapilot.flows import _common
    g = Mock()
    g.save.side_effect = lambda name: paths.DEBUG_DIR / f"{name}.jpg"
    g.ctrl.connected = True
    monkeypatch.setattr(core, "Game", lambda: g)
    monkeypatch.setattr(_common, "check_operator", lambda name: {"skills": 3})
    monkeypatch.setattr(upgrade, "read_operator", Mock(return_value={"elite": 2, "level": 90, "skill": 7}))
    monkeypatch.setattr(upgrade, "_read_mastery", Mock(side_effect=[0, 3, 2]))
    monkeypatch.setattr(upgrade.opmodules, "read_equipped", Mock(return_value=None))
    monkeypatch.setattr(upgrade, "leave_list_unfiltered", Mock())
    return g


@pytest.mark.parametrize("rank, badges, expected", [
    (1, [None, None], [0, 0]),
    (6, [None, None], [0, 0]),
    (7, [None, None], [None, None]),
    (None, [None, None], [None, None]),
    (2, [3, None], [3, None]),  # 等级和徽记矛盾时，不用等级推断。
])
def test_full_op_mastery_before_rank_seven(capsys, monkeypatch, full_op, rank, badges, expected):
    from maapilot.flows import _common
    from maapilot.tools import live_box
    monkeypatch.setattr(_common, "check_operator", lambda name: {"skills": 2})
    upgrade.read_operator.return_value = {"elite": 2, "level": 1, "skill": rank}
    upgrade._read_mastery.side_effect = badges
    modules = [{"type": "Y", "level": 0, "unlocked": False}]
    monkeypatch.setattr(upgrade.opmodules, "read_modules", lambda *a: (modules, []))
    code, out = run(capsys, "state", "op", "蓝毒", "--full")
    data = out["data"]
    assert code == 0 and data["modules"] == modules
    assert data["mastery"] == expected and ("专精" in data["unread"]) == (None in expected)
    assert live_box.load()["蓝毒"].get("mastery", {}) == {
        str(i): m for i, m in enumerate(expected, 1) if m is not None}


@pytest.mark.parametrize("stage", ["details", "modules"])
def test_full_op_optional_failure_keeps_confirmed_readings(capsys, monkeypatch, full_op, stage):
    from maapilot.tools import live_box
    live_box.record("泥岩", source="state op", modules={"Y": 3})
    failure = RuntimeError("OCR failed")
    if stage == "details":
        monkeypatch.setattr(upgrade, "read_details", Mock(side_effect=failure))
    else:
        monkeypatch.setattr(upgrade.opmodules, "read_modules", Mock(side_effect=failure))
    code, out = run(capsys, "state", "op", "泥岩", "--full")
    data = out["data"]
    assert code == 0 and data["skill_level"] == 7 and data["shot"].endswith("state_op_泥岩.jpg")
    assert "OCR failed" in data["detail_error"]
    assert data["unread"] == (["专精", "模组"] if stage == "details" else ["模组"])
    cached = live_box.load()["泥岩"]
    assert (cached["elite"], cached["level"], cached["skill_level"]) == (2, 90, 7)
    assert cached["modules"] == {"Y": 3}
    assert cached.get("mastery") == (None if stage == "details" else {"1": 0, "2": 3, "3": 2})
    upgrade.leave_list_unfiltered.assert_called_once_with(full_op)


def test_full_op_second_page_failure_keeps_first_page(capsys, monkeypatch, full_op):
    from maapilot.crew import opmodules
    from maapilot.tools import live_box
    monkeypatch.setattr(opmodules, "_entries", lambda name: [{"typeName2": "X"}, {"typeName2": "Y"}])
    monkeypatch.setattr(opmodules, "_cards", lambda *a: {"X": 2})
    full_op.find.return_value = SimpleNamespace(center=(1195, 578))
    full_op.ocr.side_effect = [[], RuntimeError("OCR failed")]
    code, out = run(capsys, "state", "op", "泥岩", "--full")
    data = out["data"]
    assert code == 0 and data["unread"] == ["模组"]
    assert [m["level"] for m in data["modules"]] == [2, None]
    assert len(data["module_shots"]) == 2
    assert live_box.load()["泥岩"]["modules"] == {"X": 2}
    full_op.back.assert_called_once()
    upgrade.leave_list_unfiltered.assert_called_once_with(full_op)


def test_full_op_management_button_error_keeps_equipped_type(capsys, monkeypatch, full_op):
    from maapilot.tools import live_box
    monkeypatch.setattr(upgrade.opmodules, "_entries", lambda name: [{"typeName2": "X"}, {"typeName2": "Y"}])
    upgrade.opmodules.read_equipped.return_value = {"type": "Y", "level": 2}
    full_op.find.side_effect = RuntimeError("OCR failed")
    code, out = run(capsys, "state", "op", "泥岩", "--full")
    assert code == 0 and out["data"]["unread"] == ["模组"]
    assert [m["level"] for m in out["data"]["modules"]] == [None, 2]
    assert live_box.load()["泥岩"]["modules"] == {"Y": 2}
    full_op.tap_hit.assert_not_called()


def test_full_op_equipped_ocr_failure_keeps_mastery(capsys, full_op):
    from maapilot.tools import live_box
    upgrade._read_mastery.side_effect = [0, 3, None]
    upgrade.opmodules.read_equipped.side_effect = RuntimeError("OCR failed")
    code, out = run(capsys, "state", "op", "泥岩", "--full")
    assert code == 0 and out["data"]["unread"] == ["专精", "模组"]
    assert out["data"]["mastery"] == [0, 3, None]
    assert live_box.load()["泥岩"]["mastery"] == {"1": 0, "2": 3}


@pytest.mark.parametrize("stage", ["basic", "disconnect", "connection_error"])
def test_full_op_does_not_hide_read_or_device_failure(capsys, full_op, stage):
    if stage == "basic":
        upgrade.read_operator.side_effect = RuntimeError("OCR failed")
    elif stage == "disconnect":
        full_op.ctrl.connected = False
        full_op.screencap.side_effect = RuntimeError("no image")
    else:
        full_op.screencap.side_effect = ConnectionError("offline")
    code, out = run(capsys, "state", "op", "泥岩", "--full")
    assert code == 1 and out["error"]["code"] == "shortcut_failed"
    if stage != "basic":
        upgrade.leave_list_unfiltered.assert_called_once_with(full_op)


@pytest.mark.parametrize("text,want", [
    ("RANK 1", 1), ("RANK7", 7), ("RANK|", 1), ("RANK 丨", 1), ("RANK S", 5), ("RANK G", 6),
    ("RANK 0", None), ("RANK 8", None), ("RANK 10", None), ("RANKING", None), ("RANK T", None), ("RANK Z", None),
])
def test_readonly_rank_is_one_digit_after_label(text, want):
    g = FakeGame()
    g.ocr = lambda roi: [core.OcrHit(text, (1164, 360, 63, 21), 0.86)]
    g.find = lambda *a: None
    assert upgrade.read_rank(g, readonly=True) == want
    if text in ("RANK|", "RANK 丨", "RANK S", "RANK G"):
        assert upgrade.read_rank(g) is None
    if text == "RANK Z":  # Z 可能是 2 或 7，专精按钮可独立确认 7 级
        g.find = lambda *a: True
        assert upgrade.read_rank(g, readonly=True) == 7


def test_upgrade_panel_and_strict_rank():
    g = Mock()
    hits = [core.OcrHit("8O", (879, 107, 100, 66), 1), core.OcrHit("/9O", (967, 169, 51, 29), 1)]
    assert upgrade._parse_panel(hits, [50, 80, 90]) == (80, 90)
    g.find.return_value = None
    for text, rank in (("RANK 4", 4), ("RANK 4 升级", None), ("RANK 10", None), ("RANK 8", None)):
        g.ocr.return_value = [core.OcrHit(text, (1164, 360, 63, 21), 1)]
        assert upgrade.read_rank(g) == rank


@pytest.mark.parametrize("marks, on_detail, want, backs", [
    ([False, True, True], False, {"X": 2, "Y": 1}, 1),  # 管理页加载慢
    ([True, False, True], False, {"X": 2, "Y": 1}, 1),  # 滑动后暂时没读到标记
    ([True, False, False, False], False, {"X": 2}, 1),  # 保留第一屏的读数
    ([True, False, False, False], True, {"X": 2}, 0),  # 已回到详情页
    ([False, False, False], False, {}, 0),  # 从没确认过进入，不能盲按返回
])
def test_module_page_retry_and_cleanup(monkeypatch, marks, on_detail, want, backs):
    from maapilot.crew import opmodules
    g = Mock()
    g.find.side_effect = [SimpleNamespace(center=(1195, 578)), object() if on_detail else None]
    g.find_word.side_effect = marks
    monkeypatch.setattr("time.sleep", lambda _: None)
    monkeypatch.setattr(opmodules, "_cards", Mock(side_effect=[{"X": 2}, {"Y": 1}]))
    levels, shots = {}, []
    opmodules._inspect(g, "泥岩", [{"typeName2": "X"}, {"typeName2": "Y"}], levels, shots)
    assert len(shots) == marks.count(True) and levels == want
    assert g.back.call_count == backs and g.swipe.call_count == int(bool(want))
    assert g.wait.call_count == backs


def test_module_page_return_timeout_does_not_discard_cards(monkeypatch):
    from maapilot.crew import opmodules
    g = Mock()
    g.find.return_value = SimpleNamespace(center=(1195, 578))
    g.wait.side_effect = TimeoutError()
    monkeypatch.setattr(opmodules, "_cards", lambda *a: {"X": 3})
    levels, shots = {}, []
    opmodules._inspect(g, "泥岩", [{"typeName2": "X"}], levels, shots)
    assert levels == {"X": 3} and len(shots) == 1
    g.back.assert_called_once()
    g.swipe.assert_not_called()


def test_module_page_returns_after_ocr_exception():
    from maapilot.crew import opmodules
    g = Mock()
    g.find.return_value = SimpleNamespace(center=(1195, 578))
    g.ocr.side_effect = RuntimeError("OCR failed")
    with pytest.raises(RuntimeError, match="OCR failed"):
        opmodules._inspect(g, "泥岩", [{"typeName2": "X"}], {}, [])
    g.back.assert_called_once()
    g.swipe.assert_not_called()


@pytest.mark.parametrize("symbol,kind", [("χ", "X"), ("γ", "Y"), ("α", "A"), ("δ", "D"), ("β", "B")])
def test_module_symbols_agree_with_game_data(monkeypatch, symbol, kind):
    from maapilot.crew import opmodules
    from maapilot.knowledge import gamedata
    from maapilot.tools import calc
    entry = {"typeName1": "ABC", "typeName2": kind}
    monkeypatch.setattr(gamedata, "modules_of", lambda name: [entry])
    for label in (symbol, symbol.upper(), kind, kind.lower()):
        assert opmodules.code("ABC-" + label) == "ABC" + kind
        assert gamedata.find_module("干员", label) is entry
        assert calc.parse_parts(f"模组{label} 2级")["module"] == {kind: 2}


def test_equipped_a_requires_unique_type(monkeypatch):
    import numpy as np

    from maapilot.crew import opmodules
    g = FakeGame()
    g.ocr = lambda roi, img: [core.OcrHit("CCRA", (1080, 570, 50, 20), 1),
                              core.OcrHit("STAGE3", (1160, 532, 80, 24), 1)]
    img = np.zeros((720, 1280, 3), dtype=np.uint8)
    entries = []
    monkeypatch.setattr(opmodules.gamedata, "modules_of", lambda name: entries)
    assert opmodules.read_equipped(g, img, "干员") is None
    entries.append({"typeName1": "CCR", "typeName2": "A"})
    assert opmodules.read_equipped(g, img, "干员") == {"type": "A", "level": 3}
    entries.append({"typeName1": "CCR", "typeName2": "D"})
    assert opmodules.read_equipped(g, img, "干员") is None


def test_module_code_requires_matching_name_and_type():
    from maapilot.crew import opmodules
    entry = {"typeName1": "FGT", "typeName2": "X", "uniEquipName": "夜深人静"}
    title = core.OcrHit("夜深人静", (1030, 170, 120, 20), 1)
    assert opmodules._card_matches("FCTX", entry, 927, 219, [title])
    assert not opmodules._card_matches("FCTY", entry, 927, 219, [title])
    other = core.OcrHit("自由的代价", title.box, 1)
    assert not opmodules._card_matches("FCTX", entry, 927, 219, [other])


def test_module_symbol_ocr_requires_the_exact_prefix_and_title():
    from maapilot.crew import opmodules
    entry = {"typeName1": "ISW", "typeName2": "A", "uniEquipName": "菲亚梅塔特限证章"}
    title = core.OcrHit(entry["uniEquipName"], (1010, 453, 196, 27), 1)
    # 真机上 α 有时读成 O，或多带一个竖笔。裁剪后的截图反而能读对。
    for label in ("ISW O", "ISW αl"):
        assert opmodules._card_matches(opmodules.code(label), entry, 926, 510, [title])
        assert not opmodules._card_matches(opmodules.code(label), entry, 926, 510, [])
    for label in ("ISW", "ISWY", "ISWAB", "ISWOX", "1SWO"):
        assert not opmodules._card_matches(label, entry, 926, 510, [title])


def test_module_stage_requires_a_confirmed_button():
    import numpy as np

    from maapilot.crew.opmodules import _stage
    img = np.full((720, 1280, 3), 48, dtype=np.uint8)
    x, y = 877, 220
    img[y-71:y-64, x+239:x+246] = 68
    assert _stage(img, x, y, set()) is None  # 只有数字，没有升级标志
    for dy in (36, 48):
        img[y+dy-3:y+dy+4, x-3:x+4] = 205
    assert _stage(img, x, y, set()) == 2
    img[y-71:y-64, x+207:x+214] = 68
    assert _stage(img, x, y, set()) is None  # 两个数字的特征同时出现
    assert _stage(img, x, y, {"MAX", "解锁"}) is None


def test_upgrade_partial_target_reads_current(capsys, monkeypatch):
    monkeypatch.setattr(upgrade, "read_operator", lambda g, n: {"name": n, "elite": 1, "level": 40, "skill": 4})
    seen = {}

    def one(g, name, elite, level, skill):
        seen.update(elite=elite, level=level)
        return {"elite": elite, "level": level, "skill": skill, "reached": True, "start": {"elite": 1, "level": 40}}
    monkeypatch.setattr(upgrade, "upgrade_one", one)
    monkeypatch.setattr(upgrade, "leave_list_unfiltered", lambda g: None)
    assert run(capsys, "op", "upgrade", "遥", "--level", "60")[0] == 0 and seen == {"elite": 1, "level": 60}
    assert run(capsys, "op", "upgrade", "遥", "--elite", "2")[0] == 0 and seen == {"elite": 2, "level": 1}


def test_upgrade_failure_is_honest(capsys, monkeypatch):
    def boom(g, name, elite, level, skill):
        e = upgrade.UpgradeError("promotion to 精2 not confirmed")
        e.reached = {"elite": 1, "level": 80}
        raise e
    monkeypatch.setattr(upgrade, "upgrade_one", boom)
    code, out = run(capsys, "op", "upgrade", "遥", "--elite", "2", "--level", "1")
    assert code == 1 and out["error"]["code"] == "shortcut_failed"
    assert "not confirmed" in out["error"]["message"]
    assert out["data"]["reached"] == {"elite": 1, "level": 80} and out["data"]["shot"].endswith("op_upgrade_error_遥.png")
    assert out["data"]["stage"] == "升级 / 精英化 / 升技能"
    assert journal_rows()[0]["ok"] is False and lock.current() is None


def test_upgrade_not_reached(capsys, monkeypatch):
    monkeypatch.setattr(upgrade, "upgrade_one", lambda *a: {"elite": 1, "level": 60, "skill": 7, "reached": False})
    monkeypatch.setattr(upgrade, "leave_list_unfiltered", lambda g: None)
    code, out = run(capsys, "op", "upgrade", "遥", "--elite", "1", "--level", "70")
    assert code == 1 and out["error"]["code"] == "shortcut_failed"


@pytest.mark.parametrize("argv", [["遥"], ["遥", "--elite", "3"], ["遥", "--elite", "1", "--level", "81"],
                                  ["遥", "--skill", "8"]])
def test_upgrade_bad_args(capsys, argv):
    code, out = run(capsys, "op", "upgrade", *argv)
    assert code == 2
    rows = journal_rows()                     # 参数写错也记一行（事后能查 agent 哪里用错了）
    assert len(rows) == 1 and rows[0]["command"] == "op upgrade" and rows[0]["exit"] == 2
    assert rows[0]["argv"] == ["op", "upgrade", *argv] and rows[0]["error"] == "bad_arguments"


@pytest.mark.parametrize("status,code,err", [
    ("started", 0, None), ("reached", 0, None), ("room busy", 1, "training_busy"),
    ("blocked: need farming {\"x\": 1}", 1, "short_materials"), ("rank unknown", 1, "shortcut_failed"), ("costs unreadable", 1, "shortcut_failed"),
])
def test_mastery_statuses(capsys, monkeypatch, status, code, err):
    seen = {}

    def start(g, name, skill, depot, max_rank=None):
        seen.update(name=name, skill=skill, max_rank=max_rank)
        return {"name": name, "skill": skill, "status": status, "target_rank": 1, "hours": 8}
    monkeypatch.setattr(mastery, "start_mastery", start)
    c, out = run(capsys, "op", "mastery", "遥", "--skill", "2", "--rank", "3")
    assert c == code and seen == {"name": "遥", "skill": 2, "max_rank": 3}
    assert (out["error"] or {}).get("code") == err


def test_craft_workshop(capsys, monkeypatch):
    monkeypatch.setattr(items, "resolve_item", lambda n: "30073")
    monkeypatch.setattr(items, "display_name", lambda i: "聚酸酯块")
    monkeypatch.setattr(recipes, "workshop_by_name", lambda *a: {"聚酸酯块": {"count": 1}})
    monkeypatch.setattr(craft_flow, "_offer", lambda iid: None)
    done = []
    monkeypatch.setattr(crew_craft, "goto_workshop", lambda g: None)
    monkeypatch.setattr(crew_craft, "craft_once", lambda g, n, t: done.append((n, t)))
    code, out = run(capsys, "craft", "聚酸酯块", "--count", "3")
    assert code == 0 and done == [("聚酸酯块", 3)] and out["data"]["station"] == "WORKSHOP"


def test_craft_not_craftable(capsys, monkeypatch):
    monkeypatch.setattr(items, "resolve_item", lambda n: "30011")
    monkeypatch.setattr(items, "display_name", lambda i: "源岩")
    monkeypatch.setattr(recipes, "workshop_by_name", lambda *a: {})
    monkeypatch.setattr(craft_flow, "_offer", lambda iid: None)
    code, out = run(capsys, "craft", "源岩")
    assert code == 2 and out["error"]["code"] == "not_craftable"


def test_craft_dual_chip_not_restored(capsys, monkeypatch):
    monkeypatch.setattr(items, "resolve_item", lambda n: "3263")
    monkeypatch.setattr(items, "display_name", lambda i: "辅助双芯片")
    monkeypatch.setattr(manufacture, "make", lambda n, t: {"item": n, "made": t, "original": "赤金",
                                                          "restored": False, "shot": "private/debug/x.png"})
    code, out = run(capsys, "craft", "辅助双芯片", "--count", "2")
    assert code == 1 and out["error"]["code"] == "not_restored" and out["data"]["made"] == 2


def test_craft_shop_aborted(capsys, monkeypatch):
    from maapilot.knowledge.shops import Offer
    monkeypatch.setattr(items, "resolve_item", lambda n: "32001")
    monkeypatch.setattr(items, "display_name", lambda i: {"32001": "芯片助剂", "4006": "采购凭证"}.get(i, i))
    monkeypatch.setattr(craft_flow, "_offer", lambda iid: Offer(item="32001", shop="凭证交易所", tab="采购凭证区",
                                                                currency="4006", price=90))

    def buy(name, count, *, shop, tab, unit_price):
        raise shop_mod.ShopAborted("余额 50 不够 90", balance=50)
    shop_mod = shop
    monkeypatch.setattr(shop, "buy", buy)
    code, out = run(capsys, "craft", "芯片助剂")
    assert code == 1 and out["error"]["code"] == "not_bought" and out["data"]["balance"] == 50
    monkeypatch.setattr(shop, "buy", lambda n, c, **k: {"before": 700, "after": 610})
    code, out = run(capsys, "craft", "芯片助剂")
    assert code == 0 and out["data"]["currency"] == "采购凭证" and out["data"]["balance_after"] == 610


def test_busy_device(capsys, monkeypatch):
    held = lock.acquire("other")
    try:
        monkeypatch.setattr(lock.os, "getpid", lambda: 4242)
        monkeypatch.setattr(lock, "pid_alive", lambda pid: True)
        code, out = run(capsys, "op", "mastery", "遥", "--skill", "1", "--rank", "1")
    finally:
        monkeypatch.undo()
        held.release()
    assert code == 4 and out["error"]["code"] == "busy"


def test_mastery_misread_costs_is_not_a_shortage(monkeypatch, tmp_path):
    """确认框的材料数没认全（配不上任何一阶的消耗）：不报缺材料，截图交给 agent。10-13 真机：卷3 57/15 被报成差 9。"""
    taps = []
    g = SimpleNamespace(tap=lambda *a, **k: taps.append(a), save=lambda n: tmp_path / f"{n}.png")
    costs = [[("卷2", 8)], [("卷3", 12), ("A", 4)], [("卷3", 15), ("切削原液", 6), ("D32钢", 6)]]
    monkeypatch.setattr(mastery, "open_plan", lambda g: "idle")
    monkeypatch.setattr(mastery, "pick_trainee", lambda g, n: None)
    monkeypatch.setattr(mastery, "_skill_costs", lambda n, s: costs)
    monkeypatch.setattr(mastery, "open_dialog", lambda g, s: {"target_rank": 3, "hours": 24,
                                                               "have_need": [(60, 1), (6, 6), (7, 6), (1, 1)]})
    r = mastery.start_mastery(g, "丰川祥子", 2, {}, max_rank=3)
    assert r["status"] == "costs unreadable" and r["short"] is None and r["shot"].endswith(".png")
    assert taps == [mastery.DLG_CANCEL]
