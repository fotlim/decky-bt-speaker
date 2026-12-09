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
import functools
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
}

_ERR = "__bt_error__"
# 可读错误的 i18n key（前端 t() 取文案）与短标识（日志/判断用）。
# 只在能识别错误类型时才出现，认不出就不带这两个字段。
_ERR_KEY = "__bt_error_key__"
_ERR_CODE = "__bt_error_code__"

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


def _safe(fn):
    """RPC 兜底：把真实错误文本回传给前端（否则只有笼统的 Python Exception）。

    ⚠️ v3.8.4：现在额外回传 `_ERR_KEY`（i18n key）和 `_ERR_CODE`（短标识）。

    为什么需要：真机上用户看到的是

        操作失败
        connect failed: Failed to connect: org.bluez.Error.Failed br-connection-unknown

    这句话既没说发生了什么，也没说该做什么。而每种 BlueZ 错误码其实都
    对应一个明确动作（忘记设备重配、等一下再试、换编码器预设……）。

    分工：**后端只认码、给 key，文案全在前端 i18n 表**。
    这样中文不会写进 Python，也不会和 i18n 表脱钩。
    """

    @functools.wraps(fn)
    async def wrapper(self, *args, **kwargs):
        if bt is None:
            return {_ERR: "Backend initialization failed: \n%s" % (_BT_IMPORT_ERR or "the bt module is not loaded")}
        try:
            return await fn(self, *args, **kwargs)
        except bt.BtError as e:
            self._log("RPC %s failed: %s" % (getattr(fn, "__name__", "?"), e))
            return _err_payload(str(e))
        except Exception as e:  # noqa: BLE001
            tb = traceback.format_exc()
            self._log("RPC %s raised: \n%s" % (getattr(fn, "__name__", "?"), tb))
            return _err_payload("%s: %s" % (type(e).__name__, e))

    return wrapper


def _err_payload(text):
    """把错误文本包成前端可用的 dict，附带可读的 i18n key。"""
    payload = {_ERR: text}
    if bterr is not None:
        try:
            code, key = bterr.hint_for(text)
            if key:
                payload[_ERR_KEY] = key
                payload[_ERR_CODE] = code
        except Exception:  # noqa: BLE001
            # 翻译失败绝不能影响错误本身的回传
            pass
    return payload


class Plugin:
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
        self.wpcfg = bt.WpConfig(self._log)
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
        # 3. 停配对 agent（快速路径）
        if self.bz is not None:
            try:
                await self.bz.stop_agent(quick=True)
            except Exception:
                pass
        # 注意：这里**不**做系统配置还原，也不断开已连接设备。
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
        """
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
            vol = await self.wp.get_volume()
            status_text = await self.wp.status_text()
            sink = bt.Wp.parse_default_sink(status_text)
            src = await self._find_bt_source(status_text)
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
        """
        codec = {"profile": "", "codec": "", "role": "", "state": ""}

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
                    if t.get("active") or t.get("codec"):
                        codec["role"] = "receive"
            except Exception as e:  # noqa: BLE001
                self._log("Failed to read MediaTransport1: %s" % e)

        # ---- 路径 2：pactl profile（兜底 + 补 profile 名）----
        if self.foc is not None:
            try:
                prof = await self.foc.get_active_profile()
                if prof:
                    info = focus.summarize_profile(prof)
                    codec["profile"] = prof
                    # transport 没给出编码器时才用 profile 名兜底
                    if not codec.get("codec"):
                        codec["codec"] = info.get("codec", "")
                    if not codec.get("role"):
                        codec["role"] = info.get("role", "")
            except Exception as e:  # noqa: BLE001
                self._log("Failed to read the codec: %s" % e)
        return codec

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
                a2dp_state = {
                    "ready": ready,
                    "profile": (card or {}).get("active", ""),
                    "available": (card or {}).get("available", []),
                    "reason": "" if ready else ("negotiating" if card else "no-card"),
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
            "tools": {
                "bluetoothctl": bt.which("bluetoothctl") is not None,
                "busctl": bt.which("busctl") is not None,
                "wpctl": bt.which("wpctl") is not None,
            },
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
    async def pair_device(self, mac):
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

    # ------------------------------------------------------------------
    # RPC：扫描与配对（插件内完成，不用跳系统设置）
    # ------------------------------------------------------------------
    # ---- 流式扫描（非阻塞，边扫边出）----------------------------------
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
        """一键配对：配对 + 信任 + 连接。"""
        if not bt.is_mac(mac):
            raise bt.BtError("Invalid device address: %s" % mac)
        await self.bz.pair_and_trust(mac)
        return {"ok": True, "agent": self.bz.agent_registered()}

    @_safe
    async def forget_device(self, mac):
        """彻底删除设备记录（含绑定密钥），用于解决配对码不正确。"""
        await self.bz.forget_device(mac)
        return {"ok": True}

    @_safe
    async def repair_device(self, mac):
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
        """断开所有已连接设备。"""
        r = await self.bz.disconnect_all()
        return {"ok": True, **r}

    # ------------------------------------------------------------------
    # A2DP 协商
    # ------------------------------------------------------------------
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

    # ------------------------------------------------------------------
    # RPC：音量增益
    # ------------------------------------------------------------------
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

    def _peer_kind(self, node_name):
        """从推流节点名猜对端类型。

        `wpctl status` 里蓝牙输入节点的名字是**对端设备名**
        （例如 `Pixel 8`、`DESKTOP-ABC123`），所以可以直接按关键词判断。
        """
        return bt.classify_peer("", "", node_name)

    @_safe
    async def set_auto_gain(self, enabled):
        """自动增益：音量低于阈值时自动拉高（每次 status 轮询时检查）。"""
        self.settings["auto_gain"] = bool(enabled)
        self._save_settings()
        return {"ok": True, "enabled": bool(enabled)}

    # ------------------------------------------------------------------
    # RPC：卡顿诊断与一键抗卡顿
    # ------------------------------------------------------------------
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

    # ------------------------------------------------------------------
    # RPC：音质优化
    # ------------------------------------------------------------------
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
        await self.wpcfg.restart()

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
        if not self.settings.get("auto_gain", False):
            return

        # 音源会话切换（换设备 / 重新推流）-> 重置会话内的一次性标记
        if source_id != self._gain_session:
            self._gain_session = source_id
            self._auto_gain_done = False
            self._last_manual_volume = 0.0

        # 用户手动调过 -> 本次会话内永不再干预
        if self._last_manual_volume > 0:
            return

        # 本次会话已经补过一次 -> 不再重复
        if self._auto_gain_done:
            return

        # 只处理「外部源偏轻」这一种情况，不动总音量
        if source_id is None or current_volume is None:
            return
        if current_volume >= bt.LOW_VOLUME_THRESHOLD:
            self._auto_gain_done = True
            return

        try:
            await self.wp.set_volume_of(source_id, 1.0)
            self._auto_gain_done = True
            self._log("Auto-gain (one-shot): external source %.0f%% -> 100%%" % (current_volume * 100))
        except Exception as e:  # noqa: BLE001
            self._log("Auto-gain failed: %s" % e)

    # ------------------------------------------------------------------
    # RPC：音频焦点
    # ------------------------------------------------------------------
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
    # ------------------------------------------------------------------
    # RPC：静音守卫 / 音量归一化
    # ------------------------------------------------------------------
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

    # ------------------------------------------------------------------
    # RPC：均衡器
    # ------------------------------------------------------------------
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
        if key not in DEFAULT_SETTINGS:
            raise bt.BtError("Unknown setting: %s" % key)

        default = DEFAULT_SETTINGS[key]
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

    # ------------------------------------------------------------------
    # RPC：音频调优（用户级 WirePlumber 配置，不需要 root）
    # ------------------------------------------------------------------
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

    # ------------------------------------------------------------------
    # RPC：诊断
    # ------------------------------------------------------------------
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
