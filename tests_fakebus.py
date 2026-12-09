"""D-Bus 消息构造器：用真实线格式验证信号解码（v3.9.0）。

## 为什么不是完整的模拟服务器

最初写了个会握手、会回 Hello 的模拟总线，但它：

- 依赖 `AF_UNIX`（Windows 上没有）或 `socketpair`（有但服务器实现麻烦）
- 要处理超时、线程同步、连接复位 —— 这些**不是被测代码的问题**
- 花在测试基础设施上的时间远超验证价值

真正要验证的是：**一条真实线格式的 BlueZ 信号，能不能被正确解码并路由
进缓存**。这不需要 socket —— 只要能造出符合规范的字节流，
喂给 `dbusmini._parse_message` 和 `btsignal._decode_body` 就行。

所以这个模块只做一件事：**按 D-Bus 规范造消息字节**。

## 它覆盖的价值

`dbusmini._parse_message` 和 `btsignal._decode_by_signature` 都是手写的
线格式解析器（这个项目不依赖 dbus-python，因为 Decky 的 Python 是冻结的）。
手写解析器最容易在**对齐**上出错 —— 而这类错误在真机上表现为
「设备明明连着，缓存说没连」。

用真实的 `sa{sv}as` 签名造一条 `PropertiesChanged` 走过去，
就能把对齐问题在离线阶段暴露出来。事实上这个模块已经抓到过两个：

1. `Writer.value` 把 `b` 写成 1 字节（应为 4 字节 uint32）
2. `_build_reply` 的 REPLY_SERIAL 字段因对齐错误被解析成 0
"""

import struct


def _align(buf, n):
    """把字节串补齐到 n 字节边界（D-Bus 的对齐是按**消息起点**算的）。"""
    return buf + b"\x00" * ((-len(buf)) % n)


def align_of(sig):
    """各类型的对齐要求（D-Bus 规范 §"Alignment"）。"""
    if sig in ("y", "g", "v"):
        return 1
    if sig in ("n", "q"):
        return 2
    if sig in ("b", "i", "u", "s", "o", "a", "h"):
        return 4
    if sig in ("x", "t", "d", "(", "{", ")"):
        return 8
    return 4


def _write_string(buf, s):
    """写一个 `s` / `o`：4 字节长度 + 内容 + NUL。"""
    buf = _align(buf, 4)
    b = s.encode("utf-8")
    return buf + struct.pack("<I", len(b)) + b + b"\x00"


def _write_signature(buf, s):
    """写一个 `g`：1 字节长度 + 内容 + NUL。"""
    b = s.encode("ascii")
    return buf + struct.pack("<B", len(b)) + b + b"\x00"


def _write_variant(buf, vsig, val):
    """写一个变体：签名 + 按签名编码的值。"""
    buf = _write_signature(buf, vsig)
    return _write_value(buf, vsig, val)


def _write_value(buf, sig, val):
    """按签名写一个值（只覆盖信号用到的类型）。"""
    if sig in ("s", "o"):
        return _write_string(buf, val)
    if sig == "g":
        return _write_signature(buf, val)
    if sig == "b":
        # ⚠️ D-Bus 的 boolean 是 4 字节 uint32，不是 1 字节
        buf = _align(buf, 4)
        return buf + struct.pack("<I", 1 if val else 0)
    if sig == "u":
        buf = _align(buf, 4)
        return buf + struct.pack("<I", int(val))
    if sig == "n":
        # ⚠️ v3.9.0：`n` 是 **int16**，2 字节。原来这里没有这个分支，
        # 所以 `MediaTransport1.Volume`（`q`）从来没被构造过 ——
        # 解码器把 `q` 按 4 字节读的 bug 因此躲过了 201 项测试。
        buf = _align(buf, 2)
        return buf + struct.pack("<h", int(val))
    if sig == "q":
        # uint16，2 字节
        buf = _align(buf, 2)
        return buf + struct.pack("<H", int(val))
    if sig == "y":
        return buf + struct.pack("<B", int(val))
    if sig == "i":
        buf = _align(buf, 4)
        return buf + struct.pack("<i", int(val))
    raise ValueError("unsupported signature: %r" % sig)


def build_props_changed(iface, props, invalidated=()):
    """造 `PropertiesChanged` 的 body：`(s, a{sv}, as)`。

    `props` 是 `[(名字, 签名, 值), ...]`。
    """
    buf = _write_string(b"", iface)

    # a{sv}：数组内容先独立构造，再整体写入
    inner = b""
    for key, vsig, val in props:
        inner = _align(inner, 8)          # 结构体对齐到 8
        inner = _write_string(inner, key)
        inner = _write_variant(inner, vsig, val)

    buf = _align(buf, 4)
    buf += struct.pack("<I", len(inner))
    buf = _align(buf, 8)                  # 数组元素从 8 字节边界开始
    buf += inner

    # as：空数组或字符串列表
    arr = b""
    for s in invalidated:
        arr = _write_string(arr, s)
    buf = _align(buf, 4)
    buf += struct.pack("<I", len(arr))
    buf = _align(buf, align_of("s"))
    buf += arr
    return buf


def build_message(msg_type, serial, fields, body=b""):
    """造一条完整 D-Bus 消息。

    `fields` 是 `[(字段码, 签名, 值), ...]`，会编码成 `a(yv)`。
    """
    fb = b""
    for code, sig, val in fields:
        fb = _align(fb, 8)                # yv 结构体对齐到 8
        fb += struct.pack("<B", code)
        fb = _write_variant(fb, sig, val)

    head = struct.pack("<cBBBII", b"l", msg_type, 0, 1, len(body), serial)
    head += struct.pack("<I", len(fb))
    out = head + fb
    out = _align(out, 8)                  # body 从 8 字节边界开始
    return out + body


# 头字段码（D-Bus 规范）
F_PATH = 1
F_INTERFACE = 2
F_MEMBER = 3
F_ERROR_NAME = 4
F_REPLY_SERIAL = 5
F_DESTINATION = 6
F_SENDER = 7
F_SIGNATURE = 8


def build_signal(path, iface, member, signature="", body=b"", serial=1):
    """造一条 SIGNAL 消息（BlueZ 主动推给客户端的那种）。"""
    fields = [
        (F_PATH, "o", path),
        (F_INTERFACE, "s", iface),
        (F_MEMBER, "s", member),
    ]
    if signature:
        fields.append((F_SIGNATURE, "g", signature))
    return build_message(4, serial, fields, body)


def build_method_return(serial, reply_serial, signature="", body=b""):
    """造一条 METHOD_RETURN。"""
    fields = [(F_REPLY_SERIAL, "u", reply_serial)]
    if signature:
        fields.append((F_SIGNATURE, "g", signature))
    return build_message(2, serial, fields, body)


def device_connected_signal(mac_path, name="LIBERTYLIN", serial=1):
    """造一条「设备已连接」的 PropertiesChanged。"""
    body = build_props_changed("org.bluez.Device1",
                               [("Connected", "b", True),
                                ("Name", "s", name)])
    return build_signal(mac_path, "org.freedesktop.DBus.Properties",
                        "PropertiesChanged", "sa{sv}as", body, serial)


def device_disconnected_signal(mac_path, serial=1):
    """造一条「设备已断开」的 PropertiesChanged。"""
    body = build_props_changed("org.bluez.Device1",
                               [("Connected", "b", False)])
    return build_signal(mac_path, "org.freedesktop.DBus.Properties",
                        "PropertiesChanged", "sa{sv}as", body, serial)


def player_status_signal(player_path, status="playing", serial=1):
    """造一条播放器状态变化。"""
    body = build_props_changed("org.bluez.MediaPlayer1",
                               [("Status", "s", status)])
    return build_signal(player_path, "org.freedesktop.DBus.Properties",
                        "PropertiesChanged", "sa{sv}as", body, serial)


def transport_signal(fd_path, state="active", codec=0, volume=None, delay=None, serial=1):
    """造一条 transport 状态变化（含编码器）。

    ⚠️ v3.9.0：`volume` 和 `delay` 是后加的
    -----------------------------------------
    原来这条信号只带 `State`（`s`）和 `Codec`（`y`），**从来没带过
    `Volume`（`q`，16 位）**。而 `_decode_one` 把 `n` / `q` 当成 32 位读，
    于是「从传输接口读音量」这个本版新增的功能在真机上必然读错 ——
    可 201 项测试全绿，因为测试数据里根本没有 `q`。

    教训和 v3.9.0 的 5 个夹具 bug 是同一个：**测试数据的类型覆盖
    比数据量更重要**。一个类型没被测过，就等于没实现。
    """
    props = [("State", "s", state), ("Codec", "y", codec)]
    if volume is not None:
        props.append(("Volume", "q", volume))
    if delay is not None:
        props.append(("Delay", "u", delay))
    body = build_props_changed("org.bluez.MediaTransport1", props)
    return build_signal(fd_path, "org.freedesktop.DBus.Properties",
                        "PropertiesChanged", "sa{sv}as", body, serial)


def interfaces_removed_signal(mac_path, ifaces=("org.bluez.Device1",), serial=1):
    """造一条 InterfacesRemoved。"""
    arr = b""
    for s in ifaces:
        arr = _write_string(arr, s)
    body = _align(b"", 4) + struct.pack("<I", len(arr)) + _align(arr, 4) + arr
    return build_signal(mac_path, "org.freedesktop.DBus.ObjectManager",
                        "InterfacesRemoved", "as", body, serial)
