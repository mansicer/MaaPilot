"""干员列表点开干员（maapilot.crew.oplist）：不连设备，假的页面状态。

12-09 真机：列表还在滑时认字、点名字中心 → 点到右边那张卡（流星 → 白金）；点进卡缝没开时盲点 (156, 109) →
打开当前页第一张卡。现在点完等干员页、还在列表就重认重点、打开后核对名字，开错了退回列表、抛 WrongOperator。
"""
from types import SimpleNamespace

import numpy as np
import pytest

from maapilot.crew import oplist


class FakeGame:
    """screen：当前页面（"list" / "page" / "tutorial"）；opens：每点一次卡片之后变成什么页面、打开的是谁。"""

    def __init__(self, opens):
        self.opens = list(opens)
        self.screen, self.who = "list", None
        self.taps, self.backs, self.saved = [], 0, []

    def tap(self, x, y, delay=0):
        self.taps.append((x, y))
        if self.screen == "tutorial":
            self.screen = "page"
            return
        if self.screen == "list" and self.opens:
            self.screen, self.who = self.opens.pop(0)

    def back(self, delay=0):
        self.backs += 1
        self.screen = "list"

    def screencap(self):
        return self.screen

    def save(self, name):
        self.saved.append(name)
        return name


def hit(text="流星", box=(1201, 671, 40, 24)):
    return SimpleNamespace(text=text, box=box, score=1.0)


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setattr(oplist, "LIST_GRACE", 0)
    monkeypatch.setattr(oplist, "OPEN_TIMEOUT", 1)
    monkeypatch.setattr(oplist, "BACK_TIMEOUT", 0)
    monkeypatch.setattr(oplist.time, "sleep", lambda s: None)
    monkeypatch.setattr(oplist, "settle", lambda g: g.screencap())
    monkeypatch.setattr(oplist, "_names_on_screen", lambda g, img=None, **kw: [hit()] if g.screen == "list" else [])
    monkeypatch.setattr(oplist, "is_name", lambda text, name: text == name)
    monkeypatch.setattr(oplist, "on_operator_page", lambda g, img=None: g.screen == "page")
    monkeypatch.setattr(oplist, "page_is", lambda g, name, img=None: g.who)
    monkeypatch.setattr(oplist, "_list_visible", lambda g, img: g.screen == "list")

    def dismiss(g, img=None, known=()):
        if g.screen == "tutorial":
            g.tap(156, 109)
            return "profile_tutorial"
        return None
    monkeypatch.setattr(oplist.overlays, "dismiss", dismiss)
    return FakeGame


def test_card_tap_is_card_middle():
    # 名字框右边 1241 → 点 1175（流星这张卡 1110–1245 的中间），不是名字中心 1221（离右边只有 20 像素）
    assert oplist.card_tap(hit()) == (1175, 533)


def test_card_tap_clipped_card_stays_on_screen():
    """PR 59 审阅：卡片被屏幕左边切掉一半、名字还露着时，卡片中间在屏幕外（以前算出 (-26, 533)）。"""
    x, y = oplist.card_tap(hit("左乐", (2, 671, 38, 24)))
    assert (x, y) == (oplist.EDGE_MARGIN, 533)
    x, _ = oplist.card_tap(hit("左乐", (60, 671, 38, 24)))
    assert x == 32                                     # 卡片中间还在屏幕里：照常点中间


def test_opens_and_checks_name(fake):
    g = fake([("page", "流星")])
    oplist._open_card(g, "流星", hit())
    assert g.taps == [oplist.card_tap(hit())] and g.backs == 0


def test_tap_missed_retaps_never_blind(fake):
    """第一下没点开（还在列表）：重认重点，不点 (156, 109)。"""
    g = fake([("list", None), ("page", "流星")])
    oplist._open_card(g, "流星", hit())
    assert len(g.taps) == 2 and (156, 109) not in g.taps


def test_never_opens_gives_up(fake):
    g = fake([("list", None)] * 5)
    with pytest.raises(LookupError, match="did not open"):
        oplist._open_card(g, "流星", hit())
    assert len(g.taps) == oplist.TAP_TRIES and (156, 109) not in g.taps


def test_wrong_operator_goes_back(fake):
    g = fake([("page", "白金")])
    with pytest.raises(oplist.WrongOperator) as e:
        oplist._open_card(g, "流星", hit())
    assert e.value.opened == "白金" and e.value.error_code == "wrong_operator"
    assert g.backs == 1 and g.screen == "list" and e.value.shot == "open_operator_wrong"
    assert e.value.back_ok is True


def test_wrong_operator_back_not_confirmed(fake):
    """按了返回却没回到列表（还在干员页）：不盲按第二下，标记 back_ok=False，提示如实说。"""
    g = fake([("page", "白金")])
    g.back = lambda delay=0: setattr(g, "backs", g.backs + 1)      # 这一下返回没生效
    with pytest.raises(oplist.WrongOperator) as e:
        oplist._open_card(g, "流星", hit())
    assert g.backs == 1 and e.value.back_ok is False
    from maapilot.flows._common import _shortcut_hint
    hint = _shortcut_hint("wrong_operator", e.value)
    assert "没能确认已经退回干员列表" in hint and "已经退回干员列表、" not in hint


def test_unreadable_name_is_not_accepted(fake):
    g = fake([("page", None)])
    with pytest.raises(oplist.WrongOperator, match="unreadable"):
        oplist._open_card(g, "流星", hit())
    assert g.backs == 1


def reads(monkeypatch, seq):
    """page_is 依次读出 seq 里的名字；返回读了几次。"""
    calls = []

    def read(g, name, img=None):
        calls.append(1)
        return seq[len(calls) - 1]
    monkeypatch.setattr(oplist, "page_is", read)
    return calls


def test_unreadable_then_readable_rereads_once(fake, monkeypatch):
    """页面刚出来名字还没显示全：读不出等一下再读一次，读出是本人就算打开了。"""
    calls = reads(monkeypatch, [None, "流星"])
    g = fake([("page", "流星")])
    oplist._open_card(g, "流星", hit())
    assert len(calls) == 2 and g.backs == 0


def test_wrong_name_does_not_reread(fake, monkeypatch):
    """读出是别人：不等、不重读，立刻退回。"""
    calls = reads(monkeypatch, ["白金", "流星"])
    g = fake([("page", "白金")])
    with pytest.raises(oplist.WrongOperator):
        oplist._open_card(g, "流星", hit())
    assert len(calls) == 1 and g.backs == 1


def test_tutorial_closed_only_when_recognised(fake):
    g = fake([("tutorial", "流星")])
    oplist._open_card(g, "流星", hit())
    assert g.taps == [oplist.card_tap(hit()), (156, 109)]


# ---- 列表停稳 -------------------------------------------------------------------------
def test_frames_same():
    a = np.zeros((720, 1280, 3), np.uint8)
    b = a.copy()
    assert oplist.frames_same(a, b)
    b[100:700, 0:1100] = np.roll(np.arange(1100, dtype=np.uint8) * 7, 60)[None, :, None]   # 整片滑动
    assert not oplist.frames_same(a, b)
    c = a.copy()
    c[100:104, 100:104] = 255                          # 一点点闪动（角标）不算在动
    assert oplist.frames_same(a, c)


def test_settle_waits_until_still(monkeypatch):
    frames = iter(["a", "b", "c", "c"])
    shots = []

    class G:
        def screencap(self):
            shots.append(next(frames))
            return shots[-1]
    monkeypatch.setattr(oplist.time, "sleep", lambda s: None)
    monkeypatch.setattr(oplist, "frames_same", lambda x, y, roi=None: x == y)
    assert oplist.settle(G()) == "c" and shots == ["a", "b", "c", "c"]


# ---- 认不出是谁时按"应该是谁"核对 ---------------------------------------------------------
def test_near_name_accepts_one_char_off(monkeypatch):
    monkeypatch.setattr(oplist, "_who", lambda t: None)
    assert oplist._near_name([["占米"], ["h米"], ["ум"]], "古米")


def test_near_name_needs_two_reads(monkeypatch):
    monkeypatch.setattr(oplist, "_who", lambda t: None)
    assert not oplist._near_name([["占米"], ["ум"], []], "古米")


def test_near_name_rejected_when_a_read_names_someone_else(monkeypatch):
    monkeypatch.setattr(oplist, "_who", lambda t: "温米" if t == "温米" else None)
    assert not oplist._near_name([["占米"], ["h米"], ["温米"]], "古米")


def test_near_name_needs_same_length(monkeypatch):
    monkeypatch.setattr(oplist, "_who", lambda t: None)
    assert not oplist._near_name([["占米x"], ["占米x"]], "古米")


def test_near_name_every_char_seen(monkeypatch):
    """名字的字被读散了（国度 → "国" / "度"）：每个字都出现过就算。"""
    monkeypatch.setattr(oplist, "_who", lambda t: None)
    assert oplist._near_name([["度"], ["国"], ["面度"]], "国度")
    assert not oplist._near_name([["度"], ["面度"]], "国度")


def test_who_cache_tracks_vocabulary(monkeypatch):
    from maapilot.knowledge import gamedata
    codes = {"甲乙丙": "A-Lpha", "乙丙丁": "Alpha"}
    monkeypatch.setattr(gamedata, "operators", lambda: codes)
    monkeypatch.setattr(gamedata, "codenames", lambda: codes)
    assert oplist._who("甲乙错") == "甲乙丙"
    assert oplist._who("ALPHX") == "乙丙丁"  # 清洗后重名保留最后一个
    hits = oplist._latin_names.cache_info().hits
    assert oplist._who("alpha") == "乙丙丁"
    assert oplist._latin_names.cache_info().hits == hits + 1
    codes["乙丙丁"] = "Bravo"
    codes["甲乙丁"] = "AlphaBetaX"
    assert oplist._who("alpha") == "甲乙丙"
    assert oplist._who("甲乙错") is None
    assert oplist._who("zzphaBetaX") == "甲乙丁"


def test_unique_close_prunes_impossible_keys(monkeypatch):
    calls = []
    lev = oplist._lev
    monkeypatch.setattr(oplist, "_lev", lambda a, b: calls.append(b) or lev(a, b))
    vocab = {"甲乙丙": "甲", "甲乙丁": "乙", "甲戊己": "丙"}
    assert oplist._unique_close("甲乙丙", vocab, 1) == "甲"
    assert not calls
    assert oplist._unique_close("甲乙错", vocab, 1) is None
    assert calls == ["甲乙丙", "甲乙丁"]


def test_skeleton_mixes_cyrillic_and_latin():
    """乌啾 Укусик 读成 "yKCиK"：俄文、拉丁形近字母混着读，换成同一套再比只差一个字母。"""
    assert oplist._lev(oplist._skeleton("yKCиK"), oplist._skeleton("Укусик")) == 1
