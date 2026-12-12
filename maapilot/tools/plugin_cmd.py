"""`maapilot plugin install|remove|status dsh`：把 plugins/dsh（DSH 侧栏的「游戏画面」）装进 DSH 的配置（profile）。

每个配置文件夹（`$DSH_HOME/profiles/<名字>/`，默认 `~/.dsh`）里改三处：
- `package.json`：dependencies 加 `dsh-maapilot: link:<plugins/dsh>`，`dsh.profile.bundles` 加 `dsh-maapilot`；
- `node_modules/dsh-maapilot`：指向 plugins/dsh 的目录联接（Windows）/ 符号链接；
- `cordis.patch.yml`：一段 `id: maapilot`，写后端的启动命令（这个文件夹的 Python + `maapilot monitor`）。
路径都按跑这条命令的 MaaPilot 文件夹来定（换文件夹再跑一次就切过去），不写死。改之前每个文件备份一份；只动 MaaPilot 这几处。
不重启 DSH：装完、卸完告诉用户哪几个配置要重启。
"""
from __future__ import annotations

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


def status_one(folder: Path, root: Path) -> dict:
    plug = plugin_dir(root)
    pkg = _read_package(folder) or {}
    dep = (pkg.get("dependencies") or {}).get(PACKAGE)
    link = folder / "node_modules" / PACKAGE
    linked = os.path.realpath(link) if link.exists() or fs.is_link(link) else None
    patch_f = folder / "cordis.patch.yml"
    row = read_patch(patch_f.read_text(encoding="utf-8")) if patch_f.exists() else None
    launch = ((row or {}).get("config") or {}).get("launch") or {}
    problems = []
    if dep is None or PACKAGE not in _bundles(pkg):
        problems.append("package.json 里没有插件")
    elif not fs.same_path(dep.removeprefix("link:"), plug):
        problems.append(f"package.json 指向别的文件夹：{dep.removeprefix('link:')}")
    if linked is None:
        problems.append("node_modules 里没有插件")
    elif not fs.same_path(linked, plug):
        problems.append(f"node_modules 指向别的文件夹：{linked}")
    if not launch:
        problems.append("cordis.patch.yml 里没有后端的启动设置")
    elif not fs.same_path(launch.get("cwd") or "", root):
        problems.append(f"后端从别的文件夹启动：{launch.get('cwd')}")
    installed = dep is not None or linked is not None or row is not None
    return {"profile": folder.name, "ui": has_ui(folder), "installed": installed, "ok": installed and not problems,
            "problems": problems if installed else [], "cwd": launch.get("cwd")}


def _check_dump(name: str, home: Path) -> str | None:
    """`dsh --profile <名字> --dump-config` 里恰好一条带 launch 的 maapilot → None；不然说哪里不对。没装 dsh 命令 → 不查。"""
    import subprocess
    exe = shutil.which("dsh")
    if exe is None:
        return None
    env = dict(os.environ, DSH_HOME=str(home))
    try:
        r = subprocess.run([exe, "--profile", name, "--dump-config"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=60, env=env)
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"没法核对合并后的配置：{e}"
    if r.returncode != 0:                              # 桌面版的配置只让桌面版读（"managed exclusively by the Electron application"）
        return "这个配置只有 DSH 桌面版自己读得了，没有核对（打开桌面版看「游戏画面」标签在不在）"
    out = r.stdout
    import yaml
    try:
        doc = _yaml(out)
    except yaml.YAMLError:
        return "合并后的配置读不懂"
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
        return f"合并后的配置里有 {len(rows)} 条 maapilot、{len(with_launch)} 条带启动设置（应该各 1 条）"
    return None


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
        r["check"] = _check_dump(folder.name, home) if not args.no_check else None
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
    rows = [status_one(f, root) for f in profiles(home)]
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
            p.add_argument("--no-check", action="store_true", help="装完不跑 dsh --dump-config 核对")
            p.add_argument("--port", type=int, default=PORT, help=f"后端用的端口（默认 {PORT}）")
        p.set_defaults(func=func, command=f"plugin {name}")
