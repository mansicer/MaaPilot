"""Locate an operator in the 干员 list and open their page.

12-09 真机（用户 0.4.0 上左乐 → 羽毛笔 / 艾丽妮）：以前翻页后等 1.2 秒就认名字、点名字中心、等 2 秒就当打开了，
不核对。列表翻完常常还在往左滑（7 次里 5 次又滑了 8–60 像素），名字靠卡片右边对齐、中心离卡片右边只有十几像素，
于是点到右边那张卡（流星 → 白金）；点进两张卡之间的缝时干员页没开，又盲点了 (156, 109)（列表上正好是当前页第一张卡）。
现在：等列表停稳再认字（`settle`）、点卡片中间（`card_tap`）、等干员页出来（还在列表就重认重点，不盲点）、
打开后读左下角的名字核对（`page_operator`），对不上就退回列表、抛 `WrongOperator`。
"""
from __future__ import annotations

import re
import time
from collections import Counter
from functools import lru_cache

import numpy as np

from maapilot.crew import overlays, reading
from maapilot.crew.core import REF_W, Game, OcrHit

CLASS_TAB = {  # right sidebar (1240, y) on the operator list screen
    "ALL": 90, "先锋": 150, "近卫": 225, "重装": 290, "狙击": 360,
    "术师": 430, "医疗": 510, "辅助": 590, "特种": 670,
}
_DIGIT_FIX = str.maketrans({"O": "0", "o": "0", "D": "0", "I": "1", "l": "1", "|": "1"})
FIRST_LEVEL_ROI = (26, 308, 54, 38)                 # 第一张卡左下角的等级数字（"LV"下面、黄圈里面）
FIRST_LEVEL_READS = ((180, 2), (180, 3), (210, 2))  # (白字的阈值, 放大几倍)
NAME_ROWS = [(0, 300, REF_W, 100), (0, 620, REF_W, 100)]  # OCR strips for the two card rows
SINGLE_NAME_ROWS = [(x, y + 40, w, 40) for x, y, w, _ in NAME_ROWS]  # 单字名漏读时，避开技能图标
SINGLE_NAME_MIN_SCORE = 0.9

# 卡片约 132 宽、卡缝约 25；名字靠卡片右边对齐（名字右边 ≈ 卡片右边）。点卡片中间、立绘的高度
CARD_TAP_DX, CARD_TAP_DY = 66, 150
EDGE_MARGIN = 12
# 列表停稳：两张连拍的截图在卡片区域里几乎一样（变了的像素不到 0.2%）
SETTLE_ROI = (0, 80, REF_W, 640)
SETTLE_PIXEL, SETTLE_FRACTION = 40, 0.002
SETTLE_TIMEOUT, SETTLE_INTERVAL = 4.0, 0.3
# 翻页：从 x1 拖到 x2。真机上拖 960 实际挪了约 1080（前后两页只重叠贴边的一列），拖 800 留两列左右的重叠
PAGE_DRAG = (1120, 320, 400)
# 点了卡片之后：干员页一般 1–1.7 秒出来；一直还是列表、过了 LIST_GRACE 才当没点开，重认重点，最多 TAP_TRIES 次
OP_PAGE = (r"精英化", (900, 230, 200, 60))
LIST_MARK = (r"等级", (820, 20, 120, 40))           # 列表右上角的排序标签
OPEN_TIMEOUT, LIST_GRACE, TAP_TRIES = 8.0, 4.0, 3
BACK_TIMEOUT = 3.0                                 # 开错了按返回后，等这么久看有没有回到列表
# 干员页左下角：英文代号 + 中文大字。原样读一遍，再按 RGB 最小值二值化读几遍（白字），中英文都认、投票
PAGE_NAME_ROI = (0, 440, 460, 160)        # 长名字（斩业星熊、Hoshiguma the Breacher）到 x≈410
PAGE_NAME_READS = (None, 180, 210, 235)
NEAR_VOTES = 2                             # 认不出是谁时，几遍读到"只和要的名字差一个字"才算是他
REREAD_DELAY = 0.8                        # 名字读不出时等一下再读一次（读出是别人就不等，立刻退回）
_TUTORIAL = [o for o in overlays.KNOWN if o.name == "profile_tutorial"]


class WrongOperator(LookupError):
    """打开的干员页不是要的人（opened：认出来的是谁；None = 名字读不出，核对不了）。按过返回：
    back_ok 为真 = 看到已经回到干员列表；假 = 没能确认（还停在干员页或退到了别处，不再盲按返回）。"""
    error_code = "wrong_operator"
    shot = None                                          # 开错的那一页的截图（run_shortcut 放进 data.shot）
    back_ok: bool | None = None

    def __init__(self, name: str, opened: str | None):
        self.name, self.opened = name, opened
        super().__init__(f"opened {opened!r} instead of {name!r}" if opened
                         else f"could not confirm the operator page is {name!r} (name unreadable)")


def is_name(text: str, name: str) -> bool:
    """这段字是不是干员 name：原样相同，或按词认（读错一个字也算，三个字以上的名字；全体干员名做词表，
    差一个字的别的干员不会认错）。"""
    if text.strip() == name:
        return True
    from maapilot.crew import reading
    from maapilot.knowledge import gamedata
    return reading.matches(text, name, gamedata.operators())


def _names_on_screen(g: Game, img=None, *, target: str = "") -> list[OcrHit]:
    img = img if img is not None else g.screencap()
    hits = []
    for roi in NAME_ROWS:
        hits += g.ocr(roi, img)
    if len(target) == 1 and not any(h.text.strip() == target for h in hits):
        for roi in SINGLE_NAME_ROWS:
            for h in g.ocr(roi, img):
                if h.text.strip() == target and h.score >= SINGLE_NAME_MIN_SCORE:
                    hits.append(h)
                    return hits
    return hits


def next_page(g: Game) -> None:
    """往右翻一页：按住拖 PAGE_DRAG 像素、停一下再松手（不带惯性，每次挪得一样多，前后两页留两列重叠）。
    以前用划的（swipe）：惯性滑完能挪一整屏还多（12-09 真机：等列表停稳后，最左边被切掉一半的那一列认不出，漏了泡泡）。
    连的输入方式做不了按住拖（只有 adb input）时退回划，划得短一些。"""
    x1, x2, y = PAGE_DRAG
    try:
        g.drag(x1, y, x2, y, hold_ms=0, duration_ms=900, delay=0.3)
    except RuntimeError:
        g.swipe(x1, y, x1 - (x1 - x2) // 2, y, duration_ms=900, delay=0.3)


def card_tap(hit: OcrHit) -> tuple[int, int]:
    """列表上认出的名字 → 点哪：这张卡的中间（名字右边往左 CARD_TAP_DX）、立绘的高度。
    卡片被屏幕左边切掉一半时卡片中间在屏幕外：改点露出来的那部分，离屏幕左边 EDGE_MARGIN（名字露着，这张卡至少露出
    名字那么宽，EDGE_MARGIN 在名字框右边以内）。"""
    x, y, w, h = hit.box
    return max(x + w - CARD_TAP_DX, EDGE_MARGIN), y + h // 2 - CARD_TAP_DY


def frames_same(a: np.ndarray, b: np.ndarray, roi=SETTLE_ROI) -> bool:
    """两张截图在 roi 里几乎一样（列表没在动）。"""
    x, y, w, h = roi
    pa = a[y:y + h, x:x + w].astype(np.int16)
    pb = b[y:y + h, x:x + w].astype(np.int16)
    if pa.shape != pb.shape or pa.size == 0:
        return False
    changed = np.abs(pa - pb).max(axis=-1) > SETTLE_PIXEL
    return float(changed.mean()) < SETTLE_FRACTION


def settle(g: Game, roi=SETTLE_ROI, timeout: float = SETTLE_TIMEOUT, interval: float = SETTLE_INTERVAL) -> np.ndarray:
    """等列表停稳（roi 里连拍两张一样），返回最后一张。一直在动就到时候返回最后一张（再认字、点完还会核对）。
    加工站的配方列表也用它（craft.select_formula）。"""
    prev = g.screencap()
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        time.sleep(interval)
        cur = g.screencap()
        if frames_same(prev, cur, roi):
            return cur
        prev = cur
    return prev


def on_operator_page(g: Game, img=None) -> bool:
    return g.find(OP_PAGE[0], OP_PAGE[1], img) is not None


def _list_visible(g: Game, img) -> bool:
    return g.find(LIST_MARK[0], LIST_MARK[1], img) is not None


def _lev(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
        prev = cur
    return prev[-1]


def _latin(text: str) -> str:
    return re.sub(r"[^a-z]", "", text.lower())


@lru_cache(maxsize=1)
def _long_names(names: tuple[str, ...]) -> dict[str, str]:
    return {n: n for n in names if len(n) >= 3}


@lru_cache(maxsize=1)
def _latin_names(codes: tuple[tuple[str, str], ...]) -> dict[str, str]:
    return {key: name for name, code in codes if (key := _latin(code))}


def _unique_close(text: str, vocab: dict[str, str], allowed: int) -> str | None:
    """text 整段和 vocab 的哪个键最近（≤ allowed），最近的只有一个 → 它对应的干员名。"""
    if allowed <= 0 or text in vocab:
        return vocab.get(text)
    # 每个在 text 里没出现的字符至少要删改一次（重复字符也一样）。
    dist = {k: _lev(text, k) for k in vocab if abs(len(k) - len(text)) <= allowed
            and sum(c not in text for c in k) <= allowed}
    ok = {k: d for k, d in dist.items() if d <= allowed}
    if not ok:
        return None
    m = min(ok.values())
    best = {vocab[k] for k, d in ok.items() if d == m}
    return best.pop() if len(best) == 1 else None


def _who(text: str) -> str | None:
    """干员页左下角的一段字是谁：中文名整段相同（三个字以上可以错一个字），或英文代号（只看字母、不分大小写，
    五个字母以上可以错一个、十个以上错两个）。认不出、像好几个人 → None。"""
    from maapilot.knowledge import gamedata
    t = re.sub(r"\s+", "", text)
    cn = gamedata.operators()
    if t in cn:
        return t
    if len(t) >= 3 and re.search(r"[一-鿿]", t):
        who = _unique_close(t, _long_names(tuple(cn)), 1)
        if who:
            return who
    en = _latin(text)
    if len(en) < 3:
        return None
    # 用词表内容做缓存键，数据更新后不会沿用旧代号或旧的同名覆盖顺序。
    vocab = _latin_names(tuple(gamedata.codenames().items()))
    return _unique_close(en, vocab, 2 if len(en) >= 10 else 1 if len(en) >= 5 else 0)


def _page_reads(g: Game, img) -> list[list[str]]:
    """干员页左下角读几遍（原样一遍、二值化几遍），每遍读到的几段字。"""
    reads = []
    for threshold in PAGE_NAME_READS:
        if threshold is None:
            hits = g.ocr(PAGE_NAME_ROI, img)
        else:
            clean, roi = reading.binarize(img, PAGE_NAME_ROI, threshold=threshold, channel="min")
            hits = g.ocr(roi, clean)
        reads.append([h.text for h in hits])
    return reads


def _vote(reads: list[list[str]]) -> str | None:
    votes: Counter[str] = Counter()
    for texts in reads:
        votes.update({w for w in (_who(t) for t in texts) if w})
    top = votes.most_common(2)
    if not top or (len(top) > 1 and top[0][1] == top[1][1]):
        return None
    return top[0][0]


def page_operator(g: Game, img=None) -> str | None:
    """干员页左下角写的是哪位干员（中文大字 + 英文代号，读几遍投票）；读不出、几种读法说法打平 → None。"""
    return _vote(_page_reads(g, img if img is not None else g.screencap()))


def _near_name(reads: list[list[str]], name: str) -> bool:
    """认不出是谁时，按"应该是 name"核对：至少 NEAR_VOTES 遍读到和 name 字数相同、只错一个字的中文，
    而且没有哪一遍认出是别的干员。12-10 真机：古米的名字在白底上，几遍都读成"占米"/"h米"
    （两个字的名字，和古米、温米都只差一个字，按词表认不出是谁）。
    代价：要的是温米、开错成古米、名字又读成"占米"时也会过（列表上认错、点错、名字读不全三件事一起出现才会）。"""
    if any(w and w != name for texts in reads for w in (_who(t) for t in texts)):
        return False
    from maapilot.knowledge import gamedata
    code = _skeleton(gamedata.codenames().get(name, ""))
    allowed = 2 if len(code) >= 10 else 1 if len(code) >= 5 else 0

    def near(t: str) -> bool:
        s = re.sub(r"\s+", "", t)
        if len(s) == len(name) and _lev(s, name) <= 1:
            return True
        sk = _skeleton(t)
        return len(code) >= 3 and len(sk) >= 3 and _lev(sk, code) <= allowed

    if sum(any(near(t) for t in texts) for texts in reads) >= NEAR_VOTES:
        return True
    # 名字的字被读散了（国度 → "国" / "度" / "面度"）：每个字都在某一遍里出现过
    seen = "".join(t for texts in reads for t in texts)
    return len(name) >= 2 and all(c in seen for c in name)


# 英文代号是俄文字母的干员（古米 Гум、乌啾 Укусик、国度 Территория……）：OCR 俄文、拉丁的形近字母混着读
# （"yKCиK"），核对时两边都换成拉丁的形近字母再比
_CYR = str.maketrans("абвгдеёзийклмнопрстуфхцчшщъыьэюя",
                     "a6brdee3uuknmhonpctyфxuywwbbb3ur")


def _skeleton(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower().translate(_CYR))


def page_is(g: Game, name: str, img=None) -> str | None:
    """干员页是不是 name：认出是谁就返回谁（可能是别人）；认不出但读到的字只和 name 差一个字（见 _near_name）→ name；
    都不行 → None。"""
    reads = _page_reads(g, img if img is not None else g.screencap())
    who = _vote(reads)
    if who is None and _near_name(reads, name):
        return name
    return who


def _wait_opened(g: Game) -> str | None:
    """点了卡片之后等：干员页出来 → "page"；过了 LIST_GRACE 还是列表 → "list"（没点开）；都不是 → None。
    第一次进干员页的"角色档案"教程认得出才关（overlays 的 profile_tutorial），不盲点。"""
    t0 = time.monotonic()
    while time.monotonic() - t0 < OPEN_TIMEOUT:
        img = g.screencap()
        if on_operator_page(g, img):
            return "page"
        if overlays.dismiss(g, img, known=_TUTORIAL):
            continue
        if time.monotonic() - t0 >= LIST_GRACE and _list_visible(g, img):
            return "list"
        time.sleep(0.3)
    return None


def _back_on_list(g: Game) -> bool:
    """按了返回之后：BACK_TIMEOUT 秒内看到干员列表 → True；一直没看到（还在干员页、退到了别处）→ False。"""
    t0 = time.monotonic()
    while True:
        if _list_visible(g, g.screencap()):
            return True
        if time.monotonic() - t0 >= BACK_TIMEOUT:
            return False
        time.sleep(0.3)


def _open_card(g: Game, name: str, hit: OcrHit) -> None:
    """点开 hit 这张卡，等干员页出来、核对是 name。没点开就重认重点（最多 TAP_TRIES 次）。"""
    for _ in range(TAP_TRIES):
        g.tap(*card_tap(hit), delay=0.3)
        state = _wait_opened(g)
        if state == "page":
            opened = page_is(g, name)
            if opened is None:                             # 页面刚出来、名字可能还没显示全：等一下再读一次
                time.sleep(REREAD_DELAY)
                opened = page_is(g, name)
            if opened == name:
                return
            err = WrongOperator(name, opened)
            err.shot = g.save("open_operator_wrong")       # 开错的那一页（退回列表之前）
            g.back()
            err.back_ok = _back_on_list(g)                 # 返回生效了没有：看一眼是不是干员列表，不盲按第二下
            raise err
        if state != "list":
            break
        hit = next((h for h in _names_on_screen(g, settle(g), target=name) if is_name(h.text, name)), None)
        if hit is None:
            break
    g.save("open_operator_fail")
    raise LookupError(f"tapped {name!r} in the operator list but their page did not open")


def _scroll_to_start(g: Game) -> None:
    for _ in range(3):
        g.swipe(200, 400, 1100, 400, duration_ms=300, delay=0.6)


def _first_card_level(g: Game) -> int | None:
    """The first card's level, None when unread (then the sort direction is unknown; the scan still works)."""
    # 原样认不稳：框得紧，新的 OCR 模型（PP-OCRv6）把"90"切成"9"和杂点；框松一点，旧模型又只剩一个"o"。
    # 所以只抠白字（等级是白的，外面一圈是黄的）、放大了认几遍，取多数。
    img = g.screencap()
    seen: Counter[int] = Counter()
    for threshold, scale in FIRST_LEVEL_READS:
        clean, roi = reading.binarize(img, FIRST_LEVEL_ROI, threshold=threshold, channel="min", scale=scale)
        for hit in g.ocr(roi, clean):
            t = hit.text.strip().translate(_DIGIT_FIX)    # "90" 读成 "9o"（小写 o，10-12 真机）
            if t.isdigit() and 1 <= int(t) <= 90:
                seen[int(t)] += 1
                break
    top = seen.most_common(2)
    if top and (len(top) == 1 or top[0][1] > top[1][1]):
        return top[0][0]
    g.save("first_card_level_fail")
    return None


def open_operator(g: Game, name: str, cls: str, sort_asc: bool = True, max_pages: int = 40) -> None:
    """Assumes we are on the operator list screen (home -> 干员). Returns on `name`'s own operator page
    (checked by the name on it); another operator opened → back to the list and WrongOperator."""
    if g.find(r"ALL", (1200, 70, 75, 40)) is None:   # sidebar collapsed from a previous run
        g.tap(1240, 38, delay=1.2)
    g.tap(1240, CLASS_TAB[cls], delay=1.2)
    g.tap(868, 38, delay=1.0)            # sort by level (tapping again flips direction)
    _scroll_to_start(g)
    first = _first_card_level(g)
    if first is not None and first > 1:  # highest level first => descending; flip
        g.tap(868, 38, delay=1.0)
        _scroll_to_start(g)
    g.tap(1240, 38, delay=1.2)           # 收起 the sidebar so the last column is not clipped
    prev = None
    for _ in range(max_pages):
        hits = _names_on_screen(g, settle(g), target=name)
        names = [h.text for h in hits]
        hit = next((h for h in hits if is_name(h.text, name)), None)
        if hit is not None:
            _open_card(g, name, hit)
            return
        if names == prev:
            break
        prev = names
        next_page(g)
    g.save("open_operator_fail")
    raise LookupError(f"operator {name!r} not found in class {cls}")
