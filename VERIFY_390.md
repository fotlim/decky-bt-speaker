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

### v3.9.0 真机验证结果（2026-12-09，SteamOS holo，AAC 编码）

真机环境：`192.168.137.238`（Windows 移动热点 `LIBERTYLIN`），
手机 `14:F6:D8:33:D4:42` 已连接，AVDTP 协商出 **AAC**（`Codec = y 2`）。

| 组 | 项 | 结果 | 实测值 |
|---|---|---|---|
| B | 启动无 Traceback | ✅ | 日志无 Traceback |
| B | 信号订阅启动 | ✅ | `active (3 rules)` |
| C1 | `status.codec` 不为空 | ✅ | `MPEG-2,4 AAC` |
| C3 | 传输状态 | ✅ | `state=idle`（未播放）/ `active`（播放中）|
| C4 | 音源音量 | ✅ | `volume_pct=100`（真机 `Volume = q 127`）|
| D | `status()` 开销 | ✅ | 5 次平均 **52 ms** |
| — | 信号订阅真能收到信号 | ✅ | `events` 0 → 4 增长，`adapter.alias` 正确写入 |
| H1 | 息屏前状态 | ✅ | `dimmed=False` |
| H2 | `dim_screen()` | ✅ | `panel_off=true, actual=0, saved=11069, method=gamescope` |
| H3 | 外部验证关屏 | ✅ | `/sys/class/drm/*/dpms = Off` |
| H4 | `undim_screen()` | ✅ | `dimmed=False`，完整恢复 |
| H5 | 抑制锁 | ✅ | `cookie=7, mechanism=steam` |

### 真机暴露并修掉的 6 个缺陷

这一轮真机验证的价值远超预期 —— 有 6 个缺陷是**所有离线测试都通过**
的情况下存在的：

| # | 缺陷 | 离线测试为什么没抓到 |
|---|---|---|
| 1 | `path_namespace` 滤掉全部信号 | 测试反而**强制要求**这个写法 |
| 2 | 超时打断 recv 导致消息流错位 | 假总线没有「分片 + 超时」场景 |
| 3 | 缓存从空开始，不知道已连设备 | 测试总是先手动灌设备再测 |
| 4 | 信号只带变化的属性，缺 `codec` | 夹具里的信号总是带全部属性 |
| 5 | `mac_from_path` 不认 `sep55` 子路径 | 手写夹具用的是 `/fd0` 无子目录 |
| 6 | 卸载不还原 `DiscoverableTimeout` | 测试没验「卸载后的系统状态」|

### v3.9.4 真机验证结果（2026-12-09 21:30）

用 RPC 直调 + 断言脚本在真机上验证，不靠看屏幕。

| 组 | 项 | 结果 | 数据 |
|---|---|---|---|
| C | 编码器显示（核心） | ✅ | `codec="MPEG-2,4 AAC"` `codec_id=2` `source="signal"` |
| C | 编码器来源是信号缓存 | ✅ | `source="signal"`（非 CLI） |
| F | `status` 字段完整性 | ✅ | 27 个顶层字段 |
| F | 曲目卡数据 | ✅ | title/artist/album/duration 均有值 |
| F | 息屏状态字段 | ✅ | `available/dimmed/panel_off/inhibit_held` 全在 |
| F | 延迟档位数据 | ✅ | `latency="balanced"` + 3 个档位 |
| G | 错误分类覆盖 | ✅ | **12/12**（含 4 种配对失败） |
| G | 未知错误不硬猜 | ✅ | 返回 `None` |
| — | 11 个模块加载 | ✅ | 全部 `true` |
| — | 依赖工具缺失 | ✅ | 0 个 |
| — | `status()` 耗时 | ✅ | 48.9–50.5 ms（5 次取均） |
| — | 息屏锁状态 | ✅ | `available=true, held=false`（未息屏时正常） |

#### 这轮真机发现并修掉的缺陷

| # | 现象 | 根因 | 修复 |
|---|---|---|---|
| 1 | 配对失败全部显示机器话 | `_REASON_MAP` 只覆盖 `br-connection-*` reason，不覆盖 D-Bus 错误名 | 新增 `_PAIR_MAP`（13 项） |
| 2 | `device or resource busy` 误判成 `err.busy` | `_PAIR_MAP` 的 `busy` 抢先匹配 | 把 `_WP_MARKERS` 提到最前 |
| 3 | 配对错误没有修复按钮 | 前端 `fixForError` 没映射新错误码 | 5 个配对错误码→「重新配对」 |

#### v3.9.4 补齐验证（2026-12-09 21:35）

| 组 | 项 | 结果 | 数据 |
|---|---|---|---|
| **E** | 8 次连续音量操作后 `status` 立即反映 | ✅ **8/8** | 0.33→0.37→0.33，每步精确 ±0.010 |
| **E** | `set_volume(0.5)` 精确生效 | ✅ | `status.volume = 0.5` |
| **E** | 静音 / 取消静音 | ✅ | `muted: True → False` |
| **H** | 真息屏（gamescope） | ✅ | `panel_off=True, backlight_off=True, actual=0, saved=11069, method=gamescope` |
| **H** | 休眠锁 | ✅ | `cookie=11, mechanism=steam, what=steam-screensaver` |
| **H** | `undim_screen` 恢复 | ✅ | `dimmed=False`，`DPMS: Off → On` |
| — | 切换音质后 `a2dp_lost` 字段 | ✅ | `{'ok': True, 'preset': 'balanced', 'label_key': 'codec.balanced', 'a2dp_lost': False}` |

**E 组的意义**：v3.9.0 修的是「`act()` 不调 `refresh()`」，用户点音量按钮后
UI 不变。现在 8 次连续操作，每次都能立即读到新值，且步长精确。

**H 组的意义**：`method=gamescope` 说明走的是真正的 DPMS 关屏，
不是旧方案的「背光调最低 + 黑遮罩」。`saved=11069` 是背光原值，
恢复时写回。

#### 无法自动验证的项（需人工）

| 组 | 项 | 为什么自动化不了 |
|---|---|---|
| F | UI 目视检查（4 Tab、主视觉卡、EQ 曲线） | gamescope 私有协议不提供截图；X11 根窗口抓不到 Steam 合成层（实测全黑） |
| I | 睡眠唤醒（合盖再开盖） | 需要物理合盖 |

已尝试的截图方案全部失败：

| 方案 | 结果 |
|---|---|
| `ffmpeg -f x11grab -i :0` | ✅ 生成 1280×800 PNG，但**全黑**（4849 字节）|
| `spectacle -b -n -f` | ✅ 退出码 0，但**未生成文件** |
| `ffmpeg -f kmsgrab`（root） | ❌ `Terminating thread with return code -22` |
| `ffmpeg -f wlroots -i gamescope-0` | ❌ ffmpeg 未编译 wlroots 支持 |
| `grim` / `scrot` / `maim` | ❌ 未安装 |

顺带发现：截图失败的真正原因是**屏幕当时 DPMS 是 Off**（息屏了）。
通过 RPC `undim_screen()` 唤醒后 DPMS 变回 `On`，但 X11 根窗口仍然是黑的 ——
因为 Steam 的界面在 gamescope 的 Wayland 合成层，不在 Xwayland 里。

#### 还未验证（需要物理操作或看屏幕）

| 组 | 项 | 需要什么 |
|---|---|---|
| E | 操作反馈（8 个音量按钮后立即刷新） | 看屏幕 |
| F | UI 目视检查（4 个 Tab、主视觉卡、EQ 曲线） | 看屏幕 |
| I | 睡眠唤醒（合盖再开盖） | 物理合盖 |
| — | A2DP sink 节点 | 需对端真正推流（已定位在 PC 侧）|

### 尚未验证（需要 Deck 在线）

| 组 | 项 | 需要什么 |
|---|---|---|
| C5 | 音量随手机变化 | 手机操作 + SSH |
| E | 操作反馈（8 个音量按钮后立即刷新）| 看屏幕 |
| F | UI 检查（4 个 Tab、主视觉卡、EQ 曲线）| 看屏幕 |
| G | 错误一键修复 | 需要造一个错误 |
| I | 睡眠唤醒（合盖再开盖）| 物理合盖 |
| — | 卸载还原 `DiscoverableTimeout` | 卸载后读 `busctl get-property` |

### 已经确认的基线数据（供后续对比）

```bash
# transport 路径（注意 sep55 段！）
/org/bluez/hci0/dev_14_F6_D8_33_D4_42/sep55/fd0

# 属性签名（Delay 是 q 不是 u）
Codec  = y 2          # 2 = MPEG-2,4 AAC
State  = s "idle"
Volume = q 127        # 0-127，不是 0-100
Delay  = q 1230       # ⚠️ 16 位

# 适配器
DiscoverableTimeout = u 0    # 插件改成永久可发现，卸载必须还原
```

---

### v3.9.5 ~ v3.9.8 真机验证结果（2026-12-09 ~ 2026-12-10）

四个版本全部部署到真机（SteamOS holo，Deck LCD）并验证。

#### v3.9.5 —— 自动增益会话标识改用 MAC

| 项 | 方法 | 结果 |
|---|---|---|
| 会话标识稳定性 | 切音质后看 `_gain_session` | ✅ MAC 不变 |
| 旧行为复现 | 节点 id 变化时重置标记 | ✅ 已修 |

> 本版本与 3.9.6 合并验证，日志证据在 3.9.6 部分。

#### v3.9.6 —— 停掉无限重试 + 修掉谎报的背光

**一、自动增益不再刷屏**

```
=== 等 30 秒观察日志是否还在刷 ===
  起始计数: 154
  30 秒后: 154
  增长: 0            ← 原来每 2 秒一次
```

**二、背光真的会熄了**

修复前（逐字段对比）：

```
BEFORE: dpms=On   enabled=enabled   brightness=11069  bl_power=0
AFTER : dpms=Off  enabled=disabled  brightness=11069  bl_power=0
                                    ^^^^^^^^^^^^^^^^ 一点没动
```

修复后：

```
BEFORE: dpms=On   brightness=11069  bl_power=0
AFTER : dpms=Off  brightness=0      bl_power=0
                  ^^^^^^^^^^^^ 真的归零了
RESTOR: dpms=On   brightness=11069  ← 恢复原值
```

**三、屏幕状态与硬件不再分叉**

启动日志里出现：

```
Found the internal panel still off from a previous run (dpms=Off); waking it up
Recovered the internal panel on startup
```

#### v3.9.7 —— 如实告知「系统无法接收音频」

```
=== v3.9.7 a2dp 状态 ===
  ready    : False
  reason   : 'no-sink-profile'
  profile  : 'audio-gateway'
  available: ["off", "audio-gateway"]
  ✅ 正确报告「系统不支持」，不再谎称「正在协商」
```

#### v3.9.8 —— 不再谎报音频方向

```
=== v3.9.8 codec ===
  codec    : MPEG-2,4 AAC
  role     : ''                ← 之前是写死的 "receive"
  state    : idle
  source   : signal
=== a2dp ===
  ready    : False
  reason   : 'no-sink-profile'
  profile  : 'audio-gateway'
```

#### 性能（v3.9.8 真机）

```
=== status() 性能（10 次）===
  min   : 56.5 ms
  median: 58.4 ms
  max   : 59.8 ms
  avg   : 58.1 ms

=== codec 来源 ===
  codec : MPEG-2,4 AAC
  source: signal          ← 来自 D-Bus 信号缓存，不是 CLI
```

#### 三个同类缺陷的形状

| 版本 | 缺陷 | 写死的值 |
|---|---|---|
| v3.9.6 | 息屏后背光还亮 | `"backlight_off": True` |
| v3.9.7 | 永远「正在协商」 | `reason = "negotiating"` |
| v3.9.8 | 方向谎报「接收」 | `"role": "receive"` |

**三个都是「状态报告与硬件实际不一致」，根因都是「写死的值代替了实测值」。**

---

### 仍未解决：A2DP Sink profile 不激活

详见 `A2DP_SINK_INVESTIGATION.md`。简述：

```
bluetoothd: a2dp-sink profile connect failed for 14:F6:D8:33:D4:42: Protocol not available
```

七个条件全部满足（端点已注册、双方都支持 `0000110b`、
设备已连接、配置正确、编码器依赖完整、无冲突配置、
最小配置下也不行），但 profile 就是不激活。

**已验证是 SteamOS/BlueZ 层的限制，不是插件能修的。**

插件的应对：v3.9.7 起如实告知用户，不再让他无限等待。
