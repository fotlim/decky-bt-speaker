"""
PipeWire 节点图解析：找出「谁在往 Deck 里放歌」并单独控制它的音量。

为什么需要这个模块
------------------
v1.0.0 只能调 `@DEFAULT_AUDIO_SINK@`（总音量）。但手机通过 A2DP 推流进来时，
PipeWire 里会出现一个独立的 `bluez_input.<MAC>` 节点 —— 它是一个 **source**
（外部设备作为捕获源），WirePlumber 再把它接到本机 sink 播放。

问题在于：手机推流常常偏响或偏轻，而总音量一调就影响游戏声音。
所以要能**单独**给这个外部源调音量，就需要：
1. 从 `wpctl status` 里认出哪个节点是蓝牙输入
2. 拿到它的数字 id
3. 用 `wpctl set-volume <id>` 单独调

wpctl status 的结构（节选）
--------------------------
    PipeWire 'pipewire-0' [1.6.8, deck@steamdeck, cookie:123]
     ├─ Clients:
     │      31. WirePlumber
     │
     ├─ Devices:
     │      44. Built-in Audio
     │
     ├─ Sinks:
     │  *   48. Built-in Audio Speaker [vol: 0.65]
     │
     ├─ Sources:
     │  *   49. Built-in Audio Microphone [vol: 1.00]
     │      51. Pixel 8 [vol: 0.80]        <- 蓝牙输入（手机推流）
     │
     └─ Streams:
            60. Spotify
                 61. output_FL  >  ...
"""

import re

# 节点 id + 名字，例如 "    51. Pixel 8 [vol: 0.80]"
# 允许行首有 box-drawing 前缀（│ ├ └ ─ 等）与焦点标记 *
_NODE_RE = re.compile(r"^\s*[\u2502\u251c\u2514\u2500\u250c\u2510\u252c\u2534\u253c*\s]*(\d+)\.\s+(.+?)\s*(?:\[vol:\s*([0-9.]+)\])?\s*$")
# 分节标题，例如 " ├─ Sinks:"
_SECTION_RE = re.compile(r"[\u2502\u251c\u2514\u2500\u250c\u2510\u252c\u2534\u253c\s]*([A-Za-z][A-Za-z ]*):\s*$")

# 顶层区块标题，例如 "Audio" / "Video"。
#
# ⚠️ 必须和 `_SECTION_RE` 区分开：`_SECTION_RE` 匹配的是**缩进的**二级标题
# （" ├─ Sources:"），而顶层区块是**顶格**的单词，后面没有冒号：
#
#     Audio
#      ├─ Sources:
#     Video
#      ├─ Sources:          <- 这个不是音频设备！
#
# 这里要求行首非空白、整行只是一个字母开头的单词，且**不以冒号结尾**。
_TOP_SECTION_RE = re.compile(r"^([A-Za-z][A-Za-z0-9 _-]*?)\s*$")

SECTION_KEYS = {
    "Sinks": "sinks",
    "Sources": "sources",
    "Streams": "streams",
    "Devices": "devices",
    "Clients": "clients",
}


def parse_status(text):
    """把 `wpctl status` 输出解析成 {sinks: [...], sources: [...], ...}。

    每个节点是 dict：{id, name, volume, default}

    ⚠️⚠️ 血泪教训（v3.8.2，真机日志确认）
    ------------------------------------
    `wpctl status` 输出里有**多个顶层区块**，每个都可能有 `Sources:`：

        Audio
         ├─ Devices:
         ├─ Sinks:
         ├─ Sources:          <- 我们要的
         ...
        Video
         ├─ Sources:          <- 这里是 gamescope (Video/Source)！
         ...

    旧实现只按 `Sources:` 这种二级标题切分，**不区分它在哪个顶层区块下**，
    于是 Video 的 Sources 也被收进 `sources` 列表。结果：

      - `find_bt_input` 把 `gamescope`（Video/Source，id 93）当成外部音源
      - 界面显示「正在播放」，`live` 非空 → 前端永远 2 秒高频轮询
      - `_apply_auto_gain` 每 2 秒尝试改它的音量 → 日志刷屏
        「Auto-gain failed: Node 93 does not support volume」

    修法：**只在 Audio 顶层区块内**收集节点。Video 及其它区块一律跳过。
    """
    out = {"sinks": [], "sources": [], "streams": [], "devices": [], "clients": []}
    current = None
    # 当前所处的顶层区块（"audio" / "video" / ...）。只在 audio 里收节点。
    in_audio = False
    # 这份输出里是否出现过顶层区块标题。
    #
    # ⚠️ 为什么要这个标记：`wpctl status` 的格式**因版本而异**。
    #    新版（0.5.x，SteamOS 3.9 上是这个）会分 Audio / Video 两个顶层区块；
    #    老版本直接列 Clients/Sinks/Sources，没有顶层标题。
    #    如果无脑要求「必须在 Audio 里」，老格式就会解析出空列表 ——
    #    所以只有**确实出现过顶层标题**时才启用区块过滤。
    seen_top = False
    for raw in (text or "").splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        # 顶层区块标题：顶格且不以 ├ └ │ 等树线开头
        top = _TOP_SECTION_RE.match(line)
        if top:
            seen_top = True
            in_audio = top.group(1).strip().lower().startswith("audio")
            current = None
            continue
        m = _SECTION_RE.match(line)
        if m:
            key = SECTION_KEYS.get(m.group(1).strip())
            if key:
                # Video 区块里的 Sources/Sinks 不是音频设备，直接忽略。
                # 但若整份输出没有顶层区块（老格式），就全部接受。
                current = key if (in_audio or not seen_top) else None
                continue
        if current is None:
            continue
        n = _NODE_RE.match(line)
        if not n:
            continue
        # 默认节点在 wpctl status 里用行首的 "*" 标记（星号出现在数字 id 之前）
        prefix = line[:line.rfind(n.group(1) + ".")] if (n.group(1) + ".") in line else ""
        node = {
            "default": "*" in prefix,
            "id": int(n.group(1)),
            "name": n.group(2).strip(),
            "volume": float(n.group(3)) if n.group(3) else None,
        }
        # Streams 里的子行（"61. output_FL > ..."）也符合节点正则，
        # 但它们没有 [vol:]，用 name 里是否含 ">" 排除掉
        if current == "streams" and ">" in node["name"]:
            continue
        out[current].append(node)
    return out


def find_bt_input(status_text):
    """找出蓝牙 A2DP 输入节点（外部设备推流进 Deck）。

    ⚠️⚠️ 重要：`wpctl status` 里**看不到 `bluez_input` 字样**
    ----------------------------------------------------
    Sources 分节显示的是节点的**友好名**（设备名），例如：

        Sources:
            49. Built-in Audio Microphone [vol: 1.00]
            51. Ciallo [vol: 0.80]        <- 这是蓝牙输入，但名字是设备名

    所以「在 wpctl status 里搜 `bluez_input`」**永远搜不到** ——
    这个函数以前就是这么写的，导致 `live` 一直是 None，
    界面上的「谁在放歌」和「外部音源音量」整块功能都没生效。

    真正带 `bluez_input.<MAC>` 的是 `node.name` 属性，只能从 `pw-dump` 拿。
    调用方请优先用 `a2dp.read_node_states()` / `a2dp.has_input_node()`。

    这个函数保留作**降级路径**：如果节点名碰巧就是 `bluez_input...`
    （某些 PipeWire 版本会直接显示 node.name），仍然能认出来。
    另外它也会**按「是不是内置声卡」来兜底**：Sources 里只要不是
    内置设备，就认为是外部蓝牙输入。

    ⚠️⚠️ 血泪教训（v3.3.1）
    ----------------------
    兜底的关键词列表原来只有 `built-in` / `builtin` / `alsa_input` /
    `internal` 四个。但 Deck 内置麦克风的真实友好名是：

        Family 17h/19h HD Audio Controller Headset Microphone

    四个关键词**一个都不含**，于是内置麦克风被当成「外部蓝牙源」。
    后果连锁反应：

    - 没有手机连接时 `status().live` 也不为 None，界面显示「正在播放」
    - `_apply_auto_gain` 会把**内置麦克风节点**的音量拉到 100%
    - 前端因为 `live` 非空，永远按 4 秒高频轮询（白耗电）

    现在改成**先判断「像不像内置声卡」**，把 AMD/Intel/Realtek 的
    常见命名都覆盖进去，并且要求「确实是设备名而不是通用词」。
    """
    parsed = parse_status(status_text)

    # 1. 优先：名字里直接带 bluez_input（某些版本 wpctl 会显示 node.name）
    for node in parsed["sources"]:
        if re.search(r"bluez_input", node["name"], re.I):
            node["kind"] = "bluez"
            return node

    # 2. 兜底：Sources 里不是内置设备的，就是外部推流
    for node in parsed["sources"]:
        if _looks_builtin(node["name"] or ""):
            continue
        node["kind"] = "external"
        return node

    return None


# 内置声卡/麦克风的命名特征。
#
# 这份列表来自实际 `wpctl status` 输出，覆盖：
#   - PulseAudio 传统写法：Built-in Audio Microphone / alsa_input.*
#   - Steam Deck（AMD）：Family 17h/19h HD Audio Controller Headset Microphone
#   - Intel 平台：sof-hda-dsp / HDA Intel PCH
#   - 通用：analog-input / internal
#   - **插件自己创建的 filter-chain / combine-stream 节点**
#
# ⚠️ 宁可多列：漏掉一个词就会把内置麦克风当成外部蓝牙源，
#    引发「虚假正在播放 + 自动增益打到麦克风」的连锁问题。
#
# ⚠️⚠️ 血泪教训（v3.8.1，真机截图确认）
# ------------------------------------
# 均衡器开启后，Sources 里会多出**插件自己**的处理节点，名字形如：
#
#     filter-chain-capture [Stream/Input/Source/Virtual]
#     filter-chain-playback
#     bt-speaker-eq
#
# 它不是外部音源，但旧列表里一个词都不匹配，于是被兜底逻辑判成
# `external` —— 界面上就出现「正在播放：filter-chain-ca...」+「外部音源」，
# 而且手机根本没连。同时 `_apply_auto_gain` 会去改这个虚拟节点的音量。
#
# 多输出（combine-stream）也有同样的问题，节点名叫 `combine-stream` /
# `bt-speaker-multi`。这些**全是插件自己造的**，必须排除。
_BUILTIN_HINTS = (
    "built-in", "builtin", "alsa_input", "internal",
    "family 17h", "family 19h",           # AMD Deck / 常见 APU
    "hd audio controller",                 # AMD/Intel 板载声卡
    "hda intel", "sof-hda", "sof_",        # Intel
    "realtek", "analog-input", "analog input",
    "microphone", "mic",                   # 内置麦克风（蓝牙源不会叫这个）
    "headset microphone",
    # ---- 插件自己创建的处理节点（v3.8.1）----
    "filter-chain", "filter_chain",        # 均衡器
    "combine-stream", "combine_stream",    # 多输出同步
    "bt-speaker-eq", "bt-speaker-multi",   # 上面两者的显式命名
    "virtual",                             # PipeWire 虚拟节点通用标记
    "stream/input/source", "stream/input", # wpctl 对虚拟 source 的标注
)


def _looks_builtin(name):
    """名字看起来像不像板载声卡 / 内置麦克风。"""
    low = (name or "").lower()
    if not low:
        # 空名字无法判断，按内置处理（宁可漏报也不要误报外部源）
        return True
    return any(k in low for k in _BUILTIN_HINTS)

    return None


def find_default_sink(status_text):
    parsed = parse_status(status_text)
    for node in parsed["sinks"]:
        if node["default"]:
            return node
    return parsed["sinks"][0] if parsed["sinks"] else None


def has_external_source(status_text):
    """有没有外部设备正在往 Deck 推流。"""
    return find_bt_input(status_text) is not None
