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
