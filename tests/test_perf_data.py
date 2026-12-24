"""本地小表测试：不依赖下载的游戏数据。"""
import json
import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

from maapilot import paths
from maapilot.knowledge import _json, live, maa_activity, recipes, stages


def test_only_map_open_and_refresh_tasks(tmp_path, monkeypatch):
    now = datetime(2026, 1, 1, tzinfo=UTC)
    def activity(key, start):
        return maa_activity.Activity(key, key, "", start, start + timedelta(days=1), (key + "-1",), False, None)
    old, new = activity("OLD", now - timedelta(days=1)), activity("NEW", now)
    monkeypatch.setattr(maa_activity, "_activities", lambda server: (old, new))
    monkeypatch.setattr(stages, "_by_code", lambda: {
        "NEW-2": [{"stageType": "ACTIVITY", "code": "NEW-2", "difficulty": "NORMAL", "stageId": sid}
                  for sid in ("ok", "ok#f#")]})
    mapped = Mock(wraps=maa_activity.map_stages)
    monkeypatch.setattr(maa_activity, "map_stages", mapped)
    path = tmp_path / "tasks.json"
    monkeypatch.setenv(maa_activity.TASKS_FILE_ENV, str(path))
    path.write_text(json.dumps({"NEW-2@SideStoryStage": {}, "OLD-3@SideStoryStage": {}}))
    assert maa_activity.current(now)[0].stages == ("ok",)
    mapped.assert_called_once_with(new)
    assert maa_activity.supported_values(new) == {"NEW-1", "NEW-2"}
    stamp = path.stat().st_mtime_ns
    path.write_text("{}")
    os.utime(path, ns=(stamp, stamp))
    assert maa_activity.current(now)[0].stages == ()


def test_ambiguous_stage_one_snapshot(monkeypatch):
    rows = [{"stageId": sid, "zoneId": sid, "code": "X-1", "difficulty": "NORMAL", "stageType": "ACTIVITY"}
            for sid in ("a", "b")]
    monkeypatch.setattr(stages, "_stage_table", lambda: {})
    monkeypatch.setattr(stages, "_by_code", lambda: {"X-1": rows})
    current = Mock(return_value=[SimpleNamespace(stages=("b",))])
    ref = stages.resolve_stage("X-1", events=SimpleNamespace(current=current))
    assert (ref.stage_id, ref.nav_kind) == ("b", "ss_current")
    current.assert_called_once_with()


def test_building_table_shared_and_replaced(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "DATA", tmp_path)
    p = tmp_path / "building_data.json"
    def write(seconds):
        row = {"itemId": "chip", "formulaType": "F_ASC", "costPoint": seconds}
        p.write_text(json.dumps({"manufactFormulas": {"1": row}}))
    write(1)
    reader = Mock(wraps=_json.read_json)
    monkeypatch.setattr(_json, "read_json", reader)
    recipes._building_data()
    assert recipes.manufacture_seconds("chip") == 1
    reader.assert_called_once_with(p)
    write(100)
    assert recipes.manufacture_seconds("chip") == 100


def test_live_reuses_json_not_mutable_results(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "DATA", tmp_path)
    monkeypatch.setattr(live, "_known_stages", lambda: {"s"})
    monkeypatch.setattr(live, "_known_items", lambda: {"i"})
    d = live.live_dir()
    d.mkdir()
    now = datetime(2026, 1, 1, tzinfo=UTC)
    def write(file, doc):
        (d / file).write_text(json.dumps(doc))
    write(live.MANIFEST_NAME, {live.VALUES_FILE: {"fetched_at": now.isoformat()}})
    write(live.VALUES_FILE, {"code": 200, "data": [{"itemId": "i", "itemValueAp": 3}]})
    write(live.stages_file("CN"), [{"stageId": "s", "apCost": 10, "existence": {"CN": {"exist": True}}}])
    row = {"stageId": "s", "itemId": "i", "times": 100, "quantity": 50, "end": None}
    write(live.matrix_file("CN"), {"matrix": [row]})
    reader = Mock(wraps=_json.read_json)
    monkeypatch.setattr(_json, "read_json", reader)
    first = live.load(now=now)
    first.rates["s"].clear()
    first.values.clear()
    again = live.load(now=now)
    assert again.rates == {"s": {"i": .5}} and again.values == {"i": 3}
    assert reader.call_count == 3
    assert live.load(now=now + timedelta(days=8)).values is None
    write(live.matrix_file("CN"), {"matrix": [{**row, "quantity": 100}]})
    assert live.load(now=now).rates["s"]["i"] == 1



def test_live_snapshot_reuses_json_and_invalidates_on_atomic_replace(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "DATA", tmp_path)
    monkeypatch.setattr(live, "_known_stages", lambda: {"s"})
    monkeypatch.setattr(live, "_known_items", lambda: {"i"})
    now = datetime(2026, 1, 1, tzinfo=UTC)
    row = {"stageId": "s", "itemId": "i", "times": 100, "quantity": 50, "end": None}
    stage = {"stageId": "s", "apCost": 10, "existence": {"CN": {"exist": True}}}
    values = {"code": 200, "data": [{"itemId": "i", "itemValueAp": 3}]}
    penguin = live._penguin_snapshot("CN")
    yituliu = live.live_dir() / live.VALUES_SNAPSHOT
    stamp = {"fetched_at": now.isoformat()}
    live._write_atomic(penguin, stamp, {"matrix": {"matrix": [row]}, "stages": [stage]})
    live._write_atomic(yituliu, stamp, values)

    reader = Mock(wraps=live._decode_snapshot)
    monkeypatch.setattr(live, "_decode_snapshot", reader)
    assert set(live.ages(now=now).values()) == {0}
    reader.assert_not_called()
    first = live.load(now=now)
    first.rates["s"].clear()
    first.values.clear()
    again = live.load(now=now)
    assert again.rates == {"s": {"i": .5}} and again.values == {"i": 3}
    assert reader.call_count == 2

    later = now + timedelta(hours=1)
    live._write_atomic(penguin, {"fetched_at": later.isoformat()}, {"matrix": {"matrix": [{**row, "quantity": 90}]}, "stages": [stage]})
    fresh = live.load(now=later)
    assert fresh.matrix_at == later and fresh.rates == {"s": {"i": .9}}
    assert reader.call_count == 3
    assert live.load(now=now + timedelta(days=8)).values is None
    assert reader.call_count == 3


def test_live_does_not_decode_stale_snapshot_payload(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "DATA", tmp_path)
    monkeypatch.setattr(live, "_known_stages", lambda: {"s"})
    monkeypatch.setattr(live, "_known_items", lambda: {"i"})
    now = datetime(2026, 1, 1, tzinfo=UTC)
    stamp = {"fetched_at": now.isoformat()}
    row = {"stageId": "s", "itemId": "i", "times": 100, "quantity": 50, "end": None}
    stage = {"stageId": "s", "apCost": 10, "existence": {"CN": {"exist": True}}}
    penguin = live._penguin_snapshot("CN")
    live._write_atomic(penguin, stamp, {"matrix": {"matrix": [row]}, "stages": [stage]})
    live._write_atomic(live.live_dir() / live.VALUES_SNAPSHOT, stamp, {"code": 200, "data": []})
    reader = Mock(wraps=live._decode_snapshot)
    monkeypatch.setattr(live, "_decode_snapshot", reader)
    stale = live.load(now=now + timedelta(days=8))
    assert stale.values is None and stale.values_at == now
    reader.assert_called_once_with(penguin)


def test_episode_index_and_drops_share_table(monkeypatch):
    reward = {"id": "item", "type": "MATERIAL", "dropType": "NORMAL"}
    row = {"stageId": "main_01-01", "zoneId": "z", "stageType": "MAIN", "code": "1-1",
           "difficulty": "NORMAL", "name": "起点", "stageDropInfo": {"displayDetailRewards": [reward]}}
    story = {**row, "stageId": "main_01-02", "code": "1-2", "name": "剧情", "isStoryOnly": True,
             "stageDropInfo": {}}
    read = Mock(return_value={"stages": {s["stageId"]: s for s in (row, story)}})
    monkeypatch.setattr(stages, "read_json", read)
    caches = stages._stage_table, stages._episode_zones, stages._by_zone, recipes._drops
    for cache in caches:
        cache.cache_clear()
    try:
        assert [ref.code for ref in stages.episode_stages(1)] == ["1-1"]
        assert stages.episode_titles(1) == {"1-1": "起点"}
        assert stages.episode_titles(1, story=True) == {"1-1": "起点", "1-2": "剧情"}
        assert recipes._drops() == {"item": ["main_01-01"]}
        read.assert_called_once()
    finally:
        for cache in caches:
            cache.cache_clear()
