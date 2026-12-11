"""读 private/config.yaml（格式见 templates/config.yaml 与 docs/cli.md）。只读；写配置由 setup 里的 agent 用文件工具做。
DEFAULTS 与 templates/config.yaml 保持一致。"""
from __future__ import annotations

import copy
from pathlib import Path

import yaml

from maapilot import paths
from maapilot.cliutil import ENVIRONMENT, BAD_REQUEST, CliError
from maapilot.oscompat import fs

DEFAULTS = {
    "emulator": {"address": None, "adb": "adb"},
    "server": "Official",
    "tools": {"maa": "maa", "claude": "claude", "codex": "codex"},
    "schedule": ["04:40", "16:40"],
    "daily": {"tasks": ["startup", "recruit", "infrast", "mall", "annihilation", "award"],
              "default_stage": "1-7", "params": {}, "task_timeout_min": 90},
    "game": {"accept_terms": None},
    "feedback": {"enabled": True},
    "ui": {"agent_patches": []},
}

# v0.1 的设置（定时叫起无头 agent、系统定时的开关）：写了就忽略，doctor 的 agent_config 提示可以删
LEGACY_KEYS = ("agent", "schedule_options")
LEGACY_DAILY_KEYS = ("agent_timeout_min", "recovery_timeout_min")


def exists() -> bool:
    return paths.CONFIG.exists()


def load(path: Path | None = None) -> dict:
    """config.yaml 合并默认值后的内容。文件不存在 → CliError(ENVIRONMENT)；YAML 写错 → CliError(BAD_REQUEST)。"""
    p = path or paths.CONFIG
    if not p.exists():
        raise CliError("no_config", "还没有配置文件 private/config.yaml", hint="先完成 setup", exit=ENVIRONMENT)
    try:
        raw = yaml.safe_load(fs.read_text_utf8(p)) or {}
    except fs.BadEncoding as e:                     # Windows 记事本"ANSI"存的（GBK 等）
        raise CliError("invalid_config", str(e), hint="用编辑器另存为 UTF-8",
                       exit=BAD_REQUEST) from None
    except yaml.YAMLError as e:
        raise CliError("invalid_config", f"config.yaml 写错了：{e}", exit=BAD_REQUEST) from None
    if not isinstance(raw, dict):
        raise CliError("invalid_config", "config.yaml 顶层应是映射", exit=BAD_REQUEST)
    cfg = _merge(DEFAULTS, raw)
    check_server(cfg.get("server"))
    check_feedback(raw.get("feedback"))
    return cfg


def raw(path: Path | None = None) -> dict | None:
    """config.yaml 原样的内容（不合并默认值）；没有、读不了 → None。"""
    p = path or paths.CONFIG
    try:
        d = yaml.safe_load(fs.read_text_utf8(p)) or {}
    except (OSError, fs.BadEncoding, yaml.YAMLError):
        return None
    return d if isinstance(d, dict) else None


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)                       # 不让调用方改到 DEFAULTS
    for k, v in over.items():
        out[k] = _merge(base[k], v) if isinstance(base.get(k), dict) and isinstance(v, dict) else v
    return out


def connection():
    """配置里的模拟器连接（maapilot.crew.device.Connection）；没填地址 → CliError(ENVIRONMENT)。"""
    from maapilot.crew.device import Connection
    cfg = load()
    emu = cfg.get("emulator") or {}
    if not emu.get("address"):
        raise CliError("no_emulator", "config.yaml 里没有模拟器地址（emulator.address）",
                       hint="跑 maapilot doctor 找地址，或重新做 setup", exit=ENVIRONMENT)
    return Connection(address=str(emu["address"]), adb=adb_path(cfg))


# --- 由 server 推出的值 -------------------------------------------------------------

# 支持的服务器：国服两个渠道（同一个游戏内容，账号和安装包不同）。别的服（PACKAGES 里其余的）只认得出来、不支持：
# 公告日程、商店兑换、作业、游戏数据表都按国服做的，写进配置就拒绝，不让它半能用。
SUPPORTED_SERVERS = ("Official", "Bilibili")
SERVER_NAMES = {"Official": "官服", "Bilibili": "B 服", "YoStarEN": "国际服（英语）", "YoStarJP": "日服", "YoStarKR": "韩服",
                "txwy": "繁中服"}

# 游戏包名（doctor 查前台、认装着的是哪个服用；不支持的服也列着，好告诉用户装的是什么）
PACKAGES = {
    "Official": "com.hypergryph.arknights",
    "Bilibili": "com.hypergryph.arknights.bilibili",
    "YoStarEN": "com.YoStarEN.Arknights",
    "YoStarJP": "com.YoStarJP.Arknights",
    "YoStarKR": "com.YoStarKR.Arknights",
    "txwy": "tw.txwy.and.arknights",
}
# 企鹅物流的服务器代码
PENGUIN = {"Official": "CN", "Bilibili": "CN", "txwy": "CN", "YoStarEN": "US", "YoStarJP": "JP", "YoStarKR": "KR"}


def check_server(srv) -> None:
    """config.yaml 的 server 不是支持的服务器 → CliError(BAD_REQUEST)。没写（None、空）用默认的官服。"""
    if srv is None or srv == "" or srv in SUPPORTED_SERVERS:
        return
    ok = "、".join(f"{s}（{SERVER_NAMES[s]}）" for s in SUPPORTED_SERVERS)
    if srv in PACKAGES:
        raise CliError("unsupported_server", f"config.yaml 的 server 是 {srv}（{SERVER_NAMES[srv]}）：MaaPilot 目前只支持国服",
                       hint=f"只能写 {ok}；别的服还用不了，告诉用户", exit=BAD_REQUEST)
    raise CliError("unsupported_server", f"config.yaml 的 server 写的是 {srv!r}，认不出是哪个服",
                   hint=f"只能写 {ok}（注意大小写）", exit=BAD_REQUEST)


def load_or_defaults() -> dict:
    """能读就读 config.yaml，读不了（没有、写错）就用默认值。给不碰模拟器的查询用（数据、计算）。"""
    try:
        return load()
    except CliError:
        return _merge(DEFAULTS, {})


def server(cfg: dict | None = None) -> str:
    cfg = cfg if cfg is not None else load_or_defaults()
    return str(cfg.get("server") or "Official")


def penguin_server(cfg: dict | None = None) -> str:
    return PENGUIN.get(server(cfg), "CN")


def package(cfg: dict | None = None) -> str:
    return PACKAGES.get(server(cfg), PACKAGES["Official"])


def tool(name: str, cfg: dict | None = None) -> str:
    """tools.<name>（maa / claude / codex）：定时任务里 PATH 很短，setup 写绝对路径。
    maa 写的是程序名（模板默认）时，项目 .tools 里装了（maapilot tools install）就用装好的（见 maapilot.toolchain）。"""
    from maapilot import toolchain
    cfg = cfg if cfg is not None else load_or_defaults()
    configured = str((cfg.get("tools") or {}).get(name) or name)
    return toolchain.resolve(configured, name) if name in toolchain.DIRS else configured


def adb_path(cfg: dict | None = None) -> str:
    """emulator.adb：写了路径就用它；写的是 adb（模板默认）或没写 → 项目 .tools 里装了就用装好的，没有再在 PATH 上找。"""
    from maapilot import toolchain
    cfg = cfg if cfg is not None else load_or_defaults()
    return toolchain.resolve((cfg.get("emulator") or {}).get("adb"), "adb")


def accept_terms(cfg: dict | None = None) -> bool | None:
    """game.accept_terms：游戏更新后弹出用户协议 / 隐私政策更新时，agent 能不能直接点同意。
    None（默认）= 还没问过用户，每次都问；True = 可以直接点同意；False = 每次都问。写成别的值当作 None。"""
    cfg = cfg if cfg is not None else load_or_defaults()
    v = (cfg.get("game") or {}).get("accept_terms") if isinstance(cfg.get("game"), dict) else None
    return v if isinstance(v, bool) else None


def check_feedback(v) -> None:
    """config.yaml 的 feedback：没写、或 `{enabled: true/false}`；别的写法 → CliError(BAD_REQUEST)。"""
    if v is None:
        return
    if not isinstance(v, dict) or not isinstance(v.get("enabled", True), bool) or set(v) - {"enabled"}:
        raise CliError("invalid_config", f"config.yaml 的 feedback 写的是 {v!r}，只能是 {{enabled: true}} 或 {{enabled: false}}",
                       hint="改成 feedback: { enabled: false }（关掉反馈）或删掉这一项", exit=BAD_REQUEST)


def feedback_enabled() -> bool:
    """feedback.enabled：用户关掉了反馈 → False（`feedback draft / send` 拒绝，agent 不再提反馈）。
    只看这一项（配置别处写错不影响它）；没有配置文件、没写 → True。这一项写错 → CliError(BAD_REQUEST)。"""
    d = raw()
    v = d.get("feedback") if d else None
    check_feedback(v)
    return v is None or v.get("enabled", True) is not False
