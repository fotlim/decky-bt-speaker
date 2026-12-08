"""屏幕息屏 / 唤醒（当蓝牙音箱时省电、避免烧屏）。

设计要点
--------
**v3.4.0 起：真关屏（Gamescope display_sleep）**

真机实测（Steam Deck LCD，SteamOS 3.9.5）确认：Gamescope 的
`display_sleep` 请求能让内屏真正停止输出 —— `dpms` 从 `On` 变 `Off`、
`enabled` 从 `enabled` 变 `disabled`，背光熄灭，恢复后一切正常。
实现见 `gamescope.py`。

**旧的降亮度方案（保留为降级路径）**

在真机上确认的事实（避免重复踩坑）：

- `brightness = 0` 会被内核**钳制**到最小值，屏幕仍微微发亮
- `bl_power` 是 `-r--r--r-- root root`（0444），deck 用户写不了
- 而且**即使 `sudo chmod a+w bl_power` 之后写进去，驱动也完全不理**

所以当 Gamescope 不可用时（桌面模式 / 私有协议变动的未来版本），
本模块退回「把背光尽力调到最低」，由前端 `DimOverlay` 的黑遮罩补足。

**为什么不用 `xset dpms force off`？**
Deck 跑在 gamescope（Wayland 合成器）上，X11 的 DPMS 命令对它无效。

**安全边界（最关键的部分）**
关屏之后如果唤醒失败，用户只能硬重启。所以做了三重保护：

1. **超时兜底**：息屏后最多 `MAX_DIM_SECONDS`（默认 5 分钟）自动恢复，
   即使所有输入监听都失效也不会永久黑屏
2. **任何输入立即恢复**：监听输入设备事件 + 前台轮询（双保险）
3. **异常自愈**：插件卸载 / 进程退出时一定会把屏幕恢复

恢复值是**息屏前实测的亮度**，不是硬编码，所以不会改变用户原有亮度设置。
"""

import asyncio
import os
import re

import gamescope
from btutil import BtError, run_cmd, which

# 息屏的兜底策略（v3.4.1 重写）
# ------------------------------
# 旧版只有一个写死的 `MAX_DIM_SECONDS = 300`：不管有没有在放歌，5 分钟就
# 强制恢复屏幕。真机反馈「点息屏后 5~10 分钟自己又亮了」就是它干的 ——
# 而且后端 `dimsession._guard()` 和前端 `Speaker.tsx` 的 `dimTimer`
# **各自都会在 5 分钟触发一次**，等于双保险变成了双误伤。
#
# 「当音箱」这个场景的本质是：**用户不再碰 Deck，但音频一直在流**。
# 所以正确的判据不是「息屏了多久」，而是「**多久没有音频了**」：
#
#   - 有音频在播  → 一直保持息屏，不受时间限制
#   - 没音频超过 IDLE_RESTORE_SECONDS → 自动恢复（防止用户被困黑屏）
#   - 无论如何不超过 MAX_DIM_SECONDS（绝对上限，防止极端情况）
#
# 真正的救命路径始终是「任何输入立即恢复」（见 DimOverlay），
# 定时器只是它失效时的最后一道网。

# 没有音频后多久自动恢复屏幕（秒）。这是「防被困黑屏」的实际判据。
IDLE_RESTORE_SECONDS = 300

# 绝对上限（秒）：即使音频一直在播，也最多息屏这么久。
# 12 小时足够覆盖「放一整晚」的场景，同时避免遗忘后永久黑屏。
MAX_DIM_SECONDS = 12 * 3600

# 兼容旧代码 / 前端的字段名：以前 `max_seconds` 表示「5 分钟强制恢复」，
# 现在它表示绝对上限。前端不再用它做定时器（见 Speaker.tsx）。
LEGACY_DIM_SECONDS = IDLE_RESTORE_SECONDS

# SteamOS 的 polkit 写入助手（无需 root 密码）
PRIV_WRITE = "/usr/bin/steamos-polkit-helpers/steamos-priv-write"

# 背光设备候选路径（不同机型/内核版本名字不同）
_BACKLIGHT_GLOBS = (
    "/sys/class/backlight/amdgpu_bl0",   # Deck LCD / OLED 常见
    "/sys/class/backlight/amdgpu_bl1",   # 外接屏时可能变号
    "/sys/class/backlight/acpi_video0",  # 兜底
    "/sys/class/backlight/intel_backlight",
)


def find_backlight():
    """找可用的背光设备目录，返回路径或 None。"""
    for p in _BACKLIGHT_GLOBS:
        if os.path.isdir(p) and os.path.exists(os.path.join(p, "brightness")):
            return p
    # 兜底：扫一遍
    try:
        base = "/sys/class/backlight"
        for name in sorted(os.listdir(base)):
            d = os.path.join(base, name)
            if os.path.exists(os.path.join(d, "brightness")):
                return d
    except OSError:
        pass
    return None


def read_bl_power(dev=None):
    """读背光电源状态。返回 (bl_power, supported)。

    `bl_power` 是**真正切断背光电源**的开关（0=开，1=关，部分驱动 4=FB_BLANK_POWERDOWN）。
    这和 `brightness` 完全不同：
      - `brightness = 0` 只是把调光值调到最低，很多驱动会**钳制到最小值**，
        屏幕仍然微微发亮（真机反馈「很低亮度但还能看到头像」就是这个）
      - `bl_power = 1` 直接关掉背光电源，屏幕彻底黑

    返回 supported=False 表示该设备没有 bl_power 节点。
    """
    dev = dev or find_backlight()
    if not dev:
        return None, False
    p = os.path.join(dev, "bl_power")
    if not os.path.exists(p):
        return None, False
    try:
        with open(p, "r") as f:
            return int((f.read() or "0").strip()), True
    except (OSError, ValueError):
        return None, True


def _safe_sysfs_path(p):
    """只允许操作 /sys/class/backlight 下的路径（防注入）。"""
    if not p:
        return False
    return p.startswith("/sys/class/backlight/") and ".." not in p


async def _sudo_write(path, value):
    """用 `sudo -n`（无密码模式）写 sysfs。失败返回 False。

    为什么还需要这条路径？
    --------------------
    `bl_power` 的权限是 **0444（root 只读）**，deck 用户写不了
    （真机实测：`-r--r--r-- root root bl_power`，写入报「权限不够」）。
    而 SteamOS 的 `steamos-priv-write` 助手只把 `brightness` 加进了
    白名单，**不包括 bl_power**，所以走 polkit 也不行。

    ⚠️ 但请注意：**即使这里成功了，这台 Deck 的驱动也不会真的关屏**。
    用户实测确认 `sudo chmod a+w bl_power` + `echo 1 > bl_power` 之后
    屏幕依然亮着。所以 `write_bl_power` 成功只代表「写进去了」，
    不代表「背光关了」—— 真正的关屏靠上层黑遮罩。这条路径留着是因为
    在别的机型 / 内核版本上它确实有效，且成本极低。
    """
    if not _safe_sysfs_path(path):
        return False
    try:
        rc, out = await run_cmd(
            ["sudo", "-n", "sh", "-c", 'printf "%s" "$1" > "$2"', "_", str(value), path],
            timeout=10.0,
        )
        return rc == 0
    except BtError:
        return False


async def write_bl_power(on, dev=None):
    """开关背光电源，返回 (ok, method)。

    `on=False` 表示切断背光（真正黑屏）。依次尝试：
      1. 直接写（多数机型 bl_power 是 0444，会失败）
      2. `sudo -n` 写入（有免密 sudo 时成功）
      3. 失败则返回 False，由上层降级到 brightness=0
    """
    dev = dev or find_backlight()
    if not dev:
        return False, "no-device"
    p = os.path.join(dev, "bl_power")
    if not os.path.exists(p):
        return False, "no-node"

    want = "0" if on else "1"

    # 1. 直接写
    if _writable(p):
        try:
            with open(p, "w") as f:
                f.write(want)
            return True, "direct"
        except OSError:
            pass

    # 2. sudo -n
    if await _sudo_write(p, want):
        return True, "sudo"

    return False, "read-only"


def read_brightness(dev=None):
    """读当前亮度与最大亮度，返回 (cur, max) 或 (None, None)。"""
    dev = dev or find_backlight()
    if not dev:
        return None, None
    try:
        with open(os.path.join(dev, "brightness"), "r") as f:
            cur = int((f.read() or "0").strip())
        with open(os.path.join(dev, "max_brightness"), "r") as f:
            mx = int((f.read() or "0").strip())
        return cur, mx
    except (OSError, ValueError):
        return None, None


def _writable(path):
    """当前用户能否直接写这个文件。"""
    try:
        return os.access(path, os.W_OK)
    except OSError:
        return False


async def write_brightness(value, dev=None):
    """写背光值，**写完回读验证**。

    为什么要回读？
    ------------
    内核/驱动可能把过小的值钳制掉。ArchWiki 提到 systemd-backlight 会把
    亮度钳到「至少 1 或最大值的 5%」；部分驱动对直接写 sysfs 也会做类似处理。
    只写不验证的话，用户会看到「点了息屏但屏幕还亮着」—— 正是真机反馈的问题。

    返回实际生效的亮度值（int）。如果和请求值不一致，说明被钳制了。
    """
    dev = dev or find_backlight()
    if not dev:
        raise BtError("No backlight device found (nothing usable under /sys/class/backlight)")

    path = os.path.join(dev, "brightness")
    want = int(value)

    # 1. 能直接写就直接写（最快，零进程开销）
    wrote = False
    if _writable(path):
        try:
            with open(path, "w") as f:
                f.write(str(want))
            wrote = True
        except OSError:
            wrote = False

    # 2. 走 SteamOS 的 polkit 助手
    if not wrote:
        if not os.path.exists(PRIV_WRITE):
            raise BtError(
                "No permission to write the backlight, and the steamos-priv-write helper was not found.\n"
                "You can run this once manually:\n  sudo chmod a+w %s" % path
            )
        rc, out = await run_cmd([PRIV_WRITE, path, str(want)], timeout=12.0)
        if rc != 0:
            raise BtError(
                "Writing the backlight was denied (steamos-priv-write returned %d)." % rc
            )

    # 3. 回读验证
    got, mx = read_brightness(dev)
    return got if got is not None else want


def diagnose():
    """息屏能力诊断：把每个环节的真实结果都报出来。

    用户在真机上遇到「点了没反应」时，这个函数能直接定位是哪一环断了：
    没有背光设备 / 没有写权限 / 没有 polkit 助手 / 写了但被钳制。
    """
    dev = find_backlight()
    info = {
        "backlight_dev": dev or "",
        "brightness_path": (os.path.join(dev, "brightness") if dev else ""),
        "writable": False,
        "bl_power_path": (os.path.join(dev, "bl_power") if dev else ""),
        "bl_power_supported": False,
        "bl_power_writable": False,
        "bl_power": None,
        "priv_write_exists": os.path.exists(PRIV_WRITE),
        "priv_write_path": PRIV_WRITE,
        "current": None,
        "max": None,
        "available": False,
        "candidates": [],
    }
    if dev:
        path = os.path.join(dev, "brightness")
        info["writable"] = _writable(path)
        cur, mx = read_brightness(dev)
        info["current"] = cur
        info["max"] = mx
        bp, bp_ok = read_bl_power(dev)
        info["bl_power"] = bp
        info["bl_power_supported"] = bp_ok
        info["bl_power_writable"] = _writable(os.path.join(dev, "bl_power"))
    # 列出所有候选设备（排查「选错设备」的情况）
    try:
        base = "/sys/class/backlight"
        for name in sorted(os.listdir(base)):
            d = os.path.join(base, name)
            p = os.path.join(d, "brightness")
            if os.path.exists(p):
                c, m = read_brightness(d)
                info["candidates"].append({
                    "name": name, "current": c, "max": m,
                    "writable": _writable(p),
                })
    except OSError:
        pass
    info["available"] = bool(dev) and (info["writable"] or info["priv_write_exists"])
    # ⚠️ 不再提供 can_turn_off / manual_command。
    #
    # 早期这里会算「bl_power 可写吗」，不可写就让用户去 sudo chmod a+w。
    # 真机实测证明这条路在这台 Deck 上**完全无效** —— chmod 之后写进去，
    # 驱动也照样不关屏。给用户一条「照着做也没用」的指引比不给更糟，
    # 所以这里只汇报事实，把「关屏靠遮罩」写在上面几个字段里。
    return info


def available():
    """当前环境能不能息屏（有背光设备 + 有写入途径）。"""
    dev = find_backlight()
    if not dev:
        return False
    path = os.path.join(dev, "brightness")
    return _writable(path) or os.path.exists(PRIV_WRITE)


class Dimmer:
    """息屏 / 恢复的状态机。

    关键不变量：
      - `dim()` 之前一定先记住原亮度，`restore()` 一定恢复到那个值
      - 无论走哪条退出路径（用户唤醒 / 超时 / 插件卸载），都会恢复
      - 重复调用 `dim()` 不会把「0」当成原亮度记下来
    """

    def __init__(self, log=None):
        self._log = log or (lambda *_: None)
        self.dimmed = False
        self._saved = None      # 息屏前的亮度
        self._dev = None
        self._since = 0.0
        self._task = None
        self._bl_power_cut = False   # 是否用了 bl_power 切断背光电源
        self._panel_off = False      # 是否真的关掉了内屏输出（Gamescope）
        self._panel_connector = ""   # 关掉的是哪块屏（诊断用）
        self._last_audio_at = 0.0    # 最后一次观测到音频的时间（v3.4.1）

    def status(self):
        cur, mx = read_brightness()
        bp, bp_ok = read_bl_power()
        return {
            "available": available(),
            "dimmed": self.dimmed,
            "current": cur,
            "max": mx,
            "saved": self._saved,
            "path": find_backlight() or "",
            "bl_power": bp,
            "bl_power_supported": bp_ok,
            # v3.4.0：真关屏状态
            "panel_off": self._panel_off,
            "panel_connector": self._panel_connector,
            "gamescope_available": gamescope.available(),
        }

    async def dim(self):
        """息屏。

        **第一优先：真关屏（Gamescope `display_sleep`）。**
        真机验证能让内屏 `dpms=Off` / `enabled=disabled`，背光熄灭。

        关屏失败时降级到「背光调到最低」，由前端黑遮罩补足 ——
        这条老路**不是真关屏**，只是尽力省电，所以结果里如实标注。

        返回 dict：
          {"ok": bool, "panel_off": bool, "backlight_off": bool,
           "actual": int, "method": str, "reason": str}

        ⚠️ **`backlight_off=False` 且 `panel_off=False` 不是故障。**
        真机上已证明 Deck 的 `bl_power` 是 root 只读，且即使 chmod 后
        写进去驱动也完全不理；`brightness=0` 会被内核钳制到最小值。
        """
        if self.dimmed:
            return {"ok": True, "panel_off": self._panel_off,
                    "backlight_off": self._panel_off,
                    "actual": 0, "method": "already", "reason": "already dimmed"}

        dev = find_backlight()
        cur, mx = read_brightness(dev) if dev else (None, None)
        # 记住原亮度（即使走真关屏也要记：降级路径和恢复都用得上）
        if dev and cur is not None:
            self._saved = cur if cur > 0 else max(1, (mx or 100) // 4)
            self._dev = dev

        # ---- 1. 先试真关屏 -------------------------------------------
        loop = asyncio.get_event_loop()
        try:
            panel = await loop.run_in_executor(None, gamescope.sleep_panel)
        except Exception as e:  # noqa: BLE001
            panel = {"ok": False, "error": str(e)}

        if panel.get("ok"):
            self.dimmed = True
            self._panel_off = True
            self._panel_connector = panel.get("connector", "")
            self._bl_power_cut = False
            self._since = asyncio.get_event_loop().time()
            self._last_audio_at = self._since
            self._log("Screen off: internal panel sleep requested via Gamescope "
                      "(connector %s)" % (self._panel_connector or "unknown"))
            return {
                "ok": True,
                "panel_off": True,
                "backlight_off": True,
                "actual": 0,
                "saved": self._saved,
                "max": mx,
                "method": "gamescope",
                "connector": self._panel_connector,
                "hint": "",
                "reason": "",
            }

        # ---- 2. 降级：压亮度（不是真关屏） ---------------------------
        panel_error = panel.get("error", "")
        self._log("Gamescope panel sleep unavailable (%s); falling back to the "
                  "lowest backlight" % (panel_error or "unknown"))

        if not dev:
            return {"ok": False, "panel_off": False, "backlight_off": False,
                    "actual": -1, "method": "none",
                    "reason": "no backlight device and no Gamescope panel control",
                    "panel_error": panel_error}

        if cur is None:
            return {"ok": False, "panel_off": False, "backlight_off": False,
                    "actual": -1, "method": "none",
                    "reason": "cannot read current brightness",
                    "panel_error": panel_error}

        # 优先尝试 bl_power（在部分机型/内核版本上确实能真正切断背光电源）。
        # 失败很正常 —— 见上面 docstring，Deck 的驱动不理这个节点。
        power_cut, method = await write_bl_power(False, dev)

        if power_cut:
            actual = 0
            off = True
        else:
            # bl_power 不可用（权限不足 / 驱动忽略），降级到 brightness=0。
            try:
                actual = await write_brightness(0, dev)
            except BtError as e:
                self._saved = None
                return {"ok": False, "panel_off": False, "backlight_off": False,
                        "actual": cur, "reason": str(e), "method": "failed",
                        "panel_error": panel_error}
            off = (actual == 0)

        self.dimmed = True
        self._bl_power_cut = power_cut
        self._panel_off = False
        self._since = asyncio.get_event_loop().time()
        self._last_audio_at = self._since
        self._log("Screen off (fallback): original brightness %s/%s, bl_power=%s(%s), "
                  "measured brightness %s (backlight fully off=%s)"
                  % (self._saved, mx, "cut off" if power_cut else "not cut off",
                     method, actual, off))
        return {
            "ok": True,
            "panel_off": False,
            "backlight_off": off,
            "actual": actual,
            "saved": self._saved,
            "max": mx,
            "method": method if power_cut else "brightness",
            "hint": "",
            "panel_error": panel_error,
            "reason": ("Gamescope panel control is unavailable, so the display is "
                       "only dimmed; a black overlay covers it"),
        }

    async def restore(self, reason=""):
        """恢复显示。

        顺序很重要：
          1. 先让 Gamescope 唤醒内屏（真关屏路径）
          2. 再恢复 bl_power 电源
          3. 最后设回亮度

        反过来的话，屏幕还关着时写亮度可能不生效。
        """
        if not self.dimmed:
            return {"ok": True, "actual": -1, "reason": "not dimmed"}

        loop = asyncio.get_event_loop()

        # 1. 唤醒内屏（当初走的是真关屏路径才需要）
        if self._panel_off:
            try:
                woken = await loop.run_in_executor(None, gamescope.wake_panel)
                if not woken.get("ok"):
                    self._log("Failed to wake the internal panel: %s"
                              % woken.get("error", ""))
                else:
                    self._log("Internal panel woken via Gamescope")
            except Exception as e:  # noqa: BLE001
                self._log("Failed to wake the internal panel: %s" % e)

        # 2. 恢复背光
        target = self._saved or 1
        result = {"ok": False, "actual": -1, "reason": ""}
        try:
            if getattr(self, "_bl_power_cut", False):
                await write_bl_power(True, self._dev)
            actual = await write_brightness(target, self._dev)
            result = {"ok": actual == target, "actual": actual,
                      "reason": "" if actual == target else "clamped"}
            self._log("Restoring the display%s: target %s, measured %s"
                      % (("（" + reason + "）") if reason else "", target, actual))
        except BtError as e:
            result = {"ok": False, "actual": -1, "reason": str(e)}
            self._log("Failed to restore the display: %s" % e)
        finally:
            self.dimmed = False
            self._saved = None
            self._bl_power_cut = False
            self._panel_off = False
            self._panel_connector = ""
            self._last_audio_at = 0.0
        return result

    def elapsed(self):
        """已息屏多少秒。"""
        if not self.dimmed:
            return 0.0
        try:
            return asyncio.get_event_loop().time() - self._since
        except RuntimeError:
            return 0.0

    def note_audio(self, playing):
        """记录一次「音频是否在播」的观测（由 guard 每轮调用）。

        为什么需要它？
        --------------
        旧版只用「息屏了多久」判断该不该恢复，结果「当音箱」时 5 分钟就被
        强制点亮。真正该看的是「**多久没有音频了**」：只要还在放歌，
        用户就是想一直当音箱。

        这里只更新时间戳，不判断要不要恢复 —— 判断放在 `idle_elapsed()` /
        `timed_out()` 里，保持单一职责，也方便测试。
        """
        now = asyncio.get_event_loop().time() if self.dimmed else 0.0
        if not self.dimmed:
            return
        if playing:
            self._last_audio_at = now
        elif self._last_audio_at == 0.0:
            # 息屏开始时就没在播：从这一刻开始计时，而不是从 0 开始算
            self._last_audio_at = self._since

    def idle_elapsed(self):
        """距离最后一次观测到音频，过了多少秒。

        息屏开始时若没有音频，从息屏那一刻算起。
        """
        if not self.dimmed:
            return 0.0
        try:
            now = asyncio.get_event_loop().time()
        except RuntimeError:
            return 0.0
        base = self._last_audio_at or self._since
        return max(0.0, now - base)

    def timed_out(self):
        """是否该自动恢复了。

        两个条件**任一**满足：
          1. 已经没有音频超过 `IDLE_RESTORE_SECONDS`（默认 5 分钟）
             —— 用户大概不在听了，恢复屏幕防止被困黑屏
          2. 息屏总时长超过 `MAX_DIM_SECONDS`（12 小时绝对上限）

        ⚠️ 有音频在播时**不会**因为「息屏太久」而恢复 —— 这正是
        v3.4.1 修的 bug（旧版 5 分钟无条件恢复，导致「当音箱」自动亮屏）。
        """
        if not self.dimmed:
            return False
        if self.elapsed() > MAX_DIM_SECONDS:
            return True
        return self.idle_elapsed() > IDLE_RESTORE_SECONDS

    def timeout_reason(self):
        """`timed_out()` 为真时，说明是哪一条触发的（写日志 / 排查用）。"""
        if not self.dimmed:
            return ""
        if self.elapsed() > MAX_DIM_SECONDS:
            return "max duration reached"
        if self.idle_elapsed() > IDLE_RESTORE_SECONDS:
            return "no audio for %d s" % IDLE_RESTORE_SECONDS
        return ""


def parse_input_events(text):
    """从 `libinput debug-events` 或 `/dev/input` 输出里判断有没有用户输入。

    这里只做保守判断：只要出现任何按键 / 触摸 / 摇杆事件就算有输入。
    返回 True 表示「有输入」。
    """
    if not text:
        return False
    # libinput debug-events 的事件行形如：
    #   event4   KEYBOARD_KEY  +0.123s  KEY_VOLUMEUP (114) pressed
    #   event5   POINTER_MOTION +0.456s  1.23/0.00
    for ln in str(text).splitlines():
        low = ln.lower()
        for kw in ("keyboard_key", "pointer_button", "pointer_motion",
                   "touch_down", "touch_up", "touch_motion",
                   "gesture_", "switch_toggle", "tablet_tool"):
            if kw in low:
                return True
    return False
