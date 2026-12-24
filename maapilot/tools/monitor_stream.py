"""看板的视频流：用 scrcpy 的服务端在模拟器里把画面编成 H.264，一帧一帧转给网页（网页用浏览器的 WebCodecs 解码）。

为什么是 scrcpy：任何安卓模拟器都能用（不像 MuMu 的截图接口只认 MuMu），能限帧率。12-11 MuMu 实测（只有软件编码器）：
每秒 10 帧模拟器多用约 0.12 个核；30 帧约 0.47 个核；安卓自带的 screenrecord 不能限帧率，60 帧约 0.85 个核，断开后设备上的进程还留着。

只读：不开 scrcpy 的控制通道（control=false），不开声音，不点亮屏幕（power_on=false）。

所有观看者共用一路编码（Streamer）：模拟器里只编一份，读出来的每一帧分发给每位观看者。
新观看者要从关键帧开始解码；MuMu 的软件编码器只在开头给一个关键帧（设 i-frame-interval 也不理，12-11 实测），所以：
上一个关键帧以来的帧不多（REPLAY_MAX 以内）→ 补发这一段，马上出画面；多了 → 让编码重来一遍（新的一路以关键帧开头，
大家一起接上，正在看的人顿一下）。没人看了 → 关掉这一路：设备上的服务端自己退出；再杀掉本机的 adb 进程、删掉端口转发。
每帧前带 scrcpy 的帧头（send_frame_meta），一帧收完就转出去，不用等下一帧开头才知道这一帧完了。
给网页的格式：每帧 [4 字节长度][1 字节种类：0 配置（SPS/PPS）、1 关键帧、2 普通帧][H.264 Annex B 数据]。
不会卡死、不会漏：模拟器那边 STALL_TIMEOUT 秒没数据（scrcpy 画面不动也每 0.1 秒重发一帧）就当断了；
看板被强制结束、来不及删的端口转发，下次看板起来时按 scid 里记的进程号认出来删掉（sweep_forwards）。

scrcpy 服务端（Apache-2.0）不随 MaaPilot 发：第一次用时从 scrcpy 的 GitHub 发布页下载到 `.tools/scrcpy/`，
和这里写死的 sha256、大小对过才用。服务端启动后会删掉设备上的自己，所以每路流开始前都推一次（约 70 万字节，本机推几毫秒）。
"""
from __future__ import annotations

import itertools
import os
import queue
import socket
import struct
import subprocess
import threading
import time
from pathlib import Path
from typing import Literal

from maapilot import checksum, toolchain
from maapilot.oscompat import fs, procs

SCRCPY_VERSION = "5.0.1"
SCRCPY_URL = f"https://github.com/Genymobile/scrcpy/releases/download/v{SCRCPY_VERSION}/scrcpy-server-v{SCRCPY_VERSION}"
SCRCPY_SHA256 = "764eb6f79811d5211fe9df341120882ba9994c7a61b897d7bf3fb662e53bc536"   # 发布页的 SHA256SUMS.txt
SCRCPY_SIZE = 733930
DEVICE_JAR = "/data/local/tmp/scrcpy-server.jar"

FPS = 30                               # 12-11 用户定的默认；MuMu 软件编码约多用 0.47 个核
BIT_RATE = 2_000_000
MAX_SIZE = 1280                        # 长边，和参考坐标系一样大
MAX_VIEWERS = 16                       # 大家共用一路编码；这个上限只防线程开太多
REPLAY_MAX = 150                       # 新观看者：上一个关键帧以来不超过这么多帧（30 帧约 5 秒）就补发，多了让编码重来
QUEUE_MAX = 90                         # 一位观看者积压这么多实时帧（约 3 秒，不含补发）还没写出去 → 断开它（网页 10 秒后重连）
CONNECT_TIMEOUT = 8.0                  # 服务端起来、送出第一段数据最多等这么久
STALL_TIMEOUT = 5.0                    # 连上以后这么久收不到数据 → 当作断了（画面不动时 scrcpy 也每 0.1 秒重发一帧）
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


_PID_BITS, _SEQ_BITS = 27, 4               # scid 是 31 位十六进制：高 27 位放看板的进程号，低 4 位是这个进程里的序号
_seq = itertools.count()


def make_scid(pid: int | None = None) -> str:
    """这一路流在设备上的名字（scrcpy_<scid>）。带上进程号，看板被强制结束后留下的端口转发才认得出是谁的；
    进程号太大放不下 → 记 0（认不出，就不清）。"""
    pid = os.getpid() if pid is None else pid
    owner = pid if 0 < pid < (1 << _PID_BITS) else 0
    return f"{owner << _SEQ_BITS | next(_seq) % (1 << _SEQ_BITS):08x}"


def scid_owner(scid: str) -> int:
    return int(scid, 16) >> _SEQ_BITS


def sweep_forwards(conn, alive=procs.pid_alive) -> int:
    """删掉这台设备上、开它的看板进程已经不在了的 scrcpy 端口转发（看板被强制结束时来不及删）。返回删了几条。"""
    removed = 0
    for line in _adb(conn, "forward", "--list", timeout=5).splitlines():
        parts = line.split()
        if len(parts) != 3 or parts[0] != conn.address or not parts[2].startswith("localabstract:scrcpy_"):
            continue
        try:
            owner = scid_owner(parts[2].removeprefix("localabstract:scrcpy_"))
        except ValueError:
            continue
        if owner == 0 or owner == os.getpid() or alive(owner):
            continue
        try:
            _adb(conn, "forward", "--remove", parts[1], timeout=5)
            removed += 1
        except (StreamError, OSError, subprocess.TimeoutExpired):
            pass
    return removed


def server_args(scid: str, fps: int, bit_rate: int, max_size: int) -> list[str]:
    return ["CLASSPATH=" + DEVICE_JAR, "app_process", "/", "com.genymobile.scrcpy.Server", SCRCPY_VERSION,
            f"scid={scid}", "tunnel_forward=true", "control=false", "audio=false", "power_on=false",
            "send_device_meta=false", "send_dummy_byte=false", "send_frame_meta=true",
            "video_codec=h264", f"max_fps={fps}", f"video_bit_rate={bit_rate}",
            f"max_size={max_size}", "log_level=warn"]


CONFIG, KEY, DELTA = 0, 1, 2              # 帧的种类（给网页的帧头里也是这三个数）
_SESSION, _CONFIG_FLAG, _KEY_FLAG = 1 << 63, 1 << 62, 1 << 61   # scrcpy 帧头 8 字节里的标志位


def frame(kind: int, data: bytes) -> bytes:
    """给网页的一帧：[4 字节长度][1 字节种类][数据]。"""
    return struct.pack(">IB", len(data), kind) + data


class Session:
    """模拟器上的一路编码。iter_packets() 给出 (种类, H.264 Annex B 数据)；close() 收拾设备和本机两边。"""

    def __init__(self, conn, jar: Path, fps: int, bit_rate: int, max_size: int):
        self.conn = conn
        self.scid = make_scid()
        self.port: int | None = None
        self.proc: subprocess.Popen | None = None
        self.sock: socket.socket | None = None
        self._first = b""
        self._buf = bytearray()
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
                    s.settimeout(STALL_TIMEOUT)
                    self.sock, self._first = s, first
                    return
            except OSError:
                pass
            if s is not None:
                s.close()
            time.sleep(0.15)
        raise StreamError("等不到 scrcpy 的画面")

    def _read(self, n: int) -> bytes | None:
        """正好读 n 字节；断了、或 STALL_TIMEOUT 秒没数据（模拟器那边没声音地断了）→ None。"""
        while len(self._buf) < n:
            if self.sock is None:
                return None
            try:
                chunk = self.sock.recv(max(65536, n - len(self._buf)))
            except OSError:                             # 超时、被关掉
                return None
            if not chunk:
                return None
            self._buf += chunk
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def iter_packets(self):
        """scrcpy 的流：4 字节编码名（h264），然后一个个 12 字节帧头：
        会话包（最高位，后面 8 字节是宽高，分辨率变了会再来一个）或者 [8 字节时间和标志][4 字节长度] + 数据。"""
        self._buf = bytearray(self._first)
        self._first = b""
        if self._read(4) is None:
            return
        while True:
            head = self._read(12)
            if head is None:
                return
            flags = int.from_bytes(head[:8], "big")
            if flags & _SESSION:
                continue
            data = self._read(int.from_bytes(head[8:], "big"))
            if data is None:
                return
            yield (CONFIG if flags & _CONFIG_FLAG else KEY if flags & _KEY_FLAG else DELTA), data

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


class Viewer:
    """一位观看者：要写给网页的帧排在 q 里；None 表示这路结束了。"""

    def __init__(self):
        self.q: queue.Queue = queue.Queue()
        self.live_sent = 0                  # 已入队的实时帧总数，只需数到 QUEUE_MAX


class Streamer:
    """看板的视频流：准备好服务端（后台下载）；第一位观看者来了开一路编码，读出来的帧分给每位观看者；没人看了就关掉。
    conn：() → Connection。"""

    def __init__(self, conn, *, fps: int = FPS, bit_rate: int = BIT_RATE, max_size: int = MAX_SIZE,
                 fetch=toolchain.download, session=Session, sweep=None):
        self._conn = conn
        self.fps, self.bit_rate, self.max_size = fps, bit_rate, max_size
        self._fetch, self._session, self._sweep = fetch, session, sweep
        self.jar: Path | None = None
        self.detail: str | None = None
        self._viewers: set[Viewer] = set()
        self._config: bytes | None = None       # 最近的配置帧（已经包好给网页的格式）
        self._gop: list[bytes] | None | Literal[False] = None   # 最近一个关键帧和它之后的帧；None：还没到关键帧；False：太长，补发不了
        self._restart = False
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    @property
    def viewers(self) -> int:
        return len(self._viewers)

    def prepare(self) -> None:
        """后台线程里调：把服务端准备好（可能要下载）。失败只记下原因，看板照样用截图。"""
        try:
            self.jar = ensure_jar(self._fetch)
            self.detail = None
        except StreamError as e:
            self.detail = str(e)
        if self._sweep is not None:
            try:
                self._sweep(self._conn())
            except Exception:                           # noqa: BLE001 - 清不了旧转发不影响看
                pass

    def status(self) -> dict:
        return {"ready": self.jar is not None, "viewers": self.viewers, "fps": self.fps, "detail": self.detail}

    def open(self) -> Viewer:
        """加一位观看者。已经在编码了：能补发就补发（马上出画面），不能就让编码重来；还没开：开一路。"""
        with self._lock:
            if self.jar is None:
                raise StreamError(self.detail or "scrcpy 服务端还没准备好")
            if len(self._viewers) >= MAX_VIEWERS:
                raise StreamError(f"同时看视频流的最多 {MAX_VIEWERS} 个")
            v = Viewer()
            running = self._thread is not None
            if running and self._gop is False:
                self._restart = True
            elif running and self._config is not None:
                # CONFIG 可能已到、KEY 还未到：先补上配置，后续关键帧才能解码。
                v.q.put(self._config)
                if isinstance(self._gop, list):
                    for f in self._gop:
                        v.q.put(f)
            # 这一路刚开、还没有配置帧：等着，配置和关键帧来了一起收到
            self._viewers.add(v)
            if not running:
                self._thread = threading.Thread(target=self._run, name="monitor-stream", daemon=True)
                self._thread.start()
        return v

    def restart(self) -> None:
        """模拟器换了：正在编码的这一路关掉、按新的连接重开（观看者不断）。"""
        with self._lock:
            if self._thread is not None:
                self._restart = True

    def release(self, v: Viewer) -> None:
        with self._lock:
            self._viewers.discard(v)

    def close_all(self) -> None:
        """看板停止时：通知所有观看者结束；编码那一路发现没人看了自己关掉。"""
        with self._lock:
            for v in self._viewers:
                v.q.put(None)
            self._viewers.clear()
        t = self._thread
        if t is not None:
            t.join(timeout=STALL_TIMEOUT + 2)

    def _run(self) -> None:
        """编码那一路：开、读、分发；要重来就关了再开；没人看了、或模拟器那边断了就结束（观看者收到 None，网页过会儿重连）。"""
        while True:
            with self._lock:
                if not self._viewers:
                    self._thread = None
                    return
                self._restart = False
                self._config, self._gop = None, None
            try:
                session = self._session(self._conn(), self.jar, self.fps, self.bit_rate, self.max_size)
            except Exception as e:                      # noqa: BLE001 - 开不了：告诉观看者，网页退回截图
                self.detail = str(e) if isinstance(e, StreamError) else f"视频流开不了：{e}"
                self._end_all()
                return
            self.detail = None
            ours = False                                # 是我们停的（没人看了 / 要重来）→ 回到开头再看；不是 → 模拟器那边断了
            try:
                for kind, data in session.iter_packets():
                    if not self._deliver(frame(kind, data), kind):
                        ours = True
                        break
            finally:
                session.close()
            if not ours:
                self._end_all()
                return

    def _deliver(self, f: bytes, kind: int) -> bool:
        """记下补发要用的帧，分给每位观看者（积压太多的断开）。返回 False：没人看了或要重来，停下这一路。"""
        with self._lock:
            if self._restart or not self._viewers:
                return False
            if kind == CONFIG:
                self._config = f
            elif kind == KEY:
                self._gop = [f]
            elif isinstance(self._gop, list) and self._gop:
                self._gop.append(f)
                if len(self._gop) > REPLAY_MAX:
                    self._gop = False
            for v in list(self._viewers):
                # 补发只在队首。实时帧发够 QUEUE_MAX 后，队列若仍有这么多帧，末尾必有 QUEUE_MAX 个实时帧。
                if v.live_sent < QUEUE_MAX:
                    v.live_sent += 1
                elif v.q.qsize() >= QUEUE_MAX:
                    self._viewers.discard(v)
                    v.q.put(None)
                    continue
                v.q.put(f)
            return bool(self._viewers) and not self._restart

    def _end_all(self) -> None:
        with self._lock:
            for v in self._viewers:
                v.q.put(None)
            self._viewers.clear()
            self._thread = None
