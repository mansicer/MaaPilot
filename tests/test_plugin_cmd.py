import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from maapilot.cliutil import CliError
from maapilot.tools import plugin_cmd as pc

REAL_PLUGIN = Path(__file__).resolve().parents[1] / "plugins" / "dsh"

USER_PATCH = """# Your patch layer
- id: hmr
  name: '@deepseek-ai/dsh-hmr'
  disabled: !!js "!ctx.get('profileContext')"
- id: ui-theme
  name: "@deepseek-ai/dsh-client-ui-theme"
  config:
    preference: system
# MaaPilot「游戏画面」：旧的手写说明
# 看板代码在 MaaPilot-oplist
- id: maapilot
  name: dsh-maapilot
  config:
    target: http://127.0.0.1:8790
    launch:
      command:
        [
          "C:/old/python.exe",
          "-c",
          "x"
        ]
      cwd: C:/old
# 用户自己的一段
- id: locale
  name: "@deepseek-ai/dsh-client-locale"
  config:
    preference: zh
"""


def _profile(home, name, bundles, patch=""):
    d = home / "profiles" / name
    d.mkdir(parents=True)
    (d / "package.json").write_text(json.dumps({"name": f"dsh-profile-{name}", "private": True, "dependencies": {},
                                                "dsh": {"profile": {"bundles": bundles}}}), encoding="utf-8")
    (d / "cordis.patch.yml").write_text(patch, encoding="utf-8")
    return d


@pytest.fixture
def env(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    (root / "plugins" / "dsh").mkdir(parents=True)
    for name in ("package.json", "cordis.patch.yml"):                    # the real bundle: its patch inserts the row ours overrides
        shutil.copy(REAL_PLUGIN / name, root / "plugins" / "dsh" / name)
    home = tmp_path / "dsh"
    web = _profile(home, "web", ["@deepseek-ai/dsh-base", "@deepseek-ai/dsh-web-app"], USER_PATCH)
    _profile(home, "headless", ["@deepseek-ai/dsh-base", "@deepseek-ai/dsh-headless"])
    monkeypatch.setattr(pc.paths, "ROOT", root)
    monkeypatch.setattr(pc, "_check_dump", lambda name, home: (False, None))   # like the desktop profile: no dump-config
    monkeypatch.setattr(pc, "dsh_install", lambda: None)
    return SimpleNamespace(root=root, home=home, web=web)


def _args(env, **kw):
    return SimpleNamespace(target="dsh", home=str(env.home), profile=None, no_check=False, port=8790, **kw)


def test_set_patch_replaces_only_our_block():
    out = pc.set_patch(USER_PATCH, "# MaaPilot new\n- id: maapilot\n  name: dsh-maapilot\n")
    assert "C:/old" not in out and "旧的手写说明" not in out
    assert "# 用户自己的一段\n- id: locale" in out and "- id: ui-theme" in out and "!!js" in out
    assert pc.set_patch(pc.set_patch(USER_PATCH, None), None) == pc.set_patch(USER_PATCH, None)
    assert "maapilot" not in pc.set_patch(USER_PATCH, None).replace("MaaPilot", "")


def test_install_status_remove_roundtrip(env):
    out = pc.cmd_install(_args(env))
    assert [p["profile"] for p in out["profiles"]] == ["web"]          # headless has no UI: skipped
    assert out["profiles"][0]["check"] is None and out["profiles"][0]["checked"] == "files"
    assert out["profiles"][0]["unread"] == ["@deepseek-ai/dsh-base", "@deepseek-ai/dsh-web-app"]   # no DSH install to read
    assert out["restart"] == ["web"]
    pkg = json.loads((env.web / "package.json").read_text(encoding="utf-8"))
    assert pkg["dependencies"]["dsh-maapilot"] == "link:" + str(env.root / "plugins" / "dsh").replace("\\", "/")
    assert pkg["dsh"]["profile"]["bundles"][-1] == "dsh-maapilot"
    assert pc.fs.is_link(env.web / "node_modules" / "dsh-maapilot")
    items = pc._yaml((env.web / "cordis.patch.yml").read_text(encoding="utf-8"))
    rows = [i for i in items if i["id"] == "maapilot"]
    assert len(rows) == 1 and rows[0]["config"]["launch"]["cwd"] == str(env.root).replace("\\", "/")
    assert rows[0]["config"]["launch"]["command"][-1].endswith("'--idle-exit', '600']))")
    assert [i["id"] for i in items] == ["hmr", "ui-theme", "maapilot", "locale"]   # rewritten in place
    assert list(env.web.glob("*.bak-*-maapilot"))                       # backups made

    st = {r["profile"]: r for r in pc.cmd_status(_args(env))["profiles"]}
    assert st["web"]["ok"] and not st["headless"]["installed"]

    again = pc.cmd_install(_args(env))
    assert again["restart"] == [] and again["profiles"][0]["changed"] == []

    gone = pc.cmd_remove(_args(env))
    assert gone["restart"] == ["web"]
    assert not (env.web / "node_modules" / "dsh-maapilot").exists()
    assert (env.root / "plugins" / "dsh").is_dir()                       # the plugin folder itself untouched
    text = (env.web / "cordis.patch.yml").read_text(encoding="utf-8")
    assert "id: maapilot" not in text and "id: locale" in text
    assert "dsh-maapilot" not in (env.web / "package.json").read_text(encoding="utf-8")


def test_status_flags_other_folder(env, tmp_path):
    pc.cmd_install(_args(env))
    other = tmp_path / "other"
    (other / "plugins" / "dsh").mkdir(parents=True)
    pc.paths.ROOT = other                                                # restored by the fixture's monkeypatch
    r = {x["profile"]: x for x in pc.cmd_status(_args(env))["profiles"]}["web"]
    assert not r["ok"] and any("别的文件夹" in p for p in r["problems"])


def test_unknown_profile(env):
    with pytest.raises(CliError) as e:
        pc.cmd_install(SimpleNamespace(target="dsh", home=str(env.home), profile=["nope"], no_check=False, port=8790))
    assert e.value.code == "bad_profile"


def test_doctor_brief_flags_a_broken_install(env, monkeypatch):
    from maapilot.tools import doctor
    monkeypatch.setenv("DSH_HOME", str(env.home))
    assert doctor.dsh_plugin_brief()[0]["profile"] == "web"           # the fixture's old hand-written row points elsewhere
    pc.cmd_remove(_args(env))
    assert doctor.dsh_plugin_brief() is None                          # not installed: nothing to say
    pc.cmd_install(_args(env))
    assert doctor.dsh_plugin_brief() is None                          # installed and fine
    (env.web / "node_modules" / "dsh-maapilot").unlink()             # e.g. a DSH upgrade reinstalled node_modules
    [bad] = doctor.dsh_plugin_brief()
    assert bad["profile"] == "web" and "node_modules 里没有插件" in bad["problems"]
    line = [x for x in doctor.brief_lines({"setup_done": True, "guard_stop": None, "goals": [], "goals_active": 0,
                                           "last_daily": None, "dsh_plugin": [bad]}) if "游戏画面" in x]
    assert line and "maapilot plugin install dsh" in line[0]


# --- the merge DSH does, without running DSH ----------------------------------------------------------------------

def test_compose_follows_dsh_patch_rules():
    base = [{"id": "a", "name": "pa", "config": {"x": 1, "y": 2}}]
    got = pc.compose(base, [
        ("L1", [{"insert": [{"id": "b", "name": "pb", "config": {"k": 1}},
                            {"id": "g", "name": "grp", "group": True, "config": [{"id": "c", "name": "pc"}]}]},
                {"id": "g", "insert": [{"id": "d", "name": "pd"}]},          # into a group
                {"id": "b", "insert": [{"id": "e"}]},                        # not a group: skipped
                {"id": "zz", "insert": [{"id": "f"}]}]),                     # no such group: skipped
        ("L2", [{"id": "a", "config": {"x": 9}},                             # config is replaced whole, not merged
                {"id": "b", "name": "other", "config": {"k": 2}},            # name mismatch: skipped
                {"id": "nope", "config": {}},                                # no such row: skipped
                {"config": {}},                                              # no id: skipped
                {"id": "b", "disabled": True}]),
    ])
    assert [r["id"] for r in pc._walk(got["data"])] == ["a", "b", "g", "c", "d"]
    assert got["entries"]["a"]["config"] == {"x": 9} and got["entries"]["a"]["name"] == "pa"
    assert got["entries"]["b"] == {"id": "b", "name": "pb", "config": {"k": 1}, "disabled": True}
    assert got["keys"] == {"a": {"config": "L2"}, "b": {"disabled": "L2"}}
    assert got["skipped"] == [("L1", "b", "insert_not_group"), ("L1", "zz", "insert_no_target"),
                              ("L2", "b", "name_mismatch"), ("L2", "nope", "not_found"), ("L2", None, "no_id")]
    assert base == [{"id": "a", "name": "pa", "config": {"x": 1, "y": 2}}]     # inputs untouched

    again = pc.compose([], [("L1", [{"insert": [{"id": "g", "group": True, "config": [{"id": "c"}]}, {"id": "m"}]}]),
                            ("L2", [{"id": "g", "config": [{"id": "n"}]},    # a group's config replaced: its rows go away
                                    {"id": "c", "config": {}},
                                    {"insert": [{"id": "m"}]}])])            # the same id inserted twice: two rows
    assert [r["id"] for r in pc._walk(again["data"])] == ["g", "n", "m", "m"]
    assert ("L2", "c", "not_found") in again["skipped"] and again["sources"]["m"] == ["L1", "L2"]


def _problems(env, install=None):
    return [text for _, text in pc.check_files(env.web, env.home, env.root, install)["problems"]]


def _edit(path, old, new):
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")


def test_check_files_accepts_a_good_install(env):
    pc.cmd_install(_args(env))
    found = pc.check_files(env.web, env.home, env.root)
    assert found["problems"] == []
    launch = found["row"]["config"]["launch"]
    assert found["row"]["config"]["target"] == "http://127.0.0.1:8790" and pc.fs.same_path(launch["cwd"], env.root)
    pc.cmd_install(SimpleNamespace(target="dsh", home=str(env.home), profile=None, no_check=False, port=8801))
    assert _problems(env) == []                                           # another port: target and command agree


def test_check_files_names_what_is_wrong(env):
    patch = env.web / "cordis.patch.yml"
    pc.cmd_install(_args(env))
    good = patch.read_text(encoding="utf-8")

    _edit(patch, "target: http://127.0.0.1:8790", "target: http://127.0.0.1:9999")
    assert any("对不上" in p for p in _problems(env))

    patch.write_text(good + "- insert:\n    - id: maapilot\n      name: dsh-maapilot\n", encoding="utf-8")
    probs = _problems(env)
    assert any("insert 下面" in p for p in probs) and any("有 2 条 maapilot" in p for p in probs)

    patch.write_text(good + "- id: maapilot\n  name: dsh-maapilot\n  config: {target: 'http://127.0.0.1:8790'}\n",
                     encoding="utf-8")                                    # a second row replaces the config: launch is gone
    probs = _problems(env)
    assert any("cordis.patch.yml 里有 2 条" in p for p in probs) and any("没有后端的启动设置" in p for p in probs)

    patch.write_text(good.replace("  name: dsh-maapilot", "  name: some-other-plugin"), encoding="utf-8")
    assert any("name" in p and "跳过" in p for p in _problems(env))

    patch.write_text(good.replace("  name: dsh-maapilot", "  name: dsh-maapilot\n  disabled: true"), encoding="utf-8")
    assert any("停用" in p for p in _problems(env))

    patch.write_text("id: maapilot\n", encoding="utf-8")                  # not a list
    assert any("读不懂" in p for p in _problems(env))

    patch.write_text(good, encoding="utf-8")
    (env.web / "cordis.yml").write_text("- id: maapilot\n  name: dsh-maapilot\n", encoding="utf-8")
    assert any("有 2 条 maapilot" in p and "cordis.yml" in p for p in _problems(env))
    (env.web / "cordis.yml").write_text("[]\n", encoding="utf-8")

    (env.home / "cordis.patch.yml").write_text("- id: maapilot\n  config: {target: 'http://127.0.0.1:1'}\n", encoding="utf-8")
    assert any("盖掉" in p and "DSH 文件夹" in p for p in _problems(env))
    (env.home / "cordis.patch.yml").unlink()
    assert _problems(env) == []


def test_check_files_reads_dsh_own_bundles_when_it_can(env, tmp_path):
    pc.cmd_install(_args(env))
    install = tmp_path / "npm" / "node_modules" / "@deepseek-ai" / "dsh"
    for name, rows in (("dsh-base", "- insert:\n    - id: core\n      name: core\n"),
                       ("dsh-web-app", "- insert:\n    - id: maapilot\n      name: squatter\n")):
        d = install / "node_modules" / "@deepseek-ai" / name
        d.mkdir(parents=True)
        (d / "package.json").write_text(json.dumps({"name": f"@deepseek-ai/{name}", "dsh": {"bundle": {"patch": ["./p.yml"]}}}),
                                        encoding="utf-8")
        (d / "p.yml").write_text(rows, encoding="utf-8")
    found = pc.check_files(env.web, env.home, env.root, install)
    assert found["unread"] == []
    assert any("有 2 条 maapilot" in text and "@deepseek-ai/dsh-web-app" in text for _, text in found["problems"])
    assert _problems(env) == []                                           # without the install those bundles are just unread


def test_status_reports_merge_problems_once(env):
    pc.cmd_install(_args(env))
    pkg_f = env.web / "package.json"
    pkg = json.loads(pkg_f.read_text(encoding="utf-8"))
    pkg["dsh"]["profile"]["bundles"].remove("dsh-maapilot")              # the bundle no longer loads: our row has no target
    pkg_f.write_text(json.dumps(pkg), encoding="utf-8")
    r = {x["profile"]: x for x in pc.cmd_status(_args(env))["profiles"]}["web"]
    assert r["problems"] == ["package.json 里没有插件"]
    assert any("读不到插件包" in p for p in _problems(env))


def test_install_check_uses_dump_config_when_it_runs(env, monkeypatch):
    monkeypatch.setattr(pc, "_check_dump", lambda name, home: (True, "dump 说不对"))
    out = pc.cmd_install(_args(env))["profiles"][0]
    assert out["checked"] == "dump+files" and out["check"] == "dump 说不对"
    _edit(env.web / "cordis.patch.yml", "target: http://127.0.0.1:8790", "target: http://127.0.0.1:9999")
    r = pc.check_install(env.web, env.home, env.root)
    assert "对不上" in r["check"] and "dump 说不对" not in r["check"]      # the file check already says what is wrong
    skipped = pc.cmd_install(SimpleNamespace(target="dsh", home=str(env.home), profile=None, no_check=True, port=8790))
    assert skipped["profiles"][0]["checked"] is None
