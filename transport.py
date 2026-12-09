"""从 BlueZ 的 `org.bluez.MediaTransport1` 读编码器 / 链路状态 / 音量。

## 为什么需要这个模块

真机问题：`status.codec` 一直是空的，界面上看不到当前用的编码器。

**根因**：`focus.get_active_profile()` 读的是 `pactl list cards` 里的
`Active Profile:` 行，然后交给 `summarize_profile()` 解析。但真机上那行是：

    Active Profile: audio-gateway

`audio-gateway` 这个名字里既没有 `a2dp-sink` 也没有编码器名 —— 它是
PipeWire 对「A2DP 信源 或 HSP/HFP 网关」的笼统称呼。`summarize_profile()`
认不出来，于是返回空字符串。

**真正的编码器信息在 `org.bluez.MediaTransport1` 里**：

    Codec   (y)   编码器 ID，见 CODEC_NAMES
    State   (s)   "idle" / "pending" / "active"
    Volume  (q)   0-127 的音量（AVRCP 绝对音量）
    Delay   (u)   毫秒

这条路比 `pactl` 更权威：它直接来自 BlueZ 的 AVDTP 协商结果，
不依赖 PipeWire 给 profile 起什么名字。

## 顺带的好处

`MediaTransport1.State == "active"` 是「**音频链路真的在传流**」的
权威判据 —— 比 `pw-dump` 里找 `bluez_input` 节点更轻（一次属性读取
vs 解析几十 KB JSON），也比 `pactl` 的 profile 名更准。

所以这个模块同时服务于两件事：
  1. 修复 `status.codec` 为空
  2. 为「降低轮询开销」提供一条廉价的状态来源
"""

# AVDTP 的编码器 ID（BlueZ 的 `Codec` 属性值）
#
# 来源：AVDTP 规范 §8.21.5 Media Codec Type，以及 BlueZ 的
# `profiles/audio/a2dp.c`。注意这些是**协议里的一字节 ID**，
# 不是 PipeWire profile 名。
CODEC_NAMES = {
    0x00: "SBC",
    0x01: "MPEG-1,2 Audio",
    0x02: "MPEG-2,4 AAC",
    0x03: "MPEG-D USAC",
    0x04: "aptX",
    0x05: "aptX LL",
    0x06: "aptX HD",
    0x07: "aptX Adaptive",
    0x08: "LDAC",
    0x09: "Opus",
    0x0A: "Opus Plus",
    0xFF: "Vendor Specific",
}

# State 的三种取值。`pending` 是协商中，通常只持续几十毫秒。
STATES = ("idle", "pending", "active")


def codec_name(codec_id):
    """把 `Codec` 属性的一字节 ID 翻译成人话。认不出就返回 `Codec 0xXX`。"""
    try:
        n = int(codec_id)
    except (TypeError, ValueError):
        return ""
    name = CODEC_NAMES.get(n)
    if name:
        return name
    return "Codec 0x%02X" % n


def parse_transport_paths(tree_text):
    """从 `busctl tree org.bluez` 的输出里提取 MediaTransport 对象路径。

    形如：

        └─ /org/bluez/hci0/dev_CC_42_10_8A_70_42
           └─ /org/bluez/hci0/dev_CC_42_10_8A_70_42/fd0

    `fd<N>` 是 transport 的固定命名。同一个设备可能有 fd0 / fd1（多路流）。
    """
    import re as _re
    out = []
    for line in (tree_text or "").splitlines():
        s = line.strip()
        # 去掉树线前缀
        s = _re.sub(r"^[\u2502\u251c\u2514\u2500\s]+", "", s)
        if not s.startswith("/"):
            continue
        if _re.search(r"/fd\d+$", s) and s not in out:
            out.append(s)
    return out


def parse_props(text):
    """解析 `busctl get-property` 的单值输出。

    输入形如 `y 0` / `s "active"` / `q 64` / `u 120`，
    返回 `("y", "0")` 这样的 (签名, 原始值字符串)。
    """
    s = (text or "").strip()
    if not s:
        return "", ""
    parts = s.split(None, 1)
    if len(parts) == 1:
        return "", parts[0].strip().strip('"')
    return parts[0].strip(), parts[1].strip().strip('"')


def parse_int(text, default=0):
    """从 `y 0` / `q 64` 这种输出里取出整数。"""
    _, raw = parse_props(text)
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def summarize(codec_id=None, state="", volume=None):
    """把 transport 的原始字段汇总成前端用的 dict。

    返回：
        {"codec": "SBC", "codec_id": 0, "state": "active",
         "active": True, "volume_pct": 50}
    """
    state_l = (state or "").strip().lower()
    out = {
        "codec": codec_name(codec_id) if codec_id is not None else "",
        "codec_id": codec_id,
        "state": state_l,
        "active": state_l == "active",
    }
    if volume is not None:
        try:
            # AVRCP 绝对音量是 0-127
            out["volume_pct"] = int(round(max(0, min(127, int(volume))) / 127 * 100))
        except (TypeError, ValueError):
            out["volume_pct"] = None
    return out
