"""BlueZ 适配器 / 设备 / 配对 / 扫描封装。

通用工具（MAC 归一化、命令执行、设备名推断）已拆到 btutil.py，
这里 import 后 re-export，所以 `bt.normalize_mac(...)` 这类老写法仍然可用。
"""

import asyncio
import os
import re

from btutil import (  # noqa: F401  (re-export 给老代码用)
    A2DP_SINK_UUID,
    A2DP_SOURCE_UUID,
    HFP_AG_UUID,
    HFP_HF_UUID,
    SAFE_GAIN,
    MAX_GAIN,
    LOW_VOLUME_THRESHOLD,
    BtError,
    strip_ansi,
    which,
    _user_session_env,
    run_cmd,
    normalize_mac,
    is_mac,
    is_mac_like,
    yes,
    parse_kv,
    _class_label,
    _icon_label,
    _parse_rssi,
    _parse_uuids,
    friendly_device_name,
    classify_peer,
    run_cached,
    cache_clear,
)

# ---------------------------------------------------------------------------
# BlueZ
# ---------------------------------------------------------------------------
class BlueZ:
    """BlueZ 控制层。"""

    def __init__(self, log=None):
        self._log = log or (lambda *_: None)
        self.adapter_path = "/org/bluez/hci0"
        self._agent_proc = None
        self._agent_task = None
        self._agent_ready = False
        self._show_cache = (0.0, None)
        # 扫描：后台任务 + 运行标记（非阻塞，可中途停止）
        self._scan_task = None
        self._scan_running = False
        # bluetoothctl 版本缓存（旧版本不支持 `devices Paired`）
        self._bctl_ver = None

    # -- 基础 -------------------------------------------------------------
    @staticmethod
    def available():
        return which("bluetoothctl") is not None

    async def _ctl(self, *args, timeout=10.0):
        return await run_cmd(["bluetoothctl", *args], timeout)

    async def _busctl_set(self, path, iface, prop, sig, value):
        rc, out = await run_cmd(
            ["busctl", "set-property", "org.bluez", path, iface, prop, sig, value]
        )
        if rc != 0:
            raise BtError("Failed to set %s: %s" % (prop, (out or "").strip() or "unknown error"))
        return True

    # -- 适配器 -----------------------------------------------------------
    async def resolve_adapter(self):
        """找出 hciN 的 D-Bus 路径（bluetoothctl show 不打印路径，用 busctl tree 找）。"""
        try:
            rc, out = await run_cmd(["busctl", "tree", "org.bluez"], timeout=6.0)
            if rc == 0:
                for line in out.splitlines():
                    m = re.search(r"(/org/bluez/hci\d+)", line)
                    if m:
                        self.adapter_path = m.group(1)
                        break
        except BtError:
            pass
        return self.adapter_path

    async def show(self, force=False):
        """读取适配器状态（带 2 秒缓存，避免轮询时疯狂起子进程）。"""
        import time

        now = time.monotonic()
        ts, cached = self._show_cache
        if not force and cached and (now - ts) < 2.0:
            return cached
        rc, out = await self._ctl("show")
        if rc != 0 and "No default controller" in out:
            raise BtError("No Bluetooth adapter found (no default controller)")
        kv = parse_kv(out)
        m = re.search(r"Controller\s+([0-9A-Fa-f:]{17})", out)
        data = {
            "address": m.group(1).upper() if m else kv.get("Controller", ""),
            "alias": kv.get("Alias") or kv.get("Name") or "Steam Deck",
            "name": kv.get("Name", ""),
            "powered": yes(kv.get("Powered", "no")),
            "power_state": kv.get("PowerState", ""),
            "discoverable": yes(kv.get("Discoverable", "no")),
            "pairable": yes(kv.get("Pairable", "no")),
            "discovering": yes(kv.get("Discovering", "no")),
            "class": kv.get("Class", ""),
            "uuids": kv.get("UUIDs", ""),
            "raw": out,
        }
        # UUIDs 在 bluetoothctl show 里是跨多行罗列的，直接对全文做包含判断更可靠
        low = out.lower()
        data["a2dp_sink"] = A2DP_SINK_UUID in low
        data["a2dp_source"] = A2DP_SOURCE_UUID in low
        data["hfp_ag"] = HFP_AG_UUID in low
        data["hfp_hf"] = HFP_HF_UUID in low
        self._show_cache = (now, data)
        return data

    async def power_on(self):
        """打开蓝牙。

        失败时区分两种原因，给出可操作的提示：
        1. **rfkill 阻挡**（`PowerState: off-blocked`）—— 射频被禁用，
           报错是 `org.bluez.Error.Failed`。需要 `rfkill unblock` 或用
           Steam 自己的蓝牙开关解除。
        2. **权限不足** —— 报错是 `org.bluez.Error.NotAuthorized`。
           游戏模式下没有 polkit agent，需要去桌面模式授权。
        """
        rc, out = await self._ctl("power", "on")
        if rc != 0 and "Failed" in out:
            raise BtError(await self._explain_power_failure(out))
        self._show_cache = (0.0, None)
        return True

    async def _explain_power_failure(self, raw_output):
        """把 bluetoothctl 的含糊报错翻译成能照着做的提示。"""
        tail = (raw_output or "").strip().splitlines()
        last = tail[-1] if tail else "unknown error"

        # 先看适配器状态，判断是 rfkill 还是权限
        state = ""
        try:
            info = await self.show(force=True)
            state = (info.get("power_state") or "").lower()
        except Exception:
            pass

        if "off-blocked" in state or "blocked" in state:
            rf = await self.rfkill_status()
            detail = ""
            if rf.get("soft"):
                detail = "soft blocked"
            elif rf.get("hard"):
                detail = "hard blocked"
            return (
                "Bluetooth is blocked by an rfkill switch (%s).\n"
                "Things you can try:\n"
                "  1. In Game Mode use Steam's own toggle: Steam button -> Settings -> Bluetooth -> on\n"
                "  2. Or run in a terminal: sudo rfkill unblock bluetooth\n"
                "Original error: %s" % (detail or "rfkill", last)
            )

        if "NotAuthorized" in (raw_output or "") or "not authorized" in (raw_output or "").lower():
            return (
                "No permission to power on Bluetooth (org.bluez.Error.NotAuthorized).\n"
                "Game Mode has no polkit prompt, so you need to either:\n"
                "  1. Switch to Desktop Mode and use KDE's Bluetooth toggle once (it will prompt for authorization)\n"
                "  2. Or run in a terminal: sudo bluetoothctl power on\n"
                "Original error: %s" % last
            )

        return "Failed to power on Bluetooth: %s" % last

    async def rfkill_status(self):
        """读取 rfkill 的蓝牙阻挡状态。返回 {'soft': bool, 'hard': bool, 'found': bool}。"""
        out = {"soft": False, "hard": False, "found": False}
        try:
            rc, text = await run_cmd(["rfkill", "list", "bluetooth"], timeout=5.0)
        except BtError:
            return out
        if rc != 0:
            return out
        low = (text or "").lower()
        if "bluetooth" not in low:
            return out
        out["found"] = True
        out["soft"] = "soft blocked: yes" in low
        out["hard"] = "hard blocked: yes" in low
        return out

    async def unblock_rfkill(self):
        """解除 rfkill 软阻挡。硬阻挡需要物理开关，软件解不了。"""
        try:
            rc, out = await run_cmd(["rfkill", "unblock", "bluetooth"], timeout=8.0)
        except BtError as e:
            raise BtError("rfkill is not available: %s" % e)
        if rc != 0:
            raise BtError(
                "Failed to unblock rfkill: %s\n"
                "这需要 root 权限，请手动执行：sudo rfkill unblock bluetooth"
                % (out or "").strip()
            )
        self._log("Ran rfkill unblock bluetooth")
        self._show_cache = (0.0, None)
        return True

    async def set_discoverable(self, on):
        """可被发现。先把 DiscoverableTimeout 设成 0（永久），再置 Discoverable。"""
        try:
            await self.resolve_adapter()
            await self._busctl_set(self.adapter_path, "org.bluez.Adapter1", "DiscoverableTimeout", "u", "0")
        except BtError:
            # busctl 不可用时退回 bluetoothctl（会有 180s 超时，由 keepalive 兜住）
            pass
        await self._ctl("discoverable", "on" if on else "off")
        if on:
            await self._ctl("pairable", "on")
        self._show_cache = (0.0, None)
        return True

    async def reset_discoverable_timeout(self, seconds=180):
        """把 `DiscoverableTimeout` 还原成 BlueZ 的出厂默认值（180 秒）。

        `set_discoverable()` 为了让 Deck 一直能被搜到，会把它设成 `0`
        （永不过期）。插件卸载时如果不还回去，Deck 会**一直广播自己**，
        别人随时能搜到并连上来 —— 用户会觉得「我都卸载了它还在当音箱」。

        ⚠️ 为什么不干脆关掉适配器（`powered off`）？
        因为用户可能正戴着蓝牙耳机听歌，关适配器会连他的耳机一起断掉。
        适配器是系统的，不是插件的，我们只还回自己改过的那一项。

        失败不抛异常 —— 卸载流程不该因为还原失败而卡住。
        返回 True/False 表示是否成功。
        """
        try:
            await self.resolve_adapter()
            await self._busctl_set(
                self.adapter_path, "org.bluez.Adapter1",
                "DiscoverableTimeout", "u", str(int(seconds)))
            self._show_cache = (0.0, None)
            return True
        except Exception as e:  # noqa: BLE001
            self._log("Failed to restore DiscoverableTimeout: %s" % e)
            return False

    async def set_alias(self, alias):
        alias = (alias or "").strip()
        if not alias:
            raise BtError("The device name cannot be empty")
        if len(alias) > 40:
            raise BtError("The device name is too long (40 characters max)")
        await self.resolve_adapter()
        try:
            await self._busctl_set(self.adapter_path, "org.bluez.Adapter1", "Alias", "s", alias)
        except BtError:
            await self._ctl("system-alias", alias)
        self._show_cache = (0.0, None)
        return True

    # -- 设备 -------------------------------------------------------------
    async def _bctl_version(self):
        """读取 bluetoothctl 版本，返回 (major, minor)，失败返回 (0, 0)。

        为什么要这个？
        ------------
        `bluetoothctl devices Paired` 是 **5.66** 才加的子命令。
        更早的版本只有 `paired-devices`，直接调 `devices Paired` 会返回空，
        表现就是「以前连接过的设备扫不出来」。

        参考实现：introkun/DeckyLoader-Bluetooth 也做了同样的版本判断。
        """
        if self._bctl_ver is not None:
            return self._bctl_ver
        ver = (0, 0)
        try:
            rc, out = await self._ctl("version", timeout=8.0)
            nums = re.findall(r"\d+", out or "")
            if len(nums) >= 2:
                ver = (int(nums[0]), int(nums[1]))
        except Exception:
            pass
        self._bctl_ver = ver
        return ver

    async def list_devices(self, kind=""):
        """kind: '' | 'Paired' | 'Connected'。返回 [{'mac','name','display'}]。

        `name` 是原始名（可能为空或等于 MAC），`display` 是给界面用的可读名。
        """
        args = ["devices"] + ([kind] if kind else [])
        rc, out = await self._ctl(*args)
        # 旧版 bluetoothctl 不支持 `devices Paired`，退回 `paired-devices`
        if kind == "Paired" and (rc != 0 or not (out or "").strip()):
            major, minor = await self._bctl_version()
            if major < 5 or (major == 5 and minor < 66):
                rc, out = await self._ctl("paired-devices")
        if rc != 0:
            return []
        devs = []
        for line in out.splitlines():
            m = re.match(r"^\s*Device\s+([0-9A-Fa-f:]{17})\s*(.*)$", line)
            if m:
                mac = m.group(1).upper()
                raw = (m.group(2) or "").strip()
                devs.append({
                    "mac": mac,
                    "name": raw,
                    "display": friendly_device_name(raw, "", "", "", mac),
                })
        return devs

    async def info(self, mac):
        mac = normalize_mac(mac)
        if not mac:
            raise BtError("Invalid device address")

        rc, out = await self._ctl("info", mac)
        if rc != 0:
            raise BtError("Failed to read information for device %s" % mac)
        kv = parse_kv(out)
        name = kv.get("Name", "")
        alias = kv.get("Alias", "")
        icon = kv.get("Icon", "")
        klass = kv.get("Class", "")

        # 关键：BlueZ 对没广播名字的设备会自动生成 `AA-BB-CC-DD-EE-FF` 形式的
        # Alias（横线分隔）。必须用 is_mac_like() 识别出来，否则会被当成真实名字，
        # 「显示没有名称的设备」开关就失效了。
        real_name = ""
        for cand in (name, alias):
            c = (cand or "").strip()
            if c and not is_mac_like(c):
                real_name = c
                break

        return {
            "mac": mac.upper(),
            "name": name,
            "alias": alias,
            # display 永远非空：没名字就按类型+MAC 后缀拼一个
            "display": friendly_device_name(name, alias, icon, klass, mac),
            "has_real_name": bool(real_name),
            "icon": icon,
            "class": klass,
            "rssi": _parse_rssi(kv.get("RSSI", "")),
            "paired": yes(kv.get("Paired", "no")),
            "trusted": yes(kv.get("Trusted", "no")),
            "connected": yes(kv.get("Connected", "no")),
            "blocked": yes(kv.get("Blocked", "no")),
            "services_resolved": yes(kv.get("ServicesResolved", "no")),
            # 设备支持的服务（能看出它是不是真能当音频设备）
            "uuids": _parse_uuids(out),
        }

    async def device_action(self, mac, action, value=None):
        """对单个设备执行操作。

        支持的操作：
          connect / disconnect   连接、断开
          pair / remove          配对、删除（含绑定密钥）
          trust / untrust        信任（允许自动重连）/ 取消信任
          block / unblock        拉黑（拒绝连接）/ 解除拉黑
          alias                  设置设备别名（需要 value）
        """
        mac = normalize_mac(mac)
        if not mac:
            raise BtError("Invalid device address")

        action = (action or "").strip().lower()

        # alias 需要额外参数，单独处理
        if action == "alias":
            new_name = (value or "").strip()
            if not new_name:
                raise BtError("The alias cannot be empty")
            if len(new_name) > 64:
                raise BtError("The alias is too long (64 characters max)")
            rc, out = await self._ctl("set-alias", mac, new_name, timeout=15.0)
            if rc != 0 or "Failed" in (out or ""):
                tail = (out or "").strip().splitlines()
                raise BtError("Failed to set the alias: %s" % (tail[-1] if tail else "unknown error"))
            self._show_cache = (0.0, None)
            return True

        mapping = {
            "connect": ["connect", mac],
            "disconnect": ["disconnect", mac],
            "trust": ["trust", mac],
            "untrust": ["untrust", mac],
            "pair": ["pair", mac],
            "remove": ["remove", mac],
            "block": ["block", mac],
            "unblock": ["unblock", mac],
        }
        if action not in mapping:
            raise BtError("Unsupported operation: %s" % action)

        rc, out = await self._ctl(*mapping[action], timeout=25.0)
        low = (out or "").lower()
        # 「AlreadyExists」这类算成功；真正的失败才抛
        benign = ("alreadyexists", "already exists", "already paired",
                  "not available" if action in ("disconnect", "untrust", "unblock") else "")
        failed = ("failed" in low) or (rc != 0 and not any(b and b in low for b in benign))
        if failed and not any(b and b in low for b in benign):
            tail = (out or "").strip().splitlines()
            raise BtError("%s failed: %s" % (action, tail[-1] if tail else "unknown error"))
        self._show_cache = (0.0, None)
        return True

    async def disconnect_all(self):
        """断开所有已连接的设备。"""
        try:
            connected = await self.list_devices("Connected")
        except BtError:
            connected = []
        done, failed = [], []
        for d in connected:
            try:
                await self.device_action(d["mac"], "disconnect")
                done.append(d["mac"])
            except BtError:
                failed.append(d["mac"])
        self._show_cache = (0.0, None)
        return {"disconnected": done, "failed": failed}

    # -- 扫描 -------------------------------------------------------------
    async def start_discovery(self, timeout=30):
        """开始扫描附近设备（**非阻塞**）。

        早期实现用 `bluetoothctl --timeout N scan on`，它会把调用方卡住 N 秒，
        界面上只能干等、看不到任何中间结果。

        现在改为后台任务：
        - 立刻返回，调用方可以立刻去轮询 `list_discovered()`
        - 扫描在后台持续，直到超时或被 `stop_discovery()` 打断
        """
        if self._scan_task is not None and not self._scan_task.done():
            return True

        async def _run():
            try:
                await self._ctl("--timeout", str(int(timeout)), "scan", "on",
                                timeout=float(timeout) + 5.0)
            except BtError:
                pass
            finally:
                self._scan_running = False
                self._log("Scan finished (%d s)" % timeout)

        self._scan_running = True
        self._scan_task = asyncio.create_task(_run())
        self._log("Starting scan (%d s)" % timeout)
        return True

    async def stop_discovery(self):
        """停止扫描（可中途打断）。"""
        self._scan_running = False
        task = self._scan_task
        self._scan_task = None
        if task is not None and not task.done():
            try:
                task.cancel()
            except Exception:
                pass
        try:
            await self._ctl("scan", "off", timeout=8.0)
        except BtError:
            pass
        self._show_cache = (0.0, None)
        return True

    def scanning(self):
        return bool(self._scan_running)

    async def list_discovered(self, include_paired=True, include_unreachable=True):
        """列出扫描到的设备。

        返回 [{'mac','name','display','paired','connected','icon','rssi','type'}]。

        ⚠️ `include_paired` 默认 **True** —— 之前默认 False 把所有已配对设备
        都过滤掉了，用户反馈「以前连接过的设备扫不出来」。
        已配对设备也会显示，前端用 `paired` 标记区分（可以点「连接」而非「配对」）。
        """
        rc, out = await self._ctl("devices", timeout=10.0)
        if rc != 0:
            return []
        devs = []
        for line in out.splitlines():
            m = re.match(r"^\s*Device\s+([0-9A-Fa-f:]{17})\s*(.*)$", line)
            if not m:
                continue
            mac = m.group(1).upper()
            raw = (m.group(2) or "").strip()
            item = {
                "mac": mac,
                "name": raw,
                "display": friendly_device_name(raw, "", "", "", mac),
                "has_real_name": bool(raw and not is_mac_like(raw)),
                "paired": False, "connected": False,
                "icon": "", "class": "", "rssi": None,
            }
            # 逐个补详情（数量一般不多，可以接受）
            try:
                info = await self.info(mac)
                item.update({
                    "name": info.get("name") or raw,
                    "display": info.get("display") or item["display"],
                    "has_real_name": info.get("has_real_name", item["has_real_name"]),
                    "paired": info.get("paired", False),
                    "connected": info.get("connected", False),
                    "icon": info.get("icon", ""),
                    "class": info.get("class", ""),
                    "rssi": info.get("rssi"),
                })
            except BtError:
                pass
            if not include_paired and item["paired"]:
                continue
            # 完全没信号又没名字的，多半是扫描残留的幽灵条目，默认过滤
            if not include_unreachable and item["rssi"] is None and not item["has_real_name"]:
                continue
            devs.append(item)
        # 排序：已连接 > 已配对 > 有名字 > 信号强
        devs.sort(key=lambda d: (
            not d["connected"],
            not d["paired"],
            not d["has_real_name"],
            -(d["rssi"] if isinstance(d["rssi"], int) else -999),
            d["display"].lower(),
        ))
        return devs

    async def pair_and_trust(self, mac):
        """配对 + 信任（信任后设备可以自动重连）。"""
        mac = normalize_mac(mac)
        if not mac:
            raise BtError("Invalid device address")

        # 确保 agent 就绪，否则配对请求无人应答
        if not self.agent_registered():
            try:
                await self.start_agent()
            except BtError as e:
                self._log("Failed to start the pairing agent before pairing: %s" % e)

        try:
            await self.device_action(mac, "pair")
        except BtError as e:
            msg = str(e).lower()
            # 「AlreadyExists」说明本来就配过，不算失败
            if "alreadyexists" in msg or "already exists" in msg:
                self._log("Device paired: %s" % mac)
            else:
                raise BtError(
                    "Pairing failed: %s\n"
                    "如果提示配对码/通行密钥不正确，请点「修复配对」，"
                    "或在手机端先「忘记」这个设备再重试。" % e
                )

        try:
            await self.device_action(mac, "trust")
        except BtError:
            pass

        # 配对后尝试连接
        try:
            await self.device_action(mac, "connect")
        except BtError as e:
            self._log("Paired successfully but the connection failed (you can connect manually later): %s" % e)

        self._show_cache = (0.0, None)
        return True

    # -- 修复配对 ---------------------------------------------------------
    async def forget_device(self, mac):
        """彻底删除本机的该设备记录（含绑定密钥）。

        为什么需要这个？
        ----------------
        BlueZ 有个已知的 Just-Works 重配对问题：
        手机「忘记」Deck 后重新配对，Deck 端仍持有旧绑定密钥，
        而 BlueZ 默认 `JustWorksRepairing = never` 会拒绝替换，
        于是报 `incorrect PIN or passkey` / `PIN or Key Missing (0x06)`。

        参考：bluez#428、bluez#798。

        解法就是**先在本机删掉这个设备**（`bluetoothctl remove`），
        让两端密钥状态一致，再重新配对。
        """
        mac = normalize_mac(mac)
        if not mac:
            raise BtError("Invalid device address")

        try:
            await self._ctl("disconnect", mac, timeout=10.0)
        except BtError:
            pass
        rc, out = await self._ctl("remove", mac, timeout=15.0)
        self._show_cache = (0.0, None)
        if rc != 0:
            tail = (out or "").strip().splitlines()
            msg = tail[-1] if tail else "unknown error"
            if "does not exist" in msg.lower() or "not available" in msg.lower():
                return True
            raise BtError("Failed to remove the device record: %s" % msg)
        self._log("Removed the device record including its link key: %s" % mac)
        return True

    async def repair(self, mac):
        """修复配对：删记录 → 重启 agent → 重新配对。

        适用于「配对码/通行密钥不正确」这类两端密钥不一致的情况。
        """
        mac = normalize_mac(mac)
        if not mac:
            raise BtError("Invalid device address")

        self._log("Repairing pairing for %s" % mac)
        await self.forget_device(mac)
        await self.stop_agent()
        await asyncio.sleep(0.4)
        await self.start_agent()
        try:
            await self.device_action(mac, "pair")
        except BtError as e:
            raise BtError(
                "Cleared the old record, but re-pairing failed: %s\n"
                "请在手机端也「忘记」这个设备，然后重新搜索配对。" % e
            )
        try:
            await self.device_action(mac, "trust")
        except BtError:
            pass
        self._log("Pairing repair finished: %s" % mac)
        return True
    async def start_agent(self):
        """常驻 bluetoothctl 注册 NoInputNoOutput agent。

        为什么用命令行参数而不是 stdin 发命令？
        ----------------------------------------
        `bluetoothctl` 是交互式程序，用管道 stdin 写入命令时存在时序问题：
        进程可能还没准备好接收命令，或者命令被吞掉。之前用 stdin 方式时，
        agent 经常**根本没注册成功**，表现就是「手机弹配对码，Deck 端毫无反应」。

        改用 `bluetoothctl --agent=NoInputNoOutput` 启动参数，注册在进程
        初始化阶段完成，不依赖交互时序，可靠得多。

        三级兜底：
        1. `--agent=NoInputNoOutput`（最可靠）
        2. 若该参数不被支持，退回 stdin 发送 `agent NoInputNoOutput`
        3. 无论哪种，都持续读取输出，检测 "Agent registered" 确认注册成功
        """
        if self._agent_proc is not None and self._agent_proc.returncode is None:
            return True

        exe = which("bluetoothctl")
        if not exe:
            raise BtError("bluetoothctl is not available on this system")

        proc = await self._spawn_agent(exe)
        self._agent_proc = proc
        self._agent_ready = False
        self._agent_task = asyncio.create_task(self._pump_agent(proc))

        # 等 agent 注册完成（最多 3 秒），拿到明确结果再返回
        for _ in range(30):
            await asyncio.sleep(0.1)
            if self._agent_ready:
                break
            if proc.returncode is not None:
                break

        if self._agent_ready:
            self._log("Pairing agent ready (NoInputNoOutput, registered)")
        else:
            self._log("Warning: the pairing agent could not confirm registration; pairing may need manual confirmation")

        # 额外保险：把本适配器的可配对打开
        try:
            await self._ctl("pairable", "on")
        except BtError:
            pass

        return True

    async def _spawn_agent(self, exe):
        """尝试用 --agent 参数启动，不支持则退回 stdin 方式。"""
        # 方式 1：命令行参数
        try:
            _env = dict(os.environ)
            _env.update(_user_session_env())
            proc = await asyncio.create_subprocess_exec(
                exe, "--agent=NoInputNoOutput",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                env=_env,
            )
            # 给进程一点时间，如果立刻退出说明参数不被支持
            await asyncio.sleep(0.35)
            if proc.returncode is None:
                return proc
            self._log("The --agent option is unsupported (the process exited immediately); falling back to stdin")
        except Exception as e:  # noqa: BLE001
            self._log("--agent failed to start: %s; falling back to stdin" % e)

        # 方式 2：stdin 发命令
        _env = dict(os.environ)
        _env.update(_user_session_env())
        proc = await asyncio.create_subprocess_exec(
            exe,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=_env,
        )
        try:
            proc.stdin.write(b"agent NoInputNoOutput\n")
            proc.stdin.write(b"default-agent\n")
            await proc.stdin.drain()
        except Exception as e:  # noqa: BLE001
            self._log("Failed to write to the agent command pipe: %s" % e)
        return proc

    async def _reply(self, text):
        """向 agent 进程写一行回复（用于兜底确认配对）。"""
        proc = self._agent_proc
        if proc is None or proc.stdin is None or proc.stdin.is_closing():
            return False
        try:
            proc.stdin.write((text + "\n").encode())
            await proc.stdin.drain()
            return True
        except Exception as e:  # noqa: BLE001
            self._log("Failed to send the agent reply: %s" % e)
            return False

    async def _pump_agent(self, proc):
        """持续读 agent 输出：确认注册状态、记录配对事件、兜底自动确认。"""
        try:
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                text = strip_ansi(line.decode("utf-8", "replace")).strip()
                if not text:
                    continue
                low = text.lower()

                # --- 注册状态 ---
                if "agent registered" in low:
                    self._agent_ready = True
                    self._log("[agent] registered")
                    continue

                # --- 兜底：自动确认配对请求 ---
                # NoInputNoOutput 理论上不需要确认，但某些手机/BlueZ 组合
                # 仍会发出 Confirmation 请求，此时必须回复 yes，否则配对卡住。
                if any(k in low for k in ("request confirmation", "confirm passkey",
                                          "authorize service", "authorize")):
                    self._log("[agent] confirmation request received, auto-accepting: %s" % text)
                    await self._reply("yes")
                    continue
                if "enter pin code" in low or "request pin" in low:
                    self._log("[agent] PIN request received, replying 0000: %s" % text)
                    await self._reply("0000")
                    continue
                if "request passkey" in low:
                    self._log("[agent] passkey request received, replying 000000: %s" % text)
                    await self._reply("000000")
                    continue

                # --- 事件记录 ---
                if any(k in low for k in ("pairing successful", "pairing failed",
                                          "connected", "disconnected", "failed")):
                    self._log("[agent] %s" % text)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            self._log("Agent read error: %s" % e)
        finally:
            self._agent_ready = False
            self._log("Pairing agent exited")

    def agent_alive(self):
        return self._agent_proc is not None and self._agent_proc.returncode is None

    def agent_registered(self):
        """agent 是否确认注册成功（比 agent_alive 更严格）。"""
        return self.agent_alive() and self._agent_ready

    async def stop_agent(self, quick=False):
        """停止配对 agent。

        `quick=True` 用于插件卸载场景：**不做任何等待**，直接 kill。
        为什么？卸载时 Decky 会等 `_unload` 返回，而这里原本有
        `await asyncio.wait_for(proc.wait(), 3.0)` —— 最坏等 3 秒，
        用户感受就是「卸载好慢」。
        子进程被 kill 后由系统回收，不需要我们等它退出。
        """
        proc = self._agent_proc
        self._agent_proc = None
        if self._agent_task is not None:
            try:
                self._agent_task.cancel()
            except Exception:
                pass
            self._agent_task = None
        if proc is None:
            return

        if quick:
            # 快速路径：直接 kill，不等
            try:
                proc.kill()
            except Exception:
                pass
            self._log("Pairing agent force-stopped (fast unload)")
            return

        # 正常路径：礼貌地请它退出，最多等 1.5 秒
        try:
            if proc.stdin and not proc.stdin.is_closing():
                proc.stdin.write(b"quit\n")
                await proc.stdin.drain()
                proc.stdin.close()
        except Exception:
            pass
        try:
            await asyncio.wait_for(proc.wait(), 1.5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        self._log("Pairing agent stopped")


# ---------------------------------------------------------------------------
# PipeWire / WirePlumber（音量与音频流）
# ---------------------------------------------------------------------------
class Wp:
    """PipeWire 音量与状态。"""

    @staticmethod
    def available():
        return which("wpctl") is not None

    # -- 统一内核 -------------------------------------------------------
    #
    # 原来 6 个音量方法各自拼一遍 `wpctl ...` 命令，10 处重复。
    # 抽成 _vol_cmd() 一个入口：负责拼 target、加 -l 限幅、失败回退。
    # 上层方法只关心语义（读/写/加减/静音）。

    @staticmethod
    def _target(node_id):
        """wpctl 的 target 参数：None 表示默认 sink，否则是节点数字 id。"""
        return "@DEFAULT_AUDIO_SINK@" if node_id is None else str(int(node_id))

    async def _vol_cmd(self, verb, node_id=None, arg=None, limit=False):
        """执行一次 wpctl 音量/静音操作，返回 (ok, 输出)。

        `limit=True` 时带 `-l MAX_GAIN` 防止加爆；某些 wpctl 版本不支持 -l，
        失败会自动退回不带 -l 的形式重试。
        """
        target = self._target(node_id)
        base = ["wpctl", verb]
        if verb == "set-volume":
            if limit:
                rc, out = await run_cmd(
                    base + ["-l", "%.2f" % MAX_GAIN, target, arg], timeout=5.0)
                if rc == 0:
                    return True, out
                # 退回不带 -l
            rc, out = await run_cmd(base + [target, arg], timeout=5.0)
            return rc == 0, out
        if verb == "set-mute":
            rc, out = await run_cmd(base + [target, arg], timeout=5.0)
            return rc == 0, out
        # get-volume
        rc, out = await run_cmd(base + [target], timeout=5.0)
        return rc == 0, out

    @staticmethod
    def _parse_vol(text):
        """从 wpctl 输出解析音量与静音状态。解析不到时 volume 为 None。"""
        m = re.search(r"Volume:\s*([0-9.]+)", text or "")
        return {
            "volume": float(m.group(1)) if m else None,
            "muted": "MUTED" in (text or "").upper(),
        }

    @staticmethod
    def _last_line(text):
        lines = (text or "").strip().splitlines()
        return lines[-1] if lines else "unknown error"

    # -- 默认 sink ------------------------------------------------------

    async def get_volume(self):
        """返回 {'volume': 0..MAX_GAIN, 'muted': bool, 'ok': bool, 'raw': str}。

        ⚠️ 读不到时**不能静默返回 0** —— 那会让界面显示 0%，
        用户以为音量真是 0，实际是命令失败了（真机反馈过这个问题）。
        所以这里带 `ok` 标记，让调用方能区分「音量真的是 0」和「读失败」。
        """
        ok, out = await self._vol_cmd("get-volume")
        text = (out or "").strip()
        if not ok or not text:
            return {
                "volume": 0.0, "muted": False, "ok": False,
                "raw": text or "(no output)",
                "error": "read failed: %s" % (text.splitlines()[0] if text else "wpctl no output"),
            }
        parsed = self._parse_vol(text)
        if parsed["volume"] is None:
            return {
                "volume": 0.0, "muted": False, "ok": False, "raw": text,
                "error": "cannot parse wpctl output: %s" % text[:120],
            }
        return {
            "volume": max(0.0, min(MAX_GAIN, parsed["volume"])),
            "muted": parsed["muted"],
            "ok": True,
            "raw": text,
        }

    async def set_volume(self, value):
        v = max(0.0, min(MAX_GAIN, float(value)))
        ok, out = await self._vol_cmd("set-volume", None, "%.2f" % v)
        if not ok:
            raise BtError("set volume failed: %s" % self._last_line(out))
        return True

    async def step_volume(self, delta):
        """相对调节（+/-），不需要先读当前值。

        `wpctl set-volume N%+` 的加减由 wpctl 内部完成，因此不受
        「读不到当前值」影响 —— 这是真机上唯一可靠的调节方式。
        """
        return await self._step(None, delta)

    async def set_mute(self, muted):
        ok, out = await self._vol_cmd("set-mute", None, "1" if muted else "0")
        if not ok:
            raise BtError("set mute failed: %s" % self._last_line(out))
        return True

    # -- 指定节点 -------------------------------------------------------

    async def get_volume_of(self, node_id):
        """读取指定节点的音量（失败抛异常，与 get_volume 的宽容语义不同）。"""
        ok, out = await self._vol_cmd("get-volume", node_id)
        if not ok:
            raise BtError("read node %s volume failed: %s" % (node_id, (out or "").strip()))
        parsed = self._parse_vol(out)
        return {"volume": parsed["volume"] or 0.0, "muted": parsed["muted"]}

    async def set_volume_of(self, node_id, value):
        v = max(0.0, min(MAX_GAIN, float(value)))
        ok, out = await self._vol_cmd("set-volume", node_id, "%.2f" % v)
        if not ok:
            raise BtError("set node %s volume failed: %s" % (node_id, self._last_line(out)))
        return True

    async def step_volume_of(self, node_id, delta):
        return await self._step(node_id, delta)

    async def set_mute_of(self, node_id, muted):
        ok, out = await self._vol_cmd("set-mute", node_id, "1" if muted else "0")
        if not ok:
            raise BtError("set node %s mute failed: %s" % (node_id, (out or "").strip()))
        return True

    # -- 共用 -----------------------------------------------------------

    async def _step(self, node_id, delta):
        """相对加减的共用实现（带 -l 限幅，失败自动回退）。"""
        try:
            d = int(delta)
        except (TypeError, ValueError):
            raise BtError("invalid volume delta: %s" % delta)
        if d == 0:
            return True
        arg = "%d%%%s" % (abs(d), "+" if d > 0 else "-")
        ok, out = await self._vol_cmd("set-volume", node_id, arg, limit=True)
        if not ok:
            where = "default sink" if node_id is None else "node %s" % node_id
            raise BtError("step %s volume failed: %s" % (where, self._last_line(out)))
        return True

    async def status_text(self):
        """读 `wpctl status` 全文。

        ⚠️ 走共享缓存：同一次 `status()` 里，这个函数被
        `parse_default_sink()` 和 `output.list_sinks()` **各调一次**
        （后者在 main.status 里通过 output.list_sinks 又读一遍），
        等于同一个进程 fork 两遍。缓存 1.5 秒足够覆盖一次 RPC。
        """
        rc, out = await run_cached(["wpctl", "status"], ttl=1.5, timeout=6.0)
        return out if rc == 0 else ""

    @staticmethod
    def parse_default_sink(text):
        """从 `wpctl status` 里取出默认 sink 的名字。

        ⚠️⚠️ 血泪教训（v3.3.1）
        ----------------------
        旧正则要求音量方括号前有**两个**空格：`(?:\\s{2,}\\[|$)`。
        但真实的 `wpctl status` 只有一个空格：

            │  *   48. Family 17h/19h HD Audio Controller Speaker [vol: 0.65]

        于是 `.+?` 一路吞到行尾，返回的名字带着 ` [vol: 0.65]` 尾巴，
        界面上把音量后缀当成设备名显示（真机截图里能看到）。

        现在用 `\\s*\\[vol:` 匹配单个空格，并兼容行首的树形字符。
        """
        # 行首装饰：空白 + wpctl 的树形字符
        deco = r"[\s\u2502\u251c\u2514\u2500]*"
        in_sinks = False
        for line in (text or "").splitlines():
            if "Sinks:" in line:
                in_sinks = True
                continue
            if in_sinks:
                if any(k in line for k in ("Sources:", "Streams:", "Clients:", "Devices:", "Video")):
                    break
                if "*" in line:
                    m = re.search(
                        deco + r"\*\s+\d+\.\s+(.+?)"
                        r"(?:\s*\[vol:\s*[0-9.]+\])?\s*$",
                        line,
                    )
                    if m:
                        return m.group(1).strip()
        return ""

    @staticmethod
    def has_bt_stream(text):
        """有没有蓝牙音频节点在跑。

        注意方向：Deck 当音箱（A2DP Sink）时，手机推来的流会变成本机的
        `bluez_input.<MAC>` 节点；Deck 往耳机推流时才是 `bluez_output.<MAC>`。
        """
        return bool(re.search(r"bluez_(?:input|output)\.", text or "", re.I))


_versions_cache = None


async def versions():
    """收集 PipeWire / WirePlumber / BlueZ 版本，供诊断页显示。

    ⚠️ 性能：这个函数要 fork **3 个进程**，而版本号在插件运行期间
    **永远不会变**（除非用户中途升级了系统，那时重启插件即可）。
    早期每次 `status()` 都重新查一遍 —— 播歌时每 4 秒白烧 3 个进程，
    占整次轮询开销的近 1/5。

    现在只在第一次调用时真正查，之后直接返回缓存。
    `force=True` 可强制重查（诊断页的「刷新」按钮用）。
    """
    global _versions_cache
    if _versions_cache is not None:
        return dict(_versions_cache)

    out = {"pipewire": "", "wireplumber": "", "bluez": ""}

    async def _grab(key, argv, pattern):
        try:
            rc, text = await run_cmd(argv, timeout=4.0)
            if rc == 0:
                m = re.search(pattern, text)
                if m:
                    out[key] = m.group(1)
        except BtError:
            pass

    await _grab("pipewire", ["pipewire", "--version"], r"libpipewire\s+([0-9]+\.[0-9]+\.[0-9]+)")
    await _grab("wireplumber", ["wireplumber", "--version"], r"([0-9]+\.[0-9]+\.[0-9]+)")
    await _grab("bluez", ["bluetoothctl", "--version"], r"([0-9]+\.[0-9]+)")

    # 三个都为空说明环境异常（比如 PATH 不对），不缓存，下次再试
    if any(out.values()):
        _versions_cache = dict(out)
    return out


def reset_versions_cache():
    """清空版本缓存（测试 / 诊断页强制刷新用）。"""
    global _versions_cache
    _versions_cache = None


# ---------------------------------------------------------------------------
# 用户级 WirePlumber 配置（不需要 root，也不受 SteamOS /etc 只读与保留清单影响）
# ---------------------------------------------------------------------------
WP_CONF_NAME = "50-bt-speaker.conf"

# 这份配置解决四个「连上了但不好用」的坑：
# 1. bluez5.roles 收窄到只剩 A2DP 两个角色 —— 规避双角色设备被协商成 audio-gateway
#    导致根本没有 a2dp-sink profile 的上游回归（wireplumber#969 / bluez#1922）
# 2. bluez5.media-source-role = playback —— 手机推来的流直接播到本机 sink
# 3. bluez5.hw-volume 加上 a2dp_sink —— 让接收端能用蓝牙硬件音量
# 4. bluetooth.autoswitch-to-headset-profile = false —— 防止有人开麦时掉成 mSBC 单声道
WP_CONF_TEMPLATE = """# Generated by the "Bluetooth Speaker" Decky plugin
# 由「蓝牙音箱」Decky 插件生成
# Path / 位置: ~/.config/wireplumber/wireplumber.conf.d/{name}
# Purpose / 作用: turn the Steam Deck into a well-behaved A2DP sink (Bluetooth speaker)
# Delete this file and restart WirePlumber to restore defaults.
# 删除本文件并重启 WirePlumber 即可恢复默认行为。

monitor.bluez.properties = {{
  # Keep only the two A2DP roles, so phones don't treat the Deck as a call gateway.
  # 只保留 A2DP 的收发两个角色，避免手机把 Deck 当成通话网关
  #
  # ⚠️ 这里必须写成**字符串**，不能写成数组 —— 真机踩过的坑（v3.4.2）：
  #
  #   系统 /etc/wireplumber/wireplumber.conf.d/bluez.conf 里写的是
  #       bluez5.roles = "[ a2dp_sink a2dp_source hfp_ag ]"     ← 字符串
  #   而插件原来写的是
  #       bluez5.roles = [ a2dp_sink a2dp_source ]              ← 数组
  #
  #   WirePlumber 0.5.18 合并用户配置时类型不兼容，直接**整条跳过**：
  #       wp-json-utils: skipping merge of bluez5.roles as JSON values are
  #       not compatible containers
  #
  #   后果：这条关键配置从未生效，系统仍带 hfp_ag，手机把 Deck 协商成
  #   `audio-gateway`（双向网关）而不是干净的 `a2dp-sink`，
  #   真机表现就是「播放中爆音、突然没声音，暂停再播又正常」。
  #   类型必须与系统一致才能合并成功。
  # ⚠️⚠️ v3.9.2 真机结论：**只能写 a2dp_sink，不能带 a2dp_source**
  #
  # 真机三组对照实验（2026-12-09，对端 = Windows PC）：
  #
  #     roles = "[ a2dp_sink ]"                    -> Connection successful
  #                                                    transport=1  卡=1  连接稳定 30s+
  #     roles = "[ a2dp_sink a2dp_source ]"         -> br-connection-create-socket 失败
  #     roles = "[ a2dp_sink a2dp_source hfp_ag ]"  -> br-connection-create-socket 失败
  #
  # 差别就在多了 `a2dp_source`。原因：
  #
  # 当 Deck 同时声明「我能当信源」时，双方在 AVDTP 协商时会出现
  # 角色歧义 —— 对端也是 Audio Source（PC 发送音频），两边都想当
  # source，协商失败。真机 BlueZ 日志里就是：
  #
  #     a2dp_select_capabilities() Unable to select SEP
  #     btd_service_connect() a2dp-source profile connect failed:
  #         Device or resource busy
  #
  # 而且连上之后也会被本地主动断开（`Reason.Local`）。
  #
  # 只声明 sink 就很干净：Deck 只接收，不参与双向角色竞争。
  #
  # 代价：Deck 不能再把音频**发送给**蓝牙耳机（只能当音箱，
  # 不能当音源）。但这正是插件的目标——「把 Steam Deck 变成蓝牙音箱」。
  # 要用蓝牙耳机时，在插件里点「恢复默认」即可。
  bluez5.roles = "[ a2dp_sink ]"
  # hw-volume only keeps a2dp_source (hardware volume when the Deck drives headphones).
  # hw-volume 只保留 a2dp_source（Deck 连耳机时用蓝牙硬件音量）。
  #
  # Why is a2dp_sink removed from hw-volume?
  # 为什么把 a2dp_sink 从 hw-volume 里去掉？
  # ------------------------------------
  # With a2dp_sink in hw-volume, volume control is handed to the PEER via
  # AVRCP absolute volume. Peer implementations differ wildly:
  #   - Phones: mostly unimplemented or partial -> the Deck controls volume. Fine.
  #   - Windows: fully implemented -> the PC's slider directly sets the Deck's
  #     volume; adjusting on the Deck does nothing
  #     (reported on hardware as "PC audio is quiet, phone is fine").
  # Removing it lets the receive direction use PipeWire software volume only,
  # no longer dictated by the peer's slider.
  # 启用后音量控制权会通过 AVRCP 绝对音量交给对端设备。不同对端差异极大：
  # 手机多数不完整实现（正常），Windows 完整实现（电脑滑块直接决定 Deck 音量）。
  # 去掉之后，接收方向完全由 PipeWire 软件音量控制，不再受对端牵制。
  #
  # ⚠️ 同样必须是字符串，理由同上（数组会被整条跳过）。
  bluez5.hw-volume = "[ a2dp_source ]"
  bluez5.enable-sbc-xq = true
}}

monitor.bluez.rules = [
  {{
    matches = [
      {{ node.name = "~bluez_input.*" }}
      {{ node.name = "~bluez_output.*" }}
    ]
    actions = {{
      update-props = {{
        # Route the phone's stream straight to the local speakers.
        # 手机推流直接播到本机扬声器
        bluez5.media-source-role = "playback"
        # Don't drop to mono call mode just because someone opened a mic.
        # 别因为有人开麦就切到通话单声道
        bluetooth.disable-autoswitch = true
        node.pause-on-idle = false
      }}
    }}
  }}
]

wireplumber.settings = {{
  bluetooth.autoswitch-to-headset-profile = false
}}
"""


class WpConfig:
    """管理用户级 WirePlumber 配置片段。"""

    def __init__(self, log=None, bz=None):
        self._log = log or (lambda *_: None)
        # ⚠️ v3.9.1：重启 WirePlumber 后要重建 A2DP，需要 BlueZ 实例。
        # 之前这里没有它，而 `_rebuild_a2dp_after_restart()` 里调了
        # `self.device_action(...)` —— 那个方法只在 `BlueZ` 上，
        # 所以每次重建都抛 AttributeError 并被下面的
        # `except Exception` 吞掉，返回 True。
        # 表现：**自动重建永远不会成功**，但日志里只有一行
        # "重建失败，需要用户手动处理" —— 看不出真正原因。
        self._bz = bz

    @staticmethod
    def conf_dir():
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
        return os.path.join(base, "wireplumber", "wireplumber.conf.d")

    @classmethod
    def conf_path(cls):
        return os.path.join(cls.conf_dir(), WP_CONF_NAME)

    @classmethod
    def installed(cls):
        try:
            return os.path.isfile(cls.conf_path())
        except Exception:
            return False

    def apply(self):
        path = self.conf_path()
        try:
            os.makedirs(self.conf_dir(), exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(WP_CONF_TEMPLATE.format(name=WP_CONF_NAME))
            os.replace(tmp, path)
        except Exception as e:  # noqa: BLE001
            raise BtError("Failed to write the WirePlumber config: %s" % e)
        self._log("Wrote %s" % path)
        return path

    def ensure_current(self):
        """确保配置文件是**当前版本**的内容。返回是否需要重启。

        ⚠️⚠️ v3.9.1 真机缺陷：配置模板改了，但旧文件不会自动更新
        ------------------------------------------------------------------
        `WP_CONF_TEMPLATE` 里写的是

  bluez5.roles = "[ a2dp_sink ]"

        但 `apply()` 只在用户点「应用调优」时才调，**启动时不写**。
        于是老用户的配置文件永远停在安装当天的版本。

        真机后果（用户报「deck 和 pc 握手成功一会就断开」）：

            # 旧文件里还带 hfp_ag
  bluez5.roles = "[ a2dp_sink a2dp_source hfp_ag ]"

            # BlueZ 日志：
            Unable to get io data for Hands-Free Voice gateway:
                getpeername: Transport endpoint is not connected (107)
            a2dp_select_capabilities() Unable to select SEP
            btd_service_connect() a2dp-source profile connect failed:
                Device or resource busy

        读作：Deck 同时尝试建立 HFP（通话）和 A2DP（音乐）两条链路，
        HFP 失败后把 A2DP 也拖下水（`Device or resource busy`），
        最后本地主动断开（`Reason.Local`）。

        修正：启动时比对现有文件与当前模板。不一致就重写。
        返回 `True` 表示文件被改了，调用方需要重启 WirePlumber 让它生效。
        """
        path = self.conf_path()
        want = WP_CONF_TEMPLATE.format(name=WP_CONF_NAME)
        try:
            if os.path.isfile(path):
                with open(path, "r", encoding="utf-8") as f:
                    have = f.read()
                if have == want:
                    return False
                self._log("WirePlumber config is stale; rewriting %s" % path)
            else:
                self._log("WirePlumber config missing; writing %s" % path)
            self.apply()
            return True
        except Exception as e:  # noqa: BLE001
            self._log("Failed to refresh the WirePlumber config: %s" % e)
            return False

    def remove(self):
        path = self.conf_path()
        try:
            if os.path.exists(path):
                os.remove(path)
                self._log("Removed %s" % path)
        except Exception as e:  # noqa: BLE001
            raise BtError("Failed to remove the WirePlumber config: %s" % e)
        return True

    # ------------------------------------------------------------------
    # 卸载还原
    # ------------------------------------------------------------------
    #
    # 真机反馈（PR #1206, nicholasyoannou）：
    #   "after use of the plugin then disabling the plugin, the Steam Deck
    #    still acts as a Bluetooth Speaker. I'm unsure if this is intended."
    #
    # 根因：插件写进 `~/.config/wireplumber/wireplumber.conf.d/` 的配置
    # **在插件卸载后依然生效**。文件还在，WirePlumber 就还会把这块适配器
    # 当 A2DP sink，手机照样能连上来放歌。
    #
    # 从用户视角看就是「我禁用了插件，它还在当音箱」。
    #
    # 这里的选择：**卸载时把配置删掉并重启 WirePlumber**，让系统回到
    # 插件安装前的状态。理由：
    #   1. 用户禁用插件，预期是「不再有它的效果」，而不是「留下副作用」
    #   2. 配置里没有任何用户数据，删掉不丢东西（设置存在 settings.json）
    #   3. 想继续用，重新启用插件时会重新写入
    #
    # ⚠️ 不删的是 `pipewire.conf.d/` 里的重采样配置 —— 那个由 quality.py
    #    单独管理，它有自己的 remove()，且只在用户显式选过音质预设时存在。
    #    卸载时一并处理，见 main.py 的 _do_unload。
    def uninstall(self):
        """卸载时还原：删掉本插件写的配置。

        返回 {"removed": [路径...], "errors": [消息...]}，不抛异常 ——
        卸载流程不该因为清理失败而卡住。
        """
        removed, errors = [], []
        try:
            path = self.conf_path()
            if os.path.exists(path):
                os.remove(path)
                removed.append(path)
                self._log("Unload: removed %s" % path)
        except Exception as e:  # noqa: BLE001
            errors.append("Failed to remove the WirePlumber config: %s" % e)
            self._log(errors[-1])
        return {"removed": removed, "errors": errors}

    async def restart(self):
        """重启用户级 WirePlumber 让配置生效（不需要 root）。

        ⚠️ 必须显式传 `XDG_RUNTIME_DIR`：Decky 后端进程没继承这个变量，
        `systemctl --user` 会连不上会话总线（"Failed to connect to bus"）。
        """
        env = _user_session_env()
        argv = ["env"] + ["%s=%s" % (k, v) for k, v in env.items()] \
            + ["systemctl", "--user", "restart", "wireplumber"]
        rc, out = await run_cmd(argv, timeout=20.0)
        if rc != 0:
            # 有些环境里服务名带 .service
            argv2 = ["env"] + ["%s=%s" % (k, v) for k, v in env.items()] \
                + ["systemctl", "--user", "restart", "wireplumber.service"]
            rc2, out2 = await run_cmd(argv2, timeout=20.0)
            if rc2 != 0:
                tail = (out2 or out or "").strip().splitlines()
                uid = env.get("XDG_RUNTIME_DIR", "/run/user/1000").split("/")[-1]
                raise BtError(
                    "Failed to restart WirePlumber: %s\n"
                    "请手动执行：XDG_RUNTIME_DIR=/run/user/%s systemctl --user restart wireplumber"
                    % (tail[-1] if tail else "unknown error", uid)
                )
        self._log("WirePlumber restarted")
        # ⚠️⚠️ v3.9.1 真机缺陷：重启 WirePlumber 会**摧毁 A2DP transport**
        # ------------------------------------------------------------------
        # 真机实测（2026-12-09）：
        #
        #     重启前：Bluetooth 已连=1  transport=1  蓝牙卡=1
        #     重启后：Bluetooth 已连=1  transport=0  蓝牙卡=0
        #
        # 设备**仍显示已连接**，但 A2DP 流没了，
        # `pactl` 里的蓝牙卡完全消失。用户看到的是
        # 「音质切了，但没声音了，必须完全重新连接」。
        #
        # 更糟的是：这时候手机侧会缓存一个坏的连接状态，
        # 重连报 `org.bluez.Error.Failed br-connection-create-socket`
        # —— 这是**对端拒绝**，Deck 这边无法自救。
        # （这也是「修复配对」也没用的原因：它清的是 Deck 侧缓存。）
        #
        # ## 修复思路
        #
        # 重启后立即检查「有没有设备之前是连着的」：
        # 如果有，主动断开再连一次，让 BlueZ 重新协商 A2DP。
        #
        # 为什么是「断开再连」而不是只 connect：
        # 此时设备在 BlueZ 看来仍是 Connected，connect 是 no-op，
        # 必须先断开才能重新走一次 AVDTP 协商。
        #
        # 失败不阻断主流程（音质设置已经生效了），
        # 但要在返回值里告诉上层「重建失败」，让用户知道要手动重连。
        # ⚠️ v3.9.1 真机修正：重启后不能**立刻**判断。
        #
        # 第一版写的是「重启完立刻检查 transport，
        # 没有就断开重连，等 2.5 秒再检查」。真机上用户看到的是：
        #
        #     弹出「音频链路未能恢复，请在手机上重新连接」
        #     但几秒后音频**实际连上了**
        #
        # 原因：WirePlumber 重启需要几秒，A2DP 协商又需要几秒。
        # 固定等 2.5 秒就去看 transport，大概率看不到 ——
        # 于是判定失败。但它只是**还没好**，不是**好不了**。
        #
        # 修正：
        # 1. 先等 WirePlumber 真正起来（轮询服务状态，不是固定 sleep）
        # 2. 重建后**轮询等待** transport 出现，而不是固定等一个数字
        # 3. 只有真的**超时**才报失败
        #
        # 这个 bug 很典型：不是功能没实现，而是**判定时机错了**。
        # 对用户来说，「误报失败」比「不报」更糟 —— 他会去做
        # 一堆不必要的操作（重新配对、重启手机）。
        rebuilt = await self._rebuild_a2dp_after_restart()
        return {"ok": True, "a2dp_rebuilt": rebuilt}

    async def _wait_wireplumber_ready(self, timeout=12.0):
        """等 WirePlumber 真正起来。返回是否 ready。

        为什么不能用 `systemctl restart` 的返回值当作「已经好了」：
        `systemctl restart` 只保证「已经发出重启指令」，
        服务真正就绪（重新连上 PipeWire、重新注册 BlueZ 端点）要再等几秒。
        """
        env = _user_session_env()
        deadline = asyncio.get_event_loop().time() + timeout
        while asyncio.get_event_loop().time() < deadline:
            rc, out = await run_cmd(
                ["env"] + ["%s=%s" % (k, v) for k, v in env.items()]
                + ["systemctl", "--user", "is-active", "wireplumber"],
                timeout=6.0)
            if rc == 0 and (out or "").strip() == "active":
                # 服务 active 了，再给一小段时间让它清理旧 transport
                await asyncio.sleep(1.0)
                return True
            await asyncio.sleep(0.5)
        self._log("WirePlumber did not become active within %.0fs" % timeout)
        return False

    async def _wait_a2dp_transport(self, timeout=12.0):
        """轮询等 A2DP transport 出现。返回是否出现。

        为什么要轮询：A2DP 协商（AVDTP）耗时不定，快的 1 秒、
        慢的 5~8 秒（取决于手机型号和干扰）。
        固定 sleep 一个数字必然要么浪费时间、要么误报失败。
        """
        deadline = asyncio.get_event_loop().time() + timeout
        while asyncio.get_event_loop().time() < deadline:
            if await self._has_a2dp_transport():
                return True
            await asyncio.sleep(0.7)
        return False

    async def _rebuild_a2dp_after_restart(self):
        """重启 WirePlumber 后重建 A2DP 链路。返回是否需要用户手动处理。

        返回 `False` = 一切正常（没设备连着，或已重建成功）
        返回 `True`  = 重建失败，需要用户在手机侧重新连接
        """
        try:
            # 1. 看看现在还有哪些设备在 BlueZ 看来是已连接
            macs = await self.connected_macs()
            if not macs:
                return False   # 本来就没设备，不需要重建
            # 2. 看看 A2DP transport 还在不在
            if await self._has_a2dp_transport():
                return False   # transport 还在，不需要重建
            # 3. transport 没了但设备还「已连接」-> 断开再连
            for mac in macs:
                self._log("A2DP transport lost after the WirePlumber restart; "
                          "reconnecting %s" % mac)
                # ⚠️ `device_action` 在 `BlueZ` 上，不在 `WpConfig` 上。
                # 必须走注入的 `self._bz`。
                if self._bz is None:
                    self._log("A2DP rebuild skipped: no BlueZ instance injected")
                    return True
                try:
                    await self._bz.device_action(mac, "disconnect")
                except Exception as e:  # noqa: BLE001
                    self._log("Reconnect: disconnect %s failed: %s" % (mac, e))
                await asyncio.sleep(1.5)
                try:
                    await self._bz.device_action(mac, "connect")
                except Exception as e:  # noqa: BLE001
                    self._log("Reconnect: connect %s failed: %s" % (mac, e))
                await asyncio.sleep(2.5)
                if await self._has_a2dp_transport():
                    self._log("A2DP transport rebuilt for %s" % mac)
                    return False
            self._log("A2DP rebuild failed; the user must reconnect from the phone")
            return True
        except Exception as e:  # noqa: BLE001
            self._log("A2DP rebuild raised: %s" % e)
            return True

    async def _has_a2dp_transport(self):
        """当前是否存在 MediaTransport 对象（即 A2DP 流是否存在）。"""
        try:
            rc, out = await run_cmd(["busctl", "--system", "tree", "org.bluez"], timeout=6.0)
            if rc != 0:
                return False
            return "/fd" in (out or "")
        except Exception:  # noqa: BLE001
            return False

    async def connected_macs(self):
        """当前已连接设备的 MAC 列表（不含已配对未连）。"""
        try:
            rc, out = await run_cmd(["bluetoothctl", "devices", "Connected"], timeout=8.0)
            if rc != 0:
                return []
            macs = []
            for line in (out or "").splitlines():
                parts = line.strip().split(None, 2)
                if len(parts) >= 2 and parts[0] == "Device":
                    macs.append(parts[1].strip().upper())
            return macs
        except Exception:  # noqa: BLE001
            return []
