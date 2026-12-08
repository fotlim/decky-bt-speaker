"""BlueZ / A2DP 错误码翻译 —— 把机器话翻译成用户能照做的动作。

## 为什么需要这个模块

真机截图里用户看到的是：

    操作失败
    connect failed: Failed to connect: org.bluez.Error.Failed br-connection-unknown

这句话对用户**零价值**：既不知道发生了什么，也不知道该怎么办。
而实际上每种错误码都对应一个明确的处置动作（忘记设备重配、等一下再试、
换编码器预设……）。

## 设计原则

1. **后端只回 key，不拼人话** —— 否则中文会写进 Python，i18n 表也会脱钩。
2. **一条错误只给一个主行动** —— 罗列三个方案等于没给方案。
3. **不猜**：认不出的错误原样透传，不要硬编一个可能误导的说明。

## 错误码来源

BlueZ 的连接失败通过 `org.bluez.Error.Failed` 加一个 reason 字符串返回，
形如 `br-connection-create-socket`。reason 定义在 BlueZ 源码
`src/profile.c` / `profiles/audio/a2dp.c`，常见的就下面这几个。
"""

# BlueZ 连接失败 reason → 处置建议 key
#
# key 命名规则：`err.<reason 的下划线形式>`
# 前端用 `t(key)` 取文案，所以这里**只放映射，不放文案**。
_REASON_MAP = {
    # 对端拒绝/资源不足：最常见，通常是手机端缓存了坏的服务记录
    "br-connection-create-socket": "err.createSocket",
    "br-connection-unknown": "err.unknown",
    "br-connection-not-supported": "err.notSupported",
    "br-connection-busy": "err.busy",
    "br-connection-timeout": "err.timeout",
    "br-connection-refused": "err.refused",
    "br-connection-already-connected": "err.alreadyConnected",
    "br-connection-page-timeout": "err.pageTimeout",
    "br-connection-profile-unavailable": "err.profileUnavailable",
    "br-connection-adapter-not-powered": "err.adapterOff",
}

# A2DP 编码器协商失败（不在 reason 里，是 bluetoothd 的日志文本）
_SEP_MARKERS = ("unable to select sep", "not compatible", "no matching sep")

# WirePlumber / PipeWire 侧的失败
_WP_MARKERS = (
    ("device or resource busy", "err.audioBusy"),
    ("no such entity", "err.noProfile"),
)


def classify(error_text):
    """把一段错误文本归类成 i18n key（认不出就返回 None）。

    参数是原始错误字符串（可能包含 bluetoothctl 的多行输出）。
    返回形如 `"err.createSocket"` 的 key，或 None 表示「不认识」。

    ⚠️ 顺序很重要：先匹配**具体的** reason，再匹配泛化的关键词。
       否则 `br-connection-unknown` 会被更宽的规则先吃掉。
    """
    low = (error_text or "").lower()
    if not low:
        return None

    # 1. 精确匹配 BlueZ reason（最长优先，避免 create-socket 被 unknown 抢）
    for reason in sorted(_REASON_MAP, key=len, reverse=True):
        if reason in low:
            return _REASON_MAP[reason]

    # 2. A2DP 编码器协商失败
    for marker in _SEP_MARKERS:
        if marker in low:
            return "err.sepFailed"

    # 3. WirePlumber / PipeWire
    for marker, key in _WP_MARKERS:
        if marker in low:
            return key

    return None


def hint_for(error_text):
    """返回 (code, i18n_key)；认不出时 code 为 None。

    `code` 是给前端判断用的短标识（也便于日志排查），
    `i18n_key` 是给 `t()` 用的文案 key。
    """
    key = classify(error_text)
    if key is None:
        return None, None
    # 从 key 反推一个短 code，例如 err.createSocket -> createSocket
    code = key.split(".", 1)[1] if "." in key else key
    return code, key
