"""BlueZ 状态缓存：用 D-Bus 信号替代高频 CLI 轮询（v3.9.0）。

## 它解决什么问题

v3.9.0 之前，面板在播歌时每 2 秒跑一次 `status()`，内部并发调用
`bluetoothctl` / `busctl` / `wpctl` / `pactl` —— **每次都是十几个 fork**。
在 Deck 上这不是小开销：fork + exec 一个 `bluetoothctl` 约 20~40ms CPU，
十几次就是几百毫秒，而且会反复唤醒处于低功耗状态的 CPU。

而这些信息**变化频率远低于 2 秒一次**：
适配器开关、设备连接、曲目变化，都是「事件」而非「连续量」。

所以改成：**订阅 BlueZ 的 D-Bus 信号，维护内存状态，`status()` 读快照。**

## 为什么不是「完全不用 CLI」

有些数据 D-Bus 信号里没有：
- `Position`（播放位置）只通过轮询属性拿得到，不发信号
- WirePlumber 的音量 / 节点状态是另一条总线（用户总线）

所以设计是**混合**：
- 连接状态、曲目、编码器 → 信号驱动（本模块）
- 音量、节点 → 仍走原来的路径，但降到 IDLE 间隔

## 信号的三个来源

1. `org.freedesktop.DBus.Properties.PropertiesChanged`
   —— 设备属性（Connected / Trusted / RSSI）、适配器属性（Powered / Discoverable）
2. `org.bluez.MediaPlayer1` 的 PropertiesChanged
   —— 曲目（Track）、播放状态（Status）
3. `org.freedesktop.DBus.ObjectManager.InterfacesAdded/Removed`
   —— 设备对象增删（新配对 / 删除）

## 降级策略

信号连接失败（老 BlueZ、权限问题、总线不可用）时**自动退回轮询**：
`available()` 返回 False，调用方继续走原来的 CLI 路径。
不能因为订阅失败就让插件不能用。
"""

import json
import re
import threading

# D-Bus 消息类型（与 dbusmini 一致）
SIGNAL = 4

# 我们关心的 BlueZ 接口名
IFACE_DEVICE = "org.bluez.Device1"
IFACE_ADAPTER = "org.bluez.Adapter1"
IFACE_PLAYER = "org.bluez.MediaPlayer1"
IFACE_TRANSPORT = "org.bluez.MediaTransport1"
IFACE_PROPS = "org.freedesktop.DBus.Properties"
IFACE_OBJMGR = "org.freedesktop.DBus.ObjectManager"

# 从设备对象路径里取 MAC：
#   /org/bluez/hci0/dev_14_F6_D8_33_D4_42  ->  14:F6:D8:33:D4:42
#
# ⚠️ v3.9.0 真机修正：不能锚定结尾
# ---------------------------------
# 原来是 `r"/dev_([0-9A-Fa-f_]{17})$"`，要求路径**以 MAC 结尾**。
# 真机上 transport 对象长这样（2026-12-09 实测）：
#
#     /org/bluez/hci0/dev_14_F6_D8_33_D4_42/sep55/fd0
#                                       ^^^^^^^ 后面还有两段
#
# 于是 `mac_from_path()` 对这种路径返回空字符串。当时没造成故障，
# 只因为 `apply_transport()` 是按**完整路径**存、`transport_for()`
# 用子串匹配 —— 绕开了这个函数。但任何人以后想「从 transport 路径
# 反推是哪台设备」都会拿到空串。
#
# 去掉 `$` 锚定即可：MAC 段后面跟不跟子路径都能取到。
# `/dev_` 前缀足够特异，不会误匹配到别的对象。
_DEV_RE = re.compile(r"/dev_([0-9A-Fa-f_]{17})(?:/|$)")
# player / transport 路径
_PLAYER_RE = re.compile(r"/(?:avrcp/)?player(\d+)$")
_TRANSPORT_RE = re.compile(r"/fd(\d+)$")


def mac_from_path(path):
    """`/org/bluez/hci0/dev_14_F6_D8_33_D4_42` -> `14:F6:D8:33:D4:42`。"""
    m = _DEV_RE.search(path or "")
    if not m:
        return ""
    return m.group(1).replace("_", ":").upper()


def is_player_path(path):
    return bool(_PLAYER_RE.search(path or ""))


def is_transport_path(path):
    return bool(_TRANSPORT_RE.search(path or ""))


def parse_changed(interface, changed):
    """从 `PropertiesChanged` 的 `changed` dict 里挑出我们关心的字段。

    `changed` 的形状是 `{属性名: 值}`，值可能是 str / bool / int / dict。
    只保留状态机需要的字段，其余丢掉 —— 缓存不该变成 BlueZ 的镜像。
    """
    out = {}
    if not isinstance(changed, dict):
        return out

    if interface == IFACE_DEVICE:
        for k in ("Connected", "Trusted", "Paired", "Blocked", "Name", "Alias",
                  "RSSI", "Icon"):
            if k in changed:
                out[k] = changed[k]
    elif interface == IFACE_ADAPTER:
        for k in ("Powered", "Discoverable", "Discovering", "Alias"):
            if k in changed:
                out[k] = changed[k]
    elif interface == IFACE_PLAYER:
        for k in ("Status", "Track", "Position"):
            if k in changed:
                out[k] = changed[k]
    elif interface == IFACE_TRANSPORT:
        for k in ("State", "Codec", "Volume", "Delay"):
            if k in changed:
                out[k] = changed[k]
    return out


class StateCache:
    """BlueZ 状态的内存快照。

    ⚠️ 线程安全：信号由后台线程写入，`status()` 由 asyncio 线程读取。
    用一把锁保护所有读写 —— 状态量很小（几十个字段），锁竞争可以忽略。
    """

    def __init__(self, log=None):
        self._log = log or (lambda _m: None)
        self._lock = threading.Lock()
        # 适配器属性：{"powered": bool, "discoverable": bool, ...}
        self._adapter = {}
        # 设备：{mac: {"connected": bool, "name": str, ...}}
        self._devices = {}
        # 播放器：{path: {"status": str, "track": dict}}
        self._players = {}
        # transport：{path: {"state": str, "codec": int}}
        self._transports = {}
        # 播种的 transport 属性（按 MAC）。真实信号优先。
        self._seeded_transports = {}
        # 信号是否真的在工作（收到过至少一个事件）
        self._alive = False
        self._events = 0

    # -- 写入（信号线程调用）------------------------------------------
    def apply_device(self, path, interface, changed):
        mac = mac_from_path(path)
        if not mac:
            return
        fields = parse_changed(interface, changed)
        if not fields:
            return
        with self._lock:
            d = self._devices.setdefault(mac, {})
            for k, v in fields.items():
                d[k.lower()] = v
            self._alive = True
            self._events += 1

    def apply_adapter(self, path, interface, changed):
        fields = parse_changed(interface, changed)
        if not fields:
            return
        with self._lock:
            for k, v in fields.items():
                self._adapter[k.lower()] = v
            self._alive = True
            self._events += 1

    def apply_player(self, path, interface, changed):
        """记录播放器属性变化（`Status` / `Track` / `Position`）。

        ⚠️ 目前**没有生产代码读它** —— 曲目元数据仍然走
        `metadata.py` 的 `busctl` 子进程路径。

        那为什么还要收：

        1. `AddMatch` 是按 `path_namespace='/org/bluez'` 订阅的，
           过滤不掉播放器信号 —— 数据反正已经在手上，丢掉不如存下
        2. `Track` 是 `a{sv}` 嵌套字典，正好是 `_decode_dict()` 最难的
           分支。让它在真实信号里跑起来，等于给解码器多一条实战路径
        3. 以后要省掉 `metadata.py` 的那几次 fork，这里是现成的数据源

        所以**只保留写入，不暴露读取**。没有 `player_for()` ——
        一个没人调用的访问器只会让后来的人以为这条路径在用。
        """
        fields = parse_changed(interface, changed)
        if not fields:
            return
        with self._lock:
            p = self._players.setdefault(path, {})
            for k, v in fields.items():
                p[k.lower()] = v
            self._alive = True
            self._events += 1

    def apply_transport(self, path, interface, changed):
        fields = parse_changed(interface, changed)
        if not fields:
            return
        with self._lock:
            t = self._transports.setdefault(path, {})
            for k, v in fields.items():
                t[k.lower()] = v
            self._alive = True
            self._events += 1

    def drop_path(self, path):
        """对象被移除（InterfacesRemoved）时清掉它的缓存。"""
        mac = mac_from_path(path)
        with self._lock:
            if mac:
                self._devices.pop(mac, None)
            self._players.pop(path, None)
            self._transports.pop(path, None)

    def seed_device(self, mac, connected=True, name=""):
        """用一次 CLI 查询的结果**播种**设备状态。

        ⚠️⚠️ v3.9.0 真机发现的缺陷：缓存从空开始，永远不知道已连的设备
        ------------------------------------------------------------------
        信号订阅只能收到**订阅之后发生**的变化。而插件启动时，手机往往
        早就连好了 —— `Connected: true` 那条信号在几小时前就发过了。

        实测（2026-12-09）：手机已连、`bluetoothctl devices Connected`
        能看到它、`MediaTransport1` 也有数据，但

            cache.stats() = {"alive": true, "events": 12, "devices": 0, ...}
            cache.connected_macs() = []

        于是 `_read_codec()` 的「路径 0」（零 fork 的缓存快路径）永远
        进不去 —— 它第一行就是 `if macs:`。整个信号订阅等于白做，
        每次都退化到 CLI。而 CLI 路径能拿到编码器，所以**功能看起来
        正常**，只是性能收益完全没兑现。

        ## 为什么用「播种」而不是「启动时全量枚举」

        全量枚举要 fork `busctl tree` + 逐个读属性，那正是我们想省的。
        只播种**已连接设备的 MAC**（一次 `bluetoothctl devices Connected`，
        一次 fork），属性仍然等信号来填。这样：

        - 启动成本：1 次 fork（原本每条路径都要 fork 好几次）
        - 之后：纯信号，零 fork
        - 漏掉的信号：由 `_invalidate_signal_cache()` 在写操作后兜底

        ## 为什么 connected 要单独传

        `bluetoothctl devices Connected` 只列出已连接的，所以调用方传
        `connected=True`。但 `Paired` 状态未知 —— 留空，等信号来补。
        """
        mac = (mac or "").upper()
        if not mac:
            return
        with self._lock:
            d = self._devices.setdefault(mac, {})
            d["connected"] = bool(connected)
            if name:
                d["name"] = name
            # 不增加 `_events`：播种不算「收到信号」。
            # `available()` 的语义是「订阅真的在工作」，靠信号证明，
            # 不能靠我们自己灌的数据自我证明。

    def seed_transport(self, mac, codec=None, state="", volume=None):
        """播种 transport 属性（启动时一次性成本）。

        为什么需要：信号只带**变化的那一个属性**。真机上改
        音量后缓存里只有 `volume`，没有 `codec`，
        于是 `_read_codec()` 的零 fork 快路径永远进不去。

        播种一次把 `codec` / `state` / `volume` 全填上，之后信号
        只需要更新变化的那个字段。

        不增加 `_events` —— 和 `seed_device()` 一样，播种不算「收到信号」。
        """
        mac = (mac or "").upper()
        if not mac:
            return
        cur = self._seeded_transports.setdefault(mac, {})
        if codec is not None:
            cur["codec"] = codec
        if state:
            cur["state"] = state
        if volume is not None:
            cur["volume"] = volume

    def adapter(self):
        with self._lock:
            return dict(self._adapter)

    def device(self, mac):
        with self._lock:
            return dict(self._devices.get((mac or "").upper(), {}))

    def connected_macs(self):
        with self._lock:
            return [m for m, d in self._devices.items() if d.get("connected")]

    def transport_for(self, mac):
        """取该设备的 transport 属性（播种的 + 信号更新的合并）。

        ⚠️ v3.9.0 真机缺陷：信号只带**变化的那一个属性**
        ------------------------------------------------------------------
        真机实测：改 `Volume` 后收到信号，缓存里只有

            {"volume": 70}

        没有 `codec`。而 `_read_codec()` 的零 fork 快路径要求
        `codec is not None`，于是又退回 CLI —— 信号白收了。

        所以播种时不只播 MAC，还把 transport 的当前属性一并
        灌进去。信号来了就覆盖对应字段。
        """
        want = "_" + (mac or "").upper().replace(":", "_")
        out = dict(self._seeded_transports.get((mac or "").upper(), {}))
        with self._lock:
            for path, t in self._transports.items():
                if want in path.upper():
                    # 真实信号优先（覆盖播种值）
                    out.update(t)
        return out
    def available(self):
        """信号是否真的在工作。没收到过任何事件时返回 False。"""
        with self._lock:
            return self._alive

    def stats(self):
        with self._lock:
            return {
                "alive": self._alive,
                "events": self._events,
                "devices": len(self._devices),
                "players": len(self._players),
                "transports": len(self._transports),
            }

    def clear(self):
        """清空所有缓存（插件卸载 / 重连时调用）。

        ⚠️ `_events` 也要重置：它的语义是「**当前这次订阅**收到了多少
        事件」。如果 clear 后还留着旧计数，`available()` 会在新连接
        还没收到任何信号时就返回 True —— 那会让调用方以为信号在工作，
        从而跳过 CLI 兜底路径，拿到空数据。

        `_alive` 一起归 False，等新事件到达再置真。
        """
        with self._lock:
            self._adapter.clear()
            self._devices.clear()
            self._players.clear()
            self._transports.clear()
            # ⚠️ v3.9.0 真机后修正：播种的 transport 属性也要清。
            #
            # 漏掉它会造成一种新形态的「脏缓存」：
            # `_invalidate_signal_cache()` 在断开设备 / 重启 agent
            # 后调 `clear()`，但 `_seeded_transports` 里还留着上一次
            # 协商的 codec。于是 `transport_for()` 仍返回旧的
            # codec，`_read_codec()` 快路径会拿它当真 ——
            # 表现是「明明断了 / 换了编码器，界面还显示旧的」。
            self._seeded_transports.clear()
            self._alive = False
            self._events = 0


def route_signal(cache, path, interface, member, body):
    """把一条 D-Bus 信号分派给缓存。返回是否处理了。

    这个函数是**纯函数**（除了写 cache），便于用夹具测试信号解析，
    不需要真的连 D-Bus —— 这是能在没有真机时验证这部分逻辑的关键。
    """
    if cache is None:
        return False

    if member == "PropertiesChanged":
        # body: (interface_name, changed_dict, invalidated_list)
        iface = ""
        changed = {}
        if isinstance(body, (list, tuple)) and len(body) >= 2:
            iface = body[0] if isinstance(body[0], str) else ""
            changed = body[1] if isinstance(body[1], dict) else {}
        if iface == IFACE_DEVICE:
            cache.apply_device(path, iface, changed)
        elif iface == IFACE_ADAPTER:
            cache.apply_adapter(path, iface, changed)
        elif iface == IFACE_PLAYER:
            cache.apply_player(path, iface, changed)
        elif iface == IFACE_TRANSPORT:
            cache.apply_transport(path, iface, changed)
        else:
            return False
        return True

    if member == "InterfacesRemoved":
        # body: (interfaces_list,)
        cache.drop_path(path)
        return True

    if member == "InterfacesAdded":
        # body: (object_path, interfaces_dict)
        # 新设备对象出现：把它的初始属性灌进缓存
        if isinstance(body, (list, tuple)) and len(body) >= 2:
            ifaces = body[1] if isinstance(body[1], dict) else {}
            for iface, props in ifaces.items():
                if iface == IFACE_DEVICE:
                    cache.apply_device(path, iface, props)
                elif iface == IFACE_ADAPTER:
                    cache.apply_adapter(path, iface, props)
                elif iface == IFACE_PLAYER:
                    cache.apply_player(path, iface, props)
                elif iface == IFACE_TRANSPORT:
                    cache.apply_transport(path, iface, props)
        return True

    return False


def match_rules():
    """要注册的 D-Bus AddMatch 规则。

    为什么不用 `interface='org.bluez.Device1'` 一条通吃：
    BlueZ 的 PropertiesChanged 是从 `org.freedesktop.DBus.Properties`
    接口发出的，`interface=` 过滤的是**信号所属接口**，不是属性所属接口。
    所以按 path 前缀过滤，再在 `route_signal` 里按 body 里的接口名二次分派。

    ⚠️⚠️ v3.9.0 真机致命缺陷：`path_namespace` 会过滤掉**所有**信号
    ------------------------------------------------------------------
    原规则用的是 `path_namespace='/org/bluez'`，注释还写着「按 path 前缀
    过滤」—— 但 `path_namespace` 的语义是「**该对象或它的子对象**」，
    而 D-Bus 规范里它匹配的是 `path == namespace` 或
    `path` 以 `namespace + "/"` 开头……

    实测（2026-12-09，手机连着、音频在传）：

        A  path_namespace='/org/bluez'   ->   0 条 / 30 秒
        B  仅 PropertiesChanged（无 path）->  10 条 / 30 秒
        C  仅 sender='org.bluez'         ->  10 条 / 30 秒

    同一时间窗口、并行两个连接，A 是 0、B 是 10。信号全部来自

        /org/bluez/hci0/dev_14_F6_D8_33_D4_42/avrcp/player0

    也就是说：**订阅了三条规则、全部返回 OK、日志显示
    "active (3 rules)"，实际一条信号都收不到。** 缓存永远空，
    `_read_codec()` 的零 fork 快路径永远进不去，整个 D-Bus 订阅
    等于没做 —— 而日志上看起来一切正常。

    这是本项目最难发现的一类缺陷：**没有报错、没有异常、日志说成功、
    只是什么都没发生**。

    ## 修复

    去掉 `path_namespace`，只按 `sender` + `interface` + `member` 过滤，
    在 `route_signal()` 里按 body 的接口名分派（本来就要做这一步）。

    代价：会收到 BlueZ 所有对象的 PropertiesChanged，包括我们不关心的
    （比如 `GattCharacteristic1`）。但 BlueZ 的信号总量很小 ——
    实测 30 秒 10 条，全是播放器状态。多收几条再丢弃，远比「收不到」
    便宜。
    """
    return [
        # 设备 / 适配器 / 播放器 / transport 的属性变化。
        # ⚠️ 不要加 path_namespace —— 见上面真机实测。
        "type='signal',sender='org.bluez',"
        "interface='org.freedesktop.DBus.Properties',member='PropertiesChanged'",
        # 对象增删（新配对 / 删除 / transport 建立）
        "type='signal',sender='org.bluez',"
        "interface='org.freedesktop.DBus.ObjectManager',member='InterfacesAdded'",
        "type='signal',sender='org.bluez',"
        "interface='org.freedesktop.DBus.ObjectManager',member='InterfacesRemoved'",
    ]
