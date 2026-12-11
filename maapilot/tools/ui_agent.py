"""看板右侧的 agent：在后台起 DSH 的网页版（`dsh web`），看板把它嵌在右侧，用户在看板里直接和 agent 对话、让它干活。

看板左边照旧只读；真正操作游戏的是右侧的 agent，它和在 DSH 桌面版里一样，通过 `maapilot` 命令操作，
锁、货币对账、合成玉和源石要单独问用户这些规矩都照旧（AGENTS.md）。

- 起法：`dsh web --no-open --port 0`，工作目录是项目根目录（DSH 的工作区就是 MaaPilot 项目文件夹）。
  它在输出里打印一行 `dsh web: http://127.0.0.1:<端口>/?token=<口令>`：看板把这个地址交给网页里的 iframe。
  口令只在本机用：DSH 网页版只监听本机（它不许监听所有地址），用局域网地址打开看板的人看不到右侧的 agent。
- 模型：DSH 网页版的配置（`~/.dsh/profiles/web`）里有用户登录好的 DeepSeek 账号就能对话；看板不碰任何凭据。
- 停：看板停止时结束整个 `dsh web` 进程树。
- 没装 DSH、起不来、等不到地址：右侧退回"最近的命令"列表，原因写进 detail。
"""
from __future__ import annotations

import re
import shutil
import subprocess
import threading
import time

from maapilot import paths
from maapilot.oscompat import procs

START_TIMEOUT = 45.0                    # 第一次起 dsh web 要装、编译插件，慢
URL_RE = re.compile(r"dsh web:\s*(http://(?:127\.0\.0\.1|localhost|\[::1\]):\d+/\S*)")


class DshWeb:
    """后台的 `dsh web`。start() 不阻塞；status() 给网页用：{kind, state: starting|ready|failed|off, url, detail}。"""

    def __init__(self, program: str | None = None, cwd=None, spawn=procs.spawn):
        self.program = program if program is not None else shutil.which("dsh")
        self.cwd = cwd or paths.ROOT
        self._spawn = spawn
        self.proc: subprocess.Popen | None = None
        self.url: str | None = None
        self.state = "off" if not self.program else "starting"
        self.detail: str | None = None if self.program else "这台电脑上没找到 DSH（dsh 命令）"
        self._ready = threading.Event()

    def start(self) -> None:
        if not self.program:
            return
        try:
            self.proc = self._spawn([self.program, "web", "--no-open", "--port", "0"], cwd=str(self.cwd),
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
        return {"kind": "dsh", "state": self.state, "url": self.url, "detail": self.detail}

    def stop(self) -> None:
        proc, self.proc = self.proc, None
        if self.state in ("starting", "ready"):
            self.state, self.url = "stopped", None
        if proc is not None and proc.poll() is None:
            procs.kill_tree(proc, grace_s=3)
        deadline = time.monotonic() + 1
        while proc is not None and proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
