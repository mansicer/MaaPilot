"""干员页的当前模组和管理页的各模组。只看卡片，不点卡片上的任何按钮。"""
from __future__ import annotations

import re
import time

from maapilot.crew import oplist, reading
from maapilot.crew.core import REF_H, Game
from maapilot.knowledge import gamedata

# 干员页右下角：模组代号、STAGE 和管理按钮共用这块区域（1280x720 参考坐标）。
MODULE_ROI = (1050, 500, 200, 110)
MANAGE = (r"^管理", MODULE_ROI)
ORIGINAL_ROI = (1089, 522, 41, 41)
ORIGINAL_FRAME_MIN, ORIGINAL_INSIDE_MAX = 210, 100

# 管理页右侧卡片。下方一张可能只露出半截，按钮完整可见才读。
PAGE_MARK = ("基础数值", (0, 60, 420, 455))
PAGE_TRIES, PAGE_INTERVAL = 3, 0.5
CARDS_ROI = (760, 65, 500, REF_H - 65)
SWIPE_X = 700                     # 卡片左侧，避开操作按钮
CODE_CX = (855, 945)
BUTTON_DY = (34, 58)              # 相对模组代号中心
MAX_GRAY = (55, 100)              # MAX 窄灰底，两侧比它暗
MAX_PEAK = 150
ARROW_DY = (36, 42, 48)          # 上箭头、间隙、下箭头
ARROW_MIN, ARROW_GAP_MAX = 160, 135
STAGE_DX = (160, 210, 242)       # 右上角大号数字：底色、1 的笔画、2 的笔画
STAGE_DY = -68
STROKE_DELTA = (12, 30)
BLANK_DELTA = 7

# OCR v3 会把 BOM-X 等代号中的拉丁字母认成形近的西里尔字母。
_LETTERS = str.maketrans("АВЕКМНОРСТХ", "ABEKMHOPCTX") | gamedata.MODULE_LETTERS


def code(text: str) -> str:
    return re.sub(r"[ .·-]", "", text.upper().translate(_LETTERS))


def _entries(name: str) -> list[dict] | None:
    try:
        return gamedata.modules_of(name)
    except (gamedata.ModuleDataUnavailable, gamedata.UnknownNameError, OSError):
        return None


def read_equipped(g: Game, img, name: str) -> dict | None:
    label = stage = None
    for hit in g.ocr(MODULE_ROI, img=img):
        x, y = hit.center
        text = hit.text.upper().replace(" ", "")
        if 1080 <= x <= 1135 and 568 <= y <= 590:
            label = code(text)
        if 1160 <= x <= 1240 and 530 <= y <= 560:
            stage = reading.label_digit(text, "STAGE", 3)
    # v3 有时漏掉 ORIGINAL，核对原始证章的白框和暗底。
    x, y, w, h = ORIGINAL_ROI
    icon = img[y:y+h, x:x+w]
    frame = (icon[1:4], icon[-4:-1], icon[:, 1:4], icon[:, -4:-1])
    if label == "ORIGINAL" or (all(edge.mean() > ORIGINAL_FRAME_MIN for edge in frame)
                               and icon[7:-7, 7:-7].max() < ORIGINAL_INSIDE_MAX):
        return {"type": "original", "level": 0}
    if not label or label[-1] not in gamedata.MODULE_LABEL or stage is None:
        return None
    prefix = label[:-1].replace("1", "I").replace("0", "O")
    if not re.fullmatch(r"[A-Z]{2,5}", prefix):
        return None
    kind = label[-1]
    # 干员页没有模组名。代号有歧义（R1N / RIN、A / Δ）时要求游戏表里只有一个对应项。
    if kind == "A" or prefix != label[:-1]:
        possible = ("A", "D") if kind == "A" else (kind,)
        kinds = {m["typeName2"] for m in _entries(name) or []
                 if m["typeName1"] == prefix and m["typeName2"] in possible}
        if len(kinds) != 1:
            return None
        kind = kinds.pop()
    return {"type": kind, "level": stage}


def _stage(img, x: int, y: int, marks: set[str]) -> int | None:
    """以模组代号为锚。未解锁卡也有数字背景；先核对代号下方的按钮。"""
    if "解锁" in marks:
        return None if "MAX" in marks else 0
    if "MAX" in marks:
        return 3
    # v3 可能只认出 M。核对 MAX 的窄灰底，两侧是暗色；不能只凭一个字母判满级。
    if any(m.startswith("M") for m in marks):
        band = img[y+41:y+52]
        badge = band[:, x-16:x+17]
        sides = [band[:, x+d:x+d+6] for d in (-34, 28)]
        if (MAX_GRAY[0] <= badge.mean() <= MAX_GRAY[1] and badge.max() < MAX_PEAK
                and all(s.mean() < MAX_GRAY[0] for s in sides)):
            return 3
    # 可升级卡有两条白色向上箭头。只在两条都亮、间隙暗时读右上角的大号 1 / 2。
    def brightness(dx, dy):
        return img[y+dy-3:y+dy+4, x+dx-3:x+dx+4].mean()

    top, gap, bottom = (brightness(0, dy) for dy in ARROW_DY)
    if min(top, bottom) < ARROW_MIN or gap > ARROW_GAP_MAX:
        return None
    base, one, two = (brightness(dx, STAGE_DY) for dx in STAGE_DX)
    one, two = one - base, two - base
    if STROKE_DELTA[0] <= one <= STROKE_DELTA[1] and abs(two) < BLANK_DELTA:
        return 1
    if STROKE_DELTA[0] <= two <= STROKE_DELTA[1] and abs(one) < BLANK_DELTA:
        return 2
    return None


def _card_matches(label: str, entry: dict, x: int, y: int, hits) -> bool:
    name = re.sub(r"\W", "", entry["uniEquipName"])
    if not name or not any(re.sub(r"\W", "", h.text) == name and h.center[0] > x + 70
                           and 28 <= y - h.center[1] <= 60 for h in hits):
        return False
    # 同行全名必须吻合。前缀和类型字符至多一处容错，不能把明确的其他类型当成目标。
    prefix, kind = entry["typeName1"], entry["typeName2"]
    if len(label) == len(prefix) + 1 and label[-1] == kind:
        return reading.matches(label[:-1], prefix)
    if not label.startswith(prefix):
        return False
    suffix = label[len(prefix):]
    if suffix in gamedata.MODULE_LABEL:
        return kind == "D" and suffix == "A"  # Δ 与 A 形近
    # 希腊字母可能被读成一个无效代号（α → O），或多带一条竖笔（α → αl）。
    return bool(re.fullmatch(r"[A-Z0-9]", suffix)) or (len(suffix) == 2 and suffix[0] == kind and suffix[1] in "IL1|")


def _cards(img, hits, entries: list[dict]) -> dict[str, int]:
    levels = {}
    for hit in hits:
        x, y = hit.center
        if not (CODE_CX[0] <= x <= CODE_CX[1] and 80 <= y <= img.shape[0] - BUTTON_DY[1]):
            continue
        label = code(hit.text)
        matches = [m for m in entries if _card_matches(label, m, x, y, hits)]
        if len(matches) != 1:
            continue
        marks = {h.text.upper() for h in hits if abs(h.center[0] - x) <= 12
                 and BUTTON_DY[0] <= h.center[1] - y <= BUTTON_DY[1]}
        level = _stage(img, x, y, marks)
        if level is not None:
            levels[matches[0]["typeName2"]] = level
    return levels


def _management_frame(g: Game):
    """切页或滑动后可能还在过渡。核对标记和读卡片用同一帧。"""
    for attempt in range(PAGE_TRIES):
        if attempt:
            time.sleep(PAGE_INTERVAL)
        img = g.screencap()
        if g.find_word(*PAGE_MARK, img=img):
            return img
    return None


def _inventory(types: list[str], levels: dict[str, int]) -> list[dict]:
    return [{"type": t, "level": levels.get(t), "unlocked": levels[t] > 0 if t in levels else None}
            for t in types]


def _inspect(g: Game, name: str, entries: list[dict], levels: dict[str, int], shots: list) -> None:
    missing = {m["typeName2"] for m in entries} - levels.keys()
    if not missing:
        return
    button = g.find(*MANAGE)
    if not button or not (1160 <= button.center[0] <= 1235 and 560 <= button.center[1] <= 595):
        return
    g.tap_hit(button, delay=1.2)
    entered = False
    try:
        # 选中行不一定在首屏。只在核对过的管理页上滑动。
        for move in (None, (580, 140), (140, 580)):
            if move:
                g.swipe(SWIPE_X, move[0], SWIPE_X, move[1], duration_ms=450, delay=1.0)
            img = _management_frame(g)
            if img is None:
                if entered and oplist.on_operator_page(g):
                    entered = False  # 已经回到详情页，不再按返回
                break
            entered = True
            try:
                hits = g.ocr(CARDS_ROI, img=img)
            finally:
                shots.append(g.save(f"state_modules_{name}"))
            cards = _cards(img, hits, entries)
            for kind in missing.intersection(cards):
                levels[kind] = cards[kind]
            missing.difference_update(cards)
            if not missing:
                break
    finally:
        if entered:
            g.back()
            try:
                g.wait(*MANAGE, timeout=oplist.BACK_TIMEOUT, overlays=False)
            except TimeoutError:
                pass  # 不盲按第二次。保留已读卡片，state op 随后统一导航回列表清筛选。


def read_modules(g: Game, name: str, equipped: dict | None) -> tuple[list[dict] | None, list]:
    """返回各类型的读数和截图。装备只证明这一种已解锁，原始证章不证明任何类型未解锁。"""
    entries = _entries(name)
    types = [m["typeName2"] for m in entries or []]
    levels = {}
    if equipped and equipped["type"] != "original" and (not entries or equipped["type"] in types):
        kind = equipped["type"]
        levels[kind] = equipped["level"]
        if kind not in types:
            types.append(kind)
    # 表里明确没有模组返回 []；没有表且详情页也没读出则为未知。
    if not types:
        return ([] if entries is not None else None), []
    shots = []
    try:
        _inspect(g, name, entries or [], levels, shots)
    except Exception as e:
        # 进管理页、翻页或返回失败时，仍能拿到前面已确认的卡片和截图。
        e.modules = _inventory(types, levels)
        e.module_shots = shots
        raise
    return _inventory(types, levels), shots
