"""`maapilot plugin install|remove|status dsh`：把 plugins/dsh（DSH 侧栏的「游戏画面」）装进 DSH 的配置（profile）。

每个配置文件夹（`$DSH_HOME/profiles/<名字>/`，默认 `~/.dsh`）里改三处：
- `package.json`：dependencies 加 `dsh-maapilot: link:<plugins/dsh>`，`dsh.profile.bundles` 加 `dsh-maapilot`；
- `node_modules/dsh-maapilot`：指向 plugins/dsh 的目录联接（Windows）/ 符号链接；
- `cordis.patch.yml`：一段 `id: maapilot`，写后端的启动命令（这个文件夹的 Python + `maapilot monitor`）。
路径都按跑这条命令的 MaaPilot 文件夹来定（换文件夹再跑一次就切过去），不写死。改之前每个文件备份一份；只动 MaaPilot 这几处。
不重启 DSH：装完、卸完告诉用户哪几个配置要重启。

核对（`check_files`）不跑 DSH，照它合并配置的办法读文件算一遍：`cordis.yml`（空列表）上依次叠每个 bundle 包自己的补丁
（`package.json` 的 `dsh.bundle.patch`）、配置的 `cordis.patch.yml`、DSH 文件夹的 `cordis.patch.yml`；
补丁条目带 `insert` 的是加条目，不带的按 `id` 改已有的条目（找不到、`name` 对不上就整条跳过）。
规则来自 DSH 0.2.3-alpha.4 的 `cordis-plugin-include/src/patch.ts`、`dsh-app-boot/src/profile.ts`。
`dsh --dump-config` 跑得了的配置再用它对一遍；桌面版的配置它不给读，只按文件核对。
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

from maapilot import paths
from maapilot.cliutil import BAD_REQUEST, ENVIRONMENT, CliError
from maapilot.oscompat import fs

PACKAGE = "dsh-maapilot"
PATCH_ID = "maapilot"
WEB_BUNDLES = ("@deepseek-ai/dsh-web-app",)          # 有界面的配置才装（headless 没有侧栏）
MARK = "# MaaPilot「游戏画面」插件：由 maapilot plugin install dsh 写入，重装会整段改写；卸载用 maapilot plugin remove dsh。"
PORT = 8790                                          # maapilot monitor 的默认端口
BASE_FILE = "cordis.yml"                             # 配置的底（DSH 生成的是空列表）
PATCH_FILE = "cordis.patch.yml"                      # 用户自己的补丁层；DSH 文件夹下同名的那份叠在它后面
DSH_PACKAGE = "@deepseek-ai/dsh"                     # 命令行版 DSH 的包名：它自带的 bundle 包在它的 node_modules 里
HOME_LABEL = f"DSH 文件夹的 {PATCH_FILE}"


def dsh_home(arg: str | None = None) -> Path:
    return Path(arg or os.environ.get("DSH_HOME") or Path.home() / ".dsh").expanduser()


def plugin_dir(root: Path | None = None) -> Path:
    return (root or paths.ROOT) / "plugins" / "dsh"


def _posix(p: Path) -> str:
    return str(p).replace("\\", "/")


def _read_package(folder: Path) -> dict | None:
    try:
        d = json.loads((folder / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def _bundles(pkg: dict) -> list:
    b = ((pkg.get("dsh") or {}).get("profile") or {}).get("bundles")
    return b if isinstance(b, list) else []


def profiles(home: Path) -> list[Path]:
    root = home / "profiles"
    return sorted(p for p in root.iterdir() if p.is_dir() and (p / "package.json").is_file()) if root.is_dir() else []


def has_ui(folder: Path) -> bool:
    pkg = _read_package(folder)
    return bool(pkg) and any(b in _bundles(pkg) for b in WEB_BUNDLES)


def pick(home: Path, names: list[str] | None) -> list[Path]:
    """要动的配置：写了 --profile 就是这几个（要存在）；没写就是所有带界面的。"""
    all_ = profiles(home)
    if not all_:
        raise CliError("no_dsh", f"没找到 DSH 的配置：{home / 'profiles'}", hint="先打开一次 DSH，或用 --home 指定 DSH 的文件夹",
                       exit=ENVIRONMENT)
    if names:
        by = {p.name: p for p in all_}
        bad = [n for n in names if n not in by]
        if bad:
            raise CliError("bad_profile", f"没有这个 DSH 配置：{'、'.join(bad)}（有：{'、'.join(by)}）", exit=BAD_REQUEST)
        return [by[n] for n in names]
    return [p for p in all_ if has_ui(p)]


# --- cordis.patch.yml 里我们那一段 ----------------------------------------------------------------------------------

def launch_command(python: str | None = None, port: int = PORT) -> list[str]:
    """后端的启动命令：这个文件夹的 Python 直接调 maapilot（不靠 PATH、也不靠装进 venv 的是哪一份代码）。"""
    extra = "" if port == PORT else f", '--port', '{port}'"
    return [_posix(Path(python or sys.executable)), "-X", "utf8", "-c",
            f"import sys; from maapilot.cli import main; sys.exit(main(['monitor', '--idle-exit', '600'{extra}]))"]


def patch_block(root: Path | None = None, python: str | None = None, port: int = PORT) -> str:
    root = root or paths.ROOT
    r = _posix(root)
    return "\n".join([
        MARK,
        f"- id: {PATCH_ID}",
        f"  name: {PACKAGE}",
        "  config:",
        f"    target: http://127.0.0.1:{port}",
        "    launch:",
        f"      command: {json.dumps(launch_command(python, port), ensure_ascii=False)}",
        f"      cwd: {json.dumps(r)}",
        "      env:",
        f"        PYTHONPATH: {json.dumps(r)}",
    ]) + "\n"


def _span(lines: list[str]) -> tuple[int, int] | None:
    """我们那一段在哪几行：`- id: maapilot` 那一行，往上连着的注释（说 MaaPilot 的），往下到下一个顶层条目或注释为止。"""
    try:
        i = next(k for k, ln in enumerate(lines) if re.fullmatch(rf"-\s+id:\s*['\"]?{PATCH_ID}['\"]?\s*", ln.rstrip()))
    except StopIteration:
        return None
    start = i
    while start > 0 and lines[start - 1].startswith("#") and "MaaPilot" in lines[start - 1]:
        start -= 1
    end = i + 1
    while end < len(lines) and not (lines[end].startswith("-") or lines[end].startswith("#")):
        end += 1
    while end > i + 1 and not lines[end - 1].strip():
        end -= 1                                     # 段后的空行留给下一段
    return start, end


def set_patch(text: str, block: str | None) -> str:
    """把我们那一段换成 block（None：删掉）；没有就加在最后。"""
    lines = text.splitlines(keepends=True)
    span = _span([ln.rstrip("\r\n") for ln in lines])
    new = block.splitlines(keepends=True) if block else []
    if span is None:
        if not new:
            return text
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        return "".join(lines + new)
    a, b = span
    return "".join(lines[:a] + new + lines[b:])


def _yaml(text: str):
    """读 DSH 的 YAML：它有自己的标签（`!!js "..."` 之类），当普通的值读，不认就报错。"""
    import yaml

    class Loader(yaml.SafeLoader):
        pass

    def any_tag(loader, _suffix, node):
        if isinstance(node, yaml.ScalarNode):
            return loader.construct_scalar(node)
        if isinstance(node, yaml.SequenceNode):
            return loader.construct_sequence(node, deep=True)
        return loader.construct_mapping(node, deep=True)
    Loader.add_multi_constructor("!", any_tag)
    Loader.add_multi_constructor("tag:", any_tag)
    return yaml.load(text, Loader=Loader)  # noqa: S506 - SafeLoader 的子类，只多认了未知标签


def read_patch(text: str) -> dict | None:
    """我们那一段的内容（解析过的 YAML 条目）；没有 → None。"""
    import yaml
    try:
        items = _yaml(text) or []
    except yaml.YAMLError:
        return None
    for it in items if isinstance(items, list) else []:
        if isinstance(it, dict) and it.get("id") == PATCH_ID:
            return it
    return None


# --- 不跑 DSH，照它的办法把配置合并一遍 -----------------------------------------------------------------------------

def _rows(text: str, what: str) -> list[dict]:
    """一份 DSH 配置 / 补丁文件：顶层是条目的列表（空文件算空列表）。不是 → ValueError。"""
    import yaml
    try:
        doc = _yaml(text)
    except yaml.YAMLError as e:
        raise ValueError(f"{what} 读不懂（YAML 写错了）") from e
    if doc is None:
        return []
    if not isinstance(doc, list) or not all(isinstance(x, dict) for x in doc):
        raise ValueError(f"{what} 读不懂（顶层应该是条目的列表）")
    return doc


def _walk(rows):
    """列表里的每个条目，连同分组（`group` 且 `config` 是列表）里面的。"""
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict):
            yield r
            if r.get("group") and isinstance(r.get("config"), list):
                yield from _walk(r["config"])


def compose(base: list, layers: list[tuple[str, list[dict]]]) -> dict:
    """DSH 的 `applyPatches`：base 上按顺序叠 layers（[(这一层的名字, 补丁条目)]）。
    → {data: 合并后的条目, entries: {id: 生效的那一条}, sources: {id: [加过这个 id 的层]},
       keys: {id: {字段: 最后改它的层}}, skipped: [(层, id, 为什么)]}。"""
    data = copy.deepcopy(base)
    entries: dict = {}
    sources: dict[str, list[str]] = {}
    keys: dict[str, dict[str, str]] = {}
    skipped: list[tuple[str, str | None, str]] = []

    def mount(rows, label):
        for r in _walk(rows):
            if r.get("id"):
                entries[r["id"]] = r
                sources.setdefault(r["id"], []).append(label)
                keys.pop(r["id"], None)              # 之前的改动是冲着被它顶掉的那一条去的

    def unmount(rows):
        for r in _walk(rows):
            if r.get("id"):
                entries.pop(r["id"], None)
                sources.pop(r["id"], None)
                keys.pop(r["id"], None)

    mount(data, BASE_FILE)
    for label, patches in layers:
        for patch in patches:
            pid, insert, name = patch.get("id"), patch.get("insert"), patch.get("name")
            target = entries.get(pid) if pid else None
            if isinstance(insert, list):
                if pid and target is None:
                    skipped.append((label, pid, "insert_no_target"))
                    continue
                if target is not None and not target.get("group"):
                    skipped.append((label, pid, "insert_not_group"))
                    continue
                clone = copy.deepcopy(insert)
                if target is not None:
                    if not isinstance(target.get("config"), list):
                        target["config"] = []
                    target["config"].extend(clone)
                else:
                    data.extend(clone)
                mount(clone, label)
                continue
            if not pid:
                skipped.append((label, None, "no_id"))
                continue
            if target is None:
                skipped.append((label, pid, "not_found"))
                continue
            if name and name != target.get("name"):
                skipped.append((label, pid, "name_mismatch"))
                continue
            over = {k: v for k, v in patch.items() if k not in ("id", "insert", "name")}
            is_group = bool(target.get("group"))
            if "config" in over and is_group and isinstance(target.get("config"), list):
                unmount(target["config"])            # 分组的内容整个换掉，里面原来的条目就没了
            for k, v in over.items():
                target[k] = copy.deepcopy(v)         # 每个字段整个换，不往里合并
                keys.setdefault(pid, {})[k] = label
            if "config" in over and target.get("group") and isinstance(target.get("config"), list):
                mount(target["config"], label)
    return {"data": data, "entries": entries, "sources": sources, "keys": keys, "skipped": skipped}


def _package_dir(name: str, anchors: list[Path]) -> Path | None:
    """像 Node 那样找包：从每个起点往上，看 `node_modules/<name>/package.json`。"""
    for anchor in anchors:
        for d in (anchor, *anchor.parents):
            if (d / "node_modules" / name / "package.json").is_file():
                return d / "node_modules" / name
    return None


def dsh_install() -> Path | None:
    """命令行版 DSH 装在哪（PATH 上的 `dsh` 找过去）；没装 → None。DSH 自带的 bundle 包从这里读。"""
    exe = shutil.which("dsh")
    if exe is None:
        return None
    here = Path(exe).parent
    real = Path(os.path.realpath(exe))
    for d in (here / "node_modules" / DSH_PACKAGE, here.parent / "lib" / "node_modules" / DSH_PACKAGE, *real.parents):
        if (_read_package(d) or {}).get("name") == DSH_PACKAGE:
            return d
    return None


def _bundle_layer(name: str, anchors: list[Path]) -> list[dict] | None:
    """一个 bundle 包的补丁条目（它 package.json 的 `dsh.bundle.patch`：一个文件或几个文件）；找不到、读不了 → None。"""
    d = _package_dir(name, anchors)
    bundle = ((_read_package(d) or {}).get("dsh") or {}).get("bundle") if d else None
    files = bundle.get("patch") if isinstance(bundle, dict) else None
    files = [files] if isinstance(files, str) else files
    if not isinstance(files, list) or not all(isinstance(x, str) for x in files):
        return None
    rows: list[dict] = []
    try:
        for x in files:
            rows += _rows((d / x).read_text(encoding="utf-8-sig"), x)
    except (OSError, ValueError):
        return None
    return rows


def _launch_port(command) -> int:
    """启动命令让后端听哪个端口：命令里的 `--port N`，没写就是默认的。"""
    m = re.search(r"--port\W+(\d+)", " ".join(str(x) for x in command) if isinstance(command, list) else str(command or ""))
    return int(m.group(1)) if m else PORT


def _target_ok(target, port: int) -> bool:
    from urllib.parse import urlsplit
    try:
        u = urlsplit(str(target or ""))
        return u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost", "::1") and (u.port or 80) == port
    except ValueError:
        return False


def check_files(folder: Path, home: Path, root: Path, install: Path | None = None) -> dict:
    """不跑 DSH，读文件核对我们那一条生效没有 → {problems: [(哪一类, 说明)], unread: [没读到的 bundle 包], row: 合并后生效的那一条}。
    install：命令行版 DSH 的文件夹（读它自带的 bundle 包）；None 就只读配置自己 node_modules 里找得到的包。"""
    out: dict = {"problems": [], "unread": [], "row": None}
    bad = out["problems"]
    pkg = _read_package(folder) or {}
    try:
        base_f, patch_f, home_f = folder / BASE_FILE, folder / PATCH_FILE, home / PATCH_FILE
        base = _rows(base_f.read_text(encoding="utf-8-sig"), BASE_FILE) if base_f.exists() else []
        user = _rows(patch_f.read_text(encoding="utf-8-sig"), PATCH_FILE) if patch_f.exists() else []
        over = _rows(home_f.read_text(encoding="utf-8-sig"), HOME_LABEL) if home_f.exists() else []
    except (OSError, ValueError) as e:
        bad.append(("file", str(e)))
        return out
    anchors = [*([install] if install else []), folder]   # DSH 的顺序：先它自己装的，再配置文件夹
    layers: list[tuple[str, list[dict]]] = []
    for name in _bundles(pkg):
        rows = _bundle_layer(name, anchors) if isinstance(name, str) else None
        if rows is None:
            out["unread"].append(name)                # DSH 读不到的 bundle 也是跳过；DSH 自带的包我们可能只是找不到
        else:
            layers.append((name, rows))
    loaded = any(label == PACKAGE for label, _ in layers)
    layers += [(PATCH_FILE, user), (HOME_LABEL, over)]
    got = compose(base, layers)

    mine = [r for r in user if r.get("id") == PATCH_ID and not isinstance(r.get("insert"), list)]
    inserted = [r for p in user if isinstance(p.get("insert"), list) for r in _walk(p["insert"]) if r.get("id") == PATCH_ID]
    if not mine:
        bad.append(("launch", f"{PATCH_FILE} 里没有后端的启动设置"))
    elif len(mine) > 1:
        bad.append(("patch", f"{PATCH_FILE} 里有 {len(mine)} 条 {PATCH_ID}（应该只有 1 条）"))
    if inserted:
        bad.append(("patch", f"{PATCH_FILE} 的 insert 下面又加了一条 {PATCH_ID}（和插件自带的那条重复；启动设置要写成顶层的一条）"))
    if not loaded:
        bad.append(("bundle", f"DSH 读不到插件包 {PACKAGE}（package.json 的 bundles 或 node_modules 不对），{PATCH_FILE} 里的设置不会生效"))
    for label, pid, why in got["skipped"]:
        if pid != PATCH_ID or not loaded:
            continue
        if why == "name_mismatch":
            bad.append(("patch", f"{label} 里 {PATCH_ID} 那条的 name 和插件的（{(got['entries'].get(PATCH_ID) or {}).get('name')}）对不上，DSH 会跳过这一条"))
        else:
            bad.append(("patch", f"{label} 里 {PATCH_ID} 那条没生效（合并到这里时没有可改的 {PATCH_ID} 条目）"))

    rows = [r for r in _walk(got["data"]) if r.get("id") == PATCH_ID]
    row = out["row"] = got["entries"].get(PATCH_ID)
    if loaded and len(rows) != 1:
        where = "、".join(got["sources"].get(PATCH_ID) or []) or "被别的条目换掉了"
        bad.append(("merge", f"合并后的配置里有 {len(rows)} 条 {PATCH_ID}（应该只有 1 条；来自 {where}）"))
    if row is None:
        return out
    owner = got["keys"].get(PATCH_ID, {})
    if mine and owner.get("config") not in (None, PATCH_FILE):
        bad.append(("merge", f"启动设置被 {owner['config']} 里的 {PATCH_ID} 条目盖掉了"))
    if row.get("disabled") is True:
        bad.append(("merge", f"{PATCH_ID} 这一条被停用了（{owner.get('disabled') or '插件包'} 里写了 disabled）"))
    config = row.get("config") if isinstance(row.get("config"), dict) else {}
    launch = config.get("launch") if isinstance(config.get("launch"), dict) else {}
    if not launch:
        if mine:                                       # 没写的上面已经说过了
            bad.append(("launch", f"合并后的 {PATCH_ID} 条目里没有后端的启动设置"))
        return out
    if not fs.same_path(str(launch.get("cwd") or ""), root):
        bad.append(("launch", f"后端从别的文件夹启动：{launch.get('cwd')}"))
    port = _launch_port(launch.get("command"))
    if not _target_ok(config.get("target"), port):
        bad.append(("launch", f"目标地址（{config.get('target')}）和后端启动的端口（{port}）对不上"))
    return out


# --- 装、卸、看 -----------------------------------------------------------------------------------------------------

def _backup(f: Path, stamp: str) -> None:
    if f.exists() and not f.is_symlink():
        shutil.copy2(f, f.with_name(f"{f.name}.bak-{stamp}-maapilot"))


def _write(f: Path, text: str) -> None:
    f.write_text(text, encoding="utf-8", newline="\n")


def install_one(folder: Path, root: Path, stamp: str, python: str | None = None, port: int = PORT) -> dict:
    plug = plugin_dir(root)
    changed = []
    pkg_f = folder / "package.json"
    pkg = _read_package(folder)
    if pkg is None:
        raise CliError("bad_profile", f"{pkg_f} 读不了", exit=ENVIRONMENT)
    want = f"link:{_posix(plug)}"
    deps = pkg.setdefault("dependencies", {})
    prof = pkg.setdefault("dsh", {}).setdefault("profile", {})
    bundles = prof.setdefault("bundles", [])
    if deps.get(PACKAGE) != want or PACKAGE not in bundles:
        _backup(pkg_f, stamp)
        deps[PACKAGE] = want
        if PACKAGE not in bundles:
            bundles.append(PACKAGE)
        _write(pkg_f, json.dumps(pkg, ensure_ascii=False, indent=2) + "\n")
        changed.append("package.json")
    link = folder / "node_modules" / PACKAGE
    if not (fs.is_link(link) and fs.same_path(os.path.realpath(link), plug)):
        link.parent.mkdir(parents=True, exist_ok=True)
        how = fs.make_dir_link(link, plug)
        changed.append(f"node_modules（{how}）")
    patch_f = folder / "cordis.patch.yml"
    text = patch_f.read_text(encoding="utf-8") if patch_f.exists() else ""
    new = set_patch(text, patch_block(root, python, port))
    if new != text:
        _backup(patch_f, stamp)
        _write(patch_f, new)
        changed.append("cordis.patch.yml")
    return {"profile": folder.name, "changed": changed}


def remove_one(folder: Path, stamp: str) -> dict:
    changed = []
    pkg_f = folder / "package.json"
    pkg = _read_package(folder)
    if pkg is not None:
        deps = pkg.get("dependencies") or {}
        bundles = _bundles(pkg)
        if PACKAGE in deps or PACKAGE in bundles:
            _backup(pkg_f, stamp)
            deps.pop(PACKAGE, None)
            if PACKAGE in bundles:
                bundles.remove(PACKAGE)
            _write(pkg_f, json.dumps(pkg, ensure_ascii=False, indent=2) + "\n")
            changed.append("package.json")
    link = folder / "node_modules" / PACKAGE
    if fs.is_link(link):
        link.unlink()                               # 只拆链接，不碰它指向的文件夹
        changed.append("node_modules")
    patch_f = folder / "cordis.patch.yml"
    if patch_f.exists():
        text = patch_f.read_text(encoding="utf-8")
        new = set_patch(text, None)
        if new != text:
            _backup(patch_f, stamp)
            _write(patch_f, new)
            changed.append("cordis.patch.yml")
    return {"profile": folder.name, "changed": changed}


def status_one(folder: Path, root: Path, home: Path | None = None, install: Path | None = None) -> dict:
    """一个配置装了没有、对不对。只读文件；install（命令行版 DSH 的文件夹）给了才去读 DSH 自带的 bundle 包（慢一点）。"""
    plug = plugin_dir(root)
    home = home or folder.parent.parent
    pkg = _read_package(folder) or {}
    dep = (pkg.get("dependencies") or {}).get(PACKAGE)
    link = folder / "node_modules" / PACKAGE
    linked = os.path.realpath(link) if link.exists() or fs.is_link(link) else None
    patch_f = folder / PATCH_FILE
    row = read_patch(patch_f.read_text(encoding="utf-8-sig")) if patch_f.exists() else None
    installed = dep is not None or linked is not None or row is not None
    if not installed:
        return {"profile": folder.name, "ui": has_ui(folder), "installed": False, "ok": False, "problems": [],
                "cwd": None, "unread": []}
    found = check_files(folder, home, root, install)
    config = (found["row"] or row or {}).get("config")
    launch = (config.get("launch") if isinstance(config, dict) else None) or {}
    problems = []
    if dep is None or PACKAGE not in _bundles(pkg):
        problems.append("package.json 里没有插件")
    elif not fs.same_path(dep.removeprefix("link:"), plug):
        problems.append(f"package.json 指向别的文件夹：{dep.removeprefix('link:')}")
    if linked is None:
        problems.append("node_modules 里没有插件")
    elif not fs.same_path(linked, plug):
        problems.append(f"node_modules 指向别的文件夹：{linked}")
    broken = bool(problems)                            # 包没接上的，上面已经说了，不再说一遍「读不到插件包」
    problems += [text for kind, text in found["problems"] if not (broken and kind == "bundle")]
    return {"profile": folder.name, "ui": has_ui(folder), "installed": True, "ok": not problems, "problems": problems,
            "cwd": launch.get("cwd") if isinstance(launch, dict) else None, "unread": found["unread"]}


def _check_dump(name: str, home: Path) -> tuple[bool, str | None]:
    """`dsh --profile <名字> --dump-config` 里恰好一条带 launch 的 maapilot → (True, None)；不对 → (True, 哪里不对)。
    跑不了（没装 dsh 命令、桌面版的配置它不给读、超时）→ (False, None)，由文件核对顶上。"""
    import subprocess
    exe = shutil.which("dsh")
    if exe is None:
        return False, None
    env = dict(os.environ, DSH_HOME=str(home))
    try:
        r = subprocess.run([exe, "--profile", name, "--dump-config"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=60, env=env)
    except (OSError, subprocess.TimeoutExpired):
        return False, None
    if r.returncode != 0:                              # 桌面版的配置只让桌面版读（"managed exclusively by the Electron application"）
        return False, None
    out = r.stdout
    import yaml
    try:
        doc = _yaml(out)
    except yaml.YAMLError:
        return True, "dsh --dump-config 给的合并后的配置读不懂"
    rows = []

    def walk(x):
        if isinstance(x, dict):
            if x.get("id") == PATCH_ID:
                rows.append(x)
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(doc)
    with_launch = [r for r in rows if ((r.get("config") or {}).get("launch"))]
    if len(rows) != 1 or len(with_launch) != 1:
        return True, f"dsh --dump-config 合并出来有 {len(rows)} 条 maapilot、{len(with_launch)} 条带启动设置（应该各 1 条）"
    return True, None


def check_install(folder: Path, home: Path, root: Path) -> dict:
    """装完核对：按文件算一遍（桌面版的配置也行），`dsh --dump-config` 跑得了的再用它对一遍。
    → {check: 哪里不对 | None, checked: "dump+files" | "files", unread: [没读到的 bundle 包]}。"""
    found = check_files(folder, home, root, dsh_install())
    texts = [text for _, text in found["problems"]]
    ran, dump = _check_dump(folder.name, home)
    if dump and not texts:                              # 文件核对已经说出哪里不对的，不再加一句笼统的
        texts.append(dump)
    return {"check": "；".join(texts) or None, "checked": "dump+files" if ran else "files", "unread": found["unread"]}


def _require_dsh(target: str) -> None:
    if target != "dsh":
        raise CliError("bad_arguments", f"现在只有 dsh 的插件：{target}", exit=BAD_REQUEST)


def cmd_install(args) -> dict:
    _require_dsh(args.target)
    home, root = dsh_home(args.home), paths.ROOT
    if not plugin_dir(root).is_dir():
        raise CliError("no_plugin", f"这个文件夹里没有插件：{plugin_dir(root)}", exit=ENVIRONMENT)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    done = []
    for folder in pick(home, args.profile):
        r = install_one(folder, root, stamp, port=args.port)
        r.update({"check": None, "checked": None, "unread": []} if args.no_check else check_install(folder, home, root))
        done.append(r)
    restart = [r["profile"] for r in done if r["changed"]]
    lines = [f"{r['profile']}：{'改了 ' + '、'.join(r['changed']) if r['changed'] else '已经装好，没有要改的'}"
             + (f"；{r['check']}" if r["check"] else "") for r in done]
    if restart:
        lines.append(f"要重启 DSH 才生效：{'、'.join(restart)}")
    return {"profiles": done, "restart": restart, "root": _posix(root), "lines": lines}


def cmd_remove(args) -> dict:
    _require_dsh(args.target)
    home = dsh_home(args.home)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    names = args.profile or [p.name for p in profiles(home)]
    done = [remove_one(f, stamp) for f in pick(home, names)]
    restart = [r["profile"] for r in done if r["changed"]]
    lines = [f"{r['profile']}：{'删了 ' + '、'.join(r['changed']) if r['changed'] else '没装'}" for r in done]
    if restart:
        lines.append(f"要重启 DSH 才生效：{'、'.join(restart)}")
    return {"profiles": done, "restart": restart, "lines": lines}


def cmd_status(args) -> dict:
    _require_dsh(args.target)
    home, root = dsh_home(args.home), paths.ROOT
    install = dsh_install()
    rows = [status_one(f, root, home, install) for f in profiles(home)]
    lines = []
    for r in rows:
        if not r["installed"]:
            lines.append(f"{r['profile']}：没装" + ("" if r["ui"] else "（没有界面，不用装）"))
        else:
            lines.append(f"{r['profile']}：" + ("装好了" if r["ok"] else "；".join(r["problems"])))
    return {"home": _posix(home), "root": _posix(root), "profiles": rows, "lines": lines}


def register(sub) -> None:
    g = sub.add_parser("plugin", help="把 MaaPilot 的插件装进 harness（现在只有 DSH 侧栏的「游戏画面」）")
    gs = g.add_subparsers(dest="sub", metavar="<子命令>")
    for name, func, text in (("install", cmd_install, "装进 DSH 的配置（默认所有带界面的配置；装过的按这个文件夹改正）"),
                             ("remove", cmd_remove, "从 DSH 的配置里删掉（默认所有配置）"),
                             ("status", cmd_status, "每个 DSH 配置装了没有、路径对不对")):
        p = gs.add_parser(name, help=text)
        p.add_argument("target", choices=["dsh"], help="哪个 harness 的插件")
        p.add_argument("--home", help="DSH 的文件夹（默认 $DSH_HOME 或 ~/.dsh）")
        if name != "status":
            p.add_argument("--profile", action="append", help="只动这个配置（可写多次）")
        if name == "install":
            p.add_argument("--no-check", action="store_true", help="装完不核对合并后的配置")
            p.add_argument("--port", type=int, default=PORT, help=f"后端用的端口（默认 {PORT}）")
        p.set_defaults(func=func, command=f"plugin {name}")
