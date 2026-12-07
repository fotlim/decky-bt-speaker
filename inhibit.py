"""息屏期间阻止系统自动休眠（否则蓝牙会断）。

为什么必须要有这个模块？
----------------------
真机反馈：「息屏后蓝牙就会自动断连，疑似进入休眠状态」—— 不是疑似，就是。

SteamOS 的 Steam 客户端有**自己的**空闲计时器（设置 > 电源 > 闲置后休眠），
到点后它会调用 logind 的 `Suspend()`。而「息屏当音箱」的使用姿势恰好是
「用户不再碰 Deck」—— 计时器照常走完，整机进入 S3，蓝牙适配器随 PCI/USB
一起挂起，对端（手机 / 电脑）看到的就是「放着放着就断了」。

只改背光、只叠黑遮罩都拦不住：那是**系统级休眠**，跟显示子系统无关。

两条路，一条已废
---------------
**旧方案（v3.3.x，已证明不可用）**：`systemd-inhibit --what=idle:sleep
--mode=block`。`block` 类型的锁要 polkit 授权，而默认策略只授予**登录会话内**
的进程；Decky 插件后端不在会话里，所以必然被拒。真机实测原文：

    Failed to inhibit: Access denied as the requested operation requires
    interactive authentication.

这正是用户报的 `screen failed to inhibit: access denied`。换措辞治不了根。

**新方案（v3.4.0 起）**：调用 Steam 自己在会话总线上提供的
`org.freedesktop.ScreenSaver.Inhibit`，拿一个 cookie。

    方法：org.freedesktop.ScreenSaver.Inhibit(ss) -> u
    释放：org.freedesktop.ScreenSaver.UnInhibit(u)

真机实测（Steam Deck LCD / SteamOS 3.9.5 / 电池供电 / 普通用户）：

    ============================  ==================================
    条件                          结果
    ============================  ==================================
    不持 cookie（对照）            294 秒自动变暗，15 分钟自动休眠
    Valve 低功耗句柄               仍按 15 分钟休眠，拦不住
    logind block 锁                Access denied
    持 Steam cookie 17 分钟        不变暗、不休眠、音频全程 running
    持 cookie 时手动挂起           仍被允许（BlockInhibited 为空）
    ============================  ==================================

为什么必须「一直连着」
--------------------
cookie 的生命周期等于**申请它的那条 D-Bus 连接**的生命周期。连接一断，
Steam 立刻回收 cookie。所以 `busctl` / `dbus-send` 这种一次性调用**必然无效**
（命令退出即断开）。本模块因此用 `dbusmini` 自己持有一条长连接。

为什么不用 logind 锁了？
--------------------
不是「不想」，是**拿不到**：真机实测普通用户调用必定被 polkit 拒绝。
保留 `LogindInhibitor` 只为兼容旧配置与诊断页显示，默认不再使用。

安全边界
--------
**绝不**抑制电源键 / 合盖：`ScreenSaver.Inhibit` 本来就只管「空闲」，
不碰 `handle-power-key` / `handle-lid-switch`，用户按电源键照常休眠。
"""

import asyncio
import os
import time

import dbusmini
from btutil import _user_session_env, run_cmd, which

# 要抑制的动作（仅用于旧 logind 方案的参数展示与诊断）
DEFAULT_WHAT = "idle:sleep"

# 说明文字（会显示在 Steam / 系统里，方便用户自查）
WHO = "Bluetooth Speaker (Decky Loader)"
WHY = "Deck is acting as a Bluetooth speaker; suspending would drop the audio link"

# 拉起后等这么久看它有没有立刻失败（旧 logind 方案用）
START_PROBE_SEC = 0.6

# Steam 的会话总线服务名与对象路径
SS_SERVICE = "org.freedesktop.ScreenSaver"
SS_PATH = "/ScreenSaver"
SS_IFACE = "org.freedesktop.ScreenSaver"

# 权限被拒时的用户可读说明（旧方案失败时用，保留以兼容诊断页）
PERMISSION_DENIED_HINT = (
    "The Deck can still suspend on idle, which would drop the audio link. "
    "The system refused the auto-suspend lock: a Decky plugin runs outside the "
    "login session, so polkit denies it. This build falls back to Steam's own "
    "idle inhibition when available; otherwise raise or disable \"sleep after "
    "idle\" in Steam > Settings > Power while using the Deck as a speaker."
)


def _explain_failure(detail):
    """把原始 stderr 翻译成用户能看懂的一句话。"""
    low = (detail or "").lower()
    if "access denied" in low or "not authorized" in low or "interactive authentication" in low:
        return PERMISSION_DENIED_HINT
    if "not found" in low:
        return ("The auto-suspend lock could not be taken, so the Deck can still "
                "suspend on idle. Raise or disable \"sleep after idle\" in "
                "Steam > Settings > Power.")
    if not detail:
        return ("The auto-suspend lock could not be taken, so the Deck can still "
                "suspend on idle. Raise or disable \"sleep after idle\" in "
                "Steam > Settings > Power.")
    return ("The auto-suspend lock could not be taken (%s). Raise or disable "
            "\"sleep after idle\" in Steam > Settings > Power if audio drops." % detail)


# ---------------------------------------------------------------------------
# 新方案：Steam 会话抑制 cookie
# ---------------------------------------------------------------------------

class SteamInhibitor:
    """持有一个 Steam 的 `ScreenSaver.Inhibit` cookie。

    关键不变量：
      - `hold()` 幂等：已持有时直接返回成功
      - `release()` 幂等：没持有时返回 `was_held=False`
      - 连接是**长连接**，必须由本对象持有；对象销毁时连接关闭、cookie 自动释放
      - 进程被杀时内核关闭 socket，Steam 同样会回收 cookie —— 不会泄漏
    """

    def __init__(self, log=None):
        self._log = log or (lambda *_: None)
        self._conn = None
        self._cookie = 0
        self._since = 0.0
        self.starts = 0
        self.failures = 0
        self.last_error = ""

    # -- 可用性 ---------------------------------------------------------
    @staticmethod
    def available():
        """Steam 的 ScreenSaver 服务在不在会话总线上。"""
        try:
            conn = dbusmini.connect()
        except dbusmini.DbusError:
            return False
        try:
            conn.call("org.freedesktop.DBus", "/org/freedesktop/DBus",
                      "org.freedesktop.DBus", "NameHasOwner", "s", (SS_SERVICE,))
            return True
        except dbusmini.DbusError:
            return False
        finally:
            conn.close()

    def alive(self):
        return self._conn is not None and not self._conn.closed and self._cookie > 0

    def status(self):
        return {
            "available": self.available(),
            "held": self.alive(),
            "what": "steam-screensaver" if self.alive() else "",
            "cookie": self._cookie if self.alive() else 0,
            "seconds": round(time.time() - self._since, 1) if self.alive() else 0.0,
            "starts": self.starts,
            "failures": self.failures,
            "last_error": self.last_error,
            "mechanism": "steam",
        }

    # -- 生命周期 -------------------------------------------------------
    def _hold_sync(self):
        """同步拿 cookie（在 executor 里跑，避免阻塞事件循环）。"""
        conn = dbusmini.connect()
        try:
            sig, body = conn.call(SS_SERVICE, SS_PATH, SS_IFACE, "Inhibit", "ss",
                                  (WHO, WHY))
            if sig != "u":
                raise dbusmini.DbusError("unexpected reply signature %r" % sig)
            cookie = dbusmini.Reader(body).u32()
            if cookie <= 0:
                raise dbusmini.DbusError("Steam returned cookie 0")
            return conn, cookie
        except Exception:
            conn.close()
            raise

    async def hold(self):
        """获取抑制 cookie。返回 {"ok": bool, "what": str, "error": str}。"""
        if self.alive():
            return {"ok": True, "what": "steam-screensaver", "already": True,
                    "error": "", "cookie": self._cookie, "mechanism": "steam"}

        loop = asyncio.get_event_loop()
        try:
            conn, cookie = await loop.run_in_executor(None, self._hold_sync)
        except dbusmini.DbusError as e:
            self.failures += 1
            self.last_error = str(e)
            self._log("Failed to acquire Steam's idle inhibition: %s" % e)
            return {"ok": False, "what": "", "error": _explain_failure(str(e)),
                    "raw": str(e), "mechanism": "steam"}
        except Exception as e:  # noqa: BLE001
            self.failures += 1
            self.last_error = str(e)
            self._log("Failed to acquire Steam's idle inhibition: %s" % e)
            return {"ok": False, "what": "", "error": _explain_failure(""),
                    "raw": str(e), "mechanism": "steam"}

        self._conn = conn
        self._cookie = cookie
        self._since = time.time()
        self.starts += 1
        self.last_error = ""
        self._log("Acquired Steam's idle inhibition (cookie %d)" % cookie)
        return {"ok": True, "what": "steam-screensaver", "already": False,
                "error": "", "cookie": cookie, "mechanism": "steam"}

    def _release_sync(self):
        conn, cookie = self._conn, self._cookie
        if conn is None:
            return
        try:
            conn.call(SS_SERVICE, SS_PATH, SS_IFACE, "UnInhibit", "u", (cookie,))
        except dbusmini.DbusError:
            # 连接可能已经坏了；关连接同样会让 Steam 回收 cookie
            pass
        finally:
            conn.close()

    async def release(self, reason=""):
        """释放 cookie（并关连接）。"""
        if self._conn is None:
            return {"ok": True, "was_held": False}

        loop = asyncio.get_event_loop()
        try:
            await loop.run_in_executor(None, self._release_sync)
        except Exception as e:  # noqa: BLE001
            self._log("Failed to release Steam's idle inhibition: %s" % e)
        finally:
            cookie, self._cookie = self._cookie, 0
            self._conn = None
            self._since = 0.0
        self._log("Released Steam's idle inhibition (cookie %s)%s"
                  % (cookie, ("（" + reason + "）") if reason else ""))
        return {"ok": True, "was_held": True}


# ---------------------------------------------------------------------------
# 旧方案：logind block 锁（真机证明普通用户拿不到，保留以兼容与诊断）
# ---------------------------------------------------------------------------

class LogindInhibitor:
    """持有 / 释放一个 logind 休眠抑制锁。

    ⚠️ **默认不启用**：真机实测普通用户调用必然被 polkit 拒绝。
    保留它是因为：
      - 诊断页仍要能显示「系统里有哪些锁」
      - 万一将来 Decky 改了运行方式（进入会话），它就能直接工作
    """

    def __init__(self, log=None):
        self._log = log or (lambda *_: None)
        self._proc = None
        self._what = ""
        self._since = 0.0
        self.starts = 0
        self.failures = 0
        self.last_error = ""

    @staticmethod
    def available():
        return which("systemd-inhibit") is not None

    def alive(self):
        return self._proc is not None and self._proc.returncode is None

    def status(self):
        return {
            "available": self.available(),
            "held": self.alive(),
            "what": self._what,
            "seconds": round(time.time() - self._since, 1) if self.alive() else 0.0,
            "starts": self.starts,
            "failures": self.failures,
            "last_error": self.last_error,
            "mechanism": "logind",
        }

    async def hold(self, what=DEFAULT_WHAT):
        if self.alive():
            return {"ok": True, "what": self._what, "already": True, "error": ""}

        exe = which("systemd-inhibit")
        if not exe:
            self.failures += 1
            self.last_error = "systemd-inhibit not found"
            self._log("Failed to inhibit sleep: systemd-inhibit is not available")
            return {"ok": False, "what": "", "error": _explain_failure(""),
                    "raw": self.last_error, "mechanism": "logind"}

        sleeper = which("sleep") or "sleep"
        argv = [exe, "--what=" + what, "--who=" + WHO, "--why=" + WHY,
                "--mode=block", sleeper, "infinity"]

        env = dict(os.environ)
        env.update(_user_session_env())

        try:
            proc = await asyncio.create_subprocess_exec(
                *argv, stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL, env=env)
        except Exception as e:  # noqa: BLE001
            self.failures += 1
            self.last_error = "failed to start systemd-inhibit: %s" % e
            self._log("Failed to inhibit sleep: %s" % self.last_error)
            return {"ok": False, "what": "", "error": _explain_failure(""),
                    "raw": self.last_error, "mechanism": "logind"}

        try:
            await asyncio.wait_for(proc.wait(), START_PROBE_SEC)
            exited = True
        except asyncio.TimeoutError:
            exited = False

        if exited:
            detail = ""
            try:
                rc2, out = await run_cmd(argv[:-1] + ["0"], timeout=6.0)
                detail = (out or "").strip()
            except Exception:  # noqa: BLE001
                pass
            self.failures += 1
            self.last_error = detail or ("systemd-inhibit exited with %s" % proc.returncode)
            self._log("Failed to inhibit sleep (--what=%s): %s" % (what, self.last_error))
            return {"ok": False, "what": "", "error": _explain_failure(self.last_error),
                    "raw": self.last_error, "mechanism": "logind"}

        self._proc = proc
        self._what = what
        self._since = time.time()
        self.starts += 1
        self.last_error = ""
        self._log("Acquired the sleep inhibitor lock (--what=%s)" % what)
        return {"ok": True, "what": what, "already": False, "error": "",
                "mechanism": "logind"}

    async def release(self, reason=""):
        proc = self._proc
        self._proc = None
        self._what = ""
        if proc is None:
            return {"ok": True, "was_held": False}
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass
        self._log("Released the sleep inhibitor lock%s"
                  % (("（" + reason + "）") if reason else ""))
        return {"ok": True, "was_held": True}


# ---------------------------------------------------------------------------
# 组合：优先 Steam，必要时降级到 logind
# ---------------------------------------------------------------------------

class Inhibitor:
    """对上层暴露的统一接口。

    策略：
      1. 优先用 Steam 的 cookie —— 真机证明有效
      2. Steam 不可用时（桌面模式 / Steam 没跑）退到 logind 锁 —— 基本会失败，
         但**失败也要如实汇报**，绝不假装成功
      3. 两条都失败时返回清晰的原因，前端据此提示用户

    为什么保留两条？桌面模式下没有 Steam 的 ScreenSaver 服务，
    那时 logind 锁反而是唯一可能的选项（尽管通常也会被拒）。
    """

    def __init__(self, log=None, prefer_steam=True):
        self._log = log or (lambda *_: None)
        self._steam = SteamInhibitor(log)
        self._logind = LogindInhibitor(log)
        self._prefer_steam = prefer_steam
        self._mechanism = ""
        self.last_error = ""

    # -- 可用性 ---------------------------------------------------------
    @staticmethod
    def available():
        """只要有任意一条路可用就算可用。"""
        return SteamInhibitor.available() or LogindInhibitor.available()

    def alive(self):
        return self._steam.alive() or self._logind.alive()

    @property
    def mechanism(self):
        return self._mechanism

    def status(self):
        st = self._steam.status()
        st["logind"] = self._logind.status()
        st["mechanism"] = self._mechanism
        st["steam_available"] = self._steam.available()
        return st

    # -- 生命周期 -------------------------------------------------------
    async def hold(self, what=DEFAULT_WHAT):
        if self.alive():
            return {"ok": True, "what": self._mechanism, "already": True,
                    "error": "", "mechanism": self._mechanism}

        errors = []

        if self._prefer_steam:
            r = await self._steam.hold()
            if r.get("ok"):
                self._mechanism = "steam"
                self.last_error = ""
                return r
            errors.append("steam: %s" % (r.get("raw") or r.get("error") or ""))

        r2 = await self._logind.hold(what)
        if r2.get("ok"):
            self._mechanism = "logind"
            self.last_error = ""
            return r2
        errors.append("logind: %s" % (r2.get("raw") or r2.get("error") or ""))

        self._mechanism = ""
        self.last_error = "; ".join(e for e in errors if e.strip())
        # 用 Steam 那条的用户可读说明（更贴近真实原因），原始信息放 raw
        user_error = _explain_failure(self.last_error)
        return {"ok": False, "what": "", "error": user_error,
                "raw": self.last_error, "mechanism": ""}

    async def release(self, reason=""):
        steam = await self._steam.release(reason)
        logind = await self._logind.release(reason)
        self._mechanism = ""
        return {"ok": True,
                "was_held": bool(steam.get("was_held") or logind.get("was_held"))}


# ---------------------------------------------------------------------------
# 诊断：把「到底是谁在阻止休眠 / 谁请求了休眠」摆出来
# ---------------------------------------------------------------------------

async def list_inhibitors():
    """`systemd-inhibit --list` 的原始输出（用户在诊断页能看到系统里的锁）。"""
    if not which("systemd-inhibit"):
        return ""
    try:
        rc, out = await run_cmd(["systemd-inhibit", "--list", "--no-pager"], timeout=8.0)
    except Exception:  # noqa: BLE001
        return ""
    return out if rc == 0 else out


async def logind_info():
    """读 logind 的空闲 / 休眠相关属性。

    这几个字段能直接回答「为什么会自己睡」：
      - `IdleAction` / `IdleActionUSec`：logind 自己的空闲动作（本机为 ignore）
      - `IdleHint`：当前是否被认为空闲
      - `PreparingForSleep`：是否正在准备睡眠
      - `BlockInhibited`：当前有哪些 block 类型的锁（持 cookie 时为空 ——
        说明 Steam 的 cookie 不经过 logind，这也是手动挂起仍可用的原因）
    """
    out = {}
    if not which("busctl"):
        return out
    for prop in ("IdleAction", "IdleActionUSec", "IdleHint", "PreparingForSleep",
                 "BlockInhibited"):
        try:
            rc, txt = await run_cmd(
                ["busctl", "get-property",
                 "org.freedesktop.login1", "/org/freedesktop/login1",
                 "org.freedesktop.login1.Manager", prop],
                timeout=6.0,
            )
            if rc == 0:
                out[prop] = (txt or "").strip()
        except Exception:  # noqa: BLE001
            continue
    return out


async def diagnose():
    """一次性收集休眠相关的全部证据。"""
    return {
        "available": Inhibitor.available(),
        "steam_available": SteamInhibitor.available(),
        "logind_available": LogindInhibitor.available(),
        "inhibitors": await list_inhibitors(),
        "logind": await logind_info(),
    }
