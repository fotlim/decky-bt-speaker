# A2DP sink 缺失问题的调查记录

> 状态：**未解决**。连接稳定性已修复，但蓝牙 sink 节点始终不出现。
> 最后更新：2026-12-09

## 当前已确认的事实

### 1. 连接稳定性：已解决（v3.9.2）

`bluez5.roles = "[ a2dp_sink ]"`（单 sink，不带 `a2dp_source`）是唯一能稳定
连接的配置。四组对照：

| roles | 连接结果 |
|---|---|
| `[ a2dp_sink ]` | ✅ 成功，transport=1，稳定 30 秒以上 |
| `[ a2dp_sink a2dp_source ]` | ❌ `br-connection-create-socket` |
| `[ a2dp_sink a2dp_source hfp_ag ]` | ❌ `br-connection-create-socket` |
| **完全无插件配置** | ❌ `br-connection-create-socket` |

最后一行很重要：**没有插件配置连都连不上**，说明插件写入的配置是必需的。

### 2. 方向：双方都正确

- PC 侧 3 个 SEP 全是 `0000110a`（Audio Source）—— PC 发送音频 ✅
- Deck 侧注册的是 `/MediaEndpoint/A2DPSink/{aac,sbc}` —— Deck 接收音频 ✅

方向没有搞反。

### 3. transport 能建立，但状态恒为 idle

```
/org/bluez/hci0/dev_14_F6_D8_33_D4_42/sep55/fd0
  Codec = y 2          (AAC)
  State = s "idle"     ← 60 秒监控里始终是 idle，没有变成 active
  Volume = q 127
  Delay = q 1630
```

（早期有一次观察到 `active`，但那时 `pactl` 里也是 `sinks: 0`。）

### 4. 蓝牙卡的 profile 列表只有两项

```
off:            关                                (sinks: 0, sources: 0)
audio-gateway:  音频网关 (A2DP 信源 或 HSP/HFP 网关) (sinks: 0, sources: 0)
Active Profile: audio-gateway
```

**没有 `a2dp-sink` 这一项。** 强制设置会返回 `No such entity`：

```
pactl set-card-profile bluez_card.XX a2dp-sink      -> No such entity
pactl set-card-profile bluez_card.XX a2dp-sink-sbc  -> No such entity
pactl set-card-profile bluez_card.XX a2dp_sink      -> No such entity
```

### 5. `bluez5.profile = "off"` 与 `pactl` 的显示矛盾

```
wpctl inspect 100
    bluez5.profile = "off"        ← PipeWire 内部认为没有激活任何 profile
    device.form-factor = "unknown"
    api.bluez5.icon = "computer"

pactl list cards
    Active Profile: audio-gateway  ← 但 pactl 显示这个
```

两者不一致，说明 profile 切换实际上失败了。

### 6. PipeWire 的 spa 库里有 `a2dp-sink` 这个 profile

```
/usr/lib/spa-0.2/bluez5/libspa-bluez5.so
  a2dp-sink          -> "High Fidelity Playback (A2DP Sink, codec %s)"
  a2dp-source        -> ...
  a2dp-duplex        -> "High Fidelity Duplex (A2DP Source/Sink, codec %s)"
  audio-gateway      -> "Audio Gateway (A2DP Source & HSP/HFP AG)"
```

`audio-gateway` 的描述是 **`A2DP Source & HSP/HFP AG`** —— PipeWire 认为这个
设备只能当 source / 网关，所以不提供 sink profile。

`device.form-factor` 的合法值：`unknown` / `headset` / `hands-free` /
`microphone` / `speaker` / `loudspeaker` / `headphones` / `portable` / `hifi`。

## 已排除的假设（九个，全部实验过）

| # | 假设 | 实验 | 结果 |
|---|---|---|---|
| 1 | `hfp_ag` 干扰 | roles 去掉 hfp_ag | 仍只有 audio-gateway |
| 2 | `a2dp_source` 干扰 | roles 只留 a2dp_sink | 连接稳定了，sink 仍 0 |
| 3 | `hw-volume` 配置干扰 | 完全移除 hw-volume 行 | sink 仍 0 |
| 4 | `bluez5.codecs` 限制 | 移除 55-bt-speaker-quality.conf | sink 仍 0 |
| 5 | 延迟配置干扰 | 移除 70-bt-speaker-latency.conf | sink 仍 0 |
| 6 | 最小配置 | 只留 `roles` 一行 | sink 仍 0 |
| 7 | EQ 滤镜干扰 | 移除 pipewire.conf.d 里三个配置 | sink 仍 0 |
| 8 | `device.form-factor` | 规则强制改成 `speaker` | sink 仍 0 |
| 9 | Deck 的蓝牙 Class | 改成 `0x200414`（Loudspeaker）| sink 仍 0 |

反向对照：完全移除所有插件配置后，连都连不上（`br-connection-create-socket`）。

**结论：sink 缺失与插件配置无关，也与 Deck 自身的 Class 无关。**

## 当前最可能的解释

`transport State` 一直是 `idle`，而 PipeWire 的 A2DP sink 节点
（`bluez_input.*`）可能是**按需创建**的 —— 只有对端真的开始推流时才创建。

证据：
- `pw-dump` 里没有任何 `bluez_input` 节点
- `pactl` 里没有蓝牙 sink
- `api.bluez5.transport` 属性不存在（没有节点持有 transport）
- 60 秒监控里 transport 始终 idle

60 秒监控期间我请用户播放音频，transport 仍是 idle —— 说明 **PC 侧没有把
音频路由到 Deck**。

## 下一步要验证的方向

### A. 确认 PC 是否真的在推流（最关键，需要用户配合）

在 PC 的「声音设置」里检查：
1. 输出设备列表里**有没有** Deck（LIBERTYLIN / Steam Deck）
2. 如果有，**手动选中它**，然后播放音频

PC 不会自动把音频切到一台「电脑」类设备上 —— 即使 Deck 声明了 A2DP sink
能力，也需要用户手动选。

### B. 如果 PC 侧选了 Deck 但 transport 仍 idle

那问题在 BlueZ 的 AVDTP 协商。要抓的是：
- `transport State` 是否变成 `active`
- `bluez5.profile` 是否从 `off` 变成 `a2dp-sink`
- PipeWire 是否创建了 `bluez_input.*` 节点

### C. 如果 transport 变 active 但 sink 仍不出现

方向转向 PipeWire 的 profile 生成逻辑：
- `device.form-factor = unknown` 是否阻止 sink profile 生成
- 需要看 PipeWire 源码里 `bluez5-device.c` 的 profile 表构建条件

## 给用户的测试步骤

1. PC 连上 Deck（蓝牙设置里配对）
2. **打开 PC 的声音设置，看输出设备列表里有没有 Deck**
3. 如果有，**手动选中它**
4. 播放音频
5. 告诉我：
   - PC 的输出设备列表里有没有 Deck？
   - 选中后 Deck 扬声器有没有声音？

「连上」和「有声音」是两件事，现在只解决了前者。

## 决定性证据（2026-12-09 20:30）

`pw-dump` 显示这台设备**只有一个 profile**：

```
设备 id: 34
  profile: {
    'index': 65536,
    'name': 'audio-gateway',
    'description': '音频网关 (A2DP 信源 或 HSP/HFP 网关)',
    'available': 'yes',
    'priority': 256,
    'save': False
  }
```

**PipeWire 只生成了 `audio-gateway`，根本没有生成 `a2dp-sink` 这一项。**

这不是「profile 选错了」，而是「profile 没被创建」。所以：

- `pactl set-card-profile ... a2dp-sink` -> `No such entity`（因为不存在）
- `wpctl set-profile 100 1` -> 无效（1 对应的就是 audio-gateway）
- `pw-cli set-param ... device.profile.name` -> 不支持

**在 PipeWire 的 bluez5 插件枚举设备的那一刻，它就已经判定这台设备只能当
source / 网关，之后无论怎么设都改不了。**

## 为什么 PipeWire 会这样判定

设备属性里：

```
api.bluez5.icon = "computer"
api.bluez5.class = "0x2e410c"      (major device = Computer, minor = Laptop)
device.form-factor = "unknown"
```

而 PipeWire 的 bluez5 插件是**按对端设备上报的能力**构建 profile 表的。
PC 上报的 3 个 SEP 全是 `Audio Source`（`0000110a`），没有 `Audio Sink`。

这意味着：**在 PC 的 A2DP 能力表里，它只声明了「我能发送音频」，没有声明
「我能接收音频」**。PipeWire 因此认为这个对端只适合当 source，于是只给
`audio-gateway`（A2DP Source & HSP/HFP AG）。

换句话说：**Deck 的 sink 能力是有的（注册了 A2DPSink 端点），但 PipeWire
因为对端没声明 sink 能力，就不生成 sink profile。**

这是一个 PipeWire 的设计选择：一个 profile 需要双方都具备对应角色才可用。

## 这条线索指向的根因

问题可能不在 Deck，而在 **PC 侧蓝牙栈上报的能力**。Windows 的蓝牙 A2DP
通常同时声明 source 和 sink（这样它才能连耳机也能连音箱）。

但这里 PC 只上报了 3 个 Audio Source SEP，没有 Audio Sink SEP。

可能的原因：
1. PC 侧确实不支持 A2DP sink（少见，Windows 一般支持）
2. PC 连 Deck 时因为某种原因只协商了 source 方向
3. BlueZ 缓存了对端旧的能力记录

第 3 点值得试：**清除 BlueZ 对该设备的缓存**（`/var/lib/bluetooth/<adapter>/<device>/`），
然后重新配对，让 PC 重新上报完整能力。

## 根本原因（2026-12-09 20:35，已确认）

矛盾的双方数据摆在一起就清楚了：

```
PC 的 UUIDs（设备能力声明）:
    0000110a  Audio Source   ← 我能发送音频
    0000110b  Audio Sink     ← 我也能接收音频

PC 实际注册的 SEP（Stream End Point）:
    sep52  UUID = 0000110a   Audio Source
    sep54  UUID = 0000110a   Audio Source
    sep55  UUID = 0000110a   Audio Source
    ↑ 三个全是 source，没有一个是 sink
```

**PC 声明了自己有 Audio Sink 能力，但一个 sink 端点都没注册。**

而 PipeWire 的 bluez5 插件是按 **SEP 端点**（不是 UUIDs）来构建 profile
表的。它看到对端只有 source 方向的端点，就判定这台设备是
「A2DP Source & HSP/HFP AG」，于是只生成 `audio-gateway` 一个 profile。

Deck 侧的一切都是对的：
- 注册了 `/MediaEndpoint/A2DPSink/{aac,sbc}`
- roles 只声明 `a2dp_sink`
- transport 能建立（`sep55/fd0`，AAC）

**问题在 PC 侧：Windows 的蓝牙栈声明了 sink 能力却没注册 sink 端点。**

## 为什么这会表现为「不出声」

PipeWire 没有 sink profile → 没有 `bluez_input` 节点 → 即使 transport
建立、即使 PC 推流，音频也没有落地的节点可以播放。

`transport State` 一直是 `idle` 也是同一个原因：没有节点消费它，BlueZ
就不会激活它。

## 下一步该做什么

### 选项 A：换一个对端验证（最直接的判断）

用**手机**（之前测过，能正常出 AAC 音频）连 Deck，看是否出现 sink。

- 如果手机连上就有 sink → 确认是这台 PC 的问题，插件侧无需再改
- 如果手机连上也没 sink → 问题在 Deck/PipeWire 侧，继续查

这是区分「对端问题」和「本机问题」的关键实验，成本最低。

### 选项 B：在 PC 侧排查为什么没注册 sink 端点

Windows 的 A2DP sink 端点通常在「设备作为音频接收器」时才注册。
可能需要在 PC 的「蓝牙和设备」设置里把 Deck 添加为「音频设备」，
或者 PC 的蓝牙驱动不支持同时做 source + sink。

### 选项 C：让 PipeWire 忽略对端 SEP 限制（不推荐）

理论上可以改 PipeWire 的 profile 构建逻辑，但那是上游代码，
插件不该碰。

## 这一轮排除的九个假设（记录在此，避免重复劳动）

| # | 假设 | 实验 | 结果 |
|---|---|---|---|
| 1 | `hfp_ag` 干扰 | roles 去掉 hfp_ag | 仍只有 audio-gateway |
| 2 | `a2dp_source` 干扰 | roles 只留 a2dp_sink | 连接稳定了，sink 仍 0 |
| 3 | `hw-volume` 配置干扰 | 完全移除 hw-volume 行 | sink 仍 0 |
| 4 | `bluez5.codecs` 限制 | 移除 55-bt-speaker-quality.conf | sink 仍 0 |
| 5 | 延迟配置干扰 | 移除 70-bt-speaker-latency.conf | sink 仍 0 |
| 6 | 最小配置 | 只留 `roles` 一行 | sink 仍 0 |
| 7 | EQ 滤镜干扰 | 移除 pipewire.conf.d 三个配置 | sink 仍 0 |
| 8 | `device.form-factor` | 规则强制改成 `speaker` | sink 仍 0 |
| 9 | Deck 的蓝牙 Class | 改成 `0x200414` Loudspeaker | sink 仍 0 |

外加三种 profile 设置方式全部无效：

```
pactl set-card-profile ... a2dp-sink     -> No such entity
wpctl set-profile 100 1                  -> 无效（1 就是 audio-gateway）
pw-cli set-param ... device.profile.name -> set-param not implemented
```

原因都一样：**profile 在设备枚举时就只有一个，之后改不了。**

---

# 重大转折（2026-12-10）：根因不在对端，在 Deck 侧的 BlueZ

## 手机实验推翻了之前的结论

用手机（CC:42:10:8A:7D:42，之前能正常出 AAC 音频）连 Deck：

```
t=5s  | CC:42:10:8A:7D:42 + 14:F6:D8:33:D4:42 | transport=2 | 卡=2 | sink=0
...   全程一样
t=90s | CC:42:10:8A:7D:42 + 14:F6:D8:33:D4:42 | transport=2 | 卡=2 | sink=0
```

**两台设备都连上、都建立了 transport、都创建了卡，
但都没有 sink。**

这直接推翻了之前的结论（「问题在 PC 侧，PC 没注册 Audio Sink SEP」）。
因为手机不可能也恰好不注册 sink 端点 —— 手机之前能正常推音频给 Deck。

**问题在 Deck 侧。**

## 真正的根因：BlueZ 报 `Protocol not available`

BlueZ 日志里有一行之前一直被忽略的关键错误：

```
Dec 10 12:13:02 bluetoothd[944]: src/service.c:btd_service_connect()
    a2dp-sink profile connect failed for 14:F6:D8:33:D4:42: Protocol not available
```

时间线很清楚：

```
23:18:16  Endpoint registered: sender=:1.35 path=/MediaEndpoint/A2DPSink/aac    ← 我们注册成功
23:18:16  Endpoint registered: sender=:1.35 path=/MediaEndpoint/A2DPSink/sbc    ← 注册成功
12:13:02  btd_service_connect() a2dp-sink profile connect failed: Protocol not available
          ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^ ← 连接失败
12:13:04  /org/bluez/hci0/dev_14_F6_D8_33_D4_42/sep55/fd0: fd(28) ready        ← transport 仍建立了
```

**端点注册成功了，但 profile 连接失败。** 这是两回事。

## 为什么 `Protocol not available`

BlueZ 的 `a2dp-sink` profile 需要在 `bluetoothd` 里启用。而它的启用
条件是 **至少有一个注册的 A2DP sink 端点且该端点可用**。

我们注册了端点（`A2DPSink/aac` + `A2DPSink/sbc`），但仍报
`Protocol not available`。说明端点虽然注册，**但实际不可用**。

可能的原因（待验证）：

1. **编码器插件加载失败** —— `libspa-codec-bluez5-aac.so` / `-sbc.so`
   虽然存在，但可能因依赖缺失而无法 dlopen
2. **端点初始化失败** —— 注册时只传了 UUID，但能力（Capabilities）
   为空或非法
3. **端点状态不对** —— 被标记为不可用

## 下一步验证（按优先级）

### A. 直接查端点的 Capabilities

```bash
# 找到端点对象路径（它在 Deck 自己的 D-Bus 连接上，不在 ObjectManager 里）
busctl --system tree org.bluez | grep -i mediaendpoint

# 或直接问 BlueZ 内部：端点是否 available
busctl --system call org.bluez / org.freedesktop.DBus.ObjectManager GetManagedObjects
```

### B. 检查编码器插件能否加载

```bash
# 用 ldd 看依赖
ldd /usr/lib/x86_64-linux-gnu/spa-0.2/bluez5/libspa-codec-bluez5-aac.so 2>/dev/null || \
ldd /usr/lib/spa-0.2/bluez5/libspa-codec-bluez5-aac.so
```

### C. 看 PipeWire 是否报编码器错误

```bash
PIPEWIRE_DEBUG=4 wireplumber 2>&1 | grep -iE "codec|sbc|aac|dlopen|not available"
```

### D. 对比：不带插件配置时，Deck 作为普通设备能不能收音频

这是最重要的基线：如果**完全不装插件**时 Deck 也收不到音频，
那么 SteamOS 本身就不支持当 A2DP sink —— 插件也做不到。

但这个实验有风险：之前试过「完全无配置」导致连都连不上。

## 这一轮确定了什么

| 之前的结论 | 现在的结论 |
|---|---|
| 问题在 PC 侧（未注册 Audio Sink SEP） | ❌ **错的**，手机也不行 |
| 配置问题（roles 写错了） | ❌ 配置已验证写对（`[ a2dp_sink ]`） |
| PipeWire profile 构建逻辑 | ⚠️ 不是根本，是结果 |
| — | ✅ **BlueZ `a2dp-sink profile connect failed: Protocol not available`** |

## 一个方法论教训

昨天我根据「PC 的 UUIDs 有 0000110b 但 SEP 全是 0000110a」就得出
「问题在对端」的结论。这个推理本身是合理的，
**但我忸于做一个很便宜的对照实验（用手机连一次）。**

结果那个对照实验一做，结论立刻就翻了。

> **当一个结论把责任推给「别人」（对端、第三方、环境）时，
> 必须先做一次「同环境下另一个对端」的对照实验。**
> 否则很容易把自己的 bug 归因到别人身上。

这个对照实验成本只有「拿手机连一次」，却直接推翻了一个错误结论。
而错误结论如果带着上路，插件会带着一个真 bug 发布出去。

---

# 最终结论（2026-12-10 12:30）

## 手机实验：彻底推翻了「对端问题」的结论

用手机（CC:42:10:8A:7D:42，之前能正常推 AAC）连 Deck，90 秒监控：

```
t=5s  | CC:42:10:8A:7D:42 + 14:F6:D8:33:D4:42 | transport=2 | 卡=2 | sink=0
t=90s | CC:42:10:8A:7D:42 + 14:F6:D8:33:D4:42 | transport=2 | 卡=2 | sink=0
```

两台设备都连上、都建了 transport、都创建了卡，**都没有 sink**。

手机不可能也恰好不注册 sink 端点 —— 手机之前能正常推音频给 Deck。

**问题在 Deck 侧。昨天的结论是错的。**

## 真正的根因

BlueZ 日志：

```
bluetoothd: src/service.c:btd_service_connect()
    a2dp-sink profile connect failed for 14:F6:D8:33:D4:42: Protocol not available
```

时间线：

```
12:19:49  Endpoint registered: /MediaEndpoint/A2DPSink/aac    ← 注册成功
12:19:49  Endpoint registered: /MediaEndpoint/A2DPSink/sbc    ← 注册成功
12:20:28  a2dp-sink profile connect failed: Protocol not available  ← 连接失败
12:20:29  sep55/fd0: fd(28) ready                              ← transport 却建立了
```

**端点注册成功，但 profile 连接失败。**

结果：PipeWire 只能构建 `audio-gateway` profile（描述为「A2DP 信源
或 HSP/HFP 网关」），没有 `a2dp-sink`，因此没有 sink 节点。

## 这一轮排除了什么

| 假设 | 实验 | 结果 |
|---|---|---|
| 对端 PC 没注册 sink SEP | 手机连接 | ❌ 手机也不行，推翻 |
| 插件配置写错（roles） | 读实际文件 | ❌ 已是 `[ a2dp_sink ]` |
| 55/70 配置干扰 | 移走只留 50 | ❌ 仍是 audio-gateway |
| PipeWire EQ/resample 干扰 | 移走全部 PipeWire 配置 | ❌ 仍是 audio-gateway |
| 编码器插件缺依赖 | `ldd` 检查 | ❌ `libsbc.so.1` 已找到 |
| BlueZ 不支持 Audio Sink | 查 `Media1.SupportedUUIDs` | ❌ 含 `0000110b` |
| 端点未注册 | 查 BlueZ 日志 | ❌ `A2DPSink/aac` + `/sbc` 均已注册 |
| 系统配置未生效 | 改成只有 `a2dp_sink` | ✅ 生效了（卡变化）但仍无 sink |
| 完全无插件配置 | 移走所有配置 | ❌ **连都连不上**（`br-connection-create-socket`） |

## 已知的硬事实

```
PC sep52: UUID=0000110a  Codec=0    (SBC)
PC sep54: UUID=0000110a  Codec=255  (Vendor)
PC sep55: UUID=0000110a  Codec=2    (AAC)

全部是 Audio Source（0000110a），没有 Audio Sink 端点
```

但这不是问题的原因 —— PC 作为 source 推流给 Deck 的 sink，
这本来就是正确方向。问题在 Deck 侧的 `a2dp-sink` profile 连不上。

## 剩下的可能原因（未验证）

`Protocol not available`（`-ENOPROTOOPT`）在 BlueZ 里发生于
`btd_profile_connect()` 调用 profile 的 `connect()` 回调失败。

A2DP sink profile 的 `connect()` 会去找一个**可用的本地端点**。
端点已注册，但可能：

1. **端点能力（Capabilities）为空或非法** —— PipeWire 注册时传的
   `Capabilities` 属性可能不符合 BlueZ 期望
2. **端点被标记为不可用** —— 某个前置条件未满足
3. **SteamOS 的 BlueZ 补丁** —— SteamOS 可能对 a2dp-sink 做了限制

## 建议的下一步

### 最直接：查端点的 Capabilities

```bash
# 端点在 PipeWire 的 D-Bus 连接上，需要先找到 sender
busctl --system list | grep -E "^\S+\s+\S+\s+wireplumber"
# 然后用 introspect 看端点对象
busctl --system introspect org.bluez /MediaEndpoint/A2DPSink/sbc
```

### 对比验证：安装一个已知能当 sink 的工具

如果 `pulseaudio` 的 `module-bluetooth-display` 也不行，就能确认是
SteamOS 层面的限制，而不是 PipeWire 配置问题。

### 保底方案：如果 SteamOS 确实不支持

那么插件应该：

1. **如实告知用户**「当前 SteamOS 版本不支持作为音频接收端」
2. **不要伪装成功** —— 现在的 UI 显示「已连接」，但实际没声音
3. 把真实状态暴露到诊断页

## 一个必须记住的教训

昨天我根据「PC 的 UUIDs 有 0000110b 但 SEP 全是 0000110a」就得出
「问题在对端」的结论，并写进了文档和 commit message。

**那个推理听起来很有道理，但我漏了一个最便宜的对照实验：用另一台设备连一次。**

那个实验成本只有「拿手机连一次」，却直接推翻了结论。

> **当一个结论把责任推给「别人」（对端、第三方、环境）时，
> 必须先做一次「同环境下另一个对端」的对照实验。**

如果错误结论带着上路，插件会带着一个真 bug 发布出去，
而用户会被告知「这是你电脑的问题」。

---

# 最终定位（2026-12-10 12:40）：profile 名与 BlueZ 错误的完整证据链

## 证据一：`audio-gateway` 的原文就是 Source 方向

从 `pipewire.mo` 反解出 profile 描述的原文：

```
profile name: audio-gateway
gettext 原文: 'Audio Gateway (A2DP Source & HSP/HFP AG)'
中文译文: '音频网关 (A2DP 信源 或 HSP/HFP 网关)'
```

**原文明确写着 `A2DP Source`，没有 Sink。**

而 `a2dp-sink` profile 的原文是：

```
'High Fidelity Playback (A2DP Sink, codec %s)'
```

**这个 profile 根本没有出现在设备的 profile 列表里。**

## 证据二：sp a-bluez5 确实注册了 sink 端点

WirePlumber 启动日志（前台抓取）：

```
I spa.bluez5 [bluez5-dbus.c:6001:register_media_endpoint]:
    Registering DBus media endpoint: /MediaEndpoint/A2DPSink/aac
I spa.bluez5 [bluez5-dbus.c:6001:register_media_endpoint]:
    Registering DBus media endpoint: /MediaEndpoint/A2DPSink/sbc
I spa.bluez5 [bluez5-dbus.c:5862:object_manager_handler]:
    register media sink codec aac: /MediaEndpoint/A2DPSink/aac
I spa.bluez5 [bluez5-dbus.c:5862:object_manager_handler]:
    register media sink codec sbc: /MediaEndpoint/A2DPSink/sbc
```

**两个 sink 端点都注册成功了。**

## 证据三：设备支持 Audio Sink，也连上了

```
bluetoothctl info:
    Connected: yes
    UUID: Audio Source  (0000110a-...)
    UUID: Audio Sink    (0000110b-...)      ← 支持

busctl get-property ... Media1 SupportedUUIDs:
    as 2 "0000110a-..." "0000110b-..."       ← Deck 也支持
```

## 证据四：BlueZ 报 `Protocol not available`

```
bluetoothd: src/service.c:btd_service_connect()
    a2dp-sink profile connect failed for 14:F6:D8:33:D4:42: Protocol not available

bluetoothd: /org/bluez/hci0/dev_14_F6_D8_33_D4_42/sep55/fd0: fd(28) ready
```

**端点已注册、设备已连接、双方都支持 0000110b，但 profile 连接失败。**

## 证据五：强制连接也失败

```bash
busctl call org.bluez /org/bluez/hci0/dev_...     org.bluez.Device1 ConnectProfile s "0000110b-..."

→ Call failed: br-connection-unknown
```

## 结论：问题在 SteamOS 的 BlueZ 层

所有插件侧的条件都满足了：

| 条件 | 状态 |
|---|---|
| roles 配置为 `[ a2dp_sink ]` | ✅ 已验证（无 `a2dp_source` 端点注册）|
| sink 端点已注册 | ✅ `/MediaEndpoint/A2DPSink/aac` + `/sbc` |
| 编码器插件依赖完整 | ✅ `libsbc.so.1` 已找到 |
| BlueZ 支持 0000110b | ✅ `Media1.SupportedUUIDs` 含之 |
| 设备支持 0000110b | ✅ `Device1.UUIDs` 含之 |
| 设备已连接 | ✅ `Connected: yes` |
| 无冲突配置 | ✅ 最小配置下仍不行 |

**但 BlueZ 仍报 `Protocol not available`。**

这不是插件能修的。可能的层面：

1. **SteamOS 对 BlueZ 的补丁** —— Valve 可能禁用了 A2DP sink
   以避免与 Steam 自己的音频路由冲突
2. **BlueZ 5.87 的行为变更** —— 新版可能改了 profile 激活条件
3. **内核或固件限制** —— 某些无线芯片在 AP 模式下不支持同时当 sink

## 建议：不再追查，改为如实告知

继续追查的成本很高（需要读 BlueZ 源码 + SteamOS 补丁），
而收益不确定（可能根本无法修）。

插件应该做的是：

1. **诊断页展示真实状态** —— 告知「设备已连接，但系统未创建
   音频接收节点（A2DP Sink profile 不可用）」
2. **不要伪装成功** —— 现在 UI 显示「已连接」，用户会以为应该有声音
3. **给出可行的替代方案** —— 如果用户需要把 Deck 当音箱，
   建议用 3.5mm 线或 USB 声卡

## 一个必须记住的教训（重申）

昨天我把责任推给对端（PC），今天手机实验推翻了它。

但今天我也差点犯同样的错：如果不是你提出「用手机试一下」，
我可能会在「配置已经对了」的循环里再转很久。

> **当一个问题在所有配置层面都看不出错时，要么是配置之外的层，
> 要么是你的验证方法本身有问题。**

---

# 配置加载机制的实验（2026-12-10 13:05）

## 三组对照实验

| 实验 | 位置 | roles 值 | 结果 |
|---|---|---|---|
| A | `/etc/wireplumber/wireplumber.conf.d/99-test.conf` | `"[ ]"` | ✅ **卡消失**（配置生效）|
| B | `~/.config/wireplumber/wireplumber.conf.d/99-test.conf` | `"[ ]"` | ✅ **卡消失**（用户目录也生效）|
| C | `~/.config/.../90-bt-roles.conf` | `"[ a2dp_sink ]"` | ❌ profile 仍是 `audio-gateway` |
| D | `~/.config/.../90-bt-roles.conf` | `"[ a2dp_source ]"` | ❌ 连不上（`br-connection-create-socket`）|

## 结论一：用户配置目录是有效的

实验 B 证明了这一点 —— `~/.config/wireplumber/wireplumber.conf.d/`
下的文件确实被加载（`roles = "[ ]"` 能让卡完全消失）。

**这排除了之前的怀疑（「用户目录没被读」）。**

## 结论二：但 `a2dp_sink` 角色本身无法产生 profile

这是关键发现：

```
roles = "[ ]"              → 卡消失（配置生效）
roles = "[ a2dp_sink ]"    → 卡在，但只有 audio-gateway
roles = "[ a2dp_source ]"  → 连都连不上
```

**同一个文件、同一个位置，`[ ]` 有效而 `[ a2dp_sink ]` 无效。**

说明配置本身确实被读了，但 **`a2dp_sink` 这个角色在这个
SteamOS 版本上无法生效** —— spa-bluez5 看到了这个角色，但构建不出
对应的 profile。

## 与 `Protocol not available` 的关联

BlueZ 报的错误是：

```
btd_service_connect() a2dp-sink profile connect failed: Protocol not available
```

`Protocol not available` = `-ENOPROTOOPT`。它发生在 `btd_profile_connect()`
调用 profile 的 `connect()` 回调时。

结合实验结果，最可能的链条是：

1. spa-bluez5 注册了 `/MediaEndpoint/A2DPSink/{aac,sbc}` 端点
2. BlueZ 尝试连接 `a2dp-sink` profile
3. profile 的 `connect()` 回调去找本地可用端点
4. **找不到**（端点虽注册但不可用）→ 返回 `-ENOPROTOOPT`
5. profile 不激活 → PipeWire 不生成 `a2dp-sink` profile
6. 只剩 `audio-gateway`（它靠 `a2dp_source` 角色，而那个角色来自系统
   bluez.conf 的配置，但实际上也没真正建立起来）

> ⚠️ 注意一个并不自洽的地方：用户配置写 `[ a2dp_sink ]`，
> 但 profile 列表里出现的 `audio-gateway` 需要 `a2dp_source` 角色。
> 说明实际生效的 roles 不是用户配置里的那个 ——
> 系统 `bluez.conf` 和用户配置的合并结果可能不是简单覆盖。

## 为什么之前没发现

之前所有实验都只看「改了之后 profile 变不变」，
而不变的原因可以有两种：

1. 配置没被读（本以为是这个）
2. 配置被读了，但那个值本身无法生效

**区分这两种情况的方法：放一个「一定会有效果」的对照值。**

本次用的是 `roles = "[ ]"` —— 如果它能让卡消失，就证明配置确实被读了。
一个「不变」的结果，配上一个「应该变也确实变了」的对照，
才能把——————两种原因区分开。

## 下一步（可选）

如果继续追，最有价值的一步是用 **`strace` 跟踪 spa-bluez5 的
`connect()` 回调**，看它在哪一步返回 `-ENOPROTOOPT`：

```bash
sudo strace -f -p $(pgrep -f "wireplumber") -e trace=network,ioctl 2>&1 | grep -i enoprotoopt
```

但考虑到：

- 这是 SteamOS 层面的限制，即使找到原因也可能无法修
- 插件已经在 v3.9.7 如实告知用户
- 继续投入的收益不确定

**建议在这里停下，把精力放到其他四个维度（资源、流畅度、UI、工程底座）。**

---

# 突破（2026-12-10 13:40）：A2DP sink 协商完全成功，但 roles 配置被忽略

## 之前的结论又错了

我曾写过「问题在 SteamOS/BlueZ 层，`a2dp-sink` profile 不激活」。
用 `dbus-monitor` 抓到完整调用序列后，发现**协商完全成功**。

## 完整调用序列（真机 dbus-monitor）

```
ClearConfiguration  /MediaEndpoint/A2DPSink/aac
SelectConfiguration /MediaEndpoint/A2DPSink/aac
SetConfiguration    /MediaEndpoint/A2DPSink/aac
```

`SetConfiguration` 的参数：

```
path: /org/bluez/hci0/dev_14_F6_D8_33_D4_42/sep55/fd0
UUID: 0000110b-0000-1000-8000-00805f9b34fb    ← Audio Sink！正确
Codec: 2 (AAC)
Configuration: 80 00 84 83 e8 00
State: idle
Volume: 127
```

spa-bluez5 侧日志确认：

```
endpoint_select_configuration: /MediaEndpoint/A2DPSink/aac select conf 6
endpoint_set_configuration: /MediaEndpoint/A2DPSink/aac codec:aac
endpoint_set_configuration: validate conf channels:2
transport_update_props: transport: UUID=0000110b, State=idle, Volume=127
```

**A2DP Sink 的 AVDTP 协商 100% 成功。** codec=AAC、channels=2、UUID=0000110b。

## 但 transport 被释放了

15 秒后：

```
spa_bt_transport_free: transport: free /org/bluez/hci0/dev_14_F6_D8_33_D4_42/sep55/fd0
```

期间**没有任何 `Acquire()` 调用**。PipeWire 建了 transport 对象，
但没去真正获取它，所以没有 `bluez_input` 节点，没有 sink。

## 根因：`bluez5.roles` 被忽略

spa-bluez5 的调试日志里有一行关键提示：

```
adapter_update_props: adapter: unhandled key Roles
```

**`Roles` 这个 key 被忽略了。**

而设备的 profile 掩码是：

```
spa_bt_device_check_profiles: device: profiles 0000018c connectable:00000008
```

解码 `0x18c`：

| bit | profile |
|---|---|
| 0x4 | A2DP_DUPLEX |
| 0x8 | HEADSET_HEAD_UNIT |
| 0x80 | HFP_HF |
| 0x100 | HFP_AG |

**`A2DP_SINK`（0x1）根本没置位。** 系统用的是 `A2DP_DUPLEX`
（双向），所以 profile 名是「A2DP Source & HSP/HFP AG」。

## 为什么 roles 配置无效

`libspa-bluez5.so` 里有这两个字符串：

```
bluez5.roles
malformed bluez5.roles setting ignored
```

**格式不对就会被静默忽略。**

我们写的是字符串：`bluez5.roles = "[ a2dp_sink ]"`，
与系统 `bluez.conf` 的写法一致（已逐字节对比过）。

但 `adapter_update_props` 仍报 `unhandled key Roles` ——
说明这个属性**在这个 PipeWire 版本里不通过 `monitor.bluez.properties`
传递**，或者传递时已经被转换成其他形式。

## 下一步（没做完）

最直接的验证：**用 `pactl` 直接切到 a2dp-sink profile**。
但前提是 profile 列表里得先有它。

另一个方向：查 `bluez5.enable-a2dp-duplex`。如果关掉 duplex，
系统可能会改用单向 `a2dp_sink`。

## 这一轮的方法论

之前我用「改配置 → 看 profile 变不变」来推断，结论一直在踩空。

这一次改用 **`dbus-monitor` 直接看协议层实际发生了什么**，
立刻看到 `SetConfiguration` 成功 —— 于是「协议不支持」这个假设彻底崩了。

> **当层层配置都看不出问题时，不要继续改配置 ——
> 去看协议层实际发了什么包。** 配置是「应该发生什么」，
> 协议是「实际发生了什么」。两者不一致时，后者才是事实。

---

# 收尾（2026-12-10 13:50）：已排除的假设清单

## 一共排除了 12 个假设

| # | 假设 | 实验方式 | 结果 |
|---|---|---|---|
| 1 | 对端 PC 没注册 sink SEP | 手机交叉验证 | ❌ 手机也不行 |
| 2 | 插件 roles 配置写错 | 读实际文件 | ❌ 已是 `[ a2dp_sink ]` |
| 3 | 55/70 配置干扰 | 移走只留 50 | ❌ 仍不行 |
| 4 | PipeWire EQ/resample 干扰 | 移走全部 PipeWire 配置 | ❌ 仍不行 |
| 5 | 编码器插件缺依赖 | `ldd` + `ctypes.CDLL` | ❌ 两个都能 dlopen |
| 6 | BlueZ 不支持 Audio Sink | 查 `Media1.SupportedUUIDs` | ❌ 含 `0000110b` |
| 7 | 端点未注册 | 查 BlueZ 日志 | ❌ `A2DPSink/aac` + `/sbc` 均已注册 |
| 8 | 用户配置目录未被加载 | 放 `roles="[ ]"` 对照 | ❌ 卡消失，说明被加载 |
| 9 | 完全无插件配置就能工作 | 移走所有配置 | ❌ **连都连不上** |
| 10 | 配置文件名排序导致被覆盖 | 改名为 `90-` | ❌ 仍不行 |
| 11 | `enable-a2dp-duplex` 阻止了单向 sink | 设 `false` | ❌ 仍不行 |
| 12 | 直接改系统 `bluez.conf` 就能生效 | 改 `/etc/.../bluez.conf` | ❌ **卡完全消失** |

## 已证实的硬事实

1. **A2DP Sink 的 AVDTP 协商 100% 成功**
   ```
   SetConfiguration: UUID=0000110b, Codec=2 (AAC), State=idle, Volume=127
   endpoint_set_configuration: codec:aac, validate conf channels:2
   ```

2. **transport 建立后 15 秒被释放，期间无 `Acquire()` 调用**
   ```
   spa_bt_transport_free: free /org/bluez/hci0/dev_.../sep55/fd0
   ```

3. **device profile 掩码是 `0x18c`，`A2DP_SINK`(0x1) 未置位**
   ```
   spa_bt_device_check_profiles: device: profiles 0000018c
   ```
   解码：A2DP_DUPLEX(0x4) + HEADSET_HEAD_UNIT(0x8) + HFP_HF(0x80) + HFP_AG(0x100)

4. **profile 名 `audio-gateway` 的 gettext 原文是
   `Audio Gateway (A2DP Source & HSP/HFP AG)`** —— 只含 Source

5. **所有 profile 名都试过了**（`a2dp-sink` / `a2dp_sink` /
   `a2dp-sink-sbc` / `a2dp-sink-aac` / `output-a2dp-sink`），全部
   `Failure: No such entity` —— **profile 列表里根本没有它**

## 为什么停止追查

剩下的可能原因需要：

- 读 PipeWire 1.6.8 的 `bluez5-dbus.c` 源码，找 `check_profiles` 的
  掩码构建逻辑
- 或用 `strace` 跟踪 spa-bluez5 的 `Acquire()` 为什么不被调用

这两项都需要相当的投入，而且：

1. 即使找到原因，修法可能需要改 PipeWire 源码或
   编译参数 —— 这不是一个 Decky 插件能做的
2. 插件已经在 v3.9.7 如实告知用户，不再让他无限等待

**建议在这里停下。**

## 这个功能不是没用

需要注意：这些配置在**更早的 SteamOS 上是可用的**。

插件的价值不只在「当音箱」这一个功能，还有：

- 设备管理（配对/连接/忘记/修复）
- 音质与 EQ 预设
- 息屏与休眠抑制
- 多输出同步
- 信号缓存与性能优化

这些都在 v3.9.x 里得到了完善。

## 最后一条方法论

这一轮最有价值的不是找到了答案，而是**发现了自己在用
错误的方法找答案**。

之前 10 多轮都在「改配置 → 看 profile 变不变」。这个方法的致命缺陷是：
**如果配置根本不参与 profile 构建，那么怎么改都不会变**。

直到用 `dbus-monitor` 直接看协议层，才发现 `SetConfiguration` 已经
成功 —— 于是「协议不支持」这个假设彻底崩了。

> **当一个参数怎么改都没反应时，先验证「这个参数真的参与了决策」，
> 而不是继续调它。**

---

# 第 13 个假设也被排除：`bluez5.roles` 不参与 profile 枚举

## 实验

把**系统** `bluez.conf` 的 roles 改成只有 `[ a2dp_sink ]`，
并用 `WIREPLUMBER_DEBUG=4` 前台启动抓完整日志。

## 结果

```
I s-device find-preferred-profile.lua:99: Could not find preferred profile
    for device 'bluez_card.14_F6_D8_33_D4_42'
I s-device find-best-profile.lua:84: Found best profile 'audio-gateway' (65536)
    for device 'bluez_card.14_F6_D8_33_D4_42' (0 available, 0 unknown output routes)
```

**即使 roles 只写 `a2dp_sink`，profile 列表里仍然只有 `off` 和
`audio-gateway`。**

## 读了 `find-best-profile.lua` 的源码

```lua
for p in device:iterate_params ("EnumProfile") do
  profile = cutils.parseParam (p, "EnumProfile")
  if profile and profile.name == profile_prop and profile.available ~= "no" then
    selected_profile = profile
    goto profile_set
  elseif profile and profile.name ~= "pro-audio" then
    if profile.name == "off" then
      off_profile = profile
    elseif profile.available == "yes" then
      if best_profile == nil or
          putils.compareProfiles (profile, best_profile, scores) then
        best_profile = profile
      end
    ...
```

它**只会从 `EnumProfile` 里选**。而 `EnumProfile` 里只有 `off` 和
`audio-gateway` —— 所以 WirePlumber 无论如何都选不到 `a2dp-sink`。

## 结论

**`bluez5.roles` 这个配置键在 PipeWire 1.6.8 里不参与
`EnumProfile` 的构建。** 所以无论怎么改它，
profile 列表都不会多出 `a2dp-sink`。

字符串表里确实有 `bluez5.roles` 和 `parse_roles`，但它影响的是
**adapter 声明哪些角色**，不是**device 上生成哪些 profile**。

## 为什么单独写 `a2dp_sink` 会让卡消失

实验中发现一个反常现象：

```
roles = "[ a2dp_sink a2dp_source hfp_ag ]"  → 卡存在，只有 audio-gateway
roles = "[ a2dp_sink ]"                      → 卡完全消失
```

合理推断：当只声明 `a2dp_sink` 时，adapter 不再声明任何
能产生实际 profile 的角色（因为 `a2dp_sink` 在这个版本里
构建不出 profile），于是整个设备没有可用 profile，
PipeWire 干脆不创建卡。

## 累计排除的假设：13 个

新增第 13 个：**`bluez5.roles` 控制 profile 枚举** —— ❌ 它不控制。

## 剩下的可能

`EnumProfile` 由 spa-bluez5 在 `device_update_props` 时构建。要改它需要：

1. 读 `bluez5-dbus.c` 的 `device_add_profile()` 附近逻辑
2. 或改 PipeWire 源码重新编译

两者都超出了 Decky 插件的范围。

## 一个可能有用的线索（未验证）

`spa_bt_device_check_profiles` 的掩码是 `0x18c`，含 `A2DP_DUPLEX`。
如果能让它变成 `A2DP_SINK`（`0x1`），profile 列表可能会变。

但 `bluez5.enable-a2dp-duplex = false` 没有改变掩码（已测试），
说明掩码不由这个开关控制。
