"""Game 连模拟器时用模拟器自己的截图接口（MuMu 共享内存截图）：找得到就用，找不到、出错照旧 adb 截图。不连设备。"""
from types import SimpleNamespace

import pytest

from maapilot.crew import core
from maapilot.crew.device import Connection

MUMU = {"extras": {"mumu": {"enable": True, "index": 0, "path": "C:/Program Files/Netease/MuMu"}}}


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(core, "_EXTRAS", {})


def found(*devs):
    return lambda: [SimpleNamespace(address=a, config=c) for a, c in devs]


def test_mumu_found(monkeypatch):
    monkeypatch.setattr(core.Toolkit, "find_adb_devices", found(("127.0.0.1:16384", MUMU)))
    assert core.emulator_extras(Connection("127.0.0.1:16384")) == MUMU


def test_other_address_or_no_extras(monkeypatch):
    monkeypatch.setattr(core.Toolkit, "find_adb_devices", found(("127.0.0.1:5555", MUMU), ("127.0.0.1:16384", {})))
    assert core.emulator_extras(Connection("127.0.0.1:16384")) == {}


def test_discovery_error_falls_back(monkeypatch):
    def boom():
        raise RuntimeError("no adb")
    monkeypatch.setattr(core.Toolkit, "find_adb_devices", boom)
    assert core.emulator_extras(Connection("127.0.0.1:16384")) == {}


def test_looked_up_once_per_address(monkeypatch):
    calls = []

    def find():
        calls.append(1)
        return [SimpleNamespace(address="127.0.0.1:16384", config=MUMU)]
    monkeypatch.setattr(core.Toolkit, "find_adb_devices", find)
    for _ in range(3):
        core.emulator_extras(Connection("127.0.0.1:16384"))
    assert len(calls) == 1
