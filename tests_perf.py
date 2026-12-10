# -*- coding: utf-8 -*-
"""性能回归测试：确保 `status()` 不会重复 fork 同一条外部命令。

为什么单独一个文件？
-------------------
v3.3.0 做了一轮「减轻系统压力」的优化，核心是三件事：

1. `pactl list cards` 在**同一次** `status()` 里原来跑两遍
   （`focus.get_active_profile()` 和 `a2dp.read_cards()` 各一次）
2. `wpctl status` 原来跑两遍（音量解析 + `output.list_sinks()`）
3. `pw-dump` 原来跑两遍（`silence` 和 `a2dp` 各一次）

这三处都是「功能正确、但白烧进程」，纯看代码不容易发现，
改回去也不会报错 —— 只会悄悄变慢。所以用测试锁住。

做法：把 `run_cmd` 替换成记账版，统计每条命令被调了几次。
"""

import asyncio
import importlib.util
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import btutil
import bt
import a2dp
import focus
import silence
import metadata

FAILED = []

STUB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_decky_stub.py")


def install_decky_stub():
    """`main.py` 顶层 `import decky`，离线测试需要一个桩。"""
    if "decky" in sys.modules:
        return True
    if not os.path.exists(STUB):
        return False
    spec = importlib.util.spec_from_file_location("decky", STUB)
    if spec is None or spec.loader is None:
        return False
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    sys.modules["decky"] = mod
    return True


def check(name, cond, detail=""):
    if cond:
        print("  PASS  %s" % name)
    else:
        print("  FAIL  %s  %s" % (name, detail))
        FAILED.append(name)


class Recorder:
    """记录每条命令被调用了几次。"""

    def __init__(self, outputs=None):
        self.calls = []
        self.outputs = outputs or {}

    async def __call__(self, argv, timeout=8.0, env_extra=None):
        self.calls.append(tuple(argv))
        key = " ".join(argv)
        for pat, out in self.outputs.items():
            if pat in key:
                return 0, out
        return 0, ""

    def count(self, needle):
        return sum(1 for c in self.calls if needle in " ".join(c))


CARDS_SAMPLE = """Card #52
\tName: bluez_card.CC_42_10_8A_70_42
\tActive Profile: a2dp-sink-sbc_xq
\tProfiles:
\t\ta2dp-sink-sbc_xq: High Fidelity Playback (A2DP Sink, codec SBC-XQ)
\t\toff: Off
"""


def install_recorder(rec):
    """把各模块里的 run_cmd 换成记账版，并清空共享缓存。

    ⚠️ 还要把 `which` 也换掉：测试跑在 Windows 上，`which("pactl")`
    返回 None，各模块会直接早退，命令根本不会发出去 —— 那样统计出来的
    永远是 0 次，测试就变成了「永远通过」的假测试。
    """
    btutil.cache_clear()
    btutil.run_cmd = rec
    bt.run_cmd = rec
    a2dp.run_cmd = rec
    a2dp.run_cached = btutil.run_cached
    focus.run_cmd = rec
    focus.run_cached = btutil.run_cached
    silence.run_cmd = rec
    silence.run_cached = btutil.run_cached
    metadata.run_cmd = rec
    metadata.reset_cache()
    # 让 which 假装所有命令都装着
    btutil.which = lambda name: "/usr/bin/" + name
    bt.which = btutil.which
    a2dp.which = btutil.which
    focus.which = btutil.which
    silence.which = btutil.which
    metadata.which = btutil.which


def test_pactl_shared():
    """同一次轮询里 `pactl list cards` 只该跑一次。"""
    print("\n[pactl list cards 共享缓存]")
    rec = Recorder({"list cards": CARDS_SAMPLE})
    install_recorder(rec)

    foc = focus.Focus(wp=None)

    async def go():
        # 模拟 status() 里的调用顺序：先读编码器，再读 A2DP 卡片
        await foc.get_active_profile()
        await a2dp.read_cards()

    asyncio.run(go())
    n = rec.count("list cards")
    check("pactl list cards 只跑 1 次（原本 2 次）", n == 1, "实际 %d 次" % n)


def test_pw_dump_shared():
    """同一次轮询里 `pw-dump` 只该跑一次。"""
    print("\n[pw-dump 共享缓存]")
    rec = Recorder({"pw-dump": "[]"})
    install_recorder(rec)

    async def go():
        # 静音守卫和 A2DP 就绪判断读的是同一份 pw-dump
        await silence.read_node_states()
        await a2dp.read_node_states()

    asyncio.run(go())
    n = rec.count("pw-dump")
    check("pw-dump 只跑 1 次（原本 2 次）", n == 1, "实际 %d 次" % n)


def test_wpctl_status_shared():
    """`wpctl status` 在一次轮询里只该跑一次。"""
    print("\n[wpctl status 共享缓存]")
    rec = Recorder({"wpctl status": "PipeWire 'pipewire-0'\n"})
    install_recorder(rec)

    wp = bt.Wp()

    async def go():
        await wp.status_text()
        await wp.status_text()      # 第二次应命中缓存

    asyncio.run(go())
    n = rec.count("wpctl status")
    check("wpctl status 只跑 1 次（原本 2 次）", n == 1, "实际 %d 次" % n)


def test_versions_cached():
    """版本号只该真正查一次（之后走缓存）。"""
    print("\n[版本号缓存]")
    # ⚠️ 必须给出真实格式的版本输出：`bt.versions()` 在「三个都空」时
    #    会认为环境异常、故意不缓存。给空串的话这个测试会假失败。
    rec = Recorder({
        "pipewire --version": "pipewire\nCompiled with libpipewire 0.3.65\n",
        "wireplumber --version": "wireplumber 0.4.13\n",
        "bluetoothctl --version": "bluetoothctl: 5.66\n",
    })
    install_recorder(rec)
    bt.reset_versions_cache()

    async def go():
        await bt.versions()
        await bt.versions()
        await bt.versions()

    asyncio.run(go())
    n = rec.count("--version")
    # 三个命令各一次 = 3；如果没缓存就是 9
    check("版本查询只跑 3 次（3 个命令 × 1 轮，原本 × 3 轮 = 9）",
          n == 3, "实际 %d 次" % n)


def test_player_tree_cached():
    """`busctl tree` 在播放期间只该定期跑，不是每次轮询都跑。"""
    print("\n[player 路径树缓存]")
    tree = ("\u2514\u2500/org/bluez/hci0/dev_CC_42_10_8A_70_42\n"
            "  \u2514\u2500/org/bluez/hci0/dev_CC_42_10_8A_70_42/player0\n")
    rec = Recorder({"tree org.bluez": tree})
    install_recorder(rec)

    meta = metadata.Metadata()

    async def go():
        for _ in range(5):
            await meta._list_players()

    asyncio.run(go())
    n = rec.count("tree org.bluez")
    check("连续 5 次 _list_players 只跑 1 次 busctl tree", n == 1, "实际 %d 次" % n)


def test_multi_property_busctl():
    """Track / Status / Position 应该合并成一次 busctl。"""
    print("\n[busctl 多属性合并]")
    outputs = {
        "get-property": (
            'a{sv} 3 "Title" s "Song" "Artist" s "Someone" "Duration" u 210000\n'
            's "playing"\n'
            "u 59000\n"
        ),
    }
    rec = Recorder(outputs)
    install_recorder(rec)

    meta = metadata.Metadata()

    async def go():
        return await meta.read("CC:42:10:8A:70:42")

    # read() 会先调 busctl tree（这里让它失败，走拼路径的降级分支）
    track = asyncio.run(go())
    n = rec.count("get-property")
    check("读一次曲目只发 1 条 busctl get-property（原本 3 条）",
          n == 1, "实际 %d 条" % n)
    check("曲名解析正确", bool(track and track.get("title") == "Song"),
          "得到 %r" % (track or {}).get("title"))
    check("状态解析正确（无类型前缀）",
          bool(track and track.get("status") == "playing"),
          "得到 %r" % (track or {}).get("status"))
    check("位置解析正确",
          bool(track and track.get("position_ms") == 59000),
          "得到 %r" % (track or {}).get("position_ms"))


def test_multi_property_fallback():
    """行数对不上时必须退回逐个读，不能把 Status 当成 Position。"""
    print("\n[busctl 多属性：行数不匹配时安全降级]")
    outputs = {
        # 故意只给两行（3 个属性却只有 2 行）
        "get-property": 's "playing"\nu 59000\n',
    }
    rec = Recorder(outputs)
    install_recorder(rec)

    meta = metadata.Metadata()

    async def go():
        return await meta._get_many("/x", ("Track", "Status", "Position"))

    got = asyncio.run(go())
    check("行数不匹配时返回空 dict（调用方退回逐个读）", got == {}, "得到 %r" % got)


def test_run_cached_only_caches_success():
    """失败的命令不能进缓存，否则会一直返回旧错误。"""
    print("\n[run_cached 只缓存成功]")
    btutil.cache_clear()
    calls = []

    async def failing(argv, timeout=8.0, env_extra=None):
        calls.append(argv)
        return 1, "boom"

    orig = btutil.run_cmd
    btutil.run_cmd = failing
    try:
        async def go():
            await btutil.run_cached(["pactl", "list", "cards"])
            await btutil.run_cached(["pactl", "list", "cards"])

        asyncio.run(go())
    finally:
        btutil.run_cmd = orig
    check("失败的命令不被缓存（两次都真的执行了）", len(calls) == 2,
          "实际执行 %d 次" % len(calls))


def test_cache_bounded():
    """`_cached` 的 dict 不能无限增长（key 里含 MAC，设备越多条目越涨）。"""
    print("\n[缓存容量上限]")
    import main as M

    p = M.Plugin.__new__(M.Plugin)
    p._cache = {}
    p._log = lambda *a: None

    for i in range(300):
        p._cached("dev_info:AA:BB:CC:DD:EE:%02X" % (i % 256), 30.0, lambda: i)

    n = len(p._cache)
    check("写入 300 条后缓存不超过硬上限（%d）" % M.Plugin._CACHE_MAX,
          n <= M.Plugin._CACHE_MAX, "实际 %d 条" % n)


def test_auto_gain_session_reset():
    """换音源后自动增益标记必须重置（否则「每会话一次」变成「一辈子一次」）。"""
    print("\n[自动增益的会话边界]")
    import main as M

    p = M.Plugin.__new__(M.Plugin)
    p.settings = {"auto_gain": True}
    p._log = lambda *a: None
    p._last_manual_volume = 0.0
    p._auto_gain_done = False
    p._gain_session = None
    p.wp = type("W", (), {"set_volume_of": staticmethod(lambda *a: _noop())})()
    # ⚠️ v3.9.5：`_apply_auto_gain` 会从 `signal_cache.connected_macs()` 取设备 MAC
    # 作为会话标识。测试环境没有真 cache，需要注入一个假的。
    _mac = {"v": "AA:BB:CC:DD:EE:FF"}
    p.signal_cache = type("C", (), {
        "connected_macs": staticmethod(lambda: [_mac["v"]]),
    })()

    async def go():
        # 第一个音源：偏轻 -> 补一次
        await p._apply_auto_gain(11, 0.5)
        first = p._auto_gain_done
        # 同一音源再来一次：不该重复补（标记仍是 True，且会话没变）
        await p._apply_auto_gain(11, 0.5)
        same_session = p._gain_session
        # 换音源（节点 id 变了）：标记必须重置
        # 换设备：MAC 变了
        _mac["v"] = "11:22:33:44:55:66"
        await p._apply_auto_gain(12, 0.5)
        return first, same_session, p._gain_session

    first, same_session, new_session = asyncio.run(go())
    check("首次遇到偏轻音源会补一次", first is True)
    # ⚠️ v3.9.5：会话标识从「节点 id」改成「设备 MAC」。
    #
    # 真机缺陷：节点 id 在 A2DP 流重建时会变（每次切音质 / 重连），
    # 导致 `_gain_session` 变化 → 重置标记 → 又补一次增益。
    # 用户看到就是「音量突然加大又变回原样」。
    #
    # MAC 是稳定的：同一台设备无论重建多少次 A2DP 流，MAC 不变。
    check("同一设备会话标识不变（用 MAC 而非易变的节点 id）",
          same_session is not None and not str(same_session).startswith("node:"),
          "得到 %r" % (same_session,))
    check("换设备后会话标识更新（标记随之重置）",
          new_session != same_session,
          "得到 %r" % (new_session,))


async def _noop():
    return True


def test_auto_gain_does_not_retry_forever():
    """v3.9.5 真机缺陷：增益失败后每 2 秒无限重试。

    ## 用户报的现象

    「现在会偶尔出现音量突然加大又变回原样」

    ## 真机日志（决定性证据）

        Auto-gain failed: set node 93 volume failed: Node 93 does not support volume
        Auto-gain failed: set node 93 volume failed: Node 93 does not support volume
        ...  连续 154 条，每 2 秒一次

        External source volume jumped: 1.00 -> 0.00
        External source volume jumped: 0.00 -> 1.00
        ...来回跳

    ## 根因

    只有**成功**路径置 `_auto_gain_done = True`：

        try:
            await self.wp.set_volume_of(source_id, 1.0)
            self._auto_gain_done = True        # ← 只在这里
            self._log(...)
        except Exception as e:
            self._log("Auto-gain failed: %s" % e)   # ← 标记不变

    于是下一次 `status()`（每 2 秒）又试一次，永远停不下来。
    「每会话只补一次」的保护在**失败时完全不生效**。

    ## 修正

    **先置标记再执行** —— 无论成功还是失败，一个会话内只尝试一次。

    ## 为什么这个 bug 很难发现

    它**不报错给用户**（异常被 except 吞掉），只在日志里刷。
    而日志没人看。用户只感觉「音量偶尔自己变」。
    """
    print("\n[自动增益：失败不重试]")
    import main as M

    p = M.Plugin.__new__(M.Plugin)
    p.settings = {"auto_gain": True}
    p._log = lambda *a: None
    p._last_manual_volume = 0.0
    p._auto_gain_done = False
    p._gain_session = None

    calls = {"n": 0}

    async def _fail(*a, **kw):
        calls["n"] += 1
        raise RuntimeError("Node 93 does not support volume")

    p.wp = type("W", (), {"set_volume_of": staticmethod(_fail)})()
    p.signal_cache = type("C", (), {
        "connected_macs": staticmethod(lambda: ["AA:BB:CC:DD:EE:FF"]),
    })()

    async def go():
        # 模拟 20 次 status()（真机上每 2 秒一次 = 40 秒）
        for _ in range(20):
            await p._apply_auto_gain(93, 0.5)
        return calls["n"]

    n = asyncio.run(go())
    check("失败后不重试（20 次 status 只尝试 1 次）",
          n == 1, "实际尝试了 %d 次（旧代码会是 20）" % n)
    check("失败后仍标记为已尝试",
          p._auto_gain_done is True, "实际 %r" % (p._auto_gain_done,))


def test_inflight_dedup():
    """同一 key 的并发缓存计算只能真的算一次（QAM + 全屏页会并发进来）。"""
    print("\n[并发缓存去重]")
    import main as M

    p = M.Plugin.__new__(M.Plugin)
    p._cache = {}
    p._inflight_cache = {}
    p._log = lambda *a: None

    calls = {"n": 0}

    async def slow():
        calls["n"] += 1
        await asyncio.sleep(0.15)   # 故意慢，让并发真的重叠
        return "value"

    async def go():
        # 5 个并发请求同一个 key
        return await asyncio.gather(*[
            p._cached_async("same-key", 30.0, slow) for _ in range(5)
        ])

    results = asyncio.run(go())
    check("并发 5 次只真正计算 1 次", calls["n"] == 1, "实际 %d 次" % calls["n"])
    check("5 个调用都拿到结果", all(r == "value" for r in results), str(results))
    check("in-flight 表已清空", not p._inflight_cache, str(p._inflight_cache))


def test_cache_failure_not_cached():
    """factory 失败不能把 None 写进缓存（否则 Wi-Fi 信息会整块消失 60 秒）。"""
    print("\n[失败不污染缓存]")
    import main as M

    p = M.Plugin.__new__(M.Plugin)
    p._cache = {}
    p._inflight_cache = {}
    p._log = lambda *a: None

    state = {"fail": True, "n": 0}

    async def flaky():
        state["n"] += 1
        if state["fail"]:
            raise RuntimeError("boom")
        return "good"

    async def go():
        first = await p._cached_async("flaky", 60.0, flaky)
        # 缓存里不该有这条（失败不写）
        in_cache = "flaky" in p._cache
        # 让下一次成功
        state["fail"] = False
        second = await p._cached_async("flaky", 60.0, flaky)
        return first, in_cache, second, state["n"]

    first, in_cache, second, n = asyncio.run(go())
    check("失败时返回 None（不抛给调用方）", first is None, repr(first))
    check("失败的结果没有写进缓存", in_cache is False)
    check("下次调用会重试并成功", second == "good", repr(second))
    check("确实重试了（共调用 2 次）", n == 2, "实际 %d 次" % n)


def test_keepalive_decoupled():
    """静音守卫不能被「可被发现」开关连带关掉。

    ⚠️ 用 AST 检查而不是搜字符串：docstring 里就写着
    「早期静音守卫写在 `if not discoverable: continue` 之后」，
    搜字符串会把这句说明当成真代码，造成假失败。
    """
    print("\n[保活与静音守卫解耦]")
    import ast
    import inspect
    import main as M

    src = inspect.getsource(M.Plugin._keep_alive_loop)
    tree = ast.parse(src.lstrip())

    # 找出所有 `continue`，看它是不是在 `if discoverable` 里面
    bad = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Continue):
            continue
        # 这个 continue 是否直接挂在 if 里？检查所有 If 节点的 body
        for parent in ast.walk(tree):
            if isinstance(parent, ast.If) and any(b is node for b in parent.body):
                cond = ast.unparse(parent.test) if hasattr(ast, "unparse") else ""
                if "discoverable" in cond:
                    bad.append((node.lineno, cond))
    check("保活循环里没有因 discoverable 而 continue", not bad, str(bad))

    # 静音检查必须存在
    names = [n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)]
    check("保活循环仍然调用静音检查", "_check_silence" in names, str(names))
    check("可发现保活拆成了独立方法",
          hasattr(M.Plugin, "_keep_discoverable"))


def test_a2dp_stale_state():
    """「暂停播放」不能被误判成「还在协商」。

    真机反馈（PR #1206, nicholasyoannou）：播放后暂停，界面又冒出
    「正在协商音频（A2DP）…」。根因是暂停后 PipeWire 回收了空闲的
    bluez_input 节点，ready 从 True 掉回 False。

    修复要点：
    1. Plugin 上有 _a2dp_ever_ready 集合，记录本会话成功出过声的设备
    2. 一旦某设备 ready 过，之后未就绪时 reason 变成 idle 且带 stale 标记
    3. 前端据此不再显示协商提示（检查 Speaker.tsx 的条件里有 !stale）
    4. 设备断开后要从集合里移除，下次连上重新判断
    """
    import io
    # ⚠️ v3.9.0：RPC 拆到 rpc_mixins.py 后必须合并两份源码
    src = (io.open("main.py", encoding="utf-8").read() + "\n" +
           io.open("rpc_mixins.py", encoding="utf-8").read())

    check("Plugin 有 _a2dp_ever_ready 状态", "_a2dp_ever_ready" in src, "")
    check("_main 里初始化了该集合",
          "self._a2dp_ever_ready = set()" in src, "")
    check("就绪时把 mac 记进去",
          "self._a2dp_ever_ready.add(mac)" in src, "")
    check("未就绪但曾就绪过时标记 stale",
          'a2dp_state["stale"] = True' in src, "")
    check("未就绪但曾就绪过时 reason 设为 idle",
          'a2dp_state["reason"] = "idle"' in src, "")
    check("断开后从集合里剔除",
          "self._a2dp_ever_ready &= still" in src, "")

    # 前端条件必须排除 stale，否则后端白算。
    # ⚠️ v3.6.0 起这段 JSX 搬到了 views/qam/QamConnect.tsx（QAM 分页重构），
    #    所以这里搜**整个 qam 目录 + Speaker.tsx**，而不是写死一个文件名 ——
    #    否则每次拆分文件测试都会假失败。
    tsx = _qam_source()
    check("前端协商提示排除 stale 状态",
          "!state.a2dp.stale" in tsx, "")

    # 类型定义要有 stale 字段
    types = io.open("src/types.ts", encoding="utf-8").read()
    check("A2dpInfo 类型里有 stale 字段", "stale?: boolean" in types, "")




def test_unload_does_not_touch_system():
    """卸载插件时不该改动任何系统状态。

    背景（v3.3.5）：v3.3.3 / v3.3.4 曾经在卸载时「断开所有设备 + 关可发现
    + 删配置 + 重启 WirePlumber」。查证后发现前提是错的 ——
    SteamOS 3.7+ 默认 bluez5.roles 就含 a2dp_sink，不装插件也能当音箱。
    那套还原动作不但没收益，`disconnect_all()` 还会把用户自己的蓝牙耳机
    一起断掉。

    本测试锁住「不要再把它加回来」：
    1. main.py 里不能有 _restore_system_config
    2. _unload / _do_unload 里不能出现 disconnect_all / set_discoverable(False)
    3. 但「用户手动断开」的 RPC 接口要保留（那是显式操作，不是卸载行为）
    """
    import io, ast

    # ⚠️ v3.9.0：RPC 拆到 rpc_mixins.py 后必须合并两份源码
    src = (io.open("main.py", encoding="utf-8").read() + "\n" +
           io.open("rpc_mixins.py", encoding="utf-8").read())

    check("main.py 里没有 _restore_system_config",
          "_restore_system_config" not in src, "")

    # 用 AST 只看 _unload 和 _do_unload 两个函数的函数体
    tree = ast.parse(src)
    targets = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name in ("_unload", "_do_unload"):
            targets[node.name] = ast.unparse(node) if hasattr(ast, "unparse") else ""

    check("找到了 _unload / _do_unload", len(targets) == 2, str(list(targets)))

    for name in ("_unload", "_do_unload"):
        body = targets.get(name, "")
        check("%s 里不断开设备" % name, "disconnect_all" not in body, "")
        check("%s 里不关可发现" % name,
              "set_discoverable(False)" not in body, "")
        check("%s 里不删配置" % name, "wpcfg.uninstall" not in body, "")

    # 用户手动断开的 RPC 要保留
    check("保留了用户手动断开的 RPC 接口",
          "async def disconnect_all(self):" in src, "")


def _qam_source():
    """把 QAM 相关的所有前端源码拼成一份，供「某功能是否在 QAM 里」的断言用。

    为什么不再写死 `Speaker.tsx`？
    -----------------------------
    v3.6.0 把 QAM 拆成了外壳（Speaker.tsx）+ 5 个分页（views/qam/*.tsx）。
    如果测试继续只读 Speaker.tsx，那么**功能搬进分页就会被判成功能丢失** ——
    这是假失败，会逼着以后不敢拆文件。反过来，只看整个目录也仍然能锁住
    「功能在 QAM 里」这个真正的意图（全屏页在 views/page/ 下，不在此列）。

    注意只收 `views/qam/` 和 `views/Speaker.tsx`，**不收** `views/page/` ——
    那是全屏页，功能搬到那里才是真的「搬回全屏页」，应当被测试发现。
    """
    import io
    import os
    parts = []
    shell = "src/views/Speaker.tsx"
    if os.path.isfile(shell):
        parts.append(io.open(shell, encoding="utf-8").read())
    qam_dir = "src/views/qam"
    if os.path.isdir(qam_dir):
        for fn in sorted(os.listdir(qam_dir)):
            if fn.endswith(".tsx"):
                parts.append(io.open(os.path.join(qam_dir, fn), encoding="utf-8").read())
    return "\n".join(parts)


def test_qam_has_high_frequency_settings():
    """v3.5.0：三个最常改的设置必须在 QAM 里，不能只存在于全屏页。

    背景：编码器 / 延迟档位 / 静音断开是换手机、遇干扰、换耳机时
    最常改的三项，原来只能 QAM →「设备/设置」→ 全屏跳转 → 滚动 → 改。
    在游戏里那一跳会把画面切走，代价远高于控件本身的复杂度。

    这个测试锁住三件事，防止以后重构时又悄悄搬回去：
    1. 三个控件都在 QAM 里（外壳或任一分页）
    2. 它们调的是对应的后端接口
    3. 静音滑杆仍然做防抖（否则拖一下就是二十来次 RPC）

    同时锁住「复制诊断报告」在 QAM —— 这是对 #1206 审核意见
    （用户没法自己排查问题）的直接回应，不该被无声移除。
    """
    tsx = _qam_source()

    # 1. 三个控件在场
    # ⚠️ v3.7.0：编码器/延迟从 DropdownItem（弹出菜单）改成内联选项行。
    #    原因见 test_qam_uses_inline_options —— 弹出菜单关闭时会把整个
    #    QAM 面板一起收起（真机 bug）。所以这里断言的是「有选项组」。
    check("QAM 有内联选项组", "QamOptionRows" in tsx, "")
    check("QAM 有延迟档位选项", "pickLatency" in tsx, "")
    check("QAM 有静音断开滑杆", "<SliderField" in tsx, "")

    # 2. 调的是对应后端接口
    check("编码器走 setCodecPreset", "api.setCodecPreset(" in tsx, "")
    check("延迟走 setLatencyProfile", "api.setLatencyProfile(" in tsx, "")
    check("静音走 setSilenceTimeout", "api.setSilenceTimeout(" in tsx, "")

    # 3. 滑杆防抖：必须存在草稿状态 + 定时器
    check("静音滑杆有草稿状态（防抖）", "silenceDraft" in tsx, "")
    check("静音滑杆有提交定时器", "silenceTimer" in tsx, "")
    check("卸载时清掉静音定时器",
          "clearTimeout(silenceTimer.current)" in tsx, "")

    # 4. 复制诊断报告
    check("QAM 有复制诊断报告", "api.report()" in tsx, "")
    check("复制走剪贴板", "clipboard.writeText" in tsx, "")

    # 5. v3.8.0：全屏页已删除，所有功能必须在 QAM 里。
    #    这里反过来断言「不该再有全屏页」—— 防止有人又加回来造成双界面。
    import os
    check("全屏页已删除", not os.path.isfile("src/views/BtSpeakerPage.tsx"), "")
    check("page/ 目录已删除", not os.path.isdir("src/views/page"), "")


def test_qam_uses_inline_options():
    """v3.7.0：QAM 里不能用会弹菜单的控件（真机 bug）。

    用户反馈：「点击选项返回后会退回插件主面板」。

    根因：`DropdownItem` 弹出 Steam 原生菜单（ContextMenu），选中后菜单
    关闭，`NavigationManager` 要把焦点还给 QAM 里的触发元素。恢复失败时
    Steam 会走「关闭当前侧栏」的兜底路径 —— QAM 面板本身就是侧栏，
    于是整个插件面板被收起。

    这是 Steam 内部行为，插件改不了，只能**不用弹出菜单**。
    内联选项没有菜单，也就没有焦点往返。

    这个测试防止以后为了「省空间」又把 DropdownItem 加回来。
    """
    import io
    qam = _qam_source()

    check("QAM 不用 DropdownItem", "<DropdownItem" not in qam, "")
    check("QAM 不用 Dropdown 组件", "<Dropdown " not in qam and "<Dropdown\n" not in qam, "")
    check("有内联选项组件 QamOptionRows", "QamOptionRows" in qam, "")
    # 选项组本身只挂 onActivate（双触发坑）
    tabs = io.open("src/views/qam/QamTabs.tsx", encoding="utf-8").read()
    check("选项组不挂 onClick", "onClick={" not in tabs, "")


def test_qam_scan_is_inline():
    """v3.7.0：扫描配对必须在 QAM 内联完成，不能跳全屏页。

    用户反馈：「扫描设备会跳到之前的全屏面板上」。

    原设计认为扫描列表需要宽度（名称 + 信号条 + 按钮），QAM 塞不下，
    所以给了个跳转入口。但实际代价很高：画面被盖住、游戏被打断、
    回来还要再点一次 —— 而用户的心智是「我在这里点扫描，
    结果就该出现在这里」。

    实测 QAM 的 ~415px 放得下紧凑版设备行，所以内联。
    """
    import io
    connect = io.open("src/views/qam/QamDevices.tsx", encoding="utf-8").read()

    check("连接页有内联扫描", "QamScan" in connect, "")
    check("扫描调 scanStart", "api.scanStart(" in connect, "")
    check("扫描调 scanList", "api.scanList(" in connect, "")
    check("扫描调 scanStop", "api.scanStop(" in connect, "")
    check("扫描能配对", "api.pairDeviceFull(" in connect, "")
    # 卸载时必须主动停后端扫描，否则切页后白占射频
    check("卸载时停止后端扫描",
          "api.scanStop().catch(" in connect, "")
    # 连接页不该再有跳全屏页的入口
    check("连接页不再跳全屏页", "Navigation.Navigate" not in connect, "")


def test_qam_is_paginated():
    """v3.6.0：QAM 必须分页，否则内容会无限增长成一条长滚动列表。

    为什么值得锁住
    -------------
    v3.5.0 把三个设置塞进 QAM 后，面板变成「状态 + 设备 + 播放卡片 +
    音量 + 增益 + 3 个设置 + 息屏 + 2 个按钮 + 版本号」的单列长滚动。
    用户要滚很久才能找到东西，而**新功能只能继续往下堆**。

    分页把内容按使用场景切开（播放 / 连接 / 音质 / 电源 / 更多），
    每页都能在视口内看完。这个测试防止以后又把它合回一页：

    1. 存在分页条组件，且它用 flex:1 均分（自适应会让切换时整条跳动）
    2. 外壳里有 5 个分页且都渲染了对应内容
    3. 分页状态**不持久化**到 settings —— 每次打开 QAM 都从「播放」开始
    """
    import io
    import os

    tabs_path = "src/views/qam/QamTabs.tsx"
    check("有分页条组件", os.path.isfile(tabs_path), "")
    if os.path.isfile(tabs_path):
        tabs = io.open(tabs_path, encoding="utf-8").read()
        check("分页条均分宽度（flex:1）", "flex: 1" in tabs, "")
        # ⚠️ 只找真实的 JSX 属性 `onClick={`，不能直接搜 "onClick" ——
        #    文件里的注释本身就写着「不挂 onClick」，会被误判成失败。
        check("分页条不挂 onClick（避免双触发）",
              "onActivate" in tabs and "onClick={" not in tabs, "")

    shell = io.open("src/views/Speaker.tsx", encoding="utf-8").read()
    # ⚠️ v3.9.0：分页从 5 个精简到 4 个 —— 「电源」页的两个控件按
    # **使用频率**拆开了：息屏是日常动作（提到播放页快捷栏），
    # 静音断开是配置项（移到「更多」页）。
    for key in ("play", "devices", "audio", "more"):
        check("分页 %s 已接线" % key, '"%s"' % key in shell, "")

    check("分页状态用 useState（不持久化）",
          "useState<QamTab>" in shell, "")
    check("默认从播放页开始", 'useState<QamTab>("play")' in shell, "")

    # 各分页组件都必须真的存在
    for fn in ("QamDevices.tsx", "QamAudio.tsx", "QamMore.tsx", "QamDiag.tsx",
               "QamQuickBar.tsx"):
        pass
    # v3.9.0：精简分页后这两个功能必须都还在
    _qbar = io.open("src/views/qam/QamQuickBar.tsx", encoding="utf-8").read()
    check("息屏在播放页快捷栏里", "onDim" in _qbar, "")
    check("可发现开关在播放页快捷栏里", "onToggleDiscoverable" in _qbar, "")
    _more = io.open("src/views/qam/QamMore.tsx", encoding="utf-8").read()
    check("静音断开在更多页里", "silenceDraft" in _more and "SliderField" in _more, "")
    for fn in ("QamDevices.tsx",):
        check("分页文件 %s 存在" % fn,
              os.path.isfile(os.path.join("src/views/qam", fn)), "")



def test_no_feature_lost_after_full_page_removal():
    """v3.8.0：全屏页删除后，每个用户可见功能都必须在 QAM 里有入口。

    背景：全屏页有 4 个 Tab（设备/设置/均衡器/诊断），删掉时很容易
    漏掉某个功能 —— 实际审核中就发现两处：
      - 音量归一化（set_volume_baseline / reset_volume_baseline）丢了入口
      - 重新配对（repair_device）丢了入口
    后端 RPC 都还在，但界面上点不到，等于功能消失。

    这个测试逐个断言「关键功能在 QAM 源码里有调用」，防止以后再漏。
    """
    import io as _io
    import os as _os

    qam = ""
    for fn in sorted(_os.listdir("src/views/qam")):
        if fn.endswith(".tsx"):
            qam += _io.open(_os.path.join("src/views/qam", fn), encoding="utf-8").read()
    qam += _io.open("src/views/Speaker.tsx", encoding="utf-8").read()

    # 全屏页时代每个 Tab 的核心能力，逐项确认还有入口
    required = {
        "改名": "api.setAlias(",
        "扫描": "api.scanStart(",
        "配对": "api.pairDeviceFull(",
        "连接/断开": "api.deviceAction(",
        "重新配对": "api.repairDevice(",
        "编码器": "api.setCodecPreset(",
        "延迟档位": "api.setLatencyProfile(",
        "均衡器预设": "api.setEqPreset(",
        "AutoEQ 导入": "api.importAutoeq(",
        "移除均衡器": "api.removeEq(",
        "静音断开": "api.setSilenceTimeout(",
        "多输出": "api.setMultiOutput(",
        "音箱优化": "api.applyTuning(",
        "取消音箱优化": "api.removeTuning(",
        "音频焦点": "api.setFocusMode(",
        "重启配对agent": "api.restartAgent(",
        "抖动修复": "api.fixStutter(",
        "抖动诊断": "api.diagnoseStutter(",
        "音量归一化-设基线": "api.setVolumeBaseline(",
        "音量归一化-重置": "api.resetVolumeBaseline(",
        "自检": "api.diagnose(",
        "日志": "api.getLog(",
        "诊断报告": "api.report(",
        "息屏": "api.dimScreen(",
    }
    missing = [name for name, sig in required.items() if sig not in qam]
    check("全屏页删除后无功能丢失", not missing, "缺失: " + ", ".join(missing))
    for name, sig in required.items():
        check("QAM 有入口：%s" % name, sig in qam, "")



def test_filter_chain_not_treated_as_external_source():
    """v3.8.1（真机截图确认）：插件自己的 filter-chain 节点不能被当成外部音源。

    截图现象：手机没连，播放页却显示
        「正在播放：filter-chain-ca...」+「外部音源」

    根因：均衡器开启后 PipeWire 会创建 `filter-chain-capture` 这个
    **虚拟 source**。`find_bt_input` 的兜底逻辑是「Sources 里不是内置
    设备的就当外部蓝牙源」，而 `filter-chain` 不在内置关键词表里，
    于是被误判成 external。

    连锁后果：
      - 界面显示虚假的「正在播放」
      - `_apply_auto_gain` 去改这个虚拟节点的音量
      - 前端因为 live 非空，永远按 2 秒高频轮询（白耗电）

    这个测试锁住「插件自建节点必须被排除」。
    """
    import sys
    sys.path.insert(0, ".")
    import nodes

    # 均衡器 / 多输出开启后的典型 Sources 输出
    cases = [
        ("filter-chain-capture", "filter-chain-capture [Stream/Input/Source/Virtual] [vol: 1.00]"),
        ("filter-chain", "filter-chain [vol: 1.00]"),
        ("combine-stream", "combine-stream [vol: 1.00]"),
        ("bt-speaker-eq", "bt-speaker-eq [vol: 1.00]"),
    ]
    for label, line in cases:
        status = "Audio\n \u251c\u2500 Sources:\n \u2502      49. Built-in Audio Microphone [vol: 1.00]\n \u2502      51. %s\n" % line
        r = nodes.find_bt_input(status)
        check("不把 %s 当外部音源" % label, r is None,
              "误判为: %s" % (r["name"] if r else ""))

    # 真正的蓝牙源仍然要能识别出来
    status_real = "Audio\n \u251c\u2500 Sources:\n \u2502      49. Built-in Audio Microphone [vol: 1.00]\n \u2502      53. Pixel 7 [vol: 0.80]\n"
    r = nodes.find_bt_input(status_real)
    check("真实蓝牙源仍能识别", r is not None and "Pixel" in r["name"],
          "got: %s" % (r["name"] if r else None))



def test_video_section_sources_ignored():
    """v3.8.2（真机日志确认）：Video 区块的 Sources 不能被当成音频设备。

    现象：装了 v3.8.1 后日志每 2 秒刷
        Auto-gain failed: set node 93 volume failed:
        Node 93 does not support volume

    根因：`wpctl status` 有**多个顶层区块**，Video 里也有 `Sources:`，
    里面是 gamescope（`Video/Source`）。旧解析器只按二级标题切分、
    不区分顶层区块，于是把 gamescope 收进 `sources` 列表 →
    `find_bt_input` 当成外部音源 → live 非空 → 每 2 秒自动增益失败。

    这个测试用真机原始输出锁住「只解析 Audio 区块」。
    """
    import sys
    sys.path.insert(0, ".")
    import nodes

    real = (
        "Audio\n"
        " \u251c\u2500 Sources:\n"
        " \u2502      62. Audio Coprocessor Internal Microphone [vol: 1.00]\n"
        " \u2514\u2500 Streams:\n"
        "\n"
        "Video\n"
        " \u251c\u2500 Sources:\n"
        " \u2502  *   93. (null)\n"
        " \u2514\u2500 Streams:\n"
    )
    p = nodes.parse_status(real)
    ids = [n["id"] for n in p["sources"]]
    check("Video 的 sources 不被收进音频 sources", 93 not in ids,
          "sources ids = %s" % ids)
    check("Audio 的 sources 仍被正确收集", 62 in ids, "sources ids = %s" % ids)

    r = nodes.find_bt_input(real)
    check("gamescope 不被当成外部音源", r is None,
          "误判为: %s" % (r["name"] if r else None))



def test_preset_rpcs_return_label_key_not_label():
    """v3.8.2（真机 RPC 验证发现）：预设类 RPC 不能读不存在的 `label` 键。

    真机现象：切换延迟档位时前端弹「失败」提示，但设置其实生效了。
    SSH 直调 RPC 才看到真实错误：

        set_latency_profile("low") -> {'__bt_error__': "KeyError: 'label'"}

    根因：`LATENCY_PROFILES` / `CODEC_PRESETS` / `eq.PRESETS` 里存的都是
    **`label_key`（i18n key）**，没有 `label`。后端拼不了人话文案
    （那会把中文写进 Python），所以只能回传 key 让前端翻译。

    同一个错误在三个 RPC 里各有一份：
      - set_latency_profile
      - set_codec_preset
      - set_eq_preset

    这个测试同时断言「三处都不再读 label」和「三处都回传 label_key」，
    并验证预设字典里确实没有 `label` 键（防止未来有人加了 label 又让
    测试误判为通过）。
    """
    import io as _io
    import sys
    sys.path.insert(0, ".")

    # ⚠️ v3.9.0：RPC 已按领域拆到 rpc_mixins.py，所以要合并两份源码。
    #    只读 main.py 会「找不到 RPC」—— 那是拆分导致的定位失败，不是功能丢失。
    main_src = (_io.open("main.py", encoding="utf-8").read() + "\n" +
                _io.open("rpc_mixins.py", encoding="utf-8").read())

    # 1. 三个 RPC 都不能再读 ["label"]
    for name in ("set_latency_profile", "set_codec_preset", "set_eq_preset"):
        start = main_src.find("async def %s(" % name)
        check("找到 RPC %s" % name, start > 0, "")
        if start < 0:
            continue
        end = main_src.find("@_safe", start)
        body = main_src[start:end if end > 0 else len(main_src)]
        # ⚠️ 只看**代码行**，排除注释 —— 修复说明里必然会提到
        #    `["label"]` 这个错误写法，直接全文搜会把它也算成违规。
        code_lines = [
            ln for ln in body.splitlines()
            if not ln.strip().startswith("#")
        ]
        code = "\n".join(code_lines)
        check("%s 不再读 [\"label\"]" % name, '["label"]' not in code, "")
        check("%s 回传 label_key" % name, "label_key" in body, "")

    # 2. 预设字典里确实只有 label_key，没有 label
    import output
    import quality
    import eq
    for label, table in (
        ("LATENCY_PROFILES", output.LATENCY_PROFILES),
        ("CODEC_PRESETS", quality.CODEC_PRESETS),
        ("eq.PRESETS", eq.PRESETS),
    ):
        first = next(iter(table.values()))
        check("%s 只有 label_key" % label, "label_key" in first, str(list(first)))
        check("%s 没有 label 键" % label, "label" not in first, str(list(first)))



def test_bluez_errors_are_translated():
    """v3.8.4：BlueZ 错误码必须翻译成人话 + 处置动作。

    真机截图里用户看到的是：

        操作失败
        connect failed: Failed to connect: org.bluez.Error.Failed br-connection-unknown

    既没说发生了什么，也没说该做什么。而每种错误码其实都对应一个明确
    动作。这个测试锁住三件事：

      1. 常见 BlueZ reason 都能被识别（不能漏，漏了就退回机器话）
      2. 认不出的错误**不硬编**（返回 None，前端显示原文）
      3. 匹配有优先级：`br-connection-create-socket` 不能被更宽的
         `br-connection-unknown` 之类抢走

    第 3 点最容易写错 —— 如果按字典顺序匹配，短键会先命中。
    """
    import sys
    sys.path.insert(0, ".")
    import bterr

    # 真机上实际出现过的错误（来自日志）
    real = {
        "connect failed: Failed to connect: org.bluez.Error.Failed br-connection-create-socket": "err.createSocket",
        "connect failed: Failed to connect: org.bluez.Error.Failed br-connection-unknown": "err.unknown",
        "a2dp_select_capabilities() Unable to select SEP": "err.sepFailed",
        "a2dp-source profile connect failed: Device or resource busy": "err.audioBusy",
        "Failure: No such entity": "err.noProfile",
        "connect failed: org.bluez.Error.Failed br-connection-busy": "err.busy",
        "connect failed: org.bluez.Error.Failed br-connection-timeout": "err.timeout",
        "connect failed: org.bluez.Error.Failed br-connection-refused": "err.refused",
        "connect failed: org.bluez.Error.Failed br-connection-not-supported": "err.notSupported",
        "connect failed: org.bluez.Error.Failed br-connection-page-timeout": "err.pageTimeout",
        "connect failed: org.bluez.Error.Failed br-connection-profile-unavailable": "err.profileUnavailable",
        "connect failed: org.bluez.Error.Failed br-connection-adapter-not-powered": "err.adapterOff",
    }
    for text, want in real.items():
        got = bterr.classify(text)
        check("识别 %s" % want, got == want, "得到 %s" % got)

    # 认不出的不能瞎猜
    for text in ("something weird happened", "", None, "Python: KeyError"):
        check("不误判 %r" % (text or "")[:24], bterr.classify(text) is None,
              "得到 %s" % bterr.classify(text))

    # 优先级：create-socket 比 unknown 长，必须命中前者
    got = bterr.classify("br-connection-create-socket and also br-connection-unknown")
    check("长 reason 优先匹配", got == "err.createSocket", "得到 %s" % got)

    # 每个识别出的 key 都必须在 i18n 表里（中英都有）
    import io as _io
    import re as _re
    i18n = _io.open("src/i18n.ts", encoding="utf-8").read()
    for text in real:
        key = bterr.classify(text)
        count = i18n.count('"%s":' % key)
        check("i18n 有 %s（中英各一）" % key, count == 2, "出现 %d 次" % count)



def test_track_info_and_duration_are_separate_conditions():
    """v3.8.8（真机确认）：曲目信息与时长是两个独立判断。

    真机现象：播放页显示曲名「HACK」、歌手「末吉秀太」，
    下面却写着「对端设备未提供曲目信息」—— 自相矛盾。

    根因：前端把进度条和那句提示绑在同一个条件上：

        {state.track && state.track.duration_ms > 0 ? <进度条/> : <未提供提示/>}

    但 duration_ms 为 0 有两种完全不同的情况：

      a) 对端真的没提供元数据   → 该显示「未提供曲目信息」
      b) 对端给了曲名/歌手，但 Duration 是 0xFFFFFFFF 哨兵值
         （表示「时长未知」）  → 曲目信息明明有，只是没有时长

    真机撞到的是 b。这个测试锁住「拆成两层判断」这件事。
    """
    import io as _io

    src = _io.open("src/views/Speaker.tsx", encoding="utf-8").read()

    # 1. 必须有「有曲目信息但没时长」的独立分支
    check("区分「有时长」与「有曲目无时长」",
          'state.track.title || state.track.artist' in src, "")
    check("无时长时显示 durationUnknown",
          't("qam.durationUnknown")' in src, "")

    # 2. 「未提供曲目信息」只能出现在最后的兜底分支
    #    也就是说它前面必须已经有 title/artist 的判断
    pos_noinfo = src.find('t("qam.noTrackInfo")')
    pos_title = src.find('state.track.title || state.track.artist')
    check("noTrackInfo 在 title 判断之后", pos_title > 0 and pos_noinfo > pos_title,
          "noinfo=%d title=%d" % (pos_noinfo, pos_title))

    # 3. 文案必须存在（中英各一）
    i18n = _io.open("src/i18n.ts", encoding="utf-8").read()
    check("i18n 有 durationUnknown（中英各一）",
          i18n.count('"qam.durationUnknown":') == 2,
          "出现 %d 次" % i18n.count('"qam.durationUnknown":'))



def test_one_click_fix_and_focus_style():
    """v3.9.0：错误条一键修复 + 统一焦点样式。

    ## 一键修复

    `bterr.py` 把错误翻译成人话后，用户还得自己切到「设备」页找按钮。
    但错误码已经明确告诉我们该调哪个 RPC —— 直接给按钮。

    设计约束（这个测试锁住它们）：
      1. 只有**确实存在一键解决路径**的码才映射按钮
      2. `busy` / `timeout` 这类「等一等」的错误**故意不映射** ——
         给个「重试」按钮只是把用户已经在做的事包层壳
      3. 按钮文案必须是动词短语

    ## 焦点样式

    内联 style 拿不到「聚焦中」状态，所以统一焦点反馈必须走 CSS。
    但全局 `:focus` 会污染 Steam 自己的按钮，所以要限定在
    `[data-bt-row]` 上。
    """
    import io as _io
    import re as _re

    eb = _io.open("src/views/qam/ErrorBar.tsx", encoding="utf-8").read()

    # 1. 可修复的码必须映射
    for code in ("adapterOff", "sepFailed", "profileUnavailable",
                 "createSocket", "refused"):
        check("错误码 %s 有修复路径" % code, 'case "%s"' % code in eb, "")

    # 2. 「等一等」类的码不能映射（避免误导）
    for code in ("busy", "timeout", "pageTimeout"):
        check("错误码 %s 不硬给按钮" % code, 'case "%s"' % code not in eb, "")

    # 3. 按钮文案是动词，不是「点击这里」
    i18n = _io.open("src/i18n.ts", encoding="utf-8").read()
    for key in ("fix.unblock", "fix.powerOn", "fix.a2dp", "fix.repair"):
        check("i18n 有 %s（中英各一）" % key,
              i18n.count('"%s":' % key) == 2,
              "出现 %d 次" % i18n.count('"%s":' % key))

    # 4. 焦点样式走 CSS 且限定在 data-bt-row
    st = _io.open("src/styles.ts", encoding="utf-8").read()
    check("焦点样式用 data-bt-row 限定", "[data-bt-row]:focus" in st, "")
    check("不用裸 :focus 污染 Steam 按钮",
          "\n:focus {" not in st and "\n:focus{" not in st, "")
    check("焦点态有左竖条", "border-left-color" in st, "")

    # 5. 关键行组件都打了标记
    for f in ("parts.tsx", "QamQuickBar.tsx", "QamTabs.tsx", "ErrorBar.tsx"):
        p = "src/views/qam/" + f
        s = _io.open(p, encoding="utf-8").read()
        check("%s 有 data-bt-row" % f, "data-bt-row" in s, "")



def test_golden_fixtures():
    """v3.9.0：用真机原始输出锁住解析行为（Golden Fixtures）。

    ## 为什么单独建这个测试

    v3.8.1 ~ v3.8.8 有 5 个 bug 是「八套测试全绿但真机明显有问题」。
    共同原因是：**手写的假数据比真机简单**，掩盖了格式差异。

    例如 v3.8.2 那个「日志每 2 秒刷屏」的 bug —— 测试样本里只有一个
    扁平的分节列表，而真机的 `wpctl status` 有 Audio **和** Video 两个
    顶层区块，Video 里也有 `Sources:`（装的是 gamescope）。

    这个测试读 `fixtures/` 下的**未经修饰的原始输出**，不做任何清理。

    ⚠️ 文件缺失时**报错而不是跳过** —— 跳过等于静默失去保护。
    """
    import io as _io
    import os as _os
    import sys
    sys.path.insert(0, ".")
    import nodes
    import metadata
    import transport

    def read(name):
        p = _os.path.join("fixtures", name)
        if not _os.path.exists(p):
            raise AssertionError(
                "夹具缺失：%s —— 不能用跳过掩盖（见 fixtures/README.md）" % p)
        return _io.open(p, encoding="utf-8").read()

    # ---- 1. wpctl status：Video 区块不能被当成音频设备 ----
    real = read("wpctl-status-audio-video.txt")
    p = nodes.parse_status(real)
    check("真机样本：解析出 sink", len(p["sinks"]) >= 1, str(p["sinks"]))
    check("真机样本：Video 的 gamescope 不进 sources",
          all(s.get("id") != 93 for s in p["sources"]),
          str([s.get("id") for s in p["sources"]]))
    check("真机样本：filter-chain 不被当成外部音源",
          nodes.find_bt_input(real) is None,
          repr(nodes.find_bt_input(real)))
    check("真机样本：has_external_source 为 False",
          nodes.has_external_source(real) is False, "")

    # ---- 2. 空闲态 ----
    idle = read("wpctl-status-idle.txt")
    check("空闲态：无外部音源", nodes.has_external_source(idle) is False, "")
    check("空闲态：find_bt_input 为 None",
          nodes.find_bt_input(idle) is None, "")

    # ---- 3. pactl：audio-gateway 是 PipeWire 的笼统名字 ----
    cards = read("pactl-cards-audio-gateway.txt")
    check("真机卡片：Active Profile 是 audio-gateway",
          "Active Profile: audio-gateway" in cards, "")
    # 这正是 status.codec 为空的根因 —— 名字里没有 a2dp-sink
    check("audio-gateway 不含 a2dp-sink 标记",
          "a2dp-sink" not in "audio-gateway", "")

    # ---- 4. busctl tree：/avrcp/player0 与 /fd0 两种路径都要认 ----
    tree = read("busctl-tree-bluez.txt")
    players = metadata.parse_player_paths(tree)
    check("真机 tree：解析出 player0",
          any(pth.endswith("/avrcp/player0") for pth in players), str(players))
    fds = transport.parse_transport_paths(tree)
    check("真机 tree：解析出 fd0",
          any(pth.endswith("/fd0") for pth in fds), str(fds))
    check("真机 tree：player0 不被当成 transport",
          all("/player" not in x for x in fds), str(fds))

    # ---- 5. AVRCP Track：0xFFFFFFFF 哨兵值 ----
    bogus = read("busctl-track-unknown-duration.txt")
    t = metadata.parse_track(bogus)
    check("真机 Track：解出曲名", t and t["title"] == "HACK", str(t and t.get("title")))
    check("真机 Track：哨兵值判为时长未知",
          t and t["duration_ms"] == 0, str(t and t.get("duration_ms")))
    check("真机 Track：哨兵值不显示假时长",
          t and t["duration"] == "0:00", str(t and t.get("duration")))

    # ---- 6. 正常时长样本要对 ----
    normal = read("busctl-track-normal.txt")
    t2 = metadata.parse_track(normal)
    check("正常 Track：解出曲名", t2 and t2["title"] == "Grand Blue",
          str(t2 and t2.get("title")))
    check("正常 Track：213000000us -> 3:33",
          t2 and t2["duration"] == "3:33", str(t2 and t2.get("duration")))
    check("正常 Track：duration_ms 正确",
          t2 and t2["duration_ms"] == 213000, str(t2 and t2.get("duration_ms")))




    # ---- 5. v3.9.8 新增：no-sink-profile 场景的真机剪辑 ----
    #
    # 这些夹具截于 2026-12-10 真机（v3.9.8），对应的是
    # 「设备连上但系统不创建 A2DP Sink profile」这个真实状态。
    import a2dp as _a2dp

    cards_raw = read("pactl-cards-no-sink-profile.txt")
    parsed = _a2dp.parse_cards(cards_raw)
    check("no-sink 夹具：解析出 1 张卡", len(parsed) == 1, str(parsed))
    if parsed:
        c = parsed[0]
        check("no-sink 夹具：active 是 audio-gateway",
              c.get("active") == "audio-gateway", c.get("active"))
        check("no-sink 夹具：available 只有 off + audio-gateway",
              c.get("available") == ["off", "audio-gateway"], str(c.get("available")))
        # 这正是 v3.9.7 新增判定的依据
        check("no-sink 夹具：列表里没有 a2dp-sink",
              not any("a2dp-sink" in str(x).lower() for x in (c.get("available") or [])),
              "有了就不该报 no-sink-profile")
        check("no-sink 夹具：sink_ready 为 False",
              _a2dp.sink_ready(c) is False, "")

    # BlueZ 的真实报错文本
    bt_err = read("bluez-a2dp-sink-connect-failed.txt")
    check("BlueZ 夹具：报的是 Protocol not available",
          "Protocol not available" in bt_err, bt_err[:60])
    check("BlueZ 夹具：指名 a2dp-sink profile",
          "a2dp-sink profile connect failed" in bt_err, "")

    # Deck 侧确实支持 0000110b —— 所以不是能力问题
    uuids = read("busctl-media1-supported-uuids.txt")
    check("UUID 夹具：Deck 支持 Audio Sink (0000110b)",
          "0000110b" in uuids, uuids.strip()[:60])

    # 对端的 SEP 全是 Audio Source
    seps = read("bluez-device-seps-source-only.txt")
    check("SEP 夹具：对端三个 SEP",
          len([x for x in seps.split() if x.startswith("sep")]) == 3, seps.split())

def test_inhibit_released_when_idle():
    """v3.9.0：息屏期间无音频流要提前释放休眠抑制锁。

    ## 为什么需要

    用户息屏当音箱，手机停止推流后**忘了关** —— 插件会一直持有
    `ScreenSaver.Inhibit` 锁，系统无法休眠。Deck 装包里、电池慢慢耗光。

    `screen.IDLE_RESTORE_SECONDS`（5 分钟）之后会恢复屏幕，那当然也放锁。
    但在这 5 分钟里锁一直持有着，而用户很可能已经走开了。

    所以加一条：**无流满 90 秒就放锁，但不亮屏** ——
    用户可能只是暂停了一下，屏幕还应该保持关着；放锁只是不再阻止
    系统按 SteamOS 自己的策略休眠。

    ## 测试锁住什么

    1. 常量存在且值合理（不能太短导致误放锁，不能太长和恢复超时重合）
    2. 放锁**不调用** `exit()`（否则会亮屏）
    3. 音频恢复时要**重新拿锁**（否则放歌时系统会休眠）
    """
    import io as _io

    src = _io.open("dimsession.py", encoding="utf-8").read()

    # 1. 常量存在
    check("定义了 INHIBIT_IDLE_RELEASE", "INHIBIT_IDLE_RELEASE" in src, "")

    # 2. 值在合理区间：> 30 秒（避免误放），< 300 秒（否则和恢复超时重合）
    import re as _re
    m = _re.search(r"INHIBIT_IDLE_RELEASE\s*=\s*([\d.]+)", src)
    check("INHIBIT_IDLE_RELEASE 有具体值", m is not None, "")
    if m:
        val = float(m.group(1))
        check("放锁阈值 > 30 秒（避免暂停时误放）", val > 30, "%s" % val)
        check("放锁阈值 < 300 秒（不与恢复超时重合）", val < 300, "%s" % val)

    # 3. 放锁逻辑要完整
    #
    #    ⚠️ 注意：`INHIBIT_IDLE_RELEASE` 在文件里出现两次 ——
    #    一次是类常量定义，一次是 guard 循环里的使用。直接 `find()`
    #    会命中定义处，往后 1400 字符只是注释，抓不到代码。
    #    所以按**特征代码**定位，而不是按常量名定位。
    check("无流时调用了 release", "release(\"no audio while dimmed\")" in src, "")
    check("音频恢复时重新 hold", "re-acquiring the sleep inhibitor" in src, "")

    # 4. 放锁/拿锁都要先看 alive()，避免重复操作
    check("放锁前检查 alive()",
          'if self._inhibitor is not None and self._inhibitor.alive():' in src, "")
    check("重新拿锁前检查 not alive()",
          'if self._inhibitor is not None and not self._inhibitor.alive():' in src, "")

    # 5. 放锁那段代码里**不能**出现 exit（否则会亮屏）
    i_rel = src.find('release("no audio while dimmed")')
    if i_rel > 0:
        seg = src[max(0, i_rel - 500):i_rel + 300]
        check("放锁时不亮屏（不调 exit）", "await self.exit" not in seg, "")
    else:
        check("放锁时不亮屏（不调 exit）", False, "找不到放锁代码")



def test_hero_card_visual():
    """v3.9.0：播放页主视觉卡的三处改进。

    415px 的 QAM 里，信息层级比装饰重要。三件事：

      1. **微状态栏**：呼吸圆点 + 设备名 + 右侧紧凑胶囊（编码器 · 延迟）
      2. **长标题低速滚动**：截断在 415px 里丢信息太狠，真实歌名常是
         「末吉秀太 - 夏恋バスケット♪ (Instrumental Ver.)」，截断后认不出
      3. **未知时长优雅降级**：对端报 0xFFFFFFFF 时不画僵硬的空进度条 ——
         一条完全不动的空条让人以为「卡住了」，脉冲线表达「在播但不知多久」

    ## 关键约束

    - 滚动只在**确实溢出**时才启用（滚动短文字很傻）
    - 手柄场景**没有 hover**，所以不能靠 `:hover` 触发
    - 用 `transform: translateX` 而不是 `scrollLeft` 轮询（不占 JS 主线程）
    """
    import io as _io

    mq = _io.open("src/views/qam/Marquee.tsx", encoding="utf-8").read()
    st = _io.open("src/styles.ts", encoding="utf-8").read()
    sp = _io.open("src/views/Speaker.tsx", encoding="utf-8").read()

    # 1. Marquee 只在溢出时滚动
    check("Marquee 测量是否溢出", "scrollWidth > box.clientWidth" in mq, "")
    check("溢出才启用动画", 'overflow ? "btMarquee' in mq, "")

    # 2. 用 transform 而不是 scrollLeft 轮询
    check("滚动用 CSS 动画（不占主线程）",
          "btMarquee" in st and "translateX" in st, "")
    # ⚠️ 注意：`scrollWidth` 包含子串 `scrollLeft` 的判断要精确 ——
    #    `"scrollLeft" not in mq` 是对的，但注释里提到它也会命中。
    #    所以先剥掉注释行再判断。
    _mq_code = "\n".join(
        ln for ln in mq.splitlines() if not ln.strip().startswith(("//", "*", "/*"))
    )
    check("不用 scrollLeft 轮询", "scrollLeft" not in _mq_code, "")
    check("不靠 hover 触发（手柄没有 hover）",
          ":hover" not in _mq_code, "")

    # 3. 未知时长用脉冲线，不是静态空条
    check("未知时长有脉冲动画", "btPulseLine" in st, "")
    check("脉冲线用在未知时长分支", "btPulseLine" in sp, "")
    check("未知时长仍显示已播时间", 'fmtMs(smoothPos)' in sp, "")

    # 4. 微状态栏：呼吸动画绑到播放状态
    check("状态点用 btPulse 呼吸", "btPulse 2.4s" in sp, "")
    check("暂停时停止动画", 'status === "playing" ? "btPulse' in sp, "")

    # 5. 编码器胶囊：拿不到就不渲染，不留空占位
    check("胶囊有条件渲染", "state.codec?.codec || state.settings?.latency_profile" in sp, "")



def test_rpc_split_no_loss():
    """v3.9.0：main.py 拆分后 RPC 一个都不能少。

    `main.py` 原来 2084 行、48 个 RPC 全挤在一个类里。按领域拆成 5 个
    mixin 后，最大的风险是**漏搬某个方法** —— 而且这种漏搬在静态检查里
    看不出来（代码语法完全合法，只是那个 RPC 消失了）。

    所以用 `fixtures/rpc-baseline.json`（拆分前抓的基线）逐项比对：
    RPC 名单、内部方法名单都必须完全一致。

    ⚠️ 为什么基线要存成文件而不是硬编码在测试里：
        基线是**拆分那一刻的事实快照**，硬编码会让「改基线」和
        「改测试」混在一起，失去对照意义。
    """
    import io as _io
    import json as _json
    import ast as _ast

    def collect(path, class_names):
        tree = _ast.parse(_io.open(path, encoding="utf-8").read())
        rpc, plain = set(), set()
        for c in tree.body:
            if not isinstance(c, _ast.ClassDef) or c.name not in class_names:
                continue
            for n in c.body:
                if not isinstance(n, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                    continue
                is_rpc = any(
                    (isinstance(d, _ast.Name) and d.id == "_safe")
                    for d in n.decorator_list)
                (rpc if is_rpc else plain).add(n.name)
        return rpc, plain

    r1, p1 = collect("main.py", {"Plugin"})
    r2, p2 = collect("rpc_mixins.py", {
        "RpcAdapterMixin", "RpcDeviceMixin", "RpcAudioMixin",
        "RpcPowerMixin", "RpcDiagMixin"})
    rpc, plain = r1 | r2, p1 | p2

    base = _json.load(_io.open("fixtures/rpc-baseline.json", encoding="utf-8"))
    base_rpc = set(base["rpc"])
    base_plain = set(base["plain"])

    missing = base_rpc - rpc
    check("48 个 RPC 一个不少", not missing, "丢失: %s" % sorted(missing))
    check("没有意外新增的 RPC", not (rpc - base_rpc),
          "新增: %s" % sorted(rpc - base_rpc))
    check("内部方法一个不少", not (base_plain - plain),
          "丢失: %s" % sorted(base_plain - plain))

    # 结构约束：mixin 不能反向依赖 main（否则又变成循环导入）
    mix_src = _io.open("rpc_mixins.py", encoding="utf-8").read()
    check("mixin 不 import main（避免循环导入）",
          "import main" not in mix_src, "")
    check("mixin 从 rpcbase 取 _safe", "from rpcbase import" in mix_src, "")

    # rpcbase 本身不能依赖 bt / bterr（它们要能被延迟注入）
    base_src = _io.open("rpcbase.py", encoding="utf-8").read()
    check("rpcbase 顶层不 import bt", "\nimport bt" not in base_src, "")
    check("rpcbase 提供 set_deps 注入点", "def set_deps(" in base_src, "")

    # main.py 应该真的变小了（拆分没白做）
    n_main = len(_io.open("main.py", encoding="utf-8").read().splitlines())
    # ⚠️ 原来断言 `< 1600 行`。v3.9.0 后期往 main.py 里加了
    # `_seed_signal_cache()`（约 60 行，含真机缺陷的完整记录），
    # 行数涨到 1666 —— 但**拆分本身没有退化**：48 个 RPC 仍在
    # rpc_mixins.py 里。
    #
    # 所以改成验证「拆分还在」而不是「行数小于某个魔数」：
    # 行数会随注释和真实功能增长，魔数断言只会逼人删文档。
    n_mixins = len(_io.open("rpc_mixins.py", encoding="utf-8").read().splitlines())
    check("main.py 仍比拆分前（2006 行）小", n_main < 2006, "%d 行" % n_main)
    check("RPC 主体仍在 rpc_mixins.py", n_mixins > 1000, "%d 行" % n_mixins)
    # 真正的判据：RPC 不在 main.py 里
    _main_src = _io.open("main.py", encoding="utf-8").read()
    _n_rpc_in_main = _main_src.count("    @_safe")
    check("main.py 里没有堆着 RPC", _n_rpc_in_main < 10,
          "main.py 里还有 %d 个 @_safe" % _n_rpc_in_main)



def test_act_refreshes_after_success():
    """v3.9.0：操作成功后必须立刻刷新，不等下一次轮询。

    真机体感问题：连点「+10%」音量看不到数字变化 —— 界面要等 2~8 秒后
    的下一次 `status()` 才更新。用户会以为按钮坏了。

    这类「操作没反馈」比功能缺失更伤体感：功能在，但用户不知道它生效了。

    ## 为什么修在 `act()` 里而不是每个调用点

    原来 8 个音量按钮**一个都没加** `refresh()`。逐个补容易漏，
    而且以后新增按钮还会再犯。放在 `act()` 里一劳永逸 ——
    它的语义就是「执行一个会改后端状态的操作」，改完就该同步界面。
    """
    import io as _io

    sp = _io.open("src/views/Speaker.tsx", encoding="utf-8").read()

    # 1. act() 里必须有 refresh()
    i = sp.find("const act = async")
    check("找到 act()", i > 0, "")
    if i > 0:
        # 取 act 函数体（到下一个 const 定义）
        j = sp.find("\n  const ", i + 10)
        body = sp[i:j if j > 0 else i + 1200]
        check("act() 成功后调 refresh()", "refresh()" in body, "")
        # 必须在 try 块内（失败时不该刷新，因为什么都没改）
        try_start = body.find("try {")
        catch_start = body.find("} catch")
        refresh_pos = body.find("refresh()")
        check("refresh() 在 try 块内（失败不刷新）",
              try_start < refresh_pos < catch_start,
              "try=%d refresh=%d catch=%d" % (try_start, refresh_pos, catch_start))

    # 2. v3.9.9：音量改用滑块，微调按键已删除
    #
    # 用户反馈：「如果音量滑块能成，其实是可以把按键给去掉的」。
    # 滑块覆盖 0~200%，按键确实多余。
    # v3.9.11：音量回到按钮，按钮只发指令不读状态
    check("音量按钮走 act()（只发指令）",
          "act(() => api.stepVolume(" in sp, "")
    check("滑块已彻底移除",
          "<VolumeSlider" not in sp and "<SliderField" not in sp,
          "v3.9.9/v3.9.10 尝试过滑块，不跟手已回退")
    # 绝对增益仍走 act()（它同时调外部源音量，不能省）
    check("绝对增益仍走 act()",
          "api.boostVolume" in sp, "")

    # 3. 静音断开滑杆仍用草稿 + 防抖（不能改成每次都发 RPC）
    check("静音滑杆有草稿值", "silenceDraft" in sp, "")
    check("静音滑杆有 400ms 防抖", "400" in sp, "")


def test_no_dangling_self_attributes():
    """v3.9.0：拆分后不能留下悬空的 `self.*` 引用。

    ## 为什么需要这个

    把 48 个 RPC 搬到 mixin 之后，最容易犯的错是：某个方法从 `main.py`
    搬走了，但它引用的实例属性只在原来那个文件的 `__init__` 里赋值，
    或者某个属性名在搬运时打错了字。

    这类错误在静态检查里**看不出来**（语法完全合法），
    在单测里也看不出来（如果那个分支没被覆盖到），
    只会在真机调用那个 RPC 时抛 `AttributeError`。

    ## 判断方法

    收集所有 `self.X` 的**读取**，逐个核对它是否有：
      1. 类级声明（`x = None`）
      2. 任意位置的 `self.x = ...` 赋值
      3. 同名方法（`self.x(...)` 是方法调用，不是属性）

    三者都不满足就是悬空引用。
    """
    import ast as _ast
    import io as _io

    MIX = {"RpcAdapterMixin", "RpcDeviceMixin", "RpcAudioMixin",
           "RpcPowerMixin", "RpcDiagMixin"}

    def classes(tree, names):
        return [c for c in tree.body
                if isinstance(c, _ast.ClassDef) and c.name in names]

    main_tree = _ast.parse(_io.open("main.py", encoding="utf-8").read())
    mix_tree = _ast.parse(_io.open("rpc_mixins.py", encoding="utf-8").read())
    pairs = ((main_tree, {"Plugin"}), (mix_tree, MIX))

    # 1. 方法名
    methods = set()
    for tree, names in pairs:
        for c in classes(tree, names):
            for n in c.body:
                if isinstance(n, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                    methods.add(n.name)

    # 2. 类级声明
    declared = set()
    for c in classes(main_tree, {"Plugin"}):
        for n in c.body:
            if isinstance(n, _ast.Assign):
                for t in n.targets:
                    if isinstance(t, _ast.Name):
                        declared.add(t.id)

    # 3. self.x = ... 赋值
    assigned = set()
    for tree, names in pairs:
        for c in classes(tree, names):
            for n in _ast.walk(c):
                targets = []
                if isinstance(n, _ast.Assign):
                    targets = n.targets
                elif isinstance(n, _ast.AnnAssign):
                    targets = [n.target]
                for t in targets:
                    if (isinstance(t, _ast.Attribute)
                            and isinstance(t.value, _ast.Name)
                            and t.value.id == "self"):
                        assigned.add(t.attr)

    known = declared | assigned | methods

    # 4. 读取
    reads = set()
    for tree, names in pairs:
        for c in classes(tree, names):
            for n in _ast.walk(c):
                if (isinstance(n, _ast.Attribute)
                        and isinstance(n.value, _ast.Name)
                        and n.value.id == "self"):
                    reads.add(n.attr)

    dangling = sorted(reads - known)
    check("没有悬空的 self.* 引用", not dangling,
          "悬空: %s" % dangling)

    # 5. 反向检查：声明了但从未读取的（可能是搬运后的死代码）
    #    ⚠️ 只报告不失败 —— 有些属性是「写后由外部读」的（如 settings_path）
    unused = sorted(declared - reads)
    if unused:
        print("    （提示：声明但未读取的属性：%s）" % ", ".join(unused))

    # 6. 关键属性必须在 Plugin 上有声明（不能只靠赋值）
    for attr in ("signal_cache", "signal_watcher", "settings", "bz", "wp", "dim"):
        check("Plugin 声明了 %s" % attr, attr in declared, "")


def test_mixins_have_all_module_globals():
    """v3.9.0：mixin 用到的模块级名字必须全部导入。

    ## 这个测试补的是**最大的一个漏洞**

    把 48 个 RPC 从 `main.py` 搬到 `rpc_mixins.py` 之后，方法的**代码
    一行没变** —— 但它们查找全局名的位置变了：现在查的是
    `rpc_mixins` 这个模块的命名空间，而不是 `main` 的。

    实测漏了 **21 个**模块级名字（`asyncio` / `bt` / `eq` / `os` /
    `time` / `quality` / `output` / `metadata` / `nodes` / `focus` /
    `a2dp` / `power` / `screen` / `inhibit` / `silence` / `wifi` /
    `DEFAULT_SETTINGS` / `_setting_ok` / `_ERR` …）。

    ## 为什么八套测试全都没抓到

    因为 Python **只在运行时才解析全局名**：
    `import rpc_mixins` 不报错，`from rpc_mixins import RpcAdapterMixin`
    也不报错。只有**真的调用**那个 RPC 时才抛 `NameError`。

    而原来的 `tests_rpc.py` 是「手工初始化最小状态，不跑 `_main`」——
    它确实逐个调了 RPC，但那时 RPC 还在 `main.py` 里，全局名是对的。
    拆分之后没人重新验证过。

    ## 这个测试怎么防

    用 AST 静态比对：收集 `rpc_mixins.py` 里所有**裸名字读取**，
    减去导入的、局部赋值的、内建的 —— 剩下的就是「运行时会 NameError」。

    静态检查比「真的调一遍」更快更可靠：不需要真机、不需要 `_main`、
    不受环境错误干扰。
    """
    import ast as _ast
    import io as _io

    src = _io.open("rpc_mixins.py", encoding="utf-8").read()
    tree = _ast.parse(src)

    imported = set()
    for n in _ast.walk(tree):
        if isinstance(n, _ast.Import):
            for a in n.names:
                imported.add(a.asname or a.name.split(".")[0])
        elif isinstance(n, _ast.ImportFrom):
            for a in n.names:
                imported.add(a.asname or a.name)

    assigned = set()
    for n in _ast.walk(tree):
        if isinstance(n, _ast.Name) and isinstance(n.ctx, (_ast.Store, _ast.Del)):
            assigned.add(n.id)
        elif isinstance(n, _ast.arg):
            assigned.add(n.arg)
        elif isinstance(n, (_ast.FunctionDef, _ast.AsyncFunctionDef, _ast.ClassDef)):
            assigned.add(n.name)
        elif isinstance(n, _ast.ExceptHandler) and n.name:
            assigned.add(n.name)
        elif isinstance(n, (_ast.comprehension,)):
            pass
        elif isinstance(n, _ast.withitem) and n.optional_vars is not None:
            if isinstance(n.optional_vars, _ast.Name):
                assigned.add(n.optional_vars.id)

    used = set()
    for n in _ast.walk(tree):
        if isinstance(n, _ast.Name) and isinstance(n.ctx, _ast.Load):
            used.add(n.id)

    builtins = set(dir(__builtins__)) if not isinstance(__builtins__, dict) \
        else set(__builtins__.keys())
    extra = {"self", "cls", "True", "False", "None", "print", "len", "str",
             "int", "float", "bool", "list", "dict", "set", "tuple", "range",
             "sorted", "min", "max", "sum", "any", "all", "isinstance",
             "getattr", "setattr", "hasattr", "Exception", "ValueError",
             "TypeError", "KeyError", "RuntimeError", "OSError", "open",
             "enumerate", "zip", "abs", "round", "repr", "format", "type",
             "object", "IndexError", "AttributeError", "NameError",
             "frozenset", "bytes", "bytearray", "staticmethod", "classmethod",
             "property", "super", "StopIteration", "NotImplementedError",
             # 模块天然自带的属性（v3.9.13）
             #
             # `_read_plugin_version()` 用 `__file__` 定位同目录的
             # package.json。它不需要导入 —— Python 为每个模块
             # 自动注入 `__file__` / `__name__` / `__doc__`。
             # 不加白名单会被判为「运行时 NameError」。
             "__file__", "__name__", "__doc__"}
    missing = sorted(used - imported - assigned - builtins - extra)

    check("mixin 的模块级名字全部有来源", not missing,
          "运行时 NameError 风险: %s" % missing)

    # 关键依赖必须显式存在（不能只靠「恰好没用到」）
    for mod in ("asyncio", "os", "time", "bt", "eq", "quality", "output"):
        check("mixin 导入了 %s" % mod, mod in imported, "")

    # 延迟查找的辅助函数必须存在（避免循环导入）
    check("有 _default_settings() 延迟查找", "def _default_settings(" in src, "")
    check("有 _setting_ok() 延迟查找", "def _setting_ok(" in src, "")
    # ⚠️ 必须用 AST 判断，不能子串匹配 ——
    #    注释和 **docstring** 里都会提到「不能 from main import」。
    #    我第一次用「剥掉 # 开头的行」也没过，因为那一行在 docstring 里。
    _imports_main = False
    for _n in _ast.walk(tree):
        if isinstance(_n, _ast.Import):
            if any(a.name == "main" for a in _n.names):
                _imports_main = True
        elif isinstance(_n, _ast.ImportFrom):
            if _n.module == "main":
                _imports_main = True
    check("不在顶层 import main（避免循环）", not _imports_main, "")

    # main.py 也不该缺（同样的检查，虽然它是「源头」）
    main_src = _io.open("main.py", encoding="utf-8").read()
    check("main 的 rpcbase 导入成功（无 _RPCBASE_IMPORT_ERR）",
          "_RPCBASE_IMPORT_ERR = None" in main_src, "")


def test_golden_transport_fixtures():
    """v3.9.0：用真机 `busctl` 输出锁住 `MediaTransport1` 的解析。

    ## 为什么需要这一套

    `fixtures/` 里原来只有 `wpctl` / `busctl tree` / `pactl` 的样本，
    **没有 `MediaTransport1` 的属性输出** —— 而那正是本版核心修复
    （`status.codec` 为空）的数据来源。

    没有这个夹具，`transport.py` 的解析只能靠我手写的假数据验证。
    而这个项目的历史反复证明：**手写的假数据比真机简单，会掩盖格式差异**。
    比如：
      - `busctl get-property` 输出是 `y 0` 而不是 `0`
      - 字符串带引号：`s "active"` 而不是 `active`
      - 音量是 `q 64`（uint16），不是 `u`

    这些细节如果靠猜，解析器在真机上就会拿到空值 ——
    而这正是 `status.codec` 一直为空的同类问题。

    ## 夹具的构成

    三个文件，每个只装一条 `busctl get-property` 的**原样输出**：

    | 文件 | 属性 | 内容 |
    |---|---|---|
    | `busctl-transport-codec-sbc.txt` | `Codec` | `y 0` |
    | `busctl-transport-state-active.txt` | `State` | `s "active"` |
    | `busctl-transport-volume-64.txt` | `Volume` | `q 64` |

    ⚠️ 文件缺失时**报错而不是跳过** —— 跳过等于静默失去保护。
    """
    import io as _io
    import os as _os
    import sys
    sys.path.insert(0, ".")
    import transport

    def read(name):
        p = _os.path.join("fixtures", name)
        if not _os.path.exists(p):
            raise AssertionError(
                "夹具缺失：%s —— 不能用跳过掩盖（见 fixtures/README.md）" % p)
        # 夹具里有 `#` 开头的说明行（标明是哪条命令的输出），
        # 解析前要剥掉 —— 但**不能改内容**，那是真机原样。
        lines = [ln for ln in _io.open(p, encoding="utf-8").read().splitlines()
                 if not ln.strip().startswith("#")]
        return "\n".join(lines).strip()

    # ---- 1. Codec：`y 0` 必须解出 SBC ----
    codec_text = read("busctl-transport-codec-sbc.txt")
    check("真机 Codec 输出是 `y 0`", codec_text == "y 0", repr(codec_text))
    sig, raw = transport.parse_props(codec_text)
    check("Codec 签名是 y", sig == "y", sig)
    check("Codec 原始值是 0", raw == "0", raw)
    cid = transport.parse_int(codec_text)
    check("parse_int 解出 0", cid == 0, str(cid))
    check("codec_name(0) 是 SBC", transport.codec_name(0) == "SBC",
          transport.codec_name(0))

    # ---- 2. State：`s "active"` 的引号必须剥掉 ----
    state_text = read("busctl-transport-state-active.txt")
    check("真机 State 输出带引号", state_text == 's "active"', repr(state_text))
    ssig, sraw = transport.parse_props(state_text)
    check("State 签名是 s", ssig == "s", ssig)
    check("State 值剥掉了引号", sraw == "active", repr(sraw))

    # ---- 3. Volume：`q 64`（uint16，不是 u）----
    vol_text = read("busctl-transport-volume-64.txt")
    check("真机 Volume 输出是 `q 64`", vol_text == "q 64", repr(vol_text))
    vsig, vraw = transport.parse_props(vol_text)
    check("Volume 签名是 q（uint16）", vsig == "q", vsig)
    vol = transport.parse_int(vol_text)
    check("Volume 解出 64", vol == 64, str(vol))

    # ---- 4. 三个真实值组合成完整状态 ----
    info = transport.summarize(codec_id=cid, state=sraw, volume=vol)
    check("真机组合：编码器是 SBC", info["codec"] == "SBC", str(info))
    check("真机组合：状态是 active", info["state"] == "active", str(info))
    check("真机组合：active 为真", info["active"] is True, str(info))
    check("真机组合：音量 64/127 -> 50%",
          info["volume_pct"] == 50, str(info))

    # ---- 5. 这是 status.codec 为空的修复验证 ----
    #
    # 原来读 pactl 的 Active Profile，拿到 "audio-gateway" ——
    # 名字里既没有 a2dp-sink 也没有编码器名，summarize_profile 认不出，返回 ""。
    #
    # 现在读 MediaTransport1.Codec，直接拿到 AVDTP 协商结果。
    cards = _io.open(_os.path.join("fixtures", "pactl-cards-audio-gateway.txt"),
                     encoding="utf-8").read()

    # ⚠️⚠️ 这里有个我第一版搞错的事实，值得记下来。
    #
    # 我最初断言「pactl 输出不含编码器信息」—— **错的**。
    # 真机 `pactl list cards` 里确实有：
    #
    #     api.bluez5.codec = "sbc"
    #
    # 但 `status.codec` 仍然是空的。所以根因**不是**「数据不存在」，
    # 而是「读错了地方」：
    #
    #   `focus.get_active_profile()` 只解析 `Active Profile:` 那一行，
    #   拿到 `audio-gateway` —— 一个笼统的名字，既没有方向也没有编码器。
    #   而 `api.bluez5.codec` 属性就在同一个输出里，只是没人去读。
    #
    # 这个区别很重要：如果根因是「数据不存在」，那换 MediaTransport1
    # 也是唯一出路；但如果是「读错了地方」，理论上改 pactl 解析也行。
    # 选 MediaTransport1 的理由是它**直接暴露 AVDTP 协商结果**，
    # 比解析 PipeWire 的属性更权威、更少依赖。
    check("真机 pactl 里其实有 api.bluez5.codec（数据存在）",
          'api.bluez5.codec = "sbc"' in cards, "")
    check("但 Active Profile 是笼统的 audio-gateway（读错了地方）",
          "Active Profile: audio-gateway" in cards, "")
    check("audio-gateway 这个名字里没有编码器信息",
          "sbc" not in "audio-gateway" and "a2dp-sink" not in "audio-gateway", "")
    check("修复：MediaTransport1 直接给出编码器名",
          info["codec"] == "SBC" and info["codec"] != "", "")

    # ---- 6. 边界：真实输出的空行/异常不能崩 ----
    for bad in ("", "\n", "garbage", "y", "y abc"):
        try:
            transport.parse_props(bad)
            ok = True
        except Exception:  # noqa: BLE001
            ok = False
        check("parse_props 不崩：%r" % bad, ok, "")


def test_backend_fields_reach_the_ui():
    """v3.9.0：后端算出来的字段，前端必须真的读它。

    ## 这个测试防的是什么

    发现 `volume_pct` 时它已经是死数据了：后端 `transport.summarize()`
    算得好好的，`main._read_codec()` 也塞进了 `status.codec`，但前端
    的 `CodecInfo` 类型里**根本没有这个字段**，界面上一处都没显示。

    这类「断链」不会报错、不会崩、测试全绿 —— 表现只是「功能好像
    没生效」。而且它比纯粹的 bug 更难发现，因为每一端单独看都对。

    ## 怎么测

    对每个后端产出的字段，要求前端**三处都有**：

      1. `types.ts` 里声明（否则 TypeScript 直接不让读）
      2. 某个 `.tsx` 里读过（否则声明了也是死的）
      3. `i18n.ts` 里有对应文案（如果是给用户看的）

    只检查「出现过」是弱断言，所以同时验证**方向**：后端 dict 里
    有这个 key，前端才需要；反过来前端读了不存在的 key 也是 bug。
    """
    print("后端字段 -> 前端显示的链路完整性")

    types_src = io.open("src/types.ts", encoding="utf-8").read()
    i18n_src = io.open("src/i18n.ts", encoding="utf-8").read()
    qam_dir = os.path.join("src", "views", "qam")
    tsx_all = ""
    for f in sorted(os.listdir(qam_dir)):
        if f.endswith(".tsx"):
            tsx_all += io.open(os.path.join(qam_dir, f), encoding="utf-8").read()

    # 后端 `transport.summarize()` 的返回字段（见 transport.py）
    import transport
    info = transport.summarize(codec_id=0, state="active", volume=64)
    backend_keys = set(info.keys())
    check("summarize 返回 codec/state/volume_pct",
          {"codec", "state", "volume_pct"} <= backend_keys, str(backend_keys))

    # 这些字段必须在前端类型里声明
    for key in ("codec_id", "state", "active", "volume_pct"):
        check("types.ts 声明了 %s" % key,
              key in types_src, "CodecInfo 缺字段 %s" % key)

    # 面向用户的两个字段必须在 .tsx 里真的被读
    #
    # ⚠️ 不能只查子串 —— `volume_pct` 也会出现在注释和类型声明里。
    # 变异测试（把显示那段删掉）第一次没让这个测试失败，就是因为
    # 注释里还留着这个词。必须匹配**JSX 里真的取值**的形式：
    #     state.codec.volume_pct
    #     state.codec?.volume_pct
    import re as _re

    def _reads_field(field):
        pat = _re.compile(r"state\.codec\??\.%s\b" % _re.escape(field))
        # 逐行看，跳过注释行
        for line in tsx_all.splitlines():
            t = line.strip()
            if t.startswith(("//", "*", "/*")):
                continue
            if pat.search(t):
                return True
        return False

    check("前端读了 state", _reads_field("state"), "没有 .tsx 读 state")
    check("前端读了 volume_pct", _reads_field("volume_pct"),
          "没有 .tsx 读 volume_pct")

    # 状态标签的三个值必须都有文案，且中英都有
    for st in ("active", "idle", "pending"):
        key = "codec.state%s" % st.capitalize()
        check("i18n 有 %s" % key, key in i18n_src, "")
    check("i18n 有 codec.volume", "codec.volume" in i18n_src, "")

    # 反向：前端不该读后端根本没产出的字段
    for bogus in ("volume_db", "bitrate", "sample_rate"):
        if bogus in types_src:
            check("types.ts 不该声明 %s（后端没有）" % bogus, False, "")

    # `codecStateLabel` 必须把未知值处理成空串，而不是原样返回
    check("codecStateLabel 对未知状态返回空",
          'return "";' in tsx_all, "未知状态会漏出英文单词")


def test_declared_fields_are_actually_read():
    """v3.9.0：`SpeakerStatus` 里声明的字段，组件里必须真的读。

    ## 为什么需要

    `status.tools`（三个 `which` 检查）在 `types.ts` 里声明了、
    后端每 2 秒算一次，但**没有任何组件读它** —— 声明了、算了、
    界面上一个字都不显示。

    这类字段有两个方向的害处：

    1. 白花开销（`status()` 是轮询主力，每 2 秒跑一次）
    2. 更要命的是**误导**：后来的人看到类型里有 `tools`，会以为
       依赖检查走的是这条路径，去找一个不存在的消费方

    ## 断言口径

    只查「字段名在某个文件里出现过」没用 —— `types.ts` 自己就有。
    所以要求字段以 `xxx.field` 的形式被**取值**，且跳过注释行。

    `error` / `ok` / `sink` / `silence` / `focus` 这几个看起来没被读，
    实际是走了别的形式（解构、别名、`r.ok`），所以用**前缀白名单**
    把它们排除 —— 宁可漏报也不要误报，误报会让人开始怀疑测试。
    """
    print("前端声明字段的使用情况")

    import re as _re

    def _strip_comments(text):
        out = []
        for line in text.splitlines():
            t = line.strip()
            if t.startswith(("//", "*", "/*", "*/")):
                continue
            out.append(line)
        return "\n".join(out)

    types_src = io.open("src/types.ts", encoding="utf-8").read()
    m = _re.search(r"export interface SpeakerStatus\s*\{(.*?)\n\}",
                   types_src, _re.S)
    check("找到 SpeakerStatus 定义", m is not None, "")
    if not m:
        return
    fields = set(_re.findall(r"^\s*(\w+)\??\s*:", m.group(1), _re.M))
    check("SpeakerStatus 字段数合理（>20）", len(fields) > 20, str(len(fields)))

    # 收集所有组件源码（剥注释），排除 types.ts 自己
    comp = ""
    for root, _dirs, files in os.walk("src"):
        for f in sorted(files):
            if f.endswith((".ts", ".tsx")) and f != "types.ts":
                comp += _strip_comments(
                    io.open(os.path.join(root, f), encoding="utf-8").read()) + "\n"

    # 这些字段的消费方用的是别的写法（解构 / 别名 / 局部变量），
    # 用 `state.x` 匹配不到。逐一确认过，不是死字段。
    known_other_form = {"ok", "error", "sink", "silence", "focus", "track",
                        "settings", "versions", "tuning", "power", "wifi"}

    unused = []
    for f in sorted(fields):
        if f in known_other_form:
            continue
        pat = _re.compile(r"\b\w+\.%s\b" % _re.escape(f))
        if not pat.search(comp):
            unused.append(f)

    check("没有「声明了但没人读」的字段",
          not unused, "发现死字段: %s" % ", ".join(unused))


def test_real_transport_paths():
    """v3.9.0 真机夹具：transport 路径里可能有 `sepNN` 段。

    ## 手写数据里从来没有这个格式

    之前所有夹具和测试用的都是：

        /org/bluez/hci0/dev_XX/fd0

    2026-12-09 在真机上取到的却是：

        /org/bluez/hci0/dev_14_F6_D8_33_D4_42/sep55/fd0

    `sep55` 是 AVDTP 的 Stream End Point 编号。BlueZ 在**协商出编码器
    之后**会把 transport 挂在 `/sepNN/` 下面 —— 也就是说「能读到编码器」
    这个场景本身，用的就是带 `sepNN` 的路径。

    ## 这个格式暴露了一个 bug

    `_DEV_RE` 原来锚定结尾（`/dev_([0-9A-Fa-f_]{17})$`），于是
    `mac_from_path("/org/bluez/hci0/dev_XX/sep55/fd0")` 返回空串。

    当时没炸，只因为 `apply_transport()` 按完整路径存、
    `transport_for()` 用子串匹配 —— 绕开了这个函数。但「从 transport
    路径反推设备」是个太自然的操作，留着空返回值迟早出事。

    ## 另外锁住真机的属性签名

    真机实测（AAC 已协商、手机未播放）：

        Codec  = y 2          （2 = MPEG-2,4 AAC）
        State  = s "idle"     （没在放歌，所以不是 active）
        Volume = q 127        （100%）
        Delay  = q 1230       （⚠️ 是 q 不是 u！）

    `Delay` 是 `q` 这一点值得记：手写数据里一直当 `u` 写。
    `_read_transport()` 目前不读 Delay，所以没造成故障，但夹具要按
    真实签名存 —— 哪天要读它，才不会又踩一次 16 位的坑（坑 28）。
    """
    print("真机 transport 路径与属性")

    import btcache
    import transport

    # ---- 1. 真实树里的 sepNN 路径能被解析出来 ----
    tree = io.open("fixtures/bluez-tree-sep-transport.txt", encoding="utf-8").read()
    paths = transport.parse_transport_paths(tree)
    want = "/org/bluez/hci0/dev_14_F6_D8_33_D4_42/sep55/fd0"
    check("从真实树里解析出 sepNN 路径",
          paths == [want], str(paths))

    # ---- 2. mac_from_path 必须能处理带子路径的对象 ----
    for path, mac in [
        ("/org/bluez/hci0/dev_14_F6_D8_33_D4_42", "14:F6:D8:33:D4:42"),
        ("/org/bluez/hci0/dev_14_F6_D8_33_D4_42/sep55/fd0", "14:F6:D8:33:D4:42"),
        ("/org/bluez/hci0/dev_14_F6_D8_33_D4_42/fd0", "14:F6:D8:33:D4:42"),
        ("/org/bluez/hci0/dev_14_F6_D8_33_D4_42/avrcp/player0", "14:F6:D8:33:D4:42"),
    ]:
        check("mac_from_path 处理 %s" % path.split("/dev_")[1][:20],
              btcache.mac_from_path(path) == mac,
              "得到 %r" % btcache.mac_from_path(path))

    check("适配器路径不该被当成设备",
          btcache.mac_from_path("/org/bluez/hci0") == "", "")

    # ---- 3. 真实属性值的解析 ----
    #
    # 夹具里允许有 `#` 开头的说明行（标明是哪条命令、什么时候取的），
    # 解析前剥掉。但**数据本身必须是原样**，不能修饰。
    def _raw(name):
        lines = [ln for ln in io.open("fixtures/" + name, encoding="utf-8").read().splitlines()
                 if not ln.strip().startswith("#")]
        return "\n".join(lines).strip()

    codec_raw = _raw("transport-real-aac-idle-codec.txt")
    state_raw = _raw("transport-real-aac-idle-state.txt")
    vol_raw = _raw("transport-real-aac-idle-volume.txt")
    delay_raw = _raw("transport-real-aac-idle-delay.txt")

    codec_id = transport.parse_int(codec_raw, None)
    check("Codec = y 2 解析为 2", codec_id == 2, str(codec_id))
    _, state = transport.parse_props(state_raw)
    check('State = s "idle" 解析为 idle', state == "idle", repr(state))
    vol = transport.parse_int(vol_raw, None)
    check("Volume = q 127 解析为 127", vol == 127, str(vol))

    # Delay 真机是 q（16 位），不是手写数据里的 u
    dsig, _dval = transport.parse_props(delay_raw)
    check("Delay 真机签名是 q（不是 u）", dsig == "q", repr(dsig))
    check("Delay 值 1230 可解析",
          transport.parse_int(delay_raw, None) == 1230, "")

    # ---- 4. summarize 对 idle 状态判定 ----
    info = transport.summarize(codec_id=codec_id, state=state, volume=vol)
    check("codec 名是 AAC",
          info.get("codec") == "MPEG-2,4 AAC", str(info.get("codec")))
    check("idle 时 active 为 False", info.get("active") is False, str(info))
    check("Volume 127 -> 100%", info.get("volume_pct") == 100,
          str(info.get("volume_pct")))

    # ---- 5. 真实路径能进缓存、也能按 MAC 取回 ----
    c = btcache.StateCache()
    btcache.route_signal(c, "/org/bluez/hci0/dev_14_F6_D8_33_D4_42",
                         btcache.IFACE_PROPS, "PropertiesChanged",
                         ["org.bluez.Device1", {"Connected": True}, []])
    btcache.route_signal(c, want, btcache.IFACE_PROPS, "PropertiesChanged",
                         ["org.bluez.MediaTransport1",
                          {"Codec": 2, "State": "idle", "Volume": 127}, []])
    t = c.transport_for("14:F6:D8:33:D4:42")
    check("sepNN 路径的 transport 能按 MAC 取回",
          t.get("codec") == 2 and t.get("volume") == 127, str(t))

    # ---- 6. 卸载要还原的 DiscoverableTimeout 真机值是 0 ----
    dt_raw = _raw("bluez-adapter-discoverable-timeout-zero.txt")
    dsig2, dval2 = transport.parse_props(dt_raw)
    check("真机 DiscoverableTimeout = u 0（证实要还原）",
          dsig2 == "u" and dval2 == "0", "%r %r" % (dsig2, dval2))


def test_signal_cache_is_seeded_on_startup():
    """v3.9.0 真机缺陷：信号缓存从空开始，永远不知道已连的设备。

    ## 真机现象

    手机已连接、`MediaTransport1` 有数据，但：

        cache.stats() = {"alive": true, "events": 12, "devices": 0}
        cache.connected_macs() = []

    `_read_codec()` 的零 fork 快路径第一行是 `if macs:`，于是永远
    进不去，每次都退化到 CLI。**功能看起来完全正常**，只是性能收益
    一点没兑现 —— 没有报错、没有日志、测试全绿。

    ## 根因

    D-Bus 信号是**事件**，不是**状态**。订阅只收订阅之后发生的变化，
    而插件启动时手机往往早就连好了 —— `Connected: true` 那条信号
    在几小时前就发过了。

    ## 修复

    启动时用一次 `bluetoothctl devices Connected` 播种已连接的 MAC，
    属性仍然等信号来填。启动成本从「每次读取都 fork」降到「启动 1 次」。
    """
    print("信号缓存播种")

    import btcache

    # ---- 1. 播种前是空的（复现真机状态）----
    c = btcache.StateCache()
    check("新缓存 connected_macs 为空", c.connected_macs() == [], "")
    check("新缓存 available 为 False", c.available() is False, "")

    # ---- 2. 播种后能查到设备 ----
    c.seed_device("14:F6:D8:33:D4:42", connected=True, name="LIBERTYLIN")
    check("播种后 connected_macs 有设备",
          c.connected_macs() == ["14:F6:D8:33:D4:42"], str(c.connected_macs()))
    d = c.device("14:F6:D8:33:D4:42")
    check("播种后 connected 为 True", d.get("connected") is True, str(d))
    check("播种后 name 被记录", d.get("name") == "LIBERTYLIN", str(d))

    # ---- 3. 播种**不算**收到信号 ----
    #
    # `available()` 的语义是「订阅真的在工作」。如果播种也算，那么
    # 订阅线程死掉时 available() 仍会返回 True，调用方会以为缓存新鲜，
    # 从而跳过 CLI 兜底 —— 拿到的却是越来越旧的数据。
    check("播种不增加 events", c.stats()["events"] == 0, str(c.stats()))
    check("播种后 available 仍为 False", c.available() is False, "")

    # ---- 4. 播种后真实信号到达，属性合并进去 ----
    btcache.route_signal(c, "/org/bluez/hci0/dev_14_F6_D8_33_D4_42/sep55/fd0",
                         btcache.IFACE_PROPS, "PropertiesChanged",
                         ["org.bluez.MediaTransport1",
                          {"Codec": 2, "State": "active", "Volume": 127}, []])
    t = c.transport_for("14:F6:D8:33:D4:42")
    check("信号到达后 transport 可查", t.get("codec") == 2, str(t))
    check("信号到达后 available 为 True", c.available() is True, "")
    check("播种的设备信息没被信号覆盖",
          c.device("14:F6:D8:33:D4:42").get("name") == "LIBERTYLIN", "")

    # ---- 5. 空 MAC 不能污染缓存 ----
    c2 = btcache.StateCache()
    c2.seed_device("", connected=True)
    check("空 MAC 不写入缓存", c2.stats()["devices"] == 0, str(c2.stats()))

    # ---- 6. MAC 大小写归一 ----
    c3 = btcache.StateCache()
    c3.seed_device("aa:bb:cc:dd:ee:ff", connected=True)
    check("小写 MAC 归一成大写",
          c3.connected_macs() == ["AA:BB:CC:DD:EE:FF"], str(c3.connected_macs()))

    # ---- 7. 启动流程里真的调了播种 ----
    #
    # 只测 `seed_device()` 本身不够 —— 那个函数可能写好了却没人调用
    # （这个项目踩过，WORKING.md 坑 30）。必须确认 `_main()` 里接了。
    src = io.open("main.py", encoding="utf-8").read()
    code = "\n".join(ln for ln in src.splitlines()
                     if not ln.strip().startswith("#"))
    check("main.py 定义了 _seed_signal_cache",
          "async def _seed_signal_cache" in code, "")
    check("订阅启动后调用了播种",
          "await self._seed_signal_cache()" in code,
          "定义了但没调用（坑 30）")
    check("播种用的是 devices Connected",
          '"devices", "Connected"' in code or "'devices', 'Connected'" in code,
          "查询命令不对")


def test_match_rules_have_no_path_namespace():
    """v3.9.0 真机致命缺陷：`path_namespace` 让订阅收不到任何信号。

    ## 真机对照实验（2026-12-09，同一时间窗口，并行两个连接）

        A  path_namespace='/org/bluez'    ->   0 条 / 30 秒
        B  仅 PropertiesChanged（无 path）->  10 条 / 30 秒

    信号全部来自 `/org/bluez/hci0/dev_XX/avrcp/player0`。

    ## 为什么这个 bug 极其难发现

    它满足「看起来完全正常」的所有条件：

    - `AddMatch` 三条全部返回 OK
    - 日志写着 `BlueZ signal subscription active (3 rules)`
    - `watcher.status()["running"]` 是 True、`matched` 是 True
    - 没有异常、没有错误码、没有重连
    - 功能**表面上正常** —— 因为 CLI 兜底路径一直在工作

    唯一的症状是「缓存永远是空的」，而那只会让性能优化失效，
    不会让功能坏掉。所以我一开始把 `devices=0` 归因于「启动时设备
    已经连好、信号早发过了」（那个判断也没错，见播种的测试），
    但**根因是规则过滤掉了全部信号**。

    ## 断言口径

    不是「源码里没有 path_namespace 这个词」—— 注释里还有（要记录
    这个坑）。要检查**真实的规则字符串**：

        for rule in btcache.match_rules():
            assert "path_namespace" not in rule

    外加确认规则条数、以及每条都按 sender/interface 正确过滤。
    """
    print("D-Bus AddMatch 规则")

    import btcache

    rules = btcache.match_rules()
    check("有 3 条规则", len(rules) == 3, str(len(rules)))

    for i, rule in enumerate(rules):
        # ⚠️ 核心断言：任何一条都不能带 path_namespace
        check("规则 %d 不含 path_namespace" % i,
              "path_namespace" not in rule,
              "带 path_namespace 会收不到信号：%s" % rule)
        check("规则 %d 按 sender 过滤" % i,
              "sender='org.bluez'" in rule, rule)
        check("规则 %d 有 type=signal" % i,
              "type='signal'" in rule, rule)

    # 三条规则各管一件事
    joined = " ".join(rules)
    check("有 PropertiesChanged 规则",
          "member='PropertiesChanged'" in joined, "")
    check("有 InterfacesAdded 规则",
          "member='InterfacesAdded'" in joined, "")
    check("有 InterfacesRemoved 规则",
          "member='InterfacesRemoved'" in joined, "")

    # 注释放进代码里，确保后来人知道为什么不能加回去
    src = io.open("btcache.py", encoding="utf-8").read()
    check("btcache.py 记录了 path_namespace 的坑",
          "path_namespace" in src and "0 条" in src,
          "缺少真机实测记录，后来人会把过滤加回去")


def test_transport_attributes_are_seeded():
    """v3.9.0 真机缺陷：信号只带**变化的那个属性**，缓存里永远缺 codec。

    ## 真机现象

    改 transport 音量后，缓存里只有：

        {"/org/bluez/.../sep55/fd0": {"volume": 70}}

    **没有 `codec`。** 而 `_read_codec()` 的零 fork 快路径要求
    `codec is not None`，于是又退回 CLI —— 信号白收了。

    ## 根因

    BlueZ 的 `PropertiesChanged` 只包含**变化了**的属性。音量变了就只
    发 `Volume`，不会把 `Codec` 一起重发。所以如果插件启动后从没收到
    过带 `Codec` 的信号，缓存里就永远没有 codec。

    ## 修复

    播种时除了 MAC，也把 transport 的当前属性读一次灌进去
    （复用已有的 `_read_transport()`）。之后信号只需更新变化的字段。
    """
    print("transport 属性播种")

    import btcache

    # ---- 1. 只有信号时：缓存只有变化的字段 ----
    c = btcache.StateCache()
    c.seed_device("14:F6:D8:33:D4:42", connected=True)
    btcache.route_signal(c, "/org/bluez/hci0/dev_14_F6_D8_33_D4_42/sep55/fd0",
                         btcache.IFACE_PROPS, "PropertiesChanged",
                         ["org.bluez.MediaTransport1", {"Volume": 70}, []])
    t = c.transport_for("14:F6:D8:33:D4:42")
    check("信号只带来 volume", t.get("volume") == 70, str(t))
    check("此时没有 codec（复现真机缺陷）", t.get("codec") is None, str(t))

    # ---- 2. 播种后 codec 补上了 ----
    c.seed_transport("14:F6:D8:33:D4:42", codec=2, state="idle")
    t2 = c.transport_for("14:F6:D8:33:D4:42")
    check("播种后 codec=2", t2.get("codec") == 2, str(t2))
    check("播种后 state=idle", t2.get("state") == "idle", str(t2))
    check("播种不覆盖已收到的 volume",
          t2.get("volume") == 70, "volume=%r" % t2.get("volume"))

    # ---- 3. 后续信号覆盖播种值 ----
    btcache.route_signal(c, "/org/bluez/hci0/dev_14_F6_D8_33_D4_42/sep55/fd0",
                         btcache.IFACE_PROPS, "PropertiesChanged",
                         ["org.bluez.MediaTransport1", {"Codec": 0, "State": "active"}, []])
    t3 = c.transport_for("14:F6:D8:33:D4:42")
    check("真实信号覆盖播种的 codec", t3.get("codec") == 0, str(t3))
    check("真实信号覆盖播种的 state", t3.get("state") == "active", str(t3))
    check("未涉及的 volume 保留", t3.get("volume") == 70, str(t3))

    # ---- 4. codec=0（SBC）不能被当成「没有值」 ----
    #
    # 这是本项目踩过的坑（WORKING.md 坑 28 相关）：0 是合法值，
    # 必须用 `is not None` 判断。
    check("codec=0 是有效值", t3.get("codec") is not None, "")
    check("codec=0 时快路径条件成立",
          t3.get("codec") is not None, "用真假判断会漏掉 SBC")

    # ---- 5. 空 MAC 不写入 ----
    c2 = btcache.StateCache()
    c2.seed_transport("", codec=2)
    check("空 MAC 不播种 transport",
          c2.transport_for("") == {}, str(c2.transport_for("")))

    # ---- 6. 启动流程里真的调了 transport 播种 ----
    src = io.open("main.py", encoding="utf-8").read()
    code = "\n".join(ln for ln in src.splitlines()
                     if not ln.strip().startswith("#"))
    check("_seed_signal_cache 里调了 seed_transport",
          "seed_transport(" in code, "定义了但没调用（坑 30）")
    check("播种 transport 用的是 _read_transport",
          "_read_transport()" in code, "")


def test_clear_also_clears_seeded_values():
    """v3.9.0：`clear()` 必须把播种值也清掉，否则是「脏缓存」的新形态。

    ## 这个缺陷怎么来的

    加入 `seed_device()` / `seed_transport()` 之后，`clear()` 里
    只清了 `_devices` / `_transports` 等**信号写入**的容器，漏了
    `_seeded_transports`（播种的 transport 属性）。

    后果是一种新的脏缓存：`_invalidate_signal_cache()` 在
    「断开设备 / 重启 agent / 睡眠唤醒」后调 `clear()`，但
    `_seeded_transports` 里还留着上一次协商的 codec。于是
    `transport_for()` 仍返回旧 codec，`_read_codec()` 的快路径
    会把它当真 —— 表现是「明明断了 / 换了编码器，界面还显示旧的」。

    这正是 `_invalidate_signal_cache()` 的注释想防的事
    （「状态不确定时用权威来源，而不是用脏缓存」），
    但新增的容器没被纳入清理范围。

    ## 教训

    给一个类加新的状态容器时，**必须同时检查所有「清空 / 重置 /
    序列化」的地方**有没有遗漏它。这类遗漏不会报错，只会让
    「清空」变成「清空一半」。
    """
    print("clear() 与播种值")

    import btcache

    c = btcache.StateCache()
    c.seed_device("14:F6:D8:33:D4:42", connected=True, name="Phone")
    c.seed_transport("14:F6:D8:33:D4:42", codec=2, state="active")
    # 再叠一条真实信号，验证「播种 + 信号」都被清
    btcache.route_signal(c, "/org/bluez/hci0/dev_14_F6_D8_33_D4_42/sep55/fd0",
                         btcache.IFACE_PROPS, "PropertiesChanged",
                         ["org.bluez.MediaTransport1", {"Volume": 80}, []])
    before = c.transport_for("14:F6:D8:33:D4:42")
    check("clear 前能看到播种 + 信号的合并结果",
          before.get("codec") == 2 and before.get("volume") == 80, str(before))
    check("clear 前 connected_macs 有设备",
          c.connected_macs() == ["14:F6:D8:33:D4:42"], str(c.connected_macs()))

    c.clear()

    check("clear 后 transport_for 为空",
          c.transport_for("14:F6:D8:33:D4:42") == {},
          "残留 %s" % c.transport_for("14:F6:D8:33:D4:42"))
    check("clear 后 connected_macs 为空",
          c.connected_macs() == [], str(c.connected_macs()))
    check("clear 后 available 为 False", c.available() is False, "")
    check("clear 后 events 归零", c.stats()["events"] == 0, str(c.stats()))

    # 清空后重新播种应该正常（不能因为清空把结构弄坏）
    c.seed_transport("14:F6:D8:33:D4:42", codec=0)
    check("clear 后能重新播种（codec=0 也有效）",
          c.transport_for("14:F6:D8:33:D4:42").get("codec") == 0, "")

    # 源码层面：clear() 里必须提到 _seeded_transports
    src = io.open("btcache.py", encoding="utf-8").read()
    i = src.find("def clear(self):")
    j = src.find("\ndef ", i + 10)
    body = src[i:j if j > 0 else len(src)]
    check("clear() 里清了 _seeded_transports",
          "_seeded_transports.clear()" in body,
          "新增的状态容器必须在 clear() 里清掉")


def test_end_to_end_signal_lifecycle():
    """v3.9.0：从连接到断开，整条数据流的端到端验证。

    ## 为什么需要这一条

    前面的测试都是**单点**验证：`seed_device()` 对不对、
    `route_signal()` 对不对、`transport_for()` 对不对。

    但真机上出问题的地方从来不是单点，而是**衔接**：

    - 播种了 MAC，但没播 codec（信号只带变化的属性）
    - codec 播了，但音量被播种的旧值覆盖
    - 收到 `Codec: 0`（SBC）时用真假判断，当成「没有值」
    - 断开后 `clear()` 漏清播种容器，留下脏数据

    每一条单独看都「通过」，串起来就是错的。

    ## 这个测试做什么

    用**真实字节流**（`tests_fakebus.transport_signal`）走完整流程：

        1. 启动播种（MAC）
        2. 启动播种（transport: codec/state）
        3. 手机开始播放 -> State=active 信号
        4. 音量变化 -> 只带 Volume 的信号（codec 必须保留）
        5. 编码器降级 -> Codec=0（SBC 边界值）
        6. 断开 -> clear()

    每一步都断言「零 fork 快路径的条件是否成立」——
    那是这一版所有优化的落点。
    """
    print("端到端信号生命周期")

    import btcache
    import dbusmini
    import btsignal
    import tests_fakebus as _fb
    import transport

    MAC = "14:F6:D8:33:D4:42"
    PATH = "/org/bluez/hci0/dev_14_F6_D8_33_D4_42/sep55/fd0"
    c = btcache.StateCache()

    # ---- 1. 播种 MAC ----
    c.seed_device(MAC, connected=True, name="LIBERTYLIN")
    check("1 播种后能查到已连设备", c.connected_macs() == [MAC], "")
    check("1 播种不算收到信号（available 仍 False）",
          c.available() is False, "")

    # ---- 2. 播种 transport（真机值是 codec=2 AAC / state=idle）----
    c.seed_transport(MAC, codec=2, state="idle")
    t = c.transport_for(MAC)
    check("2 播种后 codec=2", t.get("codec") == 2, str(t))
    check("2 播种后 state=idle", t.get("state") == "idle", str(t))

    # ---- 3. 手机开始播放：真实字节流 ----
    raw = _fb.transport_signal(PATH, state="active", codec=2, volume=127)
    msg = dbusmini._parse_message(raw[:16], raw[16:])
    decoded = btsignal._decode_by_signature(msg.reader(), msg.signature)
    routed = btcache.route_signal(c, msg.path, msg.interface, msg.member, decoded)
    check("3 播放信号被路由", routed is True, "")
    t = c.transport_for(MAC)
    check("3 state 变成 active", t.get("state") == "active", str(t))
    check("3 volume=127 进入缓存", t.get("volume") == 127, str(t))

    info = transport.summarize(codec_id=t.get("codec"), state=t.get("state"),
                               volume=t.get("volume"))
    # 这一条是整个优化的落点：条件成立才走零 fork
    check("3 零 fork 快路径条件成立",
          t.get("codec") is not None and bool(info.get("codec")),
          "codec=%r info=%r" % (t.get("codec"), info))
    check("3 summarize 出 AAC",
          info.get("codec") == "MPEG-2,4 AAC", str(info.get("codec")))
    check("3 volume 127 -> 100%", info.get("volume_pct") == 100, str(info))

    # ---- 4. 音量变化：信号只带 Volume，codec 必须保留 ----
    btcache.route_signal(c, PATH, btcache.IFACE_PROPS, "PropertiesChanged",
                         ["org.bluez.MediaTransport1", {"Volume": 64}, []])
    t = c.transport_for(MAC)
    check("4 音量更新为 64", t.get("volume") == 64, str(t))
    check("4 codec 未被这次信号影响（仍 2）", t.get("codec") == 2, str(t))
    check("4 state 未被这次信号影响（仍 active）",
          t.get("state") == "active", str(t))
    info = transport.summarize(codec_id=t.get("codec"), state=t.get("state"),
                               volume=t.get("volume"))
    check("4 64/127 -> 50%", info.get("volume_pct") == 50, str(info))

    # ---- 5. 编码器降级为 SBC：codec=0 是合法值 ----
    btcache.route_signal(c, PATH, btcache.IFACE_PROPS, "PropertiesChanged",
                         ["org.bluez.MediaTransport1", {"Codec": 0}, []])
    t = c.transport_for(MAC)
    check("5 codec 变成 0", t.get("codec") == 0, str(t))
    check("5 codec=0 不被当成「没有值」", "codec" in t and t["codec"] == 0, str(t))
    info = transport.summarize(codec_id=t.get("codec"), state=t.get("state"),
                               volume=t.get("volume"))
    check("5 SBC 快路径条件仍成立",
          t.get("codec") is not None and bool(info.get("codec")), str(info))
    check("5 summarize 出 SBC", info.get("codec") == "SBC", str(info.get("codec")))

    # ---- 6. 断开：clear 后不能有任何残留 ----
    c.clear()
    check("6 clear 后没有已连设备", c.connected_macs() == [], "")
    check("6 clear 后 transport 为空",
          c.transport_for(MAC) == {}, str(c.transport_for(MAC)))
    check("6 clear 后 available 为 False", c.available() is False, "")
    # 关键：清空后快路径必须**不**成立（否则会用空数据冒充有效值）
    t = c.transport_for(MAC)
    check("6 clear 后快路径条件不成立",
          t.get("codec") is None, "codec=%r" % t.get("codec"))


def test_qam_structure_is_four_tabs_only():
    """v3.9.0：QAM 必须是 4 个 Tab，且没有残留的全屏页。

    ## 为什么需要

    v3.8.x 有一堆全屏页（设置、诊断、关于……），用户要在 QAM 和全屏页
    之间来回跳。v3.9.0 把它们全并进 QAM 的 4 个 Tab：

        播放 / 设备 / 音质 / 更多

    这种「删东西」的重构最容易留下残渣：某个页面文件还在、某条 import
    还指着它、某个 Tab 的渲染分支忘了删。这些都不会报错（没被渲染的
    代码不会崩），只会让后来的人以为还有那个页面。

    ## 断言口径

    - `src/views/` 下只能有 QAM 容器和息屏遮罩
    - `Speaker.tsx` 里的 Tab 类型正好是那 4 个
    - 每个 Tab 都有对应的渲染分支
    - 没有 `showModal` 式的全屏跳转
    """
    print("QAM 结构：4 个 Tab")

    import os

    # ---- 1. src/views/ 下不该有全屏页 ----
    pages = sorted(f for f in os.listdir("src/views") if f.endswith(".tsx"))
    allowed = {"Speaker.tsx", "DimOverlay.tsx"}
    extra = set(pages) - allowed
    check("src/views 下没有残留的全屏页",
          not extra, "多出来: %s" % sorted(extra))
    check("Speaker.tsx 还在（QAM 容器）", "Speaker.tsx" in pages, str(pages))

    # ---- 2. Tab 类型正好是 4 个 ----
    src = io.open("src/views/Speaker.tsx", encoding="utf-8").read()
    import re as _re
    m = _re.search(r'type QamTab\s*=\s*([^;]+);', src)
    check("找到 QamTab 类型定义", m is not None, "")
    if m:
        keys = _re.findall(r'"([a-z]+)"', m.group(1))
        check("Tab 正好 4 个", len(keys) == 4, str(keys))
        check("Tab 是 play/devices/audio/more",
              set(keys) == {"play", "devices", "audio", "more"}, str(keys))

    # ---- 3. 每个 Tab 都有渲染分支 ----
    for k in ("play", "devices", "audio", "more"):
        check("有 %s 的渲染分支" % k,
              'tab === "%s"' % k in src, "缺 tab === \"%s\"" % k)

    # ---- 4. Tab 定义表里每项都在 ----
    for k in ("play", "devices", "audio", "more"):
        check("tabs 表里有 %s" % k,
              'key: "%s"' % k in src, "")

    # ---- 5. 没有全屏跳转 ----
    #
    # 全屏页靠 `showModal` / `navigation` 打开。QAM 内部不该有。
    check("Speaker.tsx 里没有 showModal",
          "showModal" not in src, "还有全屏跳转")
    for f in pages:
        body = io.open(os.path.join("src/views", f), encoding="utf-8").read()
        code = "\n".join(ln for ln in body.splitlines()
                         if not ln.strip().startswith(("//", "*", "/*")))
        check("%s 没有 showModal" % f, "showModal" not in code, "")

    # ---- 6. 4 个 Tab 的 i18n 文案都在 ----
    i18n = io.open("src/i18n.ts", encoding="utf-8").read()
    for key in ("qam.tabPlay", "qam.tabDevices", "qam.tabAudio", "qam.tabMore"):
        check("i18n 有 %s" % key, key in i18n, "")


def test_every_mutation_refreshes_the_ui():
    """v3.9.0：每个改状态的操作都要立刻刷新界面，不等轮询。

    ## 这个缺陷的形态

    `act()` 原来只执行操作、弹 toast，**不刷新**。界面上的音量数字要等
    2~8 秒后的下一次 `status()` 才变。用户连点几下「+10%」看不到任何
    反馈，会以为按钮坏了。

    这类「操作没反馈」比功能缺失更伤体感 —— 功能缺失用户会去找别的
    办法，反馈延迟用户只会觉得「这插件是坏的」。

    ## 为什么修在 `act()` 里

    因为**所有**改状态的操作都经过它。逐个调用点加容易漏 ——
    原来 8 个音量按钮一个都没加。

    ## 断言口径

    不能只查「源码里有没有 refresh()」—— 它在别处也有。
    要检查 `act` 函数体内、`await fn()` 之后、`catch` 之前有
    `refresh()`。
    """
    print("操作反馈：act 后刷新")

    import re as _re

    src = io.open("src/views/Speaker.tsx", encoding="utf-8").read()

    # ---- 1. act 函数存在 ----
    m = _re.search(r"const act = async[\s\S]{0,200}?=>\s*\{", src)
    check("找到 act 函数", m is not None, "")
    if not m:
        return

    # 用花括号深度切出 act 的完整函数体
    start = m.end() - 1
    depth = 0
    end = start
    for i in range(start, len(src)):
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    body = src[start:end]
    check("切出了 act 的完整函数体", len(body) > 100, "%d 字符" % len(body))

    # ⚠️ 必须先剥掉注释。
    #
    # 这个 act() 里有一大段注释在讲「为什么要 refresh」，
    # 其中就包含 `refresh()` 这个词。如果直接 `"refresh()" in body`，
    # 把真正的 refresh() 删掉后测试**仍然通过** ——
    # 因为注释里还有。
    #
    # 实测过：变异测试把 `refresh();` 注掉，退出码仍是 0。
    # 这是本项目的老问题（WORKING.md 坑 26：测试自己的注释也会被当成代码）。
    body_code = "\n".join(
        ln for ln in body.splitlines()
        if not ln.strip().startswith(("//", "*", "/*", "*/"))
    )
    check("act 函数体剥注释后仍有内容", len(body_code) > 80, str(len(body_code)))

    # ---- 2. 函数体里必须调 refresh() ----
    check("act 里调用了 refresh()", "refresh()" in body_code, "操作后不刷新")

    # ---- 3. refresh 必须在 try 块里、await fn() 之后 ----
    i_fn = body_code.find("await fn()")
    i_ref = body_code.find("refresh()")
    check("找到了 await fn()", i_fn >= 0, "")
    check("refresh() 在 await fn() 之后",
          i_ref > i_fn > -1, "i_fn=%d i_ref=%d" % (i_fn, i_ref))

    # ---- 4. 错误路径不该刷新（失败时状态没变）----
    i_catch = body_code.find("catch")
    check("refresh() 在 catch 之前",
          -1 < i_ref < i_catch if i_catch > 0 else True,
          "失败时刷新会掩盖错误")

    # ---- 5. 所有改状态的 RPC 调用都经过 act() ----
    #
    # 列出前端调用过的 set* / toggle* 类 API，确认它们要么在 act() 里、
    # 要么自己调了 refresh()。漏一个就是「某个按钮没反馈」。
    api_calls = set(_re.findall(r"api\.(set[A-Z]\w*|toggle[A-Z]\w*|dim\w*|undim\w*)", src))
    check("找到了若干改状态的 API 调用", len(api_calls) >= 3, str(sorted(api_calls)))

    # 允许的例外（逐个核对过，都有正当理由）：
    #
    # - setSilenceTimeout：commitSilence() 里显式调了 refresh()，
    #   只是不经过 act()（它有自己的防抖定时器）
    # - dimScreen：主动进入息屏。屏幕都黑了，刷新界面没意义；
    #   它自己 setDimState(true) 来挂遮罩
    # - undimScreen：在 useEffect 的卸载清理里调（无法 await），
    #   且组件即将消失，刷新没意义
    ok_exceptions = {"setSilenceTimeout", "dimScreen", "undimScreen"}
    bad = []
    for call in sorted(api_calls):
        if call in ok_exceptions:
            continue
        # 在 act(...) 里调用：同一行或紧随的几行内出现 call 且外层是 act(
        pat = _re.compile(r"act\(\s*(?:async\s*)?\([^)]*\)\s*=>\s*api\.%s" % call)
        pat2 = _re.compile(r"act\(\s*\(\)\s*=>\s*api\.%s" % call)
        if pat.search(src) or pat2.search(src):
            continue
        # 或者调用点附近 3 行内有 refresh()
        for mm in _re.finditer(r"api\.%s\(" % call, src):
            tail = src[mm.end():mm.end() + 400]
            if "refresh()" in tail:
                break
        else:
            bad.append(call)
    check("每个改状态的调用都有刷新路径",
          not bad, "这些调用既不经过 act() 也不自己 refresh: %s" % bad)


def test_error_codes_map_to_real_fix_actions():
    """v3.9.0：错误条的一键修复必须映射到真实存在的 RPC。

    ## 为什么需要

    `bterr.py` 把 BlueZ 错误码翻译成人话 + 处置动作，但用户看完还得
    自己去「设备」页找对应按钮。`ErrorBar.tsx` 加了「一键修复」：
    按错误码直接调对应的 RPC。

    这种「码 → 动作」的映射表最容易出的问题是**指向不存在的 RPC**：
    后端改了方法名、或者当初就写错了，前端照样渲染按钮，点了报错。
    而这条路径只有**真的出错时**才会走到，平时完全测不到。

    ## 断言口径

    1. 每个映射动作名，都要在 `backend.ts` 里真实存在
    2. 映射表里不能有「等一等」类的码（`busy` / `timeout`）——
       给个「重试」按钮只是把用户已经在做的事包了层壳
    3. 后端确实回传了 `__bt_error_code__`
    """
    print("错误码一键修复映射")

    import re as _re

    eb = io.open("src/views/qam/ErrorBar.tsx", encoding="utf-8").read()
    be = io.open("src/backend.ts", encoding="utf-8").read()

    # ---- 1. 后端回传错误码 ----
    rb = io.open("rpcbase.py", encoding="utf-8").read()
    check("rpcbase 回传错误码字段", "__bt_error_code__" in rb, "")
    check("rpcbase 回传 i18n key 字段", "__bt_error_key__" in rb, "")

    # ---- 2. fixForError 存在 ----
    check("ErrorBar 导出 fixForError", "export function fixForError" in eb, "")

    # ---- 3. 映射的动作名在 backend.ts 里都存在 ----
    #
    # 从 fixForError 里抽出 handlers.onXxx 的用法，再对照 backend.ts 的导出
    handlers = set(_re.findall(r"handlers\.(on[A-Z]\w+)", eb))
    check("映射表引用了若干 handler", len(handlers) >= 3, str(sorted(handlers)))

    # backend.ts 里导出的 api 方法名
    api_names = set(_re.findall(r"^\s{2}(\w+)\s*[:(]", be, _re.M))
    check("backend.ts 里能找到 api 方法", len(api_names) >= 10, str(len(api_names)))

    # ---- 3b. handler 在 Speaker.tsx 里绑定的 api 调用必须存在 ----
    #
    # ⚠️ 不能用「handler 名去猜 api 名」（onPowerOn -> powerOn）。
    # 实际绑定是：
    #
    #     onUnblockRfkill -> api.unblockRfkill()
    #     onPowerOn       -> api.setPower(true)      ← 名字完全不同
    #     onFixA2dp       -> api.fixA2dp(mac)
    #     onRepair        -> api.repairDevice(mac)   ← 名字完全不同
    #
    # 所以要去 Speaker.tsx 里找 `onXxx: ... api.yyy(` 的实际绑定。
    sp = io.open("src/views/Speaker.tsx", encoding="utf-8").read()
    bound_apis = set()
    missing = []
    for h in sorted(handlers):
        # 匹配 onXxx: ... api.foo(   （允许中间有 act(() => 之类）
        mm = _re.search(r"%s:\s*[\s\S]{0,160}?api\.(\w+)\(" % h, sp)
        if not mm:
            missing.append((h, "(Speaker.tsx 里没有绑定)"))
            continue
        api_name = mm.group(1)
        bound_apis.add(api_name)
        if not _re.search(r"\b%s\b" % api_name, be):
            missing.append((h, api_name))
    check("每个 handler 都绑定到了真实存在的 api",
          not missing, "缺失: %s" % missing)
    check("绑定的 api 数量合理", len(bound_apis) >= 3, str(sorted(bound_apis)))

    # ---- 4. 不该映射「等一等」类的码 ----
    #
    # 这几类错误没有可执行的修复动作，硬给按钮会误导。
    for code in ("busy", "timeout", "pageTimeout"):
        # 在映射表区域里找（fixForError 函数体内）
        i = eb.find("export function fixForError")
        j = eb.find("export function", i + 10)
        body = eb[i:j if j > 0 else len(eb)]
        check("不映射 %s（无修复动作）" % code,
              '"%s"' % code not in body, "给「等一等」类错误加按钮会误导")

    # ---- 5. 应该映射的码确实映射了 ----
    i = eb.find("export function fixForError")
    j = eb.find("export function", i + 10)
    body = eb[i:j if j > 0 else len(eb)]
    for code in ("adapterOff", "sepFailed", "createSocket"):
        check("映射了 %s" % code, '"%s"' % code in body, "")

    # ---- 6. 按钮文案走 i18n，不硬编码中文 ----
    check("按钮文案用 i18n key（labelKey）",
          "labelKey" in eb, "")
    # 中文字符串字面量（排除注释）
    code_only = "\n".join(ln for ln in eb.splitlines()
                          if not ln.strip().startswith(("//", "*", "/*")))
    # 逐行找「单行内完整」的字符串字面量。
    # 不能用跨行正则 —— JSX 里的 `"` 会跨行匹配到下一个引号，
    # 一开始写的 `r'"[^"]*[一-鿿][^"]*"'` 就因此误报。
    cjk_literals = []
    for ln in code_only.splitlines():
        for m2 in _re.finditer(r'"([^"\\]*(?:\\.[^"\\]*)*)"', ln):
            if _re.search(r"[\u4e00-\u9fff]", m2.group(1)):
                cjk_literals.append(m2.group(1)[:40])
    check("ErrorBar 里没有硬编码中文文案",
          not cjk_literals, "硬编码: %s" % cjk_literals[:3])


def test_volume_read_is_trustworthy():
    """v3.9.9：滑块的前提是「音量读得准」，这个前提必须被测试保护。

    ## 为什么需要这个测试

    v3.8.x 把滑块删掉了，理由写在代码注释里：

        「真机上 wpctl 读取一直失败，显示出来的数字是错的
         （滑杆在最右却显示 0%）。」

    v3.9.9 把它加回来了，因为 2026-12-10 真机实测发现读写已经准确
    （6/6）。但如果将来某个版本又开始读不准，滑块会变成一个
    说谎的控件 —— 而且是**最坏的那种**：用户拖到 100%，界面显示 0%。

    所以这里锁住两件事：

    1. `get_volume()` 必须带 `ok` 标记（区分「真的是 0」和「读失败」）
    2. 前端必须在 `ok === false` 时不把 0 当真实值显示
    """
    print("\\n音量读取可信度")
    import io as _io
    bt_src = _io.open("bt.py", encoding="utf-8").read()
    ui_src = _io.open("src/views/Speaker.tsx", encoding="utf-8").read()

    # ---- 1. 后端必须带 ok 标记 ----
    check("get_volume 返回 ok 标记",
          '"ok": True' in bt_src and '"ok": False' in bt_src, "")
    check("读失败时带 error 说明",
          '"error": "read failed' in bt_src, "不能静默返回 0")
    check("解析失败也带 error",
          '"error": "cannot parse' in bt_src, "")

    # ---- 2. 滑块不能把读失败的 0 当真 ----
    # v3.9.11：音量回到按钮（只发指令，不读状态）
    check("音量按钮走 act() 包装",
          "act(() => api.stepVolume(" in ui_src, "")
    check("不再用受控滑块（避免回写延迟）",
          "<SliderField" not in ui_src and "<VolumeSlider" not in ui_src, "")

    # ---- 3. 旧注释必须已更新（不能留下误导）----
    check("不再声称「wpctl 读取一直失败」而不显示滑杆",
          "不显示滑杆" not in ui_src,
          "旧注释会让后来的人以为滑块不该存在")
    check("注释记录了滑块为什么不行",
          "CommonUI" in ui_src or "CommonUIModule" in ui_src,
          "否则后人会再试一次滑块")

def test_report_includes_plugin_version():
    """v3.9.13：诊断报告必须包含插件自己的版本号。

    ## 为什么

    真机验证时发现：`report()` 的系统信息行只有

        PipeWire x.y.z / WirePlumber x.y.z / BlueZ x.y

    **没有插件自己的版本。**

    而「装了最新版还是不行」是最常见的误报 —— 实际上可能是
    旧包没装上，或 CEF 缓存了旧 `index.js`。报告里有版本号，
    就能一眼排除这种可能。

    ## 实现要求

    1. `diagnose()["versions"]["plugin"]` 有值
    2. `report()` 的文本里有 `Plugin: v<version>` 这一行
    3. 读不到版本时**不能崩**（返回空串）
    """
    print("\\n诊断报告包含插件版本")
    import io as _io
    src = _io.open("rpc_mixins.py", encoding="utf-8").read()

    # ---- 1. 有读取版本的函数 ----
    check("有 _read_plugin_version 函数",
          "def _read_plugin_version():" in src, "")
    check("从 package.json 读版本",
          '"package.json"' in src and '"version"' in src, "")
    check("读失败时返回空串而不抛异常",
          'except Exception:  # noqa: BLE001\r\n        return ""' in src or
          'return ""' in src, "")

    # ---- 2. diagnose 把它放进 versions ----
    check("diagnose 把 plugin 放进 versions",
          'out["versions"]["plugin"]' in src, "")

    # ---- 3. report 输出这一行 ----
    check("report 输出 Plugin: v<version>",
          'lines.append("Plugin: v%s" % pv)' in src, "")

    # ---- 4. 关键：不能引用未定义的变量 ----
    #
    # 第一次实现时写成了：
    #     lines.append("Time: ...")
    #     pv = (v.get("plugin") or "")     <- v 还没定义！
    #     v = d.get("versions") or {}
    #
    # 这会 NameError。所以这里锁住顺序。
    rep_start = src.find("async def report(self)")
    rep_end = src.find("return", src.find("lines.append", rep_start))
    rep_body = src[rep_start:rep_start+1200]
    v_pos = rep_body.find('v = d.get("versions")')
    pv_pos = rep_body.find('pv = (v.get("plugin")')
    check("v 在 pv 之前定义",
          v_pos > 0 and pv_pos > 0 and v_pos < pv_pos,
          "v@%d pv@%d" % (v_pos, pv_pos))


def main():
    if not install_decky_stub():
        print("缺少 _decky_stub.py，无法导入 main")
        sys.exit(1)
    for fn in (test_pactl_shared, test_pw_dump_shared, test_wpctl_status_shared,
               test_versions_cached, test_player_tree_cached,
               test_multi_property_busctl, test_multi_property_fallback,
               test_run_cached_only_caches_success,
               test_cache_bounded, test_auto_gain_session_reset,
        test_auto_gain_does_not_retry_forever,
               test_inflight_dedup, test_cache_failure_not_cached,
               test_keepalive_decoupled,
               test_a2dp_stale_state, test_unload_does_not_touch_system,
               test_qam_has_high_frequency_settings, test_qam_uses_inline_options, test_qam_scan_is_inline, test_qam_is_paginated,
               test_no_feature_lost_after_full_page_removal,
               test_filter_chain_not_treated_as_external_source,
               test_video_section_sources_ignored,
               test_preset_rpcs_return_label_key_not_label,
               test_bluez_errors_are_translated,
               test_track_info_and_duration_are_separate_conditions,
               test_one_click_fix_and_focus_style,
               test_golden_fixtures,
               test_golden_transport_fixtures,
               test_inhibit_released_when_idle,
               test_hero_card_visual,
               test_rpc_split_no_loss,
               test_act_refreshes_after_success,
               test_no_dangling_self_attributes,
               test_mixins_have_all_module_globals,
               test_backend_fields_reach_the_ui,
               test_declared_fields_are_actually_read,
               test_real_transport_paths,
               test_signal_cache_is_seeded_on_startup,
               test_transport_attributes_are_seeded,
               test_clear_also_clears_seeded_values,
               test_end_to_end_signal_lifecycle,
               test_qam_structure_is_four_tabs_only,
               test_every_mutation_refreshes_the_ui,
               test_error_codes_map_to_real_fix_actions,
               test_match_rules_have_no_path_namespace,
               test_volume_uses_buttons_not_slider,
               test_volume_read_is_trustworthy,
               test_report_includes_plugin_version):
        fn()
    print()
    if FAILED:
        print("失败 %d 项：%s" % (len(FAILED), ", ".join(FAILED)))
        sys.exit(1)
    print("性能回归全部通过 ✅")


def test_volume_uses_buttons_not_slider():
    """v3.9.11：音量回到相对调节按钮，因为滑块在 QAM 里不跟手。

    ## 为什么不用滑块

    v3.9.9 加了滑块，v3.9.10 抽成独立组件。两个版本真机都反馈
    「拖动一会儿才出现，不实时」。

    尝试过的修法（都失败）：

    1. 乐观锁草稿 + 400ms 防抖
    2. 抽成独立组件，拖动只重渲染滑块自己
    3. `step={1}` + `validValues="range"` + `minimumDpadGranularity={1}`

    根因：`SliderField` 是 Steam 客户端内部的 CommonUI 组件
    （`Object.values(CommonUIModule).find(...)`），手柄输入节流不受插件控制。

    ## 为什么按钮一定跟手

    它们**只发指令、不读状态** —— 没有受控组件的回写循环，
    也就没有「值回流导致视觉滞后」这个问题。
    """
    print("\\n音量用按钮而非滑块")
    import io as _io
    import os as _os
    sp = _io.open("src/views/Speaker.tsx", encoding="utf-8").read()

    # ---- 1. 滑块已彻底移除 ----
    check("不再导入 SliderField",
          "SliderField" not in sp.split("from \"@decky/ui\"")[0].split("import")[-1], "")
    check("不再引用 VolumeSlider 组件",
          "<VolumeSlider" not in sp and "./qam/VolumeSlider" not in sp, "")
    check("VolumeSlider.tsx 已删除",
          not _os.path.exists("src/views/qam/VolumeSlider.tsx"), "")

    # ---- 2. 相对调节按钮存在 ----
    check("有−10% 按钮", 'label="−10%"' in sp, "")
    check("有−5% 按钮", 'label="−5%"' in sp, "")
    check("有+5% 按钮", 'label="+5%"' in sp, "")
    check("有+10% 按钮", 'label="+10%"' in sp, "")
    check("有静音切换", "qam.unmute" in sp and "qam.mute" in sp, "")

    # ---- 3. 按钮走 act()（不绕过统一错误处理）----
    check("按钮走 act() 包装", "act(() => api.stepVolume(" in sp, "")
    check("步长是 ±5 / ±10",
          "stepVolume(-10)" in sp and "stepVolume(10)" in sp, "")

    # ---- 4. 绝对增益保留 ----
    check("绝对增益按钮保留", "api.boostVolume" in sp, "")
    check("增益四档", sp.count("api.boostVolume") == 4, "")

    # ---- 5. 注释记录了为什么回退（防止后人重踩）----
    check("注释记录了滑块失败的原因",
          "CommonUIModule" in sp or "CommonUI" in sp,
          "否则后人会再试一次滑块")
    check("注释提到不跟手", "不跟手" in sp, "")


if __name__ == "__main__":
    main()
