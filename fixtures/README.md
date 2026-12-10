# 真机原始输出快照（Golden Fixtures）

从 Steam Deck（LCD / SteamOS 3.9.5 Stable / 游戏模式）实际抓取的命令输出，
作为回归测试的**唯一可信样本**。

## 为什么需要这个目录

v3.8.1 ~ v3.8.8 之间，有 5 个 bug 是「八套测试全绿但真机明显有问题」：

| 版本 | 真机现象 | 测试为什么没抓到 |
|---|---|---|
| 3.8.1 | 没连手机却显示「正在播放」 | 样本里没有 `filter-chain` 节点 |
| 3.8.2 | 日志每 2 秒刷屏 | 样本里没有 Video 顶层区块 |
| 3.8.3 | 切编码器弹「失败」 | 只验证 RPC 存在，不验证返回结构 |
| 3.8.5 | 能出声但界面说没在播 | 用合成数据，不是真机 `pw-dump` |
| 3.8.6~8 | 时长错三次 | 样本的 `Duration` 是按毫秒手写的 |

**共同点：手写的假数据比真机简单，掩盖了格式差异。**

所以这里存的是**未经修饰的原始输出**（包括 ANSI 转义、树线字符、
`(null)` 占位符、异常字段值）。测试直接读这些文件，不做任何清理。

## 文件说明

| 文件 | 来源命令 | 抓取时状态 |
|---|---|---|
| `wpctl-status-audio-video.txt` | `wpctl status` | 连着电脑、在放歌 |
| `wpctl-status-idle.txt` | `wpctl status` | 未连任何设备 |
| `wpctl-status-eq-on.txt` | `wpctl status` | 均衡器开启（有 filter-chain）|
| `pactl-cards-audio-gateway.txt` | `pactl list cards` | 连着电脑，profile=audio-gateway |
| `busctl-tree-bluez.txt` | `busctl --system tree org.bluez` | 连着电脑（含 /avrcp/player0）|
| `busctl-track-unknown-duration.txt` | `busctl get-property ... Track` | Duration=0xFFFFFFFF |
| `busctl-track-normal.txt` | `busctl get-property ... Track` | 正常时长 |
| `bt-speaker-log-spam.txt` | 插件日志片段 | `Auto-gain failed` 刷屏那 154 行 |

## 抓取方法

```bash
export XDG_RUNTIME_DIR=/run/user/1000
wpctl status            > wpctl-status-audio-video.txt
pactl list cards        > pactl-cards-audio-gateway.txt
busctl --system tree org.bluez > busctl-tree-bluez.txt

P=$(busctl --system tree org.bluez | grep -oE "/org/bluez/hci0/dev_[0-9A-F_]+/avrcp/player[0-9]+" | head -1)
busctl --system get-property org.bluez "$P" org.bluez.MediaPlayer1 Track \
  > busctl-track-unknown-duration.txt
```

## 维护规则

1. **不要手工编辑这些文件。** 它们是证据，不是配置。
2. **加新夹具前先想清楚**：它锁定的是哪个具体的真机行为？
   写不出「没有它，哪个 bug 会重现」就不要加。
3. **SteamOS 大版本升级后要重抓**，因为格式可能变（这正是 v3.8.2 的教训）。
4. 测试里读文件失败时应当**报错而不是跳过** —— 跳过等于静默失去保护。

## v3.9.0 新增：MediaTransport1 属性

| 文件 | 命令 | 内容 |
|---|---|---|
| `busctl-transport-codec-sbc.txt` | `busctl get-property ... MediaTransport1 Codec` | `y 0` |
| `busctl-transport-state-active.txt` | `busctl get-property ... MediaTransport1 State` | `s "active"` |
| `busctl-transport-volume-64.txt` | `busctl get-property ... MediaTransport1 Volume` | `q 64` |

**为什么需要这三个**：`transport.py` 是本版核心修复（`status.codec`
为空）的数据来源，但原来只用手写假数据验证过。

这些夹具锁住三个容易猜错的格式细节：

| 细节 | 猜错会怎样 |
|---|---|
| 输出是 `y 0` 而不是 `0` | `int("y 0")` 抛异常 → codec 空 |
| 字符串带引号 `s "active"` | 不剥引号 → `state == '"active"'` 判等失败 |
| 音量是 `q`（uint16）不是 `u` | 按 u 解析偏移错位 |

**顺带修正了一个认知错误**：`pactl-cards-audio-gateway.txt` 里其实
**有** `api.bluez5.codec = "sbc"` —— 编码器信息一直在，只是
`get_active_profile()` 只读了 `Active Profile:` 那一行。详见
`WORKING.md` 坑 27。

> 夹具文件里允许有 `#` 开头的说明行（标明是哪条命令的输出），
> 测试解析前会剥掉。**但数据本身必须是真机原样，不能修饰。**

---

## v3.9.8 新增（2026-12-10 真机）

这四个夹具对应「设备连上但系统不创建 A2DP Sink profile」
这个真实状态（见 `A2DP_SINK_INVESTIGATION.md`）。

| 文件 | 来源命令 | 用途 |
|---|---|---|
| `pactl-cards-no-sink-profile.txt` | `pactl list cards` | 卡只有 `off` + `audio-gateway`，无 `a2dp-sink` |
| `bluez-a2dp-sink-connect-failed.txt` | `journalctl -u bluetooth` | BlueZ 的真实报错文本 |
| `busctl-media1-supported-uuids.txt` | `busctl ... Media1 SupportedUUIDs` | Deck 确实支持 `0000110b` |
| `bluez-device-seps-source-only.txt` | `busctl tree org.bluez` | 对端三个 SEP 全是 Audio Source |

### 为什么要存这四个

因为 `no-sink-profile` 这个判定依赖两个硬事实：

1. **卡的 `available` 列表里没有 `a2dp-sink`** —— 所以等多久都不会好
2. **Deck 和对端都支持 `0000110b`** —— 所以不是能力问题

如果只用手写假数据，很容易写成「卡上有 a2dp-sink 但没生效」——
那就完全错了，因为真机上根本没有这个 profile。

### 采集方法

```bash
# 1. 卡（需要完整 Card # 块，不能只截 Profiles 部分）
pactl list cards | sed -n '/Card #.*/,/^$/p' | grep -A40 bluez_card

# 2. BlueZ 报错
journalctl -u bluetooth -b --no-pager | grep "a2dp-sink profile connect failed" | tail -1

# 3. SupportedUUIDs
busctl --system call org.bluez /org/bluez/hci0 \
    org.freedesktop.DBus.Properties Get ss org.bluez.Media1 SupportedUUIDs

# 4. SEP 列表
busctl --system tree org.bluez | grep -oE "sep[0-9]+" | sort -u
```

> ⚠️ **第 1 条很重要**：`a2dp.parse_cards()` 需要完整的
> `Card #N` + `Name:` + `Profiles:` 结构。只截 `Profiles:` 那几行
> 会解析出空列表，导致夹具完全起不到作用。
