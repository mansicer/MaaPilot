"""游戏数据表同步（见 docs/concepts/knowledge.md，决策 D20）：data/*.json 来自 Kengxxiao/ArknightsGameData，`data/manifest.json`
记录每张表的 sha256 / 来源 / 抓取时间；`plan()` 只挑出缺失或远端已变化的表。

纯逻辑函数（REQUIRED_TABLES / plan / manifest / sha256_file / missing_tables）不联网，测试只用它们；
联网只发生在 `fetch_remote_shas()` 与 `download()`，由 `sync()` 串起来。
远端"变化"用 GitHub contents API 的 git blob sha 判断（manifest 里的 `git_sha`）；`sha256` 记录本地文件内容，
供其他模块核对文件是否被手工改过。

统计数据（企鹅物流掉率、一图流物品价值，`live`，D121）在官方表之后一并刷新：`sync(server=...)` 传企鹅物流的服务器代码，
None 表示不碰统计数据。统计数据失败不抛异常，结果在 `live` 里。
"""
from __future__ import annotations

import hashlib
import json
import sys
import urllib.request
from datetime import datetime, UTC
from pathlib import Path

from maapilot import paths
from maapilot.knowledge import sources
from maapilot.knowledge._json import read_json
from maapilot.knowledge.sources import UpstreamFormat, need, need_keys

REQUIRED_TABLES: tuple[str, ...] = (
    "character_table", "item_table", "gamedata_const", "building_data",
    "stage_table", "zone_table", "uniequip_table", "activity_table",
)
OPTIONAL_TABLES: tuple[str, ...] = ("skill_table",)   # 同步时一起下，缺了不算环境问题（只用来显示技能名）
REPO = "Kengxxiao/ArknightsGameData"
EXCEL_DIR = "zh_CN/gamedata/excel"
RAW_BASE = f"https://raw.githubusercontent.com/{REPO}/master/{EXCEL_DIR}"
API_URL = f"https://api.github.com/repos/{REPO}/contents/{EXCEL_DIR}?ref=master"
BLOB_URL = f"https://api.github.com/repos/{REPO}/git/blobs/{{sha}}"
MANIFEST_NAME = "manifest.json"
LIVE_SOURCES = {"penguin": "企鹅物流", "values": "一图流"}   # live.sync() 结果里的来源键 → 显示名
LIVE_OK = ("ok", "skipped")                                  # 其余值是错误文字（skipped：这个服务器没有该来源）


# 每张表程序用到的字段：top 是最外层要有的 {键: 类型}；entries 是 (装条目的对象的键（"" = 最外层）, 每个条目要有的键,
# 只查键名以此开头的条目)。只查"有没有"，不查全部取值；对不上就不替换本地的表（见 check_table）。
SRC = "gamedata"
TABLE_SCHEMA: dict[str, dict] = {
    "character_table": {"entries": ("", ("name", "rarity", "profession", "phases", "skills", "allSkillLvlup"), "char_")},
    "item_table": {"entries": ("items", ("itemId", "name", "rarity", "itemType"), "")},
    "gamedata_const": {"top": {"characterExpMap": list, "characterUpgradeCostMap": list, "evolveGoldCost": list,
                               "maxLevel": list}},
    "building_data": {"top": {"workshopFormulas": dict, "manufactFormulas": dict},
                      "entries": ("workshopFormulas", ("itemId", "count", "goldCost", "costs", "requireRooms"), "")},
    "stage_table": {"entries": ("stages", ("stageId", "code", "zoneId", "stageType", "difficulty", "apCost"), "")},
    "zone_table": {"top": {"weeklyAdditionInfo": dict}, "entries": ("zones", ("zoneNameFirst", "zoneNameSecond"), "")},
    "uniequip_table": {"top": {"charEquip": dict, "missionList": dict},
                       "entries": ("equipDict", ("uniEquipId", "uniEquipName", "charId", "itemCost", "unlockEvolvePhase",
                                                 "unlockLevel", "missionList", "typeName1", "typeName2"), "")},
    "activity_table": {"top": {"zoneToActivity": dict}, "entries": ("basicInfo", ("name",), "")},
    "skill_table": {"entries": ("", ("skillId", "levels"), "")},
}


def check_table(file: str, obj) -> None:
    """一张表（下载下来、还没替换本地的）有没有程序用到的字段。对不上抛 UpstreamFormat（字段写成 表名.路径.键）。"""
    table = file.removesuffix(".json")
    schema = TABLE_SCHEMA.get(table)
    if schema is None:
        return
    if not isinstance(obj, dict):
        raise UpstreamFormat(SRC, table, "type")
    for k, typ in schema.get("top", {}).items():
        need(obj, k, typ, source=SRC, label=f"{table}.{k}")
    if "entries" in schema:
        where, keys, prefix = schema["entries"]
        rows = need(obj, where, dict, source=SRC, label=f"{table}.{where}") if where else obj
        picked = [(k, v) for k, v in rows.items() if k.startswith(prefix)]
        label = f"{table}.{where}" if where else table
        if not picked:
            raise UpstreamFormat(SRC, label, "没有条目")
        for _, v in picked:
            need_keys(v, keys, source=SRC, where=f"{label}[]")


def table_files() -> list[str]:
    return [f"{t}.json" for t in REQUIRED_TABLES + OPTIONAL_TABLES]


def source_url(file: str) -> str:
    return f"{RAW_BASE}/{file}"


# --- 纯逻辑 ---------------------------------------------------------------------

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def manifest_path() -> Path:
    return paths.DATA / MANIFEST_NAME


def read_manifest() -> dict:
    p = manifest_path()
    if not p.exists():
        return {}
    return read_json(p)


def write_manifest(manifest: dict) -> None:
    p = manifest_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def missing_tables() -> list[str]:
    """本地缺失（不存在或空文件）的表名。"""
    return [t for t in REQUIRED_TABLES if not (paths.DATA / f"{t}.json").exists()
            or (paths.DATA / f"{t}.json").stat().st_size == 0]


def plan(local_manifest: dict, remote_shas: dict[str, str]) -> list[str]:
    """需要下载的文件：manifest 里没有、或记录的 sha 与远端不同。manifest 条目用 `git_sha`（GitHub blob sha）
    比对，没有 `git_sha` 时退回 `sha256` 字段。"""
    out = []
    for file, remote in remote_shas.items():
        entry = local_manifest.get(file) or {}
        local = entry.get("git_sha") or entry.get("sha256")
        if local != remote:
            out.append(file)
    return out


# --- 联网 ---------------------------------------------------------------------------

def _get(url: str, timeout: int = 60) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "maapilot-datasync", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def fetch_remote_shas(files: list[str] | None = None) -> dict[str, str]:
    """GitHub contents API：excel 目录下每个文件的 git blob sha（只取我们需要的文件）。"""
    wanted = set(files or table_files())
    listing = json.loads(_get(API_URL))
    if not isinstance(listing, list):
        raise UpstreamFormat(SRC, "GitHub 目录列表", "type")
    for e in listing:
        need_keys(e, ("name", "sha"), source=SRC, where="GitHub 目录列表[]")
    return {e["name"]: e["sha"] for e in listing if e.get("name") in wanted}


def _get_blob(sha: str) -> bytes:
    """按 git blob sha 取文件内容（内容和 sha 一一对应，不会拿到旧的）。走 api.github.com，没登录每小时 60 次。"""
    req = urllib.request.Request(BLOB_URL.format(sha=sha),
                                 headers={"User-Agent": "maapilot-datasync", "Accept": "application/vnd.github.raw+json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        return r.read()


def fetch_verified(file: str, git_sha: str, *, get=None, get_blob=None) -> bytes:
    """下载一张表，内容的 git blob sha 要和目录列表里的 git_sha 一样。raw.githubusercontent.com 在上游刚更新的几分钟里
    可能还给旧内容：对不上时改按 sha 从 blob 接口取一次；还对不上（或取不到）→ checksum.Mismatch。"""
    from maapilot import checksum
    data = (get or _get)(source_url(file), timeout=300)
    if checksum.git_blob_sha(data) == git_sha:
        return data
    try:
        data = (get_blob or _get_blob)(git_sha)
    except OSError as e:
        raise checksum.Mismatch(f"{file} 和目录列表里的哈希对不上，按哈希重取也没成（{e}）") from None
    if checksum.git_blob_sha(data) != git_sha:
        raise checksum.Mismatch(f"{file} 和目录列表里的哈希对不上（应为 {git_sha}）")
    return data


def download(file: str, git_sha: str | None = None) -> Path:
    """下载一张表存到 data/。给了 git_sha（目录列表里的）就先核对内容，对不上抛 checksum.Mismatch、不动本地的表。"""
    dest = paths.DATA / file
    dest.parent.mkdir(parents=True, exist_ok=True)
    data = fetch_verified(file, git_sha) if git_sha else _get(source_url(file), timeout=300)
    check_table(file, json.loads(data))               # 不把半截/错误页、改了格式的表存下来
    tmp = dest.with_suffix(".json.part")
    tmp.write_bytes(data)
    tmp.replace(dest)
    return dest


def sync(check_only: bool = False, *, server: str | None = None, now: datetime | None = None) -> dict:
    """比对 manifest 与远端，下载缺失/变化的表并更新 manifest，需要时重建 data/recipes.json。
    返回 {"to_update", "updated", "missing", "checked", "not_on_remote", "unverified", "recipes_rebuilt"}（check_only 时没有
    最后两项）。`unverified`：下到的内容和 GitHub 目录列表里的哈希对不上的表，本地的没换，下次同步再试。
    官方表的网络失败直接抛异常，由调用方决定是否致命（日常的 sys:data 里非致命）。表的格式变了（缺程序用的字段）：
    不替换本地的表，记进 private/state/sources.json，抛 UpstreamFormat。

    `server`（企鹅物流的服务器代码，如 "CN"）不为 None 时结果另有 `live`：刷新时是 `live.sync()` 的结果
    （{penguin, values, fetched_at}，失败不抛），check_only 时是缓存年龄 {matrix_age_h, values_age_d}（没有缓存为 None）。"""
    try:
        result = _sync(check_only, server=server, now=now)
    except UpstreamFormat as e:
        sources.bad(SRC, e, effect="游戏数据表停在旧版本（新干员、新关卡可能认不出）")
        raise
    if not check_only:
        sources.ok(SRC)
    return result


def _sync(check_only: bool, *, server: str | None, now: datetime | None) -> dict:
    manifest = read_manifest()
    files = table_files()
    remote = fetch_remote_shas(files)
    missing = [f"{t}.json" for t in missing_tables()]
    to_update = sorted(set(plan(manifest, remote)) | set(missing))
    result = {"to_update": to_update, "updated": [], "missing": missing, "checked": len(remote),
              "not_on_remote": [f for f in files if f not in remote]}
    from maapilot import checksum
    if check_only:
        if server is not None:
            result["live"] = live_ages(server, now=now)
        return result
    result["unverified"] = []
    for file in to_update:
        if file not in remote:
            continue
        try:
            dest = download(file, remote[file])
        except checksum.Mismatch as e:                 # 不换本地的表、不记进 manifest：下次同步还会再下
            result["unverified"].append(file)
            print(f"数据表没有更新：{e}", file=sys.stderr, flush=True)
            continue
        manifest[file] = {"sha256": sha256_file(dest), "git_sha": remote[file],
                          "fetched_at": datetime.now(UTC).astimezone().isoformat(timespec="seconds"),
                          "source_url": source_url(file)}
        result["updated"].append(file)
    write_manifest(manifest)
    result["recipes_rebuilt"] = _rebuild_recipes_if_stale(result["updated"])
    if server is not None:
        from maapilot.knowledge import live
        result["live"] = live.sync(server, now=now)
    return result


def live_ages(server: str, *, now: datetime | None = None) -> dict:
    """统计数据缓存的年龄：{matrix_age_h: 掉率几小时前, values_age_d: 物品价值几天前}；没拉到过的为 None。
    只读 data/live/manifest.json，不联网。"""
    from maapilot.knowledge import live
    a = live.ages(server, now=now)
    matrix_s, values_s = a.get(live.matrix_file(server)), a.get(live.VALUES_FILE)
    return {"matrix_age_h": None if matrix_s is None else round(matrix_s / 3600, 1),
            "values_age_d": None if values_s is None else round(values_s / 86400, 1)}


def _rebuild_recipes_if_stale(updated: list[str]) -> bool:
    """data/recipes.json 由 building_data.json 生成：building_data 刚更新、或 recipes.json 还没有时重建。"""
    if not (paths.DATA / "building_data.json").exists():
        return False
    if "building_data.json" not in updated and (paths.DATA / "recipes.json").exists():
        return False
    from maapilot.knowledge import recipes
    recipes.write_recipes_json()
    return True
