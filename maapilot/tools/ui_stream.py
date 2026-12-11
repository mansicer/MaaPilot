"""看板的视频流：用 scrcpy 的服务端在模拟器里把画面编成 H.264，原样转给网页（网页用浏览器的 WebCodecs 解码）。

为什么是 scrcpy：任何安卓模拟器都能用（不像 MuMu 的截图接口只认 MuMu），能限帧率。12-11 MuMu 实测（只有软件编码器）：
每秒 10 帧模拟器多用约 0.12 个核；30 帧约 0.47 个核；安卓自带的 screenrecord 不能限帧率，60 帧约 0.85 个核，断开后设备上的进程还留着。

只读：不开 scrcpy 的控制通道（control=false），不开声音，不点亮屏幕（power_on=false）。一位观看者一路流（scid 各不相同），
观看者断开 → 关掉 socket，设备上的服务端自己退出；再杀掉本机的 adb 进程、删掉端口转发。

scrcpy 服务端（Apache-2.0）不随 MaaPilot 发：第一次用时从 scrcpy 的 GitHub 发布页下载到 `.tools/scrcpy/`，
和这里写死的 sha256、大小对过才用。服务端启动后会删掉设备上的自己，所以每路流开始前都推一次（约 70 万字节，本机推几毫秒）。
"""
from __future__ import annotations

import secrets
import socket
import subprocess
import threading
import time
from pathlib import Path

from maapilot import checksum, toolchain
from maapilot.oscompat import fs, procs

SCRCPY_VERSION = "5.0.1"
SCRCPY_URL = f"https://github.com/Genymobile/scrcpy/releases/download/v{SCRCPY_VERSION}/scrcpy-server-v{SCRCPY_VERSION}"
SCRCPY_SHA256 = "764eb6f79811d5211fe9df341120882ba9994c7a61b897d7bf3fb662e53bc536"   # 发布页的 SHA256SUMS.txt
SCRCPY_SIZE = 733930
DEVICE_JAR = "/data/local/tmp/scrcpy-server.jar"

FPS = 10
BIT_RATE = 2_000_000
MAX_SIZE = 1280                        # 长边，和参考坐标系一样大
MAX_VIEWERS = 3                        # 每位观看者各占一份编码（MuMu 每路约 0.12 个核）
CONNECT_TIMEOUT = 8.0                  # 服务端起来、送出第一段数据最多等这么久
ADB_TIMEOUT = 15.0


class StreamError(RuntimeError):
    pass


def jar_path() -> Path:
    return toolchain.tools_dir() / "scrcpy" / f"scrcpy-server-v{SCRCPY_VERSION}"


def ensure_jar(fetch=toolchain.download) -> Path:
    """本机的 scrcpy 服务端：有且对得上 → 直接用；没有 → 下载、核对后放好。下载、核对失败抛 StreamError（不留坏文件）。"""
    p = jar_path()
    if p.is_file():
        try:
            checksum.check_file(p, SCRCPY_SHA256, SCRCPY_SIZE)
            return p
        except checksum.Mismatch:
            p.unlink(missing_ok=True)
    p.parent.mkdir(parents=True, exist_ok=True)
    part = p.with_name(p.name + ".part")
    try:
        fetch(SCRCPY_URL, part)
        checksum.check_file(part, SCRCPY_SHA256, SCRCPY_SIZE)
        fs.atomic_replace(part, p)
    except Exception as e:                              # noqa: BLE001 - 网络、核对失败：看板退回截图
        part.unlink(missing_ok=True)
        raise StreamError(f"取不到 scrcpy 服务端：{getattr(e, 'message', None) or e}") from None
    return p


def _adb(conn, *args: str, timeout: float = ADB_TIMEOUT) -> str:
    r = procs.run_text([conn.adb, "-s", conn.address, *args], timeout=timeout)
    if r.returncode != 0:
        raise StreamError(f"adb {args[0]} 失败：{(r.stderr or r.stdout or '').strip()[:200]}")
    return r.stdout or ""


def server_args(scid: str, fps: int, bit_rate: int, max_size: int) -> list[str]:
    return ["CLASSPATH=" + DEVICE_JAR, "app_process", "/", "com.genymobile.scrcpy.Server", SCRCPY_VERSION,
            f"scid={scid}", "tunnel_forward=true", "control=false", "audio=false", "power_on=false",
            "raw_stream=true", "video_codec=h264", f"max_fps={fps}", f"video_bit_rate={bit_rate}",
            f"max_size={max_size}", "log_level=warn"]


class Session:
    """一路视频流。iter_chunks() 给出 H.264（Annex B）字节；close() 收拾设备和本机两边。"""

    def __init__(self, conn, jar: Path, fps: int, bit_rate: int, max_size: int):
        self.conn = conn
        self.scid = f"{secrets.randbits(31):08x}"
        self.port: int | None = None
        self.proc: subprocess.Popen | None = None
        self.sock: socket.socket | None = None
        self._first = b""
        try:
            _adb(conn, "push", str(jar), DEVICE_JAR)
            self.port = int(_adb(conn, "forward", "tcp:0", f"localabstract:scrcpy_{self.scid}").strip())
            self.proc = procs.spawn([conn.adb, "-s", conn.address, "shell", *server_args(self.scid, fps, bit_rate, max_size)],
                                    group=False, text=False, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)
            self._connect()
        except BaseException:
            self.close()
            raise

    def _connect(self) -> None:
        """adb forward 在服务端监听前就接受连接、随即断开：读到第一段数据才算连上。"""
        deadline = time.monotonic() + CONNECT_TIMEOUT
        while time.monotonic() < deadline:
            if self.proc is not None and self.proc.poll() is not None:
                raise StreamError("scrcpy 服务端在模拟器上没起来")
            s = None
            try:
                s = socket.create_connection(("127.0.0.1", self.port), timeout=2)
                s.settimeout(max(0.5, deadline - time.monotonic()))
                first = s.recv(65536)
                if first:
                    s.settimeout(None)
                    self.sock, self._first = s, first
                    return
            except OSError:
                pass
            if s is not None:
                s.close()
            time.sleep(0.15)
        raise StreamError("等不到 scrcpy 的画面")

    def iter_chunks(self):
        if self._first:
            yield self._first
            self._first = b""
        while self.sock is not None:
            chunk = self.sock.recv(65536)
            if not chunk:
                return
            yield chunk

    def close(self) -> None:
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None
        if self.proc is not None:
            if self.proc.poll() is None:
                self.proc.kill()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            self.proc = None
        if self.port is not None:
            try:
                _adb(self.conn, "forward", "--remove", f"tcp:{self.port}", timeout=5)
            except (StreamError, OSError, subprocess.TimeoutExpired):
                pass
            self.port = None


class Streamer:
    """看板的视频流入口：准备好服务端（后台下载）、限制同时观看人数、报告状态。conn：() → Connection。"""

    def __init__(self, conn, *, fps: int = FPS, bit_rate: int = BIT_RATE, max_size: int = MAX_SIZE,
                 fetch=toolchain.download, session=Session):
        self._conn = conn
        self.fps, self.bit_rate, self.max_size = fps, bit_rate, max_size
        self._fetch, self._session = fetch, session
        self.jar: Path | None = None
        self.detail: str | None = None
        self.viewers = 0
        self._sessions: set = set()
        self._lock = threading.Lock()

    def prepare(self) -> None:
        """后台线程里调：把服务端准备好（可能要下载）。失败只记下原因，看板照样用截图。"""
        try:
            self.jar = ensure_jar(self._fetch)
            self.detail = None
        except StreamError as e:
            self.detail = str(e)

    def status(self) -> dict:
        return {"ready": self.jar is not None, "viewers": self.viewers, "fps": self.fps, "detail": self.detail}

    def open(self) -> Session:
        with self._lock:
            if self.jar is None:
                raise StreamError(self.detail or "scrcpy 服务端还没准备好")
            if self.viewers >= MAX_VIEWERS:
                raise StreamError(f"同时看视频流的最多 {MAX_VIEWERS} 个")
            self.viewers += 1
        try:
            s = self._session(self._conn(), self.jar, self.fps, self.bit_rate, self.max_size)
        except BaseException as e:
            with self._lock:
                self.viewers -= 1
            if isinstance(e, StreamError):
                self.detail = str(e)
            raise
        with self._lock:
            self._sessions.add(s)
        self.detail = None
        return s

    def release(self, s: Session) -> None:
        s.close()
        with self._lock:
            if s in self._sessions:
                self._sessions.discard(s)
                self.viewers -= 1

    def close_all(self) -> None:
        """看板停止时：把还开着的流都关掉（不然设备上的服务端要等本机进程退出才走）。"""
        with self._lock:
            sessions = list(self._sessions)
        for s in sessions:
            self.release(s)
