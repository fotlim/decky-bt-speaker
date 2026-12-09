"""BlueZ 信号订阅器：把 D-Bus 信号灌进 `btcache.StateCache`（v3.9.0）。

## 与 btcache.py 的分工

    btcache.py  纯数据 + 纯解析（可离线测试，不需要 D-Bus）
    btsignal.py 真实连接：AddMatch、读消息循环、线程管理

这样拆的原因是：**解析逻辑能在没有真机时验证，连接逻辑不能**。
本项目的历史反复证明「盲写连接代码」会翻车（比如误以为
`wpctl status` 只有一个顶层区块），所以把能测的部分单独隔离。

## 为什么用后台线程而不是 asyncio

`dbusmini.Connection.call()` 是**同步阻塞**的（`recv` 等回复）。
把它塞进 asyncio 要么用 `run_in_executor`（每次调用都跨线程，开销大），
要么改成非阻塞 socket（要重写整个 dbusmini）。

信号订阅是**长连接 + 持续读**，用一条独立线程最直接：
它只读 socket、只写 `StateCache`（有锁），不碰 asyncio 的任何东西。

## 为什么用系统总线

BlueZ 在**系统总线**（`/run/dbus/system_bus_socket`）上，
不是用户会话总线。`dbusmini.connect()` 默认会找会话总线，
这里要显式传系统总线路径。

## 失败必须能降级

订阅失败（老 BlueZ 没有 ObjectManager、权限不足、总线不可用）时：
`start()` 返回 False，`available()` 保持 False，调用方继续走 CLI 轮询。
**不能因为订阅失败就让插件不能用。**
"""

import os
import threading
import time

try:
    import btcache  # type: ignore
except Exception:  # noqa: BLE001
    btcache = None

try:
    import dbusmini  # type: ignore
except Exception:  # noqa: BLE001
    dbusmini = None

# 系统总线的默认路径（dbusmini 默认找会话总线，这里要显式指定）
SYSTEM_BUS_PATHS = (
    "/run/dbus/system_bus_socket",
    "/var/run/dbus/system_bus_socket",
)


def system_bus_path():
    """找系统总线 socket 路径；找不到返回空串。"""
    for p in SYSTEM_BUS_PATHS:
        try:
            if os.path.exists(p):
                return p
        except OSError:
            continue
    return ""


class SignalWatcher:
    """订阅 BlueZ 信号，持续写入 StateCache。"""

    def __init__(self, cache, log=None):
        self._cache = cache
        self._log = log or (lambda _m: None)
        self._thread = None
        self._stop = threading.Event()
        self._conn = None
        self._matched = False
        self._last_error = ""

    # -- 生命周期 -------------------------------------------------------
    def start(self):
        """启动订阅线程。返回是否成功启动（不代表已收到信号）。"""
        if dbusmini is None or btcache is None or self._cache is None:
            self._last_error = "dbusmini / btcache is not available"
            return False
        if self._thread is not None and self._thread.is_alive():
            return True

        path = system_bus_path()
        if not path:
            self._last_error = "the system bus socket was not found"
            self._log("BlueZ signal subscription skipped: %s" % self._last_error)
            return False

        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, args=(path,), name="bt-signal", daemon=True)
        self._thread.start()
        return True

    def stop(self):
        self._stop.set()
        try:
            if self._conn is not None:
                self._conn.close()
        except Exception:  # noqa: BLE001
            pass
        self._thread = None
        self._conn = None

    def alive(self):
        return bool(self._thread is not None and self._thread.is_alive())

    def status(self):
        return {
            "running": self.alive(),
            "matched": self._matched,
            "error": self._last_error,
            "cache": (self._cache.stats() if self._cache is not None else {}),
        }

    # -- 线程主体 -------------------------------------------------------
    def _run(self, bus_path):
        backoff = 1.0
        while not self._stop.is_set():
            try:
                self._connect_and_listen(bus_path)
                backoff = 1.0
            except Exception as e:  # noqa: BLE001
                self._last_error = "%s: %s" % (type(e).__name__, e)
                self._log("BlueZ signal subscription dropped: %s" % self._last_error)
                self._matched = False
            # 断线后按指数退避重连，最多 30 秒一次
            if self._stop.wait(backoff):
                break
            backoff = min(30.0, backoff * 2)

    def _connect_and_listen(self, bus_path):
        conn = dbusmini.connect(bus_path)
        self._conn = conn
        try:
            # 注册 AddMatch 规则
            for rule in btcache.match_rules():
                conn.call(
                    "org.freedesktop.DBus",
                    "/org/freedesktop/DBus",
                    "org.freedesktop.DBus",
                    "AddMatch",
                    "s", (rule,),
                )
            self._matched = True
            self._log("BlueZ signal subscription active (%d rules)"
                      % len(btcache.match_rules()))

            while not self._stop.is_set():
                msg = self._read_one(conn)
                if msg is None:
                    # 超时：继续等（不退出循环）
                    continue
                self._dispatch(msg)
        finally:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass
            self._conn = None

    def _read_one(self, conn):
        """读一条消息。超时返回 None（用 socket 超时实现，不忙等）。"""
        try:
            conn._sock.settimeout(1.0)
        except Exception:  # noqa: BLE001
            pass
        try:
            return dbusmini._read_message(conn._sock)
        except Exception as e:  # noqa: BLE001
            name = type(e).__name__
            # socket 超时是正常情况（没有信号时每秒醒一次检查 stop）
            if "timeout" in name.lower() or "Timeout" in str(e):
                return None
            raise

    def _dispatch(self, msg):
        """把一条 SIGNAL 消息交给 btcache 路由。"""
        if msg is None or getattr(msg, "type", 0) != btcache.SIGNAL:
            return
        member = getattr(msg, "member", "") or ""
        path = getattr(msg, "path", "") or ""
        iface = getattr(msg, "interface", "") or ""
        if not member:
            return
        body = self._decode_body(msg)
        try:
            btcache.route_signal(self._cache, path, iface, member, body)
        except Exception as e:  # noqa: BLE001
            self._log("Failed to apply a BlueZ signal (%s): %s" % (member, e))

    def _decode_body(self, msg):
        """把信号 body 解成 Python 结构。

        ⚠️ `dbusmini.Message` 只保留原始 body 字节和签名，不解码。
        这里按签名解出 `PropertiesChanged` 需要的形状：
            (s, a{sv}, as)
        以及 `InterfacesAdded` 需要的：
            (o, a{sa{sv}})

        解不出来就返回空元组 —— 路由层会当作「没有可用的字段」跳过，
        不会崩。
        """
        try:
            r = msg.reader()
            return _decode_by_signature(r, msg.signature or "")
        except Exception:  # noqa: BLE001
            return ()


def _decode_by_signature(reader, sig):
    """按签名解码 D-Bus body。

    ⚠️ 只覆盖**信号用到的类型**，不是通用解码器：
        s o g b u y n q i t x d a{sv} a{sa{sv}} as
    遇到不认识的类型就停下，已解出的部分照常返回 —— 宁可少解，
    也不要因为一个未知类型让整条信号丢掉。
    """
    out = []
    i = 0
    while i < len(sig):
        ch = sig[i]
        if ch == "a":
            # 数组：下一个字符是元素类型
            if i + 1 >= len(sig):
                break
            elem = sig[i + 1]
            # a{...} 是字典
            if elem == "{":
                close = sig.find("}", i + 2)
                if close < 0:
                    break
                kv = sig[i + 2:close]
                out.append(_decode_dict(reader, kv))
                i = close + 1
                continue
            out.append(_decode_array(reader, elem))
            i += 2
            continue
        out.append(_decode_one(reader, ch))
        i += 1
    return tuple(out)


def _decode_one(reader, ch):
    """解码单个标量类型。"""
    if ch in ("s", "o"):
        return reader.string()
    if ch == "g":
        return reader.signature()
    if ch == "b":
        return bool(reader.u32())
    if ch in ("u", "n", "q", "i"):
        return reader.u32()
    if ch == "y":
        return reader.byte()
    if ch in ("t", "x"):
        # 64 位整数：Reader 没有，手工读
        reader.align(8)
        return int.from_bytes(reader._take(8), "little", signed=(ch == "x"))
    if ch == "d":
        import struct as _struct
        reader.align(8)
        return _struct.unpack("<d", reader._take(8))[0]
    return None


def _decode_dict(reader, kv_sig):
    """解码 `a{sv}` 这类字典。

    D-Bus 字典的线格式：4 字节字节长度 + 补齐到 8 + 元素序列。
    每个元素是 key, value（按 8 字节对齐的结构体）。
    """
    # 数组长度前缀（字节数）
    nbytes = reader.u32()
    reader.align(8)
    end = reader.pos + nbytes
    out = {}
    kch = kv_sig[0] if kv_sig else "s"
    vch = kv_sig[1] if len(kv_sig) > 1 else "v"
    guard = 0
    while reader.pos < end and guard < 4096:
        guard += 1
        try:
            reader.align(8)
            key = _decode_one(reader, kch)
            if vch == "v":
                vsig = reader.signature()
                val = _decode_by_signature(reader, vsig)
                val = val[0] if len(val) == 1 else val
            else:
                val = _decode_one(reader, vch)
            if key is not None:
                out[key] = val
        except Exception:  # noqa: BLE001
            break
    # 确保位置对齐到数组末尾（防止半途退出导致后续解析错位）
    reader.pos = max(reader.pos, min(end, len(reader.data)))
    return out


def _decode_array(reader, elem_sig):
    """解码 `as` / `ao` 这类简单数组。"""
    nbytes = reader.u32()
    reader.align(_alignment_of(elem_sig))
    end = reader.pos + nbytes
    out = []
    guard = 0
    while reader.pos < end and guard < 4096:
        guard += 1
        try:
            out.append(_decode_one(reader, elem_sig))
        except Exception:  # noqa: BLE001
            break
    reader.pos = max(reader.pos, min(end, len(reader.data)))
    return out


def _alignment_of(ch):
    """各类型的对齐要求（D-Bus 规范 §"Alignment"）。"""
    if ch in ("y", "g", "v"):
        return 1
    if ch in ("n", "q"):
        return 2
    if ch in ("b", "i", "u", "s", "o", "a"):
        return 4
    if ch in ("x", "t", "d", "(", "{"):
        return 8
    return 4
