"""
均衡器：用 PipeWire 的 `libpipewire-module-filter-chain` 给 Deck 喇叭做 EQ。

为什么做这个
-----------
调研确认 **Decky 生态里没有任何 EasyEffects 包装**（GitHub 搜索 0 结果），
而 Deck 自带喇叭与便宜的蓝牙音箱频响都不怎么样 —— EQ 是感知提升最大的一项。

为什么不用 EasyEffects
---------------------
- 它是 flatpak，需要用户手动装 + 手动常驻（flatpak 版没配自动启动的 dbus service）
- 依赖一大堆 LSP / Calf / ZamAudio 插件
- 对「只想调个低音」的用户来说太重

这里用 PipeWire **内置**的 `param_eq`（builtin 类型，不依赖任何外部插件），
纯配置文件，随 PipeWire 启动自动加载。

实现方式
--------
在 `~/.config/pipewire/pipewire.conf.d/` 放一个 conf，创建一个虚拟 sink，
虚拟 sink 内部跑 param_eq，输出接到真实扬声器。

⚠️ 关键约束：`param_eq` 的 `filters` 数组里 `type` 要填 **biquad 标签**
（`bq_peaking` / `bq_lowshelf` / `bq_highshelf`），不是 AutoEQ 的 `PK` / `LSC` / `HSC`。
两者要转换，见 `autoeq_to_filters()`。
"""

import os
import re

from bt import BtError

EQ_CONF_NAME = "60-bt-speaker-eq.conf"

# 预设：每条是 (type, freq, gain, q)
#
# ⚠️ label/desc 存 i18n key 而非文案 —— 文案由前端按当前语言翻译。
# 真机反馈「切英文后 EQ 预设还是中文」就是这个原因。
# type 用 PipeWire 的 biquad 标签
PRESETS = {
    "flat": {
        "label_key": "eq.flat",
        "desc_key": "eq.flatDesc",
        "filters": [],
    },
    "bass": {
        "label_key": "eq.bass",
        "desc_key": "eq.bassDesc",
        "filters": [
            ("bq_lowshelf", 105.0, 5.5, 0.70),
            ("bq_peaking", 220.0, -1.5, 1.00),
            ("bq_peaking", 900.0, 0.8, 1.20),
        ],
    },
    "vocal": {
        "label_key": "eq.vocal",
        "desc_key": "eq.vocalDesc",
        "filters": [
            ("bq_highpass", 70.0, 0.0, 0.70),
            ("bq_peaking", 260.0, -2.5, 1.00),
            ("bq_peaking", 2400.0, 3.0, 1.00),
            ("bq_peaking", 5200.0, 1.5, 1.20),
        ],
    },
    "bright": {
        "label_key": "eq.bright",
        "desc_key": "eq.brightDesc",
        "filters": [
            ("bq_peaking", 3200.0, 2.0, 0.90),
            ("bq_highshelf", 8000.0, 3.0, 0.70),
            ("bq_peaking", 400.0, -1.0, 1.10),
        ],
    },
    "loudness": {
        "label_key": "eq.loudness",
        "desc_key": "eq.loudnessDesc",
        "filters": [
            ("bq_lowshelf", 120.0, 7.0, 0.65),
            ("bq_highshelf", 6500.0, 4.0, 0.70),
            ("bq_peaking", 1000.0, -1.5, 1.00),
        ],
    },
}

DEFAULT_PRESET = "flat"


def preset_list():
    """给前端用的预设清单。

    ⚠️ v3.9.0：新增 `curve` 字段 —— 供前端画迷你频响曲线。

    为什么要把曲线数据传给前端，而不是前端硬编码：
    --------------------------------------------------
    前端硬编码等于把 `PRESETS` 抄一份到 TypeScript 里，两处会漂移
    （改了 EQ 却忘了改前端图）。而且 `custom`（AutoEQ 导入）的曲线是
    运行时才知道的，硬编码根本画不出来。

    `curve` 的形状：`[[freq, gain], ...]`，按频率升序。
    - `flat` 返回空数组（前端据此画一条直线）
    - `custom` 由调用方传入实际解析出的 filters

    只传 (freq, gain) 两个数，不传 type/q —— 迷你曲线只有 5~10 段、
    几十像素高，画不出 Q 值的宽窄，传了也是浪费。
    """
    return [
        {
            "key": k,
            "label_key": v["label_key"],
            "desc_key": v["desc_key"],
            "bands": len(v["filters"]),
            # ⚠️ 必须按频率排序：`PRESETS` 里的 filters 是按「设计意图」排的
            # （如 bright 先写 3200 再写 8000 再写 400），前端画折线会连成
            # 来回折返的乱线。`curve_of()` 内部已排序，这里统一走它。
            "curve": curve_of(v["filters"]),
        }
        for k, v in PRESETS.items()
    ]


def curve_of(filters):
    """从任意 filters 列表提取 `[[freq, gain], ...]`（给 custom 预设用）。

    为什么单独一个函数而不是在 `preset_list` 里内联：
    `custom` 的 filters 来自 AutoEQ 文件解析，不在 `PRESETS` 表里，
    调用点不同。抽出来两边共用同一套提取逻辑，避免形状不一致。
    """
    out = []
    for item in (filters or []):
        try:
            _typ, freq, gain, _q = item
            out.append([float(freq), float(gain)])
        except (TypeError, ValueError):
            continue
    out.sort(key=lambda x: x[0])
    return out


# 从已写入的 filter-chain 配置里反向提取 filters。
#
# 为什么需要反向解析：
# ------------------
# `custom` 预设（AutoEQ 导入）的 filters 只存在于写好的配置文件里 ——
# 导入时的原始解析结果没有持久化到 settings。要让前端画出这条曲线，
# 只能把配置文件读回来解析。
#
# 匹配 `build_filters_block()` 写出的格式：
#     { type = bq_peaking freq = 105 gain = 5.5 q = 0.7 }
_FILTER_RE = re.compile(
    r"\{\s*type\s*=\s*(\S+)\s+freq\s*=\s*([-\d.]+)\s+gain\s*=\s*([-\d.]+)\s+q\s*=\s*([-\d.]+)\s*\}")


def parse_conf_filters(text):
    """从 filter-chain 配置文本里反向解析出 filters 列表。

    返回 `[(type, freq, gain, q), ...]`，解析失败的条目跳过。
    """
    out = []
    for m in _FILTER_RE.finditer(text or ""):
        typ, freq, gain, q = m.groups()
        try:
            out.append((typ, float(freq), float(gain), float(q)))
        except (TypeError, ValueError):
            continue
    return out


def read_conf_curve(path=None):
    """读已写入的 EQ 配置，返回它的曲线 `[[freq, gain], ...]`。

    读不到文件 / 解析失败时返回空列表（前端会画一条直线，不会崩）。
    """
    p = path or EqConfig.conf_path()
    try:
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return []
    return curve_of(parse_conf_filters(text))


def _fmt(v):
    """格式化浮点数，避免 105.0 写成 105.00000000001。"""
    return ("%.3f" % float(v)).rstrip("0").rstrip(".")


def build_filters_block(filters):
    """把 (type, freq, gain, q) 列表转成 filter-chain 的 filters 数组文本。"""
    if not filters:
        return ""
    lines = []
    for typ, freq, gain, q in filters:
        lines.append(
            '            { type = %s freq = %s gain = %s q = %s }'
            % (typ, _fmt(freq), _fmt(gain), _fmt(q))
        )
    return "          filters = [\n" + ",\n".join(lines) + "\n          ]\n"


def build_conf(preset_key, target_sink_name="auto"):
    """生成 PipeWire filter-chain 配置文本。

    结构：虚拟 sink（应用往这里输出） -> param_eq -> clamp -> 真实扬声器。

    ⚠️ 为什么末尾要加 `clamp`？
    软件增益或 EQ 提升都可能让信号超过 0 dBFS，超过就削波，听感是**爆音/破音**。
    `clamp` 是 PipeWire 内置的零延迟硬限幅器，把样本钳在 [-1.0, 1.0]，
    能挡住「增益过头」造成的爆音。它不改变正常电平（不超限就不动作）。
    """
    # 未知预设统一回退到 flat，注释里也要写回退后的真实值
    resolved = preset_key if preset_key in PRESETS else DEFAULT_PRESET
    preset = PRESETS[resolved]
    filters = preset["filters"]
    block = build_filters_block(filters)

    # 平直模式不写 filters，但仍保留节点（这样切预设不用改设备）
    if not block:
        block = "          filters = [ ]\n"

    return """# Generated by the "Bluetooth Speaker" Decky plugin — equalizer
# 由「蓝牙音箱」Decky 插件生成 —— 均衡器
# Path / 位置: ~/.config/pipewire/pipewire.conf.d/{name}
# Preset: {preset}
# Delete this file and restart PipeWire to restore defaults.
# 删除本文件并重启 PipeWire 即可恢复原状。
#
# Signal chain / 信号链: input L/R -> param_eq -> clamp L/R -> output
# `clamp` is a zero-latency hard limiter (clamped to +/-1.0) that prevents
# clipping from excessive gain/EQ.
# clamp 是零延迟硬限幅（钳在 ±1.0），挡住增益/EQ 过头造成的爆音。

context.modules = [
  {{ name = libpipewire-module-filter-chain
    args = {{
      node.description = "Deck 均衡器（{preset}）"
      media.name       = "Deck EQ"
      filter.graph = {{
        nodes = [
          {{
            type  = builtin
            name  = eq
            label = param_eq
            config = {{
{block}            }}
          }}
          {{
            type  = builtin
            name  = clamp_l
            label = clamp
          }}
          {{
            type  = builtin
            name  = clamp_r
            label = clamp
          }}
        ]
        links = [
          {{ output = "eq:Out 1" input = "clamp_l:In" }}
          {{ output = "eq:Out 2" input = "clamp_r:In" }}
        ]
        inputs  = [ "eq:In 1" "eq:In 2" ]
        outputs = [ "clamp_l:Out" "clamp_r:Out" ]
      }}
      capture.props = {{
        node.name      = "effect_input.bt_speaker_eq"
        media.class    = Audio/Sink
        audio.channels = 2
        audio.position = [ FL FR ]
      }}
      playback.props = {{
        node.name      = "effect_output.bt_speaker_eq"
        node.passive   = true
        audio.channels = 2
        audio.position = [ FL FR ]
      }}
    }}
  }}
]
""".format(name=EQ_CONF_NAME, preset=resolved, block=block)


# ---------------------------------------------------------------------------
# AutoEQ / Squiglink 导入
# ---------------------------------------------------------------------------
_AUTOEQ_LINE = re.compile(
    r"Filter\s+(\d+):\s+(ON|OFF)\s+(PK|LSC|HSC|LPQ|HPQ|BP)\s+Fc\s+([0-9.]+)\s*Hz"
    r"\s+Gain\s+(-?[0-9.]+)\s*dB\s+Q\s+([0-9.]+)",
    re.I,
)
_PREAMP_LINE = re.compile(r"Preamp:\s*(-?[0-9.]+)\s*dB", re.I)

# AutoEQ 的滤波器类型 -> PipeWire biquad 标签
_TYPE_MAP = {
    "PK": "bq_peaking",
    "LSC": "bq_lowshelf",
    "HSC": "bq_highshelf",
    "LPQ": "bq_lowpass",
    "HPQ": "bq_highpass",
    "BP": "bq_bandpass",
}


def autoeq_to_filters(text):
    """解析 AutoEQ / Squiglink 的 ParametricEQ.txt 文本。

    返回 {'preamp': float, 'filters': [(type, freq, gain, q), ...], 'skipped': int}

    格式样例：
        Preamp: -6.8 dB
        Filter 1: ON PK Fc 21 Hz Gain 6.7 dB Q 1.100
        Filter 2: ON LSC Fc 85 Hz Gain 6.9 dB Q 3.000
    """
    if not text:
        return {"preamp": 0.0, "filters": [], "skipped": 0}

    preamp = 0.0
    m = _PREAMP_LINE.search(text)
    if m:
        try:
            preamp = float(m.group(1))
        except ValueError:
            preamp = 0.0

    filters = []
    skipped = 0
    for line in text.splitlines():
        if "Filter" not in line:
            continue
        fm = _AUTOEQ_LINE.search(line)
        if not fm:
            # 行里提到 Filter 但格式不匹配 —— 计入跳过，便于前端提示
            if line.strip():
                skipped += 1
            continue
        _idx, onoff, typ, freq, gain, q = fm.groups()
        if onoff.upper() != "ON":
            continue
        mapped = _TYPE_MAP.get(typ.upper())
        if not mapped:
            skipped += 1
            continue
        try:
            filters.append((mapped, float(freq), float(gain), float(q)))
        except ValueError:
            skipped += 1

    return {"preamp": preamp, "filters": filters, "skipped": skipped}


# ---------------------------------------------------------------------------
# 配置管理
# ---------------------------------------------------------------------------
class EqConfig:
    """管理 EQ 的 PipeWire 配置文件。"""

    def __init__(self, log=None):
        self._log = log or (lambda *_: None)

    @staticmethod
    def conf_dir():
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
        return os.path.join(base, "pipewire", "pipewire.conf.d")

    @classmethod
    def conf_path(cls):
        return os.path.join(cls.conf_dir(), EQ_CONF_NAME)

    @classmethod
    def installed(cls):
        try:
            return os.path.isfile(cls.conf_path())
        except Exception:
            return False

    def apply(self, preset_key=DEFAULT_PRESET):
        """应用 EQ 预设。

        ⚠️ 「平直」模式**直接删除配置文件**，不创建虚拟 sink。
        早期版本即使平直也挂一个空的 filter-chain 节点，导致所有音频多绕一级
        虚拟设备，音量和音质都受影响（真机反馈「声音偏小」）。
        """
        path = self.conf_path()

        # 平直 = 不需要 EQ，直接移除节点
        if preset_key == "flat":
            try:
                if os.path.exists(path):
                    os.remove(path)
                    self._log("Flat preset: removed the EQ node (no virtual sink is created)")
            except Exception as e:  # noqa: BLE001
                raise BtError("Failed to remove the EQ config: %s" % e)
            return path

        try:
            os.makedirs(self.conf_dir(), exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(build_conf(preset_key))
            os.replace(tmp, path)
        except Exception as e:  # noqa: BLE001
            raise BtError("Failed to write the EQ config: %s" % e)
        self._log("Wrote the EQ config (%s): %s" % (preset_key, path))
        return path

    def apply_custom(self, filters, label="Custom"):
        """用自定义滤波器列表写配置（AutoEQ 导入用）。"""
        path = self.conf_path()
        block = build_filters_block(filters) or "          filters = [ ]\n"
        text = build_conf("flat")  # 拿模板骨架
        # 替换 filters 块
        text = re.sub(
            r"          filters = \[[^\]]*\]\n",
            block,
            text,
            count=1,
        )
        text = text.replace("Flat (off)", label).replace("Preset: flat", "Preset: custom")
        try:
            os.makedirs(self.conf_dir(), exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(text)
            os.replace(tmp, path)
        except Exception as e:  # noqa: BLE001
            raise BtError("Failed to write the custom EQ: %s" % e)
        self._log("Wrote the custom EQ (%d bands): %s" % (len(filters), path))
        return path

    def remove(self):
        path = self.conf_path()
        try:
            if os.path.exists(path):
                os.remove(path)
                self._log("Removed the EQ config: %s" % path)
        except Exception as e:  # noqa: BLE001
            raise BtError("Failed to delete the EQ config: %s" % e)
        return True

    def current_preset(self):
        """从现有配置里反推用的是哪个预设（尽力而为）。"""
        path = self.conf_path()
        if not os.path.exists(path):
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                text = f.read()
        except Exception:
            return None
        # 兼容两种注释格式：
        #   新版（中英双语）: "Preset / 预设: bass"
        #   旧版（纯中文）   : "预设：bass"
        m = re.search(r"(?:Preset)[:：]\s*(\w+)", text)
        if m and m.group(1) in PRESETS:
            return m.group(1)
        if "Custom" in text or "custom" in text.lower():
            return "custom"
        return None
