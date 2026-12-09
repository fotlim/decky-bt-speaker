"""息屏会话：把「息屏 + 抑制休眠 + 链路看护 + 兜底恢复」打包成一个对象。

为什么需要这个模块？
------------------
重构前，这套逻辑散在 `main.py` 里，跨了 200 多行、7 个方法：

    dim_screen / undim_screen / _start_dim_guard / _keep_link_alive
    get_screen / get_screen_diag / get_inhibit

它们之间共享 3 个状态（`dimmer` / `inhibitor` / `_dim_task`），
且**有严格的顺序要求**（先拿抑制锁再关屏；恢复时先放锁再开背光）。
散着写时，这些约束只存在于注释里，很容易在后续改动中被破坏。

收进一个类之后：
- 状态集中，不可能出现「忘了释放抑制锁」这类泄漏
- 顺序约束写在方法里，只有一条路径
- `main.py` 里的 RPC 退化成一行委托

⚠️ 关键不变量（任何改动都不能破坏）
--------------------------------
1. `enter()` 先拿抑制锁，**再**关屏
2. `exit()` 先恢复背光，**再**放抑制锁
3. 无论走哪条退出路径（用户唤醒 / 超时 / 插件卸载），两者都必须被清理
4. 拿不到抑制锁**不算失败** —— 只是如实汇报，息屏本身照做
"""

import asyncio
import time

from btutil import normalize_mac


class DimSession:
    """息屏会话：持有背光、抑制锁、兜底定时器与链路看护。"""

    # 息屏期间**无音频流**超过这么多秒，就提前释放抑制锁（v3.9.0）。
    #
    # 为什么是 90 秒：
    #   - 太短（如 30 秒）会在「暂停一下」时误放锁，系统可能立刻休眠，
    #     用户回来点播放时发现设备已经睡了
    #   - 太长（如 5 分钟）就和 `screen.IDLE_RESTORE_SECONDS` 重合了 ——
    #     那个值会直接恢复屏幕，提前放锁就失去意义
    #   - 90 秒足够覆盖「切歌、回消息、找下一首」这类短暂停顿
    #
    # ⚠️ 放锁**不亮屏**：用户可能只是暂停，屏幕应该保持关着。
    #    放锁只是不再阻止系统按 SteamOS 自己的策略休眠。
    INHIBIT_IDLE_RELEASE = 90.0

    def __init__(self, dimmer, inhibitor, bz, settings, log=None,
                 screen_mod=None, inhibit_mod=None, a2dp_mod=None):
        """
        参数
        ----
        dimmer       : screen.Dimmer 实例（背光控制）
        inhibitor    : inhibit.Inhibitor 实例（休眠抑制锁）
        bz           : bt.BlueZ 实例（链路看护要用它查连接状态）
        settings     : 插件的 settings dict（读 last_device、写回来）
        log          : 日志函数
        screen_mod   : screen 模块（取 MAX_DIM_SECONDS / IDLE_RESTORE_SECONDS）
        inhibit_mod  : inhibit 模块（取 list_inhibitors）
        a2dp_mod     : a2dp 模块（判断音频是否还在流，v3.4.1 起用于超时判据）
        """
        self._dimmer = dimmer
        self._inhibitor = inhibitor
        self._bz = bz
        self._settings = settings
        self._log = log or (lambda *_: None)
        self._screen = screen_mod
        self._inhibit = inhibit_mod
        self._a2dp = a2dp_mod
        self._guard_task = None
        self._save = None  # 由上层注入的持久化回调

    def set_save(self, fn):
        """注入设置持久化回调（避免这个模块直接依赖 Plugin）。"""
        self._save = fn

    # -- 查询 -----------------------------------------------------------
    @property
    def dimmed(self):
        return bool(self._dimmer and self._dimmer.dimmed)

    def status(self):
        """给 `status()` RPC 用的轻量状态。"""
        if self._dimmer is None:
            return None
        return {
            "available": (self._screen.available() if self._screen else False),
            "dimmed": self.dimmed,
            "elapsed": round(self._dimmer.elapsed(), 1),
            "max_seconds": (self._screen.MAX_DIM_SECONDS if self._screen else 0),
            "inhibit_held": bool(self._inhibitor and self._inhibitor.alive()),
            "inhibit_available": bool(self._inhibitor and self._inhibitor.available()),
            # v3.4.0：真关屏状态与机制
            "panel_off": bool(getattr(self._dimmer, "_panel_off", False)),
            "inhibit_mechanism": (getattr(self._inhibitor, "mechanism", "")
                                  if self._inhibitor is not None else ""),
            # v3.4.1：超时判据改成「多久没音频」，而不是「息屏多久」
            "idle_restore_seconds": (self._screen.IDLE_RESTORE_SECONDS
                                     if self._screen else 0),
            "idle_elapsed": round(
                getattr(self._dimmer, "idle_elapsed", lambda: 0.0)(), 1),
        }

    def screen_status(self):
        """给 `get_screen` RPC 用的完整状态。"""
        if self._dimmer is None:
            return {"available": False, "dimmed": False, "error": "the screen module is not loaded"}
        st = self._dimmer.status()
        st["elapsed"] = round(self._dimmer.elapsed(), 1)
        st["max_seconds"] = (self._screen.MAX_DIM_SECONDS if self._screen else 0)
        # v3.4.1：前端不再用 max_seconds 做定时器（那会在有音频时误点亮），
        # 只把它当「绝对上限」展示。真正的判据在后端。
        st["idle_restore_seconds"] = (self._screen.IDLE_RESTORE_SECONDS
                                      if self._screen else 0)
        st["idle_elapsed"] = round(
            getattr(self._dimmer, "idle_elapsed", lambda: 0.0)(), 1)
        return st

    def diagnose(self):
        """给 `get_screen_diag` 用：每个环节的真实结果。"""
        if self._screen is None:
            return None
        d = self._screen.diagnose()
        if self._dimmer is not None:
            d["dimmed"] = self._dimmer.dimmed
            d["saved"] = self._dimmer._saved
        return d

    async def inhibit_status(self):
        """给 `get_inhibit` 用：抑制锁状态 + 系统里所有锁。"""
        if self._inhibit is None:
            return None
        st = self._inhibitor.status() if self._inhibitor is not None else {}
        st["system"] = await self._inhibit.list_inhibitors()
        return st

    def inhibit_dict(self):
        """同步版：只取抑制锁自身状态（给 `diagnose()` 用，不查系统锁列表）。

        为什么要单独一个方法？
        --------------------
        `diagnose()` 是同步拼装 dict 的，不能 await；而 `inhibit_status()`
        要 await `list_inhibitors()`。早期为了省事直接在 main.py 里写
        `self.dim.session._inhibitor.status()` —— 既穿透了封装，又把
        实现细节（`_inhibitor` 这个私有属性）暴露给了外部。现在收进
        方法里，外部不需要知道内部怎么存的。
        """
        if self._inhibitor is None:
            return {}
        return self._inhibitor.status()

    # -- 进入息屏 -------------------------------------------------------
    async def enter(self):
        """息屏：先抑制自动休眠，再关屏。

        返回 dimmer 的结果 dict，额外带一个 `inhibit` 字段。

        顺序不能反：如果先关屏再拿抑制锁，中间那一小段时间里系统仍可能
        因为空闲而休眠；而且拿锁失败时我们也希望**照样关屏**，
        所以先拿锁、失败也继续。
        """
        if self._dimmer is None:
            return {"ok": False, "reason": "the screen module is not loaded"}

        # 1. 先抑制自动休眠（失败不阻断息屏，只在结果里如实报告）
        inh = {"ok": False, "what": "", "error": "the inhibit module is not loaded"}
        if self._inhibitor is not None:
            try:
                inh = await self._inhibitor.hold()
            except Exception as e:  # noqa: BLE001
                inh = {"ok": False, "what": "", "error": str(e)}
                self._log("Failed to acquire the sleep inhibitor: %s" % e)

        # 2. 再关屏
        r = await self._dimmer.dim()
        if r.get("ok"):
            self._start_guard()
        r["inhibit"] = inh
        return r

    # -- 退出息屏 -------------------------------------------------------
    async def exit(self, reason=""):
        """恢复显示并释放抑制锁。

        顺序：先开背光，再放锁 —— 反过来的话，放锁瞬间系统可能立刻睡下去，
        用户看到的就是「刚亮一下又黑了」。
        """
        if self._dimmer is not None and self._dimmer.dimmed:
            try:
                await self._dimmer.restore(reason)
            except Exception as e:  # noqa: BLE001
                self._log("Failed to restore the backlight: %s" % e)
        if self._inhibitor is not None:
            try:
                await self._inhibitor.release(reason)
            except Exception as e:  # noqa: BLE001
                self._log("Failed to release the sleep inhibitor lock: %s" % e)
        self._stop_guard()
        return {"ok": True, "dimmed": False}

    # -- 兜底定时器 -----------------------------------------------------
    def _stop_guard(self):
        if self._guard_task is not None:
            try:
                self._guard_task.cancel()
            except Exception:  # noqa: BLE001
                pass
            self._guard_task = None

    def _start_guard(self):
        """启动兜底定时器：到点自动恢复 + 看护蓝牙链路 + 观测音频。

        三件事解决三个不同问题：
        1. **观测音频**（v3.4.1）—— 每轮记录「现在还在放歌吗」。
           这是「该不该自动恢复」的判据：还在放就一直息屏，
           停了 5 分钟才恢复。旧版只看「息屏了多久」，5 分钟无条件点亮，
           正是真机反馈「点息屏后 5~10 分钟自己又亮了」的原因。
        2. **超时恢复** —— 没有音频太久 / 到达绝对上限时恢复，
           保证用户不会被困在黑屏。
        3. **看护蓝牙链路** —— 抑制失败时至少还有自动重连兜着。
        """
        self._stop_guard()
        if self._screen is None or self._dimmer is None:
            return

        async def _guard():
            wanted = await self._snapshot_connected()
            tick = 0
            inhibit_released = False
            try:
                while self._dimmer is not None and self._dimmer.dimmed:
                    await asyncio.sleep(5)
                    tick += 1

                    # 1. 观测音频状态（决定超时判据）
                    playing = await self._audio_playing()
                    if self._dimmer is None:
                        break
                    note = getattr(self._dimmer, "note_audio", None)
                    if note is not None:
                        note(playing)

                    # 2. 无音频流时**提前释放抑制锁**（v3.9.0）
                    #
                    # 为什么要单独做这一步：
                    # --------------------
                    # `timed_out()` 会在无音频 5 分钟后**恢复屏幕**（调 exit），
                    # 那当然也会放锁。但在这 5 分钟里，抑制锁一直持有着，
                    # 系统无法休眠 —— 而用户很可能已经放下手机走开了。
                    #
                    # 更糟的情况：用户息屏当音箱，手机停止推流后**忘了关**，
                    # 插件会一直保持「不休眠」。Deck 装包里、电池慢慢耗光。
                    #
                    # 所以：**无流满 90 秒就放锁**（但不亮屏 —— 用户可能只是
                    # 暂停了一下，屏幕还应该保持关着）。放锁后系统可以按
                    # SteamOS 自己的策略休眠，我们不再挡路。
                    #
                    # 一旦有音频恢复，重新拿锁（下一轮会走 else 分支）。
                    if not inhibit_released and not playing:
                        idle = 0.0
                        if hasattr(self._dimmer, "idle_elapsed"):
                            idle = self._dimmer.idle_elapsed()
                        if idle >= self.INHIBIT_IDLE_RELEASE:
                            if self._inhibitor is not None and self._inhibitor.alive():
                                self._log(
                                    "No audio for %.0fs while the screen is off; "
                                    "releasing the sleep inhibitor so the device can sleep"
                                    % idle)
                                try:
                                    await self._inhibitor.release("no audio while dimmed")
                                except Exception as e:  # noqa: BLE001
                                    self._log("Failed to release the inhibitor early: %s" % e)
                                inhibit_released = True
                    elif inhibit_released and playing:
                        # 音频回来了：重新拿锁，否则系统会在放歌时休眠
                        if self._inhibitor is not None and not self._inhibitor.alive():
                            self._log("Audio resumed while dimmed; re-acquiring the sleep inhibitor")
                            try:
                                await self._inhibitor.hold()
                            except Exception as e:  # noqa: BLE001
                                self._log("Failed to re-acquire the inhibitor: %s" % e)
                            inhibit_released = False

                    # 3. 超时兜底：没有音频太久，或到达绝对上限
                    if self._dimmer.timed_out():
                        reason = self._dimmer.timeout_reason()
                        self._log("Screen-off ended (%s); restoring automatically"
                                  % (reason or "safety net"))
                        await self.exit("safety net: %s" % (reason or "timeout"))
                        break

                    # 4. 链路看护：每 15 秒（3 个 tick）查一次，
                    #    比每 5 秒都查省得多（每次要 fork bluetoothctl）
                    if wanted and tick % 3 == 0:
                        await self._keep_link_alive(wanted)
            except asyncio.CancelledError:
                pass
            except Exception as e:  # noqa: BLE001
                self._log("Screen-off safety timer error: %s" % e)

        self._guard_task = asyncio.create_task(_guard())

    async def _audio_playing(self):
        """当前有没有音频在流（判断该不该继续保持息屏）。

        用 `a2dp.has_input_node()` 这个**已有**的强判据（`bluez_input.<MAC>`
        节点真的存在），而不是新写一套检测：
          - 它已经处理好「暂停后 PipeWire 会回收空闲节点」这个已知行为
          - 它走 `silence` 的共享缓存，不会每次多 fork 一个 pw-dump

        探测失败时**返回 True**（保守）：宁可继续息屏，也不要因为一次
        探测异常就把屏幕点亮 —— 那正是这个 bug 的表现。
        """
        if self._a2dp is None:
            return True
        try:
            return bool(await self._a2dp.has_input_node())
        except Exception:  # noqa: BLE001
            return True

    async def _snapshot_connected(self):
        """记住息屏时连着的设备，用于断了之后重连。"""
        wanted = []
        if self._bz is None:
            return wanted
        try:
            for d in await self._bz.list_devices("Connected"):
                wanted.append(d["mac"])
        except Exception:  # noqa: BLE001
            pass
        if not wanted:
            last = (self._settings.get("last_device") or "").strip()
            if last:
                wanted.append(last)
        return wanted

    async def _keep_link_alive(self, wanted):
        """息屏期间发现连接掉了就自动重连。

        ⚠️ 只在「确实断了」时才动作，不主动重连正常连接的设备 ——
        对已连接的设备反复发 connect 会让对端闪断，反而更糟。
        """
        if self._bz is None:
            return
        for mac in list(wanted):
            try:
                info = await self._bz.info(normalize_mac(mac) or mac)
            except Exception:  # noqa: BLE001
                continue
            if info.get("connected"):
                continue
            self._log("Detected %s disconnected while the screen was off; reconnecting" % (info.get("name") or mac))
            try:
                await self._bz.device_action(mac, "connect")
                self._log("Reconnected %s while the screen was off" % (info.get("name") or mac))
            except Exception as e:  # noqa: BLE001
                self._log("Failed to reconnect %s while the screen was off: %s" % (mac, e))

    # -- 生命周期 -------------------------------------------------------
    async def shutdown(self):
        """插件卸载时调用：恢复背光 + 放锁 + 停定时器。"""
        await self.exit("Plugin unloading")
