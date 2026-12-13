"""现场练度：我们的命令在游戏里读到 / 做成的练度（private/state/live.json），补森空岛的滞后。

森空岛的练度会滞后（10-14：专精 04:58 练完，05:13 还是旧的，几小时后才更新；社区也有一天不更新的报告），
而我们刚做完培养时最要用练度（标完成、算还缺什么）。练度只会涨，所以 `overlay()` 按项取快照和现场读数里高的：
精英化与等级连起来比（精二 1 级 > 精一 80 级），技能等级、各技能专精、各类型模组各自取高。

只记可靠的读数：MAA 干员培养的 AlreadySatisfied / Completed、`op upgrade` 做完核对过的、`state op`。
模组未解锁只认一天，已解锁的等级过后仍是下界。快照追上来的条目在下次记录时清掉；记下一天后、更晚的快照还比它低的，
当成可能读错了：不再采用，`suspects()` 列出来（doctor --brief 告诉 agent）。
"""
from __future__ import annotations

from datetime import timedelta

from maapilot import paths
from maapilot.knowledge import gamedata
from maapilot.tools import common

SUSPECT_AFTER = timedelta(hours=24)
MODULE_FRESH_FOR = timedelta(hours=24)


def _path():
    return paths.STATE / "live.json"


def load() -> dict:
    return dict((common.read_json(_path()) or {}).get("operators") or {})


def _snap_mastery(owned: dict, k: int) -> int | None:
    sk = next((x for x in owned.get("skills") or [] if x.get("index") == k), None)
    return None if sk is None or sk.get("mastery") is None else int(sk["mastery"])


def module_unlocked(m: dict, elite: int | None) -> bool | None:
    """森空岛也列出未解锁的一级模组。没标 locked 且没装备的一级不能确定。"""
    if isinstance(m.get("locked"), bool):
        return not m["locked"]
    if elite is not None and elite < 2:
        return False
    if (m.get("level") or 0) >= 2 or m.get("equipped"):
        return True
    return None


def module_level(m: dict | None, elite: int | None) -> int | None:
    if not m:
        return None
    unlocked = module_unlocked(m, elite)
    if unlocked is False:
        return 0
    if unlocked and m.get("level") in (1, 2, 3):
        return m["level"]
    return None


def _module(owned: dict, kind: str) -> dict | None:
    """现场读数按类型，森空岛快照按 uniequip id。"""
    for m in owned.get("modules") or []:
        t = m.get("type") or gamedata.module_types().get(m.get("id"))
        if t == kind:
            return m
    return None


def _behind(owned: dict | None, live: dict, *, known_only: bool = False) -> list[str]:
    """快照比现场读数低的项。判断读数可疑时只比快照确实读到的项。"""
    owned = owned or {}
    out = []

    def lower(value, target):
        return not known_only if value is None else int(value) < target

    if live.get("elite") is not None:
        ce = owned.get("elite")
        level = live.get("level")
        if lower(ce, live["elite"]) or (ce == live["elite"] and level is not None and lower(owned.get("level"), level)):
            out.append("elite")
    if live.get("skill_level") is not None and lower(owned.get("skill_level"), live["skill_level"]):
        out.append("skill_level")
    for k, m in (live.get("mastery") or {}).items():
        if lower(_snap_mastery(owned, int(k)), m):
            out.append(f"mastery{k}")
    for kind, level in (live.get("modules") or {}).items():
        mod = _module(owned, kind)
        if level == 0 and mod and module_unlocked(mod, owned.get("elite")):
            continue  # 已确认持有，即使等级没读到也不能被旧的未解锁记录覆盖。
        if lower(module_level(mod, owned.get("elite")), level):
            out.append(f"module{kind}")
    return out


def _reading(entry: dict, part: str) -> dict:
    """旧记录只有整名干员的时间和来源。"""
    return entry.get("readings", {}).get(part, entry)


def _summary(entry: dict, parts: list[str]) -> dict:
    latest = max((_reading(entry, p) for p in parts), key=lambda r: r.get("at") or "")
    return {"at": latest.get("at"), "source": latest.get("source"), "parts": parts}


def _parts(owned: dict | None, live: dict, box_at: str | None) -> tuple[list[str], list[str]]:
    """返回（可补入的项，可疑项）。只对快照确实有读数的项判断冲突。"""
    parts = _behind(owned, live)
    snap_at = common.parse_iso(box_at)
    if not snap_at or not parts:
        return parts, []
    old = {p for p in parts if (at := common.parse_iso(_reading(live, p).get("at")))
           and snap_at - at > SUSPECT_AFTER}
    if not old:
        return parts, []
    if owned is None:  # 新清单里没有这名干员，不用过期记录补人。
        return [p for p in parts if p not in old], []
    suspect = [p for p in _behind(owned, live, known_only=True) if p in old]
    return [p for p in parts if p not in suspect], suspect


def record(name: str, *, source: str, elite: int | None = None, level: int | None = None,
           skill_level: int | None = None, mastery: dict[int, int] | None = None,
           modules: dict[str, int] | None = None) -> None:
    """记一条现场读数（下界）。和已有的按项取高；顺手清掉快照已经追上的条目。写不了不影响命令。"""
    try:
        from maapilot.tools.calc import raw_box_snapshot
        ops = load()
        e = dict(ops.get(name) or {})
        # 只给实际确认的下界续期。漏读或更低的读数不能证明旧的较高值仍然可信。
        confirmed = []
        if elite is not None and (elite, level or 0) >= (e.get("elite", -1), e.get("level") or 0):
            e["elite"], e["level"] = elite, level
            confirmed.append("elite")
        if skill_level is not None and skill_level >= (e.get("skill_level") or 0):
            e["skill_level"] = skill_level
            confirmed.append("skill_level")
        m = {str(k): v for k, v in (e.get("mastery") or {}).items()}
        for k, v in (mastery or {}).items():
            if v >= m.get(str(k), -1):
                m[str(k)] = v
                confirmed.append(f"mastery{k}")
        if m:
            e["mastery"] = m
        for kind, stage in (modules or {}).items():
            if kind in gamedata.MODULE_LABEL and type(stage) is int and 0 <= stage <= 3:
                levels = e.setdefault("modules", {})
                if stage >= levels.get(kind, 0):
                    levels[kind] = stage
                    confirmed.append(f"module{kind}")
        if confirmed:
            if "readings" not in e:
                previous = {"at": e.get("at"), "source": e.get("source")}
                e["readings"] = dict.fromkeys(_behind(None, ops.get(name, {})), previous)
            stamp = {"at": common.iso(), "source": source}
            e["readings"].update(dict.fromkeys(confirmed, stamp))
            e.update(stamp)
            ops[name] = e
        box, box_at = raw_box_snapshot()
        snap_at = common.parse_iso(box_at)
        for n in list(ops):
            at = common.parse_iso(ops[n].get("at"))
            if snap_at and at and snap_at >= at and not _behind(box.get(n), ops[n]):
                del ops[n]
        common.write_json(_path(), {"operators": ops})
    except Exception:                                   # noqa: BLE001 - 记录是附带的
        pass


def overlay(box: dict, box_at: str | None) -> dict:
    """快照 operators + 现场读数（按项取高）。用到了现场读数的干员带 `live: {at, source, parts}`。"""
    out = dict(box)
    now = common.now()
    for name, live in load().items():
        parts, _ = _parts(box.get(name), live, box_at)
        if not parts:
            continue
        o = dict(box.get(name) or {})
        if "elite" in parts:
            o["elite"], o["level"] = live["elite"], live.get("level")
        if "skill_level" in parts:
            o["skill_level"] = live["skill_level"]
        skills = [dict(s) for s in o.get("skills") or []]
        for k, m in (live.get("mastery") or {}).items():
            if f"mastery{k}" not in parts:
                continue
            sk = next((s for s in skills if s.get("index") == int(k)), None)
            if sk is None:
                skills.append({"index": int(k), "mastery": m})
            else:
                sk["mastery"] = m
        if skills:
            o["skills"] = sorted(skills, key=lambda s: s.get("index") or 0)
        for kind, level in (live.get("modules") or {}).items():
            part = f"module{kind}"
            if part not in parts:
                continue
            # MAA 清单没有模组，即使一直没刷新清单，旧记录也不能证明「还没解锁 / 升级」。
            at = common.parse_iso(_reading(live, part).get("at"))
            stale = at is None or now - at >= MODULE_FRESH_FOR
            if stale and level == 0:
                parts.remove(part)
                continue
            old = _module(o, kind)
            mod = {**(old or {}), "type": kind, "level": level, "locked": level == 0}
            if stale and level < 3:
                mod["lower_bound"] = True
            o["modules"] = [m for m in o.get("modules") or [] if m is not old] + [mod]
        if parts:
            o["live"] = _summary(live, parts)
            out[name] = o
    return out


def suspects() -> list[dict]:
    """记下一天后、更晚的快照还比它低的现场读数：[{name, at, source, parts}]。"""
    from maapilot.tools.calc import raw_box_snapshot
    box, box_at = raw_box_snapshot()
    out = []
    for name, live in load().items():
        _, parts = _parts(box.get(name), live, box_at)
        if parts:
            out.append({"name": name, **_summary(live, parts)})
    return out


# --- 从命令结果里取 ------------------------------------------------------------------------

def from_progress(name: str, plan: dict, rows: list[dict]) -> None:
    """op progress 的结果 → 记录。MaaCore 回的专精数：AlreadySatisfied 是现场读到的当前等级；
    Completed / PrerequisiteTraining 是这次开练的等级（还没练完），只说明至少到了前一级。"""
    kw: dict = {"mastery": {}}
    for r in rows:
        if r.get("result") != "Success":
            continue
        step, detail = r.get("step") or "", r.get("detail")
        if step.startswith("精英化") and plan.get("elite"):
            kw["elite"] = plan["elite"]
            if detail == "Completed":
                kw["level"] = 1
        elif step.startswith("技能升到") and plan.get("skill_level"):
            kw["skill_level"] = plan["skill_level"]
        elif "专" in step and r.get("skill_mastery"):
            for i, v in enumerate(r["skill_mastery"]):
                if v:
                    kw["mastery"][i + 1] = v if detail == "AlreadySatisfied" else v - 1
    kw["mastery"] = {k: v for k, v in kw["mastery"].items() if v > 0} or None
    if any(v is not None for v in kw.values()):
        record(name, source="op progress", **kw)
