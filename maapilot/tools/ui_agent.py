"""看板右侧的 agent：在后台起 DSH 的网页版（`dsh web`），看板把它嵌在右侧，用户在看板里直接和 agent 对话、让它干活。

看板左边照旧只读；真正操作游戏的是右侧的 agent，它和在 DSH 桌面版里一样，通过 `maapilot` 命令操作，
锁、货币对账、合成玉和源石要单独问用户这些规矩都照旧（AGENTS.md）。

- 起法：`dsh --profile web [--patch <配置层>…] --no-open --port <固定端口>`，工作目录是项目根目录（DSH 的工作区就是 MaaPilot 项目文件夹）。
  端口固定（默认 8791）是为了接上上次的对话：DSH 网页版把"当前打开的是哪个对话"记在浏览器里，
  浏览器按端口分开存，端口一变就记不住、每次都从新对话开始。固定端口被占用时这次换随机端口，note 里写明。
  它在输出里打印一行 `dsh web: http://127.0.0.1:<端口>/?token=<口令>`：看板把这个地址交给网页里的 iframe。
  口令只在本机用：DSH 网页版只监听本机（它不许监听所有地址），用局域网地址打开看板的人看不到右侧的 agent。
- 模型：DSH 网页版的配置（`~/.dsh/profiles/web`）里有用户登录好的 DeepSeek 账号就能对话；看板不碰任何凭据。
  用户平时的 DSH 网页版如果用 `--patch` 叠了别的配置层（自己的模型中转、默认模型），看板按 config.yaml 的
  `ui.agent_patches`（或 `--agent-patch`）同样叠上，看板里的 DSH 才有那些模型；密钥照旧由 DSH 自己从它的 .env 读。
- 停：看板停止时结束整个 `dsh web` 进程树。
- 没装 DSH、起不来、等不到地址：右侧退回"最近的命令"列表，原因写进 detail。
"""
from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

from maapilot import paths
from maapilot.oscompat import procs

DEFAULT_PORT = 8791                     # 看板默认 8790，DSH 紧挨着
START_TIMEOUT = 45.0                    # 第一次起 dsh web 要装、编译插件，慢
URL_RE = re.compile(r"dsh web:\s*(http://(?:127\.0\.0\.1|localhost|\[::1\]):\d+/\S*)")


class DshWeb:
    """后台的 `dsh web`。start() 不阻塞；status() 给网页用：{kind, state: starting|ready|failed|off, url, detail}。"""

    def __init__(self, program: str | None = None, cwd=None, spawn=procs.spawn, port: int = DEFAULT_PORT,
                 patches=()):
        self.program = program if program is not None else shutil.which("dsh")
        self.cwd = cwd or paths.ROOT
        self._spawn = spawn
        self.port = port
        self.patches = [Path(os.path.expanduser(str(p))) for p in patches]
        self.note: str | None = None
        self.proc: subprocess.Popen | None = None
        self.url: str | None = None
        self.state = "off" if not self.program else "starting"
        self.detail: str | None = None if self.program else "这台电脑上没找到 DSH（dsh 命令）"
        self._ready = threading.Event()

    def start(self) -> None:
        if not self.program:
            return
        notes = []
        port = self.port
        if port and not port_free(port):
            notes.append(f"端口 {port} 被占用，DSH 这次用了随机端口，上次打开的对话不会自动接上")
            port = 0
        # `dsh --profile web`（= `dsh web`）；启动器的选项（--patch）要写在网页版自己的选项（--no-open、--port）前面
        argv = [self.program, "--profile", "web"]
        for p in self.patches:
            if p.is_file():
                argv += ["--patch", str(p)]
            else:
                notes.append(f"没找到 DSH 配置层 {p}，这次没叠上（里面加的模型用不了）")
        argv += ["--no-open", "--port", str(port)]
        self.note = "；".join(notes) or None
        try:
            self.proc = self._spawn(argv, cwd=str(self.cwd),
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        except OSError as e:
            self._fail(f"DSH 起不来：{e}")
            return
        threading.Thread(target=self._read, name="ui-dsh-out", daemon=True).start()
        threading.Thread(target=self._watch, name="ui-dsh-wait", daemon=True).start()

    def _read(self) -> None:
        """读 dsh web 的输出：找到地址就记下；之后接着读（不读的话管道满了它会卡住），只留最后一行当出错原因。"""
        assert self.proc is not None and self.proc.stdout is not None
        last = ""
        for line in self.proc.stdout:
            line = line.strip()
            if not line:
                continue
            m = URL_RE.search(line)
            if m and self.url is None:
                self.url, self.state, self.detail = m.group(1), "ready", None
                self._ready.set()
            elif not m:
                last = line
        if self.state != "stopped":
            self._fail(f"DSH 退出了{('：' + last[:200]) if last else ''}")

    def _watch(self) -> None:
        if not self._ready.wait(START_TIMEOUT) and self.state == "starting":
            self._fail(f"{int(START_TIMEOUT)} 秒内没等到 DSH 网页版的地址")
            self.stop()

    def _fail(self, detail: str) -> None:
        if self.state in ("starting", "ready"):
            self.state, self.url, self.detail = "failed", None, detail
            self._ready.set()

    def wait(self, timeout: float) -> bool:
        return self._ready.wait(timeout)

    def status(self) -> dict:
        return {"kind": "dsh", "state": self.state, "url": self.url, "detail": self.detail, "note": self.note}

    def stop(self) -> None:
        proc, self.proc = self.proc, None
        if self.state in ("starting", "ready"):
            self.state, self.url = "stopped", None
        if proc is not None and proc.poll() is None:
            procs.kill_tree(proc, grace_s=3)
        deadline = time.monotonic() + 1
        while proc is not None and proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)


def port_free(port: int, host: str = "127.0.0.1") -> bool:
    """本机这个端口现在能不能监听（上次没关干净的 dsh web 还占着时为 False）。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True
