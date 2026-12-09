# A2DP sink 缺失问题的调查记录（v3.9.2 后续）

## 当前已确认的事实

### 1. 连接稳定性：已解决

`bluez5.roles = "[ a2dp_sink ]"`（单 sink，不带 `a2dp_source`）是唯一能稳定
连接的配置。三组对照：

| roles | 连接结果 |
|---|---|
| `[ a2dp_sink ]` | ✅ 成功，transport=1，稳定 30 秒以上 |
| `[ a2dp_sink a2dp_source ]` | ❌ `br-connection-create-socket` |
| `[ a2dp_sink a2dp_source hfp_ag ]` | ❌ `br-connection-create-socket` |
| **完全无插件配置** | ❌ `br-connection-create-socket` |

最后一行很重要：**没有插件配置连都连不上**，说明插件写入的配置是必需的，
不是可有可无的优化。

### 2. 方向：双方都正确

- PC 侧 3 个 SEP 全是 `0000110a`（Audio Source）—— PC 发送音频 ✅
- Deck 侧注册的是 `/MediaEndpoint/A2DPSink/{aac,sbc}` —— Deck 接收音频 ✅

方向没有搞反。

### 3. transport：能建立，但状态是 idle

```
/org/bluez/hci0/dev_14_F6_D8_33_D4_42/sep55/fd0
  Codec = y 2          (AAC)
  State = s "idle"     ← 不是 active
  Volume = q 127
  Delay = q 1630
```

之前有一次观察到 `State = "active"`，那时 `pactl` 里也是 `sinks: 0`。

### 4. 蓝牙卡的 profile 列表只有两项

```
off:            关                                (sinks: 0, sources: 0)
audio-gateway:  音频网关 (A2DP 信源 或 HSP/HFP 网关) (sinks: 0, sources: 0)
Active Profile: audio-gateway
```

**没有 `a2dp-sink` 这一项。** 注意这不是「选错了 profile」，而是这个 profile
根本没出现在列表里。

PipeWire 的 spa 库里有这些 profile 名字：

```
a2dp-sink          -> "High Fidelity Playback (A2DP Sink, codec %s)"
a2dp-source        -> "High Fidelity ..."
a2dp-duplex        -> "High Fidelity Duplex (A2DP Source/Sink, codec %s)"
audio-gateway      -> "Audio Gateway (A2DP Source & HSP/HFP AG)"
```

`audio-gateway` 的描述是 **`A2DP Source & HSP/HFP AG`** —— 说明 PipeWire
认为这个设备只能当 source / 网关，所以不提供 sink profile。

## 已排除的假设（逐个实验过）

| 假设 | 实验 | 结果 |
|---|---|---|
| `hfp_ag` 干扰 | roles 去掉 hfp_ag | 仍只有 audio-gateway |
| `a2dp_source` 干扰 | roles 只留 a2dp_sink | 连接稳定了，但 sink 仍 0 |
| `hw-volume` 配置干扰 | 完全移除 hw-volume 行 | sink 仍 0 |
| `bluez5.codecs` 限制 | 移除 55-bt-speaker-quality.conf | sink 仍 0 |
| 延迟配置干扰 | 移除 70-bt-speaker-latency.conf | sink 仍 0 |
| 最小配置 | 只留 `roles` 一行 | sink 仍 0 |
| 插件配置写错 | 完全移除所有配置 | 连都连不上（配置是必需的）|

**结论：sink 缺失与插件配置无关。**

## 当前最可能的解释（待验证）

`transport` 的 `State` 一直是 `idle`，而 PipeWire 的 A2DP sink 节点
（`bluez_input.*`）可能是**按需创建**的 —— 只有对端真的开始推流时才创建。

`pw-dump` 里没有任何 `bluez_input` 节点，`pactl` 里没有蓝牙 sink，
两者一致，都指向「还没有音频流进来」。

所以下一步的验证需要**在 PC 上真的播放音频**，然后立刻观察：

```bash
# PC 开始播放后立刻执行
busctl --system get-property org.bluez \
  /org/bluez/hci0/dev_14_F6_D8_33_D4_42/sep55/fd0 \
  org.bluez.MediaTransport1 State      # 期望变成 "active"

pactl list short sinks | grep bluez    # 期望出现蓝牙 sink
pw-dump | grep -c bluez_input          # 期望 > 0
```

## 如果播放时 transport 变成 active 但 sink 仍不出现

那就说明 PipeWire 确实没有为这个对端生成 sink profile，方向要转向：

1. `device.form_factor = "unknown"` —— PC 上报的 form factor 是 unknown，
   PipeWire 可能因此不给 sink profile
2. `api.bluez5.class = "0x2e410c"` —— 这个 class 的 minor device class
   可能被 PipeWire 判成「网关」
3. PipeWire 的 `bluez5.enable-msbc` / `bluez5.enable-hw-volume` 等开关

## 给用户的测试步骤

1. PC 连上 Deck（蓝牙设置里配对）
2. **在 PC 上真的播放一段音频**（音乐、视频都行）
3. 观察 Deck 扬声器有没有声音
4. 如果没有，请告诉我 —— 我会在那一刻抓取 transport 状态

「连上」和「有声音」是两件事，现在只解决了前者。
