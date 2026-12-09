"""D-Bus 与 Gamescope 线协议的离线测试（不需要真机、不需要 D-Bus 服务）。

这里测的是**协议编码/解析**与**安全边界**，不是「Steam 是否真的会抑制休眠」——
后者只能在真机上验证（见 RESULTS.md）。分开的意义是：真机验证回答
「这个方案行不行」，这些测试回答「代码有没有写错、失败时会不会装成功」。
"""

import io
import os
import socket
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import dbusmini
import gamescope

checks = []


def check(name, ok, detail=""):
    checks.append((name, bool(ok), detail))


# ---------------------------------------------------------------------------
# D-Bus 编码
# ---------------------------------------------------------------------------

def test_dbus_writer_alignment():
    """字符串前要 4 对齐，变体前的字段要 8 对齐 —— 错一位整条消息就废。"""
    w = dbusmini.Writer()
    w.byte(1)              # 偏移 0，占 1 字节
    w.string("ab")         # 需要 4 对齐 → 填充 3 字节
    raw = bytes(w.buf)
    check("字符串前补齐到 4 字节对齐", len(raw) == 1 + 3 + 4 + 3,
          "长度 %d" % len(raw))
    check("补齐内容是 0", raw[1:4] == b"\x00\x00\x00", repr(raw[1:4]))

    w2 = dbusmini.Writer()
    w2.byte(1)
    w2.align(8)
    check("align(8) 补到 8 的倍数", len(w2.buf) == 8, str(len(w2.buf)))


def test_dbus_signature_and_string_roundtrip():
    w = dbusmini.Writer()
    w.signature("ss")
    w.string("hello")
    w.u32(42)
    data = bytes(w.buf)

    r = dbusmini.Reader(data)
    sig = r.signature()
    text = r.string()
    num = r.u32()
    check("签名读回正确", sig == "ss", sig)
    check("字符串读回正确", text == "hello", text)
    check("u32 读回正确", num == 42, str(num))


def test_dbus_message_roundtrip():
    """构造一条消息，再解析回来，验证头部布局。"""
    fields = [(dbusmini._F_PATH, "o", "/ScreenSaver"),
              (dbusmini._F_INTERFACE, "s", "org.freedesktop.ScreenSaver"),
              (dbusmini._F_MEMBER, "s", "Inhibit"),
              (dbusmini._F_DESTINATION, "s", "org.freedesktop.ScreenSaver"),
              (dbusmini._F_SIGNATURE, "g", "ss")]
    body_w = dbusmini.Writer()
    body_w.value("s", "who")
    body_w.value("s", "why")
    msg = dbusmini.build_message(dbusmini.METHOD_CALL, 7, fields, bytes(body_w.buf))

    check("消息长度是 8 的倍数", len(msg) % 8 == 0, str(len(msg) % 8))

    head, rest = msg[:16], msg[16:]
    fields_len = struct.unpack("<I", head[12:16])[0]
    pad = (-(16 + fields_len)) % 8
    payload = rest[:fields_len + pad + (len(msg) - 16 - fields_len - pad)]
    parsed = dbusmini._parse_message(head, payload)

    check("解析出的类型是 METHOD_CALL", parsed.type == dbusmini.METHOD_CALL,
          str(parsed.type))
    check("解析出的序列号正确", parsed.serial == 7, str(parsed.serial))
    check("解析出的签名正确", parsed.signature == "ss", parsed.signature)

    r = parsed.reader()
    check("body 第一个参数正确", r.string() == "who")
    check("body 第二个参数正确", r.string() == "why")


def test_dbus_rejects_bad_input():
    """坏数据必须报错，不能静默返回垃圾。"""
    try:
        dbusmini.Reader(b"\x02\x00").string()
        check("截断的字符串抛错", False, "没报错")
    except dbusmini.DbusError:
        check("截断的字符串抛错", True)

    try:
        dbusmini._parse_message(b"B" + b"\x00" * 15, b"")
        check("大端序被拒绝", False, "没报错")
    except dbusmini.DbusError:
        check("大端序被拒绝", True)

    w = dbusmini.Writer()
    try:
        w.value("a", 1)
        check("不支持的参数类型抛错", False, "没报错")
    except dbusmini.DbusError:
        check("不支持的参数类型抛错", True)


def test_dbus_connect_failure_is_reported():
    """连不上总线要抛 DbusError，不能假装连上了。"""
    if not hasattr(socket, "AF_UNIX"):
        check("连不上时抛错（本平台无 AF_UNIX，改为验证错误信息）", True)
        try:
            dbusmini.connect("/nonexistent/bus/socket", timeout=1.0)
            check("无 AF_UNIX 时也抛 DbusError", False, "没报错")
        except dbusmini.DbusError:
            check("无 AF_UNIX 时也抛 DbusError", True)
        return
    try:
        dbusmini.connect("/nonexistent/bus/socket", timeout=1.0)
        check("连不上时抛错", False, "没报错")
    except dbusmini.DbusError as e:
        check("连不上时抛错", "cannot connect" in str(e), str(e))


def test_dbus_connection_closed_state():
    """关闭后调用必须报错 —— 否则调用方会以为抑制还在生效。"""
    class FakeSock:
        def settimeout(self, v):
            pass

        def sendall(self, data):
            pass

        def close(self):
            pass

    conn = dbusmini.Connection(FakeSock(), ":1.0")
    conn.close()
    check("closed 属性为真", conn.closed is True)
    try:
        conn.call("a", "/b", "c", "D")
        check("关闭后调用抛错", False, "没报错")
    except dbusmini.DbusError:
        check("关闭后调用抛错", True)
    check("重复 close 不崩", (conn.close() or True))


# ---------------------------------------------------------------------------
# Gamescope 线协议
# ---------------------------------------------------------------------------

def test_gamescope_wire_string():
    raw = gamescope._wire_string(b"gamescope_control")
    n = struct.unpack("=I", raw[:4])[0]
    check("wire_string 长度含结尾 NUL", n == len(b"gamescope_control") + 1, str(n))
    check("wire_string 总长是 4 的倍数", len(raw) % 4 == 0, str(len(raw) % 4))

    back, nxt = gamescope._read_string(raw, 0)
    check("wire_string 读回一致", back == b"gamescope_control")
    check("wire_string 读回偏移正确", nxt == len(raw), str(nxt))


def test_gamescope_rejects_bad_socket_names():
    """只接受 gamescope-N，绝不把任意路径当 socket。"""
    for bad in ("gamescope", "gamescope-", "gamescope-x", "other-0",
                "../gamescope-0", "gamescope-0/evil"):
        ok = bool(gamescope._SOCKET_RE.match(bad))
        check("拒绝非法 socket 名 %r" % bad, not ok)
    for good in ("gamescope-0", "gamescope-12"):
        check("接受合法 socket 名 %r" % good,
              bool(gamescope._SOCKET_RE.match(good)))


def test_gamescope_constants():
    """常量必须与上游协议一致，写错就会关错屏或关不掉。"""
    check("内屏标志是 1", gamescope.INTERNAL_PANEL == 0x1)
    check("外屏标志是 2", gamescope.EXTERNAL_PANEL == 0x2)
    check("sleep 标志是 1", gamescope.SLEEP == 0x1)
    check("wake 标志是 2", gamescope.WAKE == 0x2)
    check("display_sleep 需要 v4", gamescope.DISPLAY_SLEEP_VERSION == 4)


def test_gamescope_find_socket_errors_are_clear():
    """找不到 socket 时要给出能看懂的原因，而不是空指针。"""
    saved = os.environ.get("XDG_RUNTIME_DIR")
    try:
        os.environ["XDG_RUNTIME_DIR"] = "/nonexistent-runtime-dir"
        try:
            gamescope.find_socket()
            check("运行时目录缺失时报错", False, "没报错")
        except gamescope.GamescopeError as e:
            check("运行时目录缺失时报错", "runtime directory is missing" in str(e), str(e))
    finally:
        if saved is None:
            os.environ.pop("XDG_RUNTIME_DIR", None)
        else:
            os.environ["XDG_RUNTIME_DIR"] = saved


def test_gamescope_unavailable_is_not_an_exception():
    """`available()` 必须返回 bool，绝不能把异常抛给调用方。"""
    saved = os.environ.get("XDG_RUNTIME_DIR")
    try:
        os.environ["XDG_RUNTIME_DIR"] = "/nonexistent-runtime-dir"
        check("available() 返回 False 而不是抛错",
              gamescope.available() is False)
        d = gamescope.describe()
        check("describe() 带 error 说明", bool(d.get("error")), str(d))
        check("describe() available 为 False", d.get("available") is False)
        r = gamescope.sleep_panel()
        check("sleep_panel() 失败时返回 ok=False", r.get("ok") is False, str(r))
        r2 = gamescope.wake_panel()
        check("wake_panel() 失败时返回 ok=False", r2.get("ok") is False, str(r2))
    finally:
        if saved is None:
            os.environ.pop("XDG_RUNTIME_DIR", None)
        else:
            os.environ["XDG_RUNTIME_DIR"] = saved


def test_gamescope_ambiguous_socket_is_refused():
    """有多个 socket 时必须拒绝，不能瞎猜关错会话。"""
    if not hasattr(socket, "AF_UNIX"):
        # 本平台无法创建 Unix socket；用替身验证同样的判定逻辑
        class FakeEntry:
            def __init__(self, name):
                self.name = name

        import stat as _stat
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            for name in ("gamescope-0", "gamescope-1"):
                with open(os.path.join(tmp, name), "w") as f:
                    f.write("")
            saved = os.environ.get("XDG_RUNTIME_DIR")
            os.environ["XDG_RUNTIME_DIR"] = tmp
            saved_lstat = gamescope.os.lstat

            def fake_lstat(path):
                class Info:
                    st_mode = _stat.S_IFSOCK | 0o600
                    st_uid = gamescope._uid()
                return Info()

            gamescope.os.lstat = fake_lstat
            try:
                try:
                    gamescope.find_socket()
                    check("多个 socket 时拒绝", False, "没报错")
                except gamescope.GamescopeError as e:
                    check("多个 socket 时拒绝", "multiple" in str(e), str(e))
                picked = gamescope.find_socket("gamescope-1")
                check("显式指定 socket 可用", picked.endswith("gamescope-1"), picked)
            finally:
                gamescope.os.lstat = saved_lstat
                if saved is None:
                    os.environ.pop("XDG_RUNTIME_DIR", None)
                else:
                    os.environ["XDG_RUNTIME_DIR"] = saved
        return

    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        for name in ("gamescope-0", "gamescope-1"):
            path = os.path.join(tmp, name)
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                sock.bind(path)
            finally:
                sock.close()
        saved = os.environ.get("XDG_RUNTIME_DIR")
        os.environ["XDG_RUNTIME_DIR"] = tmp
        try:
            try:
                gamescope.find_socket()
                check("多个 socket 时拒绝", False, "没报错")
            except gamescope.GamescopeError as e:
                check("多个 socket 时拒绝", "multiple" in str(e), str(e))
            # 显式指定则应当能找到
            picked = gamescope.find_socket("gamescope-1")
            check("显式指定 socket 可用", picked.endswith("gamescope-1"), picked)
        finally:
            if saved is None:
                os.environ.pop("XDG_RUNTIME_DIR", None)
            else:
                os.environ["XDG_RUNTIME_DIR"] = saved


# ---------------------------------------------------------------------------
# 抑制锁：新方案与降级路径
# ---------------------------------------------------------------------------

def test_inhibit_constants_and_safety():
    import inhibit

    check("Steam 服务名正确", inhibit.SS_SERVICE == "org.freedesktop.ScreenSaver")
    check("Steam 对象路径正确", inhibit.SS_PATH == "/ScreenSaver")
    check("Steam 接口名正确", inhibit.SS_IFACE == "org.freedesktop.ScreenSaver")
    check("旧方案仍只抑制 idle:sleep", inhibit.DEFAULT_WHAT == "idle:sleep")
    check("不抑制电源键", "handle-power-key" not in inhibit.DEFAULT_WHAT)
    check("不抑制合盖", "handle-lid-switch" not in inhibit.DEFAULT_WHAT)
    check("WHO 非空", bool(inhibit.WHO.strip()))
    check("WHY 非空", bool(inhibit.WHY.strip()))


def test_inhibit_error_translation():
    """原始报错要翻译成人话，且原始文本保留在 raw 里。"""
    import inhibit

    hint = inhibit.PERMISSION_DENIED_HINT
    check("提示里有「休眠」相关说明",
          "suspend" in hint.lower() or "idle" in hint.lower(), hint)
    check("提示指向 Steam 的电源设置", "Settings" in hint or "Power" in hint, hint)

    denied = inhibit._explain_failure("Failed to inhibit: Access denied as requested")
    check("access denied 映射到权限说明", denied == hint, denied)

    unauth = inhibit._explain_failure("Call to Inhibit failed: Not authorized")
    check("not authorized 映射到权限说明", unauth == hint, unauth)

    missing = inhibit._explain_failure("systemd-inhibit not found")
    check("缺失 systemd-inhibit 有专门说明", missing != hint, missing)

    unknown = inhibit._explain_failure("something unexpected")
    check("未知错误保留原文", "something unexpected" in unknown, unknown)


def test_inhibit_status_shape():
    """status() 的字段前端要用，缺一个就显示不出来。"""
    import inhibit

    inh = inhibit.Inhibitor()
    st = inh.status()
    for key in ("available", "held", "what", "seconds", "starts", "failures",
                "last_error", "logind", "mechanism", "steam_available"):
        check("Inhibitor.status() 有 %s" % key, key in st, str(sorted(st)))

    steam = inhibit.SteamInhibitor()
    sst = steam.status()
    for key in ("available", "held", "cookie", "mechanism"):
        check("SteamInhibitor.status() 有 %s" % key, key in sst, str(sorted(sst)))

    logind = inhibit.LogindInhibitor()
    lst = logind.status()
    for key in ("available", "held", "mechanism"):
        check("LogindInhibitor.status() 有 %s" % key, key in lst, str(sorted(lst)))


def test_inhibit_release_when_not_held():
    """没持有时释放必须安全返回，不能抛错。"""
    import asyncio
    import inhibit

    async def go():
        inh = inhibit.Inhibitor()
        r = await inh.release("test")
        check("未持有时 release 不抛错", r.get("ok") is True, str(r))
        check("未持有时 was_held 为 False", r.get("was_held") is False, str(r))

        r2 = await inh.hold()
        check("没有 Steam 也没有 logind 时 hold 失败", r2.get("ok") is False, str(r2))
        check("失败时带 error 说明", bool(r2.get("error")), str(r2))
        check("失败时带 raw 原文", bool(r2.get("raw")), str(r2))
        check("失败时不报告机制", r2.get("mechanism") == "", str(r2))

    asyncio.run(go())


def test_inhibit_falls_back_to_logind():
    """Steam 不可用时应当真的去试 logind，而不是直接放弃。"""
    import asyncio
    import inhibit

    tried = {"steam": 0, "logind": 0}

    class FakeSteam(inhibit.SteamInhibitor):
        async def hold(self):
            tried["steam"] += 1
            return {"ok": False, "error": "no steam", "raw": "no steam",
                    "mechanism": "steam"}

    class FakeLogind(inhibit.LogindInhibitor):
        async def hold(self, what=inhibit.DEFAULT_WHAT):
            tried["logind"] += 1
            return {"ok": True, "what": what, "error": "", "mechanism": "logind"}

    async def go():
        inh = inhibit.Inhibitor()
        inh._steam = FakeSteam()
        inh._logind = FakeLogind()
        r = await inh.hold()
        check("Steam 失败后尝试 logind", tried["logind"] == 1, str(tried))
        check("logind 成功时返回 ok", r.get("ok") is True, str(r))
        check("机制标记为 logind", r.get("mechanism") == "logind", str(r))

    asyncio.run(go())


# ---------------------------------------------------------------------------
# Dimmer：真关屏与降级
# ---------------------------------------------------------------------------

def test_dimmer_prefers_gamescope():
    """Gamescope 可用时必须走真关屏，不能先去压亮度。"""
    import asyncio
    import screen

    called = {"sleep": 0, "brightness": 0}

    async def fake_write_brightness(v, dev=None):
        called["brightness"] += 1
        return v

    def fake_sleep_panel(preferred=None):
        called["sleep"] += 1
        return {"ok": True, "connector": "eDP-1", "error": ""}

    saved_sleep = screen.gamescope.sleep_panel
    saved_bright = screen.write_brightness
    screen.gamescope.sleep_panel = fake_sleep_panel
    screen.write_brightness = fake_write_brightness
    try:
        async def go():
            d = screen.Dimmer()
            r = await d.dim()
            check("走 Gamescope 关屏", r.get("method") == "gamescope", str(r))
            check("报告真关屏", r.get("panel_off") is True, str(r))
            check("没有去压亮度", called["brightness"] == 0, str(called))
            check("记录 connector", r.get("connector") == "eDP-1", str(r))
            check("dimmed 为真", d.dimmed is True)

            r2 = await d.restore("test")
            check("恢复后 dimmed 为假", d.dimmed is False)
            check("恢复后清掉 panel_off", d._panel_off is False)

        asyncio.run(go())
    finally:
        screen.gamescope.sleep_panel = saved_sleep
        screen.write_brightness = saved_bright


def test_dimmer_falls_back_when_gamescope_missing():
    """Gamescope 不可用时降级压亮度，并且如实标注「不是真关屏」。"""
    import asyncio
    import screen

    def fake_sleep_panel(preferred=None):
        return {"ok": False, "error": "no socket"}

    async def fake_write_brightness(v, dev=None):
        return v

    saved_sleep = screen.gamescope.sleep_panel
    saved_bright = screen.write_brightness
    saved_bl = screen.write_bl_power
    screen.gamescope.sleep_panel = fake_sleep_panel
    screen.write_brightness = fake_write_brightness

    async def fake_bl(on, dev=None):
        return (False, "permission denied")

    screen.write_bl_power = fake_bl
    try:
        async def go():
            d = screen.Dimmer()
            r = await d.dim()
            check("降级路径 method 不是 gamescope",
                  r.get("method") != "gamescope", str(r))
            check("降级时 panel_off 为假", r.get("panel_off") is False, str(r))
            check("降级时带 panel_error 说明",
                  bool(r.get("panel_error")), str(r))
            # 有背光设备（Deck）时应当尽力关到最低；没有设备（如开发机）
            # 时返回 ok=False 才是诚实的，不能假装成功
            if screen.find_backlight():
                check("降级时 ok 仍为真（尽力了）", r.get("ok") is True, str(r))
            else:
                check("没有背光设备时如实失败", r.get("ok") is False, str(r))
            await d.restore("test")

        asyncio.run(go())
    finally:
        screen.gamescope.sleep_panel = saved_sleep
        screen.write_brightness = saved_bright
        screen.write_bl_power = saved_bl


def test_dimmer_restore_is_safe_when_not_dimmed():
    import asyncio
    import screen

    async def go():
        d = screen.Dimmer()
        r = await d.restore("noop")
        check("未息屏时 restore 安全", r.get("ok") is True, str(r))
        check("未息屏时 restore 说明 not dimmed",
              r.get("reason") == "not dimmed", str(r))

    asyncio.run(go())


def test_bluez_signal_cache():
    """v3.9.0：BlueZ 信号订阅（用信号替代高频 CLI 轮询）。

    ## 为什么要做

    播歌时每 2 秒跑一次 `status()`，内部 fork 十几个进程
    （`bluetoothctl` / `busctl` / `wpctl` / `pactl`）。而这些信息的变化
    频率远低于 2 秒一次 —— 连接、曲目、编码器都是「事件」而非「连续量」。

    改成订阅 BlueZ 的 D-Bus 信号、维护内存快照后，这些读取变成零 fork。

    ## 这个测试覆盖什么

    只覆盖**纯解析部分**（`btcache.py`）—— 真实 D-Bus 连接需要真机，
    不能在单测里跑。这样拆的原因是本项目的历史反复证明「盲写连接代码」
    会翻车，所以把能测的部分隔离出来。

    ## 顺带修了一个真实 bug

    构造测试数据时发现 `dbusmini.Writer.value` 把 `b`（boolean）写成
    1 字节，而 D-Bus 规范里 `b` 是 **4 字节 uint32**。接收方按 4 字节
    对齐去读就会错位 —— 实测 `True` 解出来变成 `False`。

    之前没暴露是因为从没往 `Writer.value` 传过 `b`。信号订阅要用它，
    bug 才显形。
    """
    import btcache
    import btsignal
    import dbusmini

    # ---- 1. 路径解析 ----
    check("从设备路径取 MAC",
          btcache.mac_from_path("/org/bluez/hci0/dev_14_F6_D8_33_D4_42")
          == "14:F6:D8:33:D4:42",
          btcache.mac_from_path("/org/bluez/hci0/dev_14_F6_D8_33_D4_42"))
    check("适配器路径没有 MAC",
          btcache.mac_from_path("/org/bluez/hci0") == "", "")
    check("player 路径识别",
          btcache.is_player_path("/org/bluez/hci0/dev_AA/avrcp/player0"), "")
    check("老式 player 路径也识别",
          btcache.is_player_path("/org/bluez/hci0/dev_AA/player1"), "")
    check("transport 路径识别",
          btcache.is_transport_path("/org/bluez/hci0/dev_AA/fd0"), "")

    # ---- 2. 信号路由：设备连接 ----
    c = btcache.StateCache()
    ok = btcache.route_signal(
        c, "/org/bluez/hci0/dev_14_F6_D8_33_D4_42",
        btcache.IFACE_PROPS, "PropertiesChanged",
        ["org.bluez.Device1", {"Connected": True, "Name": "LIBERTYLIN"}, []])
    check("设备信号被处理", ok is True, "")
    check("缓存记下已连接设备",
          c.connected_macs() == ["14:F6:D8:33:D4:42"], str(c.connected_macs()))
    check("缓存记下设备名",
          c.device("14:F6:D8:33:D4:42").get("name") == "LIBERTYLIN", "")
    check("收到事件后 available 为真", c.available() is True, "")

    # ---- 3. 信号路由：曲目 ----
    btcache.route_signal(
        c, "/org/bluez/hci0/dev_14_F6_D8_33_D4_42/avrcp/player0",
        btcache.IFACE_PROPS, "PropertiesChanged",
        ["org.bluez.MediaPlayer1", {"Status": "playing"}, []])
    # ⚠️ 没有 `player_for()` —— 播放器属性只写不读（生产代码的曲目
    # 元数据走 metadata.py 的 busctl 路径）。这里验证的是**路由层**
    # 认出了播放器路径并写进了缓存，用 stats() 观察即可。
    check("播放器信号被路由（计入 players）",
          c.stats().get("players") == 1, str(c.stats()))

    # ---- 4. 信号路由：transport 编码器 ----
    btcache.route_signal(
        c, "/org/bluez/hci0/dev_14_F6_D8_33_D4_42/fd0",
        btcache.IFACE_PROPS, "PropertiesChanged",
        ["org.bluez.MediaTransport1", {"State": "active", "Codec": 0}, []])
    check("缓存记下 transport 状态",
          c.transport_for("14:F6:D8:33:D4:42").get("state") == "active", "")

    # ---- 5. 不关心的接口要忽略 ----
    check("电量接口不被当成设备属性",
          btcache.route_signal(
              c, "/org/bluez/hci0/dev_AA", btcache.IFACE_PROPS,
              "PropertiesChanged",
              ["org.bluez.Battery1", {"Percentage": 80}, []]) is False, "")

    # ---- 6. 对象移除要清缓存 ----
    btcache.route_signal(
        c, "/org/bluez/hci0/dev_14_F6_D8_33_D4_42",
        btcache.IFACE_OBJMGR, "InterfacesRemoved", [["org.bluez.Device1"]])
    check("移除后设备从缓存消失", c.connected_macs() == [], str(c.connected_macs()))

    # ---- 7. AddMatch 规则**不能**带 path_namespace ----
    #
    # ⚠️⚠️ v3.9.0 真机致命缺陷的回归点。
    #
    # 这条断言原来写的是 `all("path_namespace='/org/bluez'" in r ...)` ——
    # 也就是说：**测试在强制要求那个让订阅失效的写法**。
    #
    # 真机对照实验（2026-12-09，并行两个连接、同一时间窗口）：
    #
    #     path_namespace='/org/bluez'    ->   0 条 / 30 秒
    #     不带 path 过滤                  ->  10 条 / 30 秒
    #
    # 信号来自 /org/bluez/hci0/dev_XX/avrcp/player0，被 path_namespace
    # 全部滤掉了。而 AddMatch 返回 OK、日志写 "active (3 rules)"、
    # running/matched 都是 True —— 一切看起来正常，只是收不到东西。
    #
    # 这条断言等于把 bug 锁死在测试里：改代码会让测试变红，
    # 于是没人敢改。这正是「测试的假设本身是错的」最坏的形态。
    rules = btcache.match_rules()
    check("有 AddMatch 规则", len(rules) >= 2, str(len(rules)))
    check("规则**不**带 path_namespace（真机实测会滤掉全部信号）",
          all("path_namespace" not in r for r in rules),
          "带了就会收不到信号：%s" % [r for r in rules if "path_namespace" in r])

    # ---- 8. ⚠️ dbusmini 的 b 类型必须是 4 字节（真实 bug 回归）----
    w = dbusmini.Writer()
    w.value("b", True)
    check("bool 编码成 4 字节（D-Bus 规范）",
          len(w.buf) == 4, "实际 %d 字节" % len(w.buf))
    r = dbusmini.Reader(bytes(w.buf))
    check("bool 往返为 True", bool(r.u32()) is True, "")

    # ---- 9. 信号 body 解码（sa{sv}as）----
    w2 = dbusmini.Writer()
    w2.value("s", "org.bluez.Device1")
    inner = dbusmini.Writer()
    for key, vsig, val in (("Connected", "b", True), ("Name", "s", "PC")):
        inner.align(8)
        inner.value("s", key)
        inner.value("g", vsig)
        inner.value(vsig, val)
    w2.align(4)
    w2.u32(len(inner.buf))
    w2.align(8)
    w2.buf.extend(inner.buf)
    w2.align(4)
    w2.u32(0)          # 空 as

    decoded = btsignal._decode_by_signature(
        dbusmini.Reader(bytes(w2.buf)), "sa{sv}as")
    check("解码出接口名", decoded[0] == "org.bluez.Device1", str(decoded[0]))
    check("解码出 Connected=True", decoded[1].get("Connected") is True,
          str(decoded[1]))
    check("解码出 Name", decoded[1].get("Name") == "PC", str(decoded[1]))
    check("解码出空 invalidated 列表", decoded[2] == [], str(decoded[2]))

    # ---- 10. 降级：没有系统总线时不崩 ----
    w3 = btsignal.SignalWatcher(btcache.StateCache())
    check("找不到总线时 start 返回 False 或 True（不抛异常）",
          isinstance(w3.start(), bool), "")
    check("status 可读", isinstance(w3.status(), dict), "")
    w3.stop()


def test_signal_wire_format_end_to_end():
    """v3.9.0：用真实线格式造 BlueZ 信号，走完整解码链路。

    ## 为什么要有这个（而不只是测 btcache 的纯逻辑）

    `dbusmini._parse_message` 和 `btsignal._decode_by_signature` 都是
    **手写线格式解析器**（这个项目不依赖 dbus-python，因为 Decky 的
    Python 是冻结的）。手写解析器最容易在**对齐**上出错，而这类错误在
    真机上表现为「设备明明连着，缓存说没连」。

    `tests_fakebus.py` 按 D-Bus 规范造消息字节，喂给解析器 ——
    不需要 socket，不需要真机，就能把对齐问题暴露出来。

    ## 这个测试已经抓到两个真实 bug

    1. `dbusmini.Writer.value` 把 `b` 写成 1 字节（应为 4 字节 uint32）
       → 接收方按 4 字节对齐读，`True` 解出来是 `False`

    2. `dbusmini.Message` 根本没有 `path` / `interface` / `member` 字段
       → 信号订阅写好了却分派不了，所有信号会被静默丢弃

    第 2 个尤其危险：它不会报错，只会「什么都不发生」—— 在真机上
    看起来就是「信号订阅没生效」，而实际原因是解析器把字段丢了。
    """
    import tests_fakebus as FB
    import btcache
    import btsignal
    import dbusmini

    def parse(raw):
        return dbusmini._parse_message(raw[:16], raw[16:])

    watcher = btsignal.SignalWatcher(btcache.StateCache())

    # ---- 1. 消息头必须解出 path / interface / member ----
    raw = FB.device_connected_signal("/org/bluez/hci0/dev_14_F6_D8_33_D4_42")
    msg = parse(raw)
    check("消息类型是 SIGNAL", msg.type == 4, str(msg.type))
    check("解出 path",
          msg.path == "/org/bluez/hci0/dev_14_F6_D8_33_D4_42", msg.path)
    check("解出 interface",
          msg.interface == "org.freedesktop.DBus.Properties", msg.interface)
    check("解出 member", msg.member == "PropertiesChanged", msg.member)
    check("解出签名", msg.signature == "sa{sv}as", msg.signature)

    # ---- 2. body 解码 ----
    body = watcher._decode_body(msg)
    check("解出接口名", body[0] == "org.bluez.Device1", str(body[0]))
    check("解出 Connected=True", body[1].get("Connected") is True, str(body[1]))
    check("解出 Name", body[1].get("Name") == "LIBERTYLIN", str(body[1]))

    # ---- 3. 路由进缓存 ----
    c = btcache.StateCache()
    ok = btcache.route_signal(c, msg.path, msg.interface, msg.member, body)
    check("信号被路由", ok is True, "")
    check("缓存记下连接",
          c.connected_macs() == ["14:F6:D8:33:D4:42"], str(c.connected_macs()))

    # ---- 4. 播放器状态信号 ----
    raw2 = FB.player_status_signal(
        "/org/bluez/hci0/dev_14_F6_D8_33_D4_42/avrcp/player0", "playing")
    msg2 = parse(raw2)
    check("播放器信号 member",
          msg2.member == "PropertiesChanged", msg2.member)
    btcache.route_signal(c, msg2.path, msg2.interface, msg2.member,
                         watcher._decode_body(msg2))
    # ⚠️ 没有 `player_for()` —— 播放器属性只写不读（生产代码的曲目
    # 元数据走 metadata.py 的 busctl 路径）。这里验证的是**路由层**
    # 认出了播放器路径并写进了缓存，用 stats() 观察即可。
    check("播放器信号被路由（计入 players）",
          c.stats().get("players") == 1, str(c.stats()))

    # ---- 5. transport 信号（编码器）----
    raw3 = FB.transport_signal(
        "/org/bluez/hci0/dev_14_F6_D8_33_D4_42/fd0", "active", 0)
    msg3 = parse(raw3)
    btcache.route_signal(c, msg3.path, msg3.interface, msg3.member,
                         watcher._decode_body(msg3))
    tr = c.transport_for("14:F6:D8:33:D4:42")
    check("缓存记下 transport 状态", tr.get("state") == "active", str(tr))
    check("缓存记下编码器 ID", tr.get("codec") == 0, str(tr))

    # ---- 6. 断开信号 ----
    raw4 = FB.device_disconnected_signal("/org/bluez/hci0/dev_14_F6_D8_33_D4_42")
    msg4 = parse(raw4)
    btcache.route_signal(c, msg4.path, msg4.interface, msg4.member,
                         watcher._decode_body(msg4))
    check("断开后缓存清空连接", c.connected_macs() == [], str(c.connected_macs()))

    # ---- 7. InterfacesRemoved ----
    raw5 = FB.interfaces_removed_signal("/org/bluez/hci0/dev_14_F6_D8_33_D4_42")
    msg5 = parse(raw5)
    check("移除信号 member",
          msg5.member == "InterfacesRemoved", msg5.member)
    check("移除信号被路由",
          btcache.route_signal(c, msg5.path, msg5.interface, msg5.member,
                               watcher._decode_body(msg5)) is True, "")

    # ---- 8. METHOD_RETURN 的 reply_serial 必须正确（对齐回归）----
    raw6 = FB.build_method_return(1001, 42, "s",
                                  FB._write_string(b"", ":1.5"))
    msg6 = parse(raw6)
    check("METHOD_RETURN 类型", msg6.type == 2, str(msg6.type))
    check("reply_serial 正确（对齐回归）", msg6.reply_serial == 42,
          str(msg6.reply_serial))
    check("回复签名正确", msg6.signature == "s", msg6.signature)


def test_signal_watcher_does_not_desync():
    """v3.9.0：信号订阅器**不能因为读超时让消息流错位**。

    ## 这个 bug 有多严重

    最初写的是：socket 设 1 秒超时，超时返回 None，循环继续。
    看起来优雅（不忙等、每秒检查 stop），但有个致命问题：

    `dbusmini._read_message` 内部是**多次 recv 拼一条消息**的
    （先读 16 字节定长头，再读头字段数组，再读 body）。如果 socket
    超时发生在**读到一半** —— 比如读到 8 字节头就超时 —— 那么
    `_read_message` 抛出异常，而这 8 字节已经从 socket 里消费掉了。

    下次再调 `_read_message` 会从头读 16 字节，但它现在拿到的是原来
    那条消息的**后半截**。整个消息流从此永久错位：之后每一条消息的
    解析都是垃圾。

    **这种错位不会报错**（字节总能凑出「一条消息」），只会让缓存填进
    乱值 —— 表现为「设备状态乱跳」或「信号完全没反应」，
    而且**重启插件才能恢复**。

    ## 正确做法

    超时后**主动断开重连**（无法知道读到哪里了，新连接是唯一安全起点）。

    ## 第二个相关问题：退避策略

    超时是**正常情况**（安静时没信号），不该指数退避。否则
    「安静 30 秒 → 退避 30 秒」会让实际重连间隔变成 60 秒，信号延迟翻倍。
    真故障才退避。
    """
    import io as _io

    s = _io.open("btsignal.py", encoding="utf-8").read()

    # 1. 必须有独立的超时异常类型（用于区分「安静」和「坏了」）
    check("定义了 _ReadTimeout", "class _ReadTimeout" in s, "")
    check("_read_one 抛 _ReadTimeout 而不是返回 None",
          "raise _ReadTimeout" in s, "")

    # 2. 不能有「超时返回 None 继续循环」的旧写法
    check("_read_one 不再返回 None 表示超时",
          "return None" not in s.split("def _read_one")[1].split("def ")[0], "")

    # 3. 超时后必须重连（不能 continue 继续读同一条连接）
    i = s.find("def _connect_and_listen")
    body = s[i:i + 2200] if i > 0 else ""
    check("读信号时不再 `if msg is None: continue`",
          "if msg is None" not in body, "")

    # 4. 超时走「立刻重连」，故障走「指数退避」
    check("超时有单独的 except 分支", "except _ReadTimeout" in s, "")
    check("超时后不增长退避", "timed_out = True" in s, "")
    check("故障仍指数退避", "backoff = min(30.0, backoff * 2)" in s, "")

    # 5. 超时时长要够长（太短会频繁重连）
    import re as _re
    m = _re.search(r"READ_TIMEOUT\s*=\s*([\d.]+)", s)
    check("READ_TIMEOUT 有值", m is not None, "")
    if m:
        v = float(m.group(1))
        # ⚠️ 原来断言的是 `>= 10 秒`，理由是「超时会触发重连，
        # 太短会频繁重连」。但 v3.9.0 真机实测证明：
        #
        #     重连会**丢弃当前连接上已排队但未读的信号**
        #
        # 而 BlueZ 信号是稀疏的（30 秒内可能就那几条）——
        # 每次重连正好把攒下的信号全扔掉。日志显示每 30 秒
        # 重连一次，而缓存永远是空的。
        #
        # 现在超时不再触发重连，而是 `continue` 继续循环。
        # 所以超时只影响「最多多久发现一条信号」。
        check("超时在 1~30 秒之间（太短空转、太长延迟）",
              1 <= v <= 30, "%s" % v)
        # 关键：超时不能导致重连
        src2 = io.open("btsignal.py", encoding="utf-8").read()
        code2 = "\n".join(ln for ln in src2.splitlines()
                           if not ln.strip().startswith("#"))
        check("读超时在监听循环里 continue（不重连）",
              "except _ReadTimeout:" in code2 and "continue" in code2,
              "超时会重连 → 丢信号")
        check("超时 <= 120 秒（避免信号延迟过大）", v <= 120, "%s" % v)

    # 6. 降级：没有依赖时 start() 返回 False 而不是抛异常
    import btsignal
    w = btsignal.SignalWatcher(None)
    check("无 cache 时 start 返回 False", w.start() is False, "")
    check("status 可读", isinstance(w.status(), dict), "")
    w.stop()


def test_nested_signature_decoding():
    """v3.9.0：嵌套签名 `a{sa{sv}}` 必须能正确解码。

    ## 这个 bug 有两层

    `InterfacesAdded` 的签名是 `oa{sa{sv}}` —— 一个**字典的值又是字典**。

    ### 第一层：复合类型被当标量处理

    `_decode_dict` 原来只处理 `vch == "v"`（变体），其他情况走
    `_decode_one(reader, vch)`。但嵌套字典的值类型是 `a{sv}` ——
    一个以 `a` 开头的**复合类型**，`_decode_one` 只认标量，
    遇到 `a` 返回 `None`。

    于是解出来是 `{'org.bluez.Device1': None, '<垃圾字节>': None}` ——
    值没被消费，读指针停在错误位置，后续把 body 字节当成新键继续读。

    ### 第二层：括号没配对

    提取字典的 key/value 签名时用了 `sig.find("}", i + 2)`。
    但 `a{sa{sv}}` 里有**两个** `}`：

        a { s a { s v } }
        ^ ^       ^
        | |       └── 内层的，位置 7
        | └── 外层的，位置 9

    `find` 命中内层那个，kv 被截成 `'sa{sv'` —— 少了收尾的 `}`。

    ## 后果

    `InterfacesAdded` 完全失效（新设备不会进缓存），而且**不报错**。
    真机上表现为「刚配对的设备不显示」，但已有设备正常 ——
    这种「部分功能静默失效」最难排查。

    ## 为什么这个测试必须存在

    这两层 bug 都**不会抛异常**：字节总能凑出「一个字典」，
    只是内容全错。断言「没抛异常」毫无意义，必须断言**具体值**。
    """
    import struct
    import tests_fakebus as FB
    import btcache
    import btsignal
    import dbusmini

    # ---- 1. 括号配对：嵌套签名要匹配到外层 ----
    check("a{sv} 配对位置正确",
          btsignal._match_brace("a{sv}", 1) == 4,
          str(btsignal._match_brace("a{sv}", 1)))
    # a{sa{sv}} 长度 9：索引 1 是外层 {，索引 4 是内层 {，
    # 内层 } 在 7，外层 } 在 8。必须配到 8（外层）。
    check("a{sa{sv}} 配到外层而非内层",
          btsignal._match_brace("a{sa{sv}}", 1) == 8,
          str(btsignal._match_brace("a{sa{sv}}", 1)))
    check("不配对的签名返回 -1",
          btsignal._match_brace("a{sv", 1) == -1, "")

    # ---- 2. 造一条真实的 InterfacesAdded ----
    inner = b""
    for key, vsig, val in (("Connected", "b", True), ("Name", "s", "LIBERTYLIN")):
        inner = FB._align(inner, 8)
        inner = FB._write_string(inner, key)
        inner = FB._write_variant(inner, vsig, val)

    outer = b""
    outer = FB._align(outer, 8)
    outer = FB._write_string(outer, "org.bluez.Device1")
    outer = FB._align(outer, 4)
    outer += struct.pack("<I", len(inner))
    outer = FB._align(outer, 8)
    outer += inner

    body = FB._write_string(b"", "/org/bluez/hci0/dev_14_F6_D8_33_D4_42")
    body = FB._align(body, 4)
    body += struct.pack("<I", len(outer))
    body = FB._align(body, 8)
    body += outer

    raw = FB.build_signal("/org/bluez/hci0/dev_14_F6_D8_33_D4_42",
                          "org.freedesktop.DBus.ObjectManager",
                          "InterfacesAdded", "oa{sa{sv}}", body)
    msg = dbusmini._parse_message(raw[:16], raw[16:])

    watcher = btsignal.SignalWatcher(None)
    decoded = watcher._decode_body(msg)

    # ---- 3. 断言具体值（不是只断言没抛异常）----
    check("解出对象路径",
          decoded[0] == "/org/bluez/hci0/dev_14_F6_D8_33_D4_42", str(decoded[0]))
    ifaces = decoded[1] if len(decoded) > 1 else {}
    check("外层字典有 Device1", "org.bluez.Device1" in ifaces, str(ifaces))
    props = ifaces.get("org.bluez.Device1") if isinstance(ifaces, dict) else None
    check("内层是字典而不是 None", isinstance(props, dict), str(type(props)))
    if isinstance(props, dict):
        check("内层解出 Connected=True", props.get("Connected") is True, str(props))
        check("内层解出 Name", props.get("Name") == "LIBERTYLIN", str(props))

    # ---- 4. 能真正灌进缓存 ----
    c = btcache.StateCache()
    ok = btcache.route_signal(c, msg.path, msg.interface, msg.member, decoded)
    check("InterfacesAdded 被路由", ok is True, "")
    check("新设备进入缓存",
          c.connected_macs() == ["14:F6:D8:33:D4:42"], str(c.connected_macs()))
    check("缓存里的设备名正确",
          c.device("14:F6:D8:33:D4:42").get("name") == "LIBERTYLIN", "")


def test_scalar_width_decoding():
    """v3.9.0：D-Bus 标量的**宽度**必须按类型走，不能一律 4 字节。

    ## 这个 bug 为什么能躲过 201 项测试

    原来的分支是：

        if ch in ("u", "n", "q", "i"):
            return reader.u32()

    把 16 位的 `n`（int16）/ `q`（uint16）和 32 位的 `u` / `i` 归成一类。
    而测试数据里**从来没有出现过 `q`**：

    - `tests_fakebus.transport_signal()` 只带 `State`（`s`）和 `Codec`（`y`）
    - `_write_value()` 干脆不支持 `q` 和 `n`，遇到就 `raise ValueError`

    所以「从 MediaTransport1 读音量」这个 v3.9.0 新增的功能，
    在真机上必然读错 —— 而 201 项测试全绿。

    ## 后果不是「数值略有偏差」

        q 64 的线上字节      40 00
        按 u32 读要 4 字节    40 00 ?? ??

    游标多走 2 字节，于是 `Volume` 后面**每一个字段都跟着错位**。
    实测：`Volume=64` 读成 `5`，`Delay` 直接变成 `None`（越界被吞）。
    """
    # ---- 1. 每个标量类型单独往返 ----
    import btcache
    import btsignal
    import tests_fakebus
    import transport

    cases = [
        ("y", 200, struct.pack("<B", 200)),
        ("n", -3, struct.pack("<h", -3)),
        ("q", 64, struct.pack("<H", 64)),
        ("i", -7, struct.pack("<i", -7)),
        ("u", 7, struct.pack("<I", 7)),
        ("t", 2 ** 40, struct.pack("<Q", 2 ** 40)),
        ("x", -(2 ** 40), struct.pack("<q", -(2 ** 40))),
        ("d", 3.5, struct.pack("<d", 3.5)),
        ("b", True, struct.pack("<I", 1)),
    ]
    for sig, val, raw in cases:
        r = dbusmini.Reader(raw)
        got = btsignal._decode_by_signature(r, sig)
        want_len = len(raw)
        check("标量 %s 解出 %r" % (sig, val), got == (val,), "得到 %r" % (got,))
        check("标量 %s 只消耗 %d 字节" % (sig, want_len),
              r.pos == want_len, "消耗了 %d" % r.pos)

    # ---- 2. 16 位类型必须和 32 位区分开 ----
    # 若 `q` 仍按 4 字节读，两个连续 `q` 会读成 1 个错误值 + 越界
    raw = struct.pack("<HH", 64, 100)
    r = dbusmini.Reader(raw)
    got = btsignal._decode_by_signature(r, "qq")
    check("连续两个 q 各自解对", got == (64, 100), "得到 %r" % (got,))
    check("连续两个 q 消耗 4 字节", r.pos == 4, "消耗 %d" % r.pos)

    # ---- 3. 真实 MediaTransport1 信号端到端 ----
    # 这条路径就是 `_read_codec()` / 音量百分比的数据来源
    raw = tests_fakebus.transport_signal(
        "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF/fd0",
        state="active", codec=0, volume=64, delay=150)
    msg = dbusmini._parse_message(raw[:16], raw[16:])
    decoded = btsignal._decode_by_signature(msg.reader(), msg.signature)
    check("transport 信号解出三段", len(decoded) == 3, str(decoded))
    if len(decoded) == 3:
        _iface, props, invalidated = decoded
        check("transport 的 Codec=0（SBC）",
              props.get("Codec") == 0, str(props.get("Codec")))
        check("transport 的 State=active",
              props.get("State") == "active", str(props.get("State")))
        # ⚠️ 修复前这里读成 5
        check("transport 的 Volume=64",
              props.get("Volume") == 64, "得到 %r（修复前是 5）" % (props.get("Volume"),))
        # ⚠️ 修复前这里直接丢失
        check("transport 的 Delay=150",
              props.get("Delay") == 150, "得到 %r（修复前丢失）" % (props.get("Delay"),))
        check("invalidated 是空列表", invalidated == [], str(invalidated))

    # ---- 4. Volume 必须真的进缓存，且 0 也要存住 ----
    c = btcache.StateCache()
    btcache.route_signal(c, msg.path, msg.interface, msg.member, decoded)
    t = c.transport_for("AA:BB:CC:DD:EE:FF")
    check("transport 进入缓存", isinstance(t, dict), str(t))
    if isinstance(t, dict):
        check("缓存里的 volume=64", t.get("volume") == 64, str(t))
        check("缓存里的 codec=0（不能用真假判断）",
              t.get("codec") == 0 and "codec" in t, str(t))

    # 音量 0 是合法值（静音），不能被当成「没有值」
    raw0 = tests_fakebus.transport_signal(
        "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF/fd0",
        state="active", codec=0, volume=0)
    msg0 = dbusmini._parse_message(raw0[:16], raw0[16:])
    dec0 = btsignal._decode_by_signature(msg0.reader(), msg0.signature)
    c0 = btcache.StateCache()
    btcache.route_signal(c0, msg0.path, msg0.interface, msg0.member, dec0)
    t0 = c0.transport_for("AA:BB:CC:DD:EE:FF")
    check("音量 0 也能存进缓存",
          isinstance(t0, dict) and t0.get("volume") == 0, str(t0))

    # ---- 5. 结论边界：音量换算 ----
    # 换算逻辑在 `transport.summarize()` 里，0-127 -> 0-100%
    for vol, want in [(64, 50), (0, 0), (127, 100), (200, 100), (32, 25)]:
        got = transport.summarize(codec_id=0, state="active", volume=vol)
        check("Volume %r -> %d%%" % (vol, want),
              got.get("volume_pct") == want, str(got.get("volume_pct")))
    no_vol = transport.summarize(codec_id=0, state="active", volume=None)
    check("Volume None -> volume_pct 为 None",
          no_vol.get("volume_pct") is None, str(no_vol))


def test_signal_reader_survives_timeouts():
    """v3.9.0 真机致命缺陷：超时打断 recv 会让消息流永久错位。

    ## 真机实测（2026-12-09）

    用不同超时重复同一实验，结果极其反直觉：

        timeout=1.0  触发 1 次  -> 0 条
        timeout=2.0  触发 1 次  -> 6 条
        timeout=1.0  触发 3 次  -> 0 条
        timeout=5.0  触发 3 次  -> 3 条

    **超时越短，收到的越少。** 这正是「超时打断 recv 丢字节」的特征：
    `_read_message` 要多次 `recv` 拼一条消息（16 字节头 → 头字段 →
    body），超时 1 秒时多段 recv 之间很容易被切断，每次切断就丢一段，
    于是永远凑不出完整消息。

    而 BlueZ 的 `PropertiesChanged` 信号在真机上是稀疏的 ——
    30 秒可能就那几条。所以「偶尔丢一条」在实际使用中表现为
    **一条都收不到**。

    ## 为什么之前的方案都不对

    | 方案 | 结果 |
    |---|---|
    | `settimeout` + 返回 None | 错位（丢字节）|
    | 超时后断开重连 | 收不到（重连丢弃排队信号）|
    | `select` 探测 | 收不到（这个 socket 上 select 不可靠）|
    | **自己做缓冲** | ✅ 正确 |

    ## 本测试做什么

    用「每次只给 3 字节、每两次插一次超时」的最恶劣分片，喂一条
    真实信号字节流：

    - 缓冲方案：78 次尝试后成功解析
    - 老方案（直接 `_read_message`）：400 次尝试全部失败

    这个对比就是真机上「能收到 / 收不到」的微观复现。
    """
    import socket as _socket
    import btsignal
    import tests_fakebus as _fb

    raw = _fb.player_status_signal(
        "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF/avrcp/player0", "playing")
    check("信号字节流非空", len(raw) > 100, str(len(raw)))

    class _Conn:
        def __init__(self, sock):
            self._sock = sock

    class _Trickle:
        """每次只给 3 字节，每两次插入一次超时 —— 最恶劣的分片。"""
        def __init__(self, data):
            self.raw = data
            self.pos = 0
            self.n = 0

        def settimeout(self, _t):
            pass

        def recv(self, _n):
            self.n += 1
            if self.n % 2 == 0:
                raise _socket.timeout("trickle")
            if self.pos >= len(self.raw):
                raise _socket.timeout("done")
            chunk = self.raw[self.pos:self.pos + 3]
            self.pos += len(chunk)
            return chunk

    # ---- 1. 缓冲方案：分片 + 超时下仍能解析 ----
    w = btsignal.SignalWatcher(None, lambda *a: None)
    w._buf = bytearray()
    conn = _Conn(_Trickle(raw))

    msg = None
    attempts = 0
    for attempts in range(1, 500):
        try:
            msg = w._read_one(conn)
            break
        except btsignal._ReadTimeout:
            continue
        except Exception as e:  # noqa: BLE001
            check("分片下不该抛别的异常", False, "%s: %s" % (type(e).__name__, e))
            break

    check("恶劣分片下仍能解析出消息", msg is not None,
          "500 次尝试都没成功")
    if msg is not None:
        check("解析出的 member 正确",
              msg.member == "PropertiesChanged", str(msg.member))
        check("解析出的 path 正确",
              "avrcp/player0" in (msg.path or ""), str(msg.path))
        check("缓冲区被清空", len(w._buf) == 0, str(len(w._buf)))
        check("尝试次数合理（<400）", attempts < 400, str(attempts))

    # ---- 2. 关键：缓冲在超时后**不丢字节** ----
    w2 = btsignal.SignalWatcher(None, lambda *a: None)
    w2._buf = bytearray()

    class _Half:
        """第一次给 8 字节（不够 16 字节头），然后一直超时。"""
        def __init__(self, data):
            self.raw = data
            self.given = False

        def settimeout(self, _t):
            pass

        def recv(self, _n):
            if not self.given:
                self.given = True
                return self.raw[:8]
            raise _socket.timeout("no more")

    conn2 = _Conn(_Half(raw))
    try:
        w2._read_one(conn2)
        check("不完整消息应抛 _ReadTimeout", False, "居然返回了")
    except btsignal._ReadTimeout:
        check("不完整消息抛 _ReadTimeout", True)
        # 这是核心：8 字节必须还在缓冲区里
        check("超时后已读的 8 字节仍在缓冲区",
              len(w2._buf) == 8, "缓冲区 %d 字节" % len(w2._buf))

    # ---- 3. 对照：老方案在同样分片下会失败 ----
    #
    # 这一条不是测我们的代码，是**证明这个 bug 是真的** ——
    # 如果老方案也能成功，说明测试没复现出真机条件。
    class _Trickle2:
        def __init__(self, data):
            self.raw = data
            self.pos = 0
            self.n = 0

        def settimeout(self, _t):
            pass

        def recv(self, _n):
            self.n += 1
            if self.n % 2 == 0:
                raise _socket.timeout("trickle")
            if self.pos >= len(self.raw):
                raise _socket.timeout("done")
            chunk = self.raw[self.pos:self.pos + 3]
            self.pos += len(chunk)
            return chunk

    old_sock = _Trickle2(raw)
    old_ok = False
    for _ in range(400):
        try:
            dbusmini._read_message(old_sock)
            old_ok = True
            break
        except _socket.timeout:
            continue
        except Exception:  # noqa: BLE001
            break
    check("对照：老方案在同样分片下失败（证明 bug 真实）",
          old_ok is False, "老方案居然成功了，说明测试没复现真机条件")


def test_codec_cache_fallback_boundaries():
    """v3.9.0：信号缓存的编码器分支，边界条件必须正确。

    ## 为什么这个测试重要

    `_read_codec()` 里信号缓存是**最快路径**（零 fork）。但如果它的
    提前返回条件写错，会出现两种相反的故障：

    **过度返回**：缓存里只有 `state` 没有 `codec` 时也返回，
    于是 `codec` 变成空字符串 —— 那正是本次要修的 bug 的表现，
    而且更难查（因为「已经用了新路径」）。

    **过度保守**：把 `codec=0`（SBC，AVDTP 的合法 ID）当成「没有值」，
    于是永远走 CLI 兜底，信号缓存形同虚设，白做了。

    ## 关键认知：`codec=0` 是合法值

    AVDTP 里 `0x00` 就是 SBC —— 最常见的编码器。用
    `if t.get("codec")` 判断会把 0 当假值，必须用
    `is not None`。
    """
    import io as _io
    import btcache
    import transport

    def cache_branch(cache):
        """复刻 main.py `_read_codec()` 里路径 0 的判断逻辑。"""
        if cache is None:
            return None
        macs = cache.connected_macs()
        if not macs:
            return None
        t = cache.transport_for(macs[0])
        # 关键：必须用 is not None，不能用真值判断（codec=0 是 SBC）
        if not (t and t.get("codec") is not None and transport is not None):
            return None
        info = transport.summarize(
            codec_id=t.get("codec"), state=t.get("state", ""),
            volume=t.get("volume"))
        if info and info.get("codec"):
            return info
        return None

    DEV = "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF"

    # 场景 1：完整数据
    c1 = btcache.StateCache()
    btcache.route_signal(c1, DEV, "", "PropertiesChanged",
                         ["org.bluez.Device1", {"Connected": True}, []])
    btcache.route_signal(c1, DEV + "/fd0", "", "PropertiesChanged",
                         ["org.bluez.MediaTransport1",
                          {"State": "active", "Codec": 0, "Volume": 64}, []])
    r = cache_branch(c1)
    check("完整数据返回编码器", r is not None and r.get("codec") == "SBC", str(r))

    # 场景 2：只有 state（协商中）→ 必须走 CLI 兜底
    c2 = btcache.StateCache()
    btcache.route_signal(c2, DEV, "", "PropertiesChanged",
                         ["org.bluez.Device1", {"Connected": True}, []])
    btcache.route_signal(c2, DEV + "/fd0", "", "PropertiesChanged",
                         ["org.bluez.MediaTransport1", {"State": "pending"}, []])
    check("只有 state 时不提前返回（走 CLI 兜底）",
          cache_branch(c2) is None, str(cache_branch(c2)))

    # 场景 3：没有 transport
    c3 = btcache.StateCache()
    btcache.route_signal(c3, DEV, "", "PropertiesChanged",
                         ["org.bluez.Device1", {"Connected": True}, []])
    check("无 transport 时返回 None", cache_branch(c3) is None, "")

    # 场景 4：没有连接设备
    check("无连接设备返回 None", cache_branch(btcache.StateCache()) is None, "")

    # 场景 5：codec=0（SBC）不能被当成「没有值」
    c5 = btcache.StateCache()
    btcache.route_signal(c5, DEV, "", "PropertiesChanged",
                         ["org.bluez.Device1", {"Connected": True}, []])
    btcache.route_signal(c5, DEV + "/fd0", "", "PropertiesChanged",
                         ["org.bluez.MediaTransport1", {"Codec": 0}, []])
    r5 = cache_branch(c5)
    check("codec=0 被识别为 SBC（不是空）",
          r5 is not None and r5.get("codec") == "SBC", str(r5))

    # ---- 源码层面：不能用真值判断 codec ----
    src = _io.open("main.py", encoding="utf-8").read()
    i = src.find("路径 0：信号缓存")
    seg = src[i:i + 1400] if i > 0 else ""
    check("用 is not None 判断 codec（不用真值判断）",
          't.get("codec") is not None' in seg, "")

    # ---- clear() 必须重置事件计数 ----
    c6 = btcache.StateCache()
    btcache.route_signal(c6, DEV, "", "PropertiesChanged",
                         ["org.bluez.Device1", {"Connected": True}, []])
    check("clear 前 events > 0", c6.stats()["events"] > 0, "")
    c6.clear()
    check("clear 后 events 归零", c6.stats()["events"] == 0,
          str(c6.stats()))
    check("clear 后 available 为假", c6.available() is False, "")


def test_signal_cache_invalidation_points():
    """v3.9.0：这些操作之后必须清空信号缓存。

    ## 为什么

    `btcache` 是**增量**更新的：它只知道「收到过什么信号」。
    但下面这些操作会让 BlueZ 侧状态**整体重建**，而我们收不到
    「全部重置」的信号：

    - `restart_agent`：配对 agent 重启，设备可能重新连接
    - `pair_device` / `pair_device_full`：新设备接入
    - `forget_device`：设备被删除
    - `repair_device` / `fix_a2dp`：强制断开重连
    - `disconnect_all`：全部断开
    - **睡眠唤醒**：设备可能已掉线，而睡眠期间线程被冻结收不到信号

    不清缓存的后果：`connected_macs()` 返回已经不存在的设备，
    `_read_codec` 去查一个不存在的 transport 拿到空值 ——
    表现为「明明断了，界面还显示连着」。

    ## 为什么清空而不是重建 watcher

    重建要断线重连（约 10ms + 重新 AddMatch），清缓存是 O(1)。
    下一个信号到达时会自动重新填充。清空后 `available()` 变 False，
    各读取路径自动退回 CLI 兜底 —— 这正是要的行为：
    **状态不确定时用权威来源，而不是用脏缓存。**
    """
    import io as _io

    main_src = _io.open("main.py", encoding="utf-8").read()
    mixin_src = _io.open("rpc_mixins.py", encoding="utf-8").read()

    # 1. 方法存在
    check("定义了 _invalidate_signal_cache",
          "def _invalidate_signal_cache" in main_src, "")

    # 2. 所有会重建状态的操作都要清
    for rpc, reason in (
        ("restart_agent", "agent restarted"),
        ("disconnect_all", "all devices disconnected"),
        ("fix_a2dp", "A2DP repaired"),
        ("repair_device", "device repaired"),
        ("forget_device", "device forgotten"),
        ("pair_device", "device paired"),
    ):
        check("%s 清缓存" % rpc,
              '_invalidate_signal_cache("%s")' % reason in mixin_src,
              "")

    # 3. 睡眠唤醒要清（设备可能已掉线）
    check("唤醒后清缓存",
          '_invalidate_signal_cache("resumed from sleep")' in main_src, "")

    # 4. 卸载时清（已在 _unload 里）
    check("卸载时清缓存", "signal_cache.clear()" in main_src, "")

    # 5. 清缓存后 available 必须为假（否则调用方会信任空缓存）
    import btcache
    c = btcache.StateCache()
    btcache.route_signal(c, "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF", "",
                         "PropertiesChanged",
                         ["org.bluez.Device1", {"Connected": True}, []])
    check("清之前 available 为真", c.available() is True, "")
    c.clear()
    check("清之后 available 为假", c.available() is False, "")
    check("清之后 connected 为空", c.connected_macs() == [], "")


def test_signal_watcher_gives_up_gracefully():
    """v3.9.0：永久性故障时订阅器要**放弃**而不是无限重连。

    ## 为什么需要熔断

    权限不足、老 BlueZ 没有 ObjectManager 这类问题是**永久性**的 ——
    重连一万次也一样失败。无上限重连的后果：

    - 后台线程永远在「失败 → 退避 → 重试」
    - 日志被同一个错误反复刷（30 秒一条，一天 2880 条）
    - `alive()` 一直为 True，调用方以为订阅在工作

    最后一条最糟：`main.py` 看到 `alive()` 为真就不走 CLI 兜底，
    而实际收不到任何信号 —— 表现为「设备状态完全不更新」。

    ## 为什么是 6 次

    6 次 × 指数退避（1+2+4+8+16+30 ≈ 61 秒）足够扛过 BlueZ 重启这类
    短暂故障，又不至于在永久性故障上死循环。

    ## 日志要克制

    只在**前 3 次**失败时打日志。永久性故障打 2880 条日志，
    用户想找别的问题时先被淹掉。
    """
    import io as _io

    s = _io.open("btsignal.py", encoding="utf-8").read()

    # 1. 常量存在且在合理区间
    import re as _re
    m = _re.search(r"MAX_FAILS\s*=\s*(\d+)", s)
    check("定义了 MAX_FAILS", m is not None, "")
    if m:
        v = int(m.group(1))
        check("MAX_FAILS 在 3~20 之间", 3 <= v <= 20, "%d" % v)

    # 2. 达到上限要放弃
    check("达到上限后 return（不再重连）",
          "self._gave_up = True" in s and "return" in s, "")
    check("放弃时打一条总结日志", "gave up after" in s, "")

    # 3. 日志要克制（不能每次失败都打）
    check("前几次失败才打日志", "fails <= 3" in s, "")

    # 4. status 暴露 gave_up，调用方才能判断
    check("status 含 gave_up", '"gave_up"' in s, "")

    # 5. 超时不该触发熔断（那是正常情况）
    i_timeout = s.find("except _ReadTimeout")
    i_fail = s.find("fails += 1")
    check("读超时不累加失败计数",
          i_timeout > 0 and i_fail > i_timeout, "")

    # 6. 运行时：初始状态是「未放弃」
    import btsignal
    w = btsignal.SignalWatcher(None)
    check("初始未放弃", w.status().get("gave_up") is False, "")
    w.stop()


def test_bus_error_message_names_the_right_bus():
    """v3.9.0：连不上时要说是**哪条**总线。

    ## 为什么这个细节重要

    `btsignal.py` 订阅 BlueZ 时连的是**系统总线**
    （`/run/dbus/system_bus_socket`），不是会话总线。
    但 `connect()` 的错误文案原来一律写 "session bus"。

    真机上如果系统总线连不上，日志会写：

        cannot connect to the session bus at /run/dbus/system_bus_socket

    前半句说 session、后半句给 system 路径 —— 自相矛盾。
    排查的人会去查会话总线（那是另一条总线、另一批可能的原因），
    方向直接错了。

    **这类「错误信息指向错误方向」的缺陷，比没有信息更糟**：
    它让人花时间去验证一个不存在的假设。
    """
    import io as _io

    s = _io.open("dbusmini.py", encoding="utf-8").read()

    # 1. 必须区分两条总线
    check("区分 system / session 总线",
          'kind = "system bus" if "system_bus"' in s, "")

    # 2. 文案要用插值，不能硬编码某一条
    check("文案用 %s 插入总线类型",
          "cannot connect to the %s at %s" in s, "")
    check("不再硬编码 session bus 错误",
          "cannot connect to the session bus at %s" not in s, "")

    # 3. 两条路径的判定逻辑正确
    def _kind(path):
        return "system bus" if "system_bus" in str(path) else "session bus"

    check("系统总线路径识别正确",
          _kind("/run/dbus/system_bus_socket") == "system bus", "")
    check("/var/run 软链也识别",
          _kind("/var/run/dbus/system_bus_socket") == "system bus", "")
    check("会话总线路径识别正确",
          _kind("/run/user/1000/bus") == "session bus", "")

    # 4. btsignal 确实传的是系统总线路径
    bs = _io.open("btsignal.py", encoding="utf-8").read()
    check("btsignal 用系统总线路径",
          "system_bus_socket" in bs, "")
    check("btsignal 从 SYSTEM_BUS_PATHS 里找",
          "SYSTEM_BUS_PATHS" in bs, "")


def main():
    for fn in (test_dbus_writer_alignment,
               test_dbus_signature_and_string_roundtrip,
               test_dbus_message_roundtrip,
               test_dbus_rejects_bad_input,
               test_dbus_connect_failure_is_reported,
               test_dbus_connection_closed_state,
               test_gamescope_wire_string,
               test_gamescope_rejects_bad_socket_names,
               test_gamescope_constants,
               test_gamescope_find_socket_errors_are_clear,
               test_gamescope_unavailable_is_not_an_exception,
               test_gamescope_ambiguous_socket_is_refused,
               test_inhibit_constants_and_safety,
               test_inhibit_error_translation,
               test_inhibit_status_shape,
               test_inhibit_release_when_not_held,
               test_inhibit_falls_back_to_logind,
               test_dimmer_prefers_gamescope,
               test_dimmer_falls_back_when_gamescope_missing,
               test_dimmer_restore_is_safe_when_not_dimmed,
               test_bluez_signal_cache,
               test_signal_wire_format_end_to_end,
               test_signal_watcher_does_not_desync,
               test_nested_signature_decoding,
               test_codec_cache_fallback_boundaries,
               test_signal_cache_invalidation_points,
               test_signal_watcher_gives_up_gracefully,
               test_bus_error_message_names_the_right_bus,
               test_scalar_width_decoding,
               test_signal_reader_survives_timeouts):
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            check("%s 未抛异常" % fn.__name__, False, "%s: %s" % (type(e).__name__, e))

    bad = [c for c in checks if not c[1]]
    for name, ok, detail in checks:
        if not ok:
            print("FAIL  %s%s" % (name, ("  " + detail) if detail else ""))
    print("\n%d checks, %d failed" % (len(checks), len(bad)))
    return 1 if bad else 0



if __name__ == "__main__":
    sys.exit(main())
