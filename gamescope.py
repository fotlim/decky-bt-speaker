"""真正关闭 Steam Deck 内屏（Gamescope 私有协议，纯标准库）。

为什么需要这个模块？
-------------------
旧方案是「背光调到最低 + 前端叠纯黑遮罩」。真机实测（Steam Deck LCD，
SteamOS 3.9.5）证明它**不是真关屏**：

- `brightness=0` 会被内核钳制到最小值，屏幕仍微微发亮
- `bl_power` 是 0444 root 只读，而且**即使 chmod 后写进去驱动也不理**
- 黑遮罩只是画了黑像素，显示输出（DPMS）一直是 On

Gamescope 提供了一个 `display_sleep` 请求，可以**只关内屏**（不动外接屏），
真机验证结果是 `dpms` 从 `On` 变 `Off`、`enabled` 从 `enabled` 变
`disabled`，背光真的熄灭，恢复后一切正常。

为什么不用现成库？
-----------------
* Decky 后端是冻结的 stdlib-only Python，没有 `pywayland` 之类
* 用到的 Wayland 子集极小：`wl_display.sync`、`wl_registry.bind`、
  `gamescope_control.display_sleep`
* 所以这里直接说 Wayland 线协议 —— 与 `dbusmini.py` 同样的思路

⚠️ 这是**私有协议**
------------------
上游协议文件写明 "This is a private Gamescope protocol. Regular Wayland
clients must not use it."。它在真机上可用，但**不保证跨版本稳定**，
所以所有失败路径都必须优雅降级（见 `available()` / `Panel.sleep()`）。

协议要点
--------
* 线协议：小端，消息头 8 字节（对象 id + 长度/opcode 合并字段）
* `wl_display.get_registry` → 收到 `wl_registry.global` 事件
* `wl_registry.bind` 绑定 `gamescope_control`，**只绑 v4**（不贪新版本，
  避免收到不认识的请求/事件）
* `display_sleep(display_type, flags)`：internal=1，sleep=1，wake=2
"""

import os
import re
import socket
import stat
import struct
import time

# gamescope_control 的 display_sleep 从 v4 开始
DISPLAY_SLEEP_VERSION = 4

INTERNAL_PANEL = 0x1
EXTERNAL_PANEL = 0x2
SLEEP = 0x1
WAKE = 0x2

# socket 名字必须严格长这样，避免把任意路径当 socket 去连
_SOCKET_RE = re.compile(r"gamescope-\d+\Z")

_IO_TIMEOUT = 3.0

# 固定对象 id：wl_display 永远是 1，其余由我们自己分配
_DISPLAY_ID = 1


class GamescopeError(Exception):
    """Gamescope 不可用或请求失败。"""


# ---------------------------------------------------------------------------
# 线协议最小实现
# ---------------------------------------------------------------------------

def _words(*values):
    return struct.pack("=%dI" % len(values), *values)


def _uint(data, offset=0):
    if offset + 4 > len(data):
        raise GamescopeError("truncated Wayland event")
    return struct.unpack_from("=I", data, offset)[0]


def _wire_string(value):
    n = len(value) + 1
    return _words(n) + value + b"\x00" * (1 + (-n % 4))


def _read_string(data, offset):
    n = _uint(data, offset)
    start = offset + 4
    end = start + n
    nxt = end + (-n % 4)
    if n < 1 or nxt > len(data) or data[end - 1] != 0:
        raise GamescopeError("invalid Wayland string")
    return data[start:end - 1], nxt


class Wire:
    """一条到 Gamescope 的连接，带最小的对象 id 分配与事件解析。"""

    def __init__(self, conn):
        self.conn = conn
        self.globals = {}
        self.active_display = None       # (connector_name:bytes, display_flags:int)
        self.registry = None
        self.control = None
        self._next_id = 2                # id 1 是 wl_display

    def _alloc(self):
        obj = self._next_id
        self._next_id += 1
        return obj

    def send(self, obj, opcode, payload):
        self.conn.settimeout(_IO_TIMEOUT)
        self.conn.sendall(_words(obj, (8 + len(payload)) << 16 | opcode) + payload)

    def _read(self, n, deadline):
        data = bytearray()
        while len(data) < n:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise GamescopeError("timed out talking to Gamescope")
            self.conn.settimeout(remaining)
            chunk = self.conn.recv(n - len(data))
            if not chunk:
                raise GamescopeError("Gamescope closed the connection")
            data.extend(chunk)
        return bytes(data)

    def sync(self):
        """往返一次，确保此前的请求都已被处理。"""
        callback = self._alloc()
        self.send(_DISPLAY_ID, 0, _words(callback))     # wl_display.sync
        deadline = time.monotonic() + _IO_TIMEOUT
        while time.monotonic() < deadline:
            obj, header = struct.unpack("=II", self._read(8, deadline))
            size, opcode = header >> 16, header & 0xFFFF
            if size < 8 or size % 4:
                raise GamescopeError("invalid Wayland frame size")
            data = self._read(size - 8, deadline)

            if obj == _DISPLAY_ID and opcode == 0:      # wl_display.error
                message, _ = _read_string(data, 8)
                raise GamescopeError("Wayland error: %s"
                                     % message.decode("utf-8", "replace"))
            if obj == callback and opcode == 0:         # wl_callback.done
                return
            if obj == self.registry and opcode == 0:    # wl_registry.global
                name = _uint(data)
                iface, off = _read_string(data, 4)
                self.globals[name] = (iface, _uint(data, off))
            if obj == self.registry and opcode == 1:    # wl_registry.global_remove
                self.globals.pop(_uint(data), None)
            if obj == self.control and opcode == 1:     # active_display_info
                connector, off = _read_string(data, 0)
                _, off = _read_string(data, off)        # make
                _, off = _read_string(data, off)        # model
                self.active_display = (connector, _uint(data, off))
        raise GamescopeError("Gamescope roundtrip timed out")

    def discover(self):
        """枚举全局对象，返回 (control_name, version)；没有则 (None, 0)。"""
        self.registry = self._alloc()
        self.send(_DISPLAY_ID, 1, _words(self.registry))   # wl_display.get_registry
        self.sync()
        found = [(name, ver) for name, (iface, ver) in self.globals.items()
                 if iface == b"gamescope_control"]
        if len(found) > 1:
            raise GamescopeError("ambiguous Gamescope registry")
        return found[0] if found else (None, 0)

    def bind_control(self, name):
        self.control = self._alloc()
        self.send(self.registry, 0,
                  _words(name) + _wire_string(b"gamescope_control")
                  + _words(DISPLAY_SLEEP_VERSION, self.control))
        self.sync()

    def display_sleep(self, flag, display_type=INTERNAL_PANEL):
        self.send(self.control, 3, _words(display_type, flag))   # display_sleep
        self.sync()


# ---------------------------------------------------------------------------
# socket 选择与连接
# ---------------------------------------------------------------------------

def _runtime_dir():
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime:
        return runtime
    uid = _uid()
    if uid is None:
        raise GamescopeError("cannot locate the runtime directory on this platform")
    return "/run/user/%d" % uid


def _uid():
    """当前用户 id；非 POSIX 平台返回 None（此时跳过属主校验）。"""
    getuid = getattr(os, "getuid", None)
    if getuid is None:
        return None
    try:
        return getuid()
    except OSError:
        return None


def find_socket(preferred=None):
    """找到当前会话的 Gamescope socket。

    桌面模式下也会有 socket，但那里关内屏没有意义，所以只接受
    `gamescope-N` 这种游戏模式的命名；有多个时**要求显式指定**，
    绝不瞎猜 —— 猜错可能关掉别的会话。
    """
    runtime = _runtime_dir()
    if not os.path.isdir(runtime):
        raise GamescopeError("runtime directory is missing: %s" % runtime)

    uid = _uid()
    candidates = []
    for entry in os.listdir(runtime):
        if not _SOCKET_RE.match(entry):
            continue
        if preferred and entry != preferred:
            continue
        path = os.path.join(runtime, entry)
        try:
            info = os.lstat(path)
        except OSError:
            continue
        # 属主校验只在能拿到 uid 时做（Deck 上永远能拿到）
        if stat.S_ISSOCK(info.st_mode) and (uid is None or info.st_uid == uid):
            candidates.append(path)

    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        raise GamescopeError("no Gamescope socket found in %s" % runtime)
    raise GamescopeError("multiple Gamescope sockets found (%s); cannot tell which "
                         "one is the active session"
                         % ", ".join(sorted(os.path.basename(c) for c in candidates)))


def connect(path):
    if not hasattr(socket, "AF_UNIX"):
        raise GamescopeError("Unix domain sockets are not available on this platform")
    conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        conn.settimeout(_IO_TIMEOUT)
        conn.connect(path)
        return conn
    except OSError as e:
        conn.close()
        raise GamescopeError("cannot connect to %s: %s" % (path, e))


def _open_control(path):
    """连上并绑定 control 接口，返回 (conn, wire)。"""
    conn = connect(path)
    try:
        wire = Wire(conn)
        name, version = wire.discover()
        if version < DISPLAY_SLEEP_VERSION:
            raise GamescopeError("display_sleep is unavailable (gamescope_control v%s, "
                                 "need v%d+)" % (version, DISPLAY_SLEEP_VERSION))
        wire.bind_control(name)
        return conn, wire
    except Exception:
        conn.close()
        raise


# ---------------------------------------------------------------------------
# 对外的面板控制
# ---------------------------------------------------------------------------

def available(preferred=None):
    """只读探测：当前会话能不能用 display_sleep。不改变任何状态。"""
    try:
        path = find_socket(preferred)
        conn, _ = _open_control(path)
    except (GamescopeError, OSError):
        return False
    else:
        conn.close()
        return True


def describe(preferred=None):
    """诊断用：把探测到的真实情况说清楚。"""
    info = {"available": False, "socket": "", "version": 0, "connector": "",
            "error": ""}
    try:
        path = find_socket(preferred)
        info["socket"] = path
        conn, wire = _open_control(path)
        try:
            info["available"] = True
            if wire.active_display:
                info["connector"] = wire.active_display[0].decode("utf-8", "replace")
            info["version"] = DISPLAY_SLEEP_VERSION
        finally:
            conn.close()
    except (GamescopeError, OSError) as e:
        info["error"] = str(e)
    return info


def sleep_panel(preferred=None):
    """关掉内屏。返回描述结果的 dict。"""
    try:
        path = find_socket(preferred)
        conn, wire = _open_control(path)
    except (GamescopeError, OSError) as e:
        return {"ok": False, "error": str(e), "method": "gamescope"}

    try:
        if wire.active_display and not (wire.active_display[1] & INTERNAL_PANEL):
            return {"ok": False, "method": "gamescope",
                    "error": "Gamescope does not report an active internal display"}
        wire.display_sleep(SLEEP)
        connector = (wire.active_display[0].decode("utf-8", "replace")
                     if wire.active_display else "")
        return {"ok": True, "error": "", "method": "gamescope",
                "connector": connector}
    except (GamescopeError, OSError) as e:
        return {"ok": False, "error": str(e), "method": "gamescope"}
    finally:
        conn.close()


def wake_panel(preferred=None):
    """重新打开内屏。

    ⚠️ 用**新连接**发，这样即使关屏时那条连接已经坏了也能救回来。
    """
    try:
        path = find_socket(preferred)
        conn, wire = _open_control(path)
    except (GamescopeError, OSError) as e:
        return {"ok": False, "error": str(e), "method": "gamescope"}

    try:
        wire.display_sleep(WAKE)
        return {"ok": True, "error": "", "method": "gamescope"}
    except (GamescopeError, OSError) as e:
        return {"ok": False, "error": str(e), "method": "gamescope"}
    finally:
        conn.close()
