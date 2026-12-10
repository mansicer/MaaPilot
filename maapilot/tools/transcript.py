"""反馈用的会话记录（`maapilot feedback draft`）：程序自己找到 agent 所在 harness 的会话文件，整理成读得懂的文字。

以前要 agent 凭记忆整理原始会话记录，长了会漏、会编；harness 本来就把会话存成了文件，程序直接读：
- Claude Code：环境变量 `CLAUDE_CODE_SESSION_ID`；文件在 `~/.claude/projects/<启动目录，非字母数字都换成 ->/<会话编号>.jsonl`
  （`CLAUDE_CONFIG_DIR` 改过位置就在那下面）。目录名对不上（路径太长时 Claude Code 会截短）就在 projects 下按文件名找。
- Codex：环境变量 `CODEX_THREAD_ID`；文件在 `$CODEX_HOME/sessions/YYYY/MM/DD/rollout-<时间>-<编号>.jsonl`（`CODEX_HOME` 默认 `~/.codex`）。
- 别的 harness、找不到、读不了：返回 None，agent 照旧自己写（`--raw-session-file`）。

整理成的文字只有：用户说的话、agent 的回复、每次工具调用（名字和参数）、工具的输出（长的留头尾）。
不带：系统提示、思考过程、harness 塞进来的提醒和钩子输出、压缩时生成的摘要、子 agent 的内部记录。
读写用户偏好、目标、配置、森空岛文件的那几次调用，输出（和写进去的内容）换成一行"（读了 <文件>，内容未附）"。
整理完再由 `feedback` 过一遍脱敏（`maapilot.tools.scrub`），和别的文字一样。
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from maapilot import paths

CLAUDE, CODEX = "claude-code", "codex"
OUTPUT_LIMIT = 4000                       # 一次工具输出最多留这么多字（超过的留头尾）
ARGS_LIMIT = 3000                         # 一次工具调用的参数最多留这么多字
TEXT_LIMIT = 20_000                       # 一条消息最多留这么多字
HEAD_SHARE = 0.1                          # 整份太长时开头留一成，其余留最近的

_ID = re.compile(r"[0-9A-Za-z][0-9A-Za-z-]{7,63}")
# 用户偏好、目标、配置、森空岛、账号的干员和仓库：读写它们的调用不带内容
PROTECTED = re.compile(r"private[\\/]+(?:memory(?:[\\/]+[^\s\"'`\\/|;&<>:]+)?|goals(?:-done)?\.md|config\.yaml|skland[\w.-]*"
                       r"|state[\\/]+(?:box|depot)\.json)")
# 输出的就是这些内容的 maapilot 命令（goals list / add……、memory import、state box / depot）：参数里没写文件名，也当读了那个文件
_PROTECTED_CMD = re.compile(r"maapilot(?:\.exe)?['\"]?\s+(goals|memory|state\s+(?:box|depot))\b")
_CMD_FILE = {"goals": "private/goals.md", "memory": "private/memory"}
# 搜索结果里一行行的"文件:内容"（Grep、rg、grep -r 搜到了偏好、目标文件）
_PROTECTED_LINE = re.compile(r"(?m)^\s*(?:\S*[\\/])?(" + PROTECTED.pattern + r")(?::|-\d+-)")
# 启动检查（doctor --brief）里用户偏好的目录行：{"dir": "private/memory", "index": [...]}
_MEMORY_INDEX = re.compile(r'("index"\s*:\s*)\[\s*(?:"(?:[^"\\]|\\.)*"\s*,?\s*)*\]')
# 涉及上面那些文件的调用：参数里只留这几样（路径、命令），别的（写进去的内容）不带
_KEEP_ARGS = ("file_path", "path", "notebook_path", "pattern", "glob", "command", "cmd", "workdir", "description")
_REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>\s*", re.S)
# Codex 塞进用户消息里的上下文（AGENTS.md、环境、技能清单……）：一整段 <tag>…</tag>
_CODEX_CONTEXT = re.compile(r"^\s*(?:<([a-z_]+)[\s>].*</\1>\s*$|<codex_internal_context|# AGENTS\.md instructions)", re.S)
_CLAUDE_INJECTED = ("<task-notification>", "<local-command-caveat>", "<local-command-stdout>", "<local-command-stderr>",
                    "This session is being continued from a previous conversation")


@dataclass
class Transcript:
    source: str                           # claude-code / codex
    text: str = ""
    messages: int = 0                     # 用户和 agent 的话各算一条
    tool_calls: int = 0
    filtered: int = 0                     # 内容没附的调用（读写偏好、目标、配置、森空岛）
    trimmed: int = 0                      # 留了头尾的长输出
    cut: int = 0                          # 整份太长、中间去掉的字数

    def stats(self) -> dict:
        return {"source": self.source, "chars": len(self.text), "messages": self.messages, "tool_calls": self.tool_calls,
                "filtered": self.filtered, "trimmed": self.trimmed, "cut": self.cut}


# --- 找会话文件 ------------------------------------------------------------------------------

def claude_file() -> Path | None:
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID") or ""
    if not _ID.fullmatch(sid):
        return None
    from maapilot.flows import reset
    projects = reset.claude_projects_dir()
    for start in (paths.ROOT, Path.cwd()):
        p = projects / reset.project_slug(start) / f"{sid}.jsonl"
        if p.is_file():
            return p
    try:                                                # 目录名对不上：按文件名找（只看名字，不打开别的会话）
        hits = sorted(projects.glob(f"*/{sid}.jsonl"), key=lambda p: p.stat().st_mtime)
    except OSError:
        return None
    return hits[-1] if hits else None


def codex_file() -> Path | None:
    tid = os.environ.get("CODEX_THREAD_ID") or ""
    if not _ID.fullmatch(tid):
        return None
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()
    try:
        hits = [*home.glob(f"sessions/*/*/*/rollout-*-{tid}.jsonl"), *home.glob(f"sessions/*/*/*/rollout-*-{tid}_*.jsonl")]
        hits.sort(key=lambda p: p.stat().st_mtime)
    except OSError:
        return None
    return hits[-1] if hits else None


def discover(prefer: str | None = None) -> tuple[str, Path] | None:
    """(哪个 harness, 会话文件)。`prefer` 是 agent 说的 harness 名字：两个环境变量都在时（一个 harness 里开了另一个）听它的。"""
    order = [(CLAUDE, claude_file), (CODEX, codex_file)]
    if prefer and "codex" in prefer.lower():
        order.reverse()
    for name, find in order:
        try:
            p = find()
        except OSError:
            p = None
        if p is not None:
            return name, p
    return None


def load(prefer: str | None = None, limit: int = 1_000_000) -> Transcript | None:
    """找到并整理这次会话的记录；找不到、读不了、整理出来是空的 → None（不因为它起草不了）。"""
    found = discover(prefer)
    if found is None:
        return None
    name, p = found
    try:
        with p.open(encoding="utf-8", errors="replace") as f:
            t = (convert_claude if name == CLAUDE else convert_codex)(f)
    except (OSError, ValueError):
        return None
    if not t.text.strip() or not t.messages:
        return None
    _fit(t, limit)
    return t


# --- 整理 ------------------------------------------------------------------------------------

def trim(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    head = limit * 2 // 5
    tail = limit - head
    return f"{text[:head]}\n…（中间省略 {len(text) - head - tail} 字）…\n{text[-tail:]}", True


def _fit(t: Transcript, limit: int) -> None:
    if len(t.text) <= limit:
        return
    head = int(limit * HEAD_SHARE)
    tail = limit - head - 100
    t.cut = len(t.text) - head - tail
    t.text = f"{t.text[:head]}\n\n…（会话太长，中间省略 {t.cut} 字）…\n\n{t.text[-tail:]}"


def _when(ts) -> str:
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).astimezone().strftime("%m-%d %H:%M")
    except ValueError:
        return ""


def _protected(value) -> str | None:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    m = PROTECTED.search(text)
    if m:
        return _slash(m.group(0))
    cmd = [value.get(k) for k in ("command", "cmd")] if isinstance(value, dict) else []
    c = _PROTECTED_CMD.search(" ".join(v if isinstance(v, str) else json.dumps(v, ensure_ascii=False) for v in cmd if v))
    if c:
        word = c.group(1)
        return _CMD_FILE.get(word) or f"private/state/{word.split()[-1]}.json"
    return None


def _slash(path: str) -> str:
    """路径里的分隔符统一成一个 "/"（JSON 里转义过的反斜杠是两个字符）。"""
    return re.sub(r"[\\/]+", "/", path)


def _keep_arg(key: str, value) -> bool:
    """涉及受保护文件的调用里，这个参数能不能留：路径、命令，和不带内容的选项（开关、数字、搜索的输出方式）。"""
    return key in _KEEP_ARGS or value is None or isinstance(value, (bool, int, float)) or key == "output_mode"


def _protected_output(text: str) -> tuple[str, str | None]:
    """参数里没提到、输出里却是偏好、目标内容的：搜索结果里有这些文件的行 → 整个不带；启动检查里偏好的目录行 → 换掉。"""
    m = _PROTECTED_LINE.search(text)
    if m:
        return text, _slash(m.group(1))
    if "private/memory" in text:
        text = _MEMORY_INDEX.sub(r'\1"（用户偏好的目录，内容未附）"', text)
    return text, None


class _Writer:
    def __init__(self, source: str):
        self.t = Transcript(source)
        self.out: list[str] = []
        self.calls: dict[str, str | None] = {}           # 调用编号 → 涉及的受保护文件

    def say(self, who: str, text: str, ts=None) -> None:
        text = text.strip()
        if not text:
            return
        when = _when(ts) if ts else ""
        text, _ = trim(text, TEXT_LIMIT)
        self.out.append(f"—— {who}{f'（{when}）' if when else ''} ——\n{text}\n")
        self.t.messages += 1

    def call(self, cid: str | None, name: str, args, ts=None) -> None:
        hit = _protected(args)
        if cid:
            self.calls[cid] = hit
        if hit:
            if isinstance(args, dict):
                args = {k: (_first_line(v) if k in ("command", "cmd") else v) if _keep_arg(k, v) else "（未附）"
                        for k, v in args.items()}
            else:
                args = f"（涉及 {hit}，内容未附）"
        shown = args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)
        shown, _ = trim(shown, ARGS_LIMIT)
        self.out.append(f"—— 调用 {name} ——\n{shown}\n")
        self.t.tool_calls += 1

    def result(self, cid: str | None, text: str, error: bool = False) -> None:
        hit = self.calls.get(cid or "")
        if not hit:
            text, hit = _protected_output(text)
        if hit:
            text = f"（读了 {hit}，内容未附）"
            self.t.filtered += 1
        else:
            text, cut = trim(text.strip(), OUTPUT_LIMIT)
            self.t.trimmed += cut
        self.out.append(f"—— 输出{'（出错）' if error else ''} ——\n{text}\n")

    def note(self, text: str) -> None:
        self.out.append(f"（{text}）\n")

    def done(self) -> Transcript:
        self.t.text = "\n".join(self.out)
        return self.t


def _first_line(v):
    if not isinstance(v, str):
        return v if not isinstance(v, list) else " ".join(map(str, v))[:200]
    line = v.strip().splitlines()[0] if v.strip() else ""
    return line[:200] + ("…（后面未附）" if line != v.strip() or len(line) > 200 else "")


def _records(lines):
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:                              # 正在写的最后一行、坏行
            continue
        if isinstance(r, dict):
            yield r


def _blocks_text(content) -> str:
    """工具输出、消息里的内容块 → 文字；图片写成一个记号。"""
    if isinstance(content, str):
        return content
    out = []
    for b in content if isinstance(content, list) else []:
        if not isinstance(b, dict):
            continue
        kind = b.get("type")
        if kind in ("text", "input_text", "output_text") and isinstance(b.get("text"), str):
            out.append(b["text"])
        elif kind in ("image", "input_image"):
            out.append("[图片]")
    return "\n".join(out)


def convert_claude(lines) -> Transcript:
    w = _Writer(CLAUDE)
    for r in _records(lines):
        kind = r.get("type")
        if r.get("isSidechain") or r.get("isMeta") or r.get("isCompactSummary") or r.get("isVisibleInTranscriptOnly"):
            continue
        if kind == "system" and r.get("subtype") == "compact_boundary":
            w.note("对话在这里被压缩过；上面是压缩前的经过")
            continue
        if kind == "attachment":                        # 用户在 agent 忙的时候打的话排在这里；别的附件是 harness 塞的上下文
            a = r.get("attachment") or {}
            origin = a.get("origin") or {}
            if (a.get("type") == "queued_command" and a.get("commandMode") == "prompt" and not a.get("isMeta")
                    and origin.get("kind", "human") == "human" and isinstance(a.get("prompt"), str)):
                w.say("用户", _clean_user(a["prompt"]), a.get("timestamp") or r.get("timestamp"))
            continue
        msg = r.get("message")
        if kind not in ("user", "assistant") or not isinstance(msg, dict):
            continue
        content = msg.get("content")
        if kind == "user":
            origin = r.get("origin") or {}
            if isinstance(content, str):
                if origin.get("kind", "human") == "human":
                    w.say("用户", _clean_user(content), r.get("timestamp"))
                continue
            texts = []
            for b in content if isinstance(content, list) else []:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "tool_result":
                    w.result(b.get("tool_use_id"), _REMINDER.sub("", _blocks_text(b.get("content"))),
                             bool(b.get("is_error")))
                elif b.get("type") == "text" and isinstance(b.get("text"), str):
                    texts.append(b["text"])
                elif b.get("type") == "image":
                    texts.append("[图片]")
            if texts and origin.get("kind", "human") == "human":
                w.say("用户", _clean_user("\n".join(texts)), r.get("timestamp"))
            continue
        for b in content if isinstance(content, list) else []:          # assistant：思考过程不带
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text" and isinstance(b.get("text"), str):
                w.say("agent", b["text"], r.get("timestamp"))
            elif b.get("type") == "tool_use":
                w.call(b.get("id"), str(b.get("name") or "?"), b.get("input"))
    return w.done()


def _clean_user(text: str) -> str:
    text = _REMINDER.sub("", text).strip()
    return "" if text.startswith(_CLAUDE_INJECTED) else text


def _json_args(raw):
    if isinstance(raw, str):
        try:
            v = json.loads(raw)
            return v if isinstance(v, (dict, list)) else raw
        except ValueError:
            return raw
    return raw


def convert_codex(lines) -> Transcript:
    w = _Writer(CODEX)
    for r in _records(lines):
        kind, p = r.get("type"), r.get("payload")
        if kind == "compacted":
            w.note("对话在这里被压缩过；上面是压缩前的经过")
            continue
        if kind != "response_item" or not isinstance(p, dict):
            continue
        ts = r.get("timestamp")
        t = p.get("type")
        if t == "message":
            role = p.get("role")
            items = [c for c in p.get("content") or [] if isinstance(c, dict)]
            if role == "user":                          # 去掉 Codex 塞进来的上下文（AGENTS.md、环境、技能清单）
                items = [c for c in items if not (isinstance(c.get("text"), str) and _CODEX_CONTEXT.match(c["text"]))]
                w.say("用户", _blocks_text(items), ts)
            elif role == "assistant":
                w.say("agent", _blocks_text(items), ts)
            # developer / system：系统提示，不带
        elif t == "function_call":
            w.call(p.get("call_id"), str(p.get("name") or "?"), _json_args(p.get("arguments")))
        elif t == "custom_tool_call":
            w.call(p.get("call_id"), str(p.get("name") or "?"), p.get("input") if isinstance(p.get("input"), str) else "")
        elif t == "local_shell_call":
            w.call(p.get("call_id"), "shell", p.get("action"))
        elif t == "web_search_call":
            w.call(None, "web_search", p.get("action"))
        elif t in ("function_call_output", "custom_tool_call_output"):
            out = p.get("output")
            if isinstance(out, dict):                   # 老版本：{"content": …, "success": …}
                out = out.get("content") if "content" in out else json.dumps(out, ensure_ascii=False)
            w.result(p.get("call_id"), _blocks_text(out))
        # reasoning：思考过程，不带
    return w.done()
