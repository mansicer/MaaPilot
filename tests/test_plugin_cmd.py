import json
from types import SimpleNamespace

import pytest

from maapilot.cliutil import CliError
from maapilot.tools import plugin_cmd as pc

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
    home = tmp_path / "dsh"
    web = _profile(home, "web", ["@deepseek-ai/dsh-base", "@deepseek-ai/dsh-web-app"], USER_PATCH)
    _profile(home, "headless", ["@deepseek-ai/dsh-base", "@deepseek-ai/dsh-headless"])
    monkeypatch.setattr(pc.paths, "ROOT", root)
    monkeypatch.setattr(pc, "_check_dump", lambda name, home: None)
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
