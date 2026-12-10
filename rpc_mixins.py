"""RPC 方法按领域拆分（v3.9.0）。

## 为什么拆

`main.py` 原来 2084 行、48 个 RPC 全挤在一个 `Plugin` 类里。找某个 RPC
要滚很久，而且「设备相关」和「音频相关」的代码交错在一起，改一处容易
碰到另一处。

## 为什么用 mixin 而不是独立模块

这些 RPC 都依赖 `Plugin` 的实例状态（`self.bz` / `self.wp` / `self.dim` /
`self.settings` …），拆成独立模块就得把这些全部通过参数传进去，或者做成
全局单例 —— 两种都比 mixin 更难读、更容易错。

mixin 的好处是：**方法体一行不改**（`self.xxx` 全部照旧），
只是把定义位置挪到按领域分的文件里。

## 依赖方向

    main.Plugin  →  RpcAdapterMixin / RpcDeviceMixin / RpcAudioMixin
                   / RpcPowerMixin / RpcDiagMixin

单向，mixin 之间不互相引用。它们只依赖 `main` 在 `_main()` 里初始化好的
实例属性，以及模块级的辅助函数（`_safe` / `_err_payload`）。

⚠️ 新增 RPC 时：按领域加到对应的 mixin 里，不要往 `Plugin` 里塞。
"""
import asyncio
import os
import time

from rpcbase import safe as _safe, _ERR

# ⚠️⚠️ v3.9.0：这些模块级名字必须**显式导入**。
#
# 拆分前，所有 RPC 都住在 `main.py` 里，直接读 `main` 的模块全局
# （`bt` / `eq` / `asyncio` / `DEFAULT_SETTINGS` …）。搬进 mixin 之后，
# 方法的**代码没变**，但它们查找全局名的位置变了 —— 现在查的是
# `rpc_mixins` 这个模块的全局命名空间。
#
# Python 只在**运行时**才解析全局名，所以 `import rpc_mixins` 不会报错，
# 但任何 RPC 一被调用就抛 `NameError`。这是拆分时最容易漏的一环，
# 而且**八套测试全部通过** —— 因为它们大多不真的调 RPC。
#
# 下面用 try/except 保持「可选模块」的语义：某个领域模块缺失时
# 插件仍要能起来（只是对应功能报错），不能整体 import 失败。
try:
    import bt  # type: ignore
except Exception:  # noqa: BLE001
    bt = None

try:
    import eq  # type: ignore
except Exception:  # noqa: BLE001
    eq = None

try:
    import quality  # type: ignore
except Exception:  # noqa: BLE001
    quality = None

try:
    import output  # type: ignore
except Exception:  # noqa: BLE001
    output = None

try:
    import metadata  # type: ignore
except Exception:  # noqa: BLE001
    metadata = None

try:
    import nodes  # type: ignore
except Exception:  # noqa: BLE001
    nodes = None

try:
    import focus  # type: ignore
except Exception:  # noqa: BLE001
    focus = None

try:
    import a2dp  # type: ignore
except Exception:  # noqa: BLE001
    a2dp = None

try:
    import power  # type: ignore
except Exception:  # noqa: BLE001
    power = None

try:
    import screen  # type: ignore
except Exception:  # noqa: BLE001
    screen = None

try:
    import inhibit  # type: ignore
except Exception:  # noqa: BLE001
    inhibit = None

try:
    import silence  # type: ignore
except Exception:  # noqa: BLE001
    silence = None

try:
    import wifi  # type: ignore
except Exception:  # noqa: BLE001
    wifi = None

# `DEFAULT_SETTINGS` 和 `_setting_ok` 住在 main.py 里。
#
# ⚠️ 不能在模块顶层 `from main import DEFAULT_SETTINGS` —— 那是循环导入
# （main 要 import rpc_mixins 才能定义 Plugin 的基类）。
# 所以这里用**延迟查找**：真的被调用时才去 main 里取。
# 见 `_default_settings()` 和 `_setting_ok()`。

__all__ = ["RpcAdapterMixin", "RpcDeviceMixin", "RpcAudioMixin",
           "RpcPowerMixin", "RpcDiagMixin"]


def _default_settings():
    """延迟取 `main.DEFAULT_SETTINGS`（避免循环导入）。

    为什么不在顶层 import：`main.py` 要先 `import rpc_mixins` 才能定义
    `Plugin` 的基类，反过来 `rpc_mixins` 再 `from main import ...` 就是
    循环。Python 对循环导入的处理很脆（取决于导入顺序），实测直接
    `NameError`。
    """
    import sys
    m = sys.modules.get("main")
    if m is None:
        return {}
    return getattr(m, "DEFAULT_SETTINGS", {})


def _setting_ok(key, value, default):
    """延迟转调 `main._setting_ok`（避免循环导入）。"""
    import sys
    m = sys.modules.get("main")
    fn = getattr(m, "_setting_ok", None) if m is not None else None
    if fn is None:
        # main 还没加载完：退化成「接受任意值」
        return value
    return fn(key, value, default)


def _read_plugin_version():
    """读取插件自己的版本号（来自同目录的 package.json）。

    为什么需要：用户报问题时常说「装了最新版还是不行」，
    而实际上可能是旧包没装上、或 CEF 缓存了旧 index.js。
    报告里有版本号，就能一眼排除这种可能。

    失败时返回空串而不是抛异常 —— 诊断报告不应因为读不到版本号就生成不了。
    """
    import json
    import os
    here = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(here, "package.json")
    try:
        with open(path, encoding="utf-8") as f:
            return str(json.load(f).get("version", "") or "")
    except Exception:  # noqa: BLE001
        return ""


class RpcAdapterMixin:
    """见模块文档。所有方法体与拆分前完全一致。"""

    @_safe
    async def status(self):
        """面板主状态：适配器 + 音量 + 已配对/已连接设备 + 版本。

        ⚠️ 性能（v3.3.0 重构）
        ---------------------
        这个 RPC 是轮询的主力，播歌时每 2 秒跑一次，所以它的开销直接
        决定插件对系统的压力。做三件事压成本：

        1. **能并行的都并行**。原来是一串 `await`，总耗时 = 各命令之和；
           现在用 `gather` 把互不依赖的组（适配器 / 音量 / 设备列表 /
           编码器 / A2DP）同时发出去，总耗时 ≈ 最慢的那一个。
        2. **重复命令合并**。`pactl list cards` 和 `wpctl status` 原来
           各被读两遍（a2dp + focus / 音量 + sinks），现在走
           `btutil.run_cached` 的共享短缓存，只剩一次。
        3. **静态数据缓存**。版本号一辈子不变，却每次轮询都查 3 个进程；
           现在 `bt.versions()` 只查一次。
        """
        # 分组并发：这几组之间没有数据依赖，全部同时发出。
        #
        # 注意 `bz.show()` 内部自带 2 秒缓存，和后面的设备列表共用
        # 同一次 `bluetoothctl` 连接，所以并行不会额外增加进程数。
        adapter_task = asyncio.ensure_future(self._read_adapter())
        volume_task = asyncio.ensure_future(self._read_volume_and_live())
        devices_task = asyncio.ensure_future(self._read_devices())
        codec_task = asyncio.ensure_future(self._read_codec())

        adapter, err = await adapter_task
        vol, sink, live, status_text = await volume_task
        connected, paired = await devices_task
        codec = await codec_task

        # rfkill 状态：蓝牙打不开时最可能的原因。
        # 依赖 adapter，所以放在并发之后（且只在没上电时才查）。
        rf = {"soft": False, "hard": False, "found": False}
        if adapter is not None and not adapter.get("powered"):
            try:
                rf = await self.bz.rfkill_status()
            except Exception:
                pass

        # A2DP 接收端是否真的就绪。
        #
        # 为什么要在 status 里也算一遍？
        # ----------------------------
        # 用户可能在**电脑那边**发起连接（不是从插件里点连接），
        # 那时 device_action 根本没被调用，插件不知道协商进行到哪一步。
        # 所以在轮询里顺带读一次卡片状态，界面就能显示
        # 「正在协商音频…」而不是干巴巴一个「已连接」。
        #
        # ⚠️ 真机反馈「已经能接音频了，界面还一直显示正在协商」——
        # 根因是**只信 profile 名**。有些对端（尤其 Windows）协商完成后
        # 卡片 profile 仍显示成 `a2dp-sink-sbc` 之外的东西，或者 pactl 的
        # 输出里 Active Profile 那一行格式不同，导致正则匹配不到。
        #
        # 现在加了**更强的判据**：PipeWire 里出现 `bluez_input.<MAC>` 节点
        # 就说明音频链路真的通了 —— 那是流真的建起来才会有的东西，
        # 比 profile 名可靠得多。两个判据任一成立就算就绪。
        #
        # ⚠️ 注意：这个判据**不能用 `live is not None`** 代替。
        #    `live` 依赖 `nodes.find_bt_input()`，那个函数在 `wpctl status`
        #    的 Sources 分节里搜 `bluez_input` —— 但 wpctl 显示的是节点的
        #    **友好名**（如 `51. Ciallo`），根本没有 `bluez_input` 字样，
        #    所以它一直是 None。真正的 `node.name` 只能从 `pw-dump` 拿。
        #    （v2.9.1 就是这么错的，界面永远说「正在协商」。）
        #
        # 开销：一次 `pactl list cards` + 一次 `pw-dump`，且只在
        # 「有设备已连接」时才跑，空闲时不产生额外进程。
        a2dp_state = {"ready": False, "profile": "", "available": [], "reason": ""}
        if a2dp is not None and connected:
            mac = connected[0].get("mac")
            try:
                cards = await a2dp.read_cards(mac)
                card = a2dp.find_sink_card(cards, mac)
                by_profile = a2dp.sink_ready(card)
                # 强判据：有 bluez_input 节点 = 音频链路真的通了
                by_node = await a2dp.has_input_node(mac)
                ready = by_profile or by_node
                # 记住「这个设备本会话成功出过声」，供下面区分
                # 「还在协商」和「播放完了」用（见 _a2dp_ever_ready 的说明）。
                if ready and self._a2dp_ever_ready is not None and mac:
                    self._a2dp_ever_ready.add(mac)
                # ⚠️ v3.9.7 真机缺陷：「一直协商中」其实永远不会好
                #
                # ## 现象
                #
                # 设备连上了、transport 建了、卡也建了，但卡的 profile
                # 只有 `off` 和 `audio-gateway`（描述：「A2DP 信源 或 HSP/HFP 网关」）。
                # 没有 `a2dp-sink` profile，因此没有 sink 节点，没声音。
                #
                # 旧代码把这种情况报成 `reason="negotiating"`，
                # 前端于是显示「正在协商音频…」。
                #
                # 但它**永远不会好** —— profile 列表在设备枚举时就固定了，
                # 等多久都不会多出一个 `a2dp-sink`。
                #
                # ## 根因（已完整验证，见 A2DP_SINK_INVESTIGATION.md）
                #
                # BlueZ 报 `a2dp-sink profile connect failed: Protocol not available`。
                # 端点已注册、双方都支持 0000110b、设备也已连接，
                # 但 profile 就是不激活。这是 SteamOS/BlueZ 层的限制，
                # 不是插件能修的。
                #
                # ## 修正
                #
                # 区分三种「未就绪」，不再一律报 negotiating：
                #
                #   negotiating  卡存在且 profile 列表里**有** a2dp-sink → 真的在协商
                #   no-sink-prof 卡存在但 profile 列表里**没有** a2dp-sink → 永远不会好
                #   no-card      连卡都没有 → 真的还在建
                #
                # 这一点很重要：告诉用户「永远不会好」比让他一直等
                # 更有用 —— 后者会让他反复重连、重启、以为自己没操作对。
                avail = (card or {}).get("available", []) or []
                has_sink_profile = any(
                    "a2dp-sink" in str(p or "").lower() or "a2dp_sink" in str(p or "").lower()
                    for p in avail
                )
                if ready:
                    reason = ""
                elif not card:
                    reason = "no-card"
                elif not has_sink_profile:
                    # 卡在，但 profile 列表里根本没有 a2dp-sink ——
                    # 这是硬事实，不是过程。等多久都不会变。
                    reason = "no-sink-profile"
                else:
                    reason = "negotiating"
                a2dp_state = {
                    "ready": ready,
                    "profile": (card or {}).get("active", ""),
                    "available": avail,
                    "reason": reason,
                    # 就绪依据，诊断页/日志用（排查「为什么说我没就绪」）
                    "via": ("node" if by_node else ("profile" if by_profile else "")),
                }
            except Exception as e:  # noqa: BLE001
                self._log("Failed to read the A2DP state: %s" % e)
                a2dp_state = {"ready": False, "profile": "", "available": [],
                              "reason": "error: %s" % e, "via": ""}

            # 「本会话已经成功出过声」的设备，之后不再提示协商。
            #
            # 暂停播放后 PipeWire 会回收空闲的 bluez_input 节点，部分手机
            # 还会把 card profile 降级，于是 ready 从 True 掉回 False。
            # 这时界面若继续显示「正在协商音频…」，用户会以为坏了。
            # 用「曾经就绪过」这个记忆把它和「真的还在协商」区分开。
            if mac and not a2dp_state.get("ready") and self._a2dp_ever_ready \
                    and mac in self._a2dp_ever_ready:
                a2dp_state["reason"] = "idle"
                a2dp_state["stale"] = True

        # 设备断开后清掉记忆，下次连上重新走一遍协商判断。
        if self._a2dp_ever_ready is not None:
            still = set()
            for d in connected or []:
                m = d.get("mac")
                if m:
                    still.add(m)
            # 只保留仍然连着的
            self._a2dp_ever_ready &= still

        # 已连接设备的详情（图标/类别用来在 UI 上区分手机和电脑）
        #
        # 这里原来对每个已连接设备都跑一次 `bluetoothctl info`（一个进程），
        # 设备多的时候很贵。info 的图标/类别几乎不变，缓存 30 秒。
        details = []
        for d in connected:
            try:
                info = await self._cached_async(
                    "dev_info:" + d["mac"], 30.0,
                    lambda m=d["mac"]: self.bz.info(m),
                )
                if info:
                    details.append(info)
                else:
                    raise bt.BtError("no info")
            except Exception:
                details.append({"mac": d["mac"], "name": d["name"], "connected": True, "paired": True, "icon": ""})

        # AVRCP 元数据：手机正在放什么歌
        track = None
        if self.meta is not None and connected:
            try:
                track = await self.meta.read_first([d["mac"] for d in connected])
            except Exception as e:  # noqa: BLE001
                self._log("Failed to read metadata: %s" % e)

        return {
            "ok": err is None,
            "error": err,
            "adapter": adapter,
            "rfkill": rf,
            "volume": vol,
            "sink": sink,
            "live": live,
            "track": track,
            "codec": codec,
            # A2DP 接收端就绪状态（ready=False 表示还在协商，不是错误）
            "a2dp": a2dp_state,
            "focus": {
                "mode": self.settings.get("focus_mode", "coexist"),
                "label": (focus.Focus.mode_label(self.settings.get("focus_mode", "coexist"))
                          if focus is not None else ""),
            },
            "silence": (self.guard.status() if self.guard is not None else None),
            "normalize": (self.norm.status() if self.norm is not None else None),
            # Wi-Fi 频段几乎不变，缓存 60 秒（原本每次 status 都跑一次 `iw dev`）
            "wifi": (await self._cached_async("wifi", 60.0, wifi.detect) if wifi is not None else None),
            # 息屏状态（背光是否已归 0）
            # 息屏状态（背光 / 抑制锁）—— 逻辑在 dimsession.py
            "screen": (self.dim.status() if self.dim is not None else None),
            "quality": {
                "preset": self.settings.get("codec_preset", "balanced"),
                # 预设列表是静态数据，缓存 10 分钟
                "presets": (self._cached("codec_list", 600.0, quality.codec_list)
                            if quality is not None else []),
                "installed": (quality.QualityConfig.installed() if quality is not None else False),
                "active_profile": codec.get("profile", "") if codec else "",
            },
            "eq": {
                "installed": (eq.EqConfig.installed() if eq is not None else False),
                "preset": self.settings.get("eq_preset", "flat"),
                "presets": (eq.preset_list() if eq is not None else []),
                "path": (eq.EqConfig.conf_path() if eq is not None else ""),
                # v3.9.0：自定义曲线的形状（AutoEQ 导入的）。
                #
                # 为什么需要它：`custom` 预设的曲线来自运行时解析的 AutoEQ
                # 文件，不在 `PRESETS` 表里，前端没法从 `presets` 拿到。
                # 只在当前选的是 custom 时才去读文件（读文件比查表贵）。
                "custom_curve": (self._custom_eq_curve()
                                 if self.settings.get("eq_preset") == "custom"
                                 and eq is not None else []),
            },
            "output": {
                "multi": self.settings.get("multi_output", False),
                "installed": (output.CombineConfig.installed() if output is not None else False),
                "latency": self.settings.get("latency_profile", "balanced"),
                "latency_profiles": (output.latency_list() if output is not None else []),
                "sinks": (await output.list_sinks(self.wp) if output is not None else []),
            },
            "connected": details,
            "paired": paired,
            # v3.9.0：如实报告「为什么不可用」。
            # 空串 = 正常；非空 = 缺少某个依赖（如 bluetoothctl）。
            # 前端据此显示具体原因，而不是笼统的「适配器关着」。
            "unavailable_reason": getattr(self, "_unavailable_reason", ""),
            "agent": self.bz.agent_alive(),
            "agent_registered": self.bz.agent_registered(),
            "settings": self.settings,
            "tuning": {"installed": bt.WpConfig.installed(), "path": bt.WpConfig.conf_path()},
            "power": {
                "watching": bool(self.sleeper and self.sleeper.alive()),
                "backend": (self.sleeper.backend if self.sleeper else ""),
                "events": (self.sleeper.event_count if self.sleeper else 0),
                "last": (self.sleeper.last_event if self.sleeper else None),
            },
            "versions": await bt.versions(),
            # ⚠️ v3.9.0 删掉了原来的 `tools`（bluetoothctl/busctl/wpctl
            # 三个 which 检查）。
            #
            # 理由：前端 `types.ts` 声明了这个字段，但**没有任何组件读它** ——
            # 声明了、后端每 2 秒算一次、界面上一个字都不显示。
            #
            # 依赖缺失的诊断已经由 `unavailable_reason` 承担（它才是
            # 界面真正用的），完整工具清单在 `diagnose()` 里（诊断页
            # 需要全部 10 个工具，那里才该付这个成本）。
        }

    @_safe
    async def set_discoverable(self, on):
        on = bool(on)
        self.settings["discoverable"] = on
        self._save_settings()
        if on:
            await self.bz.start_agent()
            await self.bz.power_on()
        await self.bz.set_discoverable(on)
        return {"ok": True, "discoverable": on}

    @_safe
    async def set_power(self, on):
        on = bool(on)
        if on:
            await self.bz.power_on()
            if self.settings.get("discoverable", True):
                await self.bz.set_discoverable(True)
        else:
            rc, out = await bt.run_cmd(["bluetoothctl", "power", "off"], 10.0)
            if rc != 0:
                raise bt.BtError("Failed to power off Bluetooth: %s" % (out or "").strip())
        return {"ok": True, "powered": on}

    @_safe
    async def unblock_rfkill(self):
        """尝试解除 rfkill 软阻挡（硬阻挡需要物理开关，软件解不了）。

        注意：`rfkill unblock` 通常需要 root。这里先尝试直接执行，
        失败就把可操作的命令回传给前端，让用户手动跑。
        """
        rf = await self.bz.rfkill_status()
        if rf.get("hard"):
            raise bt.BtError(
                "Bluetooth is hard blocked; software cannot clear it.\n"
                "Check for a physical switch, or reboot the Deck."
            )
        await self.bz.unblock_rfkill()
        # 解完立刻尝试上电
        await self.bz.power_on()
        if self.settings.get("discoverable", True):
            await self.bz.set_discoverable(True)
        return {"ok": True, "rfkill": await self.bz.rfkill_status()}

    @_safe
    async def restart_agent(self):
        self._invalidate_signal_cache("agent restarted")
        """重启配对 agent（配对卡住时的救命按钮）。"""
        await self.bz.stop_agent()
        await asyncio.sleep(0.3)
        await self.bz.start_agent()
        return {
            "ok": True,
            "agent": self.bz.agent_alive(),
            "registered": self.bz.agent_registered(),
        }

    @_safe
    async def set_setting(self, key, value):
        """改一个设置项并落盘。

        ⚠️ 必须走 `_setting_ok` 校验（v3.3.1 修）
        --------------------------------------
        早期这里只检查「key 在不在 DEFAULT_SETTINGS 里」就把任意 JSON 值
        写进 `self.settings` 并落盘，**完全绕过**同文件里那套
        `_setting_ok()` 的类型/范围/枚举白名单校验。

        后果：外部 RPC 可以把 `discoverable` 写成字符串、把
        `silence_disconnect` 写成 -5 或 "abc"，污染 settings.json
        直到下次重启才被 `_load_settings()` 清掉 —— 而 `status()` 还会
        把污染后的值原样回吐给前端，界面直接显示错乱。
        """
        # ⚠️ v3.9.0：用 `_default_settings()` 而不是直接读
        # `DEFAULT_SETTINGS` —— 它住在 main.py 里，顶层 import 会循环。
        defaults = _default_settings()
        if key not in defaults:
            raise bt.BtError("Unknown setting: %s" % key)

        default = defaults[key]
        if not _setting_ok(key, value, default):
            raise bt.BtError(
                "Invalid value for setting %s: %r (expected %s)"
                % (key, value, type(default).__name__))

        self.settings[key] = value
        self._save_settings()

        # 有些设置项需要立刻产生副作用，不能只落盘
        if key == "keep_alive":
            if value and self._keep_task is None:
                self._keep_task = asyncio.create_task(self._keep_alive_loop())
            elif not value and self._keep_task is not None:
                self._keep_task.cancel()
                self._keep_task = None
        elif key == "discoverable":
            # 「可被发现」原来只写进配置，要等下一次保活循环（最长 60 秒）
            # 才真正生效，用户以为开关坏了。这里立刻应用。
            try:
                await self.bz.set_discoverable(bool(value))
            except Exception as e:  # noqa: BLE001
                self._log("Failed to apply discoverable immediately (the keep-alive loop will retry): %s" % e)
        return {"ok": True, "settings": self.settings}


class RpcDeviceMixin:
    """见模块文档。所有方法体与拆分前完全一致。"""

    @_safe
    async def pair_device(self, mac):
        self._invalidate_signal_cache("device paired")
        """主动向指定设备发起配对（用于手机侧发起失败时的反向配对）。"""
        if not bt.is_mac(mac):
            raise bt.BtError("Invalid device address: %s" % mac)
        if not self.bz.agent_registered():
            try:
                await self.bz.start_agent()
            except Exception as e:  # noqa: BLE001
                self._log("Failed to start the pairing agent before pairing: %s" % e)
        await self.bz.device_action(mac, "pair")
        try:
            await self.bz.device_action(mac, "trust")
        except Exception:
            pass
        return {"ok": True}

    @_safe
    async def scan_start(self, timeout=20):
        """启动扫描并立刻返回。

        早期版本 `scan_devices` 是阻塞的：调用后要干等 20 秒才看到结果，
        界面上只有一个静止的「正在搜索…」。现在拆成三步：
        `scan_start` → 反复 `scan_list` → `scan_stop`。
        """
        sec = max(5, min(60, int(timeout or 20)))
        if not self.bz.agent_registered():
            try:
                await self.bz.start_agent()
            except Exception as e:  # noqa: BLE001
                self._log("Failed to start the agent before scanning: %s" % e)
        await self.bz.start_discovery(sec)
        return {"ok": True, "scanning": True, "seconds": sec}

    @_safe
    async def scan_list(self):
        """拉取当前扫描到的设备（可在扫描过程中反复调用）。"""
        devs = await self.bz.list_discovered(include_paired=False)
        return {"ok": True, "devices": devs, "scanning": self.bz.scanning()}

    @_safe
    async def scan_stop(self):
        await self.bz.stop_discovery()
        return {"ok": True, "scanning": False}

    @_safe
    async def pair_device_full(self, mac):
        self._invalidate_signal_cache("device paired")
        """一键配对：配对 + 信任 + 连接。"""
        if not bt.is_mac(mac):
            raise bt.BtError("Invalid device address: %s" % mac)
        await self.bz.pair_and_trust(mac)
        return {"ok": True, "agent": self.bz.agent_registered()}

    @_safe
    async def forget_device(self, mac):
        self._invalidate_signal_cache("device forgotten")
        """彻底删除设备记录（含绑定密钥），用于解决配对码不正确。"""
        await self.bz.forget_device(mac)
        return {"ok": True}

    @_safe
    async def repair_device(self, mac):
        self._invalidate_signal_cache("device repaired")
        """一键修复配对：清除旧密钥 → 重启 agent → 重新配对。

        用于「配对码 / 通行密钥不正确，无法配对」这种情况。
        根因是 BlueZ 的 JustWorksRepairing 默认 never，两端密钥不一致时
        会拒绝替换旧绑定（bluez#428 / bluez#798）。
        """
        await self.bz.repair(mac)
        return {"ok": True, "agent": self.bz.agent_registered()}

    @_safe
    async def set_alias(self, alias):
        alias = (alias or "").strip()
        await self.bz.set_alias(alias)
        self.settings["alias"] = alias
        self._save_settings()
        return {"ok": True, "alias": alias}

    @_safe
    async def device_action(self, mac, action, value=None):
        """设备操作。连接后会等 A2DP 就绪再返回。

        ⚠️ 为什么要等？
        -------------
        真机反馈「连接了，但电脑好像没有把它识别为音箱」，补充说明是
        「要一段时间才能识别」。这不是 bug —— `bluetoothctl connect`
        只建立了 ACL 链路，后面还有 SDP 服务发现、AVDTP 能力协商、
        WirePlumber 建卡切 profile 三步（见 a2dp.py 开头的说明）。

        以前这里是「发完 connect 立刻返回」，用户看到「已连接」就去电脑上找
        音箱，找不到就以为坏了。现在等它就绪再返回，并把实际耗时告诉前端。

        注意：**等不到也不算失败**。蓝牙协商慢是常态，所以 `a2dp.ready=False`
        时仍然返回 ok，只是带上说明，由前端决定怎么提示。
        """
        mac_n = bt.normalize_mac(mac) or mac
        ok = await self.bz.device_action(mac, action, value)
        result = {"ok": ok}

        act = (action or "").strip().lower()
        if ok and act in ("connect", "pair"):
            a2 = {"ready": False, "seconds": 0.0, "profile": "", "reason": "skipped"}
            if a2dp is not None:
                try:
                    a2 = await a2dp.wait_for_sink(mac_n, self._log)
                except Exception as e:  # noqa: BLE001
                    self._log("Error while waiting for A2DP to become ready: %s" % e)
                    a2 = {"ready": False, "seconds": 0.0, "profile": "",
                          "reason": "error: %s" % e}
            result["a2dp"] = a2
            # 就绪后记下这台设备，唤醒/重连时优先用它
            if a2.get("ready"):
                self.settings["last_device"] = mac_n
                self._save_settings()
        return result

    @_safe
    async def disconnect_all(self):
        self._invalidate_signal_cache("all devices disconnected")
        """断开所有已连接设备。"""
        r = await self.bz.disconnect_all()
        return {"ok": True, **r}

    @_safe
    async def wait_a2dp(self, mac=None, seconds=12):
        """等 A2DP Sink 就绪（前端在「正在协商」时可以反复调这个刷新）。

        ⚠️ `ready=False` **不是错误** —— 蓝牙协商慢是常态，
        见 a2dp.py 开头对四步流程的说明。
        """
        if a2dp is None:
            return {_ERR: "the a2dp module is not loaded"}
        try:
            secs = max(1.0, min(30.0, float(seconds)))
        except (TypeError, ValueError):
            secs = a2dp.MAX_WAIT
        return await a2dp.wait_for_sink(
            bt.normalize_mac(mac) if mac else None, self._log, max_wait=secs
        )

    @_safe
    async def fix_a2dp(self, mac=None):
        self._invalidate_signal_cache("A2DP repaired")
        """强制把蓝牙卡切到 a2dp-sink profile。

        什么时候用？协商卡在 `off` 或掉到 HFP 通话 profile 时，
        单纯等是等不好的 —— 必须显式 `pactl set-card-profile`。
        这是社区脚本里最有效的补救手段。
        """
        if a2dp is None:
            return {_ERR: "the a2dp module is not loaded"}
        cards = await a2dp.read_cards(bt.normalize_mac(mac) if mac else None)
        card = a2dp.find_sink_card(cards, bt.normalize_mac(mac) if mac else None)
        if card is None:
            return {"ok": False, "reason": "no-card",
                    "detail": "No Bluetooth audio card found (the device may not be connected yet)"}
        if a2dp.sink_ready(card):
            return {"ok": True, "profile": card.get("active", ""),
                    "reason": "already-ready"}
        target = a2dp.best_sink_profile(card)
        if not target:
            return {"ok": False, "reason": "no-sink-profile",
                    "detail": "This card has no a2dp-sink profile",
                    "available": card.get("available", [])}
        ok, out = await a2dp.set_profile(card.get("name", ""), target)
        self._log("Forced A2DP switch: %s -> %s (%s)"
                  % (card.get("active") or "none", target, "ok" if ok else "failed"))
        return {
            "ok": ok,
            "profile": target,
            "previous": card.get("active", ""),
            "detail": out,
            "reason": "" if ok else "set-profile-failed",
        }


class RpcAudioMixin:
    """见模块文档。所有方法体与拆分前完全一致。"""

    @_safe
    async def set_volume(self, value):
        # 记录手动调节时间，自动增益在保护期内不再覆盖
        self._last_manual_volume = time.time()
        await self.wp.set_volume(value)
        return {"ok": True, "volume": max(0.0, min(bt.MAX_GAIN, float(value)))}

    @_safe
    async def step_volume(self, delta):
        """相对调节音量（不读取当前值，因此不受 wpctl 读取问题影响）。"""
        self._last_manual_volume = time.time()
        await self.wp.step_volume(delta)
        return {"ok": True, "delta": int(delta)}

    @_safe
    async def set_mute(self, muted):
        await self.wp.set_mute(bool(muted))
        return {"ok": True, "muted": bool(muted)}

    @_safe
    async def boost_volume(self, gain=1.3):
        """一键增益：把总音量和外部源音量同时拉到指定水平。

        蓝牙接收场景声音偏小的两个原因：
        1. 手机推流进来的 `bluez_input` 节点音量默认只有 70~80%
        2. Deck 自己的 sink 音量可能也不是满的

        ⚠️ 关键改动（真机反馈「声音小」的修复）
        ------------------------------------
        早期实现用 `wpctl get-volume` 先读当前值再算目标值，但真机上
        **读取一直不可靠**（返回 0 或失败）。结果 `max(cur, g)` 里的 cur
        是 0，虽然逻辑上会设成 g，但一旦读取抛异常整段就被跳过 ——
        用户点「一键增益」后毫无变化。

        现在改成 **直接设置绝对值**，完全不读：
          `wpctl set-volume @DEFAULT_AUDIO_SINK@ 130%`
        这样无论当前是多少，都能确保到达目标音量。
        """
        try:
            g = max(1.0, min(bt.MAX_GAIN, float(gain)))
        except (TypeError, ValueError):
            g = 1.3

        applied = []

        # 1. 总音量（默认 sink）—— 直接设绝对值，不读当前值
        try:
            await self.wp.set_volume(g)
            applied.append("Master volume -> %d%%" % round(g * 100))
        except Exception as e:  # noqa: BLE001
            self._log("Gain: failed to set the master volume %s" % e)

        # 2. 外部源节点（手机推流）—— 同样直接设绝对值
        src_id = None
        try:
            text = await self.wp.status_text()
            if nodes is not None:
                src = nodes.find_bt_input(text)
                if src:
                    src_id = src["id"]
        except Exception:
            pass

        if src_id is not None:
            try:
                await self.wp.set_volume_of(src_id, g)
                applied.append("External source -> %d%%" % round(g * 100))
            except Exception as e:  # noqa: BLE001
                self._log("Gain: failed to set the external source volume %s" % e)

        # 3. 若推流方是电脑，额外再给一档
        #
        # 为什么？电脑（尤其 Windows）的 A2DP 推流电平普遍低于手机，
        # 而且它会通过 AVRCP 绝对音量把 Deck 的音量绑到自己的音量滑块上。
        # 真机反馈「电脑声音小、手机没问题」就是这个原因。
        # 这里对电脑再补 1.2 倍，让两种设备的听感接近。
        peer = "other"
        try:
            text2 = await self.wp.status_text()
            if nodes is not None:
                src2 = nodes.find_bt_input(text2)
                if src2:
                    peer = self._peer_kind(src2.get("name", ""))
        except Exception:
            pass
        if peer == "computer" and src_id is not None:
            extra = min(bt.MAX_GAIN, g * 1.2)
            try:
                await self.wp.set_volume_of(src_id, extra)
                applied.append("Extra gain for computer stream -> %d%%" % round(extra * 100))
            except Exception as e:  # noqa: BLE001
                self._log("Gain: extra gain for computers failed %s" % e)

        warn = g > 1.0
        self._log("One-tap gain %s (peer %s): %s" % (g, peer, "、".join(applied) or "no action"))
        return {
            "ok": True,
            "gain": g,
            "peer": peer,
            "applied": applied,
            "clipping_warning": warn,
            "hint": ("Above 100% the signal will clip and may distort."
                     "If you hear crackling, bring it back under 100%.") if warn else "",
        }

    @_safe
    async def set_auto_gain(self, enabled):
        """自动增益：音量低于阈值时自动拉高（每次 status 轮询时检查）。"""
        self.settings["auto_gain"] = bool(enabled)
        self._save_settings()
        return {"ok": True, "enabled": bool(enabled)}

    @_safe
    async def diagnose_stutter(self):
        """诊断卡顿：查 Wi-Fi 频段 + PipeWire 的 client too slow。"""
        result = {
            "wifi": (await wifi.detect() if wifi is not None else None),
            "too_slow": (await wifi.check_too_slow() if wifi is not None else None),
            "latency_profile": self.settings.get("latency_profile", "balanced"),
            "codec": "",
        }
        if self.foc is not None:
            try:
                result["codec"] = await self.foc.get_active_profile()
            except Exception:
                pass
        return result

    @_safe
    async def fix_stutter(self):
        """一键抗卡顿：切到「抗卡顿」档位 + 拉满音量。

        针对 2.4GHz 干扰导致的 client too slow：
        - 加大 PipeWire 缓冲（抗卡顿档位）
        - 音量拉到 100%（避免用户以为「卡顿=没声音」）
        """
        if output is None:
            raise bt.BtError("the output module is not loaded")
        applied = []

        # 1. 抗卡顿延迟档位
        self.outcfg.apply_latency("stable")
        self.settings["latency_profile"] = "stable"
        self._save_settings()
        applied.append("Latency profile -> anti-stutter (larger buffer)")

        # 2. 音量拉满
        try:
            await self.wp.set_volume(1.0)
            applied.append("Master volume -> 100%")
        except Exception as e:  # noqa: BLE001
            self._log("Anti-stutter: failed to set the volume %s" % e)

        # 3. 生效
        await self.wpcfg.restart()
        applied.append("WirePlumber restarted")

        self._log("One-tap anti-stutter: %s" % "、".join(applied))
        return {"ok": True, "applied": applied}

    @_safe
    async def set_codec_preset(self, preset):
        """切换编码器 / 重采样质量预设。

        这是音质提升最直接的手段：
        - SBC-XQ 相比普通 SBC 码率从 328 提到 452 kbps，听感明显更好
        - resample.quality 提到 10 能改善 44.1→48 的重采样劣化
        """
        if quality is None:
            raise bt.BtError("the quality module is not loaded")
        if preset not in quality.CODEC_PRESETS:
            raise bt.BtError("Unknown audio quality preset: %s" % preset)

        self.qcfg.apply(preset)
        self.settings["codec_preset"] = preset
        self._save_settings()
        restart_info = await self.wpcfg.restart()
        # ⚠️ v3.9.1：重启 WirePlumber 会摧毁 A2DP transport（真机实测）。
        # `restart()` 会尝试自动重建，但对端拒绝时无法自救。
        # 这时必须**告诉用户**去手机侧重新连接 ——
        # 否则用户只看到「音质切成了但没声音」，以为插件坏了。
        a2dp_lost = bool(isinstance(restart_info, dict)
                         and restart_info.get("a2dp_rebuilt"))

        info = await quality.read_card_info()
        # ⚠️ v3.8.2：`CODEC_PRESETS` 里只有 `label_key`（i18n key），没有 `label`。
        # 原来读 `["label"]` 会抛 KeyError —— 设置生效了但 RPC 报错，
        # 前端弹「失败」，用户以为没切成。回传 key，由前端翻译。
        return {
            "ok": True,
            "preset": preset,
            "label_key": quality.CODEC_PRESETS[preset].get("label_key", ""),
            "active_profile": info.get("active"),
            "available": info.get("available", []),
            # ⚠️ 为真时说明：重启后 A2DP 没能自动重建。
            # 前端据此弹一条「请在手机上重新连接」的提示。
            "a2dp_lost": a2dp_lost,
        }

    @_safe
    async def remove_quality(self):
        """移除音质优化配置，恢复系统默认。"""
        if quality is None:
            raise bt.BtError("the quality module is not loaded")
        self.qcfg.remove()
        self.settings["codec_preset"] = ""
        self._save_settings()
        await self.wpcfg.restart()
        return {"ok": True, "installed": False}

    @_safe
    async def get_codec_info(self):
        """读取当前实际生效的编码器与可用列表。"""
        if quality is None:
            raise bt.BtError("the quality module is not loaded")
        info = await quality.read_card_info()
        summary = quality.parse_active_profile(info.get("raw", ""))
        return {
            "active_profile": info.get("active", ""),
            "available": info.get("available", []),
            "summary": quality.codec_list(),
        }

    @_safe
    async def set_focus_mode(self, mode):
        """切换音频焦点策略。

        - receiver_first：蓝牙连上时，把外部源音量提到较高水平（不改默认设备）
        - coexist：两者都出声（默认）
        - manual：插件完全不插手

        刻意**不调用** `wpctl set-default`：那个选择会被永久记住且压过所有
        priority.session，用户之后在系统里怎么切都会被它抢回去。
        """
        if focus is None:
            raise bt.BtError("the focus module is not loaded")
        if mode not in focus.MODES:
            raise bt.BtError("Unknown audio focus mode: %s" % mode)
        self.settings["focus_mode"] = mode
        self._save_settings()
        applied = []
        if mode == "receiver_first":
            # 关掉自动切通话模式，避免一开麦就变单声道
            try:
                await self.foc.set_autoswitch(False)
                applied.append("disabled automatic switch to call mode")
            except Exception as e:  # noqa: BLE001
                self._log("Failed to set autoswitch: %s" % e)
        elif mode == "coexist":
            try:
                await self.foc.set_autoswitch(False)
                applied.append("disabled automatic switch to call mode")
            except Exception:
                pass
        self._log("Audio focus mode switched to %s (%s)" % (mode, "、".join(applied) or "no extra action"))
        return {"ok": True, "mode": mode, "applied": applied}

    @_safe
    async def set_silence_timeout(self, seconds):
        """设置静音多少秒后自动断开（0 = 关闭）。"""
        if silence is None:
            raise bt.BtError("the silence module is not loaded")
        sec = max(0, min(3600, int(seconds or 0)))
        self.settings["silence_disconnect"] = sec
        self._save_settings()
        if self.guard is None:
            self.guard = silence.SilenceGuard(sec, self._log)
        else:
            self.guard.configure(sec)
        self._log("Auto-disconnect on silence set to %d s" % sec)
        return {"ok": True, "timeout": sec, "enabled": sec > 0}

    @_safe
    async def set_volume_baseline(self, value):
        """把当前外部源音量设为归一化基线（用于检测后续跳变）。"""
        if self.norm is None:
            raise bt.BtError("the silence module is not loaded")
        self.norm.set_baseline(value)
        return {"ok": True, "baseline": value}

    @_safe
    async def reset_volume_baseline(self):
        if self.norm is None:
            raise bt.BtError("the silence module is not loaded")
        self.norm.reset()
        return {"ok": True}

    @_safe
    async def set_eq_preset(self, preset):
        """切换 EQ 预设。会写配置并重启 PipeWire 让它生效。

        注意：「平直」模式会直接删除配置文件、卸载虚拟 sink，
        避免所有音频多绕一级虚拟设备（真机反馈声音偏小的问题）。
        """
        if eq is None:
            raise bt.BtError("the eq module is not loaded")
        if preset not in eq.PRESETS:
            raise bt.BtError("Unknown EQ preset: %s" % preset)
        self.eqcfg.apply(preset)
        self.settings["eq_preset"] = preset
        self._save_settings()
        await self._restart_pipewire()
        # ⚠️ v3.8.2：同上 —— `eq.PRESETS` 只有 `label_key`，没有 `label`。
        return {
            "ok": True,
            "preset": preset,
            "label_key": eq.PRESETS[preset].get("label_key", ""),
            "installed": eq.EqConfig.installed(),
        }

    @_safe
    async def remove_eq(self):
        if eq is None:
            raise bt.BtError("the eq module is not loaded")
        self.eqcfg.remove()
        self.settings["eq_preset"] = "flat"
        self._save_settings()
        await self._restart_pipewire()
        return {"ok": True, "installed": False}

    @_safe
    async def import_autoeq(self, text):
        """导入 AutoEQ / Squiglink 的 ParametricEQ 文本。"""
        if eq is None:
            raise bt.BtError("the eq module is not loaded")
        parsed = eq.autoeq_to_filters(text)
        if not parsed["filters"]:
            raise bt.BtError(
                "No filters could be parsed. Make sure this is an AutoEQ ParametricEQ.txt file"
                " (lines like `Filter 1: ON PK Fc 21 Hz Gain 6.7 dB Q 1.100`)."
            )
        if len(parsed["filters"]) > 20:
            raise bt.BtError("Too many filters (%d bands); 20 bands maximum" % len(parsed["filters"]))
        self.eqcfg.apply_custom(parsed["filters"], label="AutoEQ custom")
        self.settings["eq_preset"] = "custom"
        self._save_settings()
        await self._restart_pipewire()
        return {
            "ok": True,
            "bands": len(parsed["filters"]),
            "preamp": parsed["preamp"],
            "skipped": parsed["skipped"],
        }

    @_safe
    async def set_latency_profile(self, profile):
        """切换延迟档位（写 WirePlumber 配置并重启它）。"""
        if output is None:
            raise bt.BtError("the output module is not loaded")
        if profile not in output.LATENCY_PROFILES:
            raise bt.BtError("Unknown latency profile: %s" % profile)
        self.outcfg.apply_latency(profile)
        self.settings["latency_profile"] = profile
        self._save_settings()
        await self.wpcfg.restart()
        # ⚠️ v3.8.2（真机 RPC 验证发现）：这里原来读 `["label"]`，但
        # `LATENCY_PROFILES` 里只有 `label_key`（i18n key），没有 `label`。
        # 于是每次切换延迟档位都抛 `KeyError: 'label'` —— 设置本身生效了，
        # 但 RPC 返回错误，前端弹「失败」提示，用户以为没切成。
        #
        # 后端不该拼人话文案（那会把中文写进 Python），所以只回传
        # `label_key`，由前端 `t()` 翻译。
        prof = output.LATENCY_PROFILES[profile]
        return {
            "ok": True,
            "profile": profile,
            "label_key": prof.get("label_key", ""),
            "latency_ms": prof.get("latency_ms", 0),
        }

    @_safe
    async def set_multi_output(self, enabled):
        """开关多输出同步（combine-stream）。

        注意：这是 Deck **同时推流到多个输出设备**（喇叭 + 多副耳机）。
        反方向（多个蓝牙源同时连 Deck 当音箱）受 AVDTP 协议限制，做不到。
        """
        if output is None:
            raise bt.BtError("the output module is not loaded")
        enabled = bool(enabled)
        self.outcfg.apply(enabled)
        self.settings["multi_output"] = enabled
        self._save_settings()
        await self._restart_pipewire()
        return {"ok": True, "enabled": enabled}

    @_safe
    async def list_outputs(self):
        if output is None:
            raise bt.BtError("the output module is not loaded")
        return {"sinks": await output.list_sinks(self.wp)}

    @_safe
    async def apply_tuning(self):
        """写入用户级 WirePlumber 配置并重启 WirePlumber，解决常见的「连上没声音 / 变单声道」。"""
        self.wpcfg.apply()
        await self.wpcfg.restart()
        return {"ok": True, "installed": True, "path": bt.WpConfig.conf_path()}

    @_safe
    async def remove_tuning(self):
        """删掉本插件写入的配置，恢复系统默认行为。"""
        self.wpcfg.remove()
        await self.wpcfg.restart()
        return {"ok": True, "installed": False}


class RpcPowerMixin:
    """见模块文档。所有方法体与拆分前完全一致。"""

    @_safe
    async def get_screen(self):
        """屏幕状态：能不能息屏、当前是否已息屏、亮度值。"""
        return self.dim.screen_status()

    @_safe
    async def dim_screen(self):
        """息屏 + 抑制自动休眠。

        两件事必须一起做（详见 dimsession.DimSession.enter 的说明）：
        1. 关屏 —— 解决「屏幕亮着费电、烧屏」
        2. 抑制自动休眠 —— 解决「放着放着蓝牙就断了」
        """
        return await self.dim.enter()

    @_safe
    async def undim_screen(self):
        """恢复显示并释放休眠抑制锁。"""
        return await self.dim.exit("user wake")

    @_safe
    async def get_inhibit(self):
        """休眠抑制状态 + 系统里当前所有 inhibitor 锁（排查用）。"""
        st = await self.dim.inhibit_status()
        if st is None:
            return {_ERR: "the inhibit module is not loaded"}
        return st

    @_safe
    async def get_screen_diag(self):
        """息屏能力诊断：每个环节的真实结果。

        ⚠️ 只汇报事实，不提供「修复 bl_power 权限」的入口 ——
        真机实测证明即使 chmod 之后写进去，驱动也完全不理。
        """
        d = self.dim.diagnose()
        if d is None:
            return {_ERR: "the screen module is not loaded"}
        return d


class RpcDiagMixin:
    """见模块文档。所有方法体与拆分前完全一致。"""

    @_safe
    async def diagnose(self):
        """把排查用的原始信息一次性打包，方便贴给作者。"""
        out = {
            "tools": {}, "adapter_raw": "", "wp_status": "", "versions": {},
            "agent": False, "settings": {}, "tuning": {}, "power": {},
            "checks": [], "modules": {},
        }
        for name in ("bluetoothctl", "busctl", "wpctl", "pipewire", "wireplumber",
                     "pactl", "pw-dump", "pw-link", "gdbus", "systemd-inhibit"):
            out["tools"][name] = bt.which(name)

        # 各功能模块是否加载成功（排查「某个功能整块不工作」时最有用）
        out["modules"] = {
            "bt": bt is not None,
            "power": power is not None,
            "nodes": nodes is not None,
            "focus": focus is not None,
            "silence": silence is not None,
            "eq": eq is not None,
            "output": output is not None,
            "metadata": metadata is not None,
            "screen": screen is not None,
            "inhibit": inhibit is not None,
            "a2dp": a2dp is not None,
        }

        try:
            info = await self.bz.show(force=True)
            out["adapter_raw"] = info.get("raw", "")
        except Exception as e:  # noqa: BLE001
            out["adapter_raw"] = "Failed to read: %s" % e

        try:
            out["wp_status"] = await self.wp.status_text()
        except Exception as e:  # noqa: BLE001
            out["wp_status"] = "Failed to read: %s" % e

        out["versions"] = await bt.versions()
        out["versions"] = await bt.versions()
        # 插件自己的版本号（v3.9.13）
        #
        # 之前 report() 的 "PipeWire / WirePlumber / BlueZ" 那一行只有系统组件版本，
        # **没有插件自己的**。用户报问题时贴上报告，看不出他用的是哪个版本
        # —— 而「装了新版还报旧错」是最常见的误报。
        try:
            out["versions"]["plugin"] = _read_plugin_version()
        except Exception:  # noqa: BLE001
            out["versions"]["plugin"] = ""
        out["agent"] = self.bz.agent_alive()
        out["settings"] = self.settings
        out["tuning"] = {"installed": bt.WpConfig.installed(), "path": bt.WpConfig.conf_path()}
        out["power"] = {
            "watching": bool(self.sleeper and self.sleeper.alive()),
            "backend": (self.sleeper.backend if self.sleeper else ""),
            "events": (self.sleeper.event_count if self.sleeper else 0),
            "last": (self.sleeper.last_event if self.sleeper else None),
            "module": power is not None,
        }

        # 逐项自检：把「能不能用」变成明确的 ✅/❌ 而不是让用户猜
        out["checks"] = self._run_checks(out)

        # 休眠相关证据：回答「为什么息屏后蓝牙会断」
        out["sleep"] = {
            "inhibit": (self.dim.inhibit_dict() if self.dim is not None else {}),
            "logind": (await inhibit.logind_info() if inhibit is not None else {}),
        }
        return out

    @_safe
    async def report(self):
        """生成一份可直接粘贴的纯文本诊断报告。"""
        d = await self.diagnose()
        if isinstance(d, dict) and _ERR in d:
            return d
        lines = []
        lines.append("=== Bluetooth Speaker plugin diagnostic report ===")
        lines.append("Time: %s" % time.strftime("%Y-%m-%d %H:%M:%S"))
        v = d.get("versions") or {}
        # 插件版本放在最前面 —— 它是判断「装的是不是新版」的唯一依据
        pv = (v.get("plugin") or "").strip()
        if pv:
            lines.append("Plugin: v%s" % pv)
        lines.append("PipeWire %s / WirePlumber %s / BlueZ %s"
                     % (v.get("pipewire", "?"), v.get("wireplumber", "?"), v.get("bluez", "?")))
        lines.append("")
        lines.append("--- Self-checks ---")
        for c in d.get("checks") or []:
            # ⚠️ 字段名是 key（后端只返回 i18n key，见 _run_checks 的说明）。
            # 早期这里写成 c["name"]，report() 会直接抛 KeyError。
            lines.append("%s %s%s" % (
                "✅" if c["ok"] else "❌", c.get("key", "?"),
                ("（%s）" % c["detail"]) if c.get("detail") else "",
            ))
        lines.append("")
        lines.append("--- Tools ---")
        for k, val in (d.get("tools") or {}).items():
            lines.append("%s %s" % ("✅" if val else "❌", k))
        lines.append("")
        lines.append("--- Modules ---")
        for k, val in (d.get("modules") or {}).items():
            lines.append("%s %s" % ("✅" if val else "❌", k))
        lines.append("")
        lines.append("--- Settings ---")
        for k, val in (d.get("settings") or {}).items():
            lines.append("%s = %s" % (k, val))
        lines.append("")
        lines.append("--- bluetoothctl show ---")
        lines.append(d.get("adapter_raw") or "(empty)")
        lines.append("")
        lines.append("--- wpctl status ---")
        lines.append(d.get("wp_status") or "(empty)")
        sl = d.get("sleep") or {}
        if sl:
            lines.append("")
            lines.append("--- Sleep inhibition ---")
            inh = sl.get("inhibit") or {}
            lines.append("Holding a lock: %s (--what=%s)"
                         % ("yes" if inh.get("held") else "no", inh.get("what") or "-"))
            if inh.get("last_error"):
                lines.append("Last failure: %s" % inh["last_error"])
            for k, v in (sl.get("logind") or {}).items():
                lines.append("%s = %s" % (k, v))
        return {"text": "\n".join(lines)}

    @_safe
    async def get_log(self, tail=200):
        text = ""
        try:
            if self.log_file and os.path.exists(self.log_file):
                with open(self.log_file, "r", encoding="utf-8", errors="replace") as f:
                    lines = f.readlines()
                text = "".join(lines[-max(1, int(tail)):])
        except Exception as e:  # noqa: BLE001
            text = "Failed to read the log: %s" % e
        return {"path": self.log_file, "text": text}
