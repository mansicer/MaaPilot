"""Navigation helpers shared by features (drawer, dialogs, main-story stage pages)."""
from __future__ import annotations

import time

from maapilot.crew import overlays
from maapilot.crew.core import REF_W, Game

DRAWER = {"首页": (92, 260), "干员": (308, 260), "编队": (237, 190), "终端": (530, 190),
          "基建": (688, 190), "档案": (450, 260)}


HOME_BUTTONS = {"干员": (941, 335), "终端": (960, 190), "基建": (980, 600), "编队": (740, 335), "档案": (395, 625),
                "采购中心": (838, 490)}     # 采购中心：首页右边蓝色大按钮（真机 10-02～10-05；它的字 OCR 常读成"采购心""采购口心"）

# 基建里的房间名（进驻总览上按名字找房间时，免得把差一个字的别的房间认错）
ROOMS = ("控制中枢", "制造站", "贸易站", "发电站", "宿舍", "会客室", "加工站", "办公室", "训练室")


# the home screen's "终端" button, glyphs included whole: the old (880, 100, 160, 80) cut off their lower part and OCR
# then often read only "端" on the home screen (F15). Keep page rule `home` in pagerules/official.yaml on the same box.
HOME_ROI = (860, 100, 200, 110)


def is_home(g: Game) -> bool:
    return g.find(r"终端", HOME_ROI) is not None


# the "system fault" dialog the game shows when it drops the connection (真机 2026-09-29, tests/fixtures/screens/
# offline_dialog.jpg): white text "当前系统发生未知故障，尝试重新恢复" at about (422, 320)-(858, 344) on a dark
# full-width band, a single ✓ centred at (640, 491). Keep page rule `game_offline` in pagerules/official.yaml on the
# same box. MaaCore matches it as OfflineConfirm and stops (D137).
OFFLINE_TEXT = r"未知故障|尝试重新恢复"
OFFLINE_ROI = (300, 290, 680, 90)
OFFLINE_OK = (640, 491)


def dismiss_offline(g: Game) -> bool:
    """Press ✓ on the connection-fault dialog when it is up; True if it was."""
    if g.find(OFFLINE_TEXT, OFFLINE_ROI) is None:
        return False
    g.tap(*OFFLINE_OK, delay=3.0)
    return True


def recover_offline(g: Game, timeout: float = 45.0, interval: float = 3.0) -> dict:
    """After a connection fault (D137): press ✓ and wait for the game's own reconnect to land on the home screen.
    Returns {"tapped": pressed ✓ at least once, "home": back on the home screen}; not home within `timeout` (still
    reconnecting, bounced to the title screen, ...) → home False, the caller restarts the client."""
    tapped = dismiss_offline(g)
    if not tapped:                                        # no dialog: nothing to wait for
        return {"tapped": False, "home": is_home(g)}
    deadline = time.monotonic() + timeout
    while not is_home(g):
        if time.monotonic() >= deadline:
            return {"tapped": True, "home": ensure_home(g, rounds=2)}   # e.g. an announcement after reconnecting
        time.sleep(interval)
        dismiss_offline(g)                                # the fault can come back while reconnecting
    return {"tapped": True, "home": True}


def dismiss_dialogs(g: Game) -> None:
    """关掉认得的遮挡（连接故障、公告、月签到、登录活动页、设置页、角色档案教程……，表在 maapilot.crew.overlays；
    关掉的都记在那里，活动签到页、月签到交给 agent），再确认"离开罗德岛基建"（导航要离开基建时才对，所以不在那张表里）。"""
    overlays.dismiss_all(g)
    if g.find(r"离开罗德岛基建", (300, 260, 700, 80)):
        g.tap(842, 495, delay=2.5)                       # confirm leaving the base


def open_drawer(g: Game) -> bool:
    """Returns True with the drawer open, False if we are on the home screen (which has no drawer)."""
    for _ in range(5):
        dismiss_dialogs(g)
        if is_home(g):
            return False
        g.tap(270, 38, delay=2.0)
        img = g.screencap()
        if g.find(r"首页|终端|基建", (40, 80, 720, 200), img):
            return True
        if g.find(r"月签到", (0, 60, 400, 80), img):     # that tap hit the home sign-in icon => we are home
            # we opened it ourselves (not shown by the game), so it is not recorded as a closed overlay
            g.tap(1215, 68, delay=2.0)
            return False
        time.sleep(1.5)
    g.save("open_drawer_fail")
    raise RuntimeError("could not open the navigation drawer")


def goto(g: Game, entry: str) -> None:
    """去抽屉 / 首页上的入口（DRAWER、HOME_BUTTONS）。抽屉里没有的入口（采购中心）先经抽屉回首页，再点首页的按钮。"""
    if open_drawer(g):
        if entry in DRAWER:
            g.tap(*DRAWER[entry], delay=3.0)
            dismiss_dialogs(g)
            return
        g.tap(*DRAWER["首页"], delay=3.0)
        dismiss_dialogs(g)
        if not is_home(g):
            g.save("goto_home_fail")
            raise RuntimeError(f"could not reach the home screen on the way to {entry}")
    if entry != "首页":                                    # home screen: use its big buttons
        g.tap(*HOME_BUTTONS[entry], delay=3.0)
    dismiss_dialogs(g)


def ensure_home(g: Game, rounds: int = 3) -> bool:
    """Back to the home screen from wherever MAA StartUp gave up (decision D110): known dialogs, then goto 首页
    (the drawer); when the drawer won't open, the Android back key. At most `rounds` rounds; False = not home."""
    for _ in range(rounds):
        dismiss_dialogs(g)
        if is_home(g):
            return True
        try:
            if not open_drawer(g):                        # open_drawer found the home screen (itself or via the sign-in icon)
                return True
        except RuntimeError:                              # no drawer: some full-screen page without one
            g.key_back(delay=2.0)
            continue
        g.tap(*DRAWER["首页"], delay=3.0)
        dismiss_dialogs(g)
        if is_home(g):
            return True
    g.save("ensure_home_fail")
    return False


def goto_room(g: Game, room: str) -> None:
    """Open a base room by its label (训练室 / 加工站 / ...), from anywhere. 房间名、"进驻总览"、"设施信息"按词认
    （OCR 读错一个字也认得，`Game.find_word`）。"""
    for _ in range(8):
        dismiss_dialogs(g)
        img = g.screencap()
        if g.find_word("进驻总览", (20, 95, 140, 50), img):           # base overview
            hit = g.find_word(room, (0, 60, REF_W, 620), img, vocab=ROOMS)
            if hit:
                g.tap_hit(hit, delay=3.0)
                g.wait(r"设施信息", (10, 170, 120, 50), timeout=10)
                return
            g.swipe(900, 400, 500, 400, duration_ms=500, delay=1.5)
            continue
        if g.find_word("设施信息", (10, 170, 120, 50), img):           # inside some room
            g.back(delay=2.5)
            continue
        goto(g, "基建")
        time.sleep(3)
    g.save("goto_room_fail")
    raise RuntimeError(f"could not open room {room}")
