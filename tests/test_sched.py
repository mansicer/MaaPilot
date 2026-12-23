"""Windows 旧版任务的目录查询：仅注入 runner，不调用系统任务计划程序。"""
from unittest.mock import Mock, call

import pytest

from maapilot.cliutil import CliError
from maapilot.oscompat import sched

MISSING = b"ERROR: The system cannot find the file specified.\r\n"
NAME = sched.FOLDER + "daily-test"
ROW = f'"{NAME}","N/A","Ready"\r\n'.encode()
XML = b"<Task/>"


@pytest.fixture
def backend(monkeypatch):
    monkeypatch.delenv(sched.SCHTASKS_ENV, raising=False)
    return sched.SchTasksBackend(Mock())


@pytest.mark.parametrize(("error", "codepage"), [
    (MISSING, "cp437"),
    ("错误: 系统找不到指定的文件。\r\r\n".encode("gbk"), "cp936"),
])
def test_absent_folder_skips_full_query(backend, error, codepage, monkeypatch):
    monkeypatch.setattr(sched, "_oem_encoding", lambda: codepage)
    backend.run.return_value = (1, b"", error)
    assert backend.read() == []
    backend.run.assert_called_once_with([backend.program(), "/Query", "/TN", sched.FOLDER, "/FO", "CSV", "/NH"], None, backend.TIMEOUT)


def test_folder_query_reads_each_task_once(backend):
    backend.run.side_effect = [(0, ROW + ROW, b""), (0, XML, b"")]
    assert [e.ident for e in backend.read()] == [NAME]
    assert backend.run.call_args_list[1] == call([backend.program(), "/Query", "/TN", NAME, "/XML"], None, backend.TIMEOUT)


@pytest.mark.parametrize("result", [
    (1, b"", b"unsupported"), (1, ROW, MISSING), (1, b"", MISSING + b"Access denied"),
    (0, b"", b""), (0, ROW + b'"invalid', b""), (0, ROW + b"relative,N/A,Ready", b""),
    (0, ROW, b"warning"),
])
def test_unconfirmed_folder_result_falls_back(backend, result):
    backend.run.side_effect = [result, (0, ROW, b""), (0, XML, b"")]
    assert [e.ident for e in backend.read()] == [NAME]
    assert backend.run.call_args_list[1] == call([backend.program(), "/Query", "/FO", "CSV", "/NH"], None, backend.TIMEOUT)


def test_permission_failure_is_not_an_empty_folder(backend):
    backend.run.return_value = (1, b"", b"ERROR: Access is denied.")
    with pytest.raises(CliError, match="Access is denied"):
        backend.read()
    assert backend.run.call_count == 2
