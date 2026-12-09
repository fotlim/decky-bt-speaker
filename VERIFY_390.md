# v3.9.0 真机验证手册

> 每一步给**具体命令**和**预期输出**。Deck 上线后照着跑，
> 不用现想「该怎么验」。全部通过才推送 + 发 Release。

## 前置：先确认能连上 Deck

⚠️ **Deck 的 IP 不是固定的。** 之前能连是因为 Windows 开了移动热点
（`192.168.137.x`），热点关掉后网段就变了。

**先找 IP**（在 Windows 上）：

```powershell
# 1. 看本机在哪个网段
Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike '127.*' }

# 2. 扫那个网段（假设是 10.42.0.x）
1..254 | ForEach-Object -Parallel {
  $ip = "10.42.0.$_"
  if (Test-Connection $ip -Count 1 -Quiet -TimeoutSeconds 1 -ErrorAction SilentlyContinue) { $ip }
} -ThrottleLimit 64

# 3. 或者看 Tailscale（如果 Deck 装了）
tailscale status
```

**验证是不是 Deck**（SteamOS 的 SSH banner 是 `OpenSSH_9.x`，
不是 Ubuntu 的 `Ubuntu-3ubuntu13`）：

```powershell
ssh-keyscan -T 5 <IP> 2>&1 | Select-Object -First 1
```

确认后：

```bash
KEY=~/.ssh/id_ed25519
DECK=deck@<IP>

ssh -i $KEY -o IdentitiesOnly=yes -o BatchMode=yes $DECK
```

> **2026-12-09 记录**：当天 Deck 最后可达于 `192.168.137.238`
> （Windows 移动热点）。之后热点关闭，本机网段变为 `10.42.0.44/24`，
> 该网段内只有网关 `10.42.0.1`（Ubuntu，不是 Deck）和本机。
> Tailscale 里只有 `Retro-Mini-PC`（100.91.125.14，linux，非 Deck）。
> **Deck 不在任何当前可达网络上。**

Deck 上先确认基础环境：

```bash
export XDG_RUNTIME_DIR=/run/user/1000
which bluetoothctl busctl wpctl pactl pw-dump
# 五个都要有输出
```

---

## A. 部署

```bash
# 本地（Windows）
cd C:\Users\LinOcean\Documents\deepseek-harness\SteamOS_MOD\decky-bt-speaker
python pack.py

scp -i $env:USERPROFILE\.ssh\id_ed25519 ..\decky-bt-speaker.zip deck@192.168.137.238:/home/deck/
```

```bash
# Deck 上安装
mkdir -p /tmp/bt39 && cd /tmp/bt39
unzip -oq /home/deck/decky-bt-speaker.zip
sudo rm -rf /home/deck/homebrew/plugins/decky-bt-speaker
sudo cp -r decky-bt-speaker /home/deck/homebrew/plugins/
sudo systemctl restart plugin_loader
sleep 3
echo INSTALL_DONE
```

**验证安装**：

```bash
ls /home/deck/homebrew/plugins/decky-bt-speaker/ | grep -E 'btcache|btsignal|rpcbase|rpc_mixins|transport'
# 预期：五个新文件都在
```

---

## B. 启动检查（最重要）

```bash
LOG=/home/deck/homebrew/logs/decky-bt-speaker/bt-speaker.log
START=$(grep -n "Plugin started" $LOG | tail -1 | cut -d: -f1)
tail -n +$START $LOG | head -40
```

> ⚠️ **不要用 `awk '$0 >= "时间"'` 过滤** —— 有些日志行（如
> `Could not connect to PipeWire`）**没有时间戳**，awk 会扫进历史。
> 必须用上面的 `grep -n "Plugin started"` 定位起点。

### 必查项

| # | 检查 | 命令 / 看什么 | 预期 |
|---|---|---|---|
| B1 | 无导入错误 | `tail -n +$START $LOG \| grep -i "import\|Traceback"` | 空 |
| B2 | 信号订阅启动了 | `tail -n +$START $LOG \| grep "signal subscription"` | `BlueZ signal subscription started` 或 `unavailable, falling back to polling` |
| B3 | 没有 gave up | `grep "gave up" $LOG` | 空（有的话说明系统总线有问题，记下原因） |
| B4 | 48 个 RPC 都注册了 | 面板五个分页逐个点开 | 全部能显示，无空白页 |

### B2 的两种结果都算通过

- `started` → 信号订阅生效，走零 fork 路径
- `unavailable, falling back to polling` → 优雅降级，功能正常但按老间隔轮询

**只有崩了才算失败。**

---

## C. 编码器显示（本次核心修复）

1. 手机/电脑连上 Deck
2. 播放音乐
3. 打开 QAM → 播放页

| # | 检查 | 预期 |
|---|---|---|
| C1 | 顶部胶囊显示编码器 | `SBC · 平衡` 或 `AAC · 低延迟` —— **不能是空白** |
| C2 | 日志无 transport 错误 | `tail -n +$START $LOG \| grep -i "MediaTransport1"` → 空 |
| C3 | 显示传输状态 | 有音频时是**绿色**「传流中」；暂停后变「空闲」 |
| C4 | 显示音源音量 | `音源音量 50%` 之类，且**和手机音量条一致** |
| C5 | 音量随手机变化 | 在手机上滑音量，Deck 上这个百分比跟着变（≤8 秒）|

> ⚠️ **C4 / C5 是这一轮新增的，必须验。**
>
> 上一版 `_decode_one()` 把 16 位的 `q` 当 32 位读，而 `Volume` 正是
> `q`。用真实信号字节流实测：`Volume=64` 解成 `5`，后面的 `Delay`
> 直接丢失。也就是说**只要 C4 显示的数字不对，就说明这个 bug 还在**。
>
> 判断标准很硬：手机音量 50% → Deck 应显示 50% 左右（AVRCP 是
> 0-127 量化，允许 ±4% 误差）。如果显示 5% 或 0%，就是没修好。

**如果 C3 显示「传流中」但 C4 没有音量**：说明 `Volume` 属性没进缓存，
查一下是不是这条信号里根本没带 `Volume`：

```bash
P=$(busctl --system tree org.bluez | grep -oE '/org/bluez/hci0/dev_[0-9A-F_]+/fd[0-9]+' | head -1)
busctl --system get-property org.bluez "$P" org.bluez.MediaTransport1 Volume
# 预期：q 64  （注意是 q，16 位；0-127）
```

**如果 C4 的数字明显偏小（比如手机 50% 显示 5%）**：就是 16 位被当
32 位读的老 bug 又回来了，检查 `btsignal._decode_one()` 里 `q` 走的是
不是 `reader.u16()`。

**如果 C1 仍然空白**，按顺序排查：

```bash
# 1. transport 对象存在吗
busctl --system tree org.bluez | grep fd
# 预期：/org/bluez/hci0/dev_XX/fd0

# 2. 属性读得到吗
P=$(busctl --system tree org.bluez | grep -oE '/org/bluez/hci0/dev_[0-9A-F_]+/fd[0-9]+' | head -1)
busctl --system get-property org.bluez "$P" org.bluez.MediaTransport1 Codec
# 预期：y 0   （0 = SBC）

# 3. 信号缓存有没有数据
tail -n +$START $LOG | grep -i "signal cache"
```

把这三条的输出贴给我，我能定位是哪一层断了。

---

## D. 面板不可见时零轮询

1. 打开 QAM 看一眼（触发一次 `status()`）
2. **收起 QAM**（按 B 或点别处）
3. 等 3 分钟
4. 看日志

```bash
tail -n +$START $LOG | wc -l     # 记下这个数
# 等 3 分钟
tail -n +$START $LOG | wc -l     # 再记一次
```

| # | 检查 | 预期 |
|---|---|---|
| D1 | 收起后日志几乎不增长 | 两次数值差 < 5 行 |
| D2 | 重新打开 QAM 立即刷新 | 数据是最新的，无「过期」感 |

> **为什么这个重要**：原来收起后每 30 秒跑一次 `status()`，
> 每次 fork 十几个进程。待机时纯属白耗电，还会打断深度睡眠。

---

## E. 操作反馈（v3.9.0 修复）

1. 播放页，点音量 `+10%` 五次

| # | 检查 | 预期 |
|---|---|---|
| E1 | 数字**立刻**变化 | 每次点击后 < 300ms 就变 |
| E2 | 不是等 2 秒才跳 | 如果滞后，说明 `refresh()` 没生效 |

---

## F. UI 检查

| # | 检查 | 预期 |
|---|---|---|
| F1 | 只有 4 个分页 | 播放 / 设备 / 音质 / 更多（**没有「电源」**） |
| F2 | 播放页顶部有快捷栏 | 「息屏」「可发现」两个按钮并排 |
| F3 | 焦点左竖条 | 手柄移动焦点，当前行左侧 2px 亮蓝竖条 + 底色变亮 |
| F4 | EQ 迷你曲线 | 音质页选中任一预设，下方出现折线 |
| F5 | 长歌名滚动 | 超长标题会缓慢横向滚动，不是截断 |
| F6 | 未知时长脉冲线 | 对端报 `0xFFFFFFFF` 时显示脉冲线 + 「时长未知」 |

---

## G. 错误一键修复

制造一个错误，看错误条右侧有没有修复按钮。

**制造方法**（最简单）：关闭蓝牙适配器后尝试配对。

| 错误码 | 应出现按钮 |
|---|---|
| `adapterOff` | 「解除蓝牙锁定」或「打开蓝牙」 |
| `sepFailed` | 「修复音频链路」 |
| `createSocket` | 「重置配对」 |
| `busy` / `timeout` | **不该有按钮**（等一等就好） |

---

## H. 息屏与休眠锁（v3.9.0 新增）

1. 连上手机，播放音乐
2. 点「息屏」
3. **暂停音乐**
4. 等 90 秒
5. 看日志

```bash
tail -n +$START $LOG | grep -i "sleep inhibitor"
```

| # | 检查 | 预期 |
|---|---|---|
| H1 | 无流 90 秒后放锁 | `No audio for 90s while the screen is off; releasing the sleep inhibitor` |
| H2 | **屏幕不亮** | 放锁只让系统能睡，不该点亮屏幕 |
| H3 | 音频恢复后重新拿锁 | `Audio resumed while dimmed; re-acquiring the sleep inhibitor` |
| H4 | 5 分钟后自动亮屏 | `IDLE_RESTORE_SECONDS` 到了会恢复屏幕 |

> **为什么 H2 重要**：用户可能只是暂停。放锁是为了「不阻止系统休眠」，
> 不是为了叫醒用户。

---

## I. 睡眠 / 唤醒（合盖再开盖）

1. 连着手机放歌
2. 合盖 30 秒
3. 开盖

```bash
tail -n +$START $LOG | grep -i "resume\|pre-sleep"
```

| # | 检查 | 预期 |
|---|---|---|
| I1 | 睡前有快照 | `Pre-sleep snapshot: powered=True discoverable=True connected=1` |
| I2 | 唤醒后恢复 | `Resume restore finished: power on、restart the pairing agent、reconnect ...` |
| I3 | 信号缓存被清 | 唤醒后 `connected_macs` 应为空，等新信号重新填充 |
| I4 | 设备自动重连 | 手机重新连上（可能要几秒） |

---

## J. 性能对比（可选，但有说服力）

```bash
# 播放音乐，打开 QAM，等 1 分钟
PID=$(pgrep -f "decky-bt-speaker" | head -1)
top -b -n 1 -p $PID | tail -3
```

| # | 指标 | v3.8.8 基线 | v3.9.0 目标 |
|---|---|---|---|
| J1 | CPU% | ~2-4% | < 2% |
| J2 | 每分钟 fork 数 | ~600 | < 100 |

数 fork 的方法：

```bash
# 两分钟内
cat /proc/$PID/stat | awk '{print $10}'   # 记下
sleep 60
cat /proc/$PID/stat | awk '{print $10}'   # 再记
```

差值就是这一分钟的子进程数。

---

## 回滚方案

如果信号订阅导致问题（CPU 反而更高、状态不同步）：

```bash
# 方法 1：关掉开关（最简单，不用改代码）
SET=/home/deck/homebrew/data/decky-bt-speaker/settings.json
sudo python3 -c "
import json
p = '$SET'
d = json.load(open(p))
d['signal_subscribe'] = False
json.dump(d, open(p, 'w'), indent=2, ensure_ascii=False)
print('signal_subscribe = False')
"
sudo systemctl restart plugin_loader
```

> ⚠️ **不要用 `echo >>` 追加** —— settings.json 是一个完整的 JSON 对象，
> 追加会让它变成 `{...}{...}`，`json.load` 直接失败，
> 插件的 `_load_settings()` 会退回默认值（等于开关没生效）。

**方法 2**（如果方法 1 无效）：

```bash
sudo sed -i 's/started = self.signal_watcher.start()/started = False  # rolled back/' \
  /home/deck/homebrew/plugins/decky-bt-speaker/main.py
sudo systemctl restart plugin_loader
```

**方法 3**（彻底回退）：

```bash
# 装回 v3.8.8
curl -L -o /tmp/old.zip https://github.com/fotlim/decky-bt-speaker/releases/download/v3.8.8/decky-bt-speaker.zip
cd /tmp && unzip -oq old.zip
sudo rm -rf /home/deck/homebrew/plugins/decky-bt-speaker
sudo cp -r decky-bt-speaker /home/deck/homebrew/plugins/
sudo systemctl restart plugin_loader
```

---

## 结果记录模板

验完把这张表填好发我：

| 项 | 结果 | 备注 |
|---|---|---|
| B1 无导入错误 | ☐ 通过 ☐ 失败 | |
| B2 信号订阅 | ☐ started ☐ 降级 | |
| B3 未放弃 | ☐ 通过 ☐ 失败 | |
| B4 48 RPC | ☐ 通过 ☐ 失败 | |
| C1 编码器显示 | ☐ 通过 ☐ 空白 | |
| D1 零轮询 | ☐ 通过 ☐ 失败 | |
| E1 操作反馈 | ☐ 通过 ☐ 滞后 | |
| F1-F6 UI | ☐ 全通过 | |
| G 一键修复 | ☐ 通过 | |
| H 息屏放锁 | ☐ 通过 | |
| I 睡眠唤醒 | ☐ 通过 | |
| J 性能 | CPU __% / fork __ | |

**任何一项失败，把对应的日志片段贴给我。**
