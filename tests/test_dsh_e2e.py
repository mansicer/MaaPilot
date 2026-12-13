"""plugins/dsh 的「游戏画面」标签在真浏览器里的渲染和交互：假的 DSH 外壳（plugins/dsh/test/e2e/）+ Playwright。

不连模拟器、不启动 DSH。要 `playwright` 包（可选依赖组 e2e）、本机一个 Chromium 内核的浏览器（Edge / Chrome，或
`playwright install chromium`）、DSH 自带的 React（本机全局装了 DSH，或 MAAPILOT_E2E_REACT_DIR 指到
@deepseek-ai/dsh-client-ui-react 的 lib 目录）；少一样就整个跳过。
运行：uv run --no-project --with playwright==1.66.0 --with pytest --with-editable . python -m pytest -q tests/test_dsh_e2e.py
（版本号以 pyproject.toml 的 e2e 组为准；看浏览器窗口：MAAPILOT_E2E_HEADED=1）
"""
import importlib.util
import json
import os
import re
import time

import pytest

from maapilot import paths

pw = pytest.importorskip("playwright.sync_api", reason="没装 playwright（可选依赖组 e2e）")

E2E = paths.ROOT / "plugins" / "dsh" / "test" / "e2e"
_spec = importlib.util.spec_from_file_location("maapilot_fake_dsh", E2E / "fake_dsh.py")
fake_dsh = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fake_dsh)

P = ".dsh-maapilot-"
PANEL = "[data-dsh-maapilot-panel]"
LAYOUT_KEY = "dsh-maapilot.layout.v1"
WAIT = 8000         # 毫秒：界面 2 秒轮询一次状态，留够几轮
ALERT = {"kind": "handoff", "text": "日常停在公开招募，等你处理", "ask": "日常停下了，帮我看看怎么回事"}
# 四种摆放各用一个离分界线远的大小（分界线见 client.js 的 layoutMode）
TALL, WIDE, SMALLISH, TINY = (420, 1000), (1400, 500), (600, 420), (300, 200)


@pytest.fixture(scope="session")
def browser():
    with pw.sync_playwright() as p:
        b, why = None, []
        for channel in ("msedge", "chrome", None):      # 先用系统自带的，再试 Playwright 自己下载的 chromium
            try:
                b = p.chromium.launch(channel=channel, headless=not os.environ.get("MAAPILOT_E2E_HEADED"))
                break
            except Exception as e:
                why.append(f"{channel or 'chromium'}: {str(e).splitlines()[0][:120]}")
        if b is None:
            pytest.skip("没有能用的浏览器（" + "；".join(why) + "）")
        yield b
        b.close()


@pytest.fixture(scope="session")
def server():
    react = fake_dsh.find_react_dir()
    if react is None:
        pytest.skip(f"找不到 DSH 自带的 React（{fake_dsh.REACT_PACKAGE}）：装 DSH，或设 {fake_dsh.REACT_ENV}")
    try:
        s = fake_dsh.FakeDsh(react)
    except ImportError as e:
        pytest.skip(f"生成测试画面要 Pillow：{e}")
    s.url = s.start()
    yield s
    s.stop()


@pytest.fixture
def dsh(browser, server):
    """每个测试一份新的数据和一个新的浏览器环境（localStorage 是空的）。"""
    server.reset()
    context = browser.new_context(viewport={"width": 1500, "height": 1150}, locale="zh-CN")
    context.set_default_timeout(WAIT)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    yield Shell(page, server)
    shell_errors = page.evaluate("window.__shell ? window.__shell.errors : []") if not page.is_closed() else []
    context.close()
    assert not errors and not shell_errors, f"页面里有脚本错误：{errors + shell_errors}"


class Shell:
    def __init__(self, page, server):
        self.page, self.server = page, server

    def open(self, size=TALL, draft=True, wait_state=True):
        self.page.goto(f"{self.server.url}/?w={size[0]}&h={size[1]}" + ("" if draft else "&draft=0"))
        self.page.wait_for_function("window.__shell && window.__shell.ready")
        self.loc("root").wait_for()
        if wait_state:          # 第一份状态到了、截图也显示出来了
            self.page.locator(f"{P}screen img").wait_for()
        return self

    def loc(self, name):
        return self.page.locator(P + name)

    def panel(self, pid):
        return self.page.locator(f'[data-dsh-maapilot-panel="{pid}"]')

    def panel_ids(self):
        return self.page.eval_on_selector_all(PANEL, "els => els.map(e => e.getAttribute('data-dsh-maapilot-panel'))")

    def stored(self):
        return json.loads(self.page.evaluate(f"localStorage.getItem('{LAYOUT_KEY}')") or "null")

    def draft(self):
        return self.page.locator("#composer").input_value()

    def sent(self):
        return self.page.evaluate("window.__shell.sent")

    def resize(self, size):
        self.page.evaluate("([w, h]) => window.__shell.resize(w, h)", list(size))

    def box(self, name):
        b = self.loc(name).bounding_box()
        assert b, f"{name} 不在页面上"
        return b

    def until(self, fn, what, timeout=WAIT):
        """等到 fn() 为真（轮询；界面的数据是定时取的）。"""
        end = time.monotonic() + timeout / 1000
        while True:
            v = fn()
            if v:
                return v
            if time.monotonic() > end:
                raise AssertionError(f"等不到：{what}")
            self.page.wait_for_timeout(50)

    def menu_item(self, text):
        return self.page.locator(f"{P}menu button", has_text=text)

    def drag_grip(self, pid, to_y):
        """按住一个面板的抓手，拖到纵坐标 to_y 再松开。"""
        g = self.panel(pid).locator(P + "grip").bounding_box()
        x, y = g["x"] + g["width"] / 2, g["y"] + g["height"] / 2
        m = self.page.mouse
        m.move(x, y)
        m.down()
        m.move(x, (y + to_y) / 2, steps=8)
        m.move(x, to_y, steps=8)
        self.page.wait_for_timeout(200)         # 落点是按帧算的：松手前等几帧
        m.up()


def below(upper, lower, slack=1):
    return lower["y"] >= upper["y"] + upper["height"] - slack


# ---- 外壳本身：标签注册上了，用的是 DSH 的模块加载方式

def test_tab_is_registered_and_drawn(dsh):
    dsh.open()
    page = dsh.page
    assert page.evaluate("window.__shell.missing") == []            # inject 里要的服务外壳都给了
    assert page.evaluate("window.__shell.tab") == {"id": "dsh-maapilot", "kind": "maapilot", "title": "游戏画面"}
    assert "游戏画面" in page.locator("#tab-title").inner_text()
    assert page.locator("style#dsh-maapilot-style").count() == 1
    img = dsh.loc("screen img")
    dsh.until(lambda: img.evaluate("i => i.complete && i.naturalWidth") == 320, "截图画出来（视频 503，走截图）")
    assert dsh.loc("msg").count() == 0                              # 有画面时没有居中的提示


# ---- 四种摆放

def test_layout_tall_puts_panels_under_a_full_width_screen(dsh):
    dsh.open(TALL)
    screen, info, host = dsh.box("screen"), dsh.box("info"), dsh.page.locator("#host").bounding_box()
    assert below(screen, info)
    assert abs(screen["width"] - host["width"]) <= 2                # 画面占满宽度
    assert abs(screen["height"] - screen["width"] * 9 / 16) <= 2
    assert dsh.panel_ids()[:3] == ["daily", "goals", "commands"]


def test_layout_wide_puts_panels_beside_a_full_height_screen(dsh):
    dsh.open(WIDE)
    screen, info, host = dsh.box("screen"), dsh.box("info"), dsh.page.locator("#host").bounding_box()
    assert info["x"] >= screen["x"] + screen["width"] - 1           # 面板在画面右边
    assert abs(screen["height"] - host["height"]) <= 2              # 画面占满高度
    assert info["y"] < screen["y"] + screen["height"] / 2
    assert dsh.panel_ids()[:3] == ["daily", "goals", "commands"]


def test_layout_neither_shrinks_the_screen(dsh):
    dsh.open(SMALLISH)
    screen, info, host = dsh.box("screen"), dsh.box("info"), dsh.page.locator("#host").bounding_box()
    assert below(screen, info)
    assert screen["width"] < host["width"] - 40                     # 画面缩小了，不再占满宽度
    assert abs(screen["height"] - screen["width"] * 9 / 16) <= 2    # 还是 16:9
    assert info["height"] >= 100                                    # 给面板留出了地方
    assert dsh.panel_ids()


def test_layout_too_small_shows_only_the_screen(dsh):
    dsh.server.state["alerts"] = [ALERT]
    dsh.open(TINY)
    assert dsh.loc("info").count() == 0 and dsh.panel_ids() == []
    screen, host = dsh.box("screen"), dsh.page.locator("#host").bounding_box()
    assert screen["width"] > 100 and screen["y"] + screen["height"] <= host["y"] + host["height"] + 1
    # 没地方放面板时，提示缩成画面上的一个小条，照样能点
    chip = dsh.loc("achip")
    assert ALERT["text"] in chip.inner_text()
    chip.click()
    assert dsh.draft() == ALERT["ask"] and dsh.sent() == []


def test_layout_follows_the_tab_being_resized(dsh):
    dsh.open(TINY)
    assert dsh.loc("info").count() == 0
    dsh.resize(TALL)
    dsh.loc("info").wait_for()
    dsh.until(lambda: below(dsh.box("screen"), dsh.box("info")), "变高后面板到画面下面")
    dsh.resize(WIDE)
    dsh.until(lambda: dsh.box("info")["x"] >= dsh.box("screen")["x"] + dsh.box("screen")["width"] - 1, "变宽后面板到画面右边")
    dsh.resize(TINY)
    dsh.loc("info").wait_for(state="detached")


# ---- 提示条

def test_alert_bar_drafts_its_question_without_sending(dsh):
    dsh.server.state["alerts"] = [ALERT, {"kind": "guard", "text": "合成玉少了 600，日常已停", "ask": "合成玉为什么少了？"}]
    dsh.open(TALL)
    bars = dsh.loc("alert")
    assert bars.count() == 2 and bars.nth(0).inner_text() == ALERT["text"]
    assert below(dsh.box("screen"), bars.nth(0).bounding_box())     # 在面板这一栏里，面板之上
    assert bars.nth(0).bounding_box()["y"] < dsh.panel(dsh.panel_ids()[0]).bounding_box()["y"]
    assert dsh.draft() == ""
    bars.nth(0).click()
    assert dsh.draft() == ALERT["ask"]
    assert dsh.page.evaluate("document.activeElement.id") == "composer"     # 焦点交给输入框
    # 输入框里已有文字：接在后面另起一行，不覆盖
    bars.nth(1).click()
    assert dsh.draft() == ALERT["ask"] + "\n合成玉为什么少了？"
    assert dsh.sent() == []                                         # 只填字，从不发送
    # 提示没了，条也没了
    dsh.server.state["alerts"] = []
    bars.first.wait_for(state="detached")


def test_alert_bar_appears_when_the_state_changes(dsh):
    dsh.open(TALL)
    assert dsh.loc("alert").count() == 0
    dsh.server.state["alerts"] = [ALERT]
    dsh.loc("alert").wait_for()
    assert dsh.loc("alert").inner_text() == ALERT["text"]


def test_host_without_composer_gets_no_draft_buttons(dsh):
    dsh.server.state["alerts"] = [ALERT]
    dsh.open(TALL, draft=False)
    assert dsh.loc("alert").inner_text() == ALERT["text"]
    dsh.loc("alert").click()
    assert dsh.draft() == ""
    assert dsh.panel("daily").locator("button" + P + "ask").count() == 0     # 「立即运行」这类按钮不出现


# ---- 面板内容

def test_goal_progress_bar(dsh):
    dsh.open(TALL)
    goals = dsh.panel("goals").locator(P + "goal")
    assert goals.count() == 2
    first, second = goals.nth(0), goals.nth(1)
    assert "遥 精英2" in first.inner_text() and first.locator(P + "pct").inner_text() == "25%"
    bar, fill = first.locator(P + "bar"), first.locator(P + "bar > i")
    assert bar.count() == 1
    ratio = lambda: fill.bounding_box()["width"] / bar.bounding_box()["width"]     # noqa: E731
    assert abs(ratio() - 0.25) < 0.02
    assert "材料还差 2 种" in first.inner_text()
    # 读不出进度的目标：只有标题，没有进度条
    assert "打通 14-21" in second.inner_text() and second.locator(P + "bar").count() == 0 and second.locator(P + "pct").count() == 0
    # 数据变了，进度条跟着变
    dsh.server.state["goals"][0]["progress"].update(done=3, materials_short=0)
    dsh.until(lambda: first.locator(P + "pct").inner_text() == "75%", "进度变成 75%")
    assert abs(ratio() - 0.75) < 0.02 and "材料已备齐" in first.inner_text()
    # 点目标 → 输入框里问这个目标的进度
    first.click()
    assert "遥 精英2" in dsh.draft() and dsh.sent() == []


def test_daily_panel_buttons_draft(dsh):
    dsh.open(TALL)
    daily = dsh.panel("daily")
    assert "全部完成" in daily.inner_text()
    dsh.until(lambda: "04:40" in daily.inner_text(), "定时时间显示出来")
    daily.locator("button", has_text="立即运行").click()
    assert dsh.draft() == "跑一次日常" and dsh.sent() == []


def test_commands_panel_lists_recent_commands(dsh):
    dsh.open(TALL)
    items = dsh.panel("commands").locator(P + "item")
    assert items.count() == 2
    assert "作战" in items.nth(0).inner_text() and "失败" not in items.nth(0).inner_text()
    assert "升级干员" in items.nth(1).inner_text() and "失败" in items.nth(1).inner_text()
    # 正在跑的命令排在最前面
    dsh.server.state["running"] = {"owner": "maa fight", "job": "maa fight", "since": dsh.server.state["now"]}
    dsh.until(lambda: items.count() == 3 and "进行中" in items.nth(0).inner_text(), "正在跑的命令出现")
    assert "作战" in dsh.loc("estat").inner_text()                   # 画面左上角也标出来


# ---- 收起 / 展开

def test_fold_and_unfold_a_panel(dsh):
    dsh.open(TALL)
    goals = dsh.panel("goals")
    head = goals.locator(P + "head")
    assert head.get_attribute("aria-expanded") == "true" and goals.locator(P + "goal").count() == 2
    full = goals.bounding_box()["height"]
    head.click()
    assert head.get_attribute("aria-expanded") == "false"
    assert goals.locator(P + "goal").count() == 0                    # 内容收起来了
    assert "2 个进行中" in goals.locator(P + "sum").inner_text()      # 换成一行摘要
    assert goals.bounding_box()["height"] < full
    assert dsh.stored()["collapsed"] == {"goals": True}
    assert dsh.panel("daily").locator(P + "head").get_attribute("aria-expanded") == "true"      # 别的面板不受影响
    # 这台设备上记住了：刷新后还是收起的
    dsh.open(TALL)
    goals = dsh.panel("goals")
    assert goals.locator(P + "head").get_attribute("aria-expanded") == "false" and goals.locator(P + "goal").count() == 0
    # 键盘也能展开
    goals.locator(P + "head").focus()
    dsh.page.keyboard.press("Enter")
    assert goals.locator(P + "head").get_attribute("aria-expanded") == "true"
    dsh.until(lambda: goals.locator(P + "goal").count() == 2, "展开后目标回来")
    assert dsh.stored()["collapsed"] == {}


# ---- 移除 / 加回

def test_remove_a_panel_and_add_it_back(dsh):
    dsh.open(TALL)
    dsh.until(lambda: dsh.panel_ids() == ["daily", "goals", "commands", "custom:stock"], "默认三个面板加上自定义面板")
    more = dsh.panel("goals").locator(P + "more")
    more.click()
    assert more.get_attribute("aria-expanded") == "true"
    dsh.menu_item("移除").click()
    dsh.panel("goals").wait_for(state="detached")
    assert dsh.panel_ids() == ["daily", "commands", "custom:stock"]
    assert "goals" not in dsh.stored()["order"]
    assert dsh.loc("menu").count() == 0                              # 菜单关了
    # 「添加面板」里有它，加回来排在最后
    add = dsh.page.locator("button", has_text="添加面板")
    add.click()
    names = dsh.page.locator(f"{P}menu button").all_inner_texts()
    assert "进行中的目标" in names and "理智与剿灭" in names and "日常" not in names
    dsh.menu_item("进行中的目标").click()
    dsh.panel("goals").wait_for()
    assert dsh.panel_ids() == ["daily", "commands", "custom:stock", "goals"]
    assert dsh.stored()["order"] == ["daily", "commands", "custom:stock", "goals"]
    assert dsh.panel("goals").locator(P + "goal").count() == 2       # 内容照常


def test_add_builtin_panel_and_remove_custom_panel(dsh):
    dsh.open(TALL)
    custom = dsh.panel("custom:stock")
    custom.wait_for()
    assert "库存速览" in custom.inner_text() and "123 万" in custom.inner_text() and "暂无数据" in custom.inner_text()
    # 默认不显示的内置面板，从「添加面板」加上
    dsh.page.locator("button", has_text="添加面板").click()
    dsh.menu_item("理智与剿灭").click()
    sanity = dsh.panel("sanity")
    dsh.until(lambda: "210 / 210" in sanity.inner_text() and "1200 / 1800" in sanity.inner_text(), "理智面板的数据")
    # 移除自定义面板：这台设备记下「不要」，下次数据来了也不再冒出来
    custom.locator(P + "more").click()
    dsh.menu_item("移除").click()
    custom.wait_for(state="detached")
    assert dsh.stored()["removed"] == ["custom:stock"]
    dsh.open(TALL)
    sanity.wait_for()
    dsh.until(lambda: "210 / 210" in sanity.inner_text(), "刷新后面板数据回来")
    assert dsh.panel_ids() == ["daily", "goals", "commands", "sanity"]
    # 点菜单外面，菜单关上
    dsh.panel("daily").locator(P + "more").click()
    dsh.loc("menu").wait_for()
    dsh.loc("screen").click()
    dsh.loc("menu").wait_for(state="detached")


def test_menu_moves_a_panel_up_and_down(dsh):
    dsh.server.panels["custom"] = []
    dsh.open(TALL)
    dsh.panel("daily").locator(P + "more").click()
    assert dsh.menu_item("上移").is_disabled() and dsh.menu_item("下移").is_enabled()
    dsh.menu_item("下移").click()
    dsh.until(lambda: dsh.panel_ids() == ["goals", "daily", "commands"], "日常下移一位")
    assert dsh.stored()["order"] == ["goals", "daily", "commands"]


# ---- 拖动排序

def test_drag_the_grip_to_reorder(dsh):
    dsh.server.panels["custom"] = []
    dsh.open(TALL)
    assert dsh.panel_ids() == ["daily", "goals", "commands"]
    assert dsh.stored() is None                                      # 没动过就什么都不存
    # 第一个拖到最后一个下面
    last = dsh.panel("commands").bounding_box()
    dsh.drag_grip("daily", last["y"] + last["height"] - 6)
    dsh.until(lambda: dsh.panel_ids() == ["goals", "commands", "daily"], "日常拖到最后")
    dsh.until(lambda: (dsh.stored() or {}).get("order") == ["goals", "commands", "daily"], "新顺序写进 localStorage")
    dsh.until(lambda: dsh.page.locator("[data-dsh-maapilot-panel][style*='translate']").count() == 0, "拖动的位移收掉")
    # 位置真的换了，不只是属性
    tops = [dsh.panel(i).bounding_box()["y"] for i in ("goals", "commands", "daily")]
    assert tops == sorted(tops) and len(set(tops)) == 3
    # 最后一个往上拖到中间
    mid = dsh.panel("commands").bounding_box()
    dsh.drag_grip("daily", mid["y"] + 4)
    dsh.until(lambda: dsh.panel_ids() == ["goals", "daily", "commands"], "日常拖回中间")
    assert dsh.stored()["order"] == ["goals", "daily", "commands"]
    # 刷新后顺序还在
    dsh.open(TALL)
    assert dsh.panel_ids() == ["goals", "daily", "commands"]


def test_drag_that_goes_nowhere_keeps_the_order(dsh):
    dsh.server.panels["custom"] = []
    dsh.open(TALL)
    g = dsh.panel("goals").locator(P + "grip").bounding_box()
    dsh.drag_grip("goals", g["y"] + g["height"] / 2 + 6)             # 只挪了几个像素
    dsh.page.wait_for_timeout(400)
    assert dsh.panel_ids() == ["daily", "goals", "commands"] and dsh.stored() is None
    # 抓手不是折叠开关：拖完面板还是展开的
    assert dsh.panel("goals").locator(P + "head").get_attribute("aria-expanded") == "true"


# ---- 后端断开

def test_backend_down_says_so_and_recovers(dsh):
    dsh.open(TALL)
    assert dsh.loc("msg").count() == 0
    dsh.server.backend = "down"
    msg = dsh.loc("msg")
    msg.wait_for()
    retry = msg.locator("button")
    assert retry.count() == 1 and msg.inner_text().strip() != retry.inner_text().strip()       # 一句说明 + 「重试」
    assert "遥 精英2" in dsh.panel("goals").inner_text()              # 面板留着最后一次的数据
    dsh.server.backend = "up"
    retry.click()
    msg.wait_for(state="detached")
    assert dsh.loc("screen img").count() == 1


def test_backend_starting_shows_a_waiting_message_without_retry(dsh):
    dsh.server.backend = "starting"
    dsh.open(TALL, wait_state=False)
    msg = dsh.loc("msg")
    msg.wait_for()
    dsh.until(lambda: dsh.server.count("/maapilot/_dsh/backend") >= 1, "问过插件后端的情况")
    dsh.page.wait_for_timeout(300)
    assert msg.inner_text().strip() != "" and msg.locator("button").count() == 0
    dsh.server.backend = "up"                                        # 起来了：不用点，自己恢复
    msg.wait_for(state="detached")
    dsh.loc("screen img").wait_for()
    assert "遥 精英2" in dsh.panel("goals").inner_text()


def test_backend_down_from_the_start(dsh):
    dsh.server.backend = "down"
    dsh.open(TALL, wait_state=False)
    dsh.loc("msg").locator("button").wait_for()                      # 说明 + 「重试」
    assert dsh.loc("screen img").count() == 0
    assert dsh.server.count("/maapilot/api/state") >= 1


# --- 推送、断开时留着最后一帧、两种提示 -------------------------------------------------------------------------------

def test_push_delivers_changes_and_polling_stops(dsh):
    dsh.server.push = True
    dsh.open(TALL)
    dsh.until(lambda: dsh.server.count("/maapilot/api/events") >= 1, "连上推送")
    dsh.page.wait_for_timeout(500)
    polled = dsh.server.count("/maapilot/api/state")
    dsh.server.state["alerts"] = [ALERT]
    dsh.loc("alert").wait_for()                                     # 变化是推过来的
    dsh.server.panels["builtin"]["sanity"] = None
    dsh.page.wait_for_timeout(4500)                                 # 比轮询的间隔长
    assert dsh.server.count("/maapilot/api/state") == polled        # 推送连着：不再轮询
    # 推送断了：退回轮询，数据照样跟着变
    dsh.server.push = False
    dsh.server.state["alerts"] = []
    dsh.loc("alert").wait_for(state="detached")
    assert dsh.server.count("/maapilot/api/state") > polled


def test_last_frame_stays_when_the_screen_is_lost(dsh):
    dsh.open(TALL)
    dsh.until(lambda: dsh.server.count("/maapilot/api/screen.jpg") >= 3, "画面在更新")
    dsh.server.backend = "down"
    dsh.loc("msg").wait_for()
    assert dsh.loc("screen img").count() == 1                       # 最后一帧还在，没换成一行字
    dsh.until(lambda: "画面停在" in dsh.loc("screen").inner_text(), "「画面停在几点」")
    assert re.search(r"画面停在 \d\d:\d\d", dsh.loc("screen").inner_text())
    dsh.server.backend = "up"
    dsh.loc("msg").locator("button").click()
    dsh.loc("msg").wait_for(state="detached")
    dsh.until(lambda: "画面停在" not in dsh.loc("screen").inner_text(), "恢复后不再说画面停在")


def test_info_alerts_look_different_and_stay_off_the_small_chip(dsh):
    info = {"kind": "goal_due", "level": "info", "text": "目标「换完商店」还剩 2 天", "ask": "「换完商店」还来得及吗？"}
    dsh.server.state["alerts"] = [dict(ALERT, level="warn"), info]
    dsh.server.state["goals"][1]["progress"] = {"done": None, "total": None, "gap": None, "materials_short": None,
                                               "unknown": "技能3专精"}
    dsh.open(TALL)
    bars = dsh.loc("alert")
    assert bars.count() == 2
    assert "alert-info" not in bars.nth(0).get_attribute("class") and "alert-info" in bars.nth(1).get_attribute("class")
    assert "技能3专精还没读到" in dsh.panel("goals").inner_text()
    bars.nth(1).click()
    assert dsh.draft() == info["ask"]
    dsh.resize(TINY)                                                # 放不下面板：画面上的小条只留要处理的事
    dsh.loc("achip").wait_for()
    assert dsh.loc("achip").inner_text() == ALERT["text"]
    dsh.server.state["alerts"] = [info]
    dsh.loc("achip").wait_for(state="detached")


def test_phone_touch_targets_and_menus_stay_on_screen(browser, server):
    """手机（窄、触屏）：菜单不出屏幕，可点的地方够大，长标题不把面板撑宽。"""
    server.reset()
    server.state["goals"][0]["title"] = "一个特别特别特别特别特别特别特别特别特别特别特别特别长的目标名字"
    server.state["alerts"] = [ALERT]
    context = browser.new_context(viewport={"width": 375, "height": 812}, has_touch=True, is_mobile=True, locale="zh-CN")
    context.set_default_timeout(WAIT)
    page = context.new_page()
    try:
        dsh = Shell(page, server).open((375, 760))
        dsh.panel("goals").wait_for()
        assert page.evaluate("matchMedia('(pointer:coarse)').matches")
        host = page.locator("#host").bounding_box()
        for pid in dsh.panel_ids():                                   # 面板都在标签的宽度以内
            b = dsh.panel(pid).bounding_box()
            assert b["x"] >= host["x"] - 1 and b["x"] + b["width"] <= host["x"] + host["width"] + 1, pid
        for sel in (P + "grip", P + "more", P + "alert"):
            for el in page.locator(sel).all():
                assert el.bounding_box()["height"] >= 35.5, sel         # 36px，留出小数的误差
        more = dsh.panel("daily").locator(P + "more")
        more.tap()
        menu = dsh.loc("menu")
        menu.wait_for()
        m = menu.bounding_box()
        assert m["x"] >= 0 and m["x"] + m["width"] <= 375
        assert all(x.bounding_box()["height"] >= 35.5 for x in menu.locator("button").all())
        dsh.menu_item("下移").tap()                                    # 触屏点得动
        dsh.until(lambda: dsh.panel_ids()[:2] == ["goals", "daily"], "点「下移」后换了位置")
    finally:
        context.close()
