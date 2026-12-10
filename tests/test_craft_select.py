"""加工站选配方（maapilot.crew.craft.select_formula）：选完读正中的成品名核对，不是要的就重选一次，还不对就停下。
不连设备：假的选配方、假的成品名。"""
import pytest

from maapilot.crew import craft, oplist


class G:
    def __init__(self):
        self.saved = []

    def save(self, name):
        self.saved.append(name)
        return name


@pytest.fixture
def picks(monkeypatch):
    """reads：每选一次之后正中读到的成品名（依次）。返回选了几次。"""
    state = {"picks": 0, "reads": []}

    def pick(g, name, vocab, max_pages):
        state["picks"] += 1
    monkeypatch.setattr(craft, "_pick_formula", pick)
    monkeypatch.setattr(craft, "selected_formula", lambda g, img=None: state["reads"].pop(0))
    monkeypatch.setattr(craft._recipes, "workshop_by_name", lambda: {"酮阵列": {}, "酮凝集组": {}})
    return state


def test_right_formula_first_time(picks):
    picks["reads"] = ["酮阵列"]
    craft.select_formula(G(), "酮阵列")
    assert picks["picks"] == 1


def test_wrong_then_right_reselects(picks):
    picks["reads"] = ["酮凝集组", "酮阵列"]
    craft.select_formula(G(), "酮阵列")
    assert picks["picks"] == 2


def test_wrong_twice_stops_before_crafting(picks):
    picks["reads"] = ["酮凝集组", "酮凝集组"]
    g = G()
    with pytest.raises(craft.WrongFormula) as e:
        craft.select_formula(g, "酮阵列")
    assert e.value.selected == "酮凝集组" and e.value.error_code == "wrong_formula"
    assert e.value.shot == "select_formula_wrong" and picks["picks"] == craft.FORMULA_TRIES


def test_unreadable_is_not_accepted(picks):
    picks["reads"] = [None, None]
    with pytest.raises(craft.WrongFormula, match="unreadable"):
        craft.select_formula(G(), "酮阵列")


@pytest.mark.parametrize("err, says", [
    (lambda: oplist.WrongOperator("流星", "白金"), "打开的不是这位干员"),
    (lambda: oplist.WrongOperator("流星", None), "没读出来"),
    (lambda: craft.WrongFormula("酮阵列", "酮凝集组"), "选中的不是这个配方"),
    (lambda: craft.WrongFormula("酮阵列", None), "没读出来"),
])
def test_hint_separates_unreadable_from_wrong(err, says):
    """PR 59 审阅：名字读不出（可能其实是对的）和开错 / 选错用不同的提示。"""
    from maapilot.flows._common import _shortcut_hint
    e = err()
    hint = _shortcut_hint(e.error_code, e)
    assert says in hint
    if "没读出来" in says:
        assert "打开的不是" not in hint and "选中的不是" not in hint


def test_craft_once_never_starts_on_wrong_formula(picks, monkeypatch):
    """选错了就不会走到"开始加工"。"""
    picks["reads"] = ["酮凝集组", "酮凝集组"]
    taps = []
    g = G()
    g.tap = lambda x, y, delay=0: taps.append((x, y))
    with pytest.raises(craft.WrongFormula):
        craft.craft_once(g, "酮阵列", 1)
    assert craft.BTN_START not in taps
