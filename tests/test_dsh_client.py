"""plugins/dsh 的界面代码（lib/client.js）里的纯函数：用 Node 跑 plugins/dsh/test 下的单元测试。没装 Node 就跳过。"""
import shutil
import subprocess

import pytest

from maapilot import paths


def test_dsh_client_helpers():
    node = shutil.which("node")
    if node is None:
        pytest.skip("没装 Node")
    r = subprocess.run([node, "--test", "test/"], cwd=paths.ROOT / "plugins" / "dsh", capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
