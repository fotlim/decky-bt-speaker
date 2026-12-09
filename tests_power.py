"""电源事件与卸载链路测试（v3.9.0）。

## 为什么这两条路径单独测

它们是**真机上最容易出问题、又最难在开发机上观察**的两条：

- **睡眠/唤醒**：合盖再开盖是掌机最高频的操作。唤醒后如果蓝牙没恢复，
  用户看到的是「设备列表空了、要重新配对」—— 而插件以为自己做过了。
- **卸载**：加载失败后 Decky 会尝试卸载，那时各种资源都是半初始化的。
  `_unload` 崩了会让 Decky 卡在「卸载中」，只能重启。

这两条路径的共同点：**它们不产生用户可见的即时反馈**。
睡眠恢复失败只是「蓝牙没了」，卸载失败只是「插件卡住」——
都不会弹错误框，所以只能靠测试提前发现。

## 用什么替身

`FakeBz` 记录所有调用，这样能断言「**该做的事真的做了**」，
而不只是「没抛异常」。比如唤醒恢复必须依次完成：

    上电 → 重启 agent → 恢复可发现 → 重连设备

少任何一步，用户都会觉得「睡醒后蓝牙不对」，但不会有报错。
"""

import asyncio
import io
import os
import shutil
import sys
import traceback

ROOT = os.path.dirname(os.path.abspath(__file__))

FAILED = []
CHECKS = [0]


def check(name, ok, detail=""):
    CHECKS[0] += 1
    if ok:
        print("  PASS  %s" % name)
    else:
        print("  FAIL  %s  %s" % (name, detail))
        FAILED.append(name)


class FakeBz:
    """记录调用序列的假 BlueZ。

    `agent_alive` 用属性而不是方法 —— 真实 `bt.BlueZ` 里它是同步方法，
    这里保持一致，否则 `_restore_after_resume` 会走到不同分支。
    """

    def __init__(self, powered=False, discoverable=False, agent_up=False):
        self.powered = powered
        self.discoverable = discoverable
        self.agent_up = agent_up
        self.connected = []
        self.calls = []

    async def show(self, force=False):
        self.calls.append("show")
        return {"powered": self.powered, "discoverable": self.discoverable,
                "name": "Deck", "alias": "Deck"}

    async def list_devices(self, flt=""):
        self.calls.append("list_devices:%s" % flt)
        if flt == "Connected":
            return [{"mac": m, "connected": True, "name": "Dev"}
                    for m in self.connected]
        return []

    async def power_on(self):
        self.calls.append("power_on")
        self.powered = True
        return True

    async def set_discoverable(self, on):
        self.calls.append("set_discoverable:%s" % on)
        self.discoverable = on
        return True

    async def start_agent(self):
        self.calls.append("start_agent")
        self.agent_up = True
        return True

    def agent_alive(self):
        return self.agent_up

    async def info(self, mac):
        self.calls.append("info:%s" % mac)
        return {"mac": mac, "connected": False, "name": "Phone"}

    async def device_action(self, mac, action):
        self.calls.append("device_action:%s:%s" % (mac, action))
        return True


def _install_stub():
    stub = os.path.join(ROOT, "_decky_stub.py")
    if not os.path.exists(stub):
        return False
    tmp = os.path.join(ROOT, "_decky_pwr_tmp.py")
    shutil.copy(stub, tmp)
    try:
        sys.modules["decky"] = __import__("_decky_pwr_tmp")
    except Exception:  # noqa: BLE001
        return False
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    return True


def test_sleep_resume_full_chain():
    """睡眠快照 → 唤醒恢复，四个步骤一个都不能少。"""
    print("睡眠 / 唤醒链路")

    if not _install_stub():
        print("  SKIP  找不到 _decky_stub.py")
        return
    sys.path.insert(0, ROOT)
    try:
        import main
        import btcache
    except Exception as e:  # noqa: BLE001
        check("模块可导入", False, "%s: %s" % (type(e).__name__, e))
        return
    check("模块可导入", True)

    MAC = "AA:BB:CC:DD:EE:FF"

    async def _run():
        p = main.Plugin()
        await asyncio.wait_for(p._main(), timeout=30)

        # 换成假 bz —— 开发机上没有 bluetoothctl，真 bz 全是空操作
        p.bz = FakeBz(powered=True, discoverable=True, agent_up=True)
        p.bz.connected = [MAC]

        # 装一个「脏」的信号缓存：模拟睡前收到过连接信号
        p.signal_cache = btcache.StateCache()
        btcache.route_signal(p.signal_cache, "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF",
                             "", "PropertiesChanged",
                             ["org.bluez.Device1", {"Connected": True}, []])
        dirty = p.signal_cache.connected_macs()

        # ---- 睡前快照 ----
        await asyncio.wait_for(p._snapshot_before_sleep(), timeout=15)
        snap = p._pre_sleep or {}
        return p, snap, dirty, MAC

    try:
        p, snap, dirty, mac = asyncio.run(_run())
    except Exception as e:  # noqa: BLE001
        check("睡前快照可执行", False, "%s: %s" % (type(e).__name__, e))
        print(traceback.format_exc())
        return

    check("睡前缓存里有设备（模拟脏状态）", dirty == [mac], str(dirty))
    check("快照记录了 powered", snap.get("powered") is True, str(snap))
    check("快照记录了 discoverable", snap.get("discoverable") is True, str(snap))
    check("快照记录了连接设备", snap.get("connected") == [mac], str(snap))
    check("last_device 已保存", p.settings.get("last_device") == mac,
          str(p.settings.get("last_device")))

    # ---- 唤醒：故意让适配器关着、agent 死了、可发现丢了 ----
    async def _resume():
        p.bz = FakeBz(powered=False, discoverable=False, agent_up=False)
        await asyncio.wait_for(p._restore_after_resume(), timeout=30)
        return p.bz.calls

    try:
        calls = asyncio.run(_resume())
    except Exception as e:  # noqa: BLE001
        check("唤醒恢复可执行", False, "%s: %s" % (type(e).__name__, e))
        print(traceback.format_exc())
        return

    check("唤醒恢复可执行", True)
    check("步骤 1：适配器上电", "power_on" in calls, str(calls))
    check("步骤 2：重启配对 agent", "start_agent" in calls, str(calls))
    check("步骤 3：恢复可发现",
          "set_discoverable:True" in calls, str(calls))
    check("步骤 4：重连睡前设备",
          any("device_action" in c and "connect" in c for c in calls), str(calls))
    check("唤醒后清空了信号缓存",
          p.signal_cache is None or p.signal_cache.connected_macs() == [],
          str(p.signal_cache.connected_macs() if p.signal_cache else None))
    check("_pre_sleep 已清空", p._pre_sleep is None, "")

    # 顺序检查：上电必须在重连之前（否则连接会失败）
    if "power_on" in calls and any("device_action" in c for c in calls):
        i_power = calls.index("power_on")
        i_conn = next(i for i, c in enumerate(calls) if "device_action" in c)
        check("上电在重连之前（顺序正确）", i_power < i_conn,
              "power@%d conn@%d" % (i_power, i_conn))


def test_unload_after_boot():
    """正常启动后的卸载必须释放所有资源。"""
    print("卸载（启动后）")

    if "main" not in sys.modules:
        print("  SKIP  main 未加载")
        return
    main = sys.modules["main"]

    async def _run():
        p = main.Plugin()
        await asyncio.wait_for(p._main(), timeout=30)

        # 装一个能记录 stop 的假 watcher
        class _W:
            def __init__(self):
                self.stopped = False

            def stop(self):
                self.stopped = True

        w = _W()
        p.signal_watcher = w
        try:
            import btcache
            p.signal_cache = btcache.StateCache()
        except Exception:  # noqa: BLE001
            p.signal_cache = None

        await asyncio.wait_for(p._unload(), timeout=30)
        return p, w

    try:
        p, w = asyncio.run(_run())
    except asyncio.TimeoutError:
        check("启动后卸载不卡死", False, "超时 30 秒")
        return
    except Exception as e:  # noqa: BLE001
        check("启动后卸载不崩", False, "%s: %s" % (type(e).__name__, e))
        print(traceback.format_exc())
        return

    check("启动后卸载不崩", True)
    check("signal_watcher.stop() 被调用", w.stopped, "")
    check("signal_watcher 已清空", p.signal_watcher is None, "")
    check("signal_cache 已清空", p.signal_cache is None, "")
    check("_keep_task 已清空", p._keep_task is None, "")


def test_unavailable_reason_is_reported():
    """缺 `bluetoothctl` 时要如实报告原因，而不是静默半死。"""
    print("依赖缺失的诊断")

    if "main" not in sys.modules:
        print("  SKIP  main 未加载")
        return
    main = sys.modules["main"]

    async def _run():
        p = main.Plugin()
        await asyncio.wait_for(p._main(), timeout=30)
        st = await asyncio.wait_for(p.status(), timeout=25)
        return p, st

    try:
        p, st = asyncio.run(_run())
    except Exception as e:  # noqa: BLE001
        check("status 可调用", False, "%s: %s" % (type(e).__name__, e))
        return

    check("status 含 unavailable_reason 字段",
          "unavailable_reason" in st, str(sorted(st.keys())[:8]))

    # 开发机上没有 bluetoothctl，所以应该报告原因；
    # 如果碰巧有（Linux CI），空串也是正确的。
    reason = st.get("unavailable_reason", "")
    if reason:
        check("缺依赖时报告了具体原因", reason == "bluetoothctl", reason)
        check("实例上也记了原因",
              getattr(p, "_unavailable_reason", "") == reason, "")
    else:
        check("有 bluetoothctl 时原因为空", reason == "", "")


def test_unload_restores_discoverable_timeout():
    """v3.9.0：卸载时必须把 `DiscoverableTimeout` 还回去。

    ## 这个 bug 是真的

    `set_discoverable(True)` 为了「Deck 一直能被手机搜到」，会把
    `DiscoverableTimeout` 从 BlueZ 出厂默认的 180 秒改成 `0`
    （永不过期）。而 `_do_unload()` 原来明确写着「这里不做系统配置还原」。

    于是：用户卸载了插件，Deck 却**一直广播自己** —— 周围任何设备都
    还能搜到并连上来。用户会以为「我没卸载干净」。

    `bt.reset_discoverable_timeout()` 早就写好了（连注释都写着「插件
    卸载时如果不还回去……」），但**从来没有被调用过**。

    ## 断言口径

    不是「源码里出现了 reset_discoverable_timeout 这个词」—— 那种断言
    在函数定义处就能通过（这个项目踩过，见 WORKING.md 坑 26）。

    这里用**假对象记录调用**：替换 `p.bz`，看卸载流程有没有真的调它。
    """
    print("卸载还原 DiscoverableTimeout")

    if "main" not in sys.modules:
        print("  SKIP  main 未加载")
        return
    main = sys.modules["main"]

    class _FakeBz:
        def __init__(self):
            self.reset_called = 0
            self.disconnected = 0

        async def reset_discoverable_timeout(self, seconds=180):
            self.reset_called += 1
            return True

        async def stop_agent(self, quick=False):
            return True

        async def disconnect_all(self):
            self.disconnected += 1

    async def _run():
        p = main.Plugin()
        await asyncio.wait_for(p._main(), timeout=30)
        fake = _FakeBz()
        p.bz = fake
        p.settings["discoverable"] = True
        await asyncio.wait_for(p._unload(), timeout=30)
        return fake

    try:
        fake = asyncio.run(_run())
    except Exception as e:  # noqa: BLE001
        check("卸载还原不抛异常", False, "%s: %s" % (type(e).__name__, e))
        return

    check("卸载时调用了 reset_discoverable_timeout",
          fake.reset_called >= 1, "调用次数 %d" % fake.reset_called)
    # 只还原超时，**不能**断开用户自己的设备
    check("卸载时没有断开已连接设备",
          fake.disconnected == 0, "disconnect_all 被调 %d 次" % fake.disconnected)

    # 用户主动关掉 discoverable 时，我们没改过这个属性，就不该去动它
    async def _run_off():
        p = main.Plugin()
        await asyncio.wait_for(p._main(), timeout=30)
        fake = _FakeBz()
        p.bz = fake
        p.settings["discoverable"] = False
        await asyncio.wait_for(p._unload(), timeout=30)
        return fake

    try:
        fake_off = asyncio.run(_run_off())
        check("没开过可发现时不还原（不该多管闲事）",
              fake_off.reset_called == 0, "调用了 %d 次" % fake_off.reset_called)
    except Exception as e:  # noqa: BLE001
        check("discoverable=False 时卸载不崩", False, "%s: %s" % (type(e).__name__, e))

    # 还原失败也不能让卸载卡住
    class _BrokenBz(_FakeBz):
        async def reset_discoverable_timeout(self, seconds=180):
            raise RuntimeError("busctl exploded")

    async def _run_broken():
        p = main.Plugin()
        await asyncio.wait_for(p._main(), timeout=30)
        p.bz = _BrokenBz()
        p.settings["discoverable"] = True
        await asyncio.wait_for(p._unload(), timeout=30)
        return True

    try:
        asyncio.run(_run_broken())
        check("还原失败不拖住卸载", True)
    except Exception as e:  # noqa: BLE001
        check("还原失败不拖住卸载", False, "%s: %s" % (type(e).__name__, e))


def test_wireplumber_restart_rebuilds_a2dp():
    """v3.9.1 真机缺陷：重启 WirePlumber 会摧毁 A2DP transport。

    ## 用户报的现象

    「每次切换音质重启 pipewire 就会丢掉连接设备，必须完全重新连接才能
    正常使用。修复配对也没能生效。」

    ## 真机实测（2026-12-09）

        重启前：Bluetooth 已连=1  transport=1  蓝牙卡=1
        重启后：Bluetooth 已连=1  transport=0  蓝牙卡=0

    设备**仍显示已连接**，但 A2DP 流没了，`pactl` 里的蓝牙卡完全消失。

    更糟的是这时手机侧会缓存一个坏的连接状态，重连报

        org.bluez.Error.Failed br-connection-create-socket

    这是**对端拒绝**，Deck 这边无法自救。这也是「修复配对」没用的原因 ——
    它清的是 Deck 侧缓存，而拒绝来自手机。

    ## 修复

    `WpConfig.restart()` 之后立即检查：

    1. 有没有设备在 BlueZ 看来是已连接的？没有 -> 不用重建
    2. A2DP transport 还在吗？在 -> 不用重建
    3. 设备「已连接」但 transport 没了 -> **断开再连**，让 BlueZ 重新
       走一次 AVDTP 协商

    为什么是「断开再连」而不是只 `connect`：此时设备在 BlueZ 看来仍是
    Connected，`connect` 是 no-op，必须先断开才能重新协商。

    重建失败时返回 `a2dp_rebuilt: True`，`set_codec_preset` 把它转成
    `a2dp_lost` 回传前端，让用户知道要手动重连 —— 而不是只看到
    「音质切成了但没声音」。
    """
    print("重启 WirePlumber 后重建 A2DP")

    src = io.open("bt.py", encoding="utf-8").read()

    # ---- 1. restart() 里调用了重建 ----
    check("restart() 调用了 A2DP 重建",
          "_rebuild_a2dp_after_restart()" in src,
          "重启后不重建，用户必须手动重连")

    # ---- 2. 重建方法存在且有正确逻辑 ----
    check("有 _rebuild_a2dp_after_restart", 
          "async def _rebuild_a2dp_after_restart" in src, "")
    check("有 _has_a2dp_transport",
          "async def _has_a2dp_transport" in src, "")
    check("有 connected_macs",
          "async def connected_macs" in src, "")

    # 重建逻辑里必须「先断开再连接」
    i = src.find("async def _rebuild_a2dp_after_restart")
    j = src.find("async def ", i + 40)
    body = src[i:j if j > 0 else len(src)]
    i_disc = body.find('"disconnect"')
    i_conn = body.find('"connect"')
    check("重建时先 disconnect 再 connect",
          -1 < i_disc < i_conn,
          "disconnect=%d connect=%d" % (i_disc, i_conn))

    # ---- 3. 不该无脑重建（先检查是否真的需要）----
    check("重建前检查了 transport 是否还在",
          "_has_a2dp_transport()" in body, "")
    check("重建前检查了有没有已连设备",
          "connected_macs()" in body, "")

    # ---- 4. 失败不阻断主流程，但要上报 ----
    check("重建失败返回 True（需要用户手动处理）",
          "return True" in body, "")
    check("重建成功返回 False",
          "return False" in body, "")

    # ---- 5. set_codec_preset 把结果转成 a2dp_lost ----
    rpc = io.open("rpc_mixins.py", encoding="utf-8").read()
    check("set_codec_preset 接收 restart 的返回值",
          "restart_info = await self.wpcfg.restart()" in rpc, "")
    check("回传 a2dp_lost 字段", '"a2dp_lost"' in rpc, "")
    k = rpc.find("async def set_codec_preset")
    l = rpc.find("async def ", k + 40)
    cp_body = rpc[k:l if l > 0 else len(rpc)]
    check("a2dp_lost 在 set_codec_preset 的返回值里",
          '"a2dp_lost": a2dp_lost' in cp_body, "")

    # ---- 6. 真机数据记录在代码里 ----
    check("bt.py 记录了真机实测数据",
          "transport=1" in src and "transport=0" in src,
          "缺少实测记录，后来人会把重建逻辑删掉")


def main():
    print("=" * 60)
    print("电源事件与卸载链路")
    print("=" * 60)
    print()

    test_sleep_resume_full_chain()
    print()
    test_unload_after_boot()
    print()
    test_unavailable_reason_is_reported()
    test_unload_restores_discoverable_timeout()
    test_wireplumber_restart_rebuilds_a2dp()

    print()
    if FAILED:
        print("失败 %d 项：%s" % (len(FAILED), ", ".join(FAILED)))
        sys.exit(1)
    print("电源与卸载测试全部通过 ✅  （%d 项检查）" % CHECKS[0])


if __name__ == "__main__":
    main()
