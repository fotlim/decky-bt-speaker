"""最小 D-Bus 客户端（纯标准库，不依赖 python-dbus / dbus-next / jeepney）。

为什么要自己写？
----------------
我们需要做的只有一件事：**持有一个 `org.freedesktop.ScreenSaver.Inhibit`
cookie 并保持连接不关**。cookie 的生命周期等于这条连接的生命周期，
所以必须由插件后端自己长期持有。

可选的实现路径有三条，实测后选了第三条：

1. `busctl` / `dbus-send` 一次性调用 —— **不可用**。命令退出即断开连接，
   Steam 立刻把 cookie 释放掉，抑制等于没做（真机已验证）。
2. 拉起 `/usr/bin/python3` + `python-dbus` 的常驻 helper —— 可用，但要多一个
   进程：真机实测 RSS 约 16.6 MB，而空 python 进程本身就要 12.7 MB。
   插件后端**本来就在跑**，为这点功能再起一个进程不划算。
3. 在后端里直接用标准库说 D-Bus 协议 —— 额外开销只有 socket + 约 4 MB。
   本模块就是这条路。

为什么不担心协议实现出错？
--------------------------
用到的子集极小：只发 METHOD_CALL、只收 METHOD_RETURN / ERROR / SIGNAL，
参数类型只有 `s` / `u` / `o` / `g`。已在真机上与 `python-dbus` 的结果对拍过
（见 tests_dbus.py 与 RESULTS.md 的验证记录）。

协议要点（都按 [D-Bus specification] 实现）
------------------------------------------
* 定长头 16 字节：字节序、类型、标志、协议版本、body 长度、序列号、头字段数组长度
* 头字段是 `a(yv)`：每个字段先对齐到 **8**（结构体对齐），再写 1 字节字段码 + 变体
* 体从 8 字节对齐处开始
* 字符串：u32 长度 + UTF-8 + 结尾 NUL；签名：1 字节长度 + ASCII + NUL

[D-Bus specification]: https://dbus.freedesktop.org/doc/dbus-specification.html
"""

import os
import select
import socket
import struct

# 消息类型
METHOD_CALL = 1
METHOD_RETURN = 2
ERROR = 3
SIGNAL = 4

# 头字段码
_F_PATH = 1
_F_INTERFACE = 2
_F_MEMBER = 3
_F_ERROR_NAME = 4
_F_REPLY_SERIAL = 5
_F_DESTINATION = 6
_F_SENDER = 7
_F_SIGNATURE = 8

# 各类型的对齐要求
_ALIGN = {"y": 1, "b": 1, "n": 2, "q": 2, "i": 4, "u": 4, "x": 8, "t": 8,
          "d": 8, "s": 4, "o": 4, "g": 1, "a": 4, "v": 1}


def _uid():
    """当前用户 id。非 POSIX 平台返回 None（Deck 上永远是 POSIX）。"""
    getuid = getattr(os, "getuid", None)
    if getuid is None:
        return None
    try:
        return getuid()
    except OSError:
        return None


class DbusError(Exception):
    """D-Bus 层面的失败（连不上、认证失败、远端返回错误）。"""


class Writer:
    """按 D-Bus 规则写参数。"""

    __slots__ = ("buf",)

    def __init__(self):
        self.buf = bytearray()

    def align(self, n):
        pad = (-len(self.buf)) % n
        if pad:
            self.buf += b"\x00" * pad

    def byte(self, v):
        self.buf.append(int(v) & 0xFF)

    def u32(self, v):
        self.align(4)
        self.buf += struct.pack("<I", int(v) & 0xFFFFFFFF)

    def u16(self, v):
        self.align(2)
        self.buf += struct.pack("<H", int(v) & 0xFFFF)

    def i16(self, v):
        self.align(2)
        self.buf += struct.pack("<h", int(v))

    def u64(self, v):
        self.align(8)
        self.buf += struct.pack("<Q", int(v) & 0xFFFFFFFFFFFFFFFF)

    def i64(self, v):
        self.align(8)
        self.buf += struct.pack("<q", int(v))

    def double(self, v):
        self.align(8)
        self.buf += struct.pack("<d", float(v))

    def string(self, s):
        b = str(s).encode("utf-8")
        self.align(4)
        self.buf += struct.pack("<I", len(b))
        self.buf += b + b"\x00"

    def signature(self, s):
        b = str(s).encode("ascii")
        self.buf.append(len(b))
        self.buf += b + b"\x00"

    def value(self, sig, val):
        """按单个类型签名写一个值。"""
        if sig in ("s", "o"):
            self.string(val)
        elif sig == "u":
            self.u32(val)
        elif sig == "g":
            self.signature(val)
        elif sig == "b":
            # ⚠️ v3.9.0 修正：D-Bus 的 `b`（boolean）在**线上是 4 字节 uint32**
            # （0 或 1），不是 1 字节。原来把它和 `y`（byte，真 1 字节）归成
            # 一类，写出来的是 1 字节 —— 接收方会按 4 字节对齐去读，
            # 于是读到错位的值（实测 `True` 变成 `False`）。
            #
            # 之前没暴露是因为 `Writer.value` 只在少数 RPC 参数里用，
            # 从没传过 `b`。信号订阅要用 `b`，这个 bug 才显形。
            self.u32(1 if val else 0)
        elif sig == "y":
            self.byte(val)
        else:
            raise DbusError("unsupported argument type: %r" % sig)


class Reader:
    """按 D-Bus 规则读参数。"""

    __slots__ = ("data", "pos")

    def __init__(self, data):
        self.data = data
        self.pos = 0

    def align(self, n):
        self.pos += (-self.pos) % n

    def _take(self, n):
        if self.pos + n > len(self.data):
            raise DbusError("truncated D-Bus payload")
        chunk = self.data[self.pos:self.pos + n]
        self.pos += n
        return chunk

    def byte(self):
        return self._take(1)[0]

    def u16(self):
        self.align(2)
        return struct.unpack("<H", self._take(2))[0]

    def i16(self):
        self.align(2)
        return struct.unpack("<h", self._take(2))[0]

    def u64(self):
        self.align(8)
        return struct.unpack("<Q", self._take(8))[0]

    def i64(self):
        self.align(8)
        return struct.unpack("<q", self._take(8))[0]

    def double(self):
        self.align(8)
        return struct.unpack("<d", self._take(8))[0]

    def u32(self):
        self.align(4)
        return struct.unpack("<I", self._take(4))[0]

    def i32(self):
        self.align(4)
        return struct.unpack("<i", self._take(4))[0]

    def string(self):
        n = self.u32()
        raw = self._take(n)
        self._take(1)  # 结尾 NUL
        return raw.decode("utf-8", "replace")

    def signature(self):
        n = self.byte()
        raw = self._take(n)
        self._take(1)
        return raw.decode("ascii", "replace")


def _header_fields(fields):
    """把 [(码, 签名, 值)] 编成 a(yv) 的内容（不含数组长度前缀）。"""
    w = Writer()
    for code, sig, val in fields:
        w.align(8)          # 结构体对齐到 8
        w.byte(code)
        w.signature(sig)    # 变体先写签名
        w.value(sig, val)   # 再写值（按该类型自身对齐）
    return bytes(w.buf)


def build_message(msg_type, serial, fields, body=b""):
    """拼一条完整的 D-Bus 消息。"""
    encoded = _header_fields(fields)
    fixed = struct.pack("<cBBBII", b"l", msg_type, 0, 1, len(body), serial)
    head = fixed + struct.pack("<I", len(encoded)) + encoded
    # body 必须从 8 字节对齐处开始
    head += b"\x00" * ((-len(head)) % 8)
    return head + body


class Message:
    """解析后的消息头 + 原始 body。

    ⚠️ v3.9.0：补上 `path` / `interface` / `member` / `sender`。

    原来只有 `type` / `serial` / `reply_serial` / `signature` /
    `error_name` / `body` —— 因为那时只用「发调用等回复」，
    回复消息不需要知道自己是哪个 member。

    但**信号**必须靠 `member` 才能分派（`PropertiesChanged` /
    `InterfacesAdded` / `InterfacesRemoved` 处理方式完全不同），
    靠 `path` 才知道是哪个设备的。所以订阅信号前必须把它们解出来。
    """

    __slots__ = ("type", "serial", "reply_serial", "signature", "error_name",
                 "body", "path", "interface", "member", "sender")

    def __init__(self):
        self.type = 0
        self.serial = 0
        self.reply_serial = 0
        self.signature = ""
        self.error_name = ""
        self.body = b""
        # v3.9.0：信号分派需要
        self.path = ""
        self.interface = ""
        self.member = ""
        self.sender = ""

    def reader(self):
        return Reader(self.body)


def _parse_message(head, payload):
    """head 是 16 字节定长头，payload 是头字段数组 + body。

    定长头布局（全部小端）：
      0 字节序 'l' | 1 类型 | 2 标志 | 3 协议版本
      4..7 body 长度 | 8..11 序列号 | 12..15 头字段数组长度
    头字段数组的数据从**消息偏移 16** 开始，16 是 8 的倍数，
    所以数组内部的 8 字节对齐与整条消息的对齐一致。
    """
    if head[0:1] != b"l":
        raise DbusError("only little-endian D-Bus is supported")
    msg_type = head[1]
    body_len = struct.unpack("<I", head[4:8])[0]
    serial = struct.unpack("<I", head[8:12])[0]
    fields_len = struct.unpack("<I", head[12:16])[0]

    fields_blob = payload[0:fields_len]
    body_start = fields_len + ((-(16 + fields_len)) % 8)
    body = payload[body_start:body_start + body_len]

    msg = Message()
    msg.type = msg_type
    msg.serial = serial
    msg.body = body

    r = Reader(fields_blob)
    while r.pos < len(fields_blob):
        r.align(8)
        if r.pos >= len(fields_blob):
            break
        code = r.byte()
        sig = r.signature()
        if sig in ("s", "o"):
            val = r.string()
        elif sig == "u":
            val = r.u32()
        elif sig == "g":
            val = r.signature()
        elif sig == "y":
            val = r.byte()
        else:
            break            # 用不到的类型，不猜，直接停
        if code == _F_REPLY_SERIAL:
            msg.reply_serial = val
        elif code == _F_SIGNATURE:
            msg.signature = val
        elif code == _F_ERROR_NAME:
            msg.error_name = val
        # v3.9.0：信号的三个必需字段（分派靠 member，定位靠 path）
        elif code == _F_PATH:
            msg.path = val
        elif code == _F_INTERFACE:
            msg.interface = val
        elif code == _F_MEMBER:
            msg.member = val
        elif code == _F_SENDER:
            msg.sender = val
    return msg


def _read_exact(sock, n):
    data = bytearray()
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            raise DbusError("the D-Bus connection was closed")
        data.extend(chunk)
    return bytes(data)


def _read_message(sock):
    """读一条完整消息：16 字节定长头 + 头字段数组 + 对齐填充 + body。"""
    head = _read_exact(sock, 16)
    body_len = struct.unpack("<I", head[4:8])[0]
    fields_len = struct.unpack("<I", head[12:16])[0]
    pad = (-(16 + fields_len)) % 8
    payload = _read_exact(sock, fields_len + pad + body_len)
    return _parse_message(head, payload)


def _read_line(sock):
    data = bytearray()
    while not data.endswith(b"\r\n"):
        chunk = sock.recv(1)
        if not chunk:
            raise DbusError("the D-Bus server closed during authentication")
        data += chunk
        if len(data) > 4096:
            raise DbusError("authentication response too long")
    return bytes(data[:-2]).decode("utf-8", "replace")


class Connection:
    """一条会话总线连接。保持打开 = 保持服务端为它保存的状态（例如 cookie）。"""

    def __init__(self, sock, unique_name):
        self._sock = sock
        self.unique_name = unique_name
        self._serial = 0
        self._closed = False

    # -- 底层 -----------------------------------------------------------
    def _next_serial(self):
        self._serial = (self._serial + 1) & 0xFFFFFFFF
        if self._serial == 0:
            self._serial = 1
        return self._serial

    def _drain(self):
        """把已到达但没人读的消息丢掉（例如 Steam 的 ActiveChanged 信号）。

        不做这一步的话，长时间挂机后 socket 缓冲区会被信号塞满。
        """
        while True:
            r, _, _ = select.select([self._sock], [], [], 0)
            if not r:
                return
            try:
                _read_message(self._sock)
            except (DbusError, OSError):
                return

    def call(self, destination, path, interface, member, signature="", args=()):
        """发一个方法调用并等回复。返回 (签名, 原始 body)。"""
        if self._closed:
            raise DbusError("the D-Bus connection is closed")

        body = Writer()
        for sig, val in zip(signature, args):
            body.value(sig, val)

        fields = [(_F_PATH, "o", path),
                  (_F_INTERFACE, "s", interface),
                  (_F_MEMBER, "s", member),
                  (_F_DESTINATION, "s", destination)]
        if signature:
            fields.append((_F_SIGNATURE, "g", signature))

        serial = self._next_serial()
        self._drain()
        self._sock.sendall(build_message(METHOD_CALL, serial, fields, bytes(body.buf)))

        while True:
            msg = _read_message(self._sock)
            if msg.type == SIGNAL:
                continue
            if msg.type == ERROR and msg.reply_serial == serial:
                raise DbusError("%s: %s" % (msg.error_name or "remote error",
                                            _error_text(msg)))
            if msg.type == METHOD_RETURN and msg.reply_serial == serial:
                return msg.signature, msg.body

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self._sock.close()
        except OSError:
            pass

    @property
    def closed(self):
        return self._closed


def _error_text(msg):
    try:
        return msg.reader().string()
    except DbusError:
        return "(no message)"


def connect(bus_path=None, timeout=10.0):
    """连上 D-Bus 总线并完成 Hello。返回 Connection。

    ⚠️ v3.9.0：`bus_path` 显式传入时**可能是系统总线**。

    `btsignal.py` 订阅 BlueZ 信号时传的是
    `/run/dbus/system_bus_socket`（系统总线），不是会话总线。
    但下面的错误文案原来一律写 "session bus" —— 真机上连不上时，
    日志会把人引向「会话总线有问题」，而实际要查的是系统总线。

    所以文案改成如实描述实际尝试的路径。
    """
    if bus_path is None:
        uid = _uid()
        runtime = os.environ.get("XDG_RUNTIME_DIR")
        if not runtime and uid is not None:
            runtime = "/run/user/%d" % uid
        if not runtime:
            raise DbusError("cannot locate the session bus: no XDG_RUNTIME_DIR "
                            "and no POSIX user id")
        bus_path = os.path.join(runtime, "bus")

    if not hasattr(socket, "AF_UNIX"):
        raise DbusError("Unix domain sockets are not available on this platform")

    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(bus_path)
    except OSError as e:
        sock.close()
        # 如实说明尝试的是哪条总线 —— 系统总线与会话总线的排查方向完全不同
        kind = "system bus" if "system_bus" in str(bus_path) else "session bus"
        raise DbusError("cannot connect to the %s at %s: %s"
                        % (kind, bus_path, e))

    try:
        sock.sendall(b"\x00")
        uid = _uid()
        uid_hex = ("%d" % (uid if uid is not None else 0)).encode("ascii").hex()
        sock.sendall(b"AUTH EXTERNAL " + uid_hex.encode("ascii") + b"\r\n")
        line = _read_line(sock)
        if not line.startswith("OK"):
            raise DbusError("D-Bus authentication was rejected: %s" % line)
        sock.sendall(b"BEGIN\r\n")
        # Hello 拿到本连接的唯一名
        conn = Connection(sock, "")
        sig, body = conn.call("org.freedesktop.DBus", "/org/freedesktop/DBus",
                              "org.freedesktop.DBus", "Hello")
        if sig != "s":
            raise DbusError("unexpected reply to Hello: %r" % sig)
        conn.unique_name = Reader(body).string()
        return conn
    except Exception:
        sock.close()
        raise
