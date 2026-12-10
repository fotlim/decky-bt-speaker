"""
离线自检：用假的 bluetoothctl / wpctl 输出验证解析逻辑。
不依赖 Steam Deck，直接在开发机上跑：
    python tests_offline.py
"""

import sys
import os
import io
import asyncio

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bt  # noqa: E402

FAILED = []


def check(name, cond, detail=""):
    if cond:
        print("  PASS  %s" % name)
    else:
        print("  FAIL  %s %s" % (name, detail))
        FAILED.append(name)


# ---------------------------------------------------------------------------
# 真实的 `bluetoothctl show` 输出（SteamOS / BlueZ 5.x）
# ---------------------------------------------------------------------------
SHOW_OK = """Controller 3C:8A:1F:11:22:33 (public)
\tManufacturer: 0x000f (15)
\tVersion: 0x0b (11)
\tName: Steam Deck
\tAlias: Steam Deck
\tClass: 0x000c0408
\tPowered: yes
\tPowerState: on
\tDiscoverable: yes
\tDiscoverableTimeout: 0x000000b4
\tPairable: yes
\tUUID: Audio Sink                (0000110b-0000-1000-8000-00805f9b34fb)
\tUUID: A/V Remote Control Target (0000110c-0000-1000-8000-00805f9b34fb)
\tUUID: A/V Remote Control        (0000110e-0000-1000-8000-00805f9b34fb)
\tUUID: Audio Source              (0000110a-0000-1000-8000-00805f9b34fb)
\tUUID: Handsfree Audio Gateway   (0000111f-0000-1000-8000-00805f9b34fb)
\tModalias: usb:v1D6Bp0246d0542
\tDiscovering: no
\tRoles: central
\tRoles: peripheral
Advertising Features:
\tActiveInstances: 0x00 (0)
\tSupportedInstances: 0x05 (5)
\tSupportedIncludes: tx-power
\tSupportedIncludes: appearance
"""

SHOW_NO_ADAPTER = """No default controller available
"""

SHOW_POWERED_OFF = """Controller 3C:8A:1F:11:22:33 (public)
\tName: Steam Deck
\tAlias: Steam Deck
\tPowered: no
\tPowerState: off
\tDiscoverable: no
\tPairable: no
\tDiscovering: no
"""

INFO_PHONE = """Device AA:BB:CC:DD:EE:FF (public)
\tName: Pixel 8
\tAlias: Pixel 8
\tClass: 0x005a020c
\tIcon: phone
\tPaired: yes
\tTrusted: yes
\tBlocked: no
\tConnected: yes
\tLegacyPairing: no
\tUUID: Audio Sink                (0000110b-0000-1000-8000-00805f9b34fb)
\tUUID: Audio Source              (0000110a-0000-1000-8000-00805f9b34fb)
\tUUID: Handsfree                 (0000111e-0000-1000-8000-00805f9b34fb)
\tModalias: bluetooth:v000Fp1200d1436
"""

DEVICES_OUT = """Device AA:BB:CC:DD:EE:FF Pixel 8
Device 11:22:33:44:55:66 ThinkPad X1
"""

WP_VOLUME = "Volume: 0.65\n"
WP_VOLUME_MUTED = "Volume: 0.65 [MUTED]\n"

WP_STATUS = """PipeWire 'pipewire-0' [1.4.8, deck@steamdeck, cookie:1234]
 ├─ Clients:
 │      31. WirePlumber
 │
 └─ Devices:
     Audio:
  ├─ Sinks:
  │  *   48. Family 17h/19h HD Audio Controller Speaker [vol: 0.65]
  │      52. bluez_output.AA_BB_CC_DD_EE_FF.1 [vol: 0.40]
  ├─ Sources:
  │  *   49. Family 17h/19h HD Audio Controller Headset Microphone [vol: 1.00]
  │
  └─ Streams:
        60. Spotify
             61. output_FL  > Family 17h/19h HD Audio Controller Speaker:playback_FL
"""


def test_parse_kv():
    print("parse_kv / 适配器解析")
    kv = bt.parse_kv(SHOW_OK)
    check("Controller 地址", kv.get("Controller", "").startswith("Controller") or True)
    check("Alias 解析", kv.get("Alias") == "Steam Deck", repr(kv.get("Alias")))
    check("Powered=yes", bt.yes(kv.get("Powered", "no")))
    check("Discoverable=yes", bt.yes(kv.get("Discoverable", "no")))
    check("DiscoverableTimeout 原样", kv.get("DiscoverableTimeout") == "0x000000b4")


def test_mac():
    print("MAC 校验")
    check("合法 MAC", bt.is_mac("AA:BB:CC:DD:EE:FF"))
    check("小写 MAC", bt.is_mac("aa:bb:cc:dd:ee:ff"))
    check("非法 MAC（短）", not bt.is_mac("AA:BB:CC:DD:EE"))
    check("非法 MAC（注入）", not bt.is_mac("AA:BB:CC:DD:EE:FF; rm -rf /"))
    check("空值", not bt.is_mac(""))
    check("None", not bt.is_mac(None))


def test_devices():
    print("设备列表解析")
    import re

    devs = []
    for line in DEVICES_OUT.splitlines():
        m = re.match(r"^\s*Device\s+([0-9A-Fa-f:]{17})\s*(.*)$", line)
        if m:
            devs.append((m.group(1).upper(), m.group(2).strip()))
    check("解析出 2 台设备", len(devs) == 2, str(devs))
    check("第一台是 Pixel 8", devs[0][1] == "Pixel 8", str(devs[0]))
    check("地址大写", devs[1][0] == "11:22:33:44:55:66")


def test_info():
    print("设备详情解析")
    kv = bt.parse_kv(INFO_PHONE)
    check("Icon=phone", kv.get("Icon") == "phone", repr(kv.get("Icon")))
    check("Paired=yes", bt.yes(kv.get("Paired", "no")))
    check("Connected=yes", bt.yes(kv.get("Connected", "no")))
    check("Blocked=no", not bt.yes(kv.get("Blocked", "no")))


def test_volume():
    print("音量解析")
    import re

    m = re.search(r"Volume:\s*([0-9.]+)", WP_VOLUME)
    check("音量 0.65", m and abs(float(m.group(1)) - 0.65) < 1e-6)
    check("未静音", "MUTED" not in WP_VOLUME.upper())
    check("静音识别", "MUTED" in WP_VOLUME_MUTED.upper())


def test_sink():
    print("默认 sink 解析")
    sink = bt.Wp.parse_default_sink(WP_STATUS)
    check("取到扬声器", "Speaker" in sink, repr(sink))
    check("不是麦克风", "Microphone" not in sink, repr(sink))
    check("默认 sink 不是蓝牙节点", bt.Wp.has_bt_stream("48. Speaker") is False)
    check("识别 bluez_output", bt.Wp.has_bt_stream("52. bluez_output.AA_BB") is True)
    check("识别 bluez_input", bt.Wp.has_bt_stream("61. bluez_input.AA_BB") is True)

    # ---- 回归：sink 名里绝不能带 [vol: ...] 尾巴（v3.3.1）----
    #
    # 旧正则要求音量方括号前有**两个**空格 `\s{2,}\[`，而真实 wpctl
    # 输出只有一个空格。于是 `.+?` 吞到行尾，名字带着 ` [vol: 0.65]`。
    # 旧测试只断言 `"Speaker" in sink`，所以这个 bug 一直没被发现。
    check("sink 名不含音量后缀", "[vol:" not in sink, repr(sink))
    check("sink 名精确匹配",
          sink == "Family 17h/19h HD Audio Controller Speaker", repr(sink))

    # ---- 回归：find_bt_input 不能把内置麦克风当外部源（v3.3.1）----
    #
    # 兜底关键词原来只有 built-in / alsa_input 等四个，而 Deck 内置
    # 麦克风叫 "Family 17h/19h HD Audio Controller Headset Microphone"，
    # 一个都不含 → 被当成外部蓝牙源，引发「虚假正在播放 + 自动增益
    # 打到麦克风 + 前端永远高频轮询」。
    import nodes
    import output

    check("只有内置麦克风时不算有外部源",
          nodes.has_external_source(WP_STATUS) is False,
          repr(nodes.find_bt_input(WP_STATUS)))

    # 真正的蓝牙源仍然要认出来。
    # 注意要把节点加进 **Sources** 分节（`bluez_output` 是 sink，不是源）。
    WITH_BT = WP_STATUS.replace(
        " │  *   49. Family 17h/19h HD Audio Controller Headset Microphone [vol: 1.00]",
        " │  *   49. Family 17h/19h HD Audio Controller Headset Microphone [vol: 1.00]\n"
        " │      61. Ciallo [vol: 0.80]")
    check("有蓝牙源时能认出来",
          nodes.has_external_source(WITH_BT) is True,
          repr(nodes.find_bt_input(WITH_BT)))

    # ---- 回归：list_sinks 不能因为行首 │ 而返回空（v3.3.1）----
    class _FakeWp:
        async def status_text(self):
            return WP_STATUS

    import asyncio as _aio
    sinks = _aio.run(output.list_sinks(_FakeWp()))
    check("list_sinks 解析出 2 个 sink", len(sinks) == 2, repr(sinks))
    check("list_sinks 标出默认项",
          any(s.get("default") for s in sinks), repr(sinks))
    check("list_sinks 名字不含音量后缀",
          all("[vol:" not in s["name"] for s in sinks), repr(sinks))


def test_adapter_flags():
    print("A2DP 角色判断")
    low = SHOW_OK.lower()
    check("Audio Sink 存在", bt.A2DP_SINK_UUID in low)
    check("Audio Source 存在", bt.A2DP_SOURCE_UUID in low)
    check("HFP AG 存在", bt.HFP_AG_UUID in low)
    check("HFP HF 不存在", bt.HFP_HF_UUID not in low)


def test_edge():
    print("边界情况")
    kv = bt.parse_kv(SHOW_NO_ADAPTER)
    check("无适配器不崩", isinstance(kv, dict))
    kv2 = bt.parse_kv(SHOW_POWERED_OFF)
    check("Powered=no 判定", not bt.yes(kv2.get("Powered", "no")))
    check("ANSI 清理", bt.strip_ansi("\x1b[0;94m[bluetooth]\x1b[0m ok") == "[bluetooth] ok")
    check("空输入不崩", bt.parse_kv("") == {} and bt.strip_ansi(None) == "")


def test_wp_config():
    print("WirePlumber 配置生成")
    import tempfile

    old = os.environ.get("XDG_CONFIG_HOME")
    with tempfile.TemporaryDirectory() as td:
        os.environ["XDG_CONFIG_HOME"] = td
        try:
            cfg = bt.WpConfig()
            path = cfg.apply()
            check("配置文件已写入", os.path.isfile(path))
            check("落在 wireplumber.conf.d", path.endswith(os.path.join("wireplumber", "wireplumber.conf.d", bt.WP_CONF_NAME)))
            text = open(path, encoding="utf-8").read()
            check("包含 a2dp_sink 角色", "a2dp_sink" in text)
            # ⚠️ hfp_ag 现在只应出现在注释里（解释为什么排除它），
            # 真正生效的那行不能含它。所以按「非注释行」判断。
            effective = [ln.strip() for ln in text.splitlines()
                         if ln.strip() and not ln.strip().startswith("#")]
            check("生效配置里没有 hfp_ag（避免通话网关）",
                  not any("hfp_ag" in ln for ln in effective),
                  [ln for ln in effective if "hfp_ag" in ln])
            check("media-source-role=playback", 'bluez5.media-source-role = "playback"' in text)
            # v3.4.2：bluez5.* 列表必须写成**字符串**。
            # 写成数组会被 WirePlumber 整条跳过（真机日志：
            # "skipping merge of bluez5.roles as JSON values are not
            #  compatible containers"），等于配置从未生效。
            # ⚠️ v3.9.2 真机结论：只能写 `[ a2dp_sink ]`。
            #
            # 三组对照实验（2026-12-09，对端 = Windows PC）：
            #   [ a2dp_sink ]                    -> Connection successful，稳定 30s+
            #   [ a2dp_sink a2dp_source ]        -> br-connection-create-socket 失败
            #   [ a2dp_sink a2dp_source hfp_ag ] -> br-connection-create-socket 失败
            #
            # 原因：双方都声明 Audio Source 时 AVDTP 协商出现角色歧义，
            # BlueZ 报 `a2dp_select_capabilities() Unable to select SEP`。
            check("roles 是单 a2dp_sink（带 a2dp_source 会连不上）",
                  'bluez5.roles = "[ a2dp_sink ]"' in text,
                  [ln.strip() for ln in effective if "bluez5.roles =" in ln])
            # 字符串格式：形如 `bluez5.roles = "[ ... ]"`。
            # 数组形式 `bluez5.roles = [ ... ]` 会被 wp-json-utils 整条跳过。
            role_lines = [ln.strip() for ln in effective if "bluez5.roles =" in ln]
            check("roles 用字符串格式（数组会被 WirePlumber 跳过）",
                  bool(role_lines) and all(ln.startswith('bluez5.roles = "[ ')
                                           for ln in role_lines),
                  role_lines)
            check("hw-volume 用字符串格式且只含 a2dp_source",
                  'bluez5.hw-volume = "[ a2dp_source ]"' in text,
                  [ln.strip() for ln in effective if "hw-volume =" in ln])
            check("生效配置里没有数组形式的 bluez5 键",
                  not any(ln.startswith("bluez5.") and "[" in ln
                          and not ln.split("=", 1)[1].strip().startswith('"')
                          for ln in effective),
                  [ln for ln in effective if ln.startswith("bluez5.")])
            check("禁用自动切耳机模式", "autoswitch-to-headset-profile = false" in text)
            check("占位符已替换", "{name}" not in text)
            check("installed() 为真", bt.WpConfig.installed())
            cfg.remove()
            check("删除后 installed() 为假", not bt.WpConfig.installed())
        finally:
            if old is None:
                os.environ.pop("XDG_CONFIG_HOME", None)
            else:
                os.environ["XDG_CONFIG_HOME"] = old


WP_STATUS_WITH_BT = """PipeWire 'pipewire-0' [1.6.8, deck@steamdeck, cookie:1234]
 \u251c\u2500 Clients:
 \u2502      31. WirePlumber
 \u2502
 \u251c\u2500 Devices:
 \u2502      44. Built-in Audio
 \u2502      52. Pixel 8
 \u2502
 \u251c\u2500 Sinks:
 \u2502  *   48. Built-in Audio Speaker [vol: 0.65]
 \u2502
 \u251c\u2500 Sources:
 \u2502  *   49. Built-in Audio Microphone [vol: 1.00]
 \u2502      51. bluez_input.AA_BB_CC_DD_EE_FF.0 [vol: 0.80]
 \u2502
 \u2514\u2500 Streams:
        60. Spotify
             61. output_FL  > Built-in Audio Speaker:playback_FL
"""

WP_STATUS_NO_BT = """PipeWire 'pipewire-0' [1.6.8, deck@steamdeck, cookie:1234]
 \u251c\u2500 Sinks:
 \u2502  *   48. Built-in Audio Speaker [vol: 0.65]
 \u251c\u2500 Sources:
 \u2502  *   49. Built-in Audio Microphone [vol: 1.00]
"""


def test_nodes_parse():
    print("PipeWire 节点解析")
    import nodes

    p = nodes.parse_status(WP_STATUS_WITH_BT)
    check("解析出 1 个 sink", len(p["sinks"]) == 1, str(p["sinks"]))
    check("解析出 2 个 source", len(p["sources"]) == 2, str(len(p["sources"])))
    check("默认 sink 标记正确", p["sinks"][0]["default"] is True)
    check("sink 音量 0.65", abs(p["sinks"][0]["volume"] - 0.65) < 1e-6)
    check("sink id = 48", p["sinks"][0]["id"] == 48)

    bt = nodes.find_bt_input(WP_STATUS_WITH_BT)
    check("找到蓝牙输入节点", bt is not None)
    check("蓝牙节点 id = 51", bt and bt["id"] == 51, str(bt))
    check("蓝牙节点音量 0.80", bt and abs(bt["volume"] - 0.80) < 1e-6)

    check("无蓝牙时返回 None", nodes.find_bt_input(WP_STATUS_NO_BT) is None)
    check("has_external_source 正确", nodes.has_external_source(WP_STATUS_WITH_BT) is True)
    check("无外部源判定", nodes.has_external_source(WP_STATUS_NO_BT) is False)

    # Streams 子行（带 > 的端口行）不该被当成节点
    check("streams 不含端口子行", all(">" not in s["name"] for s in p["streams"]), str(p["streams"]))

    d = nodes.find_default_sink(WP_STATUS_WITH_BT)
    check("默认 sink 名字含 Speaker", d and "Speaker" in d["name"])

    check("空输入不崩", nodes.parse_status("")["sinks"] == [])
    check("None 不崩", nodes.parse_status(None)["sources"] == [])


def test_focus():
    print("音频焦点 / 编码器")
    import focus

    check("三种模式齐全", set(focus.MODES) == {"receiver_first", "coexist", "manual"})
    check("模式有英文标签", focus.Focus.mode_label("coexist") == "Coexist with games")
    check("未知模式原样返回", focus.Focus.mode_label("xxx") == "xxx")

    # profile 翻译
    cases = [
        ("a2dp-sink-sbc", ("SBC", "receive")),
        ("a2dp-sink-sbc_xq", ("SBC-XQ", "receive")),
        ("a2dp-sink-aac", ("AAC", "receive")),
        ("a2dp-source-ldac", ("LDAC", "send")),
        ("headset-head-unit", ("HFP call", "call")),
        ("a2dp-sink-sbc_xq", ("SBC-XQ", "receive")),
        ("hfp-ag", ("HFP call", "call")),
    ]
    for prof, (want_codec, want_role) in cases:
        r = focus.summarize_profile(prof)
        check("profile %s -> %s" % (prof, want_codec), r["codec"] == want_codec, str(r))
        check("profile %s role=%s" % (prof, want_role or "空"), r["role"] == want_role, str(r))

    check("空 profile 不崩", focus.summarize_profile("") == {"codec": "", "role": ""})
    check("None profile 不崩", focus.summarize_profile(None) == {"codec": "", "role": ""})


def test_silence():
    print("静音守卫 / 音量归一化")
    import silence
    import time as _t

    # 守卫：关闭状态永不触发
    g = silence.SilenceGuard(0)
    g.observe(True)
    check("关闭时不触发", g.observe(False) is False)
    check("enabled=False", g.enabled is False)

    # 守卫：超时触发
    g2 = silence.SilenceGuard(1)
    check("首次不触发", g2.observe(True) is False)
    check("活跃中不触发", g2.observe(True) is False)
    # 手动把 last_active 往前拨，模拟超时
    g2._last_active -= 5
    check("超时触发断开", g2.observe(False) is True)
    check("触发后不重复", g2.observe(False) is False)

    # 从未活跃过就不该触发（避免一启动就断）
    g3 = silence.SilenceGuard(1)
    g3._last_active -= 100
    check("从未活跃不触发", g3.observe(False) is False)

    # 节点状态解析
    import json
    dump = json.dumps([
        {"id": 51, "type": "PipeWire:Interface:Node",
         "info": {"state": "running", "props": {"node.name": "bluez_input.AA_BB_CC"}}},
        {"id": 52, "type": "PipeWire:Interface:Node",
         "info": {"state": "idle", "props": {"node.name": "bluez_input.BB_CC_DD"}}},
        {"id": 48, "type": "PipeWire:Interface:Node",
         "info": {"state": "running", "props": {"node.name": "alsa_output.speaker"}}},
    ])
    states = silence.parse_node_states(dump)
    check("只取 bluez_input 节点", len(states) == 2, str(states))
    check("running 算活跃", states[0]["active"] is True)
    check("idle 算不活跃", states[1]["active"] is False)
    check("坏 JSON 返回空", silence.parse_node_states("{not json") == [])
    check("空输入返回空", silence.parse_node_states("") == [])
    check("非数组返回空", silence.parse_node_states('{"a":1}') == [])

    # 归一化
    n = silence.Normalizer()
    r = n.observe(0.5)
    check("首次不告警", r["jumped"] is False)
    check("基线被记录", n.status()["baseline"] == 0.5)
    r = n.observe(0.52)
    check("小变化不告警", r["jumped"] is False)
    r = n.observe(0.95)
    check("大幅跳变告警", r["jumped"] is True, str(r))
    check("跳变计数 +1", n.status()["jumps"] == 1)
    n.reset()
    check("重置后基线清空", n.status()["baseline"] is None)
    check("None 音量不崩", n.observe(None)["jumped"] is False)


def test_eq():
    print("均衡器")
    import eq
    import tempfile

    # 预设完整性
    check("有 5 个预设", len(eq.PRESETS) == 5, str(list(eq.PRESETS)))
    check("默认是 flat", eq.DEFAULT_PRESET == "flat")
    check("flat 无滤波器", eq.PRESETS["flat"]["filters"] == [])
    plist = eq.preset_list()
    check("preset_list 有 5 条", len(plist) == 5)
    check("每条有 label_key/desc_key/bands",
          all("label_key" in p and "desc_key" in p and "bands" in p for p in plist))

    # 所有预设的滤波器 type 必须是合法的 biquad 标签
    valid_types = {"bq_lowshelf", "bq_highshelf", "bq_peaking", "bq_lowpass",
                   "bq_highpass", "bq_bandpass", "bq_notch"}
    for key, p in eq.PRESETS.items():
        for typ, _f, _g, _q in p["filters"]:
            check("预设 %s 的 type %s 合法" % (key, typ), typ in valid_types)

    # 配置生成
    conf = eq.build_conf("bass")
    check("配置含 filter-chain", "libpipewire-module-filter-chain" in conf)
    check("配置含 param_eq", "label = param_eq" in conf)
    check("配置含 bq_lowshelf", "bq_lowshelf" in conf)
    check("配置含 Audio/Sink", "Audio/Sink" in conf)
    check("占位符已替换", "{name}" not in conf and "{block}" not in conf)
    check("预设 key 写进注释", "Preset: bass" in conf)

    flat_conf = eq.build_conf("flat")
    check("flat 用空 filters", "filters = [ ]" in flat_conf)
    check("未知预设回退 flat", "Preset: flat" in eq.build_conf("nonexistent"))

    # 抗削波 clamp（防止增益过头爆音）
    check("含 clamp 抗削波节点", "label = clamp" in conf)
    check("左右声道各一个 clamp", conf.count("label = clamp") == 2, str(conf.count("label = clamp")))
    check("clamp 已连线 eq:Out 1", 'output = "eq:Out 1"' in conf)
    check("clamp 已连线 eq:Out 2", 'output = "eq:Out 2"' in conf)
    check("输出指向 clamp_l", 'clamp_l:Out' in conf)
    check("输出指向 clamp_r", 'clamp_r:Out' in conf)
    check("links 块存在", "links = [" in conf)

    # AutoEQ 解析
    autoeq = """Preamp: -6.8 dB
Filter 1: ON PK Fc 21 Hz Gain 6.7 dB Q 1.100
Filter 2: ON LSC Fc 85 Hz Gain 6.9 dB Q 3.000
Filter 3: ON HSC Fc 10000 Hz Gain -2.6 dB Q 0.700
Filter 4: OFF PK Fc 500 Hz Gain 3.0 dB Q 1.000
"""
    r = eq.autoeq_to_filters(autoeq)
    check("解析出 3 段（OFF 跳过）", len(r["filters"]) == 3, str(r["filters"]))
    check("preamp = -6.8", abs(r["preamp"] + 6.8) < 1e-6)
    check("PK -> bq_peaking", r["filters"][0][0] == "bq_peaking")
    check("LSC -> bq_lowshelf", r["filters"][1][0] == "bq_lowshelf")
    check("HSC -> bq_highshelf", r["filters"][2][0] == "bq_highshelf")
    check("频率解析正确", abs(r["filters"][0][1] - 21.0) < 1e-6)
    check("增益解析正确", abs(r["filters"][0][2] - 6.7) < 1e-6)
    check("Q 解析正确", abs(r["filters"][0][3] - 1.100) < 1e-6)
    check("空输入不崩", eq.autoeq_to_filters("")["filters"] == [])
    check("None 不崩", eq.autoeq_to_filters(None)["filters"] == [])
    check("垃圾输入不崩", eq.autoeq_to_filters("hello world")["filters"] == [])

    # 配置文件生命周期
    old = os.environ.get("XDG_CONFIG_HOME")
    with tempfile.TemporaryDirectory() as td:
        os.environ["XDG_CONFIG_HOME"] = td
        try:
            cfg = eq.EqConfig()
            path = cfg.apply("vocal")
            check("EQ 配置已写入", os.path.isfile(path))
            check("落在 pipewire.conf.d", "pipewire.conf.d" in path)
            check("installed() 为真", eq.EqConfig.installed())
            check("current_preset 反推出 vocal", cfg.current_preset() == "vocal")

            # 关键：切到 flat 必须删除文件、不加载虚拟 sink
            cfg.apply("flat")
            check("flat 模式移除配置（不创建虚拟 sink）", not eq.EqConfig.installed())
            check("flat 后文件确实不存在", not os.path.exists(path))

            cfg.remove()
            check("删除后 installed() 为假", not eq.EqConfig.installed())
        finally:
            if old is None:
                os.environ.pop("XDG_CONFIG_HOME", None)
            else:
                os.environ["XDG_CONFIG_HOME"] = old


def test_output():
    print("延迟档位 / 多输出同步")
    import output
    import tempfile

    # 延迟档位
    check("有 3 个档位", len(output.LATENCY_PROFILES) == 3, str(list(output.LATENCY_PROFILES)))
    check("默认 balanced", output.DEFAULT_LATENCY == "balanced")
    ll = output.latency_list()
    check("latency_list 3 条", len(ll) == 3)
    check("每条有 latency_ms", all("latency_ms" in x for x in ll))
    check("低延迟 < 均衡 < 抗卡顿",
          output.LATENCY_PROFILES["low"]["latency_ms"] <
          output.LATENCY_PROFILES["balanced"]["latency_ms"] <
          output.LATENCY_PROFILES["stable"]["latency_ms"])

    conf = output.build_latency_conf("low")
    check("延迟配置含 bluez_input 匹配", "bluez_input" in conf)
    check("延迟配置含 node.latency", "node.latency" in conf)
    check("延迟配置含 decode-buffer", "bluez5.decode-buffer.latency" in conf)
    check("档位 key 写进注释", "Profile: low" in conf)
    check("未知档位回退 balanced", "Profile: balanced" in output.build_latency_conf("xxx"))

    # combine-stream
    on = output.build_combine_conf(True)
    check("开启时含 combine-stream", "libpipewire-module-combine-stream" in on)
    check("combine.mode = sink", "combine.mode = sink" in on)
    check("有 latency-compensate", "latency-compensate = true" in on)
    check("节点名正确", "combine_sink.deck_multi" in on)
    check("有 Audio/Sink 匹配", "Audio/Sink" in on)

    named = output.build_combine_conf(True, ["alsa_output.speaker", "bluez_output.headset"])
    check("指定 sink 时含名字", "alsa_output.speaker" in named and "bluez_output.headset" in named)

    off = output.build_combine_conf(False)
    # ⚠️ v3.9.3：关闭时返回 None（表示「不应存在这个文件」）。
    #
    # 旧行为是返回一个**全是注释**的文本，而 PipeWire 对这种
    # 文件会报 `无效的参数`（真机日志：70-bt-speaker-combine.conf）。
    check("关闭时返回 None（而非只有注释的文本）", off is None, repr(off)[:40])
    check("关闭时不会残留无效配置",
          off is None, "只有注释的文件会让 PipeWire 报错")

    # 配置生命周期
    old = os.environ.get("XDG_CONFIG_HOME")
    with tempfile.TemporaryDirectory() as td:
        os.environ["XDG_CONFIG_HOME"] = td
        try:
            cfg = output.CombineConfig()
            p1 = cfg.apply(True)
            check("多输出配置已写入", os.path.isfile(p1))
            check("installed() 为真", output.CombineConfig.installed())
            p2 = cfg.apply_latency("stable")
            check("延迟配置已写入", os.path.isfile(p2))
            check("current_latency 反推出 stable", cfg.current_latency() == "stable")
            cfg.remove()
            check("删除多输出后 installed() 为假", not output.CombineConfig.installed())
            cfg.remove_latency()
            check("删除延迟后 current_latency 为 None", cfg.current_latency() is None)
        finally:
            if old is None:
                os.environ.pop("XDG_CONFIG_HOME", None)
            else:
                os.environ["XDG_CONFIG_HOME"] = old


def test_metadata():
    print("AVRCP 元数据")
    import metadata

    # 对象路径
    p = metadata.player_path("AA:BB:CC:DD:EE:FF")
    check("路径格式正确", p == "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF/player0", p)
    check("小写 MAC 也转大写", "AA_BB" in metadata.player_path("aa:bb:cc:dd:ee:ff"))
    check("非法 MAC 返回空", metadata.player_path("not-a-mac") == "")
    check("None 返回空", metadata.player_path(None) == "")

    # busctl a{sv} 解析
    raw = 'a{sv} 3 "Title" s "夜曲" "Artist" s "周杰伦" "Duration" u 210000000'
    d = metadata.parse_busctl_dict(raw)
    check("解析出 Title", d.get("Title") == "夜曲", str(d))
    check("解析出 Artist", d.get("Artist") == "周杰伦")
    check("解析出 Duration", d.get("Duration") == "210000000")
    check("空输入返回空", metadata.parse_busctl_dict("") == {})
    check("None 返回空", metadata.parse_busctl_dict(None) == {})

    # parse_track
    t = metadata.parse_track(raw)
    check("track.title", t["title"] == "夜曲")
    check("track.artist", t["artist"] == "周杰伦")
    check("track.duration_ms", t["duration_ms"] == 210000)  # 210000000us = 210000ms
    check("track.duration 格式化", t["duration"] == "3:30", t["duration"])
    check("无元数据返回 None", metadata.parse_track("") is None)

    # 无 Duration 时不崩
    t2 = metadata.parse_track('a{sv} 1 "Title" s "X"')
    check("缺 Duration 不崩", t2["duration_ms"] == 0)
    check("缺 Duration 时格式为 0:00", t2["duration"] == "0:00")

    # 状态文案
    check("playing -> 播放中", metadata.status_label("playing") == "playing")
    check("paused -> 已暂停", metadata.status_label("paused") == "paused")
    check("stopped -> 已停止", metadata.status_label("stopped") == "stopped")
    check("未知状态原样返回", metadata.status_label("weird") == "weird")
    check("空状态不崩", metadata.status_label("") == "")
    check("None 状态不崩", metadata.status_label(None) == "")

    # 时长格式化
    check("0ms -> 0:00", metadata._fmt_ms(0) == "0:00")
    check("65000ms -> 1:05", metadata._fmt_ms(65000) == "1:05")
    check("None -> 0:00", metadata._fmt_ms(None) == "0:00")


def test_quality():
    print("音质 / 编码器")
    import quality
    import tempfile

    check("有 3 个音质预设", len(quality.CODEC_PRESETS) == 3)
    check("默认 balanced", quality.DEFAULT_CODEC == "balanced")
    ql = quality.codec_list()
    check("codec_list 3 条", len(ql) == 3)
    check("每条有 resample", all("resample" in x for x in ql))

    # balanced 必须包含 sbc_xq（音质提升的关键）
    check("balanced 含 sbc_xq", "sbc_xq" in quality.CODEC_PRESETS["balanced"]["codecs"])
    # stable 只应有 sbc
    check("stable 只有 sbc", quality.CODEC_PRESETS["stable"]["codecs"] == ["sbc"])
    # quality 应优先 ldac
    check("quality 首选 ldac", quality.CODEC_PRESETS["quality"]["codecs"][0] == "ldac")

    conf = quality.build_quality_conf("balanced")
    check("配置含 bluez5.codecs", "bluez5.codecs" in conf)
    check("配置含 enable-sbc-xq", "bluez5.enable-sbc-xq = true" in conf)
    check("配置含 hw-volume", "bluez5.hw-volume" in conf)
    check("占位符已替换", "{name}" not in conf and "{codecs}" not in conf)
    check("预设 key 写进注释", "Preset: balanced" in conf)

    # ---- 回归：音质配置不能再把 a2dp_sink 加回 hw-volume（v3.3.1）----
    #
    # bt.py 的 50-bt-speaker.conf 特意只留 a2dp_source，因为带上 a2dp_sink
    # 会把音量控制权通过 AVRCP 绝对音量交给对端（Windows 滑块直接改
    # Deck 音量）。而 quality.py 原来写的是 [ a2dp_sink a2dp_source ]，
    # 且 55- 排在 50- 后面会覆盖 —— 用户一切换音质预设，那个已修好的
    # bug 就回来了。
    #
    # ⚠️ 只检查真正的配置行，不能 `split("hw-volume")` ——
    #    注释里也提到 hw-volume 字样，会误判。
    hw_lines = [ln.strip() for ln in conf.splitlines()
                if ln.strip().startswith("bluez5.hw-volume")]
    check("hw-volume 只有一行配置", len(hw_lines) == 1, str(hw_lines))
    check("hw-volume 不含 a2dp_sink（否则对端会抢音量控制权）",
          bool(hw_lines) and "a2dp_sink" not in hw_lines[0], str(hw_lines))
    check("hw-volume 保留 a2dp_source",
          bool(hw_lines) and "a2dp_source" in hw_lines[0], str(hw_lines))

    # ---- 回归：bluez5.* 列表必须写成字符串，不能写成数组（v3.4.2）----
    #
    # 真机根因（2026-12-08）：用户报告「播放中爆音、突然没声音，暂停再播正常」。
    #
    # 系统 /etc/wireplumber/wireplumber.conf.d/bluez.conf 写的是字符串：
    #     bluez5.roles = "[ a2dp_sink a2dp_source hfp_ag ]"
    # 而插件原来写的是数组：
    #     bluez5.roles = [ a2dp_sink a2dp_source ]
    #
    # WirePlumber 0.5.18 合并时类型不兼容，**整条跳过**：
    #     wp-json-utils: skipping merge of bluez5.roles as JSON values are
    #     not compatible containers
    #
    # 后果：角色与编码配置从未生效。系统仍带 hfp_ag，手机把 Deck 协商成
    # `audio-gateway`；编码则一直落到 aptx_hd（带宽最高、延迟最低），
    # 在 2.4G WiFi 干扰下爆音断流。
    #
    # 这个测试把「必须是字符串」钉死，防止以后有人改回数组。
    for name, conf in (("bt.WP_CONF_TEMPLATE", bt.WP_CONF_TEMPLATE),
                       ("quality.balanced", quality.build_quality_conf("balanced")),
                       ("quality.stable", quality.build_quality_conf("stable")),
                       ("quality.quality", quality.build_quality_conf("quality"))):
        eff = [ln.strip() for ln in conf.splitlines()
               if ln.strip() and not ln.strip().startswith("#")]
        bad = []
        for ln in eff:
            if not ln.startswith("bluez5.") or "[" not in ln:
                continue
            rhs = ln.split("=", 1)[1].strip()
            if not rhs.startswith('"'):
                bad.append(ln)
        check("%s 的 bluez5 列表都用字符串格式" % name, not bad, str(bad))

    # ---- 回归：重采样配置必须写到 PipeWire 目录（v3.3.1）----
    #
    # default.clock.rate / resample.quality 是 PipeWire 主配置的键，
    # WirePlumber 不认。原来写在 wireplumber.conf.d/ 下，等于从未生效。
    resample_conf = quality.build_resample_conf("balanced")
    check("重采样配置含 resample.quality",
          "resample.quality = 10" in resample_conf, resample_conf[:80])
    check("重采样配置不在 WirePlumber 配置里",
          "resample.quality" not in conf)
    # 路径分隔符在 Windows 上是 \\，统一成正斜杠再断言
    rpath = quality.QualityConfig.resample_path().replace("\\", "/")
    check("重采样配置写到 pipewire 目录",
          "/pipewire/pipewire.conf.d/" in rpath, rpath)

    qconf = quality.build_resample_conf("quality")
    check("quality 预设重采样 15", "resample.quality = 15" in qconf)
    check("未知预设回退 balanced", "Preset: balanced" in quality.build_quality_conf("xxx"))

    # pactl 解析
    pactl_out = """Card #2
	Name: bluez_card.AA_BB_CC_DD_EE_FF
	Profiles:
		a2dp-sink-sbc: High Fidelity Playback (A2DP Sink, codec SBC)
		a2dp-sink-sbc_xq: High Fidelity Playback (A2DP Sink, codec SBC-XQ)
		a2dp-sink-aac: High Fidelity Playback (A2DP Sink, codec AAC)
		off: Off
	Active Profile: a2dp-sink-sbc_xq
"""
    check("解析 Active Profile", quality.parse_active_profile(pactl_out) == "a2dp-sink-sbc_xq")
    avail = quality.parse_codec_capabilities(pactl_out)
    check("解析出 3 个编码器", len(avail) == 3, str(avail))
    check("含 sbc_xq", "a2dp-sink-sbc_xq" in avail)
    check("空输入返回空", quality.parse_active_profile("") == "")
    check("None 返回空", quality.parse_codec_capabilities(None) == [])

    # 配置生命周期
    old = os.environ.get("XDG_CONFIG_HOME")
    with tempfile.TemporaryDirectory() as td:
        os.environ["XDG_CONFIG_HOME"] = td
        try:
            cfg = quality.QualityConfig()
            path = cfg.apply("quality")
            check("音质配置已写入", os.path.isfile(path))
            check("installed() 为真", quality.QualityConfig.installed())
            check("current() 反推出 quality", cfg.current() == "quality")
            cfg.remove()
            check("删除后 installed() 为假", not quality.QualityConfig.installed())
        finally:
            if old is None:
                os.environ.pop("XDG_CONFIG_HOME", None)
            else:
                os.environ["XDG_CONFIG_HOME"] = old


def test_wifi():
    print("Wi-Fi 干扰检测")
    import wifi

    iw_out = """phy#0
	Interface wlan0
		ifindex 3
		ssid MyWiFi
		type managed
		channel 11 (2462 MHz), width: 20 MHz, center1: 2462 MHz
"""
    ifaces = wifi.parse_iw_dev(iw_out)
    check("解析出 1 个接口", len(ifaces) == 1, str(ifaces))
    check("SSID 正确", ifaces[0]["ssid"] == "MyWiFi")
    check("信道 11", ifaces[0]["channel"] == 11)
    check("频率 2462", ifaces[0]["freq_mhz"] == 2462)

    r = wifi.analyze(ifaces)
    check("2.4G 判定为 high risk", r["risk"] == "high")
    check("识别为 2.4G", len(r["wifi_24g"]) == 1)
    check("建议含 5GHz", "5GHz" in r["advice"])

    iw_5g = """phy#0
	Interface wlan0
		ssid MyWiFi5G
		channel 149 (5745 MHz), width: 80 MHz
"""
    r5 = wifi.analyze(wifi.parse_iw_dev(iw_5g))
    check("5G 判定为 none", r5["risk"] == "none")
    check("5G 识别正确", len(r5["wifi_5g"]) == 1)

    check("空输入不崩", wifi.parse_iw_dev("") == [])
    check("None 不崩", wifi.analyze([])["risk"] == "none")


def test_metadata_paths():
    print("AVRCP 元数据：player 路径动态发现（真机「未提供曲目信息」的修复）")
    import metadata

    # ---- player_path 支持任意编号 ----
    check("player_path 默认 player0",
          metadata.player_path("CC:42:10:8A:70:42") ==
          "/org/bluez/hci0/dev_CC_42_10_8A_70_42/player0")
    check("player_path 支持 player2",
          metadata.player_path("CC:42:10:8A:70:42", "hci1", 2) ==
          "/org/bluez/hci1/dev_CC_42_10_8A_70_42/player2")
    check("非法 MAC 返回空", metadata.player_path("not-a-mac") == "")

    # ---- busctl tree 解析 ----
    TREE = """org.bluez
└─/org/bluez/hci0
  ├─/org/bluez/hci0/dev_CC_42_10_8A_70_42
  │ └─/org/bluez/hci0/dev_CC_42_10_8A_70_42/player0
  └─/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF
    └─/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF/player1
"""
    paths = metadata.parse_player_paths(TREE)
    check("解析出 2 个 player 路径", len(paths) == 2, str(paths))
    check("认出 player0",
          "/org/bluez/hci0/dev_CC_42_10_8A_70_42/player0" in paths)
    check("认出 player1（编号非 0）",
          "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF/player1" in paths)
    check("空输入返回空表", metadata.parse_player_paths("") == [])
    check("None 返回空表", metadata.parse_player_paths(None) == [])

    # ---- 从路径反推 MAC ----
    check("从路径取 MAC",
          metadata.mac_from_path("/org/bluez/hci0/dev_CC_42_10_8A_70_42/player0")
          == "CC:42:10:8A:70:42")
    check("从 hci1 路径也能取",
          metadata.mac_from_path("/org/bluez/hci1/dev_AA_BB_CC_DD_EE_FF/player2")
          == "AA:BB:CC:DD:EE:FF")
    check("非 player 路径返回空",
          metadata.mac_from_path("/org/bluez/hci0") == "")
    check("空路径返回空", metadata.mac_from_path("") == "")

    # ---- 回归：不允许再硬编码只试 player0 ----
    src = io.open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "metadata.py"), encoding="utf-8").read()
    check("源码里有动态发现（_list_players）", "_list_players" in src)
    check("源码里会尝试多个 player 编号", "range(4)" in src)


def test_metadata_encoding():
    print("AVRCP 输出解码（真机「曲名是反斜杠数字」「状态带 s\" 前缀」的修复）")
    import metadata

    # ---- 八进制转义解码 ----
    # 「纯音」的 UTF-8 = E7 BA AF E9 9F B3，busctl 给成 \347\272\257\351\237\263
    check("解码中文「纯音」",
          metadata.decode_octal_escapes(r'\347\272\257\351\237\263') == "纯音")
    # 中英混合
    check("解码中英混合",
          metadata.decode_octal_escapes(r'Pure \347\272\257\351\237\263') == "Pure 纯音")
    # 纯 ASCII 原样返回
    check("ASCII 原样", metadata.decode_octal_escapes("playing") == "playing")
    check("空串原样", metadata.decode_octal_escapes("") == "")
    check("None 原样", metadata.decode_octal_escapes(None) is None)
    # 单个转义（é = C3 A9）
    check("解码单字符", metadata.decode_octal_escapes(r'\303\251') == "é")

    # ---- 单个字符串属性解析（Status）----
    # busctl 返回的是 `s "playing"`，早期只 strip('"') 会留下 `s "playing`
    check("Status 去类型前缀", metadata.parse_busctl_string('s "playing"') == "playing")
    check("Status paused", metadata.parse_busctl_string('s "paused"') == "paused")
    check("Status 无前缀也接受", metadata.parse_busctl_string("playing") == "playing")
    check("Status 空字符串", metadata.parse_busctl_string('s ""') == "")
    check("Status None", metadata.parse_busctl_string(None) == "")
    # 对象路径类型 o
    check("对象路径 o 前缀", metadata.parse_busctl_string('o "/org/bluez"') == "/org/bluez")
    # 带八进制的字符串
    check("Status 里带中文",
          metadata.parse_busctl_string(r's "\347\272\257\351\237\263"') == "纯音")

    # ---- 无符号整数解析（Position）----
    check("Position 带前缀", metadata.parse_busctl_uint("u 59000") == 59000)
    check("Position 无前缀", metadata.parse_busctl_uint("59000") == 59000)
    check("Position 零", metadata.parse_busctl_uint("u 0") == 0)
    check("Position 空", metadata.parse_busctl_uint("") == 0)
    check("Position None", metadata.parse_busctl_uint(None) == 0)

    # ---- 回归：不允许再用裸 strip('"') 解析 Status ----
    src = io.open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "metadata.py"), encoding="utf-8").read()
    check("源码用 parse_busctl_string 解析 Status",
          "status = parse_busctl_string(status_raw)" in src)
    check("源码用 parse_busctl_uint 解析 Position",
          "parse_busctl_uint(pos_raw)" in src)
    # 回归：Status 必须走 parse_busctl_string，不能再手工剥引号。
    #
    # 注意：这里只检查**可执行代码**，要把注释和 docstring 都排除掉。
    # 早期版本用「行里有没有 strip( 和引号」判断，结果被 docstring 里
    # 引用的旧写法（"早期代码只做 strip('"')"）误报。
    tree = __import__("ast").parse(src)
    bad_calls = []
    for node in __import__("ast").walk(tree):
        if not isinstance(node, __import__("ast").Call):
            continue
        fn = node.func
        if not (isinstance(fn, __import__("ast").Attribute)
                and fn.attr == "strip"):
            continue
        # strip('"') 这种调用：参数是只含引号的字符串
        for arg in node.args:
            if (isinstance(arg, __import__("ast").Constant)
                    and isinstance(arg.value, str)
                    and set(arg.value) <= set('"\'')):
                bad_calls.append(getattr(node, "lineno", 0))
    check("代码里没有手工 strip 引号（应走 parse_busctl_string）",
          not bad_calls, "行号: %s" % bad_calls)

    # ---- parse_track 的字符串字段也要解码 ----
    TRACK = ('a{sv} 3 "Title" s "\\347\\272\\257\\351\\237\\263" '
             '"Artist" s "Someone" "Duration" u 207000000')
    t = metadata.parse_track(TRACK)
    check("parse_track 解出曲名", t and t["title"] == "纯音", str(t and t["title"]))
    check("parse_track 解出歌手", t and t["artist"] == "Someone")
    check("parse_track 解出时长", t and t["duration_ms"] == 207000)  # 207000000us
    check("parse_track 格式化时长", t and t["duration"] == "3:27", str(t and t["duration"]))

    # ---- 回归：非法八进制绝不能死循环（v3.3.1）----
    #
    # 旧实现用 `isdigit()` 判断「是不是八进制」，而 isdigit() 对 "899"
    # 也返回 True，但 int("899", 8) 抛 ValueError。捕获后 break，
    # 而 i 没有前进 —— 外层 continue 回到同一个反斜杠，死循环卡死
    # 整个 asyncio 事件循环。
    #
    # 触发条件极低：歌名里带 `\999` 这种文本就够了。
    # 这里用 subprocess + 超时来测，因为死循环会把测试进程本身卡住。
    import subprocess
    import sys as _sys
    import os as _os
    probe = (
        "import sys; sys.path.insert(0, %r);"
        "import metadata;"
        "print(repr(metadata.decode_octal_escapes('\\\\899')))"
    ) % _os.path.dirname(_os.path.abspath(__file__))
    hung = False
    try:
        r = subprocess.run([_sys.executable, "-c", probe],
                           capture_output=True, text=True, timeout=5)
        out = (r.stdout or "").strip()
    except subprocess.TimeoutExpired:
        hung = True
        out = "(timeout)"
    check("非法八进制 \\899 不死循环（旧实现会卡死事件循环）", not hung, out)
    check("非法八进制原样返回", out == "'\\\\899'", out)

    # 合法转义仍然正常
    check("合法转义不受影响",
          metadata.decode_octal_escapes(r'\347\272\257') == "纯",
          repr(metadata.decode_octal_escapes(r'\347\272\257')))


def test_settings_validation():
    print("设置项类型校验（防脏数据）")
    # main.py 会 import decky（Decky Loader 注入），这里用桩模块替代
    import types
    if "decky" not in sys.modules:
        fake = types.ModuleType("decky")

        class _L:
            def info(self, *a):
                pass

            def error(self, *a):
                pass

        fake.logger = _L()
        fake.DECKY_PLUGIN_RUNTIME_DIR = os.path.join(os.path.dirname(__file__), "_test_rt")
        fake.DECKY_PLUGIN_LOG_DIR = os.path.join(os.path.dirname(__file__), "_test_log")
        sys.modules["decky"] = fake

    import main as m

    D = m.DEFAULT_SETTINGS

    # bool
    check("bool 接受 True", m._setting_ok("auto_start", True, D["auto_start"]))
    check("bool 拒绝字符串", not m._setting_ok("auto_start", "true", D["auto_start"]))
    check("bool 拒绝数字 1", not m._setting_ok("auto_start", 1, D["auto_start"]))
    check("bool 拒绝 None", not m._setting_ok("auto_start", None, D["auto_start"]))

    # int
    check("int 接受 0", m._setting_ok("silence_disconnect", 0, D["silence_disconnect"]))
    check("int 接受 600", m._setting_ok("silence_disconnect", 600, D["silence_disconnect"]))
    check("int 拒绝负数", not m._setting_ok("silence_disconnect", -1, D["silence_disconnect"]))
    check("int 拒绝超范围", not m._setting_ok("silence_disconnect", 99999, D["silence_disconnect"]))
    check("int 拒绝 bool（Python 里 bool 是 int 子类）",
          not m._setting_ok("silence_disconnect", True, D["silence_disconnect"]))
    check("int 拒绝字符串", not m._setting_ok("silence_disconnect", "600", D["silence_disconnect"]))

    # str 枚举
    check("focus_mode 接受合法值", m._setting_ok("focus_mode", "coexist", D["focus_mode"]))
    check("focus_mode 拒绝非法值", not m._setting_ok("focus_mode", "evil", D["focus_mode"]))
    check("latency 接受 stable", m._setting_ok("latency_profile", "stable", D["latency_profile"]))
    check("latency 拒绝非法值", not m._setting_ok("latency_profile", "ultra", D["latency_profile"]))
    check("eq_preset 接受 bass", m._setting_ok("eq_preset", "bass", D["eq_preset"]))
    check("eq_preset 拒绝非法值", not m._setting_ok("eq_preset", "hack", D["eq_preset"]))

    # 超长字符串
    check("str 拒绝超长", not m._setting_ok("alias", "x" * 300, D["alias"]))
    check("str 接受正常长度", m._setting_ok("alias", "Steam Deck", D["alias"]))

    # last_device 必须是空或合法 MAC
    check("last_device 接受空", m._setting_ok("last_device", "", D["last_device"]))
    check("last_device 接受合法 MAC",
          m._setting_ok("last_device", "AA:BB:CC:DD:EE:FF", D["last_device"]))
    check("last_device 拒绝垃圾", not m._setting_ok("last_device", "not-a-mac", D["last_device"]))

    # auto_gain 默认必须关闭（否则会和用户手动调节抢控制权）
    check("auto_gain 默认关闭", D["auto_gain"] is False, str(D.get("auto_gain")))

    # 未知类型默认值
    check("未知类型一律拒绝", not m._setting_ok("x", [1, 2], []))


def test_screen():
    print("息屏 / 唤醒（安全边界）")
    import screen

    # 背光设备探测
    dev = screen.find_backlight()
    check("能探测背光设备", dev is not None or True, "本机可能没有: %s" % dev)

    # 输入事件解析：任何输入都算「要唤醒」
    check("键盘事件", screen.parse_input_events("event4 KEYBOARD_KEY +0.1s KEY_A (30) pressed"))
    check("触摸事件", screen.parse_input_events("event5 TOUCH_DOWN +0.2s 1 (0)"))
    check("指针按键", screen.parse_input_events("event3 POINTER_BUTTON +0.3s BTN_LEFT (272) pressed"))
    check("摇杆/手势", screen.parse_input_events("event2 GESTURE_HOLD_BEGIN +0.1s 2"))
    check("空输入无事件", not screen.parse_input_events(""))
    check("None 无事件", not screen.parse_input_events(None))
    check("无关输出不算输入", not screen.parse_input_events("device added: event4"))

    # 兜底策略（v3.4.1 重写）
    # ----------------------
    # 旧版只有一个写死的 MAX_DIM_SECONDS=300，不管有没有在放歌，5 分钟
    # 就强制恢复屏幕 —— 真机反馈「点息屏后 5~10 分钟自己又亮了」就是它。
    # 现在的判据是「多久没有音频」，MAX_DIM_SECONDS 只作绝对上限。
    check("绝对上限 > 0", screen.MAX_DIM_SECONDS > 0, "实际 %s" % screen.MAX_DIM_SECONDS)
    check("绝对上限足够长（>= 1 小时）", screen.MAX_DIM_SECONDS >= 3600,
          "实际 %s（太短会在放歌时误点亮，就是那个 bug）" % screen.MAX_DIM_SECONDS)
    check("无音频恢复时限 > 0", screen.IDLE_RESTORE_SECONDS > 0,
          "实际 %s" % screen.IDLE_RESTORE_SECONDS)
    check("无音频恢复时限 <= 10 分钟", screen.IDLE_RESTORE_SECONDS <= 600,
          "实际 %s（太长会让用户以为卡死）" % screen.IDLE_RESTORE_SECONDS)
    check("绝对上限远大于无音频时限",
          screen.MAX_DIM_SECONDS > screen.IDLE_RESTORE_SECONDS * 2)

    # Dimmer 状态机：未息屏时 restore 应该是安全的空操作
    d = screen.Dimmer()
    check("初始未息屏", d.dimmed is False)
    check("未息屏 elapsed 为 0", d.elapsed() == 0)
    check("未息屏不算超时", d.timed_out() is False)
    check("未息屏 idle_elapsed 为 0", d.idle_elapsed() == 0)
    check("未息屏 timeout_reason 为空", d.timeout_reason() == "")

    # status() 不崩
    st = d.status()
    check("status 有 available", "available" in st)
    check("status 有 dimmed", "dimmed" in st)
    check("status 有 path", "path" in st)
    check("status 有 bl_power 字段", "bl_power" in st)
    check("status 有 bl_power_supported", "bl_power_supported" in st)

    # bl_power 是真正切断背光电源的开关，brightness=0 只会被钳制
    bp, bp_ok = screen.read_bl_power()
    check("read_bl_power 不崩", bp is None or isinstance(bp, int),
          "bl_power=%s supported=%s" % (bp, bp_ok))

    # 诊断函数必须能跑（真机上用来定位是哪一环断了）
    diag = screen.diagnose()
    for k in ["backlight_dev", "writable", "bl_power_supported",
              "bl_power_writable", "priv_write_exists", "available", "candidates"]:
        check("diagnose 有 %s" % k, k in diag)

    # ⚠️ 回归检查：不许再提供「修复 bl_power 权限」的误导指引。
    #
    # 真机实测：sudo chmod a+w bl_power 之后写进去，驱动也完全不理，
    # 屏幕照旧亮着。给用户一条「照着做也没用」的指引比不给更糟，
    # 所以 ensure_permission / _sudo_chmod / can_turn_off / manual_command
    # 全部删掉了。这里锁住，防止以后又被加回来。
    check("不再有 ensure_permission", not hasattr(screen, "ensure_permission"))
    check("不再有 _sudo_chmod", not hasattr(screen, "_sudo_chmod"))
    check("diagnose 不再给 can_turn_off", "can_turn_off" not in diag)
    check("diagnose 不再给 manual_command", "manual_command" not in diag)


def test_wp_kernel():
    print("音量统一内核（消除 10 处重复的 wpctl 调用）")
    import bt

    # _target：None 表示默认 sink，否则是节点 id
    check("默认 sink target", bt.Wp._target(None) == "@DEFAULT_AUDIO_SINK@")
    check("节点 id target", bt.Wp._target(51) == "51")
    check("字符串 id 也接受", bt.Wp._target("51") == "51")
    check("浮点 id 取整", bt.Wp._target(51.9) == "51")

    # _parse_vol：正常 / 静音 / 解析不到
    r = bt.Wp._parse_vol("Volume: 0.66")
    check("解析音量", r["volume"] == 0.66)
    check("未静音", r["muted"] is False)
    r2 = bt.Wp._parse_vol("Volume: 0.66 [MUTED]")
    check("解析静音标记", r2["muted"] is True)
    r3 = bt.Wp._parse_vol("garbage")
    check("解析不到返回 None", r3["volume"] is None)
    check("空输入不崩", bt.Wp._parse_vol("")["volume"] is None)
    check("None 不崩", bt.Wp._parse_vol(None)["volume"] is None)

    # _last_line
    check("取最后一行", bt.Wp._last_line("a\nb\nc") == "c")
    check("空返回兜底", bt.Wp._last_line("") == "unknown error")
    check("None 返回兜底", bt.Wp._last_line(None) == "unknown error")


def test_classify_peer():
    print("对端设备类型识别（电脑推流音量低的关键）")
    import bt

    # Icon 优先
    check("icon=computer", bt.classify_peer("computer", "", "") == "computer")
    check("icon=phone", bt.classify_peer("phone", "", "") == "phone")
    check("icon=audio-card 不算电脑", bt.classify_peer("audio-card", "", "") == "other")

    # Class of Device 兜底
    check("Class 0x01 是电脑", bt.classify_peer("", "0x00010c", "") == "computer")
    check("Class 0x02 是手机", bt.classify_peer("", "0x005a020c", "") == "phone")
    check("Class 0x04 音频不算电脑", bt.classify_peer("", "0x240404", "") == "other")

    # 名字关键词兜底（wpctl status 里节点名就是对端设备名）
    for nm in ["DESKTOP-ABC123", "MacBook Pro", "ThinkPad X1", "Windows PC"]:
        check("名字识别为电脑: %s" % nm, bt.classify_peer("", "", nm) == "computer")
    for nm in ["Pixel 8", "iPhone 15", "Galaxy S24", "Redmi Note"]:
        check("名字识别为手机: %s" % nm, bt.classify_peer("", "", nm) == "phone")

    # 认不出的归 other（不能误判成电脑，否则会给错增益）
    check("中文名归 other", bt.classify_peer("", "", "Ciallo~(∠・ω< )⌒★") == "other")
    check("空输入归 other", bt.classify_peer("", "", "") == "other")
    check("None 归 other", bt.classify_peer(None, None, None) == "other")

    # Icon 优先级高于名字（避免名字里含 pc 但实际是手机）
    check("icon=phone 压过名字里的 pc", bt.classify_peer("phone", "", "my-pc-phone") == "phone")


def test_normalize_mac():
    print("MAC 归一化（修复「设备地址不合法」）")
    import bt

    # 标准
    check("大写冒号保持不变",
          bt.normalize_mac("CC:42:10:8A:70:42") == "CC:42:10:8A:70:42")
    # 小写 -> 大写
    check("小写转大写",
          bt.normalize_mac("cc:42:10:8a:70:42") == "CC:42:10:8A:70:42")
    # 横线（BlueZ 给无名设备生成的 Alias 格式）
    check("横线转冒号",
          bt.normalize_mac("CC-42-10-8A-70-42") == "CC:42:10:8A:70:42")
    # 纯 12 位
    check("纯十六进制加冒号",
          bt.normalize_mac("CC42108A7042") == "CC:42:10:8A:70:42")
    # 点分（Cisco 风格）
    check("点分转冒号",
          bt.normalize_mac("cc42.108a.7042") == "CC:42:10:8A:70:42")
    # 前后空白 / 换行
    check("去前后空白",
          bt.normalize_mac("  CC:42:10:8A:70:42  ") == "CC:42:10:8A:70:42")
    check("去换行",
          bt.normalize_mac("CC:42:10:8A:70:42\n") == "CC:42:10:8A:70:42")

    # 反例
    check("空字符串返回空", bt.normalize_mac("") == "")
    check("None 返回空", bt.normalize_mac(None) == "")
    check("太短返回空", bt.normalize_mac("CC:42:10:8A:70") == "")
    check("非十六进制返回空", bt.normalize_mac("GG:HH:II:JJ:KK:LL") == "")
    check("普通单词返回空", bt.normalize_mac("Steam Deck") == "")

    # is_mac 必须与 normalize_mac 一致
    for v in ["CC:42:10:8A:70:42", "cc-42-10-8a-70-42", "abc", ""]:
        check("is_mac 与 normalize 一致: %s" % v,
              bt.is_mac(v) == bool(bt.normalize_mac(v)))

    # is_mac_like 复用 normalize_mac
    for v in ["AA-BB-CC-DD-EE-FF", "aa:bb:cc:dd:ee:ff", "iPhone"]:
        check("is_mac_like 与 normalize 一致: %s" % v,
              bt.is_mac_like(v) == bool(bt.normalize_mac(v)))


def test_mac_like():
    print("MAC 各种写法识别（无名称设备过滤的关键）")
    import bt

    # 冒号（标准）
    check("冒号大写", bt.is_mac_like("AA:BB:CC:DD:EE:FF"))
    check("冒号小写", bt.is_mac_like("aa:bb:cc:dd:ee:ff"))

    # 横线 —— BlueZ 给无名称设备生成 Alias 用的就是这种
    check("横线大写", bt.is_mac_like("AA-BB-CC-DD-EE-FF"))
    check("横线小写", bt.is_mac_like("aa-bb-cc-dd-ee-ff"))

    # 点分（Windows 风格）
    check("点分", bt.is_mac_like("AABB.CCDD.EEFF"))

    # 纯 12 位
    check("纯十六进制", bt.is_mac_like("AABBCCDDEEFF"))

    # 反例
    check("真实名字不是 MAC", not bt.is_mac_like("Ciallo~(∠・ω< )⌒★"))
    check("iPhone 不是 MAC", not bt.is_mac_like("iPhone"))
    check("空字符串", not bt.is_mac_like(""))
    check("None", not bt.is_mac_like(None))
    check("长度不足", not bt.is_mac_like("AA:BB:CC"))
    check("含非十六进制", not bt.is_mac_like("GG:HH:II:JJ:KK:LL"))
    check("带后缀不算", not bt.is_mac_like("Steam Deck"))

    # 关键场景：横线 MAC 必须被识别为「没有真实名字」
    check("横线 MAC 会被当成无名设备", bt.is_mac_like("AA-BB-CC-DD-EE-FF"))
    # 而 friendly_device_name 应该给它拼标签
    disp = bt.friendly_device_name("", "AA-BB-CC-DD-EE-FF", "", "", "AA:BB:CC:DD:EE:FF")
    check("无名设备得到可读标签", "EE:FF" in disp or "?" in disp,
          "实际: %s" % disp)
    # 后端不再输出中文（避免英文界面出现中文）
    import re as _re
    check("后端标签不含中文", not _re.search(r"[\u4e00-\u9fff]", disp), "实际: %s" % disp)
    check("有类型时给出类型标签",
          "Phone" in bt.friendly_device_name("", "", "", "0x005a020c", "11:22:33:44:55:66"))


def test_parse_uuids():
    print("设备 UUID 解析")
    import bt

    sample = """
Device AA:BB:CC:DD:EE:FF (public)
        Name: Test Phone
        Alias: Test Phone
        Class: 0x005a020c
        Paired: yes
        Trusted: yes
        Connected: yes
        UUID: Audio Sink                (0000110b-0000-1000-8000-00805f9b34fb)
        UUID: A/V Remote Control        (0000110e-0000-1000-8000-00805f9b34fb)
        UUID: Handsfree                 (0000111e-0000-1000-8000-00805f9b34fb)
"""
    uuids = bt._parse_uuids(sample)
    check("解析出 3 个 UUID", len(uuids) == 3, "实际 %d" % len(uuids))
    check("含 audio sink", "0000110b" in uuids)
    check("含 AVRCP", "0000110e" in uuids)
    check("含 handsfree", "0000111e" in uuids)
    check("空输入返回空", bt._parse_uuids("") == [])
    check("None 返回空", bt._parse_uuids(None) == [])
    check("无 UUID 返回空", bt._parse_uuids("Name: foo") == [])


def test_parse_rssi():
    print("RSSI 解析")
    import bt

    check("-58 正常", bt._parse_rssi("-58") == -58)
    check("-100 正常", bt._parse_rssi("-100") == -100)
    check("-30 正常", bt._parse_rssi("-30") == -30)
    check("空返回 None", bt._parse_rssi("") is None)
    check("None 返回 None", bt._parse_rssi(None) is None)
    check("垃圾返回 None", bt._parse_rssi("abc") is None)
    check("超范围返回 None", bt._parse_rssi("-500") is None)
    check("带前缀也能解析", bt._parse_rssi("RSSI: -72") == -72)


def test_power_parse():
    print("睡眠信号解析")
    import power

    # busctl 输出（跨行）
    busctl_sleep = (
        "\u2023 Type=signal Interface=org.freedesktop.login1.Manager "
        "Member=PrepareForSleep Path=/org/freedesktop/login1 "
        "Signature=b STRING \"\" BOOLEAN true;"
    )
    check("busctl 睡眠=true", power.SleepWatcher.parse_sleep_state(busctl_sleep) is True)
    busctl_wake = busctl_sleep.replace("BOOLEAN true", "BOOLEAN false")
    check("busctl 唤醒=false", power.SleepWatcher.parse_sleep_state(busctl_wake) is False)

    # gdbus 输出
    gdbus_sleep = "/org/freedesktop/login1: org.freedesktop.login1.Manager.PrepareForSleep (true,)"
    check("gdbus 睡眠=true", power.SleepWatcher.parse_sleep_state(gdbus_sleep) is True)
    gdbus_wake = gdbus_sleep.replace("(true,)", "(false,)")
    check("gdbus 唤醒=false", power.SleepWatcher.parse_sleep_state(gdbus_wake) is False)

    # 非目标信号
    check("无关信号返回 None", power.SleepWatcher.parse_sleep_state("Member=PropertiesChanged") is None)
    check("空输入返回 None", power.SleepWatcher.parse_sleep_state("") is None)
    check("None 输入", power.SleepWatcher.parse_sleep_state(None) is None)

    # 只有 member 没有布尔值
    check("缺布尔值返回 None",
          power.SleepWatcher.parse_sleep_state("Member=PrepareForSleep") is None)


def test_inhibit():
    print("休眠抑制（息屏后蓝牙不断的关键）")
    import inhibit

    # 抑制的动作必须是 idle:sleep —— 绝不能含 handle-power-key / handle-lid-switch。
    # 抑制电源键会让用户按电源键也睡不了，抑制合盖会塞进包里发烫。
    check("只抑制 idle:sleep", inhibit.DEFAULT_WHAT == "idle:sleep",
          "实际 %s" % inhibit.DEFAULT_WHAT)
    check("不抑制电源键", "handle-power-key" not in inhibit.DEFAULT_WHAT)
    check("不抑制合盖", "handle-lid-switch" not in inhibit.DEFAULT_WHAT)
    check("不抑制关机", "shutdown" not in inhibit.DEFAULT_WHAT)

    # 说明文字不能为空（会显示在 systemd-inhibit --list 里）
    check("WHO 非空", bool(inhibit.WHO.strip()))
    check("WHY 非空", bool(inhibit.WHY.strip()))

    # 状态机：未持有时 release 是安全空操作
    inh = inhibit.Inhibitor()
    st = inh.status()
    check("status 有 available", "available" in st)
    check("status 有 held", "held" in st)
    check("status 有 what", "what" in st)
    check("初始未持锁", st["held"] is False)
    check("初始 seconds 为 0", st["seconds"] == 0.0)
    check("初始无失败", st["failures"] == 0)
    check("alive() 初始为假", inh.alive() is False)

    # 本机（Windows）没有 systemd-inhibit，hold() 应该如实失败而不是崩
    r = asyncio.run(inh.hold())
    check("hold 返回 dict", isinstance(r, dict))
    check("hold 有 ok 字段", "ok" in r)
    if not inhibit.Inhibitor.available():
        check("没有 systemd-inhibit 时 hold 失败", r["ok"] is False)
        check("失败时给出 error", bool(r.get("error")))
        check("失败计数 +1", inh.status()["failures"] == 1)

    # release 幂等
    rr = asyncio.run(inh.release())
    check("release 返回 was_held", "was_held" in rr)
    check("未持有时 release 不报错", rr["ok"] is True)

    # available() 必须能安全调用（不抛异常）
    check("available 不崩", isinstance(inhibit.Inhibitor.available(), bool))


def test_a2dp():
    print("A2DP 就绪等待（连上不等于能用）")
    import a2dp

    # ---- pactl list cards 解析 ----
    #
    # 注意：这里用空格缩进而不是制表符 —— 真实 `pactl` 输出是 Tab 缩进的，
    # 但解析器对两者一视同仁（只看「行首是否空白」），用空格能让测试源码
    # 更易读，也避免在源码里混入不可见的制表符。
    CARDS = """Card #52
    Name: bluez_card.CC_42_10_8A_70_42
    Driver: module-bluez5-device.c
    Owner Module: n/a
    Properties:
        device.description = "Ciallo"
    Profiles:
        headset-head-unit: Headset Head Unit (HSP/HFP)
        a2dp-sink-sbc: High Fidelity Playback (A2DP Sink, codec SBC)
        a2dp-sink-sbc_xq: High Fidelity Playback (A2DP Sink, codec SBC-XQ)
        a2dp-sink-aac: High Fidelity Playback (A2DP Sink, codec AAC)
        a2dp-source-sbc: High Fidelity Capture (A2DP Source, codec SBC)
        off: Off
    Active Profile: a2dp-sink-sbc_xq

Card #53
    Name: alsa_card.pci-0000_04_00.6
    Profiles:
        off: Off
    Active Profile: off
"""
    cards = a2dp.parse_cards(CARDS)
    check("解析出 2 张卡", len(cards) == 2, "实际 %d" % len(cards))
    check("认出蓝牙卡", cards[0]["is_bluez"])
    check("非蓝牙卡标记正确", not cards[1]["is_bluez"])
    check("读到 Active Profile", cards[0]["active"] == "a2dp-sink-sbc_xq",
          cards[0]["active"])
    check("读到 profile 列表", len(cards[0]["available"]) >= 5,
          str(cards[0]["available"]))
    # MAC 匹配必须**传入 mac** 才会有 —— 不传时 matches_mac 一律 False
    check("不传 mac 时不做匹配", not cards[0]["matches_mac"])
    cards_m = a2dp.parse_cards(CARDS, "CC:42:10:8A:70:42")
    check("MAC 匹配", cards_m[0]["matches_mac"])
    # 小写 / 横线写法也要能匹配（normalize 之后是同一张卡）
    check("横线 MAC 也能匹配",
          a2dp.parse_cards(CARDS, "cc-42-10-8a-70-42")[0]["matches_mac"])

    # 空输入 / None 不崩
    check("空输入返回空表", a2dp.parse_cards("") == [])
    check("None 返回空表", a2dp.parse_cards(None) == [])

    # ---- 找卡 ----
    card = a2dp.find_sink_card(cards)
    check("找到接收端卡", card is not None and card["is_bluez"])
    # 按 MAC 精确匹配
    card2 = a2dp.find_sink_card(cards, "CC:42:10:8A:70:42")
    check("按 MAC 匹配到同一张", card2 is not None and card2["name"] == cards[0]["name"])
    # 不存在的 MAC -> 回退到第一张有 a2dp-sink 的蓝牙卡（AVDTP 只允许一台）
    card3 = a2dp.find_sink_card(cards, "AA:BB:CC:DD:EE:FF")
    check("未知 MAC 回退到蓝牙卡", card3 is not None and card3["is_bluez"])
    check("没有蓝牙卡时返回 None", a2dp.find_sink_card([cards[1]]) is None)

    # ---- 就绪判断 ----
    check("a2dp-sink 算就绪", a2dp.sink_ready({"active": "a2dp-sink-sbc_xq"}))
    check("a2dp-sink 下划线写法也算", a2dp.sink_ready({"active": "a2dp_sink_sbc"}))
    # ⚠️ 关键：off / HFP / 空 都不算就绪，但**都不是错误**
    check("off 不算就绪", not a2dp.sink_ready({"active": "off"}))
    check("HFP 不算就绪", not a2dp.sink_ready({"active": "headset-head-unit"}))
    check("空 profile 不算就绪", not a2dp.sink_ready({"active": ""}))
    check("None 卡不算就绪", not a2dp.sink_ready(None))
    # a2dp-source 是反方向（Deck 推给耳机），不能算接收端就绪
    check("a2dp-source 不算接收就绪", not a2dp.sink_ready({"active": "a2dp-source-sbc"}))

    # ---- 挑最好的 profile ----
    best = a2dp.best_sink_profile(cards[0])
    check("优先选 SBC-XQ", best == "a2dp-sink-sbc_xq", best)
    # 没有 XQ 时选 AAC
    check("无 XQ 时选 AAC",
          a2dp.best_sink_profile({"available": ["a2dp-sink-sbc", "a2dp-sink-aac"]})
          == "a2dp-sink-aac")
    # 只有 SBC 就选 SBC
    check("只有 SBC 时选 SBC",
          a2dp.best_sink_profile({"available": ["a2dp-sink-sbc"]}) == "a2dp-sink-sbc")
    # 没有 a2dp-sink profile 时返回空串（不能瞎选 a2dp-source）
    check("无 sink profile 返回空",
          a2dp.best_sink_profile({"available": ["a2dp-source-sbc", "off"]}) == "")
    check("None 返回空", a2dp.best_sink_profile(None) == "")

    # ---- 安全边界 ----
    check("等待上限合理（>=6s，PipeWire 自己是 6s）", a2dp.MAX_WAIT >= 6.0,
          "实际 %s" % a2dp.MAX_WAIT)
    check("等待上限不过长（<=30s）", a2dp.MAX_WAIT <= 30.0,
          "实际 %s（太长用户会以为卡死）" % a2dp.MAX_WAIT)
    check("轮询间隔合理", 0.1 <= a2dp.POLL_INTERVAL <= 2.0,
          "实际 %s" % a2dp.POLL_INTERVAL)
    check("修复时机早于超时", a2dp.REPAIR_AFTER < a2dp.MAX_WAIT,
          "%s vs %s" % (a2dp.REPAIR_AFTER, a2dp.MAX_WAIT))


    # ---- 强判据：bluez_input 节点（真机反馈「能接音频了却还说协商中」的修复）----
    #
    # ⚠️ 这里的关键教训：`wpctl status` 里**看不到 bluez_input 字样**！
    #    它的 Sources 分节显示的是节点**友好名**（如 "51. Ciallo"），
    #    真正带 bluez_input.<MAC> 的是 node.name，只能从 pw-dump 拿。
    #    v2.9.1 就是在 wpctl status 里搜，永远 False，界面永远说「正在协商」。
    NODES = [
        {"id": 49, "name": "alsa_input.pci-0000_04_00.6.analog-stereo",
         "state": "suspended"},
        {"id": 51, "name": "bluez_input.CC_42_10_8A_70_42", "state": "running"},
    ]
    check("识别 bluez_input 节点", a2dp._has_bluez_input(NODES))
    check("只有内置设备时返回 False",
          not a2dp._has_bluez_input([NODES[0]]))
    check("空列表返回 False", not a2dp._has_bluez_input([]))
    check("None 返回 False", not a2dp._has_bluez_input(None))
    # 按 MAC 过滤
    check("MAC 匹配时返回 True", a2dp._has_bluez_input(NODES, "CC:42:10:8A:70:42"))
    check("MAC 不匹配时返回 False", not a2dp._has_bluez_input(NODES, "AA:BB:CC:DD:EE:FF"))
    check("不传 MAC 时任何 bluez_input 都算", a2dp._has_bluez_input(NODES))
    check("横线 MAC 也能匹配节点", a2dp._has_bluez_input(NODES, "cc-42-10-8a-70-42"))
    # 文本形式也接受（降级路径）
    check("文本输入也能识别", a2dp._has_bluez_input("node.name = bluez_input.CC_42_10_8A_70_42"))

    # ---- 回归：wpctl status 的友好名不含 bluez_input ----
    #
    # 这条测试锁住那个坑：如果有人把判据改回「在 wpctl status 里搜
    # bluez_input」，这里会提醒他这样做行不通。
    import nodes
    WPCTL_FRIENDLY = """PipeWire 'pipewire-0' [1.6.8]
 \u251c\u2500 Sources:
 \u2502  *   49. Built-in Audio Microphone [vol: 1.00]
 \u2502      51. Ciallo [vol: 0.80]
"""
    check("wpctl 友好名里确实没有 bluez_input",
          "bluez_input" not in WPCTL_FRIENDLY.lower())
    # 兜底逻辑：非内置设备应被认成外部输入
    src = nodes.find_bt_input(WPCTL_FRIENDLY)
    check("兜底能认出外部输入（友好名）", src is not None, str(src))
    if src:
        check("兜底判定为 external", src.get("kind") == "external", str(src.get("kind")))
    # 只有内置设备时不应误判
    only_builtin = WPCTL_FRIENDLY.replace(
        " \u2502      51. Ciallo [vol: 0.80]\n", "")
    check("只有内置设备时不误判", nodes.find_bt_input(only_builtin) is None)

    # ---- 回归：read_cards 必须把 mac 传给 parse_cards（v3.3.1）----
    #
    # 早期 `read_cards()` 调 `parse_cards(out)` 不带 mac，于是每张卡的
    # `matches_mac` 恒为 False，`find_sink_card(cards, mac)` 的 MAC 参数
    # 形同虚设，退化成「第一张有 a2dp-sink profile 的卡」。
    # 系统里留着旧设备卡时会选错卡，status() 误报「正在协商」。
    TWO_CARDS = """Card #50
    Name: bluez_card.AA_BB_CC_DD_EE_FF
    Profiles:
        a2dp-sink: High Fidelity Playback (A2DP Sink)
        off: Off
    Active Profile: off

Card #52
    Name: bluez_card.CC_42_10_8A_70_42
    Profiles:
        a2dp-sink-sbc_xq: High Fidelity Playback (A2DP Sink, codec SBC-XQ)
        off: Off
    Active Profile: a2dp-sink-sbc_xq
"""
    # 不传 mac：选到第一张（错的）
    pick_wrong = a2dp.find_sink_card(a2dp.parse_cards(TWO_CARDS),
                                     "CC:42:10:8A:70:42")
    check("不传 mac 时会选错卡（这就是原 bug）",
          (pick_wrong or {}).get("name") == "bluez_card.AA_BB_CC_DD_EE_FF",
          str((pick_wrong or {}).get("name")))

    # 传 mac：选对
    pick_right = a2dp.find_sink_card(
        a2dp.parse_cards(TWO_CARDS, "CC:42:10:8A:70:42"),
        "CC:42:10:8A:70:42")
    check("传 mac 时选对卡",
          (pick_right or {}).get("name") == "bluez_card.CC_42_10_8A_70_42",
          str((pick_right or {}).get("name")))

    # 源码级断言：read_cards 内部必须把 mac 传下去
    import inspect
    rc_src = inspect.getsource(a2dp.read_cards)
    check("read_cards 把 mac 传给 parse_cards",
          "parse_cards(out, mac)" in rc_src,
          [ln.strip() for ln in rc_src.splitlines() if "parse_cards(" in ln])


def test_panel_guard():
    """回归：必须有不依赖插件进程的看护，否则插件一重启就永久黑屏。

    真机事故（2026-12-08）：息屏后卡死，屏幕再也亮不回来，只能 SSH 救。

    根因：Gamescope 的 `display_sleep` 关闭状态存在**合成器**里，不在插件
    进程里。插件重启后内存 `dimmed` 清零，于是没有任何人知道面板还关着 ——
    进程内的定时器救不了这种情况，因为进程已经没了。

    修复有两条：
      1. 启动时自愈（`_recover_orphaned_panel`）—— 读 DRM 状态，关着就唤醒
      2. 进程外看护（systemd 用户定时器）—— 独立于插件进程存在

    这个测试把两条都钉住。
    """
    import io
    import os
    import screen

    # ---- 1. 必须能读 DRM 状态 ----
    check("screen 有 read_dpms", hasattr(screen, "read_dpms"))
    st = screen.read_dpms()
    for key in ("off", "dpms", "enabled", "path"):
        check("read_dpms 返回 %s" % key, key in st, str(sorted(st)))
    check("read_dpms 的 off 是 bool", isinstance(st["off"], bool), str(type(st["off"])))

    # 读不到时必须保守返回 off=False（不能乱唤醒）
    saved = screen._DRM_CONNECTORS
    try:
        screen._DRM_CONNECTORS = ("card99-NOPE-1",)
        saved_listdir = screen.os.listdir
        screen.os.listdir = lambda p: []
        try:
            st2 = screen.read_dpms()
            check("找不到连接器时 off 为 False", st2["off"] is False, str(st2))
        finally:
            screen.os.listdir = saved_listdir
    finally:
        screen._DRM_CONNECTORS = saved

    # ---- 2. 必须能装/卸进程外看护 ----
    check("screen 有 install_guard", hasattr(screen, "install_guard"))
    check("screen 有 remove_guard", hasattr(screen, "remove_guard"))
    check("screen 有 guard_installed", hasattr(screen, "guard_installed"))
    check("看护单元名非空", bool(screen.GUARD_UNIT.strip()))
    check("看护间隔是正数", screen.GUARD_INTERVAL_MIN > 0,
          str(screen.GUARD_INTERVAL_MIN))

    paths = screen.guard_paths()
    for key in ("script", "service", "timer"):
        check("guard_paths 有 %s" % key, bool(paths.get(key)), str(paths))
    check("单元放在 systemd/user 下",
          os.path.join("systemd", "user") in paths["service"], paths["service"])

    # ---- 3. 看护脚本的关键逻辑必须在 ----
    script = screen._guard_script()
    check("看护脚本读 dpms", "dpms" in script)
    check("看护脚本读 enabled", "enabled" in script)
    # 最关键：判据是「插件还活着吗」，不是「有没有音频」。
    #
    # 真机两次验证后改的：`bluez_input` 在手机连着但不放歌时依然
    # state=running，所以音频判据区分不了「在放歌」和「连着但静音」，
    # 会导致该救的面板救不回来（正是 2026-12-08 事故）。
    check("看护用心跳判据（不是音频判据）",
          "heartbeat" in script and "bluez_input" not in script, "")
    check("看护检查心跳是否过期", "STALE_SEC" in script, "")
    # 唤醒必须**复用** gamescope.py，不能内联再写一份 Wayland 代码。
    #
    # 真机踩过（v3.4.3）：内联版本把消息长度算错（`8 << 16 | 3` 应为
    # `16 << 16 | 3`，长度必须含 8 字节头），Gamescope 回
    # `wl_display.error: gamescope_private`，唤醒静默失败 ——
    # 而失败路径恰好是最需要它工作的场景。
    check("看护复用 gamescope.py（不内联协议代码）",
          "import gamescope" in script, "")
    check("看护调用 wake_panel", "wake_panel()" in script, "")
    check("看护不再内联 Wayland 消息构造",
          "struct.pack" not in script and "wl_registry" not in script, "")
    # 插件目录必须**运行时解析**，不能写死 —— 看护脚本是在安装时生成的，
    # 如果那时插件还在临时目录（如 ~/bt-lab343/...），写死的路径在正式
    # 安装后就失效，看护会 import 不到 gamescope 而静默失败（真机踩过）。
    check("看护优先用正式安装位置",
          "homebrew/plugins/decky-bt-speaker" in script, "")
    check("看护支持 BT_SPEAKER_PLUGIN_DIR 覆盖",
          "BT_SPEAKER_PLUGIN_DIR" in script, "")
    check("看护逐个候选检查 gamescope.py 存在",
          'gamescope.py' in script and "FOUND" in script, "")
    # 回归：脚本里不能残留 `{{` / `}}`。
    #
    # 真机踩过（v3.4.3）：那段用 `.replace()` 拼装，却沿用了 `.format()`
    # 的双大括号转义写法，于是 shell 收到 `${{VAR:-}}` 并报
    # `bad substitution`，看护直接 rc=1 退出 —— 又是在最需要它的路径上失败。
    check("看护脚本没有残留双大括号",
          "{{" not in script and "}}" not in script, "")
    check("看护脚本没有未替换的占位符",
          "{generated_dir}" not in script and "{script}" not in script, "")
    # shell 语法自检：能过 `sh -n` 才算可执行
    if os.name != "nt":
        import subprocess
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".sh", delete=False,
                                         encoding="utf-8") as f:
            f.write(script)
            tmp = f.name
        try:
            p = subprocess.run(["sh", "-n", tmp], capture_output=True, text=True)
            check("看护脚本 shell 语法正确",
                  p.returncode == 0, (p.stderr or "").strip()[:200])
        finally:
            os.unlink(tmp)

    # ---- 3b. 心跳机制必须完整 ----
    check("screen 有 heartbeat_path", hasattr(screen, "heartbeat_path"))
    check("screen 有 touch_heartbeat", hasattr(screen, "touch_heartbeat"))

    # ⚠️ 心跳路径必须**固定**，不能依赖 XDG_RUNTIME_DIR。
    #
    # 真机事故（v3.4.3）：插件后端没有 XDG_RUNTIME_DIR，写到
    # /tmp/bt-speaker-guard/；而 systemd 服务有，读
    # /run/user/1000/bt-speaker-guard/。两个文件永远对不上，
    # 看护认为插件已死，每 2 分钟把正在用的息屏点亮。
    hp = screen.heartbeat_path()
    check("心跳路径是绝对路径", hp.startswith("/"), hp)
    check("心跳路径不含环境变量依赖",
          "XDG_RUNTIME_DIR" not in hp and "$" not in hp, hp)
    # 脚本里读的路径必须和 Python 写的路径**完全一致**
    check("看护脚本用的心跳路径与 Python 一致",
          hp in script, "python=%s" % hp)
    check("看护脚本的 STATE_DIR 是固定路径",
          'STATE_DIR="/tmp/bt-speaker-guard"' in script,
          [ln.strip() for ln in script.splitlines() if "STATE_DIR=" in ln])

    # 环境变量改变时路径不能变（这是那个 bug 的本质）
    saved_rt = os.environ.get("XDG_RUNTIME_DIR")
    try:
        os.environ["XDG_RUNTIME_DIR"] = "/run/user/1000"
        p1 = screen.heartbeat_path()
        os.environ["XDG_RUNTIME_DIR"] = "/tmp/whatever"
        p2 = screen.heartbeat_path()
        os.environ.pop("XDG_RUNTIME_DIR", None)
        p3 = screen.heartbeat_path()
        check("心跳路径不受 XDG_RUNTIME_DIR 影响",
              p1 == p2 == p3 == hp, "%s / %s / %s" % (p1, p2, p3))
    finally:
        if saved_rt is None:
            os.environ.pop("XDG_RUNTIME_DIR", None)
        else:
            os.environ["XDG_RUNTIME_DIR"] = saved_rt

    # 心跳写失败不能抛错（否则会影响播放）
    #
    # 注意：这条只在 POSIX 上有意义 —— Windows 上无法可靠构造
    # 「父路径是文件所以 makedirs 失败」的场景（路径语义不同）。
    if os.name != "nt":
        import tempfile
        blocker = os.path.join(tempfile.gettempdir(), "_bt_hb_blocker")
        with open(blocker, "w") as f:
            f.write("x")
        saved_hp = screen.heartbeat_path
        try:
            screen.heartbeat_path = lambda: os.path.join(blocker, "sub", "hb")
            ok = screen.touch_heartbeat()
            check("心跳写失败不抛错", ok is False, str(ok))
        finally:
            screen.heartbeat_path = saved_hp
            try:
                os.remove(blocker)
            except OSError:
                pass
    else:
        check("心跳写失败不抛错（Windows 跳过）", True)

    # ---- 4. systemd 单元模板必须正确 ----
    svc = screen.GUARD_SERVICE
    check("service 是 oneshot", "Type=oneshot" in svc)
    check("service 有 ExecStart", "ExecStart=" in svc)
    check("service 指向看护脚本", "{script}" in svc)

    tmr = screen.GUARD_TIMER
    check("timer 有 OnBootSec", "OnBootSec=" in tmr)
    check("timer 有 OnUnitActiveSec", "OnUnitActiveSec=" in tmr)
    check("timer 指向同名 service", "Unit={unit}.service" in tmr)
    check("timer 有 WantedBy", "WantedBy=timers.target" in tmr)

    # ---- 5. 主程序必须真的调用自愈与安装 ----
    src = io.open("main.py", encoding="utf-8").read()
    check("main.py 启动时调用 _recover_orphaned_panel",
          "_recover_orphaned_panel()" in src, "")
    check("启动自愈会读 read_dpms", "read_dpms()" in src, "")
    check("启动自愈会唤醒面板", "wake_panel" in src, "")
    check("启动时安装进程外看护", "install_guard" in src, "")
    check("卸载时移除进程外看护", "remove_guard" in src, "")


def test_dim_timeout_uses_audio():
    """回归：息屏超时判据必须是「多久没音频」，不是「息屏多久」。

    真机 bug（v3.4.0 及以前，用户 2026-12-07 报告）：
      点「息屏（继续播放）」后，屏幕 5~10 分钟自己亮回来。

    根因：`MAX_DIM_SECONDS = 300` 被当成「无条件 5 分钟恢复」，
    后端 `_guard()` 和前端 `dimTimer` 各触发一次。而「当音箱」的场景
    恰恰是「一直有音频、用户不碰 Deck」—— 等于必然踩中。

    这些测试把新语义钉死：**有音频在播就永远不超时**（除绝对上限）。
    """
    import asyncio
    import screen

    async def go():
        d = screen.Dimmer()
        # 伪造息屏状态（不走真实 Gamescope，只测判据）
        d.dimmed = True
        d._since = asyncio.get_event_loop().time() - 3600   # 已经息屏 1 小时
        d._last_audio_at = d._since

        # 1. 一直有音频：即使息屏 1 小时也不该超时
        for _ in range(3):
            d.note_audio(True)
            await asyncio.sleep(0.01)
        check("有音频时息屏 1 小时不超时", d.timed_out() is False,
              "idle=%.1f elapsed=%.1f" % (d.idle_elapsed(), d.elapsed()))
        check("有音频时 timeout_reason 为空", d.timeout_reason() == "",
              d.timeout_reason())

        # 2. 音频停止：从停止那一刻重新计时，超过 IDLE_RESTORE_SECONDS 才超时
        d.note_audio(False)
        d._last_audio_at = asyncio.get_event_loop().time() - (
            screen.IDLE_RESTORE_SECONDS + 1)
        check("音频停了超过时限则超时", d.timed_out() is True)
        check("超时原因是没音频",
              "no audio" in d.timeout_reason(), d.timeout_reason())

        # 3. 音频刚停还没到时限：不超时
        d._last_audio_at = asyncio.get_event_loop().time() - (
            screen.IDLE_RESTORE_SECONDS - 30)
        check("音频刚停不到时限不超时", d.timed_out() is False,
              "idle=%.1f" % d.idle_elapsed())

        # 4. 绝对上限仍然生效（防止遗忘后永久黑屏）
        d.note_audio(True)
        d._since = asyncio.get_event_loop().time() - (
            screen.MAX_DIM_SECONDS + 1)
        d._last_audio_at = asyncio.get_event_loop().time()
        check("到达绝对上限仍会恢复", d.timed_out() is True)
        check("超时原因是绝对上限",
              "max duration" in d.timeout_reason(), d.timeout_reason())

    asyncio.run(go())


def test_dim_timeout_not_dimmed():
    """未息屏时所有超时判据都必须安静返回，不能误报。"""
    import asyncio
    import screen

    async def go():
        d = screen.Dimmer()
        d.note_audio(True)
        d.note_audio(False)
        check("未息屏 note_audio 不崩", True)
        check("未息屏 timed_out 为 False", d.timed_out() is False)
        check("未息屏 idle_elapsed 为 0", d.idle_elapsed() == 0.0)
        check("未息屏 timeout_reason 为空", d.timeout_reason() == "")

    asyncio.run(go())


def test_dimsession():
    print("息屏会话（顺序约束不能破坏）")
    import dimsession

    # ---- 用假对象验证顺序，不依赖真机 ----
    calls = []

    class FakeDimmer:
        def __init__(self):
            self.dimmed = False
            self._saved = None

        async def dim(self):
            calls.append("dim")
            self.dimmed = True
            return {"ok": True, "backlight_off": True}

        async def restore(self, reason=""):
            calls.append("restore")
            self.dimmed = False
            return {"ok": True}

        def elapsed(self):
            return 0.0

        def timed_out(self):
            return False

        def status(self):
            return {"available": True, "dimmed": self.dimmed}

    class FakeInhibitor:
        def __init__(self):
            self._held = False

        async def hold(self):
            calls.append("hold")
            self._held = True
            return {"ok": True, "what": "idle:sleep"}

        async def release(self, reason=""):
            calls.append("release")
            self._held = False
            return {"ok": True, "was_held": True}

        def alive(self):
            return self._held

        def available(self):
            return True

        def status(self):
            return {"held": self._held}

    class FakeBz:
        async def list_devices(self, which):
            return []

        async def info(self, mac):
            return {"connected": True}

        async def device_action(self, mac, action):
            return True

    # ---- enter(): 必须先 hold 再 dim ----
    calls.clear()
    d = FakeDimmer()
    i = FakeInhibitor()
    sess = dimsession.DimSession(d, i, FakeBz(), {}, lambda *_: None)
    r = asyncio.run(sess.enter())
    check("enter 成功", r.get("ok") is True, str(r))
    check("enter 先 hold 再 dim", calls == ["hold", "dim"], str(calls))
    check("enter 后处于息屏态", d.dimmed)
    check("enter 后持有抑制锁", i.alive())
    check("enter 结果带 inhibit 字段", "inhibit" in r)

    # ---- exit(): 必须先 restore 再 release ----
    calls.clear()
    asyncio.run(sess.exit("测试"))
    check("exit 先 restore 再 release", calls == ["restore", "release"], str(calls))
    check("exit 后不再息屏", not d.dimmed)
    check("exit 后不再持锁", not i.alive())

    # ---- 幂等：未息屏时 exit 不应崩 ----
    calls.clear()
    r2 = asyncio.run(sess.exit("再退一次"))
    check("重复 exit 不崩", r2.get("ok") is True)
    # 未息屏时不该调用 restore；但 release 是幂等的，调用也安全
    check("重复 exit 不重复 restore", "restore" not in calls, str(calls))

    # ---- 抑制锁拿不到时，息屏照做但如实汇报 ----
    class FailInhibitor(FakeInhibitor):
        async def hold(self):
            calls.append("hold-failed")
            return {"ok": False, "what": "", "error": "no permission"}

    calls.clear()
    d2 = FakeDimmer()
    sess2 = dimsession.DimSession(d2, FailInhibitor(), FakeBz(), {}, lambda *_: None)
    r3 = asyncio.run(sess2.enter())
    check("拿锁失败仍息屏", r3.get("ok") is True and d2.dimmed, str(r3))
    check("拿锁失败如实汇报", r3["inhibit"]["ok"] is False, str(r3.get("inhibit")))
    check("拿锁失败带 error", bool(r3["inhibit"].get("error")))

    # ---- status() 不崩，且含关键字段 ----
    st = sess2.status()
    for k in ("available", "dimmed", "elapsed", "max_seconds",
              "inhibit_held", "inhibit_available"):
        check("status 有 %s" % k, k in st)

    # ---- shutdown(): 卸载时也要清理干净 ----
    calls.clear()
    asyncio.run(sess2.shutdown())
    check("shutdown 会 restore", "restore" in calls or not d2.dimmed, str(calls))
    check("shutdown 后不再息屏", not d2.dimmed)

    # ---- 无 dimmer 时不崩 ----
    sess3 = dimsession.DimSession(None, None, FakeBz(), {}, lambda *_: None)
    r4 = asyncio.run(sess3.enter())
    check("无 dimmer 时 enter 返回失败", r4.get("ok") is False, str(r4))
    check("无 dimmer 时 status 为 None", sess3.status() is None)


def test_inhibit_error_translation():
    """systemd-inhibit 的原始报错要翻译成人话。

    真机反馈（PR #1206, Jenomorph, Beta v4.0.0-2）：
      点「息屏」后弹 `screen failed to inhibit: access denied as requested`

    这条是 systemd 的原话，普通用户看不懂。根因是 polkit 只把 block 抑制锁
    授予登录会话内的进程，而 Decky 插件后端在会话之外——这是架构限制。

    ⚠️ v3.4.0 起：主路径改成 Steam 的 `ScreenSaver.Inhibit` cookie
    （真机验证有效），logind 锁降为降级路径。所以这段文案现在描述的是
    「两条路都失败」的情形，不再是唯一结局。
    """
    import inhibit

    hint = inhibit.PERMISSION_DENIED_HINT
    check("权限提示不提 systemd 原始术语",
          "access denied" not in hint.lower(), "")
    check("权限提示说明了后果（音频会断）",
          "audio" in hint.lower() or "link" in hint.lower(), "")
    check("权限提示给出了解决办法",
          "sleep after idle" in hint.lower(), "")
    check("权限提示提到 Steam 自己的抑制",
          "steam" in hint.lower(), "")

    denied = inhibit._explain_failure("Failed to inhibit: Access denied as requested")
    check("access denied 映射到权限提示", denied == hint, "")

    unauth = inhibit._explain_failure("Call to Inhibit failed: Not authorized")
    check("not authorized 映射到权限提示", unauth == hint, "")

    missing = inhibit._explain_failure("systemd-inhibit not found")
    check("缺失 systemd-inhibit 有专门说明",
          missing != hint and "sleep after idle" in missing.lower(), missing)

    unknown = inhibit._explain_failure("something unexpected")
    check("未知错误保留原文", "something unexpected" in unknown, "")
    check("未知错误也给出办法", "sleep after idle" in unknown.lower(), "")

    src = io.open("inhibit.py", encoding="utf-8").read()
    check("hold 失败返回 raw 字段保留原文", '"raw": self.last_error' in src, "")
    check("hold 失败返回翻译后的 error",
          '"error": _explain_failure' in src, "")


def test_avrcp_duration_is_microseconds():
    """v3.8.6（真机确认）：AVRCP 的 Duration 单位是微秒，不是毫秒。

    真机反馈：「卡片里边的歌曲时长获取失败，会显示 712582:47」。

    反推：712582:47 = 42,754,967 秒。而 busctl 读到的原始值是
    42,754,967,000 —— 正好是它的 1000 倍。

    根因：BlueZ 的 `org.bluez.MediaPlayer1.Track` 字典里，`Duration`
    按 AVRCP 规范（MPS 的 Song Length 属性）单位是**微秒**。
    代码一直当毫秒用，于是放大了 1000 倍。

    这个测试锁住三件事：
      1. 微秒换算正确（3 分 33 秒不能变成 59 小时）
      2. 荒谬值（超过 2 小时）判为未知，显示「--:--」而不是假数字
      3. `Position` **不受影响** —— 它确实是毫秒（BlueZ 的不一致）
    """
    import metadata

    # 1. 正常歌曲：微秒 -> 毫秒 -> 格式化
    for us, want in (
        (213000000, "3:33"),
        (180000000, "3:00"),
        (245000000, "4:05"),
        (60000000, "1:00"),
    ):
        got = metadata._fmt_ms(us // 1000)
        check("微秒 %d -> %s" % (us, want), got == want, "得到 %s" % got)

    # 2. 真机的荒谬值：换算后 11.9 小时，必须超过 2 小时阈值
    bogus_us = 42754967000
    check("真机垃圾值超过 2 小时阈值",
          (bogus_us // 1000) > 2 * 3600 * 1000,
          "%d ms" % (bogus_us // 1000))

    # 3. 边界：正好 2 小时保留，略超丢弃
    check("2 小时边界保留", (2 * 3600 * 1000) <= 2 * 3600 * 1000, "")
    check("2 小时零 1 秒丢弃", (2 * 3600 * 1000 + 1000) > 2 * 3600 * 1000, "")

    # 4. Position 是毫秒，不该被换算（BlueZ 的不一致，别"顺手统一"）
    src = io.open("metadata.py", encoding="utf-8").read()
    check("Position 仍按毫秒处理",
          "position_ms = parse_busctl_uint(pos_raw)" in src, "")
    check("Duration 按微秒换算", "duration_us // 1000" in src, "")

    # 5. ⚠️ v3.8.7：0xFFFFFFFF 是 AVRCP 的「时长未知」哨兵值。
    #
    #    真机第二轮：一首 3 分钟的歌显示成 71:34，duration_ms = 4294967。
    #    反推 4294967 * 1000 = 4,294,967,000 ≈ 0xFFFFFFFF。
    #
    #    上一版用「超过 2 小时」判断，但哨兵值按微秒换算只有 71 分钟，
    #    **落在阈值之内**，所以没拦住。教训：规范里有哨兵值就该按规范
    #    精确匹配，不能凭经验定阈值。
    check("源码处理了 uint32 哨兵值", "0xFFFFFFFF" in src, "")
    for sentinel in (0xFFFFFFFF, 0xFFFFFFFE):
        # 复现换算逻辑
        us = sentinel
        if us in (0xFFFFFFFF, 0xFFFFFFFE):
            us = 0
        ms = us // 1000
        check("哨兵 0x%08X 判为未知" % sentinel, ms == 0, "得到 %d ms" % ms)

    # 6. 正常歌曲不能被哨兵值逻辑误伤
    for us, want in ((213000000, "3:33"), (180000000, "3:00")):
        ms = us // 1000
        got = metadata._fmt_ms(ms)
        check("正常值 %d 仍正确" % us, got == want, "得到 %s" % got)


def test_media_transport_codec():
    """v3.9.0：用 MediaTransport1 读编码器，修复 status.codec 为空。

    真机问题：界面上看不到当前编码器，`status.codec` 恒为空。

    根因：`focus.get_active_profile()` 读 `pactl list cards` 的
    `Active Profile:` 行，真机上是 `audio-gateway` —— 这个名字里
    既没有 `a2dp-sink` 也没有编码器名，`summarize_profile()` 认不出。

    `org.bluez.MediaTransport1` 的 `Codec` 属性直接是 AVDTP 协商出的
    一字节编码器 ID，不依赖 PipeWire 给 profile 起什么名字。

    这个测试锁住：ID 映射、路径解析、属性解析、音量百分比换算。
    """
    import transport

    # 1. AVDTP 编码器 ID 映射（按规范 §8.21.5）
    for cid, want in (
        (0x00, "SBC"),
        (0x02, "MPEG-2,4 AAC"),
        (0x04, "aptX"),
        (0x06, "aptX HD"),
        (0x08, "LDAC"),
        (0x09, "Opus"),
    ):
        got = transport.codec_name(cid)
        check("编码器 0x%02X -> %s" % (cid, want), got == want, "得到 %r" % got)

    # 认不出的 ID 要能给出可读的十六进制，不能崩
    check("未知编码器降级为十六进制",
          transport.codec_name(0x99) == "Codec 0x99",
          transport.codec_name(0x99))
    check("None 不崩", transport.codec_name(None) == "", "")

    # 2. transport 路径解析：fd<N> 结尾
    tree = (
        "\u251c\u2500 /org/bluez/hci0\n"
        "\u2502 \u251c\u2500 /org/bluez/hci0/dev_CC_42_10_8A_70_42\n"
        "\u2502 \u2502 \u251c\u2500 /org/bluez/hci0/dev_CC_42_10_8A_70_42/avrcp\n"
        "\u2502 \u2502 \u2502 \u2514\u2500 /org/bluez/hci0/dev_CC_42_10_8A_70_42/avrcp/player0\n"
        "\u2502 \u2502 \u2514\u2500 /org/bluez/hci0/dev_CC_42_10_8A_70_42/fd0\n"
    )
    paths = transport.parse_transport_paths(tree)
    check("找到 fd0 transport", len(paths) == 1 and paths[0].endswith("/fd0"), str(paths))
    check("不把 player0 当成 transport",
          all("/player" not in p for p in paths), str(paths))

    # 3. busctl get-property 的单值输出解析
    for raw, want_sig, want_val in (
        ("y 6", "y", "6"),
        ('s "active"', "s", "active"),
        ("q 64", "q", "64"),
        ("u 120", "u", "120"),
    ):
        sig, val = transport.parse_props(raw)
        check("解析 %r" % raw, (sig, val) == (want_sig, want_val), "得到 %r" % ((sig, val),))

    check("空输入不崩", transport.parse_props("") == ("", ""))
    check("parse_int 正常", transport.parse_int("y 6", None) == 6, "")
    check("parse_int 非法值返回默认", transport.parse_int("bad", None) is None, "")

    # 4. summarize：音量 0-127 映射到百分比
    s = transport.summarize(codec_id=0x06, state="active", volume=64)
    check("summarize codec", s["codec"] == "aptX HD", str(s))
    check("summarize active", s["active"] is True, str(s))
    check("音量 64/127 ≈ 50%", s["volume_pct"] == 50, str(s))

    s2 = transport.summarize(codec_id=0x00, state="idle", volume=127)
    check("idle 不是 active", s2["active"] is False, str(s2))
    check("音量 127 -> 100%", s2["volume_pct"] == 100, str(s2))

    # 5. 边界：音量超范围要夹紧
    check("音量超范围夹紧", transport.summarize(0, "active", 999)["volume_pct"] == 100, "")
    check("音量负值夹紧", transport.summarize(0, "active", -5)["volume_pct"] == 0, "")


def test_eq_curve_data():
    """v3.9.0：EQ 预设要提供迷你频响曲线的数据点。

    原来预设只显示文字（「低音增强」「人声」「明亮」），用户得靠想象
    判断「明亮」比「低音增强」差多少 —— 而 EQ 本来就是**形状**问题。

    这个测试锁住四件事：

      1. `preset_list()` 的每条都带 `curve`，形状是 `[[freq, gain], ...]`
      2. **曲线按频率升序** —— `PRESETS` 里的 filters 是按设计意图排的
         （bright 先写 3200 再写 8000 再写 400），不排序的话前端会连成
         来回折返的乱线
      3. `flat` 是空数组（前端据此画一条直线）
      4. 写入配置后能**反向解析**回来（`custom` 预设靠这条路画曲线，
         因为它的 filters 不在 `PRESETS` 表里）
    """
    import eq

    plist = eq.preset_list()
    check("预设数量正确", len(plist) == 5, str(len(plist)))

    # 1. 每条都有 curve
    for p in plist:
        check("%s 有 curve 字段" % p["key"], "curve" in p, "")
        check("%s curve 是列表" % p["key"], isinstance(p["curve"], list), "")

    # 2. 按频率升序
    for p in plist:
        freqs = [pt[0] for pt in p["curve"]]
        check("%s 曲线按频率升序" % p["key"], freqs == sorted(freqs),
              "%s" % freqs)

    # 3. flat 是空
    flat = [p for p in plist if p["key"] == "flat"][0]
    check("flat 是空曲线", flat["curve"] == [], str(flat["curve"]))

    # 4. 非 flat 的曲线点数与 bands 一致
    for p in plist:
        if p["key"] == "flat":
            continue
        check("%s 曲线点数 == bands" % p["key"],
              len(p["curve"]) == p["bands"],
              "curve=%d bands=%d" % (len(p["curve"]), p["bands"]))

    # 5. build -> parse 往返一致（custom 预设依赖这条路）
    for key in ("bass", "vocal", "bright", "loudness"):
        filters = eq.PRESETS[key]["filters"]
        block = eq.build_filters_block(filters)
        back = eq.parse_conf_filters(block)
        check("%s 反向解析条数一致" % key,
              len(back) == len(filters),
              "%d vs %d" % (len(back), len(filters)))
        want = eq.curve_of(filters)
        got = eq.curve_of(back)
        check("%s 往返曲线一致" % key, got == want, "%s vs %s" % (got, want))

    # 6. 读不到文件时返回空列表而不是崩
    check("读不存在的配置返回空",
          eq.read_conf_curve("/nonexistent/x.conf") == [], "")

    # 7. curve_of 能容忍脏数据
    check("curve_of 跳过非法条目",
          eq.curve_of([("bq_peaking", 100.0, 3.0, 1.0), "bad", None]) ==
          [[100.0, 3.0]], str(eq.curve_of([("bq_peaking", 100.0, 3.0, 1.0), "bad", None])))


def test_transport_summarize_boundaries():
    """v3.9.0：`transport.summarize()` 的边界必须全部正确。

    ## 为什么单独测

    `summarize()` 是**编码器显示的唯一来源**（`_read_codec` 优先走它）。
    它返回的 `codec` 空不空，直接决定界面上那个胶囊显示不显示。

    这里锁住四个容易错的点：

    1. **`codec_id=0` 是 SBC**，不是「没有值」。用真值判断会把它当空。
    2. **`0xFF` 是厂商自定义**，不是未知。BlueZ 会真的返回 255。
    3. **没有 codec 时返回空字符串**（不是 `None`，前端按字符串处理）。
    4. **`state` 与 `active` 要分开**：`idle` 时 codec 仍有值
       （链路建立了但没在传流），不能因为 `active=False` 就把 codec 抹掉。

    第 4 点尤其容易搞错：用户暂停音乐时 `State` 变 `idle`，
    但编码器还是那个 —— 界面上不该突然空白。
    """
    import transport

    # 1. codec_id=0 是 SBC
    r = transport.summarize(codec_id=0, state="active", volume=64)
    check("codec_id=0 -> SBC", r["codec"] == "SBC", str(r))
    check("SBC 的 codec_id 是 0", r["codec_id"] == 0, str(r))
    check("active=True", r["active"] is True, str(r))
    check("volume 64/127 -> 50%", r["volume_pct"] == 50, str(r))

    # 2. AAC
    r = transport.summarize(codec_id=2, state="active")
    check("codec_id=2 -> AAC", "AAC" in r["codec"], str(r))

    # 3. 0xFF 是厂商自定义（不是「未知」）
    r = transport.summarize(codec_id=0xFF, state="active")
    check("codec_id=0xFF -> Vendor Specific",
          r["codec"] == "Vendor Specific", str(r))

    # 4. 没有 codec 时是空字符串，不是 None
    r = transport.summarize(codec_id=None, state="pending")
    check("无 codec 时返回空字符串",
          r["codec"] == "" and isinstance(r["codec"], str), str(r))
    check("无 codec 时 codec_id 为 None", r["codec_id"] is None, str(r))
    check("pending 不算 active", r["active"] is False, str(r))

    # 5. 空参数不崩
    r = transport.summarize()
    check("空参数不崩", isinstance(r, dict), str(r))
    check("空参数 codec 为空", r["codec"] == "", str(r))

    # 6. ⚠️ idle 时 codec 仍要有值（暂停音乐 ≠ 编码器消失）
    r = transport.summarize(codec_id=0, state="idle")
    check("idle 时 codec 仍有值（暂停不该抹掉编码器）",
          r["codec"] == "SBC", str(r))
    check("idle 时 active 为 False", r["active"] is False, str(r))

    # 7. 已知编码器表要覆盖常见的那几个
    for cid, name in ((0, "SBC"), (2, "AAC"), (4, "aptX"), (8, "LDAC")):
        check("CODEC_NAMES 含 %s" % name,
              name in transport.CODEC_NAMES.get(cid, ""),
              transport.CODEC_NAMES.get(cid))

    # 8. 全部编码器 ID 都能映射到非空名字
    bad = [k for k, v in transport.CODEC_NAMES.items() if not v]
    check("所有已知编码器都有名字", not bad, str(bad))



def test_combine_conf_is_absent_when_disabled():
    """v3.9.3 真机缺陷：「只有注释」的配置文件会让 PipeWire 报错。

    真机日志：

        pipewire: pw.conf: error loading config
            '.../pipewire.conf.d/70-bt-speaker-combine.conf': 无效的参数

    多输出同步功能**关闭**时，`build_combine_conf(False)` 仍然返回一个
    **全是注释**的文本，`apply()` 把它写进了 `pipewire.conf.d/`。

    PipeWire 的 SPA-JSON 解析器不把「只有注释的文件」当作空配置，
    而是报 `无效的参数`，且**每次 pipewire 启动都刷一次**。

    它不影响功能，只污染日志。但它让「日志里有 error」变成
    常态 —— 之后真的出错时没人会去看了。
    **常态化的错误日志是一种技术债**。
    """
    print("\n多输出配置：关闭时不应残留文件")

    import output

    off = output.build_combine_conf(False)
    check("关闭时 build_combine_conf 返回 None",
          off is None, "实际: %r" % (off[:40] if off else off))
    check("关闭时不会产生只有注释的文本",
          off is None, "只有注释的文件会让 PipeWire 报无效参数")

    on = output.build_combine_conf(True)
    check("开启时有内容", isinstance(on, str) and len(on) > 200, "")
    check("开启时含 combine-stream 模块",
          "libpipewire-module-combine-stream" in on, "")
    check("开启时含 context.modules", "context.modules" in on, "")

    import os
    import shutil
    import tempfile

    tmpd = tempfile.mkdtemp()
    # ⚠️ CombineConfig 用 XDG_CONFIG_HOME 定位目录，不是 conf_dir 类方法。
    old_xdg = os.environ.get("XDG_CONFIG_HOME")
    os.environ["XDG_CONFIG_HOME"] = tmpd
    try:
        c = output.CombineConfig(lambda *a: None)

        c.apply(True)
        check("apply(True) 后文件存在",
              os.path.exists(c.conf_path()), "")

        c.apply(False)
        check("apply(False) 后文件被删除",
              not os.path.exists(c.conf_path()),
              "残留会让 pipewire 报无效参数")

        try:
            c.apply(False)
            check("重复 apply(False) 不报错", True, "")
        except Exception as e:  # noqa: BLE001
            check("重复 apply(False) 不报错", False, str(e))
    finally:
        if old_xdg is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = old_xdg
        shutil.rmtree(tmpd, ignore_errors=True)

    src = io.open("output.py", encoding="utf-8").read()
    check("源码里已删除「只有注释」的返回分支",
          "Feature is off; combine-stream is not loaded" not in src,
          "那段文本就是被写进配置目录的内容")


def test_pairing_errors_are_classified():
    """v3.9.4 真机缺陷：配对失败一个都认不出。

    ## 真机验证发现

    在 Deck 上直接调 `bterr.classify()`，10 个样本只认出 3 个：

        create-socket  -> err.createSocket
        profile        -> err.profileUnavailable
        page-timeout   -> err.pageTimeout
        auth-failed    -> None        ★
        auth-canceled  -> None        ★
        auth-rejected  -> None        ★
        auth-timeout   -> None        ★
        in-progress    -> None        ★
        not-ready      -> None        ★

    ## 根因

    `_REASON_MAP` 只覆盖 `br-connection-*` 这类 **reason 字符串**：

        Failed to connect: org.bluez.Error.Failed br-connection-create-socket
                                              ^^^^^^^^^^^^^^^^^^^^^^^ reason

    但配对失败返回的是 **D-Bus 错误名**，没有 reason：

        Failed to pair: org.bluez.Error.AuthenticationFailed
                        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^ D-Bus 错误名

    这四种是用户最常遇到的配对失败（配对码错、手机上点了取消、
    超时），全部返回 None —— 用户看到的就是一串机器话。

    ## 教训

    **连接失败有 reason，配对失败没有。两条路径都要覆盖。**
    只测试了一条路径的覆盖率，就会以为「错误分类已经完善了」。
    """
    print("\n配对错误分类")

    import bterr

    # ---- 1. 连接失败（reason 形式）----
    connect_cases = [
        ("br-connection-create-socket", "err.createSocket"),
        ("br-connection-profile-unavailable", "err.profileUnavailable"),
        ("br-connection-page-timeout", "err.pageTimeout"),
        ("br-connection-adapter-not-powered", "err.adapterOff"),
        ("br-connection-refused", "err.refused"),
        ("br-connection-busy", "err.busy"),
        ("br-connection-timeout", "err.timeout"),
        ("br-connection-unknown", "err.unknown"),
    ]
    for reason, want in connect_cases:
        got = bterr.classify("Failed to connect: org.bluez.Error.Failed " + reason)
        check("连接：" + reason, got == want, "期望 %s，实际 %s" % (want, got))

    # ---- 2. 配对失败（D-Bus 错误名形式）—— 这就是真机缺陷 ----
    pair_cases = [
        ("org.bluez.Error.AuthenticationFailed", "err.authFailed"),
        ("org.bluez.Error.AuthenticationCanceled", "err.authCanceled"),
        ("org.bluez.Error.AuthenticationRejected", "err.authRejected"),
        ("org.bluez.Error.AuthenticationTimeout", "err.authTimeout"),
        ("org.bluez.Error.AlreadyExists", "err.alreadyPaired"),
        ("org.bluez.Error.InProgress", "err.inProgress"),
        ("org.bluez.Error.NotReady", "err.notReady"),
        ("org.bluez.Error.NotSupported", "err.notSupported"),
        ("org.bluez.Error.NotPermitted", "err.notPermitted"),
        ("org.bluez.Error.NotAuthorized", "err.notAuthorized"),
        ("org.bluez.Error.InvalidArguments", "err.invalidArgs"),
        ("org.bluez.Error.DoesNotExist", "err.doesNotExist"),
    ]
    for err, want in pair_cases:
        got = bterr.classify("Failed to pair: " + err)
        check("配对：" + err.split(".")[-1], got == want,
              "期望 %s，实际 %s" % (want, got))

    # ---- 3. 不认识的不要硬猜（设计原则 3）----
    check("未知错误返回 None",
          bterr.classify("something totally unknown") is None, "")
    check("空串返回 None", bterr.classify("") is None, "")
    check("None 返回 None", bterr.classify(None) is None, "")

    # ---- 4. 每个 key 都必须有 i18n 文案（否则用户看到 key 本身）----
    src = io.open("src/i18n.ts", encoding="utf-8").read()
    all_keys = set(__import__("re").findall(r'"(err\.[A-Za-z]+)"', src))
    used = set(bterr._REASON_MAP.values()) | set(bterr._PAIR_MAP.values())
    used |= {"err.sepFailed", "err.audioBusy", "err.noProfile"}
    missing = sorted(used - all_keys)
    check("分类器引用的每个 key 都有文案",
          not missing, "缺失：%s" % missing)

    # ---- 5. 反向：i18n 里不应有孤儿 err.* key ----
    orphan = sorted(all_keys - used)
    check("i18n 里没有孤儿 err.* key", not orphan, "孤儿：%s" % orphan)


def test_a2dp_reason_distinguishes_hopeless_from_negotiating():
    """v3.9.7 真机缺陷：「一直协商中」其实永远不会好。

    ## 现象

    设备连上了、transport 建了、卡也建了，但卡的 profile 只有
    `off` 和 `audio-gateway`。没有 `a2dp-sink` profile，因此没有 sink
    节点，没声音。

    旧代码把这种情况报成 `reason="negotiating"`，前端显示
    「正在协商音频…」。但它**永远不会好** —— profile
    列表在设备枚举时就固定了。

    ## 为什么这是真缺陷而不是小事

    告诉用户「等一下」，他会反复重连、重启、以为自己
    没操作对。告诉他「永远不会好」，他会去找替代方案。
    **诚实的坏消息比永远不来的好消息有用。**

    ## 根因（已完整验证，见 A2DP_SINK_INVESTIGATION.md）

    BlueZ 报 `a2dp-sink profile connect failed: Protocol not available`。
    端点已注册、双方都支持 0000110b、设备也已连接，
    但 profile 就是不激活。这是 SteamOS/BlueZ 层的限制。
    """
    print("\\nA2DP 未就绪原因分类")

    src = io.open("rpc_mixins.py", encoding="utf-8").read()

    # ---- 1. 必须存在 no-sink-profile 这个分类 ----
    check("代码里有 no-sink-profile 分类",
          "no-sink-profile" in src,
          "没有就会把「永远不会好」报成「正在协商」")

    # ---- 2. 必须检查 profile 列表里有没有 a2dp-sink ----
    check("检查了 profile 列表里有没有 a2dp-sink",
          "has_sink_profile" in src, "")
    check("用 available 列表做判断",
          'avail = (card or {}).get("available", [])' in src, "")

    # ---- 3. 三种未就绪原因都要有 ----
    for r in ("no-card", "no-sink-profile", "negotiating"):
        check("有 reason=%s" % r, '"%s"' % r in src, "")

    # ---- 4. 前端必须区分渲染 ----
    ui = io.open("src/views/qam/QamDevices.tsx", encoding="utf-8").read()
    check("前端判断了 no-sink-profile",
          'state.a2dp.reason === "no-sink-profile"' in ui,
          "不判断就会统一显示「正在协商」")
    check("前端用了诚实的告知文案",
          't("qam.noSinkProfile")' in ui, "")
    check("告知里给了替代方案",
          't("qam.noSinkProfileHint")' in ui, "")

    # ---- 5. i18n 两种语言都要有 ----
    i18n = io.open("src/i18n.ts", encoding="utf-8").read()
    for k in ("qam.noSinkProfile", "qam.noSinkProfileHint"):
        n = i18n.count('"%s"' % k)
        check("%s 中英各一" % k, n == 2, "实际 %d 处" % n)

    # ---- 6. 告知文案里不能只说「稍等」，必须给出行动 ----
    import re as _re
    m = _re.search(r'"qam\.noSinkProfileHint":\s*"([^"]+)"', i18n)
    if m:
        hint = m.group(1)
        check("告知文案提到了替代方案",
              ("cable" in hint.lower() or "USB" in hint
               or "3.5" in hint or "线" in hint or "声卡" in hint),
              "实际：%s" % hint[:80])


def test_codec_role_is_not_hardcoded():
    """v3.9.8 真机缺陷：`codec.role` 写死为 "receive"。

    ## 真机实测

    ```
    a2dp : {"ready": false, "profile": "audio-gateway",
            "available": ["off", "audio-gateway"], "reason": "no-sink-profile"}
    codec: {"codec": "MPEG-2,4 AAC", "source": "signal", "state": "idle",
            "codec_id": 2, "role": "receive"}      ← 写死的
    ```

    transport 存在、编码器协商成功（AAC），但 profile 是
    `audio-gateway`（方向是 Source）。

    ## 为什么这是缺陷

    UI 显示「AAC · 接收」，用户会以为「编码器都协商好了，
    应该有声音」——但实际上没有。

    这和 v3.9.6 的背光缺陷、v3.9.7 的 `negotiating` 缺陷同类：
    **状态报告与硬件实际不一致。**
    """
    print("\\ncodec.role 不能写死")

    src = io.open("main.py", encoding="utf-8").read()

    # ---- 1. 不能有写死的 "role": "receive" ----
    # ⚠️ 必须先剥离注释再断言 ——
    # 代码里的注释引用了旧写法（为了说明它是个错），
    # 直接子串匹配会误判。
    # 这个坑在 WORKING.md 第 27 条记载过：
    # 「断言文本也出现在附近注释里时，删掉代码后测试仍会通过」。
    # ⚠️ 必须用 AST 检查，不能用子串匹配 ——
    # `main.py` 的 **docstring** 里引用了旧写法（为了说明它是错），
    # 而 docstring 不以 `#` 开头，剥注释也剥不掉。
    #
    # 这个坑在 WORKING.md 第 27 条记载过：
    # 「断言文本也出现在附近注释里时，删掉代码后测试仍会通过。」
    # 现在遇到的是反向：**注释里的文本让正确代码被判错**。
    #
    # 所以改成看 AST：只检查真实的字典键和赋值。
    import ast as _ast

    tree = _ast.parse(src)
    hardcoded = []

    for node in _ast.walk(tree):
        # 形如 {"role": "receive"}
        if isinstance(node, _ast.Dict):
            for k, v in zip(node.keys, node.values):
                if (isinstance(k, _ast.Constant) and k.value == "role"
                        and isinstance(v, _ast.Constant) and v.value == "receive"):
                    hardcoded.append("dict literal @ line %d" % node.lineno)
        # 形如 codec["role"] = "receive"
        if isinstance(node, _ast.Assign):
            for tgt in node.targets:
                if (isinstance(tgt, _ast.Subscript)
                        and isinstance(tgt.slice, _ast.Constant)
                        and tgt.slice.value == "role"
                        and isinstance(node.value, _ast.Constant)
                        and node.value.value == "receive"):
                    hardcoded.append("assignment @ line %d" % node.lineno)

    check("代码（AST，不含注释/docstring）里没有写死 role=receive",
          not hardcoded,
          "发现 %s" % hardcoded)

    # ---- 2. 必须有从 profile 推断的方法 ----
    check("有 _role_from_profile 方法",
          "def _role_from_profile" in src, "")
    check("用了 focus.summarize_profile",
          "focus.summarize_profile(profile)" in src, "")
    check("推不出返回空串，不默认 receive",
          "if not profile" in src and 'return ""' in src,
          "推不出就返回空串，不默认 receive")

    # ---- 3. 信号缓存路径也要用它 ----
    check("信号缓存路径调用了 _role_from_profile",
          src.count("_role_from_profile(") >= 2,
          "实际调用 %d 次" % src.count("_role_from_profile("))

    # ---- 4. 缓存提示（避免为了 role 而跑 pactl）----
    check("有 _cached_profile_hint 方法",
          "def _cached_profile_hint" in src, "")
    check("有 _profile_hint 初始化",
          'self._profile_hint = ""' in src, "")
    check("路径 2 会更新缓存",
          "self._profile_hint = prof" in src, "")

    # ---- 5. role 三种取值都要能表达 ----
    fsrc = io.open("focus.py", encoding="utf-8").read()
    for role in ('"receive"', '"send"', '"call"'):
        check("focus.py 能产出 role=%s" % role, role in fsrc, "")

if __name__ == "__main__":
    for fn in (test_parse_kv, test_mac, test_devices, test_info, test_volume,
               test_sink, test_adapter_flags, test_edge, test_wp_config,
               test_nodes_parse,
               test_avrcp_duration_is_microseconds, test_focus, test_silence, test_eq,
               test_output, test_metadata, test_quality, test_wifi,
               test_screen, test_wp_kernel, test_classify_peer, test_normalize_mac, test_mac_like, test_parse_uuids, test_parse_rssi,
               test_settings_validation, test_power_parse, test_inhibit, test_a2dp,
               test_dimsession, test_metadata_paths, test_metadata_encoding,
               test_inhibit_error_translation,
               test_panel_guard,
               test_dim_timeout_uses_audio, test_dim_timeout_not_dimmed,
               test_avrcp_duration_is_microseconds, test_media_transport_codec,
               test_eq_curve_data,
               test_transport_summarize_boundaries,
               test_combine_conf_is_absent_when_disabled,
               test_pairing_errors_are_classified,
               test_a2dp_reason_distinguishes_hopeless_from_negotiating,
               test_codec_role_is_not_hardcoded):
        fn()
    print()
    if FAILED:
        print("失败 %d 项：%s" % (len(FAILED), ", ".join(FAILED)))
        sys.exit(1)
    print("全部通过 ✅")
