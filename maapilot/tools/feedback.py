"""`maapilot feedback …`：用户反馈。agent 起草一份（本机的草稿），在对话里给用户看过、用户同意后才上传。

分工（skill `maapilot-feedback`）：
- agent 写的：用户的反馈原话、这次会话经过的简短说明（`--session-file`）、它所在的 harness 和模型；
- 原始会话记录（`session-raw.txt`）：默认由程序从 harness 的会话文件整理（`maapilot.tools.transcript`，Claude Code、Codex），
  读写偏好、目标、配置的那几次调用不带内容；harness 的会话文件读不到时由 agent 自己整理（`--raw-session-file`）；`--no-transcript` 不带；
- 程序收集的：版本、系统、环境检查各项通不通过、最近命令的成败和错误代码、最近一次日常各项成败。
  只取骨架：命令的参数、结果摘要（里面有货币数量、干员名）、目标、偏好都不带；
- 程序兜底脱敏（`maapilot.tools.scrub`）：路径、用户名、模拟器地址、森空岛 uid 和昵称、agent 另外指定的字样。

结构字段（编号、类别、时间）和用户留的联系方式不过脱敏：换掉了服务器不认，联系方式换掉了就没用了。

草稿在 `private/feedback/<编号>/`：`bundle/` 里是要上传的全部内容（上传的就是这个文件夹打的包，一个字节不多），
`state.json` 是本机的记录（状态、指定隐去的字样），不上传。
`send` 要带上给用户看过的那一版的 `digest`：草稿之后被改过就对不上，拒绝发送。日常在跑或没收尾时不发（用户多半不在），
起草可以（定时日常里遇到认不出的错先起草，等用户回来看过再发）。`config.yaml` 的 `feedback.enabled: false` 关掉反馈：起草、发送都拒绝。

发出去以后（`issue`）：用户愿意的话，agent 另写一份公开 issue 的标题和正文，程序再脱敏一遍、拼成 GitHub 新建 issue 的地址，
用户自己打开、用自己的账号提交（程序不开浏览器、不连 GitHub）。会话记录只在反馈服务器上，不进 issue。
`export` 把要上传的包另存成 zip（发不出去时用户自己转交）。
"""
from __future__ import annotations

import hashlib
import http.client
import io
import json
import os
import platform
import re
import secrets
import shutil
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from maapilot import paths
from maapilot.cliutil import BAD_REQUEST, FAILED, NEEDS_USER, CliError
from maapilot.oscompat import fs
from maapilot.tools import common, transcript
from maapilot.tools.scrub import Scrubber

URL = "https://maapilot.sicer.top/feedback"
URL_ENV = "MAAPILOT_FEEDBACK_URL"         # 开发时指到测试用的服务器
SCHEMA = 1
MAX_BYTES = 5 * 1024 * 1024               # 上传的包（压缩后）的上限，服务器同样按这个数拒收
MAX_TEXT = 200_000                        # 用户的话、会话经过：各自最多这么多字
MAX_RAW = 3_000_000                       # 原始会话记录最多这么多字
TRANSCRIPT_MAX = min(MAX_RAW, 1_000_000)  # 程序从会话文件整理的记录最多这么多字（太长的留开头和最近的）
MAX_SHOTS = 4
JOURNAL_ROWS = 40
MAA_LOG_LINES = 200
PREVIEW_CHARS = 80                        # 清单里带的原话开头：服务器通知开发者时显示
SHOW_CHARS = 20_000                       # `show --part` 一次给多少字
CATEGORIES = ("bug", "experience", "idea", "good", "other")
ID_RE = re.compile(r"fb-(\d{8})-\d{6}-[0-9a-f]{4}")
MAX_AGE_H = 28 * 24                       # 草稿放久了服务器不收（编号里的日期离当天超过 30 天）：超过这么久就要重新起草
AREAS = ("maapilot", "agent", "maa", "game", "unsure")    # 问题出在哪（agent 判断，用户可以改）

# 上传的文件名（都在 bundle/ 下）
INFO, SESSION, RAW, MAA_LOG, SHOT_DIR = "feedback.json", "session.md", "session-raw.txt", "maa-log.txt", "shots"
PART_NAMES = {"info": INFO, "session": SESSION, "raw-session": RAW, "maa-log": MAA_LOG}
REMOVABLE = ("raw-session", "maa-log", "shots", "contact")

# 说明在哪个 harness 里的环境变量：只记名字在不在；值不是个人信息的这几个连值一起记
HARNESS_ENV = re.compile(r"^(CLAUDE|CODEX|OPENCLAW|PI_|DSH|DEEPSEEK|ANTIGRAVITY|GEMINI|AI_AGENT)", re.I)
HARNESS_ENV_VALUES = ("CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_DESKTOP_APP_VERSION", "CLAUDE_AGENT_SDK_VERSION", "CLAUDE_EFFORT",
                      "AI_AGENT")


def root() -> Path:
    return paths.PRIVATE / "feedback"


def _dir(fid: str) -> Path:
    if not ID_RE.fullmatch(fid or ""):
        raise CliError("bad_id", f"反馈编号不对：{fid}", hint="maapilot feedback list", exit=BAD_REQUEST)
    d = root() / fid
    if not d.is_dir():
        raise CliError("no_draft", f"没有这份反馈草稿：{fid}", hint="maapilot feedback list", exit=BAD_REQUEST)
    return d


def _state(d: Path) -> dict:
    st = common.read_json(d / "state.json")
    return st if isinstance(st, dict) else {}


def _info(d: Path) -> dict:
    info = common.read_json(d / "bundle" / INFO)
    return info if isinstance(info, dict) else {}


def _broken(d: Path) -> str | None:
    """草稿坏了的原因（状态文件、feedback.json 读不了或对不上）；好的 → None。"""
    st, info = _state(d), _info(d)
    if st.get("id") != d.name or st.get("status") not in ("draft", "sent"):
        return "本机的状态文件读不了"
    if info.get("id") != d.name or not str(info.get("text") or "").strip():
        return "要上传的 feedback.json 读不了或缺内容"
    return None


def draft_dir(fid: str) -> Path:
    d = _dir(fid)
    why = _broken(d)
    if why:
        raise CliError("bad_draft", f"这份草稿坏了（{why}）", exit=BAD_REQUEST,
                       hint=f"maapilot feedback discard {fid}，再重新起草")
    return d


def _save_state(d: Path, st: dict) -> None:
    fs.atomic_write_text(d / "state.json", json.dumps(st, ensure_ascii=False, indent=1) + "\n")


# --- 程序收集的部分 --------------------------------------------------------------------------

def harness_env() -> dict:
    names = sorted(k for k in os.environ if HARNESS_ENV.match(k))
    return {"names": names, "values": {k: os.environ[k] for k in HARNESS_ENV_VALUES if os.environ.get(k)}}


def environment() -> dict:
    from maapilot import config, version
    out = {"maapilot": version.info(), "os": platform.system(), "os_release": platform.release(),
           "arch": platform.machine(), "python": platform.python_version(),
           "setup_done": paths.SETUP.exists(), "server": None}
    try:
        out["server"] = config.server()
    except Exception:                                   # noqa: BLE001
        pass
    return out


def checks() -> list[dict] | None:
    """环境检查（不碰模拟器、不联网的那几项）的骨架：名字、通不通过、说明。跑不了 → None。"""
    try:
        from maapilot.tools import doctor
        items = doctor.run_checks(offline=True)
    except Exception:                                   # noqa: BLE001
        return None
    keep = ("name", "ok", "required", "detail", "version", "core", "warnings")
    return [{k: c[k] for k in keep if k in c} for c in items]


def _error_code(err) -> str | None:
    """命令记录里的 error：错误代码原样；没料到的异常记的是 "异常类型: 原话"，只留类型。"""
    if not isinstance(err, str) or not err:
        return None
    code = err.split(":", 1)[0].strip()
    return code[:80] if re.fullmatch(r"[A-Za-z_][\w.]*", code) else "?"


_commands: dict[str, set[str]] | None = None


def known_commands() -> dict[str, set[str]]:
    """{命令组: 它的子命令}，从命令行的定义里取。"""
    global _commands
    if _commands is None:
        from maapilot import cli
        out: dict[str, set[str]] = {}
        groups = cli.build_parser()._subparsers._group_actions[0].choices       # type: ignore[union-attr]
        for name, parser in groups.items():
            sub = getattr(parser, "_subparsers", None)
            out[name] = set(sub._group_actions[0].choices) if sub is not None else set()
        _commands = out
    return _commands


def command_name(raw) -> str:
    """命令记录里的"命令"只留真的命令名。参数写错时记下的是命令行的前两个词，后一个可能是参数（干员名、目标标题），不带。"""
    words = str(raw or "").split()
    try:
        known = known_commands()
    except Exception:                                   # noqa: BLE001 - 取不到定义时一个词都不信
        return "?"
    if not words or words[0] not in known:
        return "?"
    if len(words) > 1 and words[1] in known[words[0]]:
        return f"{words[0]} {words[1]}"
    return words[0]


def journal(limit: int = JOURNAL_ROWS) -> list[dict]:
    """最近的命令记录，只留骨架：时间、命令名、成败、退出码、耗时、错误代码。参数和结果摘要不带。"""
    rows: list[dict] = []
    try:
        files = sorted(paths.LOGS.glob("????-??-??.jsonl"))[-3:]
    except OSError:
        return []
    for f in files:
        try:
            lines = fs.read_text_utf8(f).splitlines()
        except (OSError, ValueError):
            continue
        for line in lines:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if not isinstance(r, dict):
                continue
            row = {"at": _plain(r.get("at")), "command": command_name(r.get("command")),
                   "ok": r.get("ok") if isinstance(r.get("ok"), bool) else None,
                   "exit": r.get("exit") if isinstance(r.get("exit"), int) else None,
                   "duration_s": r.get("duration_s") if isinstance(r.get("duration_s"), (int, float)) else None,
                   "error": _error_code(r.get("error"))}
            if r.get("run_id"):
                row["run_id"] = _plain(r["run_id"])
            rows.append(row)
    return rows[-limit:]


def _plain(v, limit: int = 60):
    """时间、编号、任务名这类短字样：不是这个形状的不带（里面不该有空格和中文）。"""
    return v if isinstance(v, str) and len(v) <= limit and re.fullmatch(r"[\w.:+-]+", v, re.ASCII) else None


def last_daily() -> dict | None:
    """最近一次日常的骨架：每一项成败和错误代码。没跑过、报告读不懂 → None（不因为它起草不了）。"""
    try:
        reports = sorted(r for r in paths.REPORTS.glob("*.json") if re.fullmatch(r"\d{4}-\d{2}-\d{2}-\d{4}", r.stem))
        if not reports:
            return None
        d = common.read_json(reports[-1])
        if not isinstance(d, dict):
            return None
        tasks = d.get("tasks") if isinstance(d.get("tasks"), list) else []
        failed = d.get("failed") if isinstance(d.get("failed"), list) else []
        handoff = d.get("handoff") if isinstance(d.get("handoff"), dict) else {}
        return {"run_id": _plain(d.get("run_id")), "trigger": _plain(d.get("trigger")), "status": _plain(d.get("status")),
                "ok": d.get("ok") if isinstance(d.get("ok"), bool) else None,
                "started_at": _plain(d.get("started_at")), "finished_at": _plain(d.get("finished_at")),
                "tasks": [{"task": _plain(t.get("task")), "ok": t.get("ok") if isinstance(t.get("ok"), bool) else None,
                           "code": _plain(t.get("code"))} for t in tasks if isinstance(t, dict)],
                "failed": [x for x in (_plain(f) for f in failed) if x], "handoff_task": _plain(handoff.get("task"))}
    except Exception:                                   # noqa: BLE001 - 可有可无的诊断信息
        return None


def broken_sources() -> list[dict]:
    try:
        from maapilot.knowledge import sources
        return [{k: s.get(k) for k in ("source", "at", "code", "message")} for s in sources.unhealthy()]
    except Exception:                                   # noqa: BLE001
        return []


def maa_log_tail(lines: int = MAA_LOG_LINES) -> str | None:
    """最近一份 maa-cli 日志的末尾；没有 → None。"""
    try:
        logs = sorted((paths.LOGS / "maa").glob("*.log"))
    except OSError:
        return None
    if not logs:
        return None
    try:
        text = logs[-1].read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return f"# {logs[-1].name}\n" + "\n".join(text.splitlines()[-lines:]) + "\n"


# --- 草稿 ------------------------------------------------------------------------------------

def _read_text(path: str, what: str, limit: int) -> str:
    """agent 写的文本文件。必须是 UTF-8：别的编码（PowerShell 的 `>` 写出的 UTF-16）读出来脱敏认不出任何东西，直接拒绝。
    `private/` 下只收 `private/feedback/` 里的：账号数据、偏好、目标、凭据不能当会话记录交上来。"""
    p = Path(path).expanduser()
    try:
        real = p.resolve()
        inside_private = real.is_relative_to(paths.PRIVATE.resolve())
        allowed = real.is_relative_to(root().resolve())
    except OSError:
        inside_private = allowed = False
    if inside_private and not allowed:
        raise CliError("bad_file", f"{what}不能是 private/ 下别的文件（{path}）", exit=BAD_REQUEST,
                       hint="把要交的文字写成 private/feedback/ 下的一个新文件")
    try:
        text = fs.read_text_utf8(p)
    except fs.BadEncoding:
        raise CliError("bad_file", f"{what}（{path}）不是 UTF-8 编码", exit=BAD_REQUEST,
                       hint="存成 UTF-8 再试（Windows 上别用 PowerShell 的 > / Out-File / Set-Content 写）") from None
    except OSError as e:
        raise CliError("bad_file", f"读不了{what}（{path}）：{type(e).__name__}", exit=BAD_REQUEST) from None
    if "\x00" in text:
        raise CliError("bad_file", f"{what}（{path}）不是文本文件", exit=BAD_REQUEST)
    if len(text) > limit:
        raise CliError("too_long", f"{what}有 {len(text)} 个字，最多 {limit}", exit=BAD_REQUEST,
                       hint="只留和这个问题有关的那一段")
    if not text.strip():
        raise CliError("bad_file", f"{what}（{path}）是空的", exit=BAD_REQUEST)
    return text


def _user_text(args, limit: int = MAX_TEXT) -> str | None:
    """`--text` 或 `--text-file`（用户的原话）；都没给 → None。"""
    if getattr(args, "text", None) is not None and getattr(args, "text_file", None):
        raise CliError("bad_arguments", "--text 和 --text-file 只写一个", exit=BAD_REQUEST)
    if getattr(args, "text_file", None):
        return _read_text(args.text_file, "用户的原话", limit).strip()
    if getattr(args, "text", None) is None:
        return None
    text = args.text.strip()
    if not text:
        raise CliError("bad_arguments", "用户的反馈原话不能是空的", exit=BAD_REQUEST)
    if len(text) > limit:
        raise CliError("too_long", f"用户的原话有 {len(text)} 个字，最多 {limit}", exit=BAD_REQUEST)
    return text


def _masks(values) -> list[str]:
    out = []
    for m in values or []:
        m = m.strip()
        if len(m) < 2:
            raise CliError("bad_arguments", f"--mask 的字样至少两个字（{m!r} 太短，会把正文换得面目全非）", exit=BAD_REQUEST,
                           hint="把带着它的那句话改写掉，或者写长一点的字样")
        out.append(m)
    return out


SHOT_SUFFIXES = (".png", ".jpg", ".jpeg")      # 截图（`screen shot`、失败时的取证）


def _shot(path: str) -> Path:
    """截图只收 private/ 下的图片（`screen shot` 存的、失败时留的证据）。"""
    p = Path(path).expanduser().resolve()
    try:
        p.relative_to(paths.PRIVATE.resolve())
    except ValueError:
        raise CliError("bad_file", f"截图要是 private/ 下的文件：{path}", exit=BAD_REQUEST) from None
    if p.suffix.lower() not in SHOT_SUFFIXES or not p.is_file():
        raise CliError("bad_file", f"不是图片：{path}", exit=BAD_REQUEST)
    return p


def bundle_files(d: Path) -> list[Path]:
    """要上传的文件：只有程序自己放进 bundle/ 的那几种名字（别的文件——.DS_Store、编辑器的临时文件——不算，也不上传）。
    截图按编号顺序（`shots/1.png`、`shots/2.jpg`……），扩展名跟原图一样。"""
    b = d / "bundle"
    shots = sorted((p for p in (b / SHOT_DIR).glob("*")
                    if p.stem.isdigit() and 1 <= int(p.stem) <= MAX_SHOTS and p.suffix.lower() in SHOT_SUFFIXES
                    and not p.is_symlink()),
                   key=lambda p: int(p.stem))
    names = [INFO, SESSION, RAW, MAA_LOG]
    return [b / n for n in sorted(names) if (b / n).is_file() and not (b / n).is_symlink()] + shots


def _snapshot(d: Path) -> tuple[tuple[str, bytes], ...]:
    """一次读出允许上传的文件名和字节；后续校验、打包、清单都使用同一组数据。"""
    return tuple((p.relative_to(d / "bundle").as_posix(), p.read_bytes()) for p in bundle_files(d))


def _digest(snapshot: tuple[tuple[str, bytes], ...]) -> str:
    h = hashlib.sha256()
    for name, content in snapshot:
        h.update(name.encode() + b"\0")
        h.update(hashlib.sha256(content).digest())
    return h.hexdigest()[:16]


def digest(d: Path) -> str:
    """要上传的内容的指纹：文件名和每个文件的内容。"""
    return _digest(_snapshot(d))


def _pack(snapshot: tuple[tuple[str, bytes], ...]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, content in snapshot:
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, content)
    return buf.getvalue()


def pack(d: Path) -> bytes:
    """bundle/ 打成 zip（文件时间固定：同样的内容打出同样的包）。"""
    return _pack(_snapshot(d))


def _write_bundle(d: Path, info: dict, texts: dict[str, str | None], masks: list[str]) -> Scrubber:
    """把 info 和几段文字脱敏后写进 bundle/（texts 里值是 None 的文件删掉）。
    info 里只有文字内容过脱敏（原话、harness、模型、程序收集的）；编号、类别、时间和联系方式原样。"""
    b = d / "bundle"
    b.mkdir(parents=True, exist_ok=True)
    scrub = Scrubber(masks)
    clean = dict(info)
    for key in ("text", "harness", "model", "auto"):
        clean[key] = scrub.apply_json(info.get(key))
    fs.atomic_write_text(b / INFO, json.dumps(clean, ensure_ascii=False, indent=1) + "\n")
    for name, text in texts.items():
        if text is None:
            (b / name).unlink(missing_ok=True)
        else:
            fs.atomic_write_text(b / name, scrub.apply(text))
    return scrub


def _age_h(d: Path) -> float | None:
    from datetime import datetime
    try:
        made = datetime.fromisoformat(str(_state(d).get("created_at")))
        return (common.now().astimezone() - made.astimezone()).total_seconds() / 3600
    except (TypeError, ValueError):
        return None


def summary(d: Path) -> dict:
    """草稿的概况（`draft` / `show` / `redact` 都返回这个）：agent 照着它在对话里告诉用户要上传什么。"""
    st = _state(d)
    b = d / "bundle"
    info = _info(d)
    parts = []
    for p in bundle_files(d):
        name = p.relative_to(b).as_posix()
        part = {"file": name, "bytes": p.stat().st_size}
        if p.suffix in (".md", ".txt"):
            part["chars"] = len(p.read_text(encoding="utf-8", errors="replace"))
        parts.append(part)
    size = len(pack(d))
    auto = info.get("auto") if isinstance(info.get("auto"), dict) else {}
    url = os.environ.get(URL_ENV) or URL
    age = _age_h(d)
    out = {"id": st.get("id"), "status": st.get("status"), "digest": digest(d), "dir": common.rel(d),
           "upload_bytes": size, "too_big": size > MAX_BYTES, "max_bytes": MAX_BYTES, "parts": parts,
           "includes": {"session": (b / SESSION).is_file(), "raw_session": (b / RAW).is_file(),
                        "maa_log": (b / MAA_LOG).is_file(),
                        "shots": [p.name for p in bundle_files(d) if p.parent.name == SHOT_DIR],
                        "contact": bool(info.get("contact")),
                        "checks": len(auto.get("checks") or []), "journal": len(auto.get("journal") or []),
                        "last_daily": bool(auto.get("last_daily")),
                        **_raw_source(d, st)},
           "category": info.get("category"), "harness": info.get("harness"), "model": info.get("model"),
           "scrubbed": st.get("scrubbed") or {}, "not_scrubbed": st.get("not_scrubbed") or [],
           "masks": len(st.get("masks") or []),
           "url": url, "url_is_default": url == URL,
           "expired": age is not None and age > MAX_AGE_H and st.get("status") != "sent"}
    out["area"] = info.get("area")
    if st.get("status") == "sent":
        out["sent_at"], out["server_id"] = st.get("sent_at"), st.get("server_id")
    return out


def _require_enabled() -> None:
    """用户在 config.yaml 里关掉了反馈（`feedback.enabled: false`）→ 拒绝（退出码 3）。"""
    from maapilot import config
    if not config.feedback_enabled():
        raise CliError("feedback_disabled", "用户在 config.yaml 里关掉了反馈（feedback.enabled: false），不起草、不发送", exit=NEEDS_USER,
                       hint="不再向用户提反馈；用户想重新打开，把 config.yaml 的 feedback.enabled 改成 true")


def _area(v) -> str | None:
    if v is None:
        return None
    if v not in AREAS:
        raise CliError("bad_arguments", f"--area 只能是 {' / '.join(AREAS)}", exit=BAD_REQUEST)
    return v


def _raw_source(d: Path, st: dict) -> dict:
    """原始会话记录从哪来（claude-code / codex：程序读的会话文件；agent：agent 自己整理的）和程序整理时的数。"""
    if not (d / "bundle" / RAW).is_file():
        return {"raw_session_source": None, "raw_session_filtered": 0, "transcript": None}
    stats = st.get("transcript") if isinstance(st.get("transcript"), dict) else {}
    return {"raw_session_source": st.get("raw_session_source") or "agent",
            "raw_session_filtered": stats.get("filtered", 0), "transcript": stats or None}


def _new_id() -> str:
    for _ in range(20):
        fid = f"fb-{common.now():%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"
        if not (root() / fid).exists():
            return fid
    raise CliError("busy", "起草得太密了，稍后再试", exit=FAILED)


def cmd_draft(args) -> dict:
    _require_enabled()
    if args.category not in CATEGORIES:
        raise CliError("bad_arguments", f"--category 只能是 {' / '.join(CATEGORIES)}", exit=BAD_REQUEST)
    text = _user_text(args)
    if text is None:
        raise CliError("bad_arguments", "要写 --text-file（或 --text）：用户的反馈原话", exit=BAD_REQUEST)
    if not args.harness.strip() or not args.model.strip():
        raise CliError("bad_arguments", "--harness 和 --model 都要写（不确定就写\"不确定\"，不要猜）", exit=BAD_REQUEST)
    session = _read_text(args.session_file, "会话经过", MAX_TEXT)
    raw = _read_text(args.raw_session_file, "原始会话记录", MAX_RAW) if args.raw_session_file else None
    raw_source, tstats = ("agent" if raw is not None else None), None
    if raw is None and not args.no_transcript:
        t = transcript.load(args.harness, TRANSCRIPT_MAX)
        if t is not None:
            raw, raw_source, tstats = t.text, t.source, t.stats()
    shots = [_shot(s) for s in args.shot or []]
    if len(shots) > MAX_SHOTS:
        raise CliError("bad_arguments", f"截图最多 {MAX_SHOTS} 张", exit=BAD_REQUEST)
    masks = _masks(args.mask)
    area = _area(args.area)

    fid = _new_id()
    d = root() / fid
    try:
        (d / "bundle").mkdir(parents=True)
        info = {"schema": SCHEMA, "id": fid, "created_at": common.iso(), "category": args.category, "area": area, "text": text,
                "contact": (args.contact or "").strip() or None,
                "harness": {"name": args.harness.strip(), "version": (args.harness_version or "").strip() or None,
                            "env": harness_env()},
                "model": {"name": args.model.strip(), "effort": (args.effort or "").strip() or None},
                "auto": {"environment": environment(), "checks": None if args.no_checks else checks(),
                         "journal": journal(), "last_daily": last_daily(), "sources": broken_sources()}}
        texts = {SESSION: session, RAW: raw, MAA_LOG: maa_log_tail() if args.maa_log else None}
        scrub = _write_bundle(d, info, texts, masks)
        if shots:
            (d / "bundle" / SHOT_DIR).mkdir()
            for i, s in enumerate(shots, 1):
                shutil.copyfile(s, d / "bundle" / SHOT_DIR / f"{i}{s.suffix.lower()}")
        _save_state(d, {"id": fid, "status": "draft", "created_at": info["created_at"], "masks": masks,
                        "scrubbed": scrub.counts, "not_scrubbed": scrub.skipped,
                        "raw_session_source": raw_source, "transcript": tstats})
    except BaseException:                               # 起草到一半出错：不留半截的草稿
        shutil.rmtree(d, ignore_errors=True)
        raise
    out = summary(d)
    out["hint"] = ("在对话里给用户看要上传什么（用户的话和会话经过贴全文，别的各说一句），用户说可以再 "
                   f"maapilot feedback send {fid} --digest {out['digest']}")
    if raw_source in (transcript.CLAUDE, transcript.CODEX):
        out["hint"] += ("。原始会话记录是程序从这次会话的记录文件整理的、默认带上：告诉用户带了它、多大、去掉和隐去了什么，"
                        "贴出开头一段（feedback show --part raw-session），问要不要去掉")
    return out


def cmd_show(args) -> dict:
    d = draft_dir(args.id)
    out = summary(d)
    if args.part:
        name = PART_NAMES.get(args.part)
        if name is None:
            raise CliError("bad_arguments", f"--part 只能是 {' / '.join(PART_NAMES)}", exit=BAD_REQUEST)
        p = d / "bundle" / name
        if not p.is_file():
            raise CliError("no_part", f"这份草稿里没有 {args.part}", exit=BAD_REQUEST)
        text = p.read_text(encoding="utf-8", errors="replace")
        start = max(0, args.offset or 0)
        out["part"] = {"name": args.part, "chars": len(text), "offset": start, "text": text[start:start + SHOW_CHARS],
                       "more": start + SHOW_CHARS < len(text)}
    return out


def cmd_redact(args) -> dict:
    """改草稿：再隐去几处字样、去掉某一部分、换掉用户的话或会话记录。改完 digest 变了，要重新给用户看。"""
    d = draft_dir(args.id)
    st = _state(d)
    if st.get("status") == "sent":
        raise CliError("already_sent", "这份反馈已经发出去了，改不了", exit=BAD_REQUEST)
    b = d / "bundle"
    info = _info(d)
    for r in args.remove or []:
        if r not in REMOVABLE:
            raise CliError("bad_arguments", f"--remove 只能是 {' / '.join(REMOVABLE)}", exit=BAD_REQUEST)
    removed = set(args.remove or [])
    if "raw-session" in removed and args.raw_session_file:
        raise CliError("bad_arguments", "--remove raw-session 和 --raw-session-file 只写一个", exit=BAD_REQUEST)
    text = _user_text(args)
    if text is not None:
        info["text"] = text
    if args.area is not None:
        info["area"] = _area(args.area)
    if "contact" in removed:
        info["contact"] = None

    def current(name: str) -> str | None:
        return (b / name).read_text(encoding="utf-8", errors="replace") if (b / name).is_file() else None
    texts = {SESSION: _read_text(args.session_file, "会话经过", MAX_TEXT) if args.session_file else current(SESSION),
             RAW: None if "raw-session" in removed else
             (_read_text(args.raw_session_file, "原始会话记录", MAX_RAW) if args.raw_session_file else current(RAW)),
             MAA_LOG: None if "maa-log" in removed else current(MAA_LOG)}
    masks = list(dict.fromkeys([*(st.get("masks") or []), *_masks(args.mask)]))
    scrub = _write_bundle(d, info, texts, masks)
    if "shots" in removed:
        shutil.rmtree(b / SHOT_DIR, ignore_errors=True)
    total = dict(st.get("scrubbed") or {})
    for k, v in scrub.counts.items():
        total[k] = total.get(k, 0) + v
    st.update(masks=masks, scrubbed=total, not_scrubbed=scrub.skipped)
    if "raw-session" in removed:
        st.update(raw_session_source=None, transcript=None)
    elif args.raw_session_file:
        st.update(raw_session_source="agent", transcript=None)
    _save_state(d, st)
    return summary(d)


def cmd_list(args) -> dict:
    out = []
    try:
        dirs = sorted(p for p in root().iterdir() if p.is_dir() and ID_RE.fullmatch(p.name))
    except OSError:
        dirs = []
    for d in dirs:
        st = _state(d)
        row = {k: st.get(k) for k in ("status", "created_at", "sent_at", "server_id")}
        out.append({"id": d.name, **row, **({"status": "broken"} if _broken(d) else {})})
    return {"drafts": out}


def cmd_discard(args) -> dict:
    d = _dir(args.id)                                   # 坏了的草稿也能丢
    if _state(d).get("status") == "sent" and not _broken(d):
        raise CliError("already_sent", "已经发出去的留着备查（里面有反馈编号）", exit=BAD_REQUEST)
    shutil.rmtree(d)
    return {"discarded": args.id}


# --- 上传 ------------------------------------------------------------------------------------

def http_post(url: str, body: bytes, headers: dict, timeout: float = 60) -> tuple[int, bytes]:
    """POST，返回 (状态码, 响应内容)；4xx / 5xx 也这样返回。连不上抛 OSError。测试换成假的。"""
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(65536)
    except urllib.error.HTTPError as e:
        return e.code, e.read(65536)


def multipart(manifest: dict, bundle: bytes) -> tuple[bytes, str]:
    boundary = "maapilot-" + secrets.token_hex(12)
    parts = [
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"manifest\"\r\nContent-Type: application/json\r\n\r\n".encode()
        + json.dumps(manifest, ensure_ascii=False).encode("utf-8") + b"\r\n",
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"bundle\"; filename=\"{manifest['id']}.zip\"\r\n"
        f"Content-Type: application/zip\r\n\r\n".encode() + bundle + b"\r\n",
        f"--{boundary}--\r\n".encode()]
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


REDRAFT = "这份草稿发不出去了：maapilot feedback discard 丢掉它，用同样的内容重新起草，给用户看过再发"


def cmd_send(args) -> dict:
    from maapilot import version
    from maapilot.tools import confirm
    _require_enabled()
    d = draft_dir(args.id)
    st = _state(d)
    if st.get("status") == "sent":
        raise CliError("already_sent", f"这份反馈已经发过了（{st.get('server_id')}）", exit=BAD_REQUEST,
                       data={"server_id": st.get("server_id"), "sent_at": st.get("sent_at")})
    run = confirm.daily_in_progress()
    if run:                                             # 定时日常时用户多半不在：这时的"同意"不算数
        raise CliError("needs_user", f"日常 {run} 还在进行（在跑或没收尾），反馈现在不发", exit=NEEDS_USER,
                       hint="草稿留着；等这次日常 daily done 收尾后，用户在对话里看过、同意了再发")
    snapshot = _snapshot(d)
    now = _digest(snapshot)
    if args.digest != now:
        raise CliError("draft_changed", "草稿和给用户看过的那一版不一样了，没有发", exit=BAD_REQUEST,
                       hint=f"maapilot feedback show {args.id}，把现在的内容重新给用户看，同意后带新的 --digest 再发",
                       data={"digest": now})
    age = _age_h(d)
    if age is not None and age > MAX_AGE_H:             # 服务器按编号里的日期拒收，重试多少次都一样
        raise CliError("draft_expired", f"这份草稿是 {int(age // 24)} 天前起草的，放太久服务器不收了", exit=BAD_REQUEST,
                       hint=REDRAFT)
    bundle = _pack(snapshot)
    if len(bundle) > MAX_BYTES:
        raise CliError("too_big", f"要上传的包有 {len(bundle)} 字节，最多 {MAX_BYTES}", exit=BAD_REQUEST,
                       hint="去掉截图或原始会话记录（maapilot feedback redact --remove …），重新给用户看过再发")
    info = json.loads(dict(snapshot)[INFO])
    manifest = {"schema": SCHEMA, "id": st["id"], "created_at": st.get("created_at"), "category": info.get("category"),
                "maapilot": version.info().get("version"), "digest": now, "bytes": len(bundle),
                "preview": " ".join(str(info.get("text") or "").split())[:PREVIEW_CHARS],    # 给开发者的通知用（脱敏后的原话开头）
                "sha256": hashlib.sha256(bundle).hexdigest(), "files": [name for name, _ in snapshot]}
    if info.get("area"):                                # 没写就不带（旧的服务器不认这个字段）
        manifest["area"] = info["area"]
    body, ctype = multipart(manifest, bundle)
    url = os.environ.get(URL_ENV) or URL
    headers = {"Content-Type": ctype, "User-Agent": f"maapilot/{manifest['maapilot']}", "X-MaaPilot-Feedback": str(SCHEMA)}
    try:
        status, resp = http_post(url, body, headers)
    except (OSError, ValueError, http.client.HTTPException) as e:
        raise CliError("network", f"连不上反馈服务器：{type(e).__name__}: {e}", exit=FAILED,
                       hint="草稿还在，检查网络后原样再发一次") from None
    try:
        reply = json.loads(resp.decode("utf-8", "replace")) if resp else {}
    except ValueError:
        reply = {}
    reply = reply if isinstance(reply, dict) else {}
    reason = reply.get("error") if isinstance(reply.get("error"), str) else None
    data = {"status": status, "server_error": reason}
    if status == 429 and reason == "daily_limit":
        raise CliError("server_full", "反馈服务器今天收满了", exit=FAILED, data=data,
                       hint="草稿还在，明天再发（起草后四周内有效）；急的话告诉用户去 GitHub 提 issue")
    if status == 429:
        raise CliError("rate_limited", "反馈发得太勤，服务器让等一会儿", exit=FAILED, hint="草稿还在，过几分钟再发", data=data)
    if status == 413:
        raise CliError("too_big", "服务器嫌这份反馈太大", exit=BAD_REQUEST, data=data,
                       hint="去掉截图或原始会话记录，重新给用户看过再发")
    if 400 <= status < 500 and reason:                  # 服务器看过、明确不收：原样重发没用
        raise CliError("rejected", f"反馈服务器不收这份草稿（{reason}）", exit=BAD_REQUEST, hint=REDRAFT, data=data)
    if not 200 <= status < 300:
        raise CliError("upload_failed", f"反馈服务器没收下（HTTP {status}）", exit=FAILED, data=data,
                       hint="草稿还在，稍后再发；一直不行就告诉用户去 GitHub 提 issue")
    if reply.get("ok") is not True or reply.get("id") != st["id"]:
        # 2xx 但不是服务器的回复：多半是要登录的 Wi-Fi、代理返回的网页。不能当成发出去了
        raise CliError("upload_failed", "收到的不是反馈服务器的回复（网络可能被登录页或代理拦了），不能确定发出去没有", exit=FAILED,
                       data=data, hint="草稿还在，换个网络或稍后原样再发一次（服务器已经收到的话会认出是同一份）")
    st.update(status="sent", sent_at=common.iso(), server_id=st["id"])
    _save_state(d, st)
    return {"sent": True, "id": st["id"], "server_id": st["server_id"], "sent_at": st["sent_at"], "bytes": len(bundle)}


# --- 发出去以后：公开 issue、导出 -------------------------------------------------------------

ISSUE_URL = "https://github.com/mansicer/MaaPilot/issues/new"
ISSUE_TEMPLATE = "feedback.yml"           # .github/ISSUE_TEMPLATE/feedback.yml（issue 表单）
# 地址最长多少字节。浏览器能打开很长的地址，卡住的是 GitHub 那头：它的前端对请求行有长度上限（一般说是 8 KB 左右，
# 超过就回 414 或者整页打不开），表单里的字也就带不过去。留出约 1 KB 余量（请求行里还有 "GET "、" HTTP/1.1"，
# 浏览器、代理也可能再加东西），取 7000。中文编码后一个字 9 字节，正文大约能放七百来个字；放不下就让 agent 改写成摘要。
MAX_ISSUE_URL = 7000
MAX_TITLE = 200                           # GitHub 的标题最多 256 个字，留点余量
# issue 表单的各栏：(表单里的 id, 正文里的小标题)。agent 写的正文按"### 小标题"分段，每段填进对应的一栏。
# 反馈编号一栏由程序按 <编号> 填（正文里写了也要和它一样）。和 .github/ISSUE_TEMPLATE/feedback.yml 一一对应（测试核对）。
ISSUE_ID_FIELD = ("feedback-id", "反馈编号")
ISSUE_FIELDS = (("problem", "问题和期望"), ("steps", "经过和复现步骤"), ("errors", "错误代码和报错"),
                ("area", "问题出在哪"), ("environment", "版本和环境"), ("notes", "补充说明"))
_HEADING = re.compile(r"^#{2,3}[ \t]+(.+?)[ \t]*#*[ \t]*$")


def _issue_sections(body: str, fid: str) -> dict[str, str]:
    """把 agent 写的正文按"### 小标题"拆成 {表单的 id: 文字}。小标题不认识、第一个小标题前有字、缺"问题和期望" → bad_body。"""
    by_label = {label: key for key, label in ISSUE_FIELDS}
    labels = " / ".join(label for _, label in ISSUE_FIELDS)
    hint = f"正文用 \"### 小标题\" 分段，小标题只能是：{labels}（\"问题和期望\"必须有）"
    out: dict[str, list[str]] = {}
    current: str | None = None
    for line in body.splitlines():
        m = _HEADING.match(line)
        if m:
            name = m.group(1).strip()
            if name == ISSUE_ID_FIELD[1]:
                current = ISSUE_ID_FIELD[0]
            elif name in by_label:
                current = by_label[name]
            else:
                raise CliError("bad_body", f"正文里有不认识的小标题：{name}", exit=BAD_REQUEST, hint=hint)
            if current in out:
                raise CliError("bad_body", f"正文里\"{name}\"写了两次", exit=BAD_REQUEST, hint=hint)
            out[current] = []
            continue
        if current is None:
            if line.strip():
                raise CliError("bad_body", "正文第一个小标题前面有字", exit=BAD_REQUEST, hint=hint)
            continue
        out[current].append(line)
    fields = {k: "\n".join(v).strip() for k, v in out.items()}
    written_id = fields.pop(ISSUE_ID_FIELD[0], "")
    if written_id and written_id != fid:
        raise CliError("bad_body", f"正文里的反馈编号（{written_id}）和这份反馈（{fid}）对不上", exit=BAD_REQUEST,
                       hint="反馈编号一栏程序会自己填，正文里可以不写")
    if not fields.get("problem"):
        raise CliError("bad_body", "正文里没有\"问题和期望\"", exit=BAD_REQUEST, hint=hint)
    return {k: v for k, v in fields.items() if v}


def issue_url(title: str, fields: dict[str, str]) -> str:
    """GitHub 新建 issue 的地址：用 feedback.yml 表单，标题和各栏按表单的 id 预先填好（百分号编码，空格是 %20）。"""
    query = [("template", ISSUE_TEMPLATE), ("title", title)] + list(fields.items())
    return ISSUE_URL + "?" + urllib.parse.urlencode(query, quote_via=urllib.parse.quote, safe="")


def cmd_issue(args) -> dict:
    """发出去以后，给用户另开一个公开 issue 用：脱敏、拼地址。不开浏览器、不连 GitHub，用户自己打开、提交。"""
    d = draft_dir(args.id)
    st = _state(d)
    if st.get("status") != "sent":
        raise CliError("not_sent", "这份反馈还没发出去：公开 issue 要在反馈发出去以后再开", exit=BAD_REQUEST,
                       hint=f"先 maapilot feedback send {args.id}（用户看过、同意后）")
    title = " ".join(_read_text(args.title_file, "issue 标题", MAX_TEXT).split())
    if len(title) > MAX_TITLE:
        raise CliError("too_long", f"issue 标题有 {len(title)} 个字，最多 {MAX_TITLE}", exit=BAD_REQUEST)
    body = _read_text(args.body_file, "issue 正文", MAX_TEXT)
    fields = _issue_sections(body, args.id)
    scrub = Scrubber(st.get("masks") or [])           # 用户为这份反馈指定隐去的字样，issue 里一样隐去
    title = scrub.apply(title)
    fields = {k: scrub.apply(v) for k, v in fields.items()}
    filled = {ISSUE_ID_FIELD[0]: args.id, **fields}  # 编号是结构字段，不过脱敏
    url = issue_url(title, filled)
    fits = len(url.encode()) <= MAX_ISSUE_URL
    labels = dict(ISSUE_FIELDS)
    text = "\n\n".join(f"### {labels[k]}\n\n{v}" for k, v in fields.items())
    out = {"id": args.id, "fits": fits, "url": url if fits else None, "chars": len(url), "limit": MAX_ISSUE_URL,
           "scrubbed": scrub.counts, "not_scrubbed": scrub.skipped, "title": title, "body": text}
    out["hint"] = ("把 title 和 body 原样给用户看（scrubbed 不为空就说程序又隐去了什么），用户同意后把 url 给用户，"
                   "请他用浏览器打开、登录自己的 GitHub 账号后提交" if fits else
                   "太长放不进地址：正文改写成摘要（问题和期望、错误代码、问题出在哪、版本和环境、"
                   "补充说明里写明完整记录在反馈服务器上、开发者凭反馈编号能查到），再跑一次")
    return out


def cmd_export(args) -> dict:
    """把要上传的包（已经脱敏的 bundle/）另存成 zip，草稿和发过的都行。发不出去时用户自己转交给开发者。"""
    d = draft_dir(args.id)
    blob = pack(d)
    out = d / f"{args.id}.zip"                         # 在草稿的文件夹里、bundle/ 外面：不算要上传的内容，丢掉草稿时一起删
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_bytes(blob)
    fs.atomic_replace(tmp, out)
    st = _state(d)
    return {"id": args.id, "status": st.get("status"), "path": common.rel(out), "bytes": len(blob),
            "files": [p.relative_to(d / "bundle").as_posix() for p in bundle_files(d)], "digest": digest(d)}


def register(sub) -> None:
    g = sub.add_parser("feedback", help="用户反馈：起草、给用户看过、用户同意后上传")
    gs = g.add_subparsers(dest="sub", metavar="<子命令>")

    p = gs.add_parser("draft", help="收集、脱敏，存成本机的草稿（不上传）")
    p.add_argument("--text-file", help="用户的反馈原话（UTF-8 文本文件；原话里有引号、$ 这些符号也不怕）")
    p.add_argument("--text", help="用户的反馈原话（短而且没有特殊符号时可以直接写）")
    p.add_argument("--session-file", required=True, help="agent 写的会话经过（UTF-8 文本文件，自己先脱敏）")
    p.add_argument("--harness", required=True, help="agent 所在的 harness（如 Claude Code 桌面版）")
    p.add_argument("--model", required=True, help="agent 的模型（不确定就写\"不确定\"）")
    p.add_argument("--harness-version")
    p.add_argument("--effort", help="思考强度等设置（知道才写）")
    p.add_argument("--category", default="other", help=" / ".join(CATEGORIES))
    p.add_argument("--area", help="问题出在哪（agent 判断）：" + " / ".join(AREAS))
    p.add_argument("--contact", help="用户愿意留的联系方式（用户说了才带；原样上传，不脱敏）")
    p.add_argument("--raw-session-file", help="agent 自己整理的原始会话记录（harness 的会话文件程序读不到时才写；先脱敏）")
    p.add_argument("--no-transcript", action="store_true", help="不从 harness 的会话文件取原始会话记录")
    p.add_argument("--shot", action="append", help="截图（private/ 下的图片：PNG / JPEG；用户同意才带；可以写几次）")
    p.add_argument("--maa-log", action="store_true", help="带上最近一份 MAA 日志的末尾（用户同意才带）")
    p.add_argument("--mask", action="append", help="另外要隐去的字样（至少两个字；可以写几次）")
    p.add_argument("--no-checks", action="store_true", help="不跑环境检查")
    p.set_defaults(func=cmd_draft, command="feedback draft")

    p = gs.add_parser("show", help="草稿的概况；--part 看某一部分的全文")
    p.add_argument("id")
    p.add_argument("--part", help=" / ".join(PART_NAMES))
    p.add_argument("--offset", type=int, default=0)
    p.set_defaults(func=cmd_show, command="feedback show")

    p = gs.add_parser("redact", help="改草稿：再隐去字样、去掉某一部分、换掉文字")
    p.add_argument("id")
    p.add_argument("--mask", action="append")
    p.add_argument("--remove", action="append", help=" / ".join(REMOVABLE))
    p.add_argument("--text-file")
    p.add_argument("--text")
    p.add_argument("--session-file")
    p.add_argument("--raw-session-file")
    p.add_argument("--area", help=" / ".join(AREAS))
    p.set_defaults(func=cmd_redact, command="feedback redact")

    p = gs.add_parser("send", help="上传（用户在对话里同意之后）")
    p.add_argument("id")
    p.add_argument("--digest", required=True, help="给用户看过的那一版的 digest")
    p.set_defaults(func=cmd_send, command="feedback send")

    p = gs.add_parser("list", help="本机的反馈草稿和发过的反馈")
    p.set_defaults(func=cmd_list, command="feedback list")

    p = gs.add_parser("discard", help="丢掉一份没发的草稿")
    p.add_argument("id")
    p.set_defaults(func=cmd_discard, command="feedback discard")

    p = gs.add_parser("issue", help="发出去以后：脱敏 agent 写的标题和正文，拼成 GitHub 新建 issue 的地址（不开浏览器、不连 GitHub）")
    p.add_argument("id")
    p.add_argument("--title-file", required=True, help="issue 标题（UTF-8 文本文件，一行）")
    p.add_argument("--body-file", required=True, help="issue 正文（UTF-8 文本文件，按 \"### 小标题\" 分段）")
    p.set_defaults(func=cmd_issue, command="feedback issue")

    p = gs.add_parser("export", help="把要上传的包另存成 zip（草稿和发过的都行）")
    p.add_argument("id")
    p.set_defaults(func=cmd_export, command="feedback export")
