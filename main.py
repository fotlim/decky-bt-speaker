"""
蓝牙音箱 · Decky Loader 插件后端

把 Steam Deck 变成一台可被手机 / 电脑连接的蓝牙音箱（A2DP Sink）。

原理：
- SteamOS 用 PipeWire + WirePlumber，BlueZ 的 A2DP Sink 角色默认启用，
  所以「当音箱」这件事系统层面本来就支持，缺的是好用的开关与状态面板。
- 本插件负责：电源/可发现/配对名、常驻 NoInputNoOutput 配对 agent、
  设备列表与连接管理、默认 sink 音量、以及发现性保活（BlueZ 默认 180s 超时）。
"""

import os
import sys
import json
import time
import asyncio
import traceback
import re

_PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
if _PLUGIN_DIR not in sys.path:
    sys.path.insert(0, _PLUGIN_DIR)

import decky  # type: ignore

try:
    import bt  # type: ignore
    _BT_IMPORT_ERR = None
except Exception:
    bt = None
    _BT_IMPORT_ERR = traceback.format_exc()

try:
    import power  # type: ignore
    _POWER_IMPORT_ERR = None
except Exception:
    power = None
    _POWER_IMPORT_ERR = traceback.format_exc()

try:
    import screen  # type: ignore
    _SCREEN_IMPORT_ERR = None
except Exception:
    screen = None
    _SCREEN_IMPORT_ERR = traceback.format_exc()

try:
    import inhibit  # type: ignore
    _INHIBIT_IMPORT_ERR = None
except Exception:
    inhibit = None
    _INHIBIT_IMPORT_ERR = traceback.format_exc()

try:
    import dimsession  # type: ignore
    _DIMSESSION_IMPORT_ERR = None
except Exception:
    dimsession = None
    _DIMSESSION_IMPORT_ERR = traceback.format_exc()

try:
    import a2dp  # type: ignore
    _A2DP_IMPORT_ERR = None
except Exception:
    a2dp = None
    _A2DP_IMPORT_ERR = traceback.format_exc()

try:
    import nodes  # type: ignore
    _NODES_IMPORT_ERR = None
except Exception:
    nodes = None
    _NODES_IMPORT_ERR = traceback.format_exc()

try:
    import focus  # type: ignore
    _FOCUS_IMPORT_ERR = None
except Exception:
    focus = None
    _FOCUS_IMPORT_ERR = traceback.format_exc()

try:
    import silence  # type: ignore
    _SILENCE_IMPORT_ERR = None
except Exception:
    silence = None
    _SILENCE_IMPORT_ERR = traceback.format_exc()

try:
    import eq  # type: ignore
    _EQ_IMPORT_ERR = None
except Exception:
    eq = None
    _EQ_IMPORT_ERR = traceback.format_exc()

try:
    import output  # type: ignore
    _OUTPUT_IMPORT_ERR = None
except Exception:
    output = None
    _OUTPUT_IMPORT_ERR = traceback.format_exc()

try:
    import metadata  # type: ignore
    _META_IMPORT_ERR = None
except Exception:
    metadata = None
    _META_IMPORT_ERR = traceback.format_exc()

# ⚠️ v3.9.0：BlueZ 信号订阅（替代高频 CLI 轮询）。
#
# 两个模块分开导入：
#   btcache  —— 纯数据 + 纯解析，可离线测试
#   btsignal —— 真实 D-Bus 连接，需要真机
#
# 任一失败都只是「退回轮询」，不能让插件起不来。
try:
    import btcache  # type: ignore
    _BTCACHE_IMPORT_ERR = None
except Exception:
    btcache = None
    _BTCACHE_IMPORT_ERR = traceback.format_exc()

try:
    import btsignal  # type: ignore
    _BTSIGNAL_IMPORT_ERR = None
except Exception:
    btsignal = None
    _BTSIGNAL_IMPORT_ERR = traceback.format_exc()

try:
    import wifi  # type: ignore
    _WIFI_IMPORT_ERR = None
except Exception:
    wifi = None
    _WIFI_IMPORT_ERR = traceback.format_exc()

try:
    import quality  # type: ignore
    _QUALITY_IMPORT_ERR = None
except Exception:
    quality = None
    _QUALITY_IMPORT_ERR = traceback.format_exc()

try:
    import bterr  # type: ignore
    _BTERR_IMPORT_ERR = None
except Exception:
    bterr = None
    _BTERR_IMPORT_ERR = traceback.format_exc()

try:
    import transport  # type: ignore
    _TRANSPORT_IMPORT_ERR = None
except Exception:
    transport = None
    _TRANSPORT_IMPORT_ERR = traceback.format_exc()

DEFAULT_SETTINGS = {
    "auto_start": True,        # 插件加载时自动进入「可被发现」
    "discoverable": True,      # 期望的可被发现状态（用于保活）
    "keep_alive": True,        # 每 60s 复查一次可发现性（BlueZ 默认 180s 超时）
    "alias": "Steam Deck",
    "resume_restore": True,    # 唤醒后自动恢复可发现 / 重连上次的设备
    "last_device": "",         # 上次连接过的设备 MAC（唤醒后优先重连它）
    "focus_mode": "coexist",   # 音频焦点：receiver_first / coexist / manual
    "silence_disconnect": 0,   # 静音 N 秒后自动断开（0 = 关闭）
    "eq_preset": "flat",       # 均衡器预设
    "latency_profile": "balanced",  # 延迟档位：low / balanced / stable
    "multi_output": False,     # 多输出同步（combine-stream）
    "auto_gain": False,        # 自动增益（默认关闭：避免和用户手动调节抢控制权）
    "codec_preset": "balanced",  # 音质预设：balanced / quality / stable
    # v3.9.0：BlueZ 信号订阅开关（默认开）。
    #
    # 为什么留成可关：订阅依赖系统总线的行为，在极少数环境下
    # 可能反而更耗电（比如总线一直在推无关信号）。留个开关
    # 让用户能退回纯轮询，不用改代码。
    #
    # 关掉后 `_main()` 不启动订阅线程，`signal_cache` 保持 None，
    # 各读取路径走 CLI —— 功能完全正常，只是开销回到 v3.8.8 水平。
    "signal_subscribe": True,
}

_ERR = "__bt_error__"
# 可读错误的 i18n key（前端 t() 取文案）与短标识（日志/判断用）。
# 只在能识别错误类型时才出现，认不出就不带这两个字段。
_ERR_KEY = "__bt_error_key__"
_ERR_CODE = "__bt_error_code__"


try:
    from rpcbase import safe as _safe, err_payload as _err_payload  # type: ignore
    _RPCBASE_IMPORT_ERR = None
except Exception:
    _RPCBASE_IMPORT_ERR = traceback.format_exc()

    def _safe(fn):
        return fn

    def _err_payload(text):
        return {_ERR: text}

# 用户手动调音量后的「保护期」（秒）。
# 这段时间内自动增益不干预，避免滑杆刚拖动就被拽回去。
MANUAL_GRACE = 90


def _setting_ok(key, value, default):
    """校验单个设置项的类型与取值。

    返回 True 表示可以接受。原则：
    - 类型必须和默认值一致（bool / int / str）
    - 字符串有长度上限，避免被写入超长内容
    - 枚举型字段必须在白名单里
    """
    # bool 必须单独判断（Python 里 bool 是 int 的子类）
    if isinstance(default, bool):
        return isinstance(value, bool)

    if isinstance(default, int):
        if isinstance(value, bool) or not isinstance(value, int):
            return False
        # 数值范围保护
        if key == "silence_disconnect":
            return 0 <= value <= 3600
        return 0 <= value <= 1_000_000

    if isinstance(default, str):
        if not isinstance(value, str):
            return False
        if len(value) > 200:
            return False
        # 枚举白名单
        if key == "focus_mode":
            return value in ("receiver_first", "coexist", "manual")
        if key == "latency_profile":
            return value in ("low", "balanced", "stable")
        if key == "codec_preset":
            return value in ("", "balanced", "quality", "stable")
        if key == "eq_preset":
            return value in ("flat", "bass", "vocal", "bright", "loudness", "custom")
        if key == "last_device":
            # 空字符串或合法 MAC
            return value == "" or bool(re.match(r"^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$", value))
        return True

    return False





try:
    from rpc_mixins import (  # type: ignore
        RpcAdapterMixin,
        RpcDeviceMixin,
        RpcAudioMixin,
        RpcPowerMixin,
        RpcDiagMixin,
    )
    _MIXIN_IMPORT_ERR = None
except Exception:
    # 兜底：mixin 加载失败时给空基类，让插件至少能起来并报告问题，
    # 而不是整个 import 就崩（那样界面上什么都不会显示）
    _MIXIN_IMPORT_ERR = traceback.format_exc()

    class RpcAdapterMixin:  # type: ignore
        pass

    class RpcDeviceMixin:  # type: ignore
        pass

    class RpcAudioMixin:  # type: ignore
        pass

    class RpcPowerMixin:  # type: ignore
        pass

    class RpcDiagMixin:  # type: ignore
        pass



class Plugin(
    RpcAdapterMixin,
    RpcDeviceMixin,
    RpcAudioMixin,
    RpcPowerMixin,
    RpcDiagMixin,
):
    settings = {}
    settings_path = ""
    log_file = ""
    bz = None
    wp = None
    wpcfg = None
    sleeper = None
    foc = None
    guard = None
    norm = None
    eqcfg = None
    outcfg = None
    meta = None
    qcfg = None
    dim = None                  # DimSession（息屏会话）
    # v3.9.0：BlueZ 信号订阅。两者都为 None 时表示「退回轮询」。
    signal_cache = None         # btcache.StateCache（信号驱动的状态快照）
    signal_watcher = None       # btsignal.SignalWatcher（后台订阅线程）
    # v3.9.0：功能不可用的原因（空串 = 一切正常）。
    # 目前只有 "bluetoothctl" 一种，但留成字符串便于以后扩展。
    _unavailable_reason = ""
    _keep_task = None
    _last_manual_volume = 0.0   # 用户最后一次手动调音量的时间戳（0 = 从未调过）
    _auto_gain_done = False     # 本次音源会话是否已自动增益过
    _gain_session = None        # 当前音源会话标识（外部源节点 id）
    _inflight_cache = None      # 同一 key 的并发缓存计算去重
    # status() 的分层缓存：{key: (时间戳, 值)}
    _cache = None
    _pre_sleep = None          # 睡前快照：{"powered","discoverable","connected":[mac]} 
    # 本会话里「A2DP 曾经就绪过」的设备 MAC 集合。
    #
    # 为什么需要它？
    # --------------
    # 真机反馈（PR #1206, nicholasyoannou）：**暂停播放后**界面又冒出
    # 「正在协商音频（A2DP）…」的提示。
    #
    # 根因：暂停后 PipeWire 会把空闲的 `bluez_input.<MAC>` 节点回收掉
    # （省资源，正常行为），部分手机还会顺手把 card profile 降级。
    # 于是 `ready` 从 True 掉回 False，界面就误以为还在协商。
    #
    # 但「协商」只发生在一件事的开头：设备刚连上、音频链路刚建立。
    # 一旦这个设备在本会话里成功出过声，之后再检测不到节点，
    # 那是**播放结束**，不是**还在协商**。两者必须区分开。
    #
    # 所以这里记住「已经成功过」的 MAC：只要它在集合里，
    # 就再也不显示协商提示，直到设备断开（从 connected 里消失）才移除。
    _a2dp_ever_ready = None

    # ------------------------------------------------------------------
    # 日志
    # ------------------------------------------------------------------
    def _log(self, msg):
        line = time.strftime("%Y-%m-%d %H:%M:%S ") + str(msg)
        try:
            if self.log_file:
                try:
                    if os.path.exists(self.log_file) and os.path.getsize(self.log_file) > 1_000_000:
                        os.remove(self.log_file)
                except Exception:
                    pass
                with open(self.log_file, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
        except Exception:
            pass
        try:
            decky.logger.info("[bt] " + str(msg))
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 设置持久化
    # ------------------------------------------------------------------
    def _load_settings(self):
        """读取设置。

        ⚠️ 不信任磁盘上的内容。评审意见指出「后端假设读到的东西都是自己写的」
        是不安全的 —— 这个文件用户可能手改过、可能被别的程序覆盖、可能损坏。
        所以这里做**逐项类型校验**：类型不对就丢弃该项、回退默认值，
        而不是把任意 JSON 值塞进运行时。
        """
        s = dict(DEFAULT_SETTINGS)
        try:
            if self.settings_path and os.path.exists(self.settings_path):
                with open(self.settings_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    dropped = []
                    for k, default in DEFAULT_SETTINGS.items():
                        if k not in data:
                            continue
                        v = data[k]
                        if _setting_ok(k, v, default):
                            s[k] = v
                        else:
                            dropped.append(k)
                    if dropped:
                        self._log("Invalid setting type; fell back to the default: %s" % ", ".join(dropped))
                else:
                    self._log("The settings file is not a JSON object; ignored it and fell back to defaults")
        except Exception as e:  # noqa: BLE001
            self._log("Failed to read settings (using defaults): %s" % e)
        self.settings = s
        return s

    def _save_settings(self):
        try:
            os.makedirs(os.path.dirname(self.settings_path), exist_ok=True)
            tmp = self.settings_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.settings, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.settings_path)
        except Exception as e:  # noqa: BLE001
            self._log("Failed to save settings: %s" % e)

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    async def _main(self):
        # 分层缓存容器（status() 用）
        self._cache = {}
        self._inflight_cache = {}
        self._a2dp_ever_ready = set()
        # 上一次读到的 profile 名（v3.9.8）。
        # 信号缓存路径拿不到 profile 名，又不想为了知道方向
        # 而每次跑 `pactl`（那会拿掉去 CLI 化的收益），
        # 所以把上次读到的记下来复用。
        self._profile_hint = ""
        # ⚠️ v3.9.0：把可选依赖注入 rpcbase。
        #
        # `@_safe` 现在住在 rpcbase.py 里（RPC 拆成 mixin 后必须这么做，
        # 否则 main → rpc_mixins → main 是循环导入）。
        # 但 rpcbase 不能在顶层 `import bt` —— bt 依赖 decky stub，
        # 测试环境是在 sys.path 里塞假模块的，导入时机会太早。
        # 所以改成注入。
        try:
            import rpcbase  # type: ignore
            rpcbase.set_deps(bt, bterr)
        except Exception:
            pass
        runtime = getattr(decky, "DECKY_PLUGIN_RUNTIME_DIR", _PLUGIN_DIR)
        logdir = getattr(decky, "DECKY_PLUGIN_LOG_DIR", runtime)
        try:
            os.makedirs(runtime, exist_ok=True)
            os.makedirs(logdir, exist_ok=True)
        except Exception:
            pass
        self.settings_path = os.path.join(runtime, "settings.json")
        self.log_file = os.path.join(logdir, "bt-speaker.log")
        self._log("Plugin started")

        self._load_settings()

        if bt is None:
            self._log("Failed to import the bt module: \n%s" % (_BT_IMPORT_ERR or ""))
            return
        self.bz = bt.BlueZ(self._log)
        self.wp = bt.Wp()
        self.wpcfg = bt.WpConfig(self._log, bz=self.bz)
        # ⚠️ v3.9.1 真机缺陷：配置文件不会自动更新。
        #
        # `apply()` 只在用户点「应用调优」时调，启动时不写。
        # 于是老用户的配置永远停在安装当天的版本 ——
        # 即使模板里已经修正了 `bluez5.roles`（去掉 hfp_ag）。
        #
        # 真机后果（用户报「deck 和 pc 握手成功一会就断开」）：
        # 旧配置带 hfp_ag，Deck 同时尝试 HFP 和 A2DP，HFP 失败把
        # A2DP 也拖下水（Device or resource busy），最后 Reason.Local 断开。
        try:
            if self.wpcfg.ensure_current():
                self._log("WirePlumber config refreshed; restarting it so the new roles take effect")
                await self.wpcfg.restart()
        except Exception as e:  # noqa: BLE001
            self._log("Failed to refresh the WirePlumber config on startup: %s" % e)
        self.foc = focus.Focus(self.wp, self._log) if focus is not None else None
        if silence is not None:
            self.guard = silence.SilenceGuard(self.settings.get("silence_disconnect", 0), self._log)
            self.norm = silence.Normalizer(self._log)
        self.eqcfg = eq.EqConfig(self._log) if eq is not None else None
        self.outcfg = output.CombineConfig(self._log) if output is not None else None
        self.meta = metadata.Metadata(self._log) if metadata is not None else None
        self.qcfg = quality.QualityConfig(self._log) if quality is not None else None

        # 息屏会话：背光 + 休眠抑制 + 兜底定时器 + 链路看护。
        #
        # 为什么打包成一个对象而不是散在 Plugin 里？
        # 这三样共享状态且有严格顺序约束（先拿锁再关屏、先开背光再放锁）。
        # 散着写时约束只存在于注释里，后续改动很容易破坏；收进 DimSession
        # 之后只有一条路径，漏掉清理变得不可能。详见 dimsession.py。
        dimmer = screen.Dimmer(self._log) if screen is not None else None
        inhibitor = inhibit.Inhibitor(self._log) if inhibit is not None else None
        self.dim = (dimsession.DimSession(
            dimmer=dimmer, inhibitor=inhibitor, bz=self.bz,
            settings=self.settings, log=self._log,
            screen_mod=screen, inhibit_mod=inhibit,
            # v3.4.1：guard 要靠它判断「还在放歌吗」，决定该不该自动恢复
            a2dp_mod=a2dp,
        ) if dimsession is not None else None)

        if not bt.BlueZ.available():
            self._log("Warning: bluetoothctl is not available; Bluetooth features are disabled")
            # ⚠️ v3.9.0：记下「为什么功能不可用」，让 status() 能如实报告。
            #
            # 原来只是 return，前端看到的是「适配器关着、没有设备」——
            # 用户会以为是自己没开蓝牙，而真实原因是插件找不到
            # `bluetoothctl`（PATH 不全、系统更新换了路径、权限问题）。
            #
            # 这两个字段是「诊断信息」，不影响任何功能逻辑。
            self._unavailable_reason = "bluetoothctl"
            return

        # 恢复上次的设备名
        alias = (self.settings.get("alias") or "").strip()
        if alias:
            try:
                info = await self.bz.show(force=True)
                if info.get("alias") != alias:
                    await self.bz.set_alias(alias)
            except Exception as e:  # noqa: BLE001
                self._log("Failed to restore the device name: %s" % e)

        if self.settings.get("auto_start", True):
            try:
                await self.bz.start_agent()
                await self.bz.power_on()
                if self.settings.get("discoverable", True):
                    await self.bz.set_discoverable(True)
                self._log("Automatically entered discoverable mode")
            except Exception as e:  # noqa: BLE001
                self._log("Auto-start failed: %s" % e)

        # ⚠️ v3.9.0：启动 BlueZ 信号订阅。
        #
        # 目的：把「连接状态 / 曲目 / 编码器」从「每 2 秒 fork 十几个进程」
        # 改成「事件驱动 + 内存快照」。
        #
        # 失败是**允许的**：老 BlueZ、系统总线不可用、权限不足都会失败。
        # 那时 `signal_cache` 保持 None，各读取路径继续走原来的 CLI 逻辑，
        # 功能不受影响，只是还按老间隔轮询。
        if self.settings.get("signal_subscribe", True) and \
                btcache is not None and btsignal is not None:
            try:
                self.signal_cache = btcache.StateCache(self._log)
                self.signal_watcher = btsignal.SignalWatcher(
                    self.signal_cache, self._log)
                started = self.signal_watcher.start()
                self._log(
                    "BlueZ signal subscription %s"
                    % ("started" if started else "unavailable, falling back to polling"))
                # ⚠️ v3.9.0 真机修正：订阅启动后必须**播种**已连接的设备。
                #
                # 信号订阅只收「订阅之后发生」的变化。而插件启动时手机
                # 往往早就连好了 —— `Connected: true` 那条信号几小时前
                # 就发过了。实测（2026-12-09）：
                #
                #     events=12, transports=1, devices=0
                #     connected_macs() = []
                #
                # 于是 `_read_codec()` 的零 fork 快路径永远进不去
                # （第一行就是 `if macs:`），每次退化到 CLI ——
                # 功能正常，但性能收益一点没兑现。
                #
                # 播种只花 1 次 fork（`bluetoothctl devices Connected`），
                # 之后靠信号维护。这是「一次性成本换长期零轮询」。
                if started:
                    await self._seed_signal_cache()
            except Exception as e:  # noqa: BLE001
                self._log("BlueZ signal subscription failed to start: %s" % e)
                self.signal_cache = None
                self.signal_watcher = None

        if self.settings.get("keep_alive", True):
            self._keep_task = asyncio.create_task(self._keep_alive_loop())

        # 睡眠 / 唤醒监听（掌机核心场景：合盖再开盖，蓝牙状态不能丢）
        if self.settings.get("resume_restore", True) and power is not None:
            try:
                self.sleeper = power.SleepWatcher(self._on_power_event, self._log)
                await self.sleeper.start()
            except Exception as e:  # noqa: BLE001
                self._log("Failed to start the sleep watcher (main features are unaffected): %s" % e)
                self.sleeper = None

        # ⚠️ 启动自愈：把上次遗留的关屏状态清掉（v3.4.3）
        #
        # 真机事故（2026-12-08）：息屏后卡死，屏幕再也亮不回来，只能 SSH 救。
        #
        # 根因：Gamescope 的 `display_sleep` 关闭状态保存在**合成器**里，
        # 不在插件进程里。插件一重启（Decky 重启、插件重载、崩溃），
        # 内存里的 `dimmed` 变成 False，于是：
        #   - 没有 guard 在跑（`_start_guard()` 只在 enter() 里调用）
        #   - 没有任何人知道面板还关着
        #   - 前端遮罩状态也随重启丢失，输入事件无人接管
        # 结果就是永久黑屏。
        #
        # 现在每次启动都检查一次：面板若是关着的（且不是用户自己设的），
        # 立刻唤醒。这比任何定时器都可靠 —— 它不依赖插件活着的时长。
        await self._recover_orphaned_panel()

    async def _recover_orphaned_panel(self):
        """启动时清理上次遗留的关屏状态，装上进程外看护，并开始心跳。

        只在**确实关着**时才动作，且失败只记日志不抛错 ——
        自愈本身绝不能让插件启动失败。
        """
        if screen is None:
            return
        try:
            dimmer = getattr(self.dim, "_dimmer", None) if self.dim else None
            if dimmer is not None and getattr(dimmer, "dimmed", False):
                # 已经在息屏态（同一次进程内）说明是正常的会话，不要动
                return
            st = screen.read_dpms()
            if st.get("off"):
                self._log("Found the internal panel still off from a previous run "
                          "(dpms=%s); waking it up" % st.get("dpms", "?"))
                r = await asyncio.get_event_loop().run_in_executor(
                    None, screen.gamescope.wake_panel)
                if r.get("ok"):
                    self._log("Recovered the internal panel on startup")
                else:
                    self._log("Failed to recover the internal panel on startup: %s"
                              % r.get("error", ""))
        except Exception as e:  # noqa: BLE001
            self._log("Panel recovery on startup failed: %s" % e)

        # 进程外看护：插件崩溃 / 重启后仍能把卡住的面板救回来。
        # 这是「永久黑屏」事故（2026-12-08）的结构性修复 ——
        # 进程内的定时器在进程死掉后无能为力。
        try:
            r = await asyncio.get_event_loop().run_in_executor(
                None, screen.install_guard)
            if r.get("ok"):
                self._log("Installed the out-of-process panel guard "
                          "(checks every %d min)" % r.get("interval_minutes", 0))
            else:
                self._log("Could not install the out-of-process panel guard: %s"
                          % r.get("error", ""))
        except Exception as e:  # noqa: BLE001
            self._log("Installing the out-of-process panel guard failed: %s" % e)

        # 心跳：告诉看护「插件还活着，别插手」。
        # 看护只在心跳超过 60 秒没更新时才认为插件已死并接手。
        self._beat_task = asyncio.create_task(self._heartbeat_loop())

    async def _heartbeat_loop(self):
        """每 10 秒更新一次心跳文件。

        为什么是 10 秒？看护的容忍度是 60 秒，留 6 倍余量 ——
        即使有一次 GC 停顿或磁盘抖动也不会被误判成「插件已死」。
        写入开销可忽略（一个空文件）。
        """
        while True:
            try:
                screen.touch_heartbeat()
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(10)

    async def _unload(self):
        """卸载清理。

        ⚠️ 必须**尽快返回** —— Decky 会等这个方法结束后才完成卸载，
        用户感受就是「卸载好慢」。原本这里有 3 + 2 = 5 秒的等待
        （等 agent 进程退出 + 等睡眠监听退出）。

        现在：
        - 所有清理都走 quick 路径（kill 后不等子进程退出）
        - 快速部分整体包一个 2 秒超时兜底，万一某个清理卡住也不会拖住卸载
        - 子进程被 kill 后由系统回收，不需要我们等它

        ⚠️ 这里**刻意不动任何系统配置**（不删配置文件、不改 BlueZ 属性、
        不断开设备）。理由见 _do_unload 里的说明：插件的配置片段只影响
        「音质/音量/路由」这些调优，删不删都改变不了「Deck 能不能当音箱」——
        那是 SteamOS 自带的 a2dp_sink 角色决定的。

        早期版本曾在这里断开所有已连接设备，那是个错误：它会把用户自己
        连着的蓝牙耳机一起断掉，而收益为零。
        """
        try:
            await asyncio.wait_for(self._do_unload(), timeout=2.0)
        except asyncio.TimeoutError:
            self._log("Unload cleanup timed out (forced to continue)")
        except Exception as e:  # noqa: BLE001
            self._log("Unload cleanup error: %s" % e)


    async def _do_unload(self):
        self._log("Plugin unloading")
        # 0. 最优先：结束息屏会话。
        #    它内部保证「恢复背光 → 释放抑制锁 → 停定时器」的顺序，
        #    漏掉任何一步都会给用户留下黑屏或无法休眠的机器。
        if self.dim is not None:
            try:
                await self.dim.shutdown()
            except Exception as e:  # noqa: BLE001
                self._log("Failed to end the screen-off session during unload: %s" % e)
        # 移除进程外看护（卸载后不该再留定时器）
        if screen is not None:
            try:
                await asyncio.get_event_loop().run_in_executor(
                    None, screen.remove_guard)
            except Exception as e:  # noqa: BLE001
                self._log("Failed to remove the panel guard: %s" % e)
        # 停心跳（看护会据此判定插件已退出；先删文件让它立刻生效）
        if getattr(self, "_beat_task", None) is not None:
            try:
                self._beat_task.cancel()
            except Exception:
                pass
            self._beat_task = None
        if screen is not None:
            try:
                os.remove(screen.heartbeat_path())
            except OSError:
                pass
        # 1. 停后台任务（不 await，避免拖慢）
        if self._keep_task is not None:
            try:
                self._keep_task.cancel()
            except Exception:
                pass
            self._keep_task = None
        # 2. 停睡眠监听（快速路径，不等进程退出）
        if self.sleeper is not None:
            try:
                await self.sleeper.stop(quick=True)
            except Exception:
                pass
            self.sleeper = None
        # 2.5 停 BlueZ 信号订阅（v3.9.0）
        #
        # 必须在停 agent 之前 —— 订阅线程会读 BlueZ 的对象，
        # 先停 agent 会让它在中途读到「对象不存在」而刷日志。
        if self.signal_watcher is not None:
            try:
                self.signal_watcher.stop()
            except Exception:  # noqa: BLE001
                pass
            self.signal_watcher = None
        if self.signal_cache is not None:
            try:
                self.signal_cache.clear()
            except Exception:  # noqa: BLE001
                pass
            self.signal_cache = None

        # 3. 停配对 agent（快速路径）
        if self.bz is not None:
            try:
                await self.bz.stop_agent(quick=True)
            except Exception:
                pass

        # 4. 还原 `DiscoverableTimeout`（v3.9.0 补上的）
        #
        # ⚠️ 这是**唯一**一项卸载时必须还原的系统配置，理由是它是插件
        # 主动改坏的，而且后果对用户可见。
        #
        # `set_discoverable(True)` 为了「Deck 一直能被手机搜到」，会把
        # `DiscoverableTimeout` 从 BlueZ 的出厂默认 180 秒改成 `0`
        # （永不过期）。如果卸载时不还回去，Deck 会**一直广播自己** ——
        # 用户卸载了插件，却发现周围任何设备都还能搜到并连上来，会以为
        # 「我没卸载干净」。
        #
        # 为什么其他配置不还原：那些（roles 收窄 / hw-volume /
        # autoswitch）只影响易用性，删不删都改变不了「Deck 能不能当
        # 音箱」—— 那是 SteamOS 自带的 a2dp_sink 角色决定的。而这一项
        # 是我们把系统的「默认会停」改成了「永不停止」，属于副作用外溢。
        #
        # 为什么只还原超时、不断开设备：用户可能正戴着蓝牙耳机听歌，
        # 或者正用手机当音箱。适配器是系统的，我们只还回自己改过的那一项。
        if self.bz is not None and self.settings.get("discoverable", True):
            try:
                ok = await asyncio.wait_for(
                    self.bz.reset_discoverable_timeout(), timeout=1.0)
                self._log("Restored DiscoverableTimeout to the default: %s" % ok)
            except Exception as e:  # noqa: BLE001
                # 失败不影响卸载 —— 用户要的是「插件没了」，不是
                # 「卸载因为还原失败而卡住」。
                self._log("Failed to restore DiscoverableTimeout: %s" % e)

        # 注意：除了上面那一项，这里**不**做其他系统配置还原，
        # 也不断开已连接设备。
        #
        # 曾经尝试过「卸载时删配置 + 断开设备」，后来查证发现方向是错的：
        # SteamOS 3.7+ 的 WirePlumber 默认 bluez5.roles 就含 a2dp_sink，
        # 任何 Deck 不装插件都能当蓝牙音箱。插件改的那些（roles 收窄、
        # hw-volume、autoswitch）只影响易用性，删掉也不会让它「不再当音箱」。
        #
        # 更糟的是「断开所有已连接设备」会误伤用户自己的蓝牙耳机 ——
        # 那是他自己的设备，不是插件该管的。所以彻底删掉。

    # ------------------------------------------------------------------
    # RPC：息屏 / 唤醒（逻辑在 dimsession.py）
    # ------------------------------------------------------------------





    # ------------------------------------------------------------------
    # 睡眠 / 唤醒处理
    # ------------------------------------------------------------------
    async def _on_power_event(self, sleeping):
        """睡前一秒做快照，唤醒后按快照恢复。"""
        if sleeping:
            await self._snapshot_before_sleep()
        else:
            await power.wait_resume_settle()
            await self._restore_after_resume()

    async def _snapshot_before_sleep(self):
        snap = {"powered": False, "discoverable": False, "connected": []}
        try:
            info = await self.bz.show(force=True)
            snap["powered"] = bool(info.get("powered"))
            snap["discoverable"] = bool(info.get("discoverable"))
        except Exception as e:  # noqa: BLE001
            self._log("Pre-sleep snapshot: failed to read the adapter %s" % e)
        try:
            for d in await self.bz.list_devices("Connected"):
                snap["connected"].append(d["mac"])
                self.settings["last_device"] = d["mac"]
        except Exception as e:  # noqa: BLE001
            self._log("Pre-sleep snapshot: failed to read connected devices %s" % e)
        if snap["connected"]:
            self._save_settings()
        self._pre_sleep = snap
        self._log(
            "Pre-sleep snapshot: powered=%s discoverable=%s connected=%d"
            % (snap["powered"], snap["discoverable"], len(snap["connected"]))
        )

    async def _restore_after_resume(self):
        """唤醒后恢复蓝牙状态。

        顺序有讲究：
        1. 先确保适配器上电（睡眠时可能被 rfkill 关掉）
        2. 再重启配对 agent（子进程被冻结过，很可能已失联）
        3. 然后恢复可发现（DiscoverableTimeout 在睡眠期间照常计时）
        4. 最后尝试重连睡前连着的设备

        ⚠️ v3.9.0：开头先**清空信号缓存**。
        睡眠期间设备可能已经掉线，而我们收不到那段信号（线程被冻结）。
        不清的话 `connected_macs()` 会返回已经不存在的设备，
        `_read_codec` 去查一个不存在的 transport 拿到空值 ——
        表现为「明明断了，界面还显示连着」。
        """
        self._invalidate_signal_cache("resumed from sleep")
        snap = self._pre_sleep or {}
        actions = []
        try:
            info = await self.bz.show(force=True)
        except Exception as e:  # noqa: BLE001
            self._log("Resume restore: failed to read the adapter %s" % e)
            return

        # 1. 上电
        if snap.get("powered", True) and not info.get("powered"):
            try:
                await self.bz.power_on()
                actions.append("power on")
            except Exception as e:  # noqa: BLE001
                self._log("Resume restore: failed to power on %s" % e)

        # 2. agent
        if not self.bz.agent_alive():
            try:
                await self.bz.start_agent()
                actions.append("restart the pairing agent")
            except Exception as e:  # noqa: BLE001
                self._log("Resume restore: failed to restart the agent %s" % e)

        # 3. 可发现
        if snap.get("discoverable", self.settings.get("discoverable", True)):
            try:
                info2 = await self.bz.show(force=True)
                if info2.get("powered") and not info2.get("discoverable"):
                    await self.bz.set_discoverable(True)
                    actions.append("restore discoverability")
            except Exception as e:  # noqa: BLE001
                self._log("Resume restore: failed to enable discoverability %s" % e)

        # 4. 重连
        candidates = list(snap.get("connected") or [])
        last = (self.settings.get("last_device") or "").strip()
        if last and last not in candidates:
            candidates.append(last)
        for mac in candidates:
            try:
                d = await self.bz.info(mac)
                if d.get("connected"):
                    continue
                await self.bz.device_action(mac, "connect")
                actions.append("reconnect %s" % (d.get("name") or mac))
            except Exception as e:  # noqa: BLE001
                self._log("Resume restore: failed to reconnect %s %s" % (mac, e))

        self._log("Resume restore finished: %s" % ("、".join(actions) if actions else "no action needed"))
        self._pre_sleep = None

    async def _keep_alive_loop(self):
        """后台保活：BlueZ 的 DiscoverableTimeout 默认 180s，定期复查保证能被搜到。

        ⚠️ 同时承载「静音守卫」，但两者**必须解耦**（v3.3.1 修）
        -----------------------------------------------------
        早期静音守卫写在 `if not discoverable: continue` **之后**，
        于是用户一关掉「可被发现」（配对完成后很常见的选择），
        「静音自动断开」这个完全不相关的功能也跟着失效了。

        现在拆成两段独立逻辑：可被发现是一件事，静音断开是另一件事。

        另外轮询间隔从固定 60 秒改成 **15 秒**：静音超时最短可设 30 秒，
        60 秒一跳意味着用户设 30 秒实际最坏要 120 秒才断。15 秒足够灵敏，
        而这里每次只做「读节点状态」（走共享缓存，通常零进程）。
        """
        while True:
            try:
                await asyncio.sleep(15)

                # --- 1. 可被发现保活（与静音守卫无关）---
                if self.settings.get("discoverable", True):
                    await self._keep_discoverable()

                # --- 2. 静音守卫（独立判断，不受上面影响）---
                if self.guard is not None and self.guard.enabled:
                    await self._check_silence()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                self._log("Keep-alive loop error: %s" % e)

    async def _keep_discoverable(self):
        """确保 agent 活着、适配器一直可被发现。

        `bluetoothctl show` 自带 2 秒缓存，所以 15 秒一跳并不会频繁 fork。
        """
        if self.bz is None:
            return
        if not self.bz.agent_alive():
            try:
                await self.bz.start_agent()
            except Exception as e:  # noqa: BLE001
                self._log("Keep-alive: failed to restart the agent %s" % e)
        info = await self.bz.show(force=True)
        if info.get("powered") and not info.get("discoverable"):
            await self.bz.set_discoverable(True)
            self._log("Keep-alive: re-enabled discoverability")

    # ------------------------------------------------------------------
    # 静音守卫
    # ------------------------------------------------------------------
    async def _check_silence(self):
        """检查外部源是否还在活跃；超时就断开。

        活跃判定优先用 `pw-dump` 的 node.state（零额外开销），
        拿不到就退回「有没有 bluez_input 节点」这个弱信号。
        """
        active = False
        try:
            states = await silence.read_node_states()
            if states is not None:
                active = any(s["active"] for s in states)
            else:
                text = await self.wp.status_text()
                active = nodes is not None and nodes.has_external_source(text)
        except Exception as e:  # noqa: BLE001
            self._log("Silence check failed: %s" % e)
            return

        if not self.guard.observe(active):
            return

        # 超时了：断开所有已连接的设备
        try:
            connected = await self.bz.list_devices("Connected")
        except Exception:
            connected = []
        for d in connected:
            try:
                await self.bz.device_action(d["mac"], "disconnect")
                self._log("Auto-disconnect on silence: %s" % d["name"])
            except Exception as e:  # noqa: BLE001
                self._log("Auto-disconnect on silence failed for %s: %s" % (d["mac"], e))
        self.guard.reset()

    # ------------------------------------------------------------------
    # 轻量缓存：status() 每次要 fork 6~7 个外部进程，其中不少数据几乎不变。
    # 按「变化频率」分层缓存，把轮询开销压下来。
    #
    # ⚠️ 容量与过期（v3.3.0）
    # ---------------------
    # 早期这个 dict 只写不删：key 里含 MAC（`dev_info:CC:42:...`），
    # 连过的设备越多、条目越涨，而且**过期的条目永远留在内存里**。
    # 长时间开着插件（Deck 上很常见）就是慢性泄漏。
    # 现在写入时顺手清掉过期项，并给一个硬上限兜底。
    # ------------------------------------------------------------------
    _CACHE_MAX = 64

    def _cache_put(self, key, ttl, val):
        """写缓存：顺手清理过期条目，并保证不超过硬上限。"""
        if self._cache is None:
            self._cache = {}
        now = time.time()
        self._cache[key] = (now, val)

        if len(self._cache) <= self._CACHE_MAX:
            return
        # 先按「本条的 ttl」清不掉别的条目（ttl 是每条自己的），
        # 这里用保守策略：清掉**最久没被更新**的一半。
        items = sorted(self._cache.items(), key=lambda kv: kv[1][0])
        for k, _ in items[: max(1, len(items) // 2)]:
            self._cache.pop(k, None)

    def _cached(self, key, ttl, factory):
        """取缓存；过期或未命中时调用 factory 重新计算。

        factory 是同步函数（用于纯计算）；异步的请用 _cached_async。
        """
        if self._cache is None:
            self._cache = {}
        now = time.time()
        hit = self._cache.get(key)
        if hit is not None and (now - hit[0]) < ttl:
            return hit[1]
        try:
            val = factory()
        except Exception as e:  # noqa: BLE001
            self._log("Cache computation failed for %s: %s" % (key, e))
            val = hit[1] if hit is not None else None
        self._cache_put(key, ttl, val)
        return val

    async def _cached_async(self, key, ttl, factory):
        """异步版的缓存。

        ⚠️ 三个修复（v3.3.1）
        -------------------
        1. **in-flight 去重**：原来先查缓存、再 `await factory()`、最后写回，
           中间没有任何互斥。QAM 面板和全屏页各自订阅，两个 `status()`
           并发进来时会**同时 miss**，各自 fork 一遍 `bluetoothctl info`。
           （前端的 `_inflight` 只是前端单例，拦不住两个组件各自发起的 RPC。）
           现在同一个 key 的并发请求共享同一个 future。

        2. **时间戳用「写入时刻」而不是「开始时刻」**：原来 `now` 在
           `await` 之前捕获，慢调用（如 `wifi.detect` 3 秒）写进去时
           已经「过期一半」，下次调用立刻再 fork。

        3. **失败不污染缓存**：原来 factory 抛异常时把 `None` 写进缓存并
           刷新时间戳，于是一次瞬时失败会把 `wifi` 缓存成 `None` 达 60 秒
           （界面表现为「Wi-Fi 信息整块消失」）。现在失败只回退到旧值，
           **不更新缓存**，下次调用会重试。
        """
        if self._cache is None:
            self._cache = {}
        now = time.time()
        hit = self._cache.get(key)
        if hit is not None and (now - hit[0]) < ttl:
            return hit[1]

        # in-flight 去重：同一个 key 的并发请求共享一次计算
        if self._inflight_cache is None:
            self._inflight_cache = {}
        inflight = self._inflight_cache.get(key)
        if inflight is not None:
            return await inflight

        async def _compute():
            try:
                val = await factory()
            except Exception as e:  # noqa: BLE001
                self._log("Cache computation failed for %s: %s" % (key, e))
                # 失败不写缓存，只回退到旧值（让下次调用重试）
                return hit[1] if hit is not None else None
            self._cache_put(key, ttl, val)
            return val

        task = asyncio.ensure_future(_compute())
        self._inflight_cache[key] = task
        try:
            return await task
        finally:
            self._inflight_cache.pop(key, None)

    # ------------------------------------------------------------------
    # RPC：状态
    # ------------------------------------------------------------------
    async def _read_adapter(self):
        """读适配器状态，返回 (adapter, err)。供 `status()` 并发调用。"""
        try:
            return await self.bz.show(), None
        except Exception as e:  # noqa: BLE001
            return None, str(e)

    async def _read_volume_and_live(self):
        """读音量 / 默认 sink / 外部音源，返回 (vol, sink, live, status_text)。

        供 `status()` 并发调用。这四项来自同一次 `wpctl status`，
        所以必须放在同一个任务里 —— 拆开反而会让共享缓存命中不了。

        ⚠️⚠️ 血泪教训（v3.8.5，真机确认「能出声但界面说没在播」）
        ------------------------------------------------------
        原来这里用 `nodes.find_bt_input(status_text)` 找蓝牙输入节点，
        而它读的是 `wpctl status` 的文本。但：

            `wpctl status` 的 Sources 分节里**不显示 bluez_input 节点**！
            它只列出真实声卡源（内置麦克风等）。bluez_input 是 PipeWire
            在 A2DP transport 启动时创建的虚拟 source，只在 `pw-dump`
            的 `node.name` 里可见。

        后果：电脑连着、歌在放、Deck 正常出声，但界面上
        「正在播放」一直是空的，`live` 永远是 None。
        这也让前端永远按 IDLE 间隔轮询，音量归一化从未生效。

        `a2dp.py` 早就改用 `pw-dump` 了（`has_input_node`），这里漏改。
        现在统一：**优先用 pw-dump 找 bluez_input，失败才退回文本匹配**。
        """
        vol = {"volume": 0.0, "muted": False}
        sink = ""
        live = None
        status_text = ""
        try:
            # 三个互不依赖的读取并行（v3.9.14）
            #
            # 真机实测单个命令的裸耗时：
            #
            #     wpctl get-volume   19 ms
            #     wpctl status       21 ms
            #     pw-dump            32 ms   (306 KB JSON)
            #
            # 原来是串行 await，总耗时 = 三者之和 ≈ 72ms。
            # 而 `status()` 里其他三个子任务（adapter / devices / codec）
            # 只要 0~18ms —— 这个函数是整个 RPC 的瓶颈。
            #
            # 并行后总耗时 ≈ 最慢的那一个（32ms）。
            #
            # ⚠️ 为什么 `_find_bt_source` 不需要 `status_text`：
            #    它的主路径是 `pw-dump`（不用 status_text），
            #    只有回退路径才用文本匹配。那条路径本来就
            #    几乎永远返回 None（见函数注释），所以传空串不影响行为。
            vol_task = asyncio.ensure_future(self.wp.get_volume())
            status_task = asyncio.ensure_future(self.wp.status_text())
            src_task = asyncio.ensure_future(self._find_bt_source(""))

            vol = await vol_task
            status_text = await status_task
            sink = bt.Wp.parse_default_sink(status_text)
            src = await src_task
            if src is not None:
                detail = {"volume": src.get("volume"), "muted": False}
                try:
                    detail = await self.wp.get_volume_of(src["id"])
                except Exception:
                    pass
                live = {
                    "id": src["id"],
                    "name": src["name"],
                    "volume": detail["volume"],
                    "muted": detail["muted"],
                }
                # 自动增益：外部源偏轻就拉满（默认关闭，一次性）
                await self._apply_auto_gain(src["id"], detail["volume"])
                # 音量归一化：观察是否发生大幅跳变
                if self.norm is not None:
                    live["norm"] = self.norm.observe(detail["volume"])
        except Exception as e:  # noqa: BLE001
            self._log("Failed to read the volume: %s" % e)
        return vol, sink, live, status_text

    async def _read_devices(self):
        """读已连接 / 已配对设备，返回 (connected, paired)。供 `status()` 并发调用。"""
        connected, paired = [], []
        try:
            connected = await self.bz.list_devices("Connected")
            paired = await self.bz.list_devices("Paired")
        except Exception as e:  # noqa: BLE001
            self._log("Failed to read the device list: %s" % e)
        return connected, paired

    async def _find_bt_source(self, status_text):
        """找出蓝牙输入节点（谁在往 Deck 推音频），返回 {id, name, volume} 或 None。

        两条路径，**优先 pw-dump**：

          1. `pw-dump` 的 `node.name = bluez_input.<MAC>` —— 权威来源。
             A2DP transport 一启动就会有这个节点，和 `a2dp.has_input_node`
             用的是同一份数据，判定口径统一。

          2. 退回 `wpctl status` 的文本匹配（`nodes.find_bt_input`）——
             老版本 PipeWire 或 pw-dump 不可用时兜底。

        ⚠️ 为什么不只用 2：`wpctl status` 的 Sources 里根本不列 bluez_input，
           它只显示真实声卡源。所以 2 在绝大多数机器上**永远返回 None**，
           这就是「能出声但界面说没在播」的根因（v3.8.5）。

        ⚠️ 关于多设备：一个 Deck 同时只会有**一个** A2DP sink 流
           （AVDTP 限制，见 output.py 的说明），所以取第一个
           `bluez_input` 节点就是当前在推流的那台设备，不需要 MAC 匹配。
           这也让这个函数不必依赖已连接设备列表 —— 它可以和
           `_read_devices()` 真正并行。
        """
        # ---- 路径 1：pw-dump（权威）----
        if a2dp is not None:
            try:
                states = await a2dp.read_node_states()
                for st in (states or []):
                    name = st.get("name") or ""
                    if "bluez_input" not in name.lower():
                        continue
                    node_id = st.get("id")
                    if not node_id:
                        continue
                    detail = {"volume": None, "muted": False}
                    try:
                        detail = await self.wp.get_volume_of(node_id)
                    except Exception:
                        pass
                    return {
                        "id": node_id,
                        "name": name,
                        "volume": detail.get("volume"),
                    }
            except Exception as e:  # noqa: BLE001
                self._log("Failed to read node states for live detection: %s" % e)

        # ---- 路径 2：wpctl status 文本（兜底）----
        if nodes is not None:
            try:
                return nodes.find_bt_input(status_text)
            except Exception:
                return None
        return None

    def _role_from_profile(self, profile):
        """从 profile 名推断音频方向（v3.9.8）。

        ## 为什么需要这个

        旧代码在两处写死 `"role": "receive"`：

        ```python
        codec.update({..., "role": "receive", "source": "signal"})
        codec["role"] = "receive"
        ```

        真机实测：transport 存在、编码器协商成功（AAC），
        但 profile 是 `audio-gateway`（方向是 Source）。

        这时 UI 显示「AAC · 接收」，用户会以为
        「编码器都协商好了，应该有声音」——但实际上没有。

        ## 三种方向

        | role | 含义 | profile 特征 |
        |---|---|---|
        | `receive` | Deck 接收音频（当音箱） | 含 `a2dp-sink` |
        | `send`    | Deck 发送音频（当超级蓝牙） | 含 `a2dp-source` |
        | `call`    | 通话 profile | 含 `headset` / `hfp` / `hsp` |
        | `""`      | 推不出（如 `audio-gateway` / `off`） | —— |

        ⚠️ **推不出就返回空串，不要默认成 `receive`。**
        空串在 UI 上表现为「未知」，这是诚实的；
        默认成 `receive` 是说谎。
        """
        if not profile:
            return ""
        if focus is None:
            return ""
        try:
            return (focus.summarize_profile(profile) or {}).get("role", "")
        except Exception:  # noqa: BLE001
            return ""

    def _cached_profile_hint(self):
        """从上一次 `status()` 记下的 profile 名推断方向。

        ## 为什么需要缓存

        信号缓存路径（`signal_cache.transport_for`）拿到的只有
        `codec` / `state` / `volume`，**没有 profile 名**。

        而 profile 名只能靠 `pactl` 拿（一个子进程）。
        如果为了知道方向而每次都跑 `pactl`，
        就拿不到 v3.9.0 做的「去 CLI 化」收益。

        所以：上一次 `_read_codec` 走到路径 2（pactl）时把 profile 记下，
        本次直接用。缓存由 `_read_codec` 负责更新。

        ⚠️ 这是「可能陈旧」的提示，所以只用来填 role，
        不用来判定 `ready`（那个靠 `a2dp.sink_ready`）。
        """
        return getattr(self, "_profile_hint", "") or ""

    async def _read_codec(self):
        """读当前编码器 / 链路状态。供 `status()` 并发调用。

        ⚠️⚠️ v3.9.0：优先走 `org.bluez.MediaTransport1`（transport.py）
        -----------------------------------------------------------------
        真机问题：`status.codec` 一直是空的，界面上看不到编码器。

        根因：原来只读 `pactl list cards` 的 `Active Profile:`，而真机上那行是

            Active Profile: audio-gateway

        `audio-gateway` 是 PipeWire 对「A2DP 信源 或 HSP/HFP 网关」的笼统
        称呼，既没有 `a2dp-sink` 也没有编码器名 —— `summarize_profile()`
        认不出来，返回空字符串。

        `MediaTransport1` 直接暴露 AVDTP 协商结果（Codec / State / Volume），
        不依赖 PipeWire 怎么给 profile 起名，是更权威的来源。

        保留 `pactl` 作为**兜底**：老版本 BlueZ 或 transport 对象还没建好时，
        profile 名至少能给出「收发方向」这个信息。

        ⚠️ v3.9.0 第二轮：信号缓存优先（零 fork）
        -----------------------------------------
        如果 BlueZ 信号订阅在工作，`signal_cache` 里已经有 transport 的
        `State` / `Codec` —— 直接从内存读，**不 fork 任何进程**。

        这是「降低轮询开销」的关键一环：`_read_codec` 原来要跑 1 次
        `busctl tree` + 3 次 `busctl get-property`，共 4 个进程；
        走缓存就是 0 个。
        """
        codec = {"profile": "", "codec": "", "role": "", "state": ""}

        # ---- 路径 0：信号缓存（零 fork，最优）----
        #
        # ⚠️ 只有**真的拿到了编码器**才提前返回。
        #
        # 如果缓存里只有 `state` 而没有 `codec`（transport 对象刚建立、
        # AVDTP 还没协商完），提前返回会让 `codec` 变成空字符串 ——
        # 那正是本次要修的 bug 的表现。这种情况应该**继续走 CLI 兜底**，
        # 让 `pactl` 的 profile 名至少给出收发方向。
        if self.signal_cache is not None:
            try:
                macs = self.signal_cache.connected_macs()
                if macs:
                    t = self.signal_cache.transport_for(macs[0])
                    # 必须有 codec 才用缓存，否则落到下面去 fork
                    if t and t.get("codec") is not None and transport is not None:
                        info = transport.summarize(
                            codec_id=t.get("codec"),
                            state=t.get("state", ""),
                            volume=t.get("volume"),
                        )
                        if info and info.get("codec"):
                            codec.update({
                            # ⚠️ v3.9.8 真机缺陷：`role` 写死为 "receive"
                            #
                            # 真机实测：transport 存在、编码器协商成功（AAC），
                            # 但 profile 是 `audio-gateway`（方向是 Source）。
                            # 这时写死报 "receive" 会让用户以为
                            # 「编码器都协商好了，应该有声音」。
                            #
                            # role 必须从实际 profile 推断，推不出就留空。
                                "codec": info.get("codec", ""),
                                "codec_id": info.get("codec_id"),
                                "state": info.get("state", ""),
                                "active": info.get("active", False),
                                "volume_pct": info.get("volume_pct"),
                            "role": self._role_from_profile(
                                (codec.get("profile") or "")
                                or self._cached_profile_hint()),
                            "source": "signal",
                        })
                        return codec
            except Exception as e:  # noqa: BLE001
                self._log("Failed to read the codec from the signal cache: %s" % e)


        # ---- 路径 1：MediaTransport1（权威）----
        if transport is not None:
            try:
                t = await self._read_transport()
                if t:
                    codec.update({
                        "codec": t.get("codec", ""),
                        "codec_id": t.get("codec_id"),
                        "state": t.get("state", ""),
                        "active": t.get("active", False),
                        "volume_pct": t.get("volume_pct"),
                    })
                    # role 从 profile 名推断，transport 本身不区分收发
                    # role 从 profile 名推断，transport 本身不区分收发。
                    # ⚠️ v3.9.8：不能写死 "receive"，否则 profile 是 Source 时会误报。
                    if t.get("active") or t.get("codec"):
                        codec["role"] = self._role_from_profile(
                            (codec.get("profile") or "") or self._cached_profile_hint())
            except Exception as e:  # noqa: BLE001
                self._log("Failed to read MediaTransport1: %s" % e)

        # ---- 路径 2：pactl profile（兜底 + 补 profile 名）----
        if self.foc is not None:
            try:
                prof = await self.foc.get_active_profile()
                if prof:
                    info = focus.summarize_profile(prof)
                    codec["profile"] = prof
                    # 记下 profile 名，供信号缓存路径推断 role（v3.9.8）
                    self._profile_hint = prof
                    # transport 没给出编码器时才用 profile 名兜底
                    if not codec.get("codec"):
                        codec["codec"] = info.get("codec", "")
                    if not codec.get("role"):
                        codec["role"] = info.get("role", "")
            except Exception as e:  # noqa: BLE001
                self._log("Failed to read the codec: %s" % e)
        return codec

    def _custom_eq_curve(self):
        """读自定义 EQ 曲线的数据点，给前端的迷你曲线用（v3.9.0）。

        `custom` 预设的 filters 只存在于写好的配置文件里 —— AutoEQ 导入时
        的解析结果没有持久化到 settings。所以这里把配置读回来反向解析。

        只在 `eq_preset == "custom"` 时才调用（读文件比查表贵）。
        读不到就返回空列表，前端画一条直线，不会崩。
        """
        if eq is None:
            return []
        try:
            return eq.read_conf_curve()
        except Exception as e:  # noqa: BLE001
            self._log("Failed to read the custom EQ curve: %s" % e)
            return []

    async def _read_transport(self):
        """读第一个 MediaTransport1 对象的属性，返回 transport.summarize() 结果。

        找不到 transport 对象时返回 None（没连设备 / 还没协商出流）。
        """
        if transport is None or bt is None:
            return None
        try:
            rc, out = await bt.run_cmd(["busctl", "--system", "tree", "org.bluez"], timeout=6.0)
        except Exception:  # noqa: BLE001
            return None
        if rc != 0:
            return None
        paths = transport.parse_transport_paths(out)
        if not paths:
            return None
        path = paths[0]
        codec_id = state = volume = None
        # 三个属性各读一次。busctl 能一次读多个属性，但返回的签名不同、
        # 没法合并解析，所以分开读；三个短命令加起来仍远低于一次 pw-dump。
        for prop in ("Codec", "State", "Volume"):
            try:
                rc2, val = await bt.run_cmd(
                    ["busctl", "--system", "get-property", "org.bluez", path,
                     "org.bluez.MediaTransport1", prop], timeout=5.0)
            except Exception:  # noqa: BLE001
                continue
            if rc2 != 0:
                continue
            if prop == "Codec":
                codec_id = transport.parse_int(val, None)
            elif prop == "State":
                _, state = transport.parse_props(val)
            elif prop == "Volume":
                volume = transport.parse_int(val, None)
        return transport.summarize(codec_id=codec_id, state=state or "", volume=volume)







    # ------------------------------------------------------------------
    # RPC：扫描与配对（插件内完成，不用跳系统设置）
    # ------------------------------------------------------------------
    # ---- 流式扫描（非阻塞，边扫边出）----------------------------------









    # ------------------------------------------------------------------
    # A2DP 协商
    # ------------------------------------------------------------------





    # ------------------------------------------------------------------
    # RPC：音量增益
    # ------------------------------------------------------------------

    def _peer_kind(self, node_name):
        """从推流节点名猜对端类型。

        `wpctl status` 里蓝牙输入节点的名字是**对端设备名**
        （例如 `Pixel 8`、`DESKTOP-ABC123`），所以可以直接按关键词判断。
        """
        return bt.classify_peer("", "", node_name)


    # ------------------------------------------------------------------
    # RPC：卡顿诊断与一键抗卡顿
    # ------------------------------------------------------------------


    # ------------------------------------------------------------------
    # RPC：音质优化
    # ------------------------------------------------------------------



    async def _apply_auto_gain(self, source_id, current_volume):
        """自动增益：仅在「刚发现外部音源」时补一次，之后完全交给用户。

        ⚠️ 为什么改成这样（真机反馈「音量调节没同步」的根因）
        --------------------------------------------------
        早期版本每轮轮询都检查，只要音量 < 75% 就拉到 100%。后果：
        用户把音量调到 50%，**90 秒保护期一过就被自动增益改回 100%**。
        用户感受就是「调了没用、自己会跳」。

        现在的策略：
        1. **默认关闭**（`auto_gain` 默认 False）
        2. 即使开启，也**每个音源会话只补一次**（`_auto_gain_done` 标记），
           之后绝不重复干预
        3. 用户手动调过音量后，本次会话内永久不再自动干预

        ⚠️ 「会话」的边界（v3.3.0 修）
        ----------------------------
        注释里一直写「每个音源会话」，但 `_auto_gain_done` 和
        `_last_manual_volume` **从来没有被重置过** —— 实际语义是
        「整个插件生命周期只补一次」。后果：

        - 手机 A 补过一次后，换手机 B 连上来就不补了
        - 用户手动调过一次音量，之后**换设备、重启播放**都永久不再自动增益

        现在用 `_gain_session`（当前音源节点 id）标记会话：节点变了就
        重置两个标记，语义才和注释一致。
        """
        # ⚠️⚠️ v3.9.5 真机缺陷：自动增益每 2 秒无限重试
        # ------------------------------------------------------------------
        # 用户报：「现在会偶尔出现音量突然加大又变回原样」。
        #
        # 真机日志（决定性证据）：
        #
        #     Auto-gain failed: set node 93 volume failed: Node 93 does not support volume
        #     ...连续 154 条，每 2 秒一次
        #
        #     External source volume jumped: 1.00 -> 0.00
        #     External source volume jumped: 0.00 -> 1.00
        #     ...来回跳
        #
        # ## 三个独立缺陷叠加
        #
        # 1. **失败时不标记「已尝试」**（核心）
        #
        #    只有成功路径置 `_auto_gain_done = True`。
        #    异常路径只 `_log()`，标记不变 ——
        #    于是下一次 `status()`（每 2 秒）又试一次，永远停不下来。
        #    「每会话只补一次」的保护在**失败时完全不生效**。
        #
        # 2. **会话标识用了易变的节点 id**
        #
        #    `source_id` 是 PipeWire 节点 id。A2DP 流重建时（每次
        #    切音质 / 重连）id 会变，于是 `_gain_session` 变化 →
        #    重置标记 → 又补一次。用户看到就是「偶尔又变大」。
        #
        # 3. **拉满到 100% 本身就是强干预**
        #
        #    用户把音量调到 33%，插件觉得「太轻」拉到 100%，
        #    然后用户又调回 33% —— 来回一次就是「突然变大又变回原样」。
        #
        # ## 修正
        #
        # 1. 无论成功还是失败，**都标记「已尝试」** —— 一个会话内只尝试一次
        # 2. 会话标识改用**设备 MAC**（稳定），不用易变的节点 id
        # 3. 失败后本次会话不再重试，避免日志刷屏与反复干预
        # """
        if not self.settings.get("auto_gain", False):
            return

        # ⚠️ 会话标识用 MAC（稳定），而不是节点 id（A2DP 重建时会变）
        session_key = None
        try:
            if self.signal_cache is not None:
                macs = self.signal_cache.connected_macs()
                session_key = macs[0] if macs else None
        except Exception:  # noqa: BLE001
            session_key = None
        if session_key is None:
            session_key = "node:%s" % source_id

        # 音源会话切换（换设备）-> 重置会话内的一次性标记
        if session_key != self._gain_session:
            self._gain_session = session_key
            self._auto_gain_done = False
            self._last_manual_volume = 0.0

        # 用户手动调过 -> 本次会话内永不再干预
        if self._last_manual_volume > 0:
            return

        # 本次会话已经尝试过（无论成功还是失败）-> 不再重复
        if self._auto_gain_done:
            return

        # 只处理「外部源偏轻」这一种情况，不动总音量
        if source_id is None or current_volume is None:
            return
        if current_volume >= bt.LOW_VOLUME_THRESHOLD:
            self._auto_gain_done = True
            return

        # ⚠️ 关键修正：**先置标记再执行**。
        # 失败也不重试 —— 不能让一个做不到的操作每 2 秒重试一次。
        self._auto_gain_done = True
        try:
            await self.wp.set_volume_of(source_id, 1.0)
            self._log("Auto-gain (one-shot): external source %.0f%% -> 100%%" % (current_volume * 100))
        except Exception as e:  # noqa: BLE001
            # 不重试：节点不支持音量是设备属性，重试不会变好
            self._log("Auto-gain skipped (will not retry this session): %s" % e)

    # ------------------------------------------------------------------
    # RPC：音频焦点
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # RPC：静音守卫 / 音量归一化
    # ------------------------------------------------------------------



    # ------------------------------------------------------------------
    # RPC：均衡器
    # ------------------------------------------------------------------



    async def _seed_signal_cache(self):
        """启动时把「已连接设备」灌进信号缓存（v3.9.0）。

        ⚠️⚠️ 为什么必须有这一步
        ----------------------
        D-Bus 信号是**事件**，不是**状态**。订阅只能收到订阅之后发生的
        变化 —— 而插件启动时，手机往往早就连好了，`Connected: true`
        那条信号在几小时前就发过了。

        真机实测（2026-12-09，手机已连、transport 有数据）：

            cache.stats() = {"alive": true, "events": 12,
                             "devices": 0, "transports": 1}
            cache.connected_macs() = []

        `_read_codec()` 的零 fork 快路径第一行就是 `if macs:`，于是
        永远进不去，每次都退化到 CLI。**功能看起来完全正常**（CLI 也能
        拿到编码器），只是性能收益一点没兑现 —— 这是最容易被忽略的
        失败模式：没有报错，只是优化没生效。

        ## 播种两样：MAC + transport 属性（不播音量）

        一开始只播了 MAC，真机验证发现**不够**：

            events=4, transports=1, 但 _read_codec() source=None

        因为信号只带**变化的那一个属性**。改音量后缓存里只有
        `{"volume": 70}`，没有 `codec` —— 零 fork 快路径要求
        `codec is not None`，于是又退回 CLI。

        所以播三样中的两样：

        | 播什么 | 怎么来 | 为什么 |
        |---|---|---|
        | MAC 列表 | 1 次 `bluetoothctl devices Connected` | 信号不会重发「已连接」 |
        | codec / state | 1 次 `_read_transport()` | 信号只带变化的那个属性 |
        | ~~volume~~ | **不播** | 音量用户最常变，信号必定带来；播了反而容易陈旧 |

        启动成本：**2 次 fork**（原本每条读取路径都要 fork 好几次）。

        ## 失败不影响功能

        拿不到就返回，缓存留空，各路径照常走 CLI 兜底。
        """
        if self.signal_cache is None or self.bz is None or bt is None:
            return
        try:
            rc, out = await asyncio.wait_for(
                bt.run_cmd(["bluetoothctl", "devices", "Connected"], timeout=8.0),
                timeout=10.0)
        except Exception as e:  # noqa: BLE001
            self._log("Failed to seed the signal cache: %s" % e)
            return
        if rc != 0 or not out:
            self._log("Signal cache seeding skipped (no connected devices)")
            return

        seeded = []
        for line in out.splitlines():
            # 形如：Device 14:F6:D8:33:D4:42 LIBERTYLIN
            parts = line.strip().split(None, 2)
            if len(parts) < 2 or parts[0] != "Device":
                continue
            mac = parts[1].strip().upper()
            name = parts[2].strip() if len(parts) > 2 else ""
            if not mac:
                continue
            self.signal_cache.seed_device(mac, connected=True, name=name)
            seeded.append(mac)

        if seeded:
            self._log("Seeded the signal cache with %d connected device(s): %s"
                      % (len(seeded), ", ".join(seeded)))
        else:
            self._log("Signal cache seeding found no usable device lines")
            return

        # ⚠️ v3.9.0 真机缺陷：只播 MAC 不够，还要播 transport 属性。
        #
        # 信号只带**变化的那一个属性**。真机实测：改音量后缓存里只有
        #
        #     {"/org/bluez/.../sep55/fd0": {"volume": 70}}
        #
        # 没有 `codec`。而 `_read_codec()` 的零 fork 快路径要求
        # `codec is not None`，于是又退回 CLI —— 信号白收了。
        #
        # 所以播种时顺手把 transport 的当前属性也读一次（这正是
        # `_read_transport()` 已有的能力，不需要新代码）。
        try:
            t = await self._read_transport()
        except Exception as e:  # noqa: BLE001
            self._log("Failed to seed transport attributes: %s" % e)
            return
        if not t:
            self._log("Transport attributes not available yet (no AVDTP stream)")
            return
        for mac in seeded:
            self.signal_cache.seed_transport(
                mac,
                codec=t.get("codec_id"),
                state=t.get("state", ""),
                volume=None,   # 音量由信号维护，播种反而容易陈旧
            )
        self._log("Seeded transport attributes: codec=%s state=%s"
                  % (t.get("codec"), t.get("state")))

    def _invalidate_signal_cache(self, reason=""):
        """清空信号缓存（v3.9.0）。

        ## 为什么需要它

        `btcache` 是**增量**更新的：它只知道「收到过什么信号」。
        但下面这些操作会让 BlueZ 侧状态**整体重建**，而我们收不到
        「全部重置」的信号：

        - `restart_agent`：配对 agent 重启，设备可能重新连接
        - `fix_a2dp` / `repair_device`：强制断开重连
        - `disconnect_all`：全部断开
        - BlueZ 服务重启（`systemctl restart bluetooth`）
        - 睡眠唤醒：设备可能已经掉线

        如果不清缓存，`connected_macs()` 会返回**已经不存在的设备**，
        于是 `_read_codec` 去查一个不存在的 transport，拿到空值 ——
        表现为「明明断了，界面还显示连着」。

        ## 为什么不直接重建 watcher

        重建 watcher 要断线重连（约 10ms + 重新 AddMatch）。
        而清缓存是 O(1) 的，下一个信号到达时会自动重新填充。
        所以只在**确实需要**时重建（如订阅线程已经死了）。

        清空后 `available()` 变 False，各读取路径会自动退回 CLI 兜底 ——
        这正是我们要的行为：状态不确定时用权威来源，而不是用脏缓存。
        """
        if self.signal_cache is None:
            return
        try:
            self.signal_cache.clear()
            if reason:
                self._log("Signal cache invalidated (%s)" % reason)
        except Exception as e:  # noqa: BLE001
            self._log("Failed to invalidate the signal cache: %s" % e)

    async def _restart_pipewire(self):
        """重启用户级 PipeWire 让配置生效。

        为什么不能直接 `systemctl --user restart pipewire`？
        --------------------------------------------------
        Decky 的后端进程虽然以 deck 用户运行，但**没有继承 `XDG_RUNTIME_DIR`**，
        所以 `systemctl --user` 连不上会话总线，报
        "Failed to connect to bus: No medium found"。

        正确做法是把 `XDG_RUNTIME_DIR` / `DBUS_SESSION_BUS_ADDRESS` 显式传给子进程。
        """
        env = bt._user_session_env()
        env_args = ["%s=%s" % (k, v) for k, v in env.items()]

        # 方案 1：带环境变量重启（最可靠）
        for unit in ("pipewire", "pipewire.service"):
            rc, out = await bt.run_cmd(
                ["env"] + env_args + ["systemctl", "--user", "restart", unit], timeout=20.0
            )
            if rc == 0:
                self._log("PipeWire restarted (%s, with XDG_RUNTIME_DIR)" % unit)
                return True
            tail = (out or "").strip().splitlines()
            self._log("Failed to restart %s: %s" % (unit, tail[-1] if tail else "?"))

        # 方案 2：sudo -n 兜底（配了免密 sudo 才行，失败就跳过）
        for unit in ("pipewire", "pipewire.service"):
            try:
                rc, out = await bt.run_cmd(
                    ["sudo", "-n", "systemctl", "restart", unit], timeout=20.0
                )
                if rc == 0:
                    self._log("PipeWire restarted via sudo (%s)" % unit)
                    return True
            except bt.BtError:
                break

        uid = env.get("XDG_RUNTIME_DIR", "/run/user/1000").split("/")[-1]
        raise bt.BtError(
            "Failed to restart PipeWire (usually because the Decky backend is missing session environment variables).\n"
            "Run this once manually:\n"
            "  XDG_RUNTIME_DIR=/run/user/%s systemctl --user restart pipewire\n"
            "Or just reboot the Deck." % uid
        )

    # ------------------------------------------------------------------
    # RPC：延迟档位 / 多输出同步
    # ------------------------------------------------------------------




    # ------------------------------------------------------------------
    # RPC：音频调优（用户级 WirePlumber 配置，不需要 root）
    # ------------------------------------------------------------------


    # ------------------------------------------------------------------
    # RPC：诊断
    # ------------------------------------------------------------------

    def _run_checks(self, d):
        """生成一组可读的自检项。

        ⚠️ 只返回 **i18n key**，不返回中文文案 —— 文案由前端按当前语言翻译。
        早期版本在这里直接写中文，导致切到英文后诊断页还是中文
        （真机反馈过这个问题）。
        """
        checks = []

        def add(key, ok, detail=""):
            checks.append({"key": key, "ok": bool(ok), "detail": detail})

        tools = d.get("tools") or {}
        add("chk.bluetoothctl", tools.get("bluetoothctl"), "bluez-utils")
        add("chk.busctl", tools.get("busctl"), "systemd")
        add("chk.wpctl", tools.get("wpctl"), "wireplumber")

        raw = d.get("adapter_raw") or ""
        add("chk.adapter", "Controller" in raw, "bluetoothctl show")
        add("chk.a2dpSink", bt.A2DP_SINK_UUID in raw.lower(), "UUID 0000110b")
        add("chk.powered", "Powered: yes" in raw)
        add("chk.agent", d.get("agent"), "NoInputNoOutput")
        add("chk.discoverable", "Discoverable: yes" in raw, "BlueZ 180s")

        wp = d.get("wp_status") or ""
        add("chk.pipewireSink", "Sinks:" in wp, "wpctl status")

        vers = d.get("versions") or {}
        add("chk.pwVersion", bool(vers.get("pipewire")), vers.get("pipewire", ""))
        add("chk.wpVersion", bool(vers.get("wireplumber")), vers.get("wireplumber", ""))

        mods = d.get("modules") or {}
        bad = [k for k, v in mods.items() if not v]
        add("chk.modules", not bad,
            ("missing: " + ", ".join(bad)) if bad else "%d/%d" % (len(mods), len(mods)))

        # 息屏当音箱能不能不断连，取决于有没有 systemd-inhibit
        add("chk.inhibit", (d.get("tools") or {}).get("systemd-inhibit"), "systemd-inhibit")

        return checks


