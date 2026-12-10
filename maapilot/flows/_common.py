"""flows 共用：命令记录（private/log/<日期>.jsonl）、快捷操作的执行外壳。"""
from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path

from maapilot import cliutil, paths
from maapilot.cliutil import BAD_REQUEST, ENVIRONMENT, FAILED, CliError


def now() -> datetime:
    return datetime.now().astimezone()


def rel(p) -> str | None:
    """给输出用的路径：在仓库里的写成相对仓库根目录的，其余原样。"""
    if p is None:
        return None
    p = Path(p)
    try:
        return str(p.resolve().relative_to(paths.ROOT))
    except ValueError:
        return str(p)


def journal(command: str, args: dict, ok: bool, exit: int, duration_s: float, **extra) -> None:
    """碰模拟器的命令结束时在 private/log/<日期>.jsonl 追加一行（同 tools.common.record）。写不了不影响命令本身。"""
    from maapilot.tools import common
    common.record(command, args, ok=ok, exit=exit, duration_s=duration_s, **extra)


def game_data_error(e: Exception) -> CliError:
    return CliError("no_game_data", f"读不到游戏数据：{e}", hint="maapilot data sync（或 doctor --fix）",
                    exit=ENVIRONMENT)


def check_operator(name: str) -> dict:
    """干员名 → 游戏数据条目；认不出 → 退出码 2 unknown_name。"""
    from maapilot.knowledge import gamedata
    try:
        ops = gamedata.operators()
    except (OSError, ValueError) as e:
        raise game_data_error(e) from None
    if name not in ops:
        near = [n for n in ops if name and (name in n or n in name)][:5]
        raise CliError("unknown_name", f"认不出干员「{name}」", hint="用游戏里的中文全名", exit=BAD_REQUEST,
                       data={"suggestions": near})
    return ops[name]


def depot_names() -> dict[str, int]:
    """state depot 快照 → {中文名: 数量}；没有快照 → 退出码 2 no_snapshot。"""
    from maapilot.knowledge.items import display_name
    p = paths.STATE / "depot.json"
    try:
        snap = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise CliError("no_snapshot", "没有仓库快照，算不了要合成什么", hint="先 maapilot state depot",
                       exit=BAD_REQUEST) from None
    return {display_name(str(k)): int(v) for k, v in (snap.get("items") or {}).items()}


class Progress:
    """快捷操作做到哪一步（失败时放进 data.stage），做成了什么（data.done）。"""

    def __init__(self, stage: str = "开始"):
        self.stage = stage
        self.done: list = []


def _shortcut_hint(code: str, e: BaseException) -> str:
    """快捷操作失败时给 agent 的下一步。核对不了（名字读不出）和开错 / 选错分开说：读不出时可能其实是对的。"""
    if code == "wrong_operator":
        what = ("干员页上的名字没读出来，核对不了是不是这位" if getattr(e, "opened", None) is None
                else "打开的不是这位干员")
        if getattr(e, "back_ok", None) is False:     # 按了返回但没看到干员列表
            return (f"{what}；按了返回，但没能确认已经退回干员列表，什么都没点："
                    "先 screen shot 看停在哪，回到干员列表再找这位干员")
        if getattr(e, "opened", None) is None:
            return f"{what}，已经退回干员列表、什么都没点：看 shot，在界面上自己找到这位干员、确认是他再做"
        return f"{what}，已经退回干员列表、什么都没点：看 shot，在界面上自己找到这位干员再做"
    if code == "wrong_formula":
        if getattr(e, "selected", None) is None:
            return ("加工站正中的成品名没读出来，核对不了选中的是不是这个配方，还没点开始加工、什么都没花："
                    "看 shot，在界面上确认选的是这个配方再做")
        return "选中的不是这个配方，还没点开始加工、什么都没花：看 shot，在界面上自己选对配方再做"
    return "快捷操作没做完：先 screen shot 看看停在哪，再在界面上接着做"


def run_shortcut(command: str, args: dict, shot_name: str, body, *, needs_game: bool = True) -> dict:
    """拿锁 → 连模拟器（needs_game 时）→ body(g, progress) → 返回 data。
    body 抛出的非 CliError 异常 → 退出码 1 shortcut_failed，data 带 stage / shot / done（异常上的 reached、made 等也带上）。"""
    from maapilot.tools.log_summary import summarize
    t0 = time.monotonic()
    code = 0
    err: dict = {}
    try:
        with cliutil.device(command):
            pr = Progress()
            g = None
            if needs_game:
                from maapilot.crew.core import Game
                try:
                    g = Game()
                except Exception as e:                  # noqa: BLE001 - 连不上模拟器是环境问题
                    raise CliError("device_failed", f"连不上模拟器：{e}", hint="maapilot doctor",
                                   exit=ENVIRONMENT) from None
            try:
                data = body(g, pr)
                err = {"result": summarize(command, data)}
                return data
            except CliError:
                raise
            except Exception as e:                      # noqa: BLE001 - 快捷操作失败都交给 agent 在界面上做
                shot = getattr(e, "shot", None)
                if shot is None and g is not None:
                    try:
                        shot = g.save(shot_name)
                    except Exception:                   # noqa: BLE001
                        shot = None
                data = {"stage": pr.stage, "shot": rel(shot), "done": pr.done or None}
                for k in ("reached", "made", "pending", "switched", "restored", "original", "original_count",
                          "balance", "opened", "selected", "back_ok"):
                    if getattr(e, k, None) is not None:
                        data[k] = getattr(e, k)
                code = getattr(e, "error_code", None) or "shortcut_failed"
                hint = _shortcut_hint(code, e)
                raise CliError(code, f"{type(e).__name__}: {e}" if not str(e) else str(e),
                               hint=hint, exit=FAILED, data=data) from e
    except CliError as e:
        code = e.exit
        err = {"error": e.code, "message": e.message, "stage": (e.data or {}).get("stage") if isinstance(e.data, dict) else None,
               "result": summarize(command, e.data)}
        raise
    finally:
        journal(command, args, code == 0, code, time.monotonic() - t0, **err)   # 失败原因也记下（以后排查不用翻对话）
