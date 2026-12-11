# Bluetooth Speaker — 工作文档

> Decky 插件：把 Steam Deck 变成蓝牙音箱（手机/电脑推流进来，Deck 出声）
>
> **当前版本 v3.9.0** · 最后更新 2026-12-09

---

## 目录

- [1. 项目概述](#1-项目概述)
- [2. 快速开始](#2-快速开始)
- [3. 架构设计](#3-架构设计)
- [4. 关键技术实现](#4-关键技术实现)
- [5. 代码结构](#5-代码结构)
- [6. 开发流程](#6-开发流程)
- [7. 测试体系](#7-测试体系)
- [8. 踩过的坑（重要）](#8-踩过的坑重要)
- [9. 已知问题](#9-已知问题)
- [10. 发布与 PR](#10-发布与-pr)
- [11. 附录](#11-附录)

---

## 1. 项目概述

### 1.1 它解决什么问题

Steam Deck 有不错的扬声器，但**默认不能当蓝牙音箱用** —— 它只能作为音源（连耳机），不能作为音频接收端（接手机的推流）。

这个插件把 Deck 变成一个标准的 A2DP Sink：
- 手机/电脑在蓝牙列表里能看到这台 Deck
- 配对后音频推到 Deck 播放
- 附带息屏播放、均衡器、编码器选择等增强功能

### 1.2 核心能力

| 能力 | 说明 |
|---|---|
| 一键变音箱 | 蓝牙开、可发现、配对 agent 就绪 |
| 免 PIN 配对 | 常驻 `NoInputNoOutput` agent，手机上点一下即可 |
| 息屏播放 | 屏幕关掉但音频链路不断（真 DPMS Off） |
| 编码器选择 | 均衡 / 音质优先 / 稳定优先 |
| 延迟档位 | 低延迟 60ms / 均衡 120ms / 稳定 240ms |
| 均衡器 | 5 个预设 + AutoEQ 曲线导入 |
| 曲目信息 | AVRCP 读取对方正在放什么歌 |
| 诊断 | 13 项自检 + 一键复制报告 |

### 1.3 界面

**只有 QAM 面板**（v3.8.0 起删除了全屏页），五个分页：

| 分页 | 内容 |
|---|---|
| 播放 | 曲目卡片、进度、音量、增益 |
| 设备 | 改名、扫描配对、已配对列表（`⋯` 展开管理） |
| 音质 | 编码器、延迟、均衡器、AutoEQ 导入 |
| 电源 | 息屏、静音后自动断开 |
| 更多 | 行为开关常显；音频优化 / 高级 / 诊断折叠 |

---

## 2. 快速开始

### 2.1 环境要求

- SteamOS 3.9.x（实测 3.9.5 Stable）
- Decky Loader 已安装
- 仅支持 **A2DP Sink**（接收），不支持同时接多个音源

### 2.2 本地开发

```powershell
cd decky-bt-speaker

# 依赖（首次）
pnpm install

# 构建前端
pnpm run build          # 输出 dist/index.js

# 类型检查
npx tsc --noEmit

# 打包成可安装 zip
python pack.py          # 输出到 ../decky-bt-speaker.zip
```

> ⚠️ `pack.py` 输出到**父目录**。如果连续打多个版本，会互相覆盖 —— 打完立刻改名。

### 2.3 部署到 Deck

```powershell
# 1. 上传
scp decky-bt-speaker.zip deck@<DECK_IP>:/home/deck/

# 2. 安装脚本（在 Deck 上）
cat > /home/deck/install.sh << 'EOF'
#!/bin/bash
set -e
cd /home/deck && rm -rf bt-lab && mkdir -p bt-lab && cd bt-lab && unzip -q ../decky-bt-speaker.zip
DST=/home/deck/homebrew/plugins/decky-bt-speaker
rm -rf "$DST"
cp -a /home/deck/bt-lab/decky-bt-speaker "$DST"
systemctl restart plugin_loader
sleep 5
grep '"version"' "$DST/package.json" | head -1
echo "INSTALL_DONE"
EOF

# 3. 执行（需 sudo 密码）
ssh -t deck@<DECK_IP> "sudo bash /home/deck/install.sh"
```

### 2.4 测试

```powershell
# Windows 必须先设编码，否则中文输出会崩
$env:PYTHONIOENCODING='utf-8'

python tests_offline.py    # 离线逻辑（最大，1755 行）
python tests_api.py        # 前后端接口一致性
python tests_rpc.py        # RPC 冒烟
python tests_perf.py       # 性能与结构回归
python tests_bundle.py     # 产物完整性
python tests_store.py      # 商店合规
python tests_i18n.py       # 中英文案对齐
python tests_dbus.py       # D-Bus 线格式
```

---

## 3. 架构设计

### 3.1 整体分层

```
┌─────────────────────────────────────────────┐
│  QAM 面板 (React + TypeScript)              │
│  Speaker.tsx → 5 个分页组件                  │
└────────────────┬────────────────────────────┘
                 │ @decky/api call(route, ...args)
┌────────────────▼────────────────────────────┐
│  main.py — Plugin 类，48 个 RPC             │
│  @_safe 装饰器统一错误处理                    │
└────────────────┬────────────────────────────┘
                 │
     ┌───────────┼───────────┬──────────────┐
     ▼           ▼           ▼              ▼
  ┌──────┐  ┌────────┐  ┌────────┐  ┌──────────┐
  │ bt.py│  │screen.py│  │ eq.py  │  │metadata.py│
  │BlueZ │  │息屏/背光 │  │均衡器   │  │AVRCP     │
  └──┬───┘  └────┬────┘  └───┬────┘  └────┬─────┘
     │           │           │            │
     ▼           ▼           ▼            ▼
  bluetoothctl  gamescope  WirePlumber   busctl
  busctl        D-Bus      PipeWire      org.bluez
```

### 3.2 数据流：轮询

`store.ts` 是单一状态源，`status()` RPC 是唯一入口。

```typescript
// 三档轮询间隔，按状态自适应
FAST_MS  = 2000    // 有音频在播
IDLE_MS  = 8000    // 已连接但静音
HIDDEN_MS= 30000   // 面板不可见
```

用 `setTimeout` 链（不是 `setInterval`），所以间隔能随状态变化。

可见性用**引用计数**（`acquireVisible()` / `_visibleCount`）而非布尔 —— 早期用布尔时，
QAM 卸载会把仍在前台的界面一起降频。

### 3.3 后端并发

`status()` 内部用 `asyncio.ensure_future` 并发四个互不依赖的读取：

```python
adapter_task = ensure_future(self._read_adapter())
volume_task  = ensure_future(self._read_volume_and_live())
devices_task = ensure_future(self._read_devices())
codec_task   = ensure_future(self._read_codec())
```

这样总耗时 ≈ 最慢的那个，而不是四者之和。

---

## 4. 关键技术实现

### 4.1 息屏不断音（最难的部分）

**问题**：Steam 会在 5 分钟无操作时调暗屏幕，15 分钟时挂起。挂起会断音频。

**方案**：两层配合

#### 第一层：阻止 Steam 自动挂起

调用 Steam 的 `org.freedesktop.ScreenSaver.Inhibit(ss) -> u`，拿到 cookie。
**cookie 的生命周期 == D-Bus 连接的生命周期** —— 只要连接不断，抑制就有效。

```
inhibit.py → 维持一个常驻 D-Bus 连接
```

#### 第二层：真关屏（不是调暗）

用 Gamescope 的私有 Wayland 协议 `gamescope_control`（v7），
`display_sleep` 自 v4 起可用：

```
(display_type_flags, flags)
  display_type: internal=0x1, external=0x2
  flags:        sleep=1, wake=2
```

发 `display_sleep(0x1, 1)` 会触发**真正的 DPMS Off**，比调背光省电得多。

**Wayland 线格式**（手写实现，见 `gamescope.py`）：

```
8 字节头: (object_id, size<<16 | opcode)
  ⚠️ size 包含这 8 字节头本身
字符串:  长度前缀（含 NUL）+ NUL + 补齐到 4 字节边界
```

### 4.2 曲目信息（AVRCP）

**数据源**：`busctl get-property org.bluez <player_path> org.bluez.MediaPlayer1 Track`

**player 路径**有坑：不同 BlueZ 版本路径不同

```
老版本: /org/bluez/hci0/dev_XX_XX_XX_XX_XX_XX/player0
新版本: /org/bluez/hci0/dev_XX_XX_XX_XX_XX_XX/avrcp/player0   ← 多了 /avrcp/
```

所以必须用 `parse_player_paths()` 从 `busctl tree` 输出里动态提取，
不能硬编码路径。

**单位陷阱**（详见 [第 8 章](#8-踩过的坑重要)）：

| 字段 | 单位 | 特殊值 |
|---|---|---|
| `Duration` | **微秒** | `0xFFFFFFFF` = 未知 |
| `Position` | **毫秒** | — |

### 4.3 蓝牙输入节点检测（live）

**关键事实**：`wpctl status` 的 Sources 分节**不显示 `bluez_input`**。

```
$ wpctl status
Audio
 ├─ Sources:
 │      62. Audio Coprocessor Internal Microphone   ← 只有真实声卡
```

`bluez_input.<MAC>` 只在 `pw-dump` 的 `node.name` 里可见。

**所以判断「音频链路是否通了」必须用 `pw-dump`**：

```python
states = await a2dp.read_node_states()   # 走 pw-dump，带 1.5s 缓存
has_input = any("bluez_input" in s["name"] for s in states)
```

### 4.4 编码器配置（WirePlumber）

配置文件：`~/.config/wireplumber/wireplumber.conf.d/55-bt-speaker-quality.conf`

**致命细节**：`bluez5.*` 的列表值必须写成**带引号的字符串**，不能写成 JSON 数组。

```conf
# ✅ 正确
bluez5.codecs = "[ sbc_xq aac sbc ]"

# ❌ 错误 —— WirePlumber 0.5.18 合并时类型不兼容，整条静默跳过
bluez5.codecs = [ sbc_xq aac sbc ]
```

错误写法不会报错，只会**静默失效**。日志里能看到：

```
wp-json-utils: skipping merge of bluez5.roles as JSON values are not compatible containers
```

### 4.5 均衡器

用 PipeWire 的 `filter-chain` 实现，配置文件在 `~/.config/pipewire/pipewire.conf.d/`。

预设：`flat` / `bass` / `vocal` / `bright` / `loudness` / `custom`（AutoEQ 导入）。

⚠️ 均衡器开启后 `filter-chain-capture` 会出现在 Sources 里 —— 这是**插件自己的节点**，
不是外部音源。`nodes._BUILTIN_HINTS` 必须包含它，否则会误报「正在播放」。

### 4.6 错误翻译

`bterr.py` 把 BlueZ 错误码映射成 i18n key：

```python
_REASON_MAP = {
    "br-connection-create-socket": "err.createSocket",
    "br-connection-unknown":       "err.unknown",
    "br-connection-busy":          "err.busy",
    # ... 共 12 种
}
```

**设计原则**：
1. 后端只认码、给 key，**文案全在前端 i18n**（中文不写进 Python）
2. 一条错误只给**一个主行动**（罗列三个方案等于没给方案）
3. 认不出的**不硬编**，返回 `None` 显示原文
4. 匹配**按长度优先**（否则 `unknown` 会抢走 `create-socket`）

---

## 5. 代码结构

### 5.1 Python 后端

| 文件 | 行数 | 职责 |
|---|---|---|
| `main.py` | 1195 | Plugin 类：生命周期、状态聚合、内部方法 |
| `rpc_mixins.py` | 985 | 48 个 RPC，按领域分 5 个 mixin |
| `rpcbase.py` | 85 | `@_safe` 装饰器 + 错误包装（避免循环导入）|
| `btcache.py` | 290 | BlueZ 信号驱动的状态快照（纯解析，可离线测）|
| `btsignal.py` | 340 | 系统总线订阅线程（需真机验证）|
| `transport.py` | 130 | MediaTransport1 读取（编码器/链路状态）|
| `bterr.py` | 75 | BlueZ 错误码 → i18n key |
| `bt.py` | 1151 | BlueZ 封装（bluetoothctl + busctl） |
| `screen.py` | 818 | 息屏、背光、Gamescope 协议 |
| `inhibit.py` | 415 | 休眠抑制（D-Bus cookie） |
| `metadata.py` | 406 | AVRCP 曲目信息 |
| `btutil.py` | 382 | 蓝牙工具函数 |
| `a2dp.py` | 361 | A2DP 就绪判定 |
| `eq.py` | 330 | 均衡器 |
| `dbusmini.py` | 329 | 极简 D-Bus 客户端 |
| `output.py` | 289 | 输出设备、延迟档位 |
| `gamescope.py` | 288 | Gamescope 私有协议 |
| `dimsession.py` | 268 | 息屏会话状态机 |
| `pack.py` | 267 | 打包脚本 |
| `quality.py` | 266 | 编码器预设 |
| `nodes.py` | 230 | PipeWire 节点解析 |
| `power.py` | 172 | 睡眠唤醒恢复 |
| `silence.py` | 154 | 静音检测 |
| `wifi.py` | 155 | WiFi 干扰检测 |
| `focus.py` | 141 | 音频焦点 |
| `bterr.py` | 75 | 错误翻译 |

### 5.2 前端

| 文件 | 行数 | 职责 |
|---|---|---|
| `src/views/qam/QamDevices.tsx` | 572 | 设备页（扫描/配对/管理） |
| `src/views/qam/QamQuickBar.tsx` | 110 | 播放页快捷栏（息屏 + 可发现）|
| `src/views/qam/ErrorBar.tsx` | 175 | 错误条 + 一键修复按钮 |
| `src/views/qam/Marquee.tsx` | 90 | 长标题溢出才滚动 |
| `src/views/qam/EqCurve.tsx` | 110 | EQ 预设迷你频响曲线（内联 SVG）|
| `src/i18n.ts` | 547 | 中英文案（218 key） |
| `src/views/Speaker.tsx` | 510 | QAM 主壳 + 播放页 |
| `src/views/qam/QamMore.tsx` | 379 | 更多页（折叠组） |
| `src/components.tsx` | 331 | 通用组件 |
| `src/types.ts` | 294 | 类型定义 |
| `src/views/qam/QamAudio.tsx` | 214 | 音质页 |
| `src/uiComposition.ts` | 201 | 旧版 loader 兼容探测 |
| `src/views/qam/QamTabs.tsx` | 183 | 分页条 + 选项行 |
| `src/views/qam/QamDiag.tsx` | 182 | 诊断 |
| `src/views/DimOverlay.tsx` | 166 | 息屏遮罩（全局组件） |
| `src/store.ts` | 161 | 状态轮询单例 |
| `src/theme.ts` | 156 | 设计 token |
| `src/backend.ts` | 132 | API 封装 + 错误类型 |
| `src/views/qam/QamPower.tsx` | 104 | 电源页 |
| `src/progress.ts` | 85 | 进度插值 |
| `src/styles.ts` | 73 | 全局样式注入 |
| `src/views/qam/parts.tsx` | 66 | QAM 小部件 |
| `src/version.ts` | 51 | 版本信息 |
| `src/index.tsx` | 43 | 插件入口 |
| `src/dimState.ts` | 38 | 息屏状态 |

### 5.3 RPC 清单（48 个）

```
状态类    status, get_screen, get_inhibit, get_screen_diag,
          diagnose, report, get_log, get_codec_info, list_outputs

适配器    set_discoverable, set_power, unblock_rfkill, restart_agent

设备      scan_start, scan_list, scan_stop, pair_device, pair_device_full,
          forget_device, repair_device, device_action, disconnect_all,
          set_alias, wait_a2dp, fix_a2dp

音量      set_volume, step_volume, set_mute, boost_volume, set_auto_gain,
          set_volume_baseline, reset_volume_baseline

音质      set_codec_preset, remove_quality, set_latency_profile,
          set_eq_preset, remove_eq, import_autoeq, set_multi_output,
          apply_tuning, remove_tuning

息屏      dim_screen, undim_screen

其他      set_focus_mode, set_silence_timeout, set_setting,
          diagnose_stutter, fix_stutter
```

---

## 6. 开发流程

### 6.1 改代码的标准流程

```
1. 改代码
2. npx tsc --noEmit           ← 类型检查
3. pnpm run build             ← 构建
4. 跑八套测试                  ← 必须全绿
5. python pack.py             ← 打包
6. 部署到 Deck 实测            ← 关键！测试绿 ≠ 真机对
7. 验证通过后提交
```

**第 6 步不能省。** 这个项目有 5 个 bug 是测试全绿但真机能看出来的：

| 版本 | 现象 | 测试为什么没抓到 |
|---|---|---|
| 3.8.1 | 没连手机却显示「正在播放」 | 测试样本里没有 `filter-chain` 节点 |
| 3.8.2 | 日志每 2 秒刷屏 | 测试样本里没有 Video 区块 |
| 3.8.3 | 切编码器弹「失败」 | 测试只验证 RPC 存在，不验证返回值结构 |
| 3.8.5 | 能出声但界面说没在播 | 测试用的是合成数据，不是真机 `pw-dump` |
| 3.8.6~8 | 时长错三次 | 测试样本的 `Duration` 是按毫秒写的 |

### 6.2 提交信息规范

用 Conventional Commits，**首行写结论不写过程**：

```
fix: five bugs the real Deck found that the tests could not (v3.8.8)
feat!: drop the full page and put everything in the QAM panel (v3.8.3)
```

`!` 表示破坏性变更。版本号写在末尾括号里。

### 6.3 版本号规则

语义化版本，但**这个项目偏保守**：

| 变更类型 | 版本位 | 例 |
|---|---|---|
| 删界面 / 改架构 | minor | 3.7.0 → 3.8.0 |
| 修 bug | patch | 3.8.0 → 3.8.1 |
| 加功能 | minor | 3.4.x → 3.5.0 |

> 为什么删界面只升 minor 不升 major：插件还没到 1.0 语义，
> 而且 Decky 商店对 major 版本号没有特殊处理。

---

## 7. 测试体系

### 7.1 八套测试

| 测试 | 行数 | 覆盖 |
|---|---|---|
| `tests_offline.py` | 1755 | 离线逻辑（解析、格式化、状态机） |
| `tests_perf.py` | 811 | 结构回归（防功能丢失、防性能退化） |
| `tests_dbus.py` | 620 | D-Bus 线格式（字节级，141 项检查）|
| `tests_fakebus.py` | 330 | 按规范造 D-Bus 消息字节（测试辅助，不进包）|
| `tests_boot.py` | 250 | **真的启动一次**：`_main` + 全部 48 个 RPC |
| `tests_power.py` | 280 | 睡眠/唤醒四步链路、卸载资源释放、依赖缺失诊断 |
| `tests_keepalive.py` | 290 | 可发现保活三状态、静音守卫两分支、v3.3.1 解耦回归 |
| `tests_rpc.py` | 319 | RPC 冒烟 |
| `tests_store.py` | 226 | 商店合规（plugin.json、文件名 ASCII 等） |
| `tests_i18n.py` | 191 | 中英 key 对齐 + 无硬编码中文 |
| `tests_api.py` | 184 | 前后端接口一致性 |
| `tests_bundle.py` | 160 | 产物完整性 |

### 7.2 跨平台注意

测试要能在 Windows 和 Linux 都跑。POSIX-only 的 API 必须 guard：

```python
if os.name == "posix":
    # os.getuid / socket.AF_UNIX / sysfs 背光路径 / sh -n
```

Windows 上必须设编码，否则中文输出会崩：

```powershell
$env:PYTHONIOENCODING='utf-8'
```

### 7.3 值得学习的测试

**`test_no_feature_lost_after_full_page_removal`** —— 删界面时最容易丢功能入口。
这个测试逐个断言 25 个功能在 QAM 里有调用：

```python
required = {
    "改名": "api.setAlias(",
    "扫描": "api.scanStart(",
    "重新配对": "api.repairDevice(",
    # ... 共 25 项
}
missing = [k for k, v in required.items() if v not in qam]
```

**`test_bluez_errors_are_translated`** —— 37 项断言，包含：
- 12 种错误码都能识别
- 认不出的**不误判**
- 长 reason 优先（`create-socket` 不被 `unknown` 抢走）
- 每个 key 在 i18n 表里**中英各一**

---

## 8. 踩过的坑（重要）

这一章是血泪史，**改相关代码前必读**。

### 8.1 `wpctl status` 的多个陷阱

#### 坑 1：Video 区块也有 Sources

```bash
$ wpctl status
Audio
 ├─ Sources:
 │      62. Audio Coprocessor Internal Microphone   ← 我们要的
Video
 ├─ Sources:
 │  *   93. (null)                                  ← gamescope！不是音频设备
```

**旧实现只按二级标题切分，不区分顶层区块**，于是 gamescope 被当成外部音源。

后果：虚假「正在播放」+ 自动增益每 2 秒改它的音量 → 日志无限刷屏
`Auto-gain failed: Node 93 does not support volume`。

**修复**：只在 Audio 顶层区块内收集节点，用 `seen_top` 标记兼容没有顶层标题的老版输出。

#### 坑 2：`bluez_input` 不在 `wpctl status` 里

`wpctl status` 的 Sources 只显示**友好名**（设备名），不显示 `node.name`。
`bluez_input.<MAC>` 只在 `pw-dump` 的 JSON 里。

**后果**：用 `wpctl status` 判断「有没有蓝牙输入」**永远返回 False**。

#### 坑 3：`filter-chain` 是插件自己的节点

均衡器开启后 `filter-chain-capture` 会出现在 Sources 里。
它不是外部音源，但名字不含内置声卡关键词 → 被兜底逻辑判成 `external`。

**修复**：`_BUILTIN_HINTS` 必须包含：
```
"filter-chain", "filter_chain",
"combine-stream", "combine_stream",
"bt-speaker-eq", "bt-speaker-multi",
"virtual", "stream/input/source"
```

#### 坑 4：内置麦克风的真实名字

Deck 内置麦克风叫：
```
Family 17h/19h HD Audio Controller Headset Microphone
```
旧的关键词列表（`built-in` / `builtin` / `alsa_input` / `internal`）**一个都不含**，
于是内置麦克风被当成外部蓝牙源 → 虚假播放 + 自动增益打到麦克风。

### 8.2 AVRCP 的单位与哨兵值

#### 坑 5：`Duration` 是微秒

真机：3 分钟的歌显示 `712582:47`。

```
712582:47 = 42,754,967 秒
busctl 原始值 = 42,754,967,000
```

正好 1000 倍。AVRCP 的 `Duration` 单位是**微秒**。

#### 坑 6：`0xFFFFFFFF` 是哨兵值

修完单位后还是不对：`71:34`。

播放器发的是 `0xFFFFFFFF` —— AVRCP 规范里表示**「时长未知」**。
按微秒换算是 4294 秒 ≈ 71 分钟，**恰好落在「超过 2 小时」的阈值之内**，没拦住。

**教训**：协议规范里的哨兵值必须**精确匹配**，不能靠经验阈值猜。

#### 坑 7：`Position` 确实是毫秒

BlueZ 的不一致：`Duration` 微秒，`Position` 毫秒。**不能「顺手统一」**。
测试里专门锁住了：

```python
check("Position 仍按毫秒处理",
      "position_ms = parse_busctl_uint(pos_raw)" in src, "")
```

### 8.3 WirePlumber 配置

#### 坑 8：列表值必须是字符串

```conf
# ✅ 字符串
bluez5.roles = "[ a2dp_sink a2dp_source ]"

# ❌ 数组 —— 静默跳过，不报错
bluez5.roles = [ a2dp_sink a2dp_source ]
```

WirePlumber 0.5.18 合并时类型不兼容，整条跳过。日志：
```
wp-json-utils: skipping merge of bluez5.roles as JSON values are not compatible containers
```

**后果**：配置从未生效，系统仍带 `hfp_ag`，手机把 Deck 协商成通话网关。

#### 坑 9：`hw-volume` 不要加 `a2dp_sink`

加上会把音量控制权交给对端（Windows 滑块直接改 Deck 音量），
表现为「电脑声音很小，手机正常」。

```conf
bluez5.hw-volume = "[ a2dp_source ]"   # 只保留 source
```

### 8.4 Decky 前端

#### 坑 10：`DropdownItem` 在 QAM 里会崩

`DropdownItem` 会打开 Steam 的原生 ContextMenu。关闭时
`NavigationManager` 无法把焦点还给 QAM 侧栏，**导致整个面板被关闭**。

**所以 QAM 里不能用 `DropdownItem`**，改用内联的单选行（`QamOptionRows`）。

#### 坑 11：`Focusable` 不要同时用 `onActivate` 和 `onClick`

Steam 会**同时**触发 `onActivate` 和合成一个 DOM `click` → 双重执行。

```tsx
// ❌ 会执行两次
<Focusable onActivate={fn} onClick={fn}>

// ✅
<Focusable onActivate={fn}>
```

#### 坑 12：裸 `<input>` / `<textarea>` 手柄选不中

游戏模式的焦点树里选不中裸输入框，**也就唤不起软键盘**。
必须包 `Focusable` 并手动 `.focus()`：

```tsx
<Focusable onActivate={() => ref.current?.focus()}>
  <input ref={ref} ... />
</Focusable>
```

#### 坑 13：`SliderField` 没有 on-release 回调

只有 `onChange`，拖动时会连续触发。需要防抖的话由父组件自己管（400ms）。

#### 坑 14：QAM 内容区只有 ~415px

面板 760→1280 是 520px，减去左侧导航条 ~70px，**内容区约 415px**。
紧凑设备行刚好放得下：图标 16 + 名称（flex）+ 按钮 56 ≈ 390px。

#### 坑 15：`@decky/ui/dist` 不附带 CSS

所有样式必须内联，不能用 class。

#### 坑 16：息屏遮罩要挂全局组件

QAM 面板的 DOM 被 Steam 容器包着，容器带 `transform`，
会让 `position: fixed` 的包含块退化成那个容器 —— **遮罩盖不住顶栏**。

必须用 `routerHook.addGlobalComponent()` 挂到全局 React 树。

### 8.5 后端环境

#### 坑 17：Decky 后端没有会话环境变量

Decky 后端进程**没有** `XDG_RUNTIME_DIR` 和 `DBUS_SESSION_BUS_ADDRESS`。

- `btutil.py::_user_session_env()` 负责补
- `screen._systemctl_user()` 也要补

#### 坑 18：SSH 断开会杀掉子进程

普通 `nohup` 的子进程在 SSH 断开时会被杀。长任务必须：

```bash
systemd-run --user --collect --unit=<name> <command>
```

#### 坑 19：任何输入都会重置 Steam 的 idle 计时

做息屏计时测量时，**不能有任何注入的活动**（包括 SSH 命令），否则测不准。

---

### 8.6 手写 D-Bus 解析器的坑（v3.9.0）

这个项目不依赖 `dbus-python`（Decky 的 Python 是冻结的），
所以 `dbusmini.py` 和 `btsignal.py` 的解析器全是手写的。
手写解析器最容易在**对齐**上出错，而且错得很安静。

#### 坑 20：`b`（boolean）是 4 字节，不是 1 字节

D-Bus 规范里 `b` 在**线上是 4 字节 uint32**（0 或 1），不是 1 字节。

`Writer.value` 原来把 `b` 和 `y`（byte，真 1 字节）归成一类，
写出来的是 1 字节。接收方按 4 字节对齐去读就会错位 ——
实测 `True` 解出来变成 `False`。

**为什么一直没暴露**：从没往 `Writer.value` 传过 `b`。
信号订阅要用它，bug 才显形。

#### 坑 21：`Message` 只解析了「回复需要的字段」

`dbusmini.Message` 原来只有 `type` / `serial` / `reply_serial` /
`signature` / `error_name` / `body` —— **没有 `path` / `interface` /
`member`**。

原因：它当初是为「发调用等回复」写的，回复只需要对上 serial，
其余头字段解析出来就扔了。

但**信号必须靠 `member` 分派**（`PropertiesChanged` /
`InterfacesAdded` / `InterfacesRemoved` 处理方式完全不同），
靠 `path` 才知道是哪个设备的。

**后果**：订阅代码写好了，但收到的每一条信号都会被**静默丢弃** ——
不报错、不打日志，只是「什么都不发生」。真机上看起来是「订阅没生效」，
实际原因是解析器把字段扔了。

> **两个坑都是被「写测试」这个动作发现的**，不是被使用发现的。
> 这类「静默失效」的缺陷靠读代码很难发现 —— 代码看起来完全合理。
> 所以：**手写线格式解析器必须有「造真实字节走一遍」的测试**，
> 而且要断言每个字段都解出来了，不能只断言「没抛异常」。


#### 坑 22：读超时会让消息流**永久错位**

`dbusmini._read_message` 内部是**多次 `recv` 拼一条消息**的
（16 字节头 → 头字段数组 → body）。

如果 socket 超时发生在**读到一半**，那 8 字节已经从 socket 里消费掉了。
下次再读会从头读 16 字节，但它现在拿到的是原来那条消息的**后半截**。

**整个消息流从此永久错位**，而且不报错 —— 字节总能凑出「一条消息」，
只是内容全是垃圾。真机表现为「设备状态乱跳」或「订阅完全没反应」，
**重启插件才能恢复**。

**正确做法**：超时后**断开重连**（无法知道读到哪里了，
新连接是唯一安全起点）。超时设 30 秒而不是 1 秒，压住重连频率。

**顺带**：超时是正常情况，不该指数退避。否则「安静 30 秒 →
退避 30 秒」会让实际重连间隔变成 60 秒。用独立的异常类型区分
「安静」和「坏了」。

> **这三个 bug（bool 编码 / 字段丢失 / 读超时错位）共同点：
> 都不会报错。** 它们只是让功能静默失效或给出错误数据。
> 靠读代码几乎发现不了 —— 代码看起来都合理。
>
> 唯一有效的办法是**写测试去断言「具体字段值对不对」**，
> 而不是只断言「没抛异常」。

#### 坑 23：信号缓存必须在状态重建时失效

`btcache` 是**增量**更新的，它只知道「收到过什么信号」。
但下面这些操作会让 BlueZ 侧状态**整体重建**，而我们收不到
「全部重置」的信号：

- `restart_agent` / `pair_device` / `forget_device` / `repair_device`
- `fix_a2dp` / `disconnect_all`
- **睡眠唤醒**：线程被冻结，整个睡眠期间一条信号都收不到

不清缓存的后果：`connected_macs()` 返回已经不存在的设备，
`_read_codec` 去查一个不存在的 transport 拿到空值 ——
表现为「明明断了，界面还显示连着」。

**为什么清空而不是重建 watcher**：重建要断线重连（约 10ms +
重新 AddMatch），清缓存是 O(1)，下一个信号会自动重新填充。
清空后 `available()` 变 False，各读取路径自动退回 CLI 兜底 ——
这正是要的行为：**状态不确定时用权威来源，而不是用脏缓存。**

#### 坑 24：`codec=0` 是合法值（SBC）

AVDTP 里 `0x00` 就是 SBC —— 最常见的编码器。

判断「有没有编码器」必须用 `is not None`，**不能用真值判断**。
`if t.get("codec")` 会把 0 当成「没有值」，于是永远走 CLI 兜底，
信号缓存对绝大多数连接形同虚设。

> 这类「0 是合法值」的坑在协议代码里很常见：
> `Duration=0`、`Volume=0`、`Codec=0` 都是有效值，
> 只有明确的哨兵值（如 `0xFFFFFFFF`）才表示「未知」。

#### 坑 25：拆分模块时，方法体不变但全局名查找位置变了

把 48 个 RPC 从 `main.py` 搬到 `rpc_mixins.py` 时，方法的**代码一行没改**,
但它们查找全局名的位置变了 —— 原来查 `main` 的命名空间，
现在查 `rpc_mixins` 的。

实测漏了 **21 个**模块级名字（`asyncio` / `bt` / `eq` / `os` / `time` /
各领域模块 / `DEFAULT_SETTINGS` / `_setting_ok` / `_ERR`）。

**为什么八套测试全都没抓到**：Python 只在**运行时**才解析全局名。
`import rpc_mixins` 不报错、继承不报错，只有**真的调用**那个 RPC
才抛 `NameError` —— 48 个全崩。

而 `tests_rpc.py` 虽然逐个调了 RPC，但它是**拆分之前**写的
（那时方法还在 `main.py` 里），且注释写着「不跑 `_main`」——
所以从未真正启动过一次。

> **教训**：重构之后要问的不是「测试还过吗」，而是
> **「有没有测试曾经覆盖过被改动的执行路径」**。
> 这个项目有八套测试、几千行断言，但没有一套真的启动过插件。

**现在的防护**：
- `tests_boot.py` 真的构造 `Plugin`、跑 `_main()`、调全部 48 个 RPC
- `test_mixins_have_all_module_globals` 用 AST 静态比对
  「裸名字读取 − 导入 − 局部赋值 − 内建」

#### 坑 26：测试自己的注释也会被当成代码

写「解耦回归」测试时，我用了：

```python
check("静音守卫不在可发现分支内部", "continue" not in src)
```

结果**假警报** —— `continue` 确实在 `src` 里，但在**docstring** 里：
那个 docstring 描述的正是 v3.3.1 修的那个 bug，原文写着
`if not discoverable: continue`。

同一类问题在这个项目里出现过多次：

| 位置 | 被误判的内容 |
|---|---|
| 测试 `"scrollLeft" not in mq` | 注释里提到 scrollLeft |
| 测试 `"from main import" not in src` | docstring 里的示例代码 |
| 测试 `"["label"]" not in body` | 注释里的对比说明 |
| 测试 `"continue" not in src` | docstring 里描述历史 bug |

**共同教训**：对源码做**子串匹配**来验证代码行为，天然不可靠。
三种解法（按可靠性递增）：

1. 剥掉注释行（`ln.strip().startswith("#")`）—— 漏掉 docstring
2. 用 AST 检查**节点**（`ast.Import` / `ast.Name`）—— 最可靠
3. 剥掉 docstring 再 unparse（`_strip_docstring()`）—— 适合「检查代码里
   有没有某个语句」

**一个测试如果被自己的文档绊倒，比没有测试更糟** ——
它会让人花时间去排查一个不存在的问题。

#### 坑 27：`status.codec` 为空的根因不是「数据不存在」，而是「读错了地方」

我原来的理解是：`pactl list cards` 里拿不到编码器信息，所以
`status.codec` 是空的。

**补 fixture 时发现这是错的。** 真机 `pactl list cards` 输出里有：

    Properties:
        api.bluez5.address = "14:F6:D8:33:D4:42"
        api.bluez5.codec = "sbc"          ← 编码器信息就在这里
        api.bluez5.profile = "audio-gateway"
    Active Profile: audio-gateway          ← 但代码只读了这一行

所以真实根因是：**`focus.get_active_profile()` 只解析
`Active Profile:` 那一行**，拿到 `audio-gateway` —— 一个笼统的名字，
既没有方向也没有编码器。而 `api.bluez5.codec` 就在同一个输出里，
只是没人去读。

**这个区别为什么重要**

| 根因 | 含义 | 可选方案 |
|---|---|---|
| 数据不存在 | 只能换数据源 | 必须用 MediaTransport1 |
| **读错了地方** | 数据一直在，解析器没用上 | 改 pactl 解析**也行** |

两种都通向「用 MediaTransport1」，但理由不同：选它的理由是它
**直接暴露 AVDTP 协商结果**，比解析 PipeWire 的属性更权威、
更少依赖（不依赖 PipeWire 怎么给 profile 起名）。

> **教训**：说「拿不到 X」之前，先确认 X 是不是就在你已经读到的
> 那段输出里，只是你没看那个字段。
> 这个项目在 v3.8.2（`wpctl status` 的 Video 区块）踩过同一个坑。

#### 坑 28：测试数据的**类型覆盖**比数据量更重要

坑 27 刚写完「说拿不到 X 之前先看看是不是读错了地方」，紧接着
又踩了一个同源的坑 —— 只不过这次是「说测过了之前先看看测的是
哪个类型」。

**现象**：v3.9.0 新增「从 `MediaTransport1` 读音量百分比」，
真机上音量永远显示错。

**根因**：`btsignal._decode_one()` 里有这么一行：

```python
if ch in ("u", "n", "q", "i"):
    return reader.u32()
```

把 16 位的 `n`（int16）/ `q`（uint16）和 32 位的 `u` / `i` 归成
一类，一律读 4 字节。

而 `Volume` 正是 `q`。线上字节只有 2 字节：

```
q 64 的线上字节      40 00
按 u32 读要 4 字节    40 00 ?? ??
```

游标多走 2 字节，于是 `Volume` 后面**每个字段都跟着错位**。实测：

| 字段 | 真实值 | 修复前解出 |
|---|---|---|
| `Codec` | 0 | 0 ✅（在前面，还没错位）|
| `State` | `active` | `active` ✅ |
| `Volume` | 64 | **5** ❌ |
| `Delay` | 150 | **None** ❌（越界被吞）|

**为什么 201 项 D-Bus 测试全绿**

因为测试数据里**从来没有出现过 `q`**：

- `tests_fakebus.transport_signal()` 只带 `State`（`s`）和
  `Codec`（`y`）
- `tests_fakebus._write_value()` 干脆没有 `n` / `q` 分支，
  遇到就 `raise ValueError`

于是 writer 和 reader 之间唯一被覆盖过的类型是 `s` / `u` / `b` /
`y` / `i` / `as` —— 恰好都是「两边宽度一样或者都是 4 字节」的。

**这类 bug 的可怕之处**

不是「某个数值错了」，而是**整条信号后面的字段全部错位**。而且
不抛异常（`_decode_dict` 里 `except: break` 会静默截断），
表现是「某些属性偶尔读不到」，极难从现象倒推。

**修复**

给 `dbusmini.Reader` 补齐 `u16` / `i16` / `u64` / `i64` / `double`，
`_decode_one` 按类型严格分派：

| 签名 | 宽度 | 方法 |
|---|---|---|
| `y` | 1 | `byte()` |
| `n` | 2 | `i16()` |
| `q` | 2 | `u16()` |
| `i` | 4 | `i32()` |
| `u` | 4 | `u32()` |
| `x` | 8 | `i64()` |
| `t` | 8 | `u64()` |
| `d` | 8 | `double()` |

回归测试 `test_scalar_width_decoding`（36 项）逐个类型验证
「解出值对不对」**和**「消耗字节数对不对」—— 后者才是真正抓住
这个 bug 的断言，因为值可能碰巧对，游标一定错。

> **教训**：判断一个类型「测过了」，要问的是
> **「这个类型在测试数据里出现过吗」**，而不是「测试跑过这条
> 函数吗」。函数被调用 200 次，但 200 次传的都是 `s`，
> 那 `q` 就是没测过。
>
> 这和坑 26（测试被自己的文档绊倒）是一对：坑 26 是
> 「断言看着在测，其实测的是注释」，坑 28 是
> 「测试看着在跑，其实跑的是别的类型」。

#### 坑 29：两侧都对、连接处断了 —— 最难发现的一类缺陷

这一轮连着挖出四个缺陷，形态完全一样：**每一端单独看都是对的，
接口处没有接上。**

| # | 后端 | 前端 | 表现 |
|---|---|---|---|
| 1 | `transport.summarize()` 算好 `volume_pct` | `CodecInfo` 类型里没这个字段 | 音量百分比功能「没生效」|
| 2 | `status()` 每 2 秒算 `tools` | 没有组件读 | 白算 + 误导后来人 |
| 3 | `_decode_one` 把 `q` 当 32 位读 | 无（同一文件）| 音量读错、后续字段全错位 |
| 4 | `StateCache.player_for()` 能查 | 生产代码从没调用 | 死访问器 |

**为什么这类 bug 特别难抓**

它不满足任何一个「会报错」的条件：

- 不抛异常
- 不返回错误码
- 类型检查通过（TypeScript 不会因为「你声明了但没读」报错）
- 测试全绿（每一端的测试都覆盖了自己的逻辑）
- 界面上不显示错误，只是**那个功能好像没生效**

而「功能没生效」是用户最不可能精确描述的现象 —— 他们只会说
「音量不对」或者干脆不说。

**怎么系统性发现**

不要靠「再读一遍代码」。要**沿数据流两端对账**：

1. 后端产出的每个字段，在前端**声明 / 读取 / 文案**三处都在吗？
2. 前端声明的每个字段，真的有人读吗？

这两条我写成了测试（`test_backend_fields_reach_the_ui` /
`test_declared_fields_are_actually_read`），加进去当场就抓到了
`tools`。

**关键：断言必须能失败**

第一版断言写的是 `"volume_pct" in tsx` —— 把显示那段整段删掉后
**测试仍然通过**，因为注释里还留着这个词。

所以每条新断言都要做**变异测试**：故意把功能删掉，确认测试变红。
这一轮四条断言里有两条第一版是假的（子串匹配），改完才真的会失败。

> 和坑 26（测试被自己的文档绊倒）、坑 28（测试跑的是别的类型）
> 是同一个家族：**「看着测过了」和「真的测过了」之间隔着一层
> 需要主动验证的假设。**
>
> 而验证假设最便宜的办法，就是把它弄坏，看测试叫不叫。

#### 坑 30：「写好了但从没调用」比没写更危险

`bt.reset_discoverable_timeout()` 存在、实现完整、注释写得头头是道：

> 「`set_discoverable()` 为了让 Deck 一直能被搜到，会把它设成 0
> （永不过期）。插件卸载时如果不还回去，Deck 会**一直广播自己**，
> 别人随时能搜到并连上来 —— 用户会觉得『我都卸载了它还在当音箱』。」

**然后它从来没被调用过。**

`_do_unload()` 里反而写着「这里不做系统配置还原」。两段文字互相矛盾，
但都不报错、不影响测试、不影响日常使用 —— 只有**卸载之后**才表现出来，
而卸载是开发者最不可能去验的操作。

**为什么这种 bug 特别容易漏**

1. 写函数的时候想到了问题，写完了就以为解决了
2. 静态检查（`grep 函数名`）能看到「有这个函数」，看不到「没被调用」
3. 测试覆盖了函数本身（逻辑对），没覆盖「谁该调它」
4. 只有在真机上卸载一次才会发现，而卸载通常发生在「不再关心这个插件」
   的时候

**怎么系统性发现**

用 AST 列全项目的函数定义，统计每个名字在**生产代码**里出现的次数：
`次数 <= 定义处数` 就是零引用。但这样得到的候选**不能直接删**，
必须逐个核对：

| 核对项 | 例子 |
|---|---|
| 是不是前端通过字符串名调的 RPC？ | `get_codec_info` / `list_outputs` / `remove_quality` / `set_auto_gain` 都在 `rpc-baseline.json` 里 |
| 是不是测试在用的工具函数？ | `parse_input_events`（7 处测试引用）|
| 是不是被内联替代了？ | `set_pairable` → `set_discoverable()` 里内联了 `_ctl("pairable", "on")` |

这一轮 364 个函数里筛出 25 个零引用候选，逐个核对后：
**4 个是 RPC（不能删）、18 个测试在用、3 个真死、1 个该调没调。**

> **教训**：写一个「用来修复某个副作用」的函数时，**当场把它接到调用点**。
> 隔一个提交再接，就有很大概率永远接不上 —— 因为写下那个函数时的
> 上下文（我正在想这个问题）到下一个提交就没了。
>
> 判断「某个操作有没有被处理」，不要看**有没有对应的函数**，
> 要看**那个操作的最后一步里有没有调用它**。

#### 坑 31：D-Bus 信号订阅的三个「看起来正常」

v3.9.0 第一次上真机，D-Bus 订阅从「日志一切正常」到「真的能收到信号」
需要**三个修复叠加**，缺任何一个都是零：

| # | 缺陷 | 日志表现 | 真实情况 |
|---|---|---|---|
| 1 | `path_namespace` 滤掉全部信号 | `active (3 rules)` | 0 条 / 30 秒 |
| 2 | 超时打断 recv，流错位 | 无异常 | 收到的是垃圾 |
| 3 | 缓存从空开始 | `running: true` | `devices: 0` |

### 缺陷 1 最阴险：测试在强制要求错误的写法

`tests_dbus.py` 里原本有这么一条：

```python
check("规则限定 /org/bluez 前缀",
      all("path_namespace='/org/bluez'" in r for r in rules))
```

也就是说：**测试把 bug 锁死了**。想修代码，测试先变红；而测试是绿的
时候没人会怀疑它。这比没有测试更糟 —— 它给了一个「已验证」的假象。

真机对照实验（并行两个连接、同一时间窗口）：

    path_namespace='/org/bluez'    ->   0 条 / 30 秒
    不带 path 过滤                  ->  10 条 / 30 秒

信号全部来自 `/org/bluez/hci0/dev_XX/avrcp/player0`。

### 缺陷 2 的定位过程：超时越短，收到的越少

第一次尝试 `settimeout(1)` + 返回 None。发现问题后改成「超时后断开
重连」，注释写得很有道理：

> 无法知道读到哪里了，唯一安全的恢复点是一条新连接。

结果**一条也收不到**。日志显示每 30 秒重连一次：

    17:46:17 subscription active
    17:46:47 subscription active
    17:47:17 subscription active

第二次尝试用 `select` 探测（只探测、不消费字节，直觉上最干净）：

    select 探测             -> 0 条 / 8 秒
    settimeout + continue   -> 2 条 / 8 秒

同一个 socket 上 `select` 不可靠。

第三次用不同超时重复实验，结果极其反直觉：

    timeout=1.0  触发 1 次  -> 0 条
    timeout=2.0  触发 1 次  -> 6 条
    timeout=1.0  触发 3 次  -> 0 条
    timeout=5.0  触发 3 次  -> 3 条

**超时越短，收到的越少** —— 这才是「超时打断 recv 丢字节」的指纹。

最终方案：**自己做缓冲**。`self._buf` 累积字节，只在「够不够一条
完整消息」上判断；`_fill()` 超时只返回 False，一个字节都不丢。

| 方案 | 结果 |
|---|---|
| `settimeout` + 返回 None | 错位（丢字节）|
| 超时后断开重连 | 收不到（丢弃排队信号）|
| `select` 探测 | 收不到（不可靠）|
| **维护 `_buf`** | ✅ |

### 缺陷 3：播种只播一半

修完前两个，信号能收到了，`events` 从 0 涨到 4，`transports: 1`。
但 `_read_codec()` 仍返回 `source=None`。

因为信号只带**变化的那个属性**：

    {"/org/bluez/.../sep55/fd0": {"volume": 70}}

没有 `codec`。零 fork 快路径要求 `codec is not None`，于是又退回 CLI。

所以播种要播**两样**：MAC（解决「不知道设备已连」）+ transport 属性
（解决「不知道编码器是什么」）。这两个是独立问题，都表现为「缓存有
东西但快路径进不去」。

> **教训**：一个优化「看起来没生效」时，不要假设只有一个原因。
> 这条链路上有三个独立的断点，每修好一个都让现象改善一点点
> （0 条 → 有事件 → 有 transport → 但 source 还是 None），
> 每次都像「快好了」。**「快好了」是危险的信号**，它让人停止怀疑。

#### 坑 32：用重复的相同值触发，然后怀疑代码

前面十几轮里所有「0 条信号」的结论中，有一部分是**我的测试方法有问题**：

```bash
# 每次都设成同一个值
busctl --system set-property org.bluez /org/bluez/hci0 \
        org.bluez.Adapter1 Alias s "Steam Deck"
```

值没变，BlueZ 不发 `PropertiesChanged`。换成每次不同的值：

```bash
for i in 0 1 2 3 4 5; do
    busctl ... Alias s "Deck Test $i"
done
```

6 次触发收到 6 条。

差一点因此把**正确的代码改坏** —— 我一度准备把刚修好的缓冲逻辑再改
回去。在错误的观测下，「代码没生效」和「观测手段没生效」看起来完全
一样。

> **教训**：验证「事件驱动的代码」时，先确认**事件真的发生了**。
> 最便宜的办法是用一个独立的、极简的监听脚本，确认「总线在发、
> 我能收到」；再去怀疑自己的代码。
>
> 更具体：**触发副作用时，要制造真实的变化，而不是重复同一个值。**
> `set-property` 设成相同值是一次 no-op，不是一次事件。

## 9. 已知问题

### 9.1 未修

| 问题 | 影响 | 状态 |
|---|---|---|
| 截图仍是 v3.8.0 拍的 | README 里 5 张图可见已修的 bug | 需真机重拍 |
| BlueZ 信号订阅未真机验证 | 解析逻辑已测，连接逻辑未验 | 需 Deck 上线确认信号格式与触发时机 |

### 9.2 环境限制（非 bug）

| 现象 | 原因 |
|---|---|
| 时长显示「时长未知」 | 对端播放器持续上报 `0xFFFFFFFF`，插件无解 |
| 某些设备连不上（`br-connection-create-socket`） | 对端缓存了坏的服务记录，需在设备上「忘记」后重配 |
| 同时只能接一个音源 | AVDTP 协议限制，不是插件问题 |

### 9.3 设计取舍

| 决定 | 理由 |
|---|---|
| 只保留 QAM，删除全屏页 | 两个界面能改同一设置会互相打架（曾有 10 处重叠） |
| 圆角 3~4px（不是胶囊 18px） | 更贴合 SteamOS 的硬朗风格 |
| 不透明色阶（不是半透明） | 半透明白叠在 QAM 的半透明背景上会发灰 |
| 认不出的错误不翻译 | 宁可显示原文，也不给可能误导的指引 |
| `RADIUS.full`(999) 保留给状态点 | 圆形是状态点的通用视觉语言 |

#### 坑 33：只有注释的配置文件会让 PipeWire 报错

功能关闭时为了「占位」写一个全是注释的文件到
`~/.config/pipewire/pipewire.conf.d/`，PipeWire 的 SPA-JSON 解析器
**不把它当作空配置**，而是报：

```
pw.conf: error loading config '.../70-bt-speaker-combine.conf': 无效的参数
```

而且这个错误**每次 pipewire 启动都刷一次**。

**正确做法**：功能关闭就**删文件**，不要留占位注释。

常态化的错误日志是一种技术债 —— 之后真的出错时没人会去看了。

#### 坑 34：`bluez5.roles` 带 `a2dp_source` 会让连接失败

四组真机对照（对端 = Windows PC）：

| roles | 结果 |
|---|---|
| `[ a2dp_sink ]` | ✅ 成功，稳定 30s+ |
| `[ a2dp_sink hfp_ag ]` | ✅ 也能连 |
| `[ a2dp_sink a2dp_source ]` | ❌ `br-connection-create-socket` |
| `[ a2dp_sink a2dp_source hfp_ag ]` | ❌ 同上 |

原因：对端也是 Audio Source，两边都声明「我能当信源」，
AVDTP 协商时出现角色歧义，BlueZ 报
`a2dp_select_capabilities() Unable to select SEP`。

连上也会被本地主动断开（`Reason.Local`），每次稳定在
连接后 4 秒 —— 这个「4 秒」是很好的诊断特征。

#### 坑 35：模板改对了，现场还是陈旧的

`WP_CONF_TEMPLATE` 里早就写对了 `roles`，但 Deck 上的实际文件
还是安装当天的版本 —— 因为 `apply()` 只在用户点「应用调优」
时才调，**启动时不写**。

这类 bug 跨了两层：**代码层是对的，部署层是陈旧的**。
只看代码会认为「配置已经写对了」，只有去真机读文件才能发现。

**修法**：启动时比对现有文件与当前模板，不一致就重写。
配置文件也需要「自愈」。

#### 坑 36：固定 sleep 判定迟线上的异步操作必然误报

第一版写的是「断开重连后固定等 2.5 秒，再看 transport」。
真机上用户看到：

> 弹出提示拒绝了，但是却成功连接

因为 A2DP 协商（AVDTP）耗时不定：快的 1 秒、慢的 5~8 秒。
2.5 秒时还没好，被判定失败。

**对用户来说，「误报失败」比「不报」更糟** —— 他会去做一堆
不必要的操作（重新配对、重启手机、以为插件坏了）。

**正确做法**：轮询等待目标状态出现，只有真的**超时**才报失败。

#### 坑 37：类的方法归属搞错，`AttributeError` 被宽广的 `except` 吃掉

`WpConfig._rebuild_a2dp_after_restart()` 里调了 `self.device_action(...)`，
但 `device_action` 只存在于 `BlueZ` 类。每次都抛
`AttributeError` 并被 `except Exception` 吞掉，返回 `True` ——
**自动重建永远不会成功**，但日志里只有一行
「重建失败，需要用户手动处理」。

**教训**：
1. 广签 `except Exception` 会把编程错误伪装成运行时故障
2. 跨类调用要在同一个 commit 里验证方法存在（AST 检查比
   运行时发现快得多）
3. 注入依赖时要在 `__init__` 里显式接受，不要假设 `self` 上什么都有

---


### 56. 只查 `state` / `mergeable` 不会告诉你「代码是不是旧的」

**现象**：PR #1206 一直显示 `OPEN` / `MERGEABLE` / 检查通过，
看起来一切正常。但它的 submodule 指针停在 **v3.8.8**，
而我已经发到 **v3.9.14** —— 落后 6 个版本。

如果当时合并了，商店里装到的就是 v3.8.8：
没有 D-Bus 信号优化、没有 codec 修复、没有 `status()` 提速。

**根因**：这三个字段都不包含代码指向：

```bash
gh pr view N --json state,mergeable,statusCheckRollup   # 坏了
gh pr view N --json state,mergeable,headRefOid          # 好一点
gh pr diff N | grep "Subproject commit"                 # 这才是真相
```

**正确做法**：只要仓库是 submodule 引用，每次发版后都要：

1. 看 `gh pr diff` 里的 `Subproject commit` 是哪个 SHA
2. 和 `git log origin/main -1` 对一下
3. 不一致就进 fork 更新 submodule 并推送

> **「可以合并」不等于「合并的是你想发的东西」。**
> 前者是冲突检查，后者是内容检查 —— 两件不同的事。

### 57. 「设计预览」一旦不跟代码，就变成了假证据

**现象**：`docs/design-preview/qam-play-zh.html` 一直画着音量滑块，
而 v3.9.11 已经把它回退成按钮。

**为什么比没有预览更糟**：这个目录存在的唯一理由，
就是「它反映当前代码的视觉设计」。画着已删控件的预览，
会让人以为那个控件还在 —— 而它已经被真机否决并删除了。

**正确做法**：删改 UI 的版本，必须同步重渲染设计预览。

这一条和 #56 是同一类错误的两个面：
**都是「某个东西在变，而另一个没跟」**。

### 54. 静态扫描的「未使用」是提示，不是结论

**现象**：用 AST 扫了一遍导入，报出 12 个「导入但从未引用」。
逐个核实后，**只有 2 个是真的**。

| 误报类型 | 例子 | 为什么是误报 |
|---|---|---|
| re-export 块 | `bt.py` 的 6 个名字 | 整块有 `# noqa: F401`，是对外接口层 |
| 公共接口 | `run_cmd` / `which` | 本文件用 1 次，但外部 9 处导入 |
| 长驻进程 | 4 处 `create_subprocess_exec` | 它们本来就不该有 timeout |

**正确做法**：每一条「未使用」都要问一句——

1. 它是不是**给别人用的**（re-export / 公共接口）？
2. 它是不是**本来就不该有超时**（长驻进程）？
3. 它是不是**用了扫描器不认识的引用方式**（`getattr` / 字符串）？

真正该删的只有标准库导入（`btcache.py` 的 `json`、
`main.py` 的 `functools`）。

> **一个静态检查工具报错的时候，它是在提供线索，不是在下结论。**
> 直接按它说的删，会把公共接口和 re-export 一起删掉。

### 55. 「不能验证」的时候，去找能证明等价的证据

**现象**：Deck 离线，无法真机验证 v3.9.11。

**错误做法**：直接发布，或直接不发布。

**正确做法**：用 `git diff v3.9.8 HEAD` 证明这一版的运行时代码
与已验证的 v3.9.8 等价：

```
src/views/Speaker.tsx  的差异：仅注释 + 导入换行 + 空行
唯一的 .py 变化：tests_perf.py（测试）
```

于是可以发布，**但必须在 Release 说明里写清楚「这一版没做真机验证」**。

「等价证明」不等于「验证过了」。前者是推理，后者是事实。
把推理写成事实就是谎言。

### 52. 宿主程序提供的组件，交互手感不在你的控制范围内

**现象**：给音量加了 `SliderField`，真机反馈「拖动一会儿才出现，不实时」。

**试过三种修法，全部失败**：

| # | 修法 | 结果 |
|---|---|---|
| 1 | 乐观锁草稿 + 400ms 防抖 | 仍然延迟 |
| 2 | 抽成独立组件（拖动只重渲染滑块自己） | 仍然延迟 |
| 3 | `step={1}` + `validValues="range"` + `minimumDpadGranularity={1}` | 无效 |

第 2 种理论上最该有效 —— 拖动时 `setLocal` 只重渲染一个
`<SliderField>`，父组件的曲目卡、Marquee、进度条完全不参与。

**根因**：`SliderField` 不是 Decky 实现的：

```js
export const SliderField = Object.values(CommonUIModule)
  .find((mod) => mod?.toString?.()?.includes("SliderField`,"));
```

它是 **Steam 客户端内部的 CommonUI 组件**。手柄输入的采样节奏
和值提交时机在 Steam 自己的代码里，**插件层改不了**。

**正确做法**：**换交互形态，不是调参数**。

相对调节按钮**只发指令、不读状态**，没有「后端值 → props → 渲染」
这条回写链，就不可能有值回流导致的视觉滞后。

> **一个组件如果来自宿主程序而不是你自己的依赖，
> 它的交互手感就不在你的控制范围内。**

### 53. 「只发指令不读状态」的控件天生免疫同步问题

这个结论值得单独记一条，因为它反复应用：

| 控件 | 是否读状态 | 是否会不跟手 |
|---|---|---|
| `stepVolume(±N)` 按钮 | ❌ 只发指令 | 不会 |
| `boostVolume(1.3)` 按钮 | ❌ 只发指令 | 不会 |
| `setVolume(v)` 滑块 | ✅ 需要回读当前值 | **会** |

这也是为什么 v3.8.x 当年把滑块删了只留按钮 ——
当时的理由是「读不准」（现在已修），但**另一个理由一直没消失：
受控组件的回写延迟**。

### 50. 多仓库环境下，`gh release create` 不指定 `--repo` 会发到错的仓库

**现象**：在 `decky-bt-speaker/` 目录下执行：

```bash
cd SteamOS_MOD                    # 注意：不在仓库目录里
gh release create v3.9.8 "decky-bt-speaker.zip" --title "..." --latest
```

返回：

```
https://github.com/fotlim/decky-netease-music/releases/tag/v3.9.8
```

**Release 被创建到了另一个项目的仓库里。**

**原因**：`gh` 在当前目录不是 git 仓库时，会用它自己记住的「上一个仓库」
或默认仓库。而本机有多个 Decky 插件仓库，默认值恰好是
`decky-netease-music`。

**后果**：那个仓库的 Latest 被一个不相干的 Release 占了，
用户会看到一个名叫「不再谎报音频方向」的东西。

**正确做法**：**永远显式指定 `--repo`**。

```bash
gh release create v3.9.8 "decky-bt-speaker.zip" \
  --repo fotlim/decky-bt-speaker \
  --title "..." --notes-file "..." --latest
```

**验证步骤**（必不可少）：

```bash
# 1. 看返回的 URL 里的仓库名对不对
# 2. gh release list --repo <正确仓库> --limit 3
# 3. 如果发现错了，立即：
gh release delete <tag> --repo <错误仓库> --yes
```

> **一个写文件的命令，如果目标位置靠「当前目录」或「默认值」推断，
> 就一定要显式写清楚。** 尤其是本机有多个同类仓库时。

### 51. 推送前必须先看一眼 `git remote -v`

同上次事件的预防措施。每次 `git push` 前确认：

```bash
git remote -v          # 确认 origin 是哪个仓库
git branch --show-current
git log origin/main..HEAD --oneline | wc -l   # 确认待推送数量
```

本机同时存在多个 Decky 插件仓库，它们的目录结构、
文件名（都叫 `decky-xxx.zip`）、发布流程几乎一模一样。

**目录结构相似 + 命令相同 = 极容易串仓库。**

### 47. 对照实验必须包含一个「一定会有效果」的值

**现象**：怀疑插件写的 WirePlumber 配置没被加载。改了好几次 `bluez5.roles`
都不生效，于是开始怀疑配置目录本身。

**错误做法**：只看「改了之后行为变不变」。不变的原因可以有两种：

1. 配置没被读
2. 配置被读了，但那个值本身无法生效

**正确做法**：放一个「一定会有明显效果」的对照值。

```bash
# 如果这个能让卡消失，就证明配置确实被读了
echo 'monitor.bluez.properties = { bluez5.roles = "[ ]" }' \
    > ~/.config/wireplumber/wireplumber.conf.d/99-test.conf
systemctl --user restart wireplumber
# 验证卡是不是真的消失了
```

真机结果：`roles = "[ ]"` → **卡消失**；`roles = "[ a2dp_sink ]"` → 卡在但只有
`audio-gateway`。

**两个结果对比才能得出结论：配置确实被读了，但 `a2dp_sink`
这个值本身无法产生 profile。**

> **一个「不变」的结果，必须配一个「应该变也确实变了」的对照，
> 才能把两种原因区分开。否则会在错误的方向上越挖越深。**

### 48. 注释里的文本会让正确代码被判错

坑 27 记录的是假阳性（删了代码测试仍通过）。这次遇到的是**反向**：

```python
# main.py 的 docstring 里引用了旧写法（为了说明它是错）
"""
旧代码写死 `"role": "receive"`：
    codec["role"] = "receive"
"""
```

断言 `'codec["role"] = "receive"' not in src` 会失败 —— 但代码已经正确了。

而且 **docstring 不以 `#` 开头，「剥离注释行」也剥不掉它**。

**正确做法**：用 AST 只看真实的数据结构。

```python
import ast
for node in ast.walk(ast.parse(src)):
    # 形如 {"role": "receive"}
    if isinstance(node, ast.Dict):
        for k, v in zip(node.keys, node.values):
            if (isinstance(k, ast.Constant) and k.value == "role"
                    and isinstance(v, ast.Constant) and v.value == "receive"):
                hardcoded.append(node.lineno)
    # 形如 codec["role"] = "receive"
    if isinstance(node, ast.Assign):
        for tgt in node.targets:
            if (isinstance(tgt, ast.Subscript)
                    and isinstance(tgt.slice, ast.Constant)
                    and tgt.slice.value == "role"
                    and isinstance(node.value, ast.Constant)
                    and node.value.value == "receive"):
                hardcoded.append(node.lineno)
```

> **源码文本匹配在两个方向都不可靠。要么假阳性（注释里有），
> 要么假阴性（docstring 里有）。用 AST。**

### 49. 夹具只截一部分会解析出空结果，而空结果会让夹具形同虚设

**现象**：为 `no-sink-profile` 场景建了一个夹具，只截了 `pactl list cards` 的
`Profiles:` 郣几行。结果 `a2dp.parse_cards()` 返回 `[]`。

**根因**：解析器需要完整的 `Card #N` + `Name:` + `Profiles:` 结构。

**危害**：空结果会让 `len(parsed) == 1` 这类断言直接失败，
但更危险的是——如果没写这个断言，测试会「通过」而什么都没验证。

**正确做法**：夹具必须是完整的命令输出块，并且测试里先断言「解析出了东西」。

```python
parsed = a2dp.parse_cards(raw)
check("解析出 1 张卡", len(parsed) == 1, str(parsed))  # 先验证夹具有效
if parsed:
    # 再验证内容
    ...
```

> **夹具本身也需要断言。「读了一个文件且解析成功」是一个前提，
> 不是一个结果。**

## 10. 发布与 PR

### 10.1 发布流程

```powershell
# 1. 确认工作区干净
git status --short

# 2. 打 tag（必须在正确提交上！）
git tag -a v3.8.9 -m "v3.8.9 description"
git push origin v3.8.9

# 3. 验证 tag 指向
git rev-parse v3.8.9
git log --oneline -1 v3.8.9

# 4. 创建 Release（带附件）
gh release create v3.8.9 --repo fotlim/decky-bt-speaker `
  --title "v3.8.9 — 一句话摘要" `
  --notes-file notes.md `
  "..\decky-bt-speaker.zip" --latest

# 5. 验证
gh api repos/fotlim/decky-bt-speaker/releases/latest --jq '.tag_name'
```

> ⚠️ **建 Release 前必须先确认 tag 存在且指向正确。**
> 如果 tag 不存在，GitHub 会自动在默认分支 HEAD 上创建 —— 指向错误位置。

### 10.2 PR（Decky 商店）

仓库：`SteamDeckHomebrew/decky-plugin-database`
PR：**#1206**
分支：`add/decky-bt-speaker`

```powershell
cd _db

# 更新 submodule 指针
git submodule update --remote --init plugins/decky-bt-speaker
git add plugins/decky-bt-speaker
git commit -m "chore: bump decky-bt-speaker to v3.8.9"
git push origin add/decky-bt-speaker
```

### 10.3 PR 卡点

`Build plugin` 检查需要 **Plugin Review 团队**（team id 20198167）
在 `testing_env` 环境人工批准。

我们的账号 `current_user_can_approve: false`，**无权操作**。

**约束**：不催维护者、不发评论、不打标签、不发 issue。

---

## 11. 附录

### 11.1 关键路径

| 项 | 路径 |
|---|---|
| 工作区 | `C:\Users\LinOcean\Documents\deepseek-harness\SteamOS_MOD` |
| 插件目录 | `decky-bt-speaker/` |
| 商店仓库克隆 | `_db/` |
| 主仓库 | `https://github.com/fotlim/decky-bt-speaker` |
| Deck 插件目录 | `/home/deck/homebrew/plugins/decky-bt-speaker` |
| Deck 配置 | `/home/deck/homebrew/data/decky-bt-speaker/settings.json` |
| Deck 日志 | `/home/deck/homebrew/logs/decky-bt-speaker/bt-speaker.log` |
| 均衡器配置 | `~/.config/pipewire/pipewire.conf.d/` |
| WirePlumber 配置 | `~/.config/wireplumber/wireplumber.conf.d/` |

### 11.2 设计 token（`theme.ts`）

```typescript
COLORS = {
  bg: "#0e141b",  panel: "#161d26",  panelAlt: "#1b232e",
  accent: "#1a9fff",            // Steam 蓝
  accentWarm: "#e2453c",        // 危险/警告
  ok: "#59bf40",  warn: "#d7a41a",
  text: "#dbe2e9",  sub: "#8f9ba8",  dim: "#66707a",
  border: "rgba(255,255,255,0.06)",
  borderStrong: "rgba(255,255,255,0.10)",
  surface: "#1a222c",  surfaceHover: "#222c38",  surfaceActive: "#2a3644",
}

SPACE  = { xs:4, sm:6, md:8, lg:12, xl:16, xxl:20, section:18 }
FONT   = { caption:11, small:12, body:13, bodyLg:14, title:18, page:26 }
RADIUS = { sm:3, md:3, lg:4, full:999 }
```

### 11.3 常用命令速查

```powershell
# 环境准备
$env:PYTHONIOENCODING='utf-8'
$env:PATH = "C:\Users\LinOcean\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\node\bin;" + $env:PATH

# 构建
node "C:\Users\LinOcean\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\pnpm\bin\pnpm.mjs" run build

# 连 Deck
ssh -i "$env:USERPROFILE\.ssh\id_ed25519" -o IdentitiesOnly=yes -o BatchMode=yes `
    -o StrictHostKeyChecking=yes deck@192.168.137.238

# 查 Deck 上的蓝牙状态
export XDG_RUNTIME_DIR=/run/user/1000
bluetoothctl devices Connected
wpctl status
pactl list cards
pw-dump | grep -oE "bluez_input\.[0-9A-F_]+"
```

### 11.4 版本历史

| 版本 | 要点 |
|---|---|
| 3.9.0 | 零轮询、信号订阅、4 分页、一键修复、主卡重设计、EQ 曲线、拆 main.py、十一套测试 |
| 3.8.8 | 5 个真机 bug（live 检测、时长单位、哨兵值、曲目判定、错误翻译） |
| 3.8.3 | 删全屏页，全部并入 QAM；3 个预设 RPC 的 `KeyError` |
| 3.8.2 | `wpctl status` 的 Video 区块被当成音频设备 |
| 3.8.1 | 真机截图暴露的 4 个 bug |
| 3.8.0 | 全屏页删除 |
| 3.5.0 | 三个常改设置搬进 QAM |
| 3.4.4 | 看护与插件共享心跳路径 |
| 3.4.3 | 息屏卡死 |
| 3.4.2 | 播放中爆音 |
| 3.4.1 | 息屏后自动亮回 |
| 3.4.0 | 真关屏 + 防休眠 |
| 3.3.2 | 商店合规清理 |

---

## 12. v3.9.0 待真机验证清单

> 📋 **完整操作手册见 [`VERIFY_390.md`](VERIFY_390.md)** ——
> 那里每一步都给了具体命令和预期输出，本节只是速查表。

### 12.0 Deck 连不上时怎么找

**Deck 的 IP 不固定。** 之前能连是因为 Windows 开了移动热点
（`192.168.137.x`）；热点关掉后网段就变了。

排查顺序：

```powershell
# 1. 本机在哪个网段
Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike '127.*' }

# 2. 扫该网段
1..254 | ForEach-Object -Parallel {
  $ip = "10.42.0.$_"
  if (Test-Connection $ip -Count 1 -Quiet -TimeoutSeconds 1 -ErrorAction SilentlyContinue) { $ip }
} -ThrottleLimit 64

# 3. Tailscale（如果 Deck 装了）
tailscale status
```

**怎么确认是 Deck 而不是别的 Linux**：看 SSH banner。

| 系统 | banner |
|---|---|
| SteamOS | `OpenSSH_9.x` + 无发行版后缀 |
| Ubuntu | `OpenSSH_9.6p1 Ubuntu-3ubuntu13.20` |

```powershell
ssh-keyscan -T 5 <IP> 2>&1 | Select-Object -First 1
```

**2026-12-09 实测记录**：

| 检查 | 结果 |
|---|---|
| 本机网段 | `10.42.0.44/24`（不是之前的 `192.168.137.x`） |
| 网段内存活主机 | `10.42.0.1`（网关）、`10.42.0.44`（本机） |
| `10.42.0.1` 是什么 | Ubuntu（banner 带 `Ubuntu-3ubuntu13.20`），**不是 Deck** |
| Tailscale 设备 | `Retro-Mini-PC`（100.91.125.14，linux，非 Deck） |
| 结论 | **Deck 不在任何当前可达网络上** |

所以「Deck 离线」的真实原因不是关机，而是**网段变了**。
下次要找它，先确认 Windows 移动热点是否开着。


以下改动已通过八套测试（含 121 项 D-Bus 检查），但**未经真机验证**。
Deck 上线后按此清单逐项确认：

### 必须验证（改动影响核心路径）

| # | 项目 | 怎么验 | 期望 |
|---|---|---|---|
| 1 | `main.py` 拆分无遗漏 | 面板五个分页逐个点开，每个 RPC 都能调 | 48 个 RPC 全部可用 |
| 2 | 编码器显示 | 连设备放歌，看播放页顶部胶囊 | 显示 `SBC`/`AAC` 等，不再空白 |
| 3 | 信号订阅是否生效 | 看日志 `BlueZ signal subscription started` | 出现该行；否则检查为何降级 |
| 4 | 信号缓存读取编码器 | 日志应无 `Failed to read MediaTransport1` | 无该错误 |
| 5 | 息屏无流放锁 | 息屏放歌→暂停→等 90 秒 | 日志出现 `releasing the sleep inhibitor` |
| 6 | 操作后立即刷新 | 点音量 `+10%` | 数字**立刻**变化，不等 2 秒 |

### 应该验证（UI 改动）

| # | 项目 | 怎么验 |
|---|---|---|
| 7 | 4 个分页 | 顶部只有 播放/设备/音质/更多 |
| 8 | 快捷栏 | 播放页顶部有「息屏」「可发现」两个按钮 |
| 9 | 焦点竖条 | 手柄移动焦点，当前行左侧亮蓝竖条 + 底色变亮 |
| 10 | 错误一键修复 | 制造一个 BlueZ 错误，看是否出现修复按钮 |
| 11 | EQ 曲线 | 音质页选中任一 EQ 预设，应显示迷你曲线 |
| 12 | 未知时长脉冲线 | 对端报 `0xFFFFFFFF` 时显示脉冲线 + 「时长未知」 |

### 回滚方案

若信号订阅出问题（如 CPU 反而更高、连接状态不同步）：

**首选：关掉设置开关**（v3.9.0 新增，不用改代码）

```bash
SET=/home/deck/homebrew/data/decky-bt-speaker/settings.json
sudo python3 -c "
import json
d = json.load(open('$SET')); d['signal_subscribe'] = False
json.dump(d, open('$SET','w'), indent=2, ensure_ascii=False)"
sudo systemctl restart plugin_loader
```

⚠️ **不要用 `echo >>` 追加** —— settings.json 是一个完整的 JSON 对象，
追加会变成 `{...}{...}`，`json.load` 失败 → 所有设置退回默认值
（等于开关没生效，还可能丢掉用户的其他设置）。

关掉后 `signal_cache` 为 `None`，各读取路径走 CLI，
功能完全正常，只是开销回到 v3.8.8 水平。

**兜底：改代码** —— 把 `_main()` 里 `started = self.signal_watcher.start()`
改成 `started = False`。

---

*文档生成于 2026-12-09 · 对应代码 v3.9.0*
