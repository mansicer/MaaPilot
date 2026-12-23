"""同轮的页面判定共用一张截图；点击后必须重新截图。"""
from unittest.mock import Mock, call

from maapilot.crew import craft, manufacture, nav, overlays


def _game(*frames):
    g = Mock()
    g.screencap.side_effect = frames

    def find(pattern, roi, img, **kwargs):
        return pattern if pattern in img else None

    g.find.side_effect = g.find_word.side_effect = find
    return g


def test_manufacture_panel_one_capture_per_page():
    g = _game({"进驻总览", "制造站"}, {"设施信息", "制造站"}, {"生产份数"})
    manufacture.open_panel(g)
    assert g.screencap.call_count == 3
    assert g.find.call_count == 8
    g.tap_hit.assert_called_once_with("制造站", delay=3.0)
    g.tap.assert_called_once_with(*manufacture.PRODUCT_PANEL, delay=2.5)


def test_workshop_refreshes_after_staying_in_base():
    g = _game({"离开罗德岛基建"}, {"点击进行加工"})
    craft.goto_workshop(g)
    assert g.screencap.call_count == 2
    g.tap.assert_called_once_with(443, 495, delay=2.0)
    g.tap_hit.assert_called_once_with("点击进行加工", delay=3)


def test_workshop_overlay_shares_frame_until_dismissed(monkeypatch):
    monkeypatch.setattr(overlays, "_closed", [])
    g = _game({"获得物资"}, {"加工份数"})
    assert craft._back_to_workshop(g)
    assert g.screencap.call_count == 2
    g.tap.assert_called_once_with(640, 640, delay=2.0)


def test_drawer_checks_sign_in_on_same_frame(monkeypatch):
    monkeypatch.setattr(nav, "dismiss_dialogs", lambda g: None)
    monkeypatch.setattr(nav, "is_home", lambda g: False)
    g = _game({"月签到"})
    assert not nav.open_drawer(g)
    g.screencap.assert_called_once_with()
    assert g.tap.call_args_list == [call(270, 38, delay=2.0), call(1215, 68, delay=2.0)]


def test_room_refreshes_after_back(monkeypatch):
    monkeypatch.setattr(nav, "dismiss_dialogs", lambda g: None)
    g = _game({"设施信息"}, {"进驻总览", "训练室"})
    nav.goto_room(g, "训练室")
    assert g.screencap.call_count == 2
    g.back.assert_called_once_with(delay=2.5)
    g.tap_hit.assert_called_once_with("训练室", delay=3.0)
