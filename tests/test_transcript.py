"""反馈用的会话记录：程序找到 harness 的会话文件、整理成文字；偏好、目标的内容不带，思考过程和 harness 塞的提醒不带。
会话文件都是手写的假数据（形状照 Claude Code、Codex 的会话文件）。"""
from __future__ import annotations

import json

import pytest

from maapilot import cli, paths
from maapilot.flows import reset
from maapilot.tools import feedback, scrub, transcript

SID = "11111111-2222-3333-4444-555555555555"
TID = "019a0000-aaaa-bbbb-cccc-dddddddddddd"


def run(capsys, *argv):
    code = cli.main(list(argv))
    return code, json.loads(capsys.readouterr().out)


def jsonl(rows) -> str:
    return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)


def claude_rows():
    ts = "2026-12-10T15:10:00.000Z"
    return [
        {"type": "user", "message": {"role": "user", "content": "<system-reminder>注入的提醒</system-reminder>日常跑到一半停了"},
         "origin": {"kind": "human"}, "timestamp": ts},
        {"type": "user", "isMeta": True, "message": {"role": "user", "content": "技能全文：SKILL 内容"}, "timestamp": ts},
        {"type": "attachment", "attachment": {"type": "hook_additional_context", "content": ["启动检查的输出"]}},
        {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "thinking", "thinking": "秘密的思考"}]}},
        {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "我先看看偏好。"}]},
         "timestamp": ts},
        {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": "t1", "name": "Read",
             "input": {"file_path": "/home/bob/MaaPilot/private/memory/sanity.md"}}]}},
        {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "偏好原文：理智液可以用"}]}},
        {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": "t2", "name": "Edit",
             "input": {"file_path": "private/goals.md", "old_string": "目标甲", "new_string": "目标乙"}}]}},
        {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t2", "content": "目标乙 已写入"}]}},
        {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": "t3", "name": "Bash", "input": {"command": "maapilot daily status"}}]}},
        {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t3", "is_error": True,
             "content": [{"type": "text", "text": "开头" + "x" * 10_000 + "结尾\n<system-reminder>别的提醒</system-reminder>"}]}]}},
        {"type": "user", "message": {"role": "user", "content": "<task-notification>后台任务结束</task-notification>"},
         "origin": {"kind": "task-notification"}},
        {"type": "attachment", "attachment": {"type": "queued_command", "commandMode": "prompt", "prompt": "还有基建也没换班",
                                              "origin": {"kind": "human"}}},
        {"type": "assistant", "isSidechain": True, "message": {"role": "assistant", "content": [{"type": "text", "text": "子 agent 的话"}]}},
        {"type": "user", "isCompactSummary": True, "message": {"role": "user", "content": "This session is being continued from a previous conversation. 摘要"}},
        "坏行{",
    ]


def write_claude(tmp_path, monkeypatch, rows=None):
    projects = tmp_path / "claude-projects"
    monkeypatch.setenv(reset.PROJECTS_ENV, str(projects))
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SID)
    d = projects / reset.project_slug(paths.ROOT)
    d.mkdir(parents=True)
    f = d / f"{SID}.jsonl"
    text = "".join((r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)) + "\n" for r in rows or claude_rows())
    f.write_text(text, encoding="utf-8")
    return f


def codex_rows():
    ts = "2026-12-10T15:10:00.000Z"
    return [
        {"timestamp": ts, "type": "session_meta", "payload": {"id": TID, "cwd": "/home/bob/MaaPilot"}},
        {"timestamp": ts, "type": "response_item", "payload": {"type": "message", "role": "developer", "content": [
            {"type": "input_text", "text": "<permissions instructions>系统提示</permissions instructions>"}]}},
        {"timestamp": ts, "type": "response_item", "payload": {"type": "message", "role": "user", "content": [
            {"type": "input_text", "text": "# AGENTS.md instructions for /home/bob/MaaPilot\n\n<INSTRUCTIONS>\n总说明\n</INSTRUCTIONS>"},
            {"type": "input_text", "text": "<environment_context>\n  <cwd>/home/bob</cwd>\n</environment_context>"}]}},
        {"timestamp": ts, "type": "response_item", "payload": {"type": "message", "role": "user", "content": [
            {"type": "input_text", "text": "帮我看看目标进度"}]}},
        {"timestamp": ts, "type": "response_item", "payload": {"type": "reasoning", "summary": [
            {"type": "summary_text", "text": "推理摘要"}], "encrypted_content": "zzz"}},
        {"timestamp": ts, "type": "response_item", "payload": {
            "type": "function_call", "name": "exec_command", "call_id": "c1",
            "arguments": json.dumps({"cmd": "cat private/goals.md", "workdir": "/home/bob/MaaPilot"})}},
        {"timestamp": ts, "type": "response_item", "payload": {
            "type": "function_call_output", "call_id": "c1", "output": "## 遥 精2\n同意：是"}},
        {"timestamp": ts, "type": "response_item", "payload": {
            "type": "function_call", "name": "exec_command", "call_id": "c2", "arguments": json.dumps({"cmd": "maapilot doctor"})}},
        {"timestamp": ts, "type": "response_item", "payload": {
            "type": "function_call_output", "call_id": "c2", "output": [{"type": "input_text", "text": "退出码 5 no_adb"}]}},
        {"timestamp": ts, "type": "response_item", "payload": {
            "type": "custom_tool_call", "name": "apply_patch", "call_id": "c3",
            "input": "*** Begin Patch\n*** Update File: private/memory/report.md\n+汇报写简短\n*** End Patch"}},
        {"timestamp": ts, "type": "response_item", "payload": {
            "type": "custom_tool_call_output", "call_id": "c3", "output": "Success. Updated private/memory/report.md"}},
        {"timestamp": ts, "type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [
            {"type": "output_text", "text": "模拟器连不上，要先开模拟器。"}]}},
        {"timestamp": ts, "type": "event_msg", "payload": {"type": "token_count"}},
    ]


def write_codex(tmp_path, monkeypatch, rows=None):
    home = tmp_path / "codex-home"
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setenv("CODEX_THREAD_ID", TID)
    d = home / "sessions" / "2026" / "12" / "10"
    d.mkdir(parents=True)
    f = d / f"rollout-2026-12-10T23-10-00-{TID}.jsonl"
    f.write_text(jsonl(rows or codex_rows()), encoding="utf-8")
    return f


# --- 整理 ------------------------------------------------------------------------------------

def test_claude_transcript_keeps_conversation_and_drops_injected(tmp_path, monkeypatch):
    write_claude(tmp_path, monkeypatch)
    t = transcript.load("Claude Code")
    assert t is not None and t.source == "claude-code"
    text = t.text
    assert "日常跑到一半停了" in text and "我先看看偏好。" in text and "还有基建也没换班" in text
    assert "—— 调用 Bash ——" in text and "maapilot daily status" in text and "—— 输出（出错） ——" in text
    for gone in ("注入的提醒", "别的提醒", "SKILL 内容", "启动检查的输出", "秘密的思考", "后台任务结束", "子 agent 的话", "摘要"):
        assert gone not in text, gone
    # 读写偏好、目标：输出和写进去的内容都不带
    assert "偏好原文" not in text and "（读了 private/memory/sanity.md，内容未附）" in text
    assert "目标甲" not in text and "目标乙" not in text and "（读了 private/goals.md，内容未附）" in text
    assert t.filtered == 2 and t.tool_calls == 3 and t.messages == 3
    # 长输出留头尾
    assert "开头" in text and "结尾" in text and "中间省略" in text and t.trimmed == 1
    assert "x" * 5000 not in text


def test_codex_transcript(tmp_path, monkeypatch):
    write_codex(tmp_path, monkeypatch)
    t = transcript.load("Codex 桌面版")
    assert t is not None and t.source == "codex"
    text = t.text
    assert "帮我看看目标进度" in text and "模拟器连不上" in text and "退出码 5 no_adb" in text
    assert "—— 调用 exec_command ——" in text and "maapilot doctor" in text
    for gone in ("系统提示", "总说明", "environment_context", "推理摘要", "遥 精2", "汇报写简短"):
        assert gone not in text, gone
    assert "（读了 private/goals.md，内容未附）" in text and "（读了 private/memory/report.md，内容未附）" in text
    assert t.filtered == 2 and t.messages == 2


def test_goals_and_memory_seen_without_their_file_name(tmp_path, monkeypatch):
    """输出的是偏好、目标内容、参数里却没写文件名的调用：maapilot goals / memory、搜索结果、启动检查里偏好的目录。"""
    def call(i, name, args, out):
        return [{"type": "assistant", "message": {"role": "assistant", "content": [
                    {"type": "tool_use", "id": f"g{i}", "name": name, "input": args}]}},
                {"type": "user", "message": {"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": f"g{i}", "content": out}]}}]
    rows = [{"type": "user", "message": {"role": "user", "content": "看看"}, "origin": {"kind": "human"}},
            *call(1, "Bash", {"command": ".venv/bin/maapilot goals list"}, '{"goals": [{"said": "目标原话甲"}]}'),
            *call(2, "Bash", {"command": "maapilot memory import"}, '{"index": ["偏好目录乙"]}'),
            *call(3, "Grep", {"pattern": "理智", "path": "."}, "private/memory/sanity.md:2:偏好原文丙\ndocs/a.md:3:理智"),
            *call(4, "Bash", {"command": "cat private/goals-done.md"}, "做完的目标丁"),
            *call(5, "Bash", {"command": "maapilot doctor --brief"},
                  '{"memory": {"dir": "private/memory", "index": ["- [汇报](report.md) — 偏好目录戊"], "importable": null},'
                  ' "next": null}'),
            *call(6, "Bash", {"command": "maapilot doctor"}, "adb 连不上")]
    write_claude(tmp_path, monkeypatch, rows)
    t = transcript.load("Claude Code")
    assert t is not None
    for gone in ("目标原话甲", "偏好目录乙", "偏好原文丙", "做完的目标丁", "偏好目录戊"):
        assert gone not in t.text, gone
    assert "（读了 private/goals.md，内容未附）" in t.text and "（读了 private/memory/sanity.md，内容未附）" in t.text
    assert '"next": null' in t.text and "adb 连不上" in t.text      # 启动检查别的部分、别的命令照常带
    assert t.filtered == 4


def test_account_dumps_slashes_and_option_args(tmp_path, monkeypatch):
    """干员、仓库的整份数据不带；占位句里的路径只有一个斜杠；受保护调用里不带内容的选项照常显示。"""
    def call(i, name, args, out):
        return [{"type": "assistant", "message": {"role": "assistant", "content": [
                    {"type": "tool_use", "id": f"a{i}", "name": name, "input": args}]}},
                {"type": "user", "message": {"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": f"a{i}", "content": out}]}}]
    rows = [{"type": "user", "message": {"role": "user", "content": "看看"}, "origin": {"kind": "human"}},
            *call(1, "Read", {"file_path": "C:\\\\proj\\\\private\\\\state\\\\box.json"}, '{"干员甲": {"elite": 2}}'),
            *call(2, "Bash", {"command": "maapilot state depot"}, '{"龙门币": 1234567}'),
            *call(3, "Grep", {"pattern": "server", "path": "private\\\\config.yaml", "output_mode": "content",
                              "-i": True, "head_limit": 5}, "server: Official"),
            *call(4, "Bash", {"command": "maapilot state op 遥"}, "遥 精2 60级")]
    write_claude(tmp_path, monkeypatch, rows)
    t = transcript.load("Claude Code")
    assert t is not None
    for gone in ("干员甲", "1234567", "server: Official"):
        assert gone not in t.text, gone
    assert "（读了 private/state/box.json，内容未附）" in t.text and "（读了 private/state/depot.json，内容未附）" in t.text
    assert "（读了 private/config.yaml，内容未附）" in t.text and "private//" not in t.text
    assert '"output_mode": "content"' in t.text and '"-i": true' in t.text and '"head_limit": 5' in t.text
    assert "遥 精2 60级" in t.text                                  # 读单个干员的命令照常带（排查要用）
    assert t.filtered == 3


def test_username_inside_hyphenated_names_and_git_user():
    """用户名夹在 "-" 中间（Claude 的会话文件夹名、pytest-of-<用户名>）也换掉；git 用户名换掉，但仓库地址里的主人名留着。"""
    owner = scrub._repo()[0]
    s = scrub.Scrubber(known=[("bob", "<用户>", scrub.USERNAME), ("Zhang San", "<用户>", scrub.GIT_USER),
                              (owner, "<用户>", scrub.GIT_USER)])
    out = s.apply(f"C--Users-bob-MaaPilot；pytest-of-bob；Author: Zhang San；by {owner}；"
                  f"https://github.com/{owner}/MaaPilot.git；{owner}/MaaPilot#61；bobby 不动")
    assert "-bob-" not in out and "pytest-of-bob" not in out and "C--Users-<用户>-MaaPilot" in out
    assert "Zhang San" not in out and f"by {owner}" not in out
    assert f"github.com/{owner}/MaaPilot.git" in out and f"{owner}/MaaPilot#61" in out and "bobby" in out


def test_reverted_codex_rollout_name_is_found(tmp_path, monkeypatch):
    f = write_codex(tmp_path, monkeypatch)
    f.rename(f.with_name(f"rollout-2026-12-10T23-10-00-{TID}_019a1111-0000-0000-0000-000000000000.jsonl"))
    assert transcript.discover() is not None


def test_no_env_or_no_file_falls_back(tmp_path, monkeypatch):
    assert transcript.load() is None                          # 两个环境变量都没有（conftest 删了）
    monkeypatch.setenv(reset.PROJECTS_ENV, str(tmp_path / "nowhere"))
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SID)
    assert transcript.load() is None                          # 有编号、没文件
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "../../etc")
    assert transcript.claude_file() is None                   # 编号不像编号：不拿去拼路径


def test_slug_mismatch_found_by_file_name(tmp_path, monkeypatch):
    f = write_claude(tmp_path, monkeypatch)
    f.parent.rename(f.parent.with_name("-truncated-slug-1a2b3c"))
    assert transcript.discover() is not None


def test_prefer_picks_the_named_harness(tmp_path, monkeypatch):
    write_claude(tmp_path, monkeypatch)
    write_codex(tmp_path, monkeypatch)
    assert transcript.discover("Claude Code")[0] == "claude-code"
    assert transcript.discover("Codex CLI")[0] == "codex"


def test_whole_transcript_is_capped():
    t = transcript.Transcript("claude-code", text="头" * 1000 + "中" * 10_000 + "尾" * 1000, messages=1)
    transcript._fit(t, 3000)
    assert len(t.text) <= 3100 and t.text.startswith("头") and t.text.rstrip().endswith("尾") and t.cut > 0


# --- 起草时默认带上 --------------------------------------------------------------------------

@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setattr(feedback, "checks", lambda: None)
    monkeypatch.setattr(scrub, "known_values", lambda: [("/home/bob", "<家目录>", "路径")])
    f = tmp_path / "session.md"
    f.write_text("日常停了，看了日志。\n", encoding="utf-8")
    return f


def draft(capsys, session, *more):
    code, env = run(capsys, "feedback", "draft", "--text", "日常停了", "--session-file", str(session),
                    "--harness", "Claude Code 桌面版", "--model", "m", *more)
    assert code == 0, env
    return env["data"]


def test_draft_takes_the_transcript_by_default(capsys, session, tmp_path, monkeypatch):
    write_claude(tmp_path, monkeypatch)
    d = draft(capsys, session)
    inc = d["includes"]
    assert inc["raw_session"] and inc["raw_session_source"] == "claude-code" and inc["raw_session_filtered"] == 2
    assert inc["transcript"]["tool_calls"] == 3
    assert "raw-session" in d["hint"]
    raw = (paths.PRIVATE / "feedback" / d["id"] / "bundle" / "session-raw.txt").read_text(encoding="utf-8")
    assert "/home/bob" not in raw and "<家目录>/MaaPilot/private/memory" in raw     # 整理完照样脱敏
    assert "偏好原文" not in raw
    rc, env = run(capsys, "feedback", "redact", d["id"], "--remove", "raw-session")
    assert rc == 0 and env["data"]["includes"]["raw_session_source"] is None


def test_draft_no_transcript_and_agent_file(capsys, session, tmp_path, monkeypatch):
    write_claude(tmp_path, monkeypatch)
    d = draft(capsys, session, "--no-transcript")
    assert not d["includes"]["raw_session"] and d["includes"]["raw_session_source"] is None
    raw = tmp_path / "raw.txt"
    raw.write_text("agent 自己整理的记录\n", encoding="utf-8")
    d = draft(capsys, session, "--raw-session-file", str(raw))
    assert d["includes"]["raw_session_source"] == "agent" and d["includes"]["transcript"] is None


def test_draft_without_readable_transcript_still_works(capsys, session):
    d = draft(capsys, session)
    assert not d["includes"]["raw_session"] and d["includes"]["raw_session_source"] is None
