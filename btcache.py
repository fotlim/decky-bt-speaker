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
_DEV_RE = re.compile(r"/dev_([0-9A-Fa-f_]{17})$")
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

    # -- 读取（asyncio 线程调用）--------------------------------------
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
        want = "_" + (mac or "").upper().replace(":", "_")
        with self._lock:
            for path, t in self._transports.items():
                if want in path.upper():
                    return dict(t)
            return {}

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
    所以必须按 path 前缀过滤，再在 `route_signal` 里按 body 里的
    接口名二次分派。
    """
    return [
        # 设备 / 适配器 / 播放器 / transport 的属性变化
        "type='signal',sender='org.bluez',"
        "interface='org.freedesktop.DBus.Properties',member='PropertiesChanged',"
        "path_namespace='/org/bluez'",
        # 对象增删（新配对 / 删除 / transport 建立）
        "type='signal',sender='org.bluez',"
        "interface='org.freedesktop.DBus.ObjectManager',"
        "member='InterfacesAdded',path_namespace='/org/bluez'",
        "type='signal',sender='org.bluez',"
        "interface='org.freedesktop.DBus.ObjectManager',"
        "member='InterfacesRemoved',path_namespace='/org/bluez'",
    ]
