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
import socket
import struct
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


class _ReadTimeout(Exception):
    """读超时（不是故障）。

    单独一个异常类型是为了让 `_run()` 能区分「安静」和「坏了」：
    超时要立刻重连，故障才指数退避。
    """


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

    # 读超时（秒）。超时后**断开重连**而不是继续读 ——
    # 原因见 `_read_one()` 的说明：超时可能发生在读到一半，
    # 继续读会让消息流永久错位。
    #
    # 为什么是 30 秒而不是 1 秒：每次超时都要重连一次（重连要重新
    # AUTH + Hello + AddMatch，约 10ms）。1 秒一次在安静时太浪费，
    # 30 秒一次可以接受；而真机上 BlueZ 的信号通常不会 30 秒都没有
    # （哪怕没有设备变化，RSSI 也会定期更新）。
    READ_TIMEOUT = 5.0

    # 连续失败多少次就彻底放弃重连。
    #
    # 为什么需要上限：权限不足、老 BlueZ 没有 ObjectManager 这类问题是
    # **永久性**的 —— 重连一万次也一样失败。无上限重连的后果是：
    #   - 后台线程永远在「失败 → 退避 → 重试」
    #   - 日志被同一个错误反复刷（30 秒一条，一天 2880 条）
    #   - `alive()` 一直为 True，调用方以为订阅在工作
    #
    # 6 次 × 指数退避（1+2+4+8+16+30 ≈ 61 秒）足够扛过 BlueZ 重启这类
    # 短暂故障，又不至于在永久性故障上死循环。
    MAX_FAILS = 6

    def __init__(self, cache, log=None):
        self._cache = cache
        self._log = log or (lambda _m: None)
        self._thread = None
        self._stop = threading.Event()
        self._conn = None
        self._matched = False
        self._last_error = ""
        self._gave_up = False
        # 跨 recv 的字节缓冲（见 _read_one 里关于超时错位的说明）
        self._buf = bytearray()
        # 设备连上时的回调（用来补播 transport 属性）。
        # 见 `_dispatch()` 里关于「为什么需要这个」的说明。
        self.on_device_connected = None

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
            # 已彻底放弃重连（永久性故障）。调用方据此决定是否还等信号。
            "gave_up": self._gave_up,
            "error": self._last_error,
            "cache": (self._cache.stats() if self._cache is not None else {}),
        }

    # -- 线程主体 -------------------------------------------------------
    def _run(self, bus_path):
        """订阅主循环：连接 → 读信号 → 断开 → 重连。

        ⚠️ 超时和真故障必须区别对待：

        - **读超时**（30 秒没信号）是**正常情况**，重连后立刻恢复，
          不增长退避。否则「安静 30 秒 → 退避 30 秒」会让实际重连间隔
          变成 60 秒，信号延迟翻倍。
        - **真故障**（总线不可用、权限不足、协议错误）才指数退避，
          避免在明显坏掉的情况下疯狂重连刷日志。
        """
        backoff = 1.0
        fails = 0
        while not self._stop.is_set():
            timed_out = False
            try:
                self._connect_and_listen(bus_path)
                backoff = 1.0
                fails = 0
            except _ReadTimeout:
                # 正常情况：连接是好的，只是暂时没有信号。
                # 立刻重连，不增长退避、不刷日志。
                timed_out = True
                self._last_error = ""
                self._log("No BlueZ signal for %.0fs; reconnecting"
                          % self.READ_TIMEOUT)
            except Exception as e:  # noqa: BLE001
                fails += 1
                self._last_error = "%s: %s" % (type(e).__name__, e)
                self._matched = False
                # ⚠️ 只在**前几次**失败时打日志。
                #
                # 权限不足 / 老 BlueZ 没有 ObjectManager 这类问题是**永久性**的：
                # 重连一万次也一样失败。每次失败都打一行日志，
                # 在真机上就是「日志被同一个错误刷满」——
                # 用户想找别的问题时先被淹掉。
                if fails <= 3:
                    self._log("BlueZ signal subscription dropped: %s"
                              % self._last_error)

                # 连续失败到上限就**彻底放弃**，不再重连。
                # 调用方（`main.py`）会看到 `alive()` 变 False，
                # 各读取路径继续走 CLI 轮询 —— 功能不受影响。
                if fails >= self.MAX_FAILS:
                    self._log(
                        "BlueZ signal subscription gave up after %d attempts "
                        "(%s); continuing with CLI polling"
                        % (fails, self._last_error))
                    self._gave_up = True
                    return

            if timed_out:
                # 短暂停顿（100ms）避免极端情况下空转，然后立刻重连
                if self._stop.wait(0.1):
                    break
                continue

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
                # ⚠️ 读超时**不是故障** —— `select` 只是说这段时间没数据，
                # socket 缓冲区完好，连接健康。继续循环即可，不要重连。
                #
                # 上一版在这里让异常冒到 `_run()` 重连，结果每次重连都把
                # 当前连接上已排队未读的信号扔掉 —— 真机上表现为
                # 「订阅日志一切正常，但缓存永远是空的」。
                try:
                    msg = self._read_one(conn)
                except _ReadTimeout:
                    continue
                self._dispatch(msg)
        finally:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass
            self._conn = None

    def _read_one(self, conn):
        """读一条消息，**跨超时保留已读字节**。

        ⚠️⚠️ v3.9.0 真机致命缺陷的完整历程
        ------------------------------------
        这一段前后改了三次，每次都在真机上被推翻。记录下来，因为
        最终方案和最初的三次猜测都不一样。

        ### 第 1 版：`settimeout(1)` + 返回 None 继续
        超时会**打断 `recv`**，而已读的字节已经消费掉了。
        `_read_message` 内部要多次 `recv` 拼一条消息（16 字节头 →
        头字段 → body），读到一半超时后，下次从头读，拿到的是上一条
        消息的**后半截**。整个流永久错位。

        ### 第 2 版：超时后断开重连
        不会错位了，但**一条信号也收不到**。日志显示每 30 秒重连：
            17:46:17 subscription active
            17:46:47 subscription active
        重连会丢弃当前连接上已排队未读的信号，而 BlueZ 信号稀疏
        （30 秒可能就几条）—— 每次重连正好把攒下的全扔掉。

        ### 第 3 版：`select` 探测
        直觉上最干净（只探测、不消费字节），但真机实测收不到：
            select 探测             -> 0 条 / 8 秒
            settimeout + continue   -> 2 条 / 8 秒
        原因没深究，结论是**这个 socket 上 select 不可靠**。

        ### 真机最终定位（2026-12-09）
        用不同超时重复实验，结果极其反直觉：
            timeout=1.0  触发 1 次  -> 0 条
            timeout=2.0  触发 1 次  -> 6 条
            timeout=1.0  触发 3 次  -> 0 条
            timeout=5.0  触发 3 次  -> 3 条
        **超时越短，收到的越少** —— 这正是「超时打断 recv 丢字节」
        的特征。超时 1 秒时，一条消息的多段 `recv` 之间很容易被切断，
        每次切断就丢一段，于是永远凑不出完整消息。

        ### 正确方案：自己做缓冲，超时不再丢字节

        核心思路：**永远不让超时发生在消息中间**。
        自己维护 `self._buf`，每次从 socket 读到的字节先追加进去，
        然后只在缓冲区里**够不够一条完整消息**上做判断：

        - 不够 16 字节头 → 继续 recv（超时就 `raise _ReadTimeout`，
          但 `self._buf` 原样保留，一个字节都没丢）
        - 够头了 → 算出整条消息总长，不够就继续 recv
        - 够了 → 从缓冲区切出这条消息解析，剩余字节留给下一条

        这样超时只意味着「这条消息还没收完」，下次接着收，
        **不存在错位**。而且不需要重连、不需要 select。
        """
        # 先把缓冲区填到至少 16 字节（定长头）
        while len(self._buf) < 16:
            if not self._fill(conn):
                raise _ReadTimeout("no signal within %.0fs" % self.READ_TIMEOUT)

        head = bytes(self._buf[:16])
        body_len = struct.unpack("<I", head[4:8])[0]
        fields_len = struct.unpack("<I", head[12:16])[0]
        pad = (-(16 + fields_len)) % 8
        total = 16 + fields_len + pad + body_len

        # 再填到整条消息长度
        while len(self._buf) < total:
            if not self._fill(conn):
                raise _ReadTimeout("incomplete message (%d/%d bytes)"
                                   % (len(self._buf), total))

        raw = bytes(self._buf[:total])
        del self._buf[:total]
        return dbusmini._parse_message(raw[:16], raw[16:])

    def _fill(self, conn):
        """从 socket 读一段追加到 `self._buf`。超时返回 False（不丢字节）。"""
        try:
            conn._sock.settimeout(self.READ_TIMEOUT)
            chunk = conn._sock.recv(65536)
        except socket.timeout:
            return False
        except (OSError, ValueError) as e:
            raise _ReadTimeout("recv failed: %s" % e)
        if not chunk:
            # 对端关闭 —— 这是真故障，让 `_run` 走重连
            raise ConnectionError("the D-Bus server closed the connection")
        self._buf += chunk
        return True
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
            return

        # ⚠️ v3.9.0 真机缺陷：设备连上时要补播 transport 属性。
        #
        # 启动时的播种只能覆盖「插件启动时设备已连」这种情况。
        # 真机上更常见的是反过来：**插件先启动，手机后连**。
        # 那时启动时的播种什么都拿不到（没设备、没 transport），
        # 而之后收到的只有「Connected: true」—— 它不带 codec。
        #
        # 于是缓存里永远没有 codec，零 fork 快路径永远进不去 ——
        # 而界面上只是「编码器显示为空」，不报错。
        #
        # 所以在这里检测「设备变成已连接」，通知上层去补一次。
        if (self.on_device_connected is not None
                and member == "PropertiesChanged"
                and iface == btcache.IFACE_PROPS
                and isinstance(body, (list, tuple)) and len(body) >= 2
                and body[0] == btcache.IFACE_DEVICE
                and isinstance(body[1], dict)
                and body[1].get("Connected") is True):
            try:
                self.on_device_connected(path)
            except Exception as e:  # noqa: BLE001
                self._log("on_device_connected callback failed: %s" % e)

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


def _match_brace(sig, start):
    """从 `start`（指向 `{`）开始找配对的 `}`，返回其下标。

    ⚠️⚠️ v3.9.0：不能用 `sig.find("}")`
    -------------------------------------
    嵌套签名 `a{sa{sv}}` 里有**两个** `}`：

        a { s a { s v } }
        ^ ^       ^
        | |       └── 内层的，位置 7
        | └── 外层的，位置 9
        └── 起点

    `sig.find("}", i + 2)` 会命中内层那个，于是 kv 被截成 `'sa{sv'` ——
    少了收尾的 `}`，后续递归解析就全乱了。

    必须做**配对计数**：遇到 `{` 加一，遇到 `}` 减一，归零时就是配对位置。
    """
    depth = 0
    for i in range(start, len(sig)):
        if sig[i] == "{":
            depth += 1
        elif sig[i] == "}":
            depth -= 1
            if depth == 0:
                return i
    return -1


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
                # ⚠️ 必须配对匹配，不能用 find("}") —— 嵌套签名会命中内层
                close = _match_brace(sig, i + 1)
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
    """解码单个标量类型。

    ⚠️⚠️ v3.9.0：`n` / `q` 是 **16 位**，原来按 4 字节读
    ------------------------------------------------------
    原来的分支是 `if ch in ("u", "n", "q", "i"): return reader.u32()`
    —— 把 16 位的 `n`（int16）/ `q`（uint16）和 32 位的 `u` / `i` 归成
    一类，一律读 4 字节。

    后果不是「数值略有偏差」，而是**后续所有字段全部错位**：

        q 64 的线上字节     40 00
        按 u32 读需要 4 字节  40 00 ?? ??

    真实信号里 `q` 后面紧跟别的字段，于是读到的是「64 加上下一个字段
    的低 16 位」，而且游标多走了 2 字节，后面每一个字段都跟着错。

    这个 bug 对本版影响最直接：`org.bluez.MediaTransport1.Volume`
    正是 `q`（0-127 绝对音量）。而 Volume 是本版新增的「从传输接口
    拿音量百分比」的数据来源 —— 也就是说这个功能在真机上必然读错。

    之前 201 项 D-Bus 测试全绿，是因为 `tests_fakebus.py` 的
    `build_signal` 把 `n` / `q` 写成了正确的 2 字节，但从来没有
    用 `q` 单独跑过 `_decode_by_signature` —— writer 和 reader 之间
    唯一被覆盖的类型是 `s` / `u` / `b` / `y`。
    """
    if ch in ("s", "o"):
        return reader.string()
    if ch == "g":
        return reader.signature()
    if ch == "b":
        return bool(reader.u32())
    if ch == "u":
        return reader.u32()
    if ch == "i":
        return reader.i32()
    if ch == "n":
        return reader.i16()
    if ch == "q":
        return reader.u16()
    if ch == "y":
        return reader.byte()
    if ch == "t":
        return reader.u64()
    if ch == "x":
        return reader.i64()
    if ch == "d":
        return reader.double()
    return None


def _decode_dict(reader, kv_sig):
    """解码 `a{sv}` / `a{sa{sv}}` 这类字典。

    D-Bus 字典的线格式：4 字节字节长度 + 补齐到 8 + 元素序列。
    每个元素是 key, value（按 8 字节对齐的结构体）。

    ⚠️⚠️ v3.9.0：`a{sa{sv}}`（`InterfacesAdded` 的签名）原来解错了
    -----------------------------------------------------------------
    原来只处理 `vch == "v"` 的变体，其他情况走 `_decode_one(reader, vch)`。
    但嵌套字典的值类型是 `a{sv}` —— 一个**以 `a` 开头的复合类型**，
    `_decode_one` 只认标量，遇到 `a` 返回 `None`。

    于是 `InterfacesAdded` 解出来是：

        {'org.bluez.Device1': None, '<一串垃圾字节>': None}

    键被截断、值全空、还多出垃圾条目 —— 因为值没被正确消费，
    读指针停在了错误位置，后续把 body 字节当成新键继续读。

    后果：`InterfacesAdded` 完全失效（新设备不会进缓存），
    而且**不报错** —— 又是静默失效。

    ## 修复

    值的类型如果是复合类型（`a` / `(` / `{`），递归调用
    `_decode_by_signature` 处理完整类型，而不是丢给标量解码器。
    """
    # 数组长度前缀（字节数）
    nbytes = reader.u32()
    reader.align(8)
    end = reader.pos + nbytes
    out = {}
    kch = kv_sig[0] if kv_sig else "s"
    vch = kv_sig[1:] if len(kv_sig) > 1 else "v"
    guard = 0
    while reader.pos < end and guard < 4096:
        guard += 1
        try:
            reader.align(8)
            key = _decode_one(reader, kch)
            if vch == "v":
                # 变体：先读签名，再按签名解码
                vsig = reader.signature()
                val = _decode_by_signature(reader, vsig)
                val = val[0] if len(val) == 1 else val
            elif vch.startswith("a") or vch.startswith("(") or vch.startswith("{"):
                # 复合类型（嵌套数组 / 结构体 / 字典）：
                # 必须走完整的签名解码，不能当标量处理
                val = _decode_by_signature(reader, vch)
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
