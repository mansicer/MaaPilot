"""测试不碰真实的 private/：每个测试把 private/ 指到临时目录。"""
import pytest

from maapilot import paths
from tests import resources

resources.use()         # 收集测试之前：数据表、OCR 模型指到测试用的那一份（各测试文件在导入时就看有没有）


def pytest_configure(config):
    config.addinivalue_line("markers", "resource(what): 用到不入库的资源（OCR 模型、游戏数据表）")
    config.addinivalue_line("markers", "missing_resource(hint): 资源不在，MAAPILOT_TEST_STRICT=1 时算失败")


def pytest_report_header(config):
    return resources.describe()


def pytest_runtest_setup(item):
    m = item.get_closest_marker("missing_resource")
    if m:
        pytest.fail(m.args[0], pytrace=False)


@pytest.fixture(autouse=True)
def _tmp_private(tmp_path, monkeypatch):
    old = paths.PRIVATE
    paths.set_private(tmp_path / "private")
    monkeypatch.setenv("MAAPILOT_PRIVATE", str(tmp_path / "private"))
    monkeypatch.delenv("MAAPILOT_LOCK_TOKEN", raising=False)
    # 失败取证不碰真的模拟器和本机 MAA 的日志目录（要测的测试自己换掉）
    monkeypatch.setenv("MAAPILOT_MAA_LOG_DIR", str(tmp_path / "no-maa-log"))
    # 用户偏好搬家不读真的 ~/.claude（要测的测试自己指定）
    monkeypatch.setenv("MAAPILOT_CLAUDE_PROJECTS_DIR", str(tmp_path / "no-claude-projects"))
    # Codex 的用户配置不读写真的 ~/.codex；启动检查不把跑测试的会话当成用户的会话
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    # 不碰真的 Windows 任务计划程序：schtasks 指到不存在的程序（Windows 上当作设不了定时；要测的测试自己换掉）
    monkeypatch.setenv("MAAPILOT_SCHTASKS", str(tmp_path / "no-schtasks.exe"))
    # 反馈起草不读跑测试的这个会话的记录（CLAUDE_CODE_SESSION_ID、CODEX_THREAD_ID）
    for k in ("CODEX_THREAD_ID", "CLAUDE_CODE_SESSION_ID", "CLAUDECODE", "PYTHONUTF8"):  # PYTHONUTF8：cli.main 会设
        monkeypatch.delenv(k, raising=False)
    # 活动关卡不读本机 maa-cli 缓存里真的活动列表（要测的测试自己指定）
    monkeypatch.setenv("MAAPILOT_MAA_ACTIVITY_FILE", str(tmp_path / "no-maa-activity.json"))
    monkeypatch.setenv("MAAPILOT_MAA_TASKS_FILE", str(tmp_path / "no-maa-tasks.json"))
    from maapilot.cliutil import ENVIRONMENT, CliError
    from maapilot.tools import common

    def _no_device(ocr=False, readonly=False):
        raise CliError("screen_failed", "测试里没有模拟器", exit=ENVIRONMENT)
    monkeypatch.setattr(common, "connect", _no_device)
    # 本机正好有人在用 maa（用户的 agent 在打作业）时，拿锁的测试不该跟着失败（要测的测试自己换掉）
    from maapilot.crew import lock
    monkeypatch.setattr(lock, "external_maa_pids", lambda: [])
    # 不用本机项目 .tools/ 里真装好的 maa-cli、adb（要测的测试自己换掉）
    from maapilot import toolchain
    monkeypatch.setattr(toolchain, "tools_dir", lambda: tmp_path / "no-tools")
    # 不用本机 maa-cli 真装好的 MaaCore（要测的测试自己换掉）
    from maapilot.crew import maacore
    monkeypatch.setattr(maacore, "cli_core", lambda: None)
    # 不搬本机 maa-cli 的数据（要测的测试自己删掉这个变量）
    monkeypatch.setenv("MAA_DATA_DIR", str(tmp_path / "maa-data"))
    # 查新版本不联网、不跑本机的 maa（要测的测试自己换掉）
    from maapilot.knowledge import updates

    def _no_network(*a):
        raise OSError("测试不联网")
    monkeypatch.setattr(updates, "http_json", _no_network)
    monkeypatch.setattr(updates, "local_versions", lambda: {})
    yield tmp_path / "private"
    paths.set_private(old)
