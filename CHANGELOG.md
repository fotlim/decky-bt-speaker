# Changelog

本项目遵循 [语义化版本](https://semver.org/lang/zh-CN/)，格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)。

---

## [3.9.14] - 2026-12-10

**`status()` 提速 21%：把三个串行读取改成并行**

### 发现方式

真机验证时发现 `status()` 中位数是 **75.5 ms**，比之前记录的 58.1 ms 慢了不少。
分解子任务耗时后定位到瓶颈：

```
round1: volume_and_live=66ms  devices=18ms  codec=0ms  adapter=0ms
round2: volume_and_live=67ms  devices=17ms  codec=0ms  adapter=0ms
round3: volume_and_live=69ms  devices=18ms  codec=0ms  adapter=0ms
```

`_read_volume_and_live()` 一个函数占了整个 RPC 的 80% 时间。

### 根因

它内部是三个**串行** `await`：

```python
vol = await self.wp.get_volume()        # 19 ms
status_text = await self.wp.status_text()  # 21 ms
src = await self._find_bt_source(status_text)  # 32 ms
```

真机实测单个命令的裸耗时：

| 命令 | 耗时 | 输出 |
|---|---|---|
| `wpctl get-volume` | 19 ms | 一行 |
| `wpctl status` | 21 ms | 几十行 |
| `pw-dump` | **32 ms** | **306 KB JSON** |

三者之和 ≈ 72ms，和实测 66-69ms 吻合。

### 修法

这三件事**互不依赖**，改成并行：

```python
vol_task = asyncio.ensure_future(self.wp.get_volume())
status_task = asyncio.ensure_future(self.wp.status_text())
src_task = asyncio.ensure_future(self._find_bt_source(""))

vol = await vol_task
status_text = await status_task
sink = bt.Wp.parse_default_sink(status_text)
src = await src_task
```

总耗时 ≈ 最慢的那一个（32ms）。

### 一个需要注意的地方

`_find_bt_source(status_text)` 原来接收 `status_text`，并行后拿不到，所以传空串。

**这安全吗？** 看它的实现：

- **主路径**是 `pw-dump`，完全不用 `status_text`
- **回退路径**才用文本匹配，而那条路径本来就几乎永远返回 None
  （`wpctl status` 的 Sources 分节里根本不列 `bluez_input` 节点）

所以传空串不影响行为，注释里也写清了这一点。

### 真机验证

| 指标 | v3.9.13 | v3.9.14 | 提升 |
|---|---|---|---|
| 中位数 | 75.5 ms | **59.6 ms** | **-21%** |
| 平均 | 79.6 ms | **59.8 ms** | -25% |
| 最大 | 125.8 ms | **63.5 ms** | -50% |

**数据完整性同时验证**（并行最容易出的错是数据串台）：

```
volume : {"volume": 0.42, "muted": false, "ok": true, "raw": "Volume: 0.42"}
sink   : Audio Coprocessor Speaker
codec  : MPEG-2,4 AAC
a2dp   : True
live   : {"id": 33, "name": "bluez_input.14_F6_D8_33_D4_42.2", "volume": 1.0, ...}
```

全部正确。

### 顺带

这次真机验证也确认了信号缓存机制是正常的 —— 静止时 `alive: false, events: 0`
（没有信号可收，符合设计），手动改一次 adapter Alias 后：

```
+0.5s  alive=True events=1
adapter: {"alias": "SteamDeckTest"}
```

信号链路完全正常。

> **「并行化」这件事的收益取决于串行链路的长度，而不是并行的任务数。**
> 这里三个任务各 19/21/32ms，串行 72ms、并行 32ms —— 值得。
> 但如果它们各 1ms，并行反而会引入调度开销。
## [3.9.13] - 2026-12-10

**诊断报告补上插件自己的版本号（真机验证时发现）**

### 问题

Deck 开机后做真机验证，发现 `report()` 生成的信息头只有系统组件版本：

```
=== Bluetooth Speaker plugin diagnostic report ===
Time: 2026-12-10 18:29:16
PipeWire 1.6.8 / WirePlumber 0.5.18 / BlueZ 5.87
```

**没有插件自己的版本。**

而「装了最新版还是不行」是最常见的误报 —— 实际上可能是旧包没装上，
或 CEF 缓存了旧 `index.js`。报告里没有版本号，就无从判断。

### 修法

`diagnose()` 的 `versions` 里加一项 `plugin`，`report()` 在头部输出：

```python
def _read_plugin_version():
    """读取插件自己的版本号（来自同目录的 package.json）。"""
    here = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(here, "package.json")
    try:
        with open(path, encoding="utf-8") as f:
            return str(json.load(f).get("version", "") or "")
    except Exception:
        return ""
```

读失败时返回空串而不是抛异常 —— 诊断报告不该因为读不到版本号就生成不了。

### 真机验证

```
=== 1. diagnose() 里的 versions ===
  plugin     : 3.9.13
  pipewire   : 1.6.8
  wireplumber: 0.5.18
  bluez      : 5.87

=== 2. report() 前 6 行 ===
  === Bluetooth Speaker plugin diagnostic report ===
  Time: 2026-12-10 18:29:16
  Plugin: v3.9.13                                    ← 新增
  PipeWire 1.6.8 / WirePlumber 0.5.18 / BlueZ 5.87
  --- Self-checks ---
```

### 实现时踩的坑

第一版写成了：

```python
lines.append("Time: ...")
pv = (v.get("plugin") or "").strip()   # ← v 还没定义！
v = d.get("versions") or {}
```

这会 `NameError`。测试里专门加了一项锁住顺序：

```python
v_pos = rep_body.find('v = d.get("versions")')
pv_pos = rep_body.find('pv = (v.get("plugin")')
check("v 在 pv 之前定义", v_pos < pv_pos)
```

### 顺带

`test_mixins_have_all_module_globals` 的白名单补上 `__file__` / `__name__` / `__doc__`
—— 这三个是 Python 模块天然自带的属性，不需要导入，不该被判为「运行时 NameError」。

### 本次真机验证的完整结果

| 项 | 结果 |
|---|---|
| 音量按钮 `step_volume(±5/±10)` | 0.34 → 0.24 → 0.19 → 0.24 → 0.34 ✅ |
| 绝对增益 `boost_volume` ×4 | 1.00 / 1.30 / 1.50 / 2.00 ✅ |
| 息屏 `dim_screen` | `DPMS Off` + 背光 `0` ✅ |
| 唤醒 `undim_screen` | `DPMS On` + 背光 `655` ✅ |
| `status()` 性能 | 中位数 74.2ms |
| A2DP 状态 | `ready: true`, `state: active`, `codec: MPEG-2,4 AAC` ✅ |
| 诊断报告 | 含 `Plugin: v3.9.13` ✅ |

## [3.9.12] - 2026-12-10

**补上 i18n 检查的盲区：4 个动态拼接的 key**

### 问题

`tests_i18n.py` 用这个正则找源码里引用的 key：

```python
re.findall(r't\("([a-z]+\.[a-zA-Z]+)"', txt)
```

但它匹配不到**动态拼接**的调用。代码里有 4 处：

```tsx
t("unavail." + state.unavailable_reason)      // unavail.bluetoothctl
t("lat." + state.settings.latency_profile)    // lat.low / lat.balanced / lat.stable
t(`codec.${key}`)                             // codec.balanced / codec.quality / codec.stable
t(`lat.${key}`)                               // lat.low / lat.balanced / lat.stable
```

**所以「所有引用的 key 都有定义」这项检查对它们是盲区。**

### 盲区的后果

`t()` 的兜底是 `return key`。如果后端加了新档位、i18n 没跟上，
用户会在界面上看到 `lat.ultra` 这种原始 key。

### 加了 9 项检查

不是检查「代码里写了哪些 key」，而是**从后端定义反推前端该有哪些翻译**：

| 检查 | 数据源 |
|---|---|
| 每个延迟档位都有翻译 + 描述 | `output.py` 的 `LATENCY_PROFILES` |
| 每个编码器预设都有翻译 + 描述 | `quality.py` 的 `CODEC_PRESETS` |
| 每个 `unavailable_reason` 都有翻译 | `main.py` 的赋值语句 |
| `t()` 漏翻时返回 key 而不是空串 | `src/i18n.ts` |

### 变异测试验证

临时删掉 `"lat.low": "Low latency"` 后：

```
FAIL  EN/ZH 数量一致 EN=246 ZH=247
FAIL  EN 无缺失 ['lat.low']
FAIL  每个延迟档位都有翻译 ['lat.low']
FAIL  预设 key 全部有翻译 缺失: ['output.py -> lat.low']
```

**4 项准确报错**，其中一项就是新加的。恢复后全绿。

### 顺带确认的事实

当前 247 个 key 的 EN/ZH 完全对齐，动态 key 全部有定义：

| 动态前缀 | 后端合法值 | i18n |
|---|---|---|
| `codec.*` | balanced / quality / stable | 3 + 3 Desc ✅ |
| `lat.*` | low / balanced / stable | 3 + 3 Desc ✅ |
| `unavail.*` | bluetoothctl（空串有守卫） | 1 ✅ |

### 其他

- 删掉两个从未使用的标准库导入（`btcache.py` 的 `json`、`main.py` 的 `functools`）
- 补齐设计预览到 4 个分页

> **一个只匹配字面量的检查，会对所有拼接出来的值视而不见。**
> 而拼接出来的值，恰恰是最容易漏翻的 —— 因为加值时不用改前端。

## [3.9.11] - 2026-12-10

**音量回退到按钮：滑块在 QAM 里就是不跟手**

v3.9.9 加了音量滑块，v3.9.10 把它抽成独立组件想解决延迟。真机反馈两次
都一样：**拖动一会儿才出现，不实时。**

所以退回相对调节按钮。

### 试过三种修法，全部失败

| # | 修法 | 结果 |
|---|---|---|
| 1 | 乐观锁草稿（`volumeDraft` + 400ms 防抖） | 仍然延迟 |
| 2 | 抽成独立组件（拖动只重渲染滑块自己） | 仍然延迟 |
| 3 | `step={1}` + `validValues="range"` + `minimumDpadGranularity={1}` | 无效 |

第 2 种是理论上最该有效的 —— 拖动时 `setLocal` 只重渲染一个 `<SliderField>`，
父组件的曲目卡、Marquee、进度条完全不参与。**但它还是不跟手。**

### 根因

`SliderField` 不是 Decky 自己实现的组件：

```js
export const SliderField = Object.values(CommonUIModule)
  .find((mod) => mod?.toString?.()?.includes("SliderField`,"));
```

它是 **Steam 客户端内部的 CommonUI 组件**，从 Steam 的模块表里动态取出来复用。
它的手柄输入处理（按住扳机拖动的采样节奏、值提交时机）在 Steam 自己的代码里，
**插件层改不了**。

在 QAM 这个 415px 宽的面板里，那个采样节奏表现为「明显滞后」。

### 为什么按钮一定跟手

相对调节按钮**只发指令、不读状态**：

```tsx
<VolBtn onClick={() => act(() => api.stepVolume(-10))} label="−10%" />
```

没有「后端值 → props → 渲染」这条回写链，就没有值回流导致的视觉滞后。
按一下，音量立刻变，界面不需要等任何东西。

### 现在的音量控件

| 控件 | 作用 |
|---|---|
| `−10%` / `−5%` / `+5%` / `+10%` | 相对调节，只发指令 |
| 静音 / 取消静音 | 切换 mute |
| `100%` / `130%` / `150%` / `200%` | 绝对增益，同时调外部源 |

想看具体数值请用 Steam 自己的音量键或系统音量面板 —— 那才是权威读数。

### 删掉的东西

- `src/views/qam/VolumeSlider.tsx`（整个文件）
- `Speaker.tsx` 里的 `volumeDraft` / `volumeTimer` / `onVolumeCommit`
- 对 `SliderField` 的导入

### 注释里留了完整记录

`Speaker.tsx` 音量区上方记着三种失败修法和根因（`CommonUIModule`），
这样后来的人不会再把滑块加回来试一遍。

> **一个组件如果来自宿主程序而不是你自己的依赖，它的交互手感就不在
> 你的控制范围内。** 遇到这种情况，换交互形态比调参数有效。
## [3.9.10] - 2026-12-10

> ⚠️ **未单独发布** —— 这个版本的改动被 v3.9.11 覆盖（滑块已回退），
> 保留条目是为了完整记录「为什么试了又退回去」。


**修滑块「拖动一会儿才动」：把它从大组件里拆出来**

v3.9.9 加了音量滑块，真机反馈：**拖动时不跟手，要等一会儿滑块才跳到新位置。**

### 根因：重渲染范围太大

v3.9.9 的滑块直接放在 `QamPlay` 里，值存在 `Speaker` 的 `volumeDraft` state 里：

```tsx
// Speaker.tsx —— 拖动中每次 onChange 都 setVolumeDraft
const [volumeDraft, setVolumeDraft] = useState<number | null>(null);
...
<QamPlay volumeDraft={volumeDraft} onVolumeChange={scheduleVolume} />
```

`setVolumeDraft` 会让**整个 `QamPlay` 重渲染**。而那棵子树包含：

- 曲目主卡（含 `Marquee` 横向滚动动画）
- 进度条（含脉冲动画）
- 编码器/延迟胶囊
- 绝对增益四档按钮

手柄拖动时 `onChange` 每秒触发几十次，每次都要重算整棵树 ——
视觉更新被推迟，手感就是「拖一会儿才动」。

### 修法：滑块自己维护显示值

新增 `src/views/qam/VolumeSlider.tsx`：

```tsx
const [local, setLocal] = useState<number | null>(null);
const display = local ?? Math.round((value ?? 0) * 100);

const handleChange = (pct: number) => {
  setLocal(pct);                          // 只重渲染本组件
  if (timer.current) clearTimeout(timer.current);
  timer.current = setTimeout(async () => {
    await onCommit(pct / 100);            // 停手 400ms 提交一次
    setLocal(null);                       // 交还显示权给父组件
  }, debounceMs);
};
```

**拖动时 `setLocal` 只重渲染这一个组件**，开销恒定且极小。
父组件的 `QamPlay` 完全不参与拖动过程。

### 三层职责

| 层 | 谁负责 | 时机 |
|---|---|---|
| 视觉值 | `VolumeSlider.local` | 拖动立即更新 |
| 提交 | 父组件 `onCommit` | 停手 400ms |
| 真值 | 父组件 `value`（后端轮询） | 提交后回写 |

`local` 非 null 时屏蔽父组件的轮询回写，避免「拖到 80% 又被拉回 50%」。
提交成功后清 `local`，因为提交的值就是用户拖到的值，回写的也是它，不会跳。

### 顺带

- `step` 从 5 改成 1，`validValues="range"`，`minimumDpadGranularity={1}`
  —— 手柄拖动更连续，方向键微调更细
- 删掉 `Speaker.tsx` 里 `volumeDraft` / `volumeTimer` / `scheduleVolume`
  / `commitVolume` 整套（已移入 `VolumeSlider`）
- `Speaker.tsx` 不再直接导入 `SliderField`

### 测试

`tests_perf.py` 的 `test_volume_slider_has_optimistic_lock` 重写为 16 项，
覆盖新结构：独立组件、`local` 草稿、`timer` 清理、`onCommit` 调用、
`setLocal(null)` 交还、取值优先级、范围、按键已删除、增益保留。

> **一个状态放在越上层，它的变化就牵动越多。**
> 高频变化的值（拖动中的滑块）必须放在最靠近使用它的那层。
## [3.9.9] - 2026-12-10



**音量改用滑块，并删掉那排按钮**

用户反馈：「如果音量滑块能成，其实是可以把按键给去掉的」。

确实 —— 滑块覆盖 0~200%，`−10% / −5% / 静音 / +5% / +10%` 那排按钮
每一个动作滑块都能做到，而且做得更好：一次拖动就能到任意位置，
不用连点五次。

### 一、音量滑块

`SliderField`，范围 0~200%，步进 5%。

为什么上限是 200% 而不是 100%：蓝牙接收场景声音经常偏小
（手机推流进来的 `bluez_input` 节点默认只有 70~80%），
需要能往上加。原来的「绝对增益」按钮就提供了 100/130/150/200% 四档，
滑块把这条路径统一了。

### 二、乐观锁（关键）

`SliderField` 只有 `onChange`，拖动过程中**每一格**都触发一次。
0~200% / 5% = 40 档，直接调后端 + refresh 就是四十来次 RPC，
每次 refresh 还要 fork 一堆命令。

所以：

| 阶段 | 行为 |
|---|---|
| 拖动中 | 只改本地草稿 `volumeDraft`，界面立即跟手 |
| 停手 400ms | 提交一次 `setVolume` |
| 提交后 120ms | 清空草稿，交还给后端真实值 |

**为什么不能直接绑 `state.volume`**：它来自后端轮询（最快 2 秒一次）。
若直接绑它，拖动时滑块会被下一次轮询拉回旧值 —— 手感就是「拖不动」。

**为什么提交后要等 120ms 才清草稿**：否则滑块会在「草稿值」和
「后端旧值」之间闪一下。

### 三、删掉的按钮

```diff
- <VolBtn onClick={() => api.stepVolume(-10)} label="−10%" />
- <VolBtn onClick={() => api.stepVolume(-5)}  label="−5%" />
- <VolBtn onClick={onMute} label={...} />
- <VolBtn onClick={() => api.stepVolume(5)}   label="+5%" />
- <VolBtn onClick={() => api.stepVolume(10)}  label="+10%" />
```

静音也删了 —— 滑块拖到 0 就是静音。少一个控件，少一个要解释的东西。

### 四、保留的按钮：绝对增益

`100% / 130% / 150% / 200%` 四档保留，因为它的语义和滑块不同：

```python
async def boost_volume(self, gain=1.3):
    """一键增益：把总音量和外部源音量同时拉到指定水平。"""
```

它**同时调外部源**（`bluez_input` 节点），而滑块只调 Deck 自己的 sink。
声音特别小的时候，还是需要它。

### 测试

`tests_perf.py` +13 项：草稿状态、节流函数、400ms 延迟、定时器清理、
`SliderField` 使用、草稿优先级、0~200% 范围、按键已删除。

同时更新了 4 个断言旧行为的测试（它们断言 `api.stepVolume` 存在，
而现在正确行为是它不存在）。

> ⚠️ **一个测试断言旧行为，比没有测试更糟** —— 它会阻止你修好它。
> 删功能时必须同步删掉「断言那个功能存在」的测试。
## [3.9.8] - 2026-12-10

**不再谎报音频方向**

真机状态里 `codec.role` 被写死为 `"receive"`，但 `MediaTransport1` 本身不区分
收发方向 —— 方向只能从 profile 名推断。当 profile 是 `audio-gateway`
（Source 方向）时，UI 仍显示「AAC · 接收」，用户自然以为应该有声。

### 修复

新增 `_role_from_profile()`，从 profile 名推断真实方向：

| role | 含义 | profile 特征 |
|---|---|---|
| `receive` | Deck 接收音频（当音箱） | 含 `a2dp-sink` |
| `send` | Deck 发送音频（当超级蓝牙） | 含 `a2dp-source` |
| `call` | 通话 profile | 含 `headset` / `hfp` / `hsp` |
| `""` | 推不出 | —— |

**推不出就返回空串，不默认 `receive`。** 空串在 UI 上表现为「未知」，
这是诚实的；默认 `receive` 是撒谎。

### 配套

信号缓存路径拿不到 profile 名（只有 `codec`/`state`/`volume`），
而 profile 名只能靠 `pactl` 拿（一个子进程）。为了不破坏 v3.9.0 的
「去 CLI 化」收益，新增 `_profile_hint` 缓存：上一次走到 pactl 路径时
把 profile 记下，本次直接用。

### 真机验证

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

### 测试

`tests_offline.py` +11 项，**全部用 AST 检查而不是子串匹配** ——
`main.py` 的 docstring 里引用了旧写法（为了说明它是个错误），
而 docstring 不以 `#` 开头，剥注释也剥不掉，第一版测试因此误判了正确代码。

---

## [3.9.7] - 2026-12-10

**当系统永远无法接收音频时，如实告知**

设备连上了、transport 建了、卡也建了，但卡只有两个 profile：

```
off:           关
audio-gateway: 音频网关 (A2DP 信源 或 HSP/HFP 网关)
```

没有 `a2dp-sink`，所以没有 sink 节点，没有声音。

而前端一直显示「正在协商音频（A2DP）…稍等一下就好」。

### 为什么这是真缺陷

因为它**永远不会好**。profile 列表在设备枚举时就固定了。等 1 秒、
等 1 小时、重连 10 次，都不会多出一个 `a2dp-sink`。

告诉用户「等一下」，他会反复重连、重启、以为自己没操作对。
告诉用户「这个系统不支持」，他会去找替代方案。

**诚实的坏消息比永远不来的好消息有用。**

### 修复

把「未就绪」拆成三种：

| reason | 含义 | 前端表现 |
|---|---|---|
| `no-card` | 连卡都没有 | 「正在协商」（真的还在建） |
| `no-sink-profile` | 卡在，但 profile 列表里**没有** a2dp-sink | **「当前系统无法接收蓝牙音频」** |
| `negotiating` | 卡在，profile 列表里**有** a2dp-sink | 「正在协商」 |

警示样式用红色左竖条（和「协商中」的蓝色区分开），并给出可操作建议：
改用 3.5mm 线或 USB 声卡。

### 真机验证

```
ready    : False
reason   : 'no-sink-profile'
profile  : 'audio-gateway'
available: ["off", "audio-gateway"]
```

### 根因

见 `A2DP_SINK_INVESTIGATION.md`。BlueZ 报：

```
a2dp-sink profile connect failed: Protocol not available
```

七个条件全部满足（端点已注册、双方都支持 `0000110b`、设备已连接、
配置正确、编码器依赖完整、无冲突配置、最小配置也不行），但 profile
就是不激活。这是 SteamOS/BlueZ 层的限制，不是插件能修的。

### 测试

`tests_offline.py` +12 项，包括「告知文案里提到了替代方案」
（不能只说「不行」不说「怎么办」）。

---

## [3.9.6] - 2026-12-09

**停掉无限重试的自动增益，并修掉谎报的背光状态**

两个现象，根因完全不同，但都指向「状态说一套、硬件做一套」。

### 一、音量突然加大又变回原样

真机日志：

```
Auto-gain failed: set node 93 volume failed: Node 93 does not support volume
...  连续 154 条，每 2 秒一次
```

三个独立缺陷叠加：

1. **失败时不标记「已尝试」**（核心）—— 只有成功路径置
   `_auto_gain_done = True`，失败路径只 `_log()`，于是每 2 秒无限重试
2. **会话标识用易变的节点 id** —— A2DP 流重建时 id 变化 → 标记被重置
3. **拉满到 100% 本身是强干预** —— 用户调回 33%，来回一次就是「突然变大」

修复：先置标记再执行（无论成败都算一次）；会话标识改用设备 MAC。

真机验证：30 秒内日志增长 **0** 次（原来每 2 秒一次）。

### 二、息屏后屏幕还有背光

真机实测（逐字段对比）：

```
BEFORE: dpms=On   enabled=enabled   brightness=11069  bl_power=0
AFTER : dpms=Off  enabled=disabled  brightness=11069  bl_power=0
                                    ^^^^^^^^^^^^^^^^ 一点没动
```

`display_sleep` 只关 DPMS（不再接收帧），背光仍供电。旧代码在 gamescope
成功路径上直接 `return`，从不写背光，却报 `"backlight_off": True`。

修复：DPMS 关之后继续把背光也关掉，报告真实测得值。

真机验证：

```
AFTER : dpms=Off  brightness=0      ← 真的归零
RESTOR: dpms=On   brightness=11069  ← 恢复原值
```

### 三、顺带修复

屏幕实际已熄灭但插件状态显示 `dimmed: false`（`status()` 读内存标志，
插件重启后标志重置）。已在启动时加入检测。

### 测试

- `tests_perf.py` +2 项：失败后 20 次 status 只尝试 1 次、失败后仍标记
- `tests_power.py` +8 项：gamescope 分支必须调 `write_bl_power` /
  `write_brightness`、`backlight_off` 不能写死 True、`restore` 必须写回原值

---

## [3.9.5] - 2026-12-09

**自动增益的会话标识改用设备 MAC**

`_gain_session` 原来存的是 PipeWire 节点 id。A2DP 流重建时（每次切音质
/ 重连）id 会变，于是标记被重置，又补一次增益 —— 用户看到就是「音量
偶尔又自己变大」。

改用设备 MAC（稳定）：同一台设备无论重建多少次 A2DP 流，MAC 不变。

> 本版本与 3.9.6 一起发布，3.9.6 的日志验证已覆盖此修复。

---

## [3.9.4] - 2026-12-09

**把用户真正会遇到的配对错误分类出来**

真机验证发现：直接调分类函数，10 个真实错误样本只认出 3 个。

```
auth-failed / auth-canceled / auth-rejected / auth-timeout
in-progress / not-ready     → 全部返回 None
```

### 根因

映射表只覆盖 `br-connection-*` 这类 **reason 字符串**：

```
Failed to connect: org.bluez.Error.Failed br-connection-create-socket
                                      ^^^^^^^^^^^^^^^^^^^^^^^ reason
```

但配对失败返回的是 **D-Bus 错误名**，没有 reason：

```
Failed to pair: org.bluez.Error.AuthenticationFailed
                ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^ D-Bus 错误名
```

### 修复

- 新增 `_PAIR_MAP`（13 项）：`authenticationfailed` → `err.authFailed` 等
- 新增 13 条中英文案
- 前端 `fixForError` 补上 5 个配对错误码 →「重新配对」入口

### 顺带修掉顺序冲突

`device or resource busy`（音频服务被占）被 `org.bluez.Error.Busy`
抢走。改为「特定短语优先于通用错误名」。

真机验证：12/12 全部通过。

### 测试

`tests_offline.py` +25 项：8 种 connect reason、12 种配对 D-Bus 错误名、
3 种边界情况（unknown / empty / None → `None`），加双向 i18n 断言。

---

## [3.9.3] - 2026-12-09

**修掉一个每次启动都在报的配置错误，并解决「连上就断」**

三个真机缺陷，都是装到 Deck 上才发现的。

---

### 一、`bluez5.roles` 带 `a2dp_source` 会让连接失败

真机四组对照（对端 = Windows PC）：

| `bluez5.roles` | 连接结果 |
|---|---|
| `"[ a2dp_sink ]"` | ✅ `Connection successful`，transport=1，稳定 30 秒以上 |
| `"[ a2dp_sink hfp_ag ]"` | ✅ 也能连 |
| `"[ a2dp_sink a2dp_source ]"` | ❌ `br-connection-create-socket` |
| `"[ a2dp_sink a2dp_source hfp_ag ]"` | ❌ 同上 |
| **完全无插件配置** | ❌ 同上 |

差别就在多了 `a2dp_source`。原因：对端 PC 也是 Audio Source，两边都声明
「我能当信源」，AVDTP 协商时出现角色歧义，BlueZ 报：

```
a2dp_select_capabilities() Unable to select SEP
btd_service_connect() a2dp-source profile connect failed:
    Device or resource busy
```

连上之后也会被本地主动断开（`Reason.Local`），每次稳定在连接后 4 秒。

**修复**：只声明 `a2dp_sink`。代价是 Deck 不能再当音源（不能推给蓝牙耳机），
但这正是插件的目标 ——「把 Steam Deck 变成蓝牙音箱」。

### 二、配置模板改了，旧文件永远不更新

`WP_CONF_TEMPLATE` 里早就写对了 `roles`，但 Deck 上的实际文件还是旧版。

`apply()` 只在用户点「应用调优」时才调，**启动时不写**。于是老用户的
配置文件永远停在安装当天的版本。

**修复**：新增 `ensure_current()`，启动时比对现有文件与当前模板，
不一致就重写并重启 WirePlumber。

真机验证（故意写回旧值，重启插件）：

```
=== 部署前 ===
bluez5.roles = "[ a2dp_sink a2dp_source ]"

=== 插件启动后 ===
WirePlumber config is stale; rewriting .../50-bt-speaker.conf
WirePlumber config refreshed; restarting it so the new roles take effect
bluez5.roles = "[ a2dp_sink ]"
```

### 三、只有注释的配置文件会让 PipeWire 报错

真机日志从 19:06 到 20:15 一直在刷：

```
pipewire: pw.conf: error loading config
    '.../pipewire.conf.d/70-bt-speaker-combine.conf': 无效的参数
```

多输出同步功能**关闭**时，`build_combine_conf(False)` 仍然返回一个
**全是注释**的文本，`apply()` 把它写进了配置目录。PipeWire 的 SPA-JSON
解析器不把「只有注释的文件」当作空配置，而是报错。

**修复**：关闭时返回 `None`（语义是「这个文件不应存在」），`apply()`
负责删掉旧文件。

部署后验证：目录里只剩 2 个配置文件，配置错误数为 **0**。

### 四、重启 WirePlumber 会摧毁 A2DP transport

用户报「每次切换音质重启 pipewire 就会丢掉连接设备，必须完全重新连接」。

真机实测：

```
重启前：Bluetooth 已连=1  transport=1  蓝牙卡=1
重启后：Bluetooth 已连=1  transport=0  蓝牙卡=0
```

设备仍显示已连接，但 A2DP 流没了。

**修复**：`WpConfig.restart()` 之后检查并重建 —— 先等 WirePlumber 真正
active（轮询，不是固定 sleep），再轮询等 transport 出现（最多 12 秒）。
只有真的超时才报失败。

第一版写的是「断开重连后固定等 2.5 秒」，真机上用户看到「弹出提示拒绝
了，但是却成功连接」—— A2DP 协商要 5~8 秒，2.5 秒时还没好，被误判。

### 缺陷汇总

| # | 现象 | 根因 | 修复 |
|---|---|---|---|
| 1 | PC 连上 4 秒后断开 | `a2dp_source` 角色歧义 | 只声明 `a2dp_sink` |
| 2 | 修了模板但用户机器上没变 | `apply()` 启动时不调用 | 新增 `ensure_current()` |
| 3 | PipeWire 每次启动报配置错误 | 只有注释的文件无法解析 | 关闭时删文件 |
| 4 | 切换音质后设备掉线 | 重启 WirePlumber 摧毁 transport | 轮询等待 + 自动重建 |
| 5 | `_rebuild_a2dp_after_restart` 永远失败 | 调了 `WpConfig` 上不存在的 `device_action` | 注入 `bz` 实例 |
| 6 | 「弹出提示拒绝了但实际连上了」 | 固定 2.5 秒太短，A2DP 协商需 5~8 秒 | 改轮询等待 |

### 测试

- `tests_offline.py` +9 项：combine 配置关闭时返回 `None`、`apply(False)`
  删除文件、重复调用不报错、源码里已删掉注释返回分支
- `tests_power.py` 39 → 51 项：A2DP 重建决策树（13 项）、配置自愈（12 项）

### 已知限制（如实记录）

连接稳定、transport 建立、A2DP 流可协商，但 `pactl` 里蓝牙卡的 profile
始终只有 `off` 和 `audio-gateway`，**没有 `a2dp-sink`，因此没有 sink 节点，
音频不会从 Deck 扬声器出来**。

已定位根因在对端：PC 的 UUIDs 声明了 `Audio Sink`（0000110b），但它实际
注册的 3 个 SEP 全是 `Audio Source`（0000110a）。PipeWire 的 bluez5 插件
按 SEP 端点（不是 UUIDs）构建 profile 表，所以只生成 `audio-gateway`。

`pw-dump` 直接证明：

```
设备 id: 34
  profile: {'name': 'audio-gateway', 'priority': 256}
  ← 只有这一个
```

九个假设逐个实验排除（`hfp_ag` / `a2dp_source` / `hw-volume` / `codecs` /
延迟配置 / 最小配置 / EQ 滤镜 / `form-factor` / Deck 自身 Class），
三种 profile 设置方式（`pactl` / `wpctl` / `pw-cli`）全部无效。

完整调查记录见 `A2DP_SINK_INVESTIGATION.md`。

---

## [3.9.0] - 2026-12-09

**五个维度的第一批：降开销、提流畅、理逻辑、美界面、固底座**

按「资源占用 / 流畅度 / 使用逻辑 / UI 质感 / 工程底座」五维度方案落地。
这一版改动面很大（37 个 commit、后端新增 5 个模块、`main.py` 从 2006 行
降到 1555 行），但**用户可见的行为变化是变少而不是变多** —— 少一个分页、
少几处等待、少几次白耗电。

---

### 一、减少系统资源占用

#### 1. D-Bus 信号订阅替代轮询

原来每次 `status()` 都要 fork 十几个子进程（`bluetoothctl` / `busctl` /
`wpctl` / `pactl`），而绝大多数调用拿到的都是和上次一样的结果。

现在后端常驻一个系统总线订阅线程，只处理三类信号：

| 信号 | 用途 |
|---|---|
| `org.freedesktop.DBus.Properties.PropertiesChanged` | 适配器/设备/播放器/传输的属性变化 |
| `InterfacesAdded` / `InterfacesRemoved` | 设备插拔 |
| `org.bluez.MediaTransport1` 属性 | 编码器、状态、音量 |

新增两个模块：

- **`btcache.py`（325 行）** —— 纯逻辑状态缓存。不碰 socket，
  输入是 `(path, interface, member, body)`，输出是缓存变更。
  因为没有 I/O，可以完全离线测试
- **`btsignal.py`（499 行）** —— 订阅线程。**自己实现的 D-Bus 线格式
  编解码**（后端只能用标准库，装不了 `dbus-python`）

`status()` 优先读缓存，缓存不可用才回落到子进程。缓存由 7 个写操作
主动失效（配对、忘记、修复、断开、重启 agent、修 A2DP、休眠唤醒）——
因为写操作之后 BlueZ 的状态可能整体重建，而信号不保证覆盖到。

设置页新增 `signal_subscribe` 开关，出问题可以一键退回纯轮询。

#### 2. 面板不可见时零轮询

QAM 收起后原来仍每 30 秒跑一次 `status()`。现在 `nextInterval()` 在
不可见时返回 `Infinity`，`reschedule()` 直接不排下一次；重新打开时
`acquireVisible()` 立刻 `refresh(true)`，不会看到过期数据。

后端不受影响：静音自动断开、息屏会话维护都是后端事件驱动的，
不依赖前端调 `status()`。

#### 3. 无音频流时提前释放休眠抑制锁

用户息屏当音箱，手机停止推流后忘了关 —— 插件会一直持有
`ScreenSaver.Inhibit` 锁，系统无法休眠，电池慢慢耗光。

原来只有 `IDLE_RESTORE_SECONDS`（5 分钟）后才放锁。现在加一条：
**无流满 90 秒就放锁，但不亮屏**。

为什么是 90 秒：

- 太短（30 秒）会在「暂停一下」时误放锁，用户回来点播放发现设备睡了
- 太长（5 分钟）就和 `IDLE_RESTORE_SECONDS` 重合，提前放锁失去意义
- 90 秒够覆盖「切歌、回消息、找下一首」这类停顿

**放锁不亮屏**是关键 —— 用户可能只是暂停，屏幕该保持关着。放锁只是
不再阻止系统按 SteamOS 自己的策略休眠。音频恢复时重新拿锁。

---

### 二、优化流畅度

#### 4. 高低频状态拆分

原来一个 `status()` 把「设备列表」和「播放进度」一起取，两者变化频率
差两个数量级。现在拆成 `fast`（进度、音量）和 `slow`（设备、编码器、
配置），各自按 `FAST_MS = 2000` / `IDLE_MS = 8000` 调度。

#### 5. 进度条本地补帧

播放进度原来完全跟着 `status()` 的 2 秒节拍跳。新增 `progress.ts`，
在两次真实数据之间按本地时钟补帧，进度条变成连续滑动而不是每 2 秒
跳一格。

#### 6. 单次 `status()` 超时保护

一次 `status()` 里十几个子进程，任何一个卡住都会拖死整轮。现在每个
子进程单独限时，超时的那一项降级成 `null`，其余照常返回。

#### 7. 2.4 GHz Wi-Fi 提示

A2DP 带宽吃紧时，2.4 GHz 频段会周期性爆音。检测到连的是 2.4 GHz
就提示切 5 GHz —— 这条提示比任何代码优化都管用。

---

### 三、改进使用逻辑

#### 8. 分页从 5 个精简到 4 个

原来「电源」页只有 104 行、两个控件，却占一个导航格子 ——
415px 里每格只有 ~70px，标签挤得很紧。

**拆分依据是使用频率，不是功能类别**：

| 控件 | 去哪 | 理由 |
|---|---|---|
| 息屏 | 播放页顶部快捷栏 | 每次当音箱用都会碰（核心场景就是关屏省电）|
| 静音断开 | 「更多」页 | 设一次就不动的配置项 |

新增 `QamQuickBar.tsx`：息屏 + 可发现开关并排，日常流程
「连手机 → 放歌 → 关屏」全程零切页。

#### 9. 错误条绑定一键修复

`bterr.py` 把错误翻译成人话后，用户还得自己切页找按钮。但错误码
已经明确告诉了我们该调哪个 RPC —— 直接给按钮。

新增 `ErrorBar.tsx`，覆盖：

| 错误码 | 按钮 |
|---|---|
| `adapterOff` | 解除蓝牙锁定 / 打开蓝牙 |
| `sepFailed` / `profileUnavailable` | 修复音频链路 |
| `createSocket` / `refused` | 重置配对 |

**故意不映射** `busy` / `timeout` / `pageTimeout` —— 这些本质是
「等一等」，给个「重试」按钮只是把用户已经在做的事包层壳。

技术细节（`org.bluez.Error.Failed` 原文）折叠在「技术细节」里，
默认不显示。

#### 10. 编码器「重连后生效」标记

A2DP 编码器只能在建链时协商，播放中切换不会立即生效。界面明确标出
这一点，避免用户以为切换失败。

#### 11. 依赖缺失不再伪装成「蓝牙已关闭」

原来 `bluetoothctl` 不存在时 `_main()` 直接静默返回，面板显示「适配器
未打开」—— 和「蓝牙真的关了」完全无法区分。

现在 `status()` 多返回一个 `unavailable_reason`，前端在 `ErrorBar`
之前先渲染一条依赖缺失横幅，直接说明缺的是哪个命令。

#### 12. 息屏模式的收口

息屏相关的状态散落在三处，收敛成一条路径，`DimOverlay` 用纯黑
（OLED 上真的省电，不是深灰）。

---

### 四、界面 UI 美化

#### 13. 正在播放卡片重建

针对 415px 宽度重新排布：封面 + 标题 + 艺术家 + 进度 + 传输键，
标题过长时走 `Marquee` 横向滚动，而不是省略号截断。

#### 14. 未知时长的脉冲线

蓝牙源没上报时长时（`0xFFFFFFFF` 哨兵），原来进度条显示 0% 让人以为
卡住了。现在换成一条脉冲线，表示「在放，但不知道放多久」。

#### 15. EQ 预设内联频响曲线

每个预设右侧画一条 111 行的内联 SVG 频响曲线，不用打开就能看出
是「低音增强」还是「人声突出」。

#### 16. 统一手柄焦点反馈

内联 style 拿不到「聚焦中」状态，所以统一焦点反馈走 CSS
（`styles.ts` 注入）：

- 左侧 2px 亮蓝竖条 —— 手柄盲操时视线只需扫左边一条线
- 底色切到 `surfaceActive` —— 比只换边框更容易在余光里看见
- 右移 2px —— 微弱位移感；**不能更大**，415px 里会让文字被裁

限定在 `[data-bt-row]` 上，不污染 Steam 自己的按钮。

#### 17. 两级卡片嵌套

外层卡片只做分组，内层卡片才是可聚焦单元 —— 视觉层级和操作层级对齐。

---

### 五、架构与测试加固

#### 18. `main.py` 拆分

2006 行 → 1555 行，48 个 RPC 按领域拆进 `rpc_mixins.py`（1228 行）
的五个 mixin：设备、音频、EQ、电源、诊断。

新增 `rpcbase.py`（115 行）放 `safe()` / `err_payload()` —— 放在
`main.py` 里会造成 `main → rpc_mixins → main` 的循环导入。

#### 19. 真机原始快照夹具（Golden Fixtures）

v3.8.1 ~ v3.8.8 有 5 个 bug 是「八套测试全绿但真机明显有问题」。
共同原因是：**手写的假数据比真机简单，掩盖了格式差异**。

新建 `fixtures/` 目录，存**未经修饰的原始输出**（含树线字符、
`(null)` 占位符、异常字段值），测试直接读文件、不做清理。共 10 个夹具：

| 文件 | 锁住的 bug |
|---|---|
| `wpctl-status-audio-video.txt` | Video 区块的 gamescope 被当成音源（v3.8.2）|
| `wpctl-status-idle.txt` | 空闲态不应报外部音源 |
| `pactl-cards-audio-gateway.txt` | `audio-gateway` 不含 `a2dp-sink` |
| `busctl-tree-bluez.txt` | `/avrcp/player0` 与 `/fd0` 两种路径 |
| `busctl-track-unknown-duration.txt` | `0xFFFFFFFF` 哨兵值（v3.8.7）|
| `busctl-track-normal.txt` | 微秒换算正确（v3.8.6）|
| `busctl-transport-codec-sbc.txt` | 编码器 0 就是 SBC，不能用真假值判断 |
| `busctl-transport-state-active.txt` | 字符串带引号，不剥引号判等会失败 |
| `busctl-transport-volume-64.txt` | 音量是 `q`（uint16）不是 `u` |
| `rpc-baseline.json` | 48 个 RPC 的清单，防止重构漏掉 |

⚠️ 文件缺失时**报错而不是跳过** —— 跳过等于静默失去保护。

#### 20. 测试从 8 套扩到 12 套

| 套件 | 检查内容 |
|---|---|
| `tests_dbus.py` | **237 项**：线格式编解码、信号路由、嵌套签名、标量宽度 |
| `tests_boot.py` | 21 项：真的启动插件、真的调全部 48 个 RPC |
| `tests_power.py` | 26 项：休眠/唤醒、卸载清理、可发现超时还原 |
| `tests_keepalive.py` | 20 项：保活循环、静音守卫 |
| `tests_frontend.py` | 5 项：编译前端纯逻辑模块后直接调用 |
| `tests_perf.py` | 含跨语言链路检查：后端字段前端有没有读、前端声明有没有人读 |

合计 **120 个 test 函数**，全部离线可跑（不需要 Deck）。

#### 21. 断言审计工具

`tests_perf.py` 里有大量 `"字符串" in 源码` 形式的断言。这类断言有一个
隐蔽陷阱：**它可能匹配到代码里的注释或文档字符串**，从而在功能被删掉
之后依然通过。

`audit_assertions.py`（255 行）用 AST 分析：先按绝对偏移量剥掉注释和
字符串字面量，再用 `SOURCE_VARS` 白名单筛出「被检查的变量确实是源码」，
最后只审计剩下的。285 条断言 → 62 条进入审计 → 8 条被报告 →
**人工核实全部 8 条为误报，零条空断言**。

---

### 修复的具体缺陷

这一版在重构过程中发现并修复了 9 个真机或潜在的缺陷：

| # | 缺陷 | 后果 |
|---|---|---|
| 1 | `rpc_mixins.py` 缺 21 个模块级全局 | **48 个 RPC 全部抛 `NameError`** —— 能 import、能继承、能构造，一调就炸 |
| 2 | `Message` 没有 `path` / `interface` / `member` 字段 | 所有信号被静默丢弃，订阅等于没做 |
| 3 | 读超时打断消息流 | 半个消息被消费，之后每个消息都解析成垃圾 |
| 4 | 嵌套 `a{sa{sv}}` 解码错误 | `InterfacesAdded` 解成乱码，设备列表永远空 |
| 5 | `Writer.value` 把 `b` 写成 1 字节 | 布尔值 `True` 解出来是 `False` |
| 6 | 编码器缓存只看 `state` 就返回 | 返回空编码器 —— 正是本版要修的问题 |
| 7 | 信号缓存从不失效 | 已断开的设备一直挂在列表里 |
| 8 | `clear()` 没清 `_events` | 重连后 `available()` 说谎 |
| 9 | 总线连接失败时错误文案写死「会话总线」 | 排查方向被带偏（实际连的是系统总线）|
| 10 | `n` / `q`（16 位）按 4 字节读 | 音量为 `q` —— **读出的音量是错的，且后续字段全部错位** |
| 11 | `volume_pct` 后端算了、前端不读 | 音源音量功能**完全没生效**，且不报错 |
| 12 | `status.tools` 声明了但没人读 | 每 2 秒白算 3 次 `which`，并误导后来人 |
| 13 | 卸载从不还原 `DiscoverableTimeout` | 卸载后 Deck **一直广播自己**，别人随时能搜到并连上 |

第 1 条尤其值得记：**重构后要问「有没有测试覆盖过被改动的执行路径」，
而不是「测试还绿不绿」** —— 8 套测试全绿，48 个 RPC 全是死的。

---

### 尚未做（需要真机）

- **D-Bus 信号订阅的真机验证**：编解码已按线格式规范实现、已用构造的
  真实字节流测过 201 项，但真实总线的信号格式与触发时机需要 Deck 确认。
  验证清单见 `VERIFY_390.md` B~J 组
- 重拍商店截图（界面有改动）
- 审查指南见 `REVIEW_390.md`

---

## [3.8.8] - 2026-12-08

**曲目信息与时长是两个独立判断**

真机现象：播放页显示曲名「HACK」、歌手「末吉秀太」，下面却写着
「对端设备未提供曲目信息」—— 自相矛盾。

**根因**：前端把进度条和那句提示绑在同一个条件上：

```tsx
{state.track && state.track.duration_ms > 0 ? <进度条/> : <未提供提示/>}
```

但 `duration_ms` 为 0 有两种完全不同的情况：

| 情况 | 该显示什么 |
|---|---|
| a) 对端真的没提供元数据 | 「未提供曲目信息」 |
| b) 给了曲名/歌手，但 Duration 是哨兵值 | 曲目信息有，只是没时长 |

真机撞到的是 b。**修复**：拆成两层判断 ——
有没有曲目信息看 `title`/`artist`，能不能画进度条看 `duration_ms`。
现在无时长时显示 `1:27 · 时长未知`。

---

## [3.8.7] - 2026-12-08

**0xFFFFFFFF 是 AVRCP 的「时长未知」哨兵值**

真机第二轮：一首 3 分钟的歌显示成 `71:34`，`duration_ms = 4294967`。

反推：`4294967 * 1000 = 4,294,967,000 ≈ 0xFFFFFFFF`（uint32 最大值）。
播放器填了它表示「我不知道时长」。按微秒换算后是 4294 秒 ≈ 71 分钟，
**恰好落在上一版 2 小时阈值之内**，所以没拦住。

AVRCP 1.3 §6.6（MPS Song Length）明确：`0xFFFFFFFF` = 时长未知。
现在按规范**精确匹配哨兵值**，不再靠经验阈值猜。

> 教训：v3.8.6 只看到「单位错了」就以为修完了，没有查规范里
> 完整的字段定义（含特殊值）。协议约定的哨兵值和经验阈值是两回事 ——
> 前者必须精确匹配。

---

## [3.8.6] - 2026-12-08

**AVRCP 的 Duration 单位是微秒，不是毫秒**

真机反馈：「卡片里边的歌曲时长获取失败，会显示 712582:47」。

反推：`712582:47` = 42,754,967 秒，而 busctl 原始值是
`42,754,967,000` —— 正好 1000 倍。

BlueZ 的 `org.bluez.MediaPlayer1.Track` 里，`Duration` 按 AVRCP 规范
（MPS 的 Song Length 属性）单位是**微秒**，代码一直当毫秒用。

顺带加了个防御：换算后超过 2 小时判为未知（单曲不会那么长）。

⚠️ `Position` **不受影响** —— 它确实是毫秒。这是 BlueZ 的已知不一致，
不能「顺手统一」。测试里专门锁住了这一点。

---

## [3.8.5] - 2026-12-08

**「能出声但界面说没在播放」—— live 检测用错了数据源**

真机：电脑连着、歌在放、Deck 正常出声，但播放页的「正在播放」一直是空的。

**根因**：`main.py` 用 `wpctl status` 的文本找蓝牙输入节点，但
**`wpctl status` 的 Sources 分节里根本不显示 `bluez_input`** ——
它只列真实声卡源（内置麦克风）。`bluez_input` 是 PipeWire 的虚拟
source，只在 `pw-dump` 的 `node.name` 里可见。

`a2dp.py` 早就改用 `pw-dump` 了（`has_input_node`），`main.py` 这里漏改。

连锁后果：

- 界面「正在播放」永远是空的
- 前端永远按 IDLE 间隔轮询（本可以 2 秒刷新）
- 音量归一化从未生效

**修复**：新增 `_find_bt_source()`，优先走 `pw-dump`，失败才退回文本匹配。
判定口径与 `a2dp.has_input_node` 统一。

---

## [3.8.4] - 2026-12-08

**把 BlueZ 错误码翻译成人话 + 处置动作**

真机截图里用户看到的是：

```
操作失败
connect failed: Failed to connect: org.bluez.Error.Failed br-connection-unknown
```

既没说发生了什么，也没说该做什么。而每种错误码其实都对应一个明确动作。

新增 `bterr.py`：**后端只认码、给 i18n key，文案全在前端**（这样中文
不会写进 Python）。覆盖 12 种常见错误：

| BlueZ 错误 | 显示给用户 |
|---|---|
| `br-connection-create-socket` | 手机拒绝了音频连接。请先在手机的蓝牙设置里「忘记」这台 Deck，再重新配对。 |
| `br-connection-unknown` | 连接被对端中断。请确认手机已把本机设为媒体音频输出。 |
| `Unable to select SEP` | 手机和本机无法就编码格式达成一致。试试「音质」页的「稳定优先」。 |
| `Device or resource busy` | 音频服务还在关闭上一个连接，等几秒再试。 |

三个设计取舍：

1. **一条错误只给一个主行动** —— 罗列三个方案等于没给方案
2. **认不出的不硬编** —— 返回 None，显示原文，不给可能误导的指引
3. **匹配按长度优先** —— 否则 `br-connection-unknown` 会抢走
   `br-connection-create-socket`

---

## [3.8.3] - 2026-12-08

**三个预设 RPC 的 `KeyError: 'label'`**

真机 SSH 直调 RPC 才发现：切换延迟档位时前端弹「失败」，但设置其实
生效了 —— 用户会以为没切成，反复点。

```
set_latency_profile("low") -> {'__bt_error__': "KeyError: 'label'"}
```

**根因**：后端读 `PRESETS[key]["label"]`，但这些字典里只有
**`label_key`（i18n key）**，没有 `label`。同一个错误在三处各有一份：

| RPC | 现象 |
|---|---|
| `set_latency_profile` | 切换延迟档位报错 |
| `set_codec_preset` | 切换编码器报错 |
| `set_eq_preset` | 切换均衡器报错 |

**修复**：改为回传 `label_key`，由前端 `t()` 翻译。
后端不该拼人话文案 —— 那会把中文写进 Python，也让后端和 i18n 表脱钩。

### 为什么测试没抓到

`tests_rpc.py` 只验证「RPC 存在且能调用」，不检查返回值结构；
`tests_api.py` 检查的是前端接口表。而这三个 RPC 的返回值是**运行时才拼**
的，静态检查看不到 `KeyError`。

新增 `test_preset_rpcs_return_label_key_not_label`：既断言三个 RPC 的
源码里不再出现 `["label"]`（只看代码行，排除注释），也断言三个预设
字典里确实**没有** `label` 键 —— 后者防止未来有人加了 `label` 让测试
误判为通过。

### 真机验证

装到 Deck 上逐个直调：

```
set_latency_profile("low")   -> {'ok': True, 'label_key': 'lat.low',       'latency_ms': 60}
set_codec_preset("quality")  -> {'ok': True, 'label_key': 'codec.quality', 'active_profile': ''}
set_eq_preset("bass")        -> {'ok': True, 'label_key': 'eq.bass',       'installed': True}
```

自检 13/13 通过，`Auto-gain failed` 刷屏为 0，`status.live` 为 `None`
（不再虚假「正在播放」）。

---

## [3.8.2] - 2026-12-08

**`wpctl status` 的 Video 区块被当成音频设备**

装完 v3.8.1 后真机日志每 2 秒刷：

```
Auto-gain failed: set node 93 volume failed: Node 93 does not support volume
```

**根因**：`wpctl status` 有**多个顶层区块**，Video 里也有 `Sources:`，
里面是 gamescope（`Video/Source`）。旧解析器只按二级标题切分、不区分
顶层区块，于是把 gamescope 收进 `sources` → `find_bt_input` 当成外部
音源 → `live` 非空。

连锁后果：

- 界面显示虚假的「正在播放」
- 每 2 秒尝试改 gamescope 的音量 → 日志无限刷屏
- 前端永远按 2 秒高频轮询 —— 白耗电

**修复**：`parse_status` 只在 **Audio 顶层区块内**收集节点。

⚠️ 兼容性：老版本 `wpctl` 输出没有顶层标题。用 `seen_top` 标记判断 ——
只有确实出现过区块标题时才启用过滤，两种格式都兼容（已加测试）。

新增 `test_video_section_sources_ignored`，用真机原始输出锁住行为。

---

## [3.8.1] - 2026-12-08

**真机截图暴露的 4 个 bug**

这一版全部来自用户提供的中英文界面截图。截图比测试更能发现问题 ——
四个 bug 里只有一个能被现有测试抓到。

### Bug 1：没连手机却显示「正在播放：filter-chain-…」

截图里最刺眼的一条：播放页写着

```
正在播放：filter-chain-ca...        外部音源
filter-chain-capture [Stream/...]
```

**根因**：均衡器开启后 PipeWire 会创建 `filter-chain-capture` 这个
**虚拟 source**（插件自己的处理节点）。`find_bt_input()` 的兜底逻辑是
「Sources 里不是内置设备的就当外部蓝牙源」，而 `filter-chain` 不在
内置关键词表里 → 被判定为 `external`。

**连锁后果**：

- 界面显示虚假的「正在播放」
- `_apply_auto_gain` 去改这个虚拟节点的音量（无效操作）
- 前端因为 `live` 非空，永远按 2 秒高频轮询 —— 白耗电

**修复**：把插件自己创建的节点名全部加入内置关键词表：
`filter-chain` / `combine-stream` / `bt-speaker-eq` / `bt-speaker-multi` /
`virtual` / `stream/input/source`。

顺带覆盖了多输出（combine-stream）的同类问题。

### Bug 2：蓝牙耳机显示成笔记本图标

截图里 `Redmi Buds 6` 是电脑图标。

**根因**：前端只判断 `icon.includes("phone")`，其余一律回退成笔记本。
但 BlueZ 对耳机返回的 `Icon` 是 `audio-card`。

**修复**：按 freedesktop 图标名完整映射 —— 手机 / 耳机 / 键鼠 / 电脑，
未知类型用通用蓝牙图标（**比错误地显示成电脑诚实**）。

### Bug 3：电源页标题重复

截图里「息屏当音箱（继续播放）」连着出现两遍 —— 标题和按钮用了同一个
i18n key。新增 `qam.dimSection` 给标题。

### Bug 4：音质页太长，延迟档位被截在屏幕外

截图里延迟档位只露出半行。

**根因**：三组选项（编码器 3 + 延迟 3 + 均衡器 5 = 11 项）每项都带描述，
总高度超过 QAM 视口。

**修复**：`QamOptionRows` 加 `compact` 模式 —— **只给选中项显示描述**。
这是「可扫描性」优先于「信息完整」的取舍：描述是辅助，
而**看得到有哪些选项**才是首要的。

### 顺带改进

- 折叠组加了内容摘要（收起时显示），不展开也知道里面有什么

### 测试

新增 `test_filter_chain_not_treated_as_external_source`：
断言 `filter-chain` / `combine-stream` / `bt-speaker-eq` 都不被当成外部
音源，同时**真实的蓝牙源仍能识别**（避免修过头把真设备也过滤掉）。

九套测试全部通过。

### 截图

README 与 `docs/screenshots/` 换成新的 5 分页中英双语截图。
旧的全屏页截图（01/03~09）已删除 —— 那个界面不存在了。
新截图里仍然可见上面 4 个 bug，因为拍的是 v3.8.0；
`docs/screenshots/README.md` 逐张标注了「这张拍的是哪个已修的 bug」。

---

## [3.8.0] - 2026-12-08

**删除全屏页：所有功能并入 QAM 的 5 个分页**

用户要求「尽量往删除全屏页的方向上靠拢」。这一版把 `BtSpeakerPage.tsx`
和 `views/page/` 四个 Tab（设备 / 设置 / 均衡器 / 诊断）全部删掉，
功能并入 QAM。

### 为什么可以删

原来保留全屏页的理由是「有些东西需要宽度」：扫描列表要信号条、
AutoEQ 要多行粘贴框、诊断要长文本。实测后发现这些顾虑都过重：

- 扫描设备行在 415px 里放得下（图标 16 + 名称自适应 + 按钮 56 ≈ 390px）
- textarea 是**竖向**长的，宽度需求不高
- 诊断清单改成单列（第一行 ✓/✗ + 名称，第二行详情）反而更好读

### 怎么在窄栏里放下原来 4 个 Tab

不是把宽屏布局压窄，而是**把低频操作藏进展开层**：

| 原 Tab | 现在的去处 |
|---|---|
| 设备 | 「设备」页：改名、扫描、已配对列表；点 `⋯` 展开信任/修复/重新配对/移除 |
| 设置 | 「更多」页：三个行为开关常显，其余进「音频优化」「高级」折叠组 |
| 均衡器 | 「音质」页：预设内联，「粘贴 AutoEQ 曲线」折叠 |
| 诊断 | 「更多」页 →「诊断」折叠组 |

判断标准：**日常操作在表层，一次性配置在折叠层。**

### 审核中发现的重叠与冲突

删之前先做了完整审核，发现 QAM 和全屏页有 **10 处功能重叠**，
其中 8 个是「两处都能改同一个设置」：

`codec_preset` / `latency_profile` / `silence_disconnect` / `multi_output`
/ `auto_start` / `keep_alive` / `resume_restore`

风险是「在 A 改了、B 显示旧值」（两边轮询间隔不同），用户会以为没生效。
删除全屏页从根上消灭了这类问题。

顺带修了全屏页的重复标题：`set.behavior` 和 `set.sysinfo` 各出现两次，
而且顺序错乱（「行为」里装的是延迟档位，「系统信息」里装的是多输出开关）。

### 两个功能回归（已修）

删除过程中发现两处功能丢失 —— 后端 RPC 都在，但界面入口没了：

- **音量归一化**（`set_volume_baseline` / `reset_volume_baseline`）
- **重新配对**（`repair_device`）

已补回，并新增 `test_no_feature_lost_after_full_page_removal`
逐项断言 25 个功能入口都在。

### 清理

- i18n 从 270 个 key 降到 200 个（删掉全屏页遗留的死文案，中英同步）
- 删除 `views/page/` 4 个文件 + `BtSpeakerPage.tsx` + 已废弃的
  `QamConnect.tsx`

九套测试全部通过。

---

## [3.7.0] - 2026-12-08

**修两个 QAM 导航 bug，并按 SteamOS 语言重做视觉**

### Bug 1：点击选项返回后，整个插件面板被收起

真机反馈：「点击选项返回后会退回插件主面板」。

根因：编码器 / 延迟档位用的是 `DropdownItem`，它会弹出 **Steam 的原生
菜单**（ContextMenu）。选中后菜单关闭，`NavigationManager` 要把焦点还给
QAM 里的触发元素；恢复失败时会走「关闭当前侧栏」的兜底路径 ——
而 QAM 面板本身就是侧栏，于是整个面板被收起。

这是 Steam 的内部行为，插件改不了。所以**不用弹出菜单**：改成内联选项行
（`QamOptionRows`），选中后焦点留在原地，没有焦点往返。

附带好处：2~5 个选项时全部可见，比「点开再看」更快。

### Bug 2：扫描设备跳到全屏页

真机反馈：「扫描设备会跳到之前的全屏面板上」。

原设计认为扫描列表需要宽度（名称 + 信号条 + 按钮），QAM 塞不下，所以给了
一个跳转入口。但这一跳的实际代价很高：

- 画面被全屏页盖住，游戏被打断
- 回来还要再点一次
- 用户的心智是「我在这里点扫描，结果就该出现在这里」

实测 QAM 的 ~415px 放得下紧凑版设备行（图标 16 + 名称自适应 + 配对按钮 56
≈ 390px），所以内联。QAM 版只保留「配对 / 连接」，管理操作（信任 / 修复 /
移除）留给全屏页 —— 在 QAM 里用户要的就是「快速连上」。

### Bug 3（顺带修）：打开全屏页前不收起侧栏

「返回后退回主面板」还有一半原因：`Navigation.Navigate()` 把新路由推上
导航栈时 QAM 还开着，返回时 Steam 会先弹掉侧栏。现在统一走
`openFullPage()`：先 `CloseSideMenus()` 再 `Navigate()`，
导航栈里只剩「全屏页 → 主面板」一层。

### 视觉：从「圆润」改为「硬朗清爽」

用户反馈：「可以把界面改的硬朗清爽一些，更贴合 steamos 的 ui 设计风格」。

旧设计的问题：`RADIUS.md = 18px`（胶囊形），配上 `rgba(255,255,255,0.045)`
半透明白底和多重边框，视觉上「软」且噪音多 —— 和 SteamOS 自己的界面放在
一起像两个应用。

SteamOS 的原生语言是：小圆角、少用半透明、边框极淡、紧凑。所以：

| 项目 | 旧 | 新 |
|---|---|---|
| 按钮/卡片圆角 | 18px / 11px（胶囊） | 3px / 4px（近方角） |
| 表面色 | `rgba(255,255,255,0.045)` 半透明 | `#1a222c` 不透明色阶 |
| 边框 | `rgba(255,255,255,0.07)` | `rgba(255,255,255,0.06)`（更淡） |
| 强调色 | `#4c9aff` | `#1a9fff`（Steam 的蓝） |
| 分页条 | 每项一个胶囊背景块 | 文字 + 选中项底部一条线 |

`RADIUS.full`（999）保留给状态点、头像这类**真的该是圆的**东西 ——
不是所有东西都该变方，圆形状态点是通用视觉语言。

半透明底换成不透明色阶的原因：半透明白叠在深色上，在 QAM 的半透明背景里
会显得「发灰」，而且和 Steam 自己的面板叠加时颜色不可控。

### 结构整理

`QamSection` / `QamBtn` 抽到 `views/qam/parts.tsx`。原来它们分别放在
`QamAudio` / `QamConnect` 里，导致其他分页反向依赖那两个文件
（`QamConnect` → `QamAudio` 只是为了拿一个标题），依赖方向混乱。
现在依赖是单向的：所有分页 → `parts`。

### 测试

新增 3 个回归测试，共 15 项断言：

- `test_qam_uses_inline_options` —— 锁住「QAM 不用 DropdownItem」，
  防止以后为了省空间又把它加回来
- `test_qam_scan_is_inline` —— 锁住扫描内联、卸载时停后端扫描、
  连接页不再跳全屏页
- `test_open_full_page_closes_qam_first` —— 锁住「先 CloseSideMenus
  再 Navigate」的**顺序**（顺序错了 bug 就回来了）

八套测试全部通过，i18n 260 个 key 中英对齐。

---

## [3.6.0] - 2026-12-08

**QAM 面板分页：不再是一条越堆越长的滚动列表**

### 为什么要分页

v3.5.0 把编码器 / 延迟档位 / 静音断开搬进 QAM 之后，面板变成了这样一条
单列长滚动：

```
状态摘要 → 可发现开关 → 已连接设备 → 协商提示 → 播放卡片
→ 音量 → 增益 → 3 个设置 → 息屏 → 复制报告 → 全屏入口 → 版本号
```

问题不在长度本身，而在于**它只会越来越长**：每加一个功能就得往下堆一截，
用户要滚很久才能找到想要的东西。这就是「打架」。

### 按使用场景切，不按控件大小切

用户找东西是**按意图**找的（「我想省电」→ 电源页），不是按控件形态找的。
所以 5 个分页按场景划分：

| 分页 | 内容 | 什么时候来 |
|---|---|---|
| **播放** | 正在播放卡片、音量、增益 | 放歌时最常看 |
| **连接** | 可发现开关、已连接设备、A2DP 协商、扫描入口 | 配对 / 断连 |
| **音质** | 编码器、延迟档位、均衡器 | 换耳机、有干扰 |
| **电源** | 息屏、静音断开 | 想省电 / 收尾 |
| **更多** | 自动行为开关、诊断、全屏入口 | 一次性配置 |

状态摘要（蓝牙开关 / 可发现 / 连接数）和版本号**不随分页切换** ——
它们是全局状态，每页都该看得见。

### 分页条为什么自己写

`@decky/ui` 有 `Tabs`，但它是给**全屏设置页**设计的：横向排列、带下划线、
内边距较大。4 个英文标签（Devices / Settings / Equalizer / Diagnostics）
在 QAM 的 ~415px 内容区里会溢出。

自己写的 `QamTabs` 有三个约束：

1. **`flex: 1` 均分**，不按文字宽度自适应 —— 自适应会让相邻标签在切换时
   左右乱窜，整条看起来在抖
2. **字号 12 / 内边距 6px**：均分后每格约 95px，"Diagnostics" 也放得下
3. **只挂 `onActivate`，不挂 `onClick`** —— Steam 在焦点元素上按 A 键会
   调用 onActivate **并且**合成一次 DOM click，两个都挂就是双触发
   （这个坑全屏页的 TabBar 早踩过）

### 分页状态刻意不持久化

每次打开 QAM 都从**播放**页开始。把当前页存进 settings 会让用户偶尔打开
一次却停在「更多」页，还得先切回来 —— 打开 QAM 最可能想看的是播放状态。

### 没有搬过来的东西

判断标准是「**改一次就不再动的，不该占 QAM 的位置**」：

- 扫描配对（设备行要名称 + 信号条 + 按钮，窄栏压成一行就没了信号强度）
- AutoEQ 曲线导入（多行粘贴框）
- 音箱优化、音量归一化、抖动排查（一次性配置）
- 12 项自检、200 行日志（需要读长文本）

这些都留在全屏页，并在「更多」页给了入口。

### 测试

新增 `tests_perf.py::test_qam_is_paginated`，12 项断言：分页条存在且均分、
不挂 onClick、5 个分页都接线、状态用 useState 且默认播放页、4 个分页文件
都在。

同时修了一个**测试脆弱性**：`test_a2dp_stale_state` 和
`test_qam_has_high_frequency_settings` 原来写死读 `Speaker.tsx`，
拆文件后会假失败。现在改为读「外壳 + views/qam/ 全目录」——
仍然锁住「功能在 QAM 里」这个真实意图，但不再绑定文件名。

八套测试全部通过，i18n 260 个 key 中英对齐。

---

## [3.5.0] - 2026-12-08

**QAM 优先：三个最常改的设置不用再跳全屏页**

### 为什么要改

编码器、延迟档位、静音断开是实际使用中改得最频繁的三项 ——
换手机要调编码器，Wi-Fi 干扰大要调延迟，换耳机要调静音断开。
而它们原来只能走：

```
QAM →「设备/设置」→ 全屏跳转 → 滚动找到 → 改 → 返回
```

在游戏里这一跳会把画面切走。代价远高于控件本身的复杂度。

### 为什么只搬这三项

它们是「N 选一 / 单值」的小控件，QAM 的 415px 内容区放得下。
剩下的能力需要宽屏和键盘，**刻意留在全屏页**：

| 能力 | 为什么留在全屏页 |
|---|---|
| 扫描配对 | 设备行要放名称 + 信号条 + 按钮，窄栏只能压成一行 |
| AutoEQ 粘贴 | 多行 textarea，占位示例本身就要 3 行 |
| 诊断报告 / 日志 | 整段纯文本，200 行日志在窄栏里读不了 |
| 12 项自检 | 每项「✅ 名称 — 详情」，两列布局 |

所以这不是「把全屏页搬空」，而是**重新分工**：QAM 管日常，全屏页当高级控制台。

### 新增：QAM 直接复制诊断报告

PR #1206 审核者 `ynhhoJ` 的顾虑是用户看不懂日志、没法自己解决问题。
全屏页早就有这个按钮，但用户报问题时通常正卡在游戏里 ——
让他先跳一次全屏页，等于把自助排查的门槛抬高一跳。

现在 QAM 里一个按钮直达，不需要离开游戏。

### 实现要点

**滑杆必须防抖。** `SliderField` 只有 `onChange`，拖动过程中**每一格**
都会触发一次。0~600 / 30 = 21 档，直接在回调里调后端 + refresh
就是二十来次 RPC，每次 refresh 还要 fork 一堆命令。所以拖动只改本地草稿，
停手 400ms 后才提交一次，卸载时清掉定时器。

**下拉菜单用原生 `DropdownItem`。** 它是 Steam 自己的菜单组件，
手柄导航和焦点行为由 Steam 管理，比自绘列表可靠 ——
而且菜单弹层不受 QAM 面板宽度限制。

**文案复用而非重写。** 预设名称直接用后端返回的 `label_key`
（`codec.*` / `lat.*`），和全屏页是同一套，不会出现两处翻译不一致。

### 测试

新增 `tests_perf.py::test_qam_has_high_frequency_settings`，13 项断言：
三个控件在场、调的是对应后端接口、滑杆有草稿状态与定时器且卸载时清理、
复制报告走剪贴板，并且**全屏页和诊断 Tab 仍然存在**（防止以后
「简化」时把它删掉）。

八套测试全部通过，i18n 249 个 key 中英对齐。

---

## [3.4.4] - 2026-12-08

**修：看护把活着的插件当成死了，每 2 分钟把屏幕点亮一次**

真机反馈：

> 测试没有 5 分钟背光又亮起来了

看护日志（12:56:39）：

```
panel is off and there is no plugin heartbeat; waking it
```

看护没看错——在它眼里心跳确实不存在。问题是**两边看的不是同一个文件**：

```
插件（Decky 后端，没有 XDG_RUNTIME_DIR）  /tmp/bt-speaker-guard/heartbeat
看护（systemd 用户单元，一定有）          /run/user/1000/bt-speaker-guard/heartbeat
```

这两个路径永远对不上，于是看护把活着的插件判成死了，每 2 分钟唤醒一次面板。

### 修法

**1. 心跳路径改成固定绝对路径**

`heartbeat_path()` 不再从 `XDG_RUNTIME_DIR` 推导，直接返回常量；生成的看护
脚本也引用同一个字面量。环境差异再也无法把两边拆开。

**2. `systemctl --user` 补上会话环境变量**

`_systemctl_user()` 现在导出 `XDG_RUNTIME_DIR` 和 `DBUS_SESSION_BUS_ADDRESS`。
没有它们，Decky 后端调 `systemctl --user` 会报
`Failed to connect to user scope bus via local transport` —— 这正是
「单元文件明明写对了，安装却报失败」的原因。`btutil.py` 早就为
`bluetoothctl` 处理过同样的问题。

**3. 安装结果按事实判定**

不再因为 `daemon-reload` 在降级环境里跑就报失败，改为验证单元文件是否存在、
定时器是否 `active`。

### 真机验证

| 检查项 | 结果 |
|---|---|
| 两边路径一致 | PASS |
| 心跳 mtime 持续推进 | PASS |
| 心跳新鲜 → 面板保持关闭 | PASS |
| 心跳过期 → 面板被唤醒 | PASS |

### 测试

新增断言：固定路径不随 `XDG_RUNTIME_DIR` 变化，且看护脚本引用的路径必须与
Python 写入的完全一致。九套测试全部通过。

---

## [3.4.3] - 2026-12-08

**修：息屏后卡死，屏幕再也亮不回来**

真机事故：

> 现在息屏卡死，没法亮屏了

当时 Deck 还能 SSH 进去，DRM 状态是 `dpms=Off enabled=disabled`，
只能手动唤醒救回来。

### 根因：关屏状态存在 Gamescope 里，不在插件里

`display_sleep` 的关闭状态由 **Gamescope 合成器**保存，插件进程里只有一份
内存副本。插件一旦重启（Decky 重启、插件重载、崩溃），内存状态清零：

- 没有 guard 在跑（`_start_guard()` 只在 `enter()` 里调用）
- 没有任何人知道面板还关着
- 前端遮罩也随重启消失，输入事件无人接管

结果就是永久黑屏。**进程内的任何定时器都救不了**，因为进程已经死了。

### 三层防护

**1. 启动自愈**

每次启动读一次 DRM 状态（`screen.read_dpms()`），发现上次遗留的关屏就立刻唤醒。

**2. 进程外看护（systemd 用户定时器，每 2 分钟）**

独立于插件进程存在。插件不在了、面板还关着，就唤醒它。
不需要 root，开机自启，`--collect` 自动清理。

**3. 心跳判据（不是音频判据）**

前两版都试图用「有没有音频在流」判断，**真机两次失败**：

`bluez_input` 节点在**手机连着但不放歌**时依然是 `state=running`
（`pw-top` 里也是 R）。于是看护认定「有音频」，拒绝唤醒 ——
卡住的面板永远黑着，正是要修的那个事故。

真正该问的是「**插件还在管这块面板吗**」：

- 插件活着 → 它有自己的定时器（音频判据、5 分钟静音恢复、12 小时上限），
  看护什么都不做
- 插件死了 → 面板若还关着，就是必须救的孤儿状态

所以插件每 10 秒 touch 一个心跳文件，看护只在心跳超过 60 秒没更新时接手。

### 踩坑记录：不要内联 Wayland 协议

看护最初为了「不依赖插件」把协议代码内联进 shell，结果消息长度算错：

```python
words(3, 8 << 16 | 3)    # 错：长度必须含 8 字节头
words(3, 16 << 16 | 3)   # 对
```

Gamescope 回 `wl_display.error: gamescope_private`，唤醒**静默失败** ——
而失败路径恰好是最需要它工作的场景。

现在改为复用已验证的 `gamescope.py`。

### 踩坑记录 2：插件目录不能写死

看护脚本是**安装时**生成的。如果那时插件还在临时目录
（如 `~/bt-lab343/...`），写死的路径在正式安装后就失效，
看护会 import 不到 `gamescope` 而静默失败。

现在按优先级在**运行时**解析：`BT_SPEAKER_PLUGIN_DIR` →
`~/homebrew/plugins/decky-bt-speaker` → 生成时的目录（兜底）。

### 踩坑记录 3：`.replace()` 里不能用 `.format()` 的转义

那段用 `.replace()` 拼装，却沿用了 `.format()` 的双大括号写法，
shell 收到 `${{VAR:-}}` 后报 `bad substitution`，看护直接 `rc=1` 退出 ——
**又是在最需要它的路径上失败**。

已加回归测试：脚本里不能残留 `{{` / `}}`，且必须在 `sh -n` 下语法正确。

### 真机验证

| 场景 | 期望 | 结果 |
|---|---|---|
| 心跳新鲜（插件活着） | 不动面板 | PASS |
| 心跳过期（插件死了） | 唤醒面板 | PASS |
| 无心跳文件 | 唤醒面板 | PASS |

### 卸载清理

卸载时移除定时器、取消心跳任务、删除心跳文件，不留残留。

### 测试

新增 `test_panel_guard`，覆盖 DRM 读取、看护单元、心跳判据、
gamescope 复用与 main.py 接线。九套测试全部通过。

---

## [3.4.2] - 2026-12-08

**修：播放中爆音、突然没声音，暂停再播又正常**

真机反馈：

> 播放过程出现了爆音，没音的现象，暂停后再播放就正常了。

### 根因：用户级 WirePlumber 配置从未生效

系统 `/etc/wireplumber/wireplumber.conf.d/bluez.conf` 里写的是**字符串**：

```
bluez5.roles = "[ a2dp_sink a2dp_source hfp_ag ]"
```

而插件生成的两份配置写的是**数组**：

```
bluez5.roles = [ a2dp_sink a2dp_source ]
bluez5.codecs = [ sbc_xq aac sbc ]
```

WirePlumber 0.5.18 合并用户配置时类型不兼容，**整条跳过**：

```
wp-json-utils: skipping merge of bluez5.roles as JSON values are not
compatible containers
```

于是这些关键配置**从来没有生效过**，造成两个后果：

**1. 设备被协商成 `audio-gateway` 而不是干净的 `a2dp-sink`**

系统默认角色仍带 `hfp_ag`（通话网关），手机因此把 Deck 当成双向网关。
真机上蓝牙卡的 profile 列表只有 `off` 和 `audio-gateway`，
**根本没有 `a2dp-sink`**，`pactl set-card-profile ... a2dp-sink` 报
`No such entity`。

**2. 编码一直是 `aptx_hd`**

`bluez5.codecs` 同样被跳过，于是走系统默认协商，真机落到 `aptx_hd` ——
带宽最高、延迟最低（`node.latency = 512/48000` ≈ 10.7 ms）。
而真机上 WiFi 在**信道 1（2412 MHz）**，与蓝牙共用 2.4G 频谱，
干扰下极易爆音断流；暂停再播重建缓冲就恢复，与反馈完全吻合。

### 修法

把两份配置里的 `bluez5.*` 列表值全部改成**字符串**，与系统配置类型一致：

```
bluez5.roles     = "[ a2dp_sink a2dp_source ]"
bluez5.hw-volume = "[ a2dp_source ]"
bluez5.codecs    = "[ sbc_xq aac sbc ]"
```

### 真机验证

修复后：

| 检查项 | 修复前 | 修复后 |
|---|---|---|
| `wp-json-utils` 合并警告 | 有 | **消失** |
| 适配器 UUID | 含 `Handsfree Audio Gateway` | **只剩 A2DP 收发两角色** |
| 编码（stable 预设） | `aptx_hd` | **`sbc`** |

（编码确实随预设切换，说明 `bluez5.codecs` 这次真的生效了。）

### 建议

真机上 WiFi 在 2.4G 信道 1，与蓝牙频谱重叠。若仍有爆音：

- 在插件里把音质预设切到 **Stable（纯 SBC）**
- 或把 WiFi 换到 5G 频段

### 测试

新增回归测试，把「`bluez5.*` 列表必须写成字符串」钉死，
覆盖 `bt.WP_CONF_TEMPLATE` 与 quality 的三个预设。
九套测试全部通过。

---

## [3.4.1] - 2026-12-08

**修：点息屏后 5~10 分钟屏幕自己亮回来**

真机反馈（2026-12-07）：

> 我发现点击息屏后，它会在一段时间后重新亮屏。
> 据我观察，大概是 5-10 分钟左右会重新亮屏。

### 根因

`MAX_DIM_SECONDS = 300` 被当成「**无条件** 5 分钟恢复」，而「当音箱」的
使用场景恰恰是「一直有音频、用户不碰 Deck」—— 等于必然踩中。

更糟的是**两条路径各自触发一次**：

| 位置 | 行为 |
|---|---|
| 后端 `dimsession._guard()` | 每 5 秒检查 `Dimmer.timed_out()`，超过 300 秒就 `exit()` |
| 前端 `Speaker.tsx` 的 `dimTimer` | `setTimeout(exitDim, max_seconds * 1000)`，同样 300 秒 |

用户观察到的「5-10 分钟」正好对应 300 秒到点、加上唤醒过程的感知延迟。

### 修法

判据从「**息屏了多久**」改成「**多久没有音频了**」：

```
有音频在播          → 一直保持息屏，不受时间限制
没音频超过 300 秒   → 自动恢复（防止用户被困黑屏）
无论何种情况        → 不超过 12 小时绝对上限
```

具体改动：

- `screen.py`：新增 `IDLE_RESTORE_SECONDS = 300`（无音频恢复时限）与
  `MAX_DIM_SECONDS = 12 * 3600`（绝对上限）；`Dimmer` 新增
  `note_audio()` / `idle_elapsed()` / `timeout_reason()`，
  `timed_out()` 改为按「无音频时长」判断
- `dimsession.py`：`_guard()` 每轮先观测音频（复用已有的
  `a2dp.has_input_node()` 强判据，走共享缓存不多 fork），再判断超时；
  探测失败时**保守返回「在播」**——宁可继续息屏，也不要因一次探测异常点亮
- `Speaker.tsx`：**删掉前端 `dimTimer`**，不再用「息屏时长」做定时器；
  改为轮询后端 `screen.dimmed`，后端自己恢复时前端同步撤掉遮罩
- `types.ts` / `i18n.ts`：新增 `idle_restore_seconds` / `idle_elapsed`
  字段与说明文案

### 保留的安全网

- **任何输入立即恢复**（`DimOverlay` 捕获键盘 / 手柄 / 触摸）—— 这才是
  真正救命的路径，与息屏时长无关
- 组件卸载时恢复
- 绝对上限 12 小时

### 测试

新增 `test_dim_timeout_uses_audio` / `test_dim_timeout_not_dimmed`，
把新语义钉死（「有音频时息屏 1 小时不超时」是核心回归项）。
九套测试全部通过。

---

## [3.4.0] - 2026-12-07

**真关屏 + 真的不会自动休眠（真机验证）**

这个版本解决的是 v3.3.x 一直没解决的两个实际问题，全部在
**Steam Deck LCD / SteamOS 3.9.5 / 游戏模式 / 电池供电 / 普通 deck 用户**
上实测确认。

### 1. 关屏：从「压亮度 + 黑遮罩」改成真正断电关闭

旧方案有两个硬伤：`brightness=0` 会被内核钳制到最小值，屏幕仍微微发亮；
`bl_power` 是 root 只读，而且即使 `chmod` 后写进去驱动也完全不理。
所谓「关屏」只是盖了一层黑色遮罩，显示输出一直是 `DPMS On`。

新方案用 Gamescope 的 `display_sleep` 请求（`gamescope.py`，纯标准库实现
Wayland 线协议）。真机结果：

```
关屏前: dpms=On  enabled=enabled
关屏后: dpms=Off enabled=disabled   ← 背光真的灭了
恢复后: dpms=On  enabled=enabled
```

只关**内屏**，不动外接屏。Gamescope 不可用时自动降级回压亮度，
并在界面里明确标注「只是调暗」，不假装成功。

### 2. 防休眠：从拿不到的 logind 锁改成 Steam 自己的抑制

旧方案 `systemd-inhibit --mode=block` 必然被 polkit 拒绝，真机原文：

```
Failed to inhibit: Access denied as the requested operation requires
interactive authentication.
```

这正是用户报的 `access denied`。新方案改用 Steam 在会话总线上提供的
`org.freedesktop.ScreenSaver.Inhibit`，拿一个 cookie（`inhibit.py`）。
cookie 的生命周期等于**申请它的那条 D-Bus 连接**，所以用纯标准库的
`dbusmini.py` 自己持有一条长连接 —— `busctl` 一次性调用退出即释放，无效。

真机对照实验：

| 条件 | 结果 |
|---|---|
| 不持 cookie（对照） | 294 秒自动变暗，15 分钟自动休眠 |
| Valve `LowPowerMode1` 句柄 | 仍按 15 分钟休眠，拦不住 |
| logind block 锁 | `Access denied` |
| **持 Steam cookie 17 分钟** | **不变暗、不休眠、音频全程 running** |
| 持 cookie 时手动挂起 | 仍被允许（`BlockInhibited` 为空） |

### 3. 性能

| 状态 | CPU | 唤醒 | 内存 |
|---|---|---|---|
| 空 Python 进程 | 0.000 s | 1 | 12.7 MB |
| 持 cookie | 0.000 s | 1 | 16.6 MB |
| 持 cookie + 关屏连接 | 0.000 s | 1 | 18.4 MB |

持 cookie 时**不轮询**，D-Bus 连接空闲时完全阻塞，CPU 占用为零。

### 变更

- 新增 `gamescope.py`：内屏开关，纯标准库 Wayland 实现
- 新增 `dbusmini.py`：最小 D-Bus 客户端，用于长连接持有 cookie
- 新增 `tests_dbus.py`：98 项协议编码与安全边界测试
- `inhibit.py`：新增 `SteamInhibitor`（主路径），`LogindInhibitor` 降为降级路径
- `screen.py`：`Dimmer.dim()` 优先真关屏，返回新增 `panel_off` / `method`
- `dimsession.py`：状态新增 `panel_off` / `inhibit_mechanism`
- 前端：区分「真关屏」与「只是调暗」两种状态
- 修正 `tests_store.py`：`dbusmini` 曾被误判为第三方包 `dbus`

### 已知限制

- Gamescope 的 `display_sleep` 是**私有协议**，上游明确写了不保证兼容。
  失败时降级到调暗，不会崩溃。
- 未验证 OLED 机型、外接显示器、Steam 客户端更新后的长期稳定性。
- 手动挂起只验证了 `CanSuspend` / `BlockInhibited` 未被改动，
  没有真的按电源键走一遍。

---

## [3.3.7] - 2026-12-07

**息屏拿不到抑制锁时，说人话**

真机反馈（PR #1206，`Jenomorph`，Beta v4.0.0-2）：

> Turn off Screen (keep playing) button does not function,
> `screen failed to inhibit: access denied as requested`

**功能其实没坏** —— 屏幕关了、音乐还在放。坏的是「防自动挂起」：那个锁
没拿到，系统仍会在闲置后挂起 Deck，音频链路随之断开。但用户看到的是
`systemd-inhibit` 的原始报错，完全不知道发生了什么、该怎么办。

### 根因（已查证）

`block` 类型的抑制锁需要 polkit 授权，而**默认策略只授予登录会话内的进程**。
Decky 插件后端以用户身份运行，但在 logind 会话之外，所以必然被拒。

这是 Decky 的架构限制，不是本插件的 bug —— 任何用户级服务拿 `block` 锁都会
遇到同样的墙。systemd 作者 Lennart Poettering 描述过同样的区别：

> if you request an inhibitor from a login shell you get policykit privs because
> of the default policy
>
> — https://lists.x.org/archives/systemd-devel/2020-January/043940.html

### 改法：不修「限制」，修「沟通」

**刻意不做**的事：

- 不给插件加 `root` 标志 —— 为了一个便利功能，代价是更严的商店审核和
  用户的额外信任
- 不附带 polkit 规则 —— 同样需要 root
- 不引导用户手动装规则 —— 破坏开箱即用

**实际改动**：

1. 后端新增 `_explain_failure()`，把 `systemd-inhibit` 的原始 stderr 翻译成
   人话。四种情况分别处理：权限被拒 / 命令缺失 / 空错误 / 未知错误。
   每种都说明「屏幕已关但可能挂起」+「怎么办」。
2. `hold()` 的返回值拆成两个字段：`error` 给人看（人话），`raw` 留原文
   （诊断页和日志仍能看到 `access denied as requested`）。
3. 前端 toast 不再拼接原始错误，只显示后端给的 `error`。
4. i18n 文案更新（中英双语）：标题从「蓝牙可能会断」改成「屏幕已关闭，
   但自动挂起仍然生效」——更准确。
5. README 补「息屏无法阻止 Deck 自动挂起」一节（中英双语），说明限制、
   实际影响、以及「在 Steam > 设置 > 电源 里调高或关闭闲置休眠」的解决办法。

### 测试

`tests_offline.py` 新增 `test_inhibit_error_translation`，10 项断言覆盖四种
错误映射和 `raw`/`error` 字段分离。7 个测试套件全绿。

---

## [3.3.6] - 2026-12-07

**后端所有面向用户的字符串改为英文**

来源：PR #1206 审核者 `ynhhoJ` 的提问。

> You are using a lot of Chinese strings/text in your code.
> I'm worried that most of the users wouldn't be able to read the logs in
> Chinese and fix the issue by themselves...
> I will wait for answer to understand if I should make a review to this plugin

**这个意见是对的。** 这些字符串有两条路到达用户：

1. `_log()` 写入 `~/homebrew/logs/Bluetooth-Speaker/bt-speaker.log` ——
   这是用户自助排查问题时唯一能看的东西
2. `_safe` 装饰器把 `str(e)` 原样回传给前端并弹 toast ——
   所以 `raise BtError("中文")` 会直接显示在界面上

英文用户看不懂，确实没法自己修。

### 改动范围

| 类别 | 数量 |
| --- | --- |
| `_log()` 日志字符串 | 126 处 |
| `raise *Error()` 异常信息 | 39 处 |
| **合计** | **165 处** |

涉及 12 个模块：`a2dp` / `bt` / `dimsession` / `eq` / `focus` / `inhibit` /
`main` / `metadata` / `output` / `power` / `quality` / `screen` / `silence`。

### 没有改的部分

**界面文案不动。** 前端已经走 i18n（EN / ZH 各 239 个 key），
中文用户看到的仍然是完整中文界面。这次只改后端输出。

### 新增回归测试

`tests_store.py` 增加 `test_backend_strings_english`：
扫描所有后端 `.py`，断言 `_log()` 和 `raise *Error()` 的字面量里
不含中文字符。以后新增代码如果混入中文会立刻失败。

7 个测试套件全绿。

---

## [3.3.5] - 2026-12-05

**只保留一个真正有效的修复，删掉一次方向错误的尝试**

这一版是一次「清理」。v3.3.3 和 v3.3.4 里混了两件事：一个真 bug 的修复，
和一次基于错误判断的改动。本版把后者全部撤掉。

### 1. 保留：暂停播放后被误报「正在协商音频」

真机反馈（PR #1206，`nicholasyoannou`，Samsung S26 Ultra + Spotify）。

**现象**：放完一首歌暂停，界面又冒出「正在协商音频（A2DP）…」，但音频
链路其实一直是好的。

**根因**：`status()` 判断 A2DP 就绪看两个条件——卡片 profile 是不是
`a2dp-sink`，以及 PipeWire 里有没有 `bluez_input.<MAC>` 节点。但暂停后
PipeWire 会回收空闲的节点（省资源，正常行为），部分手机还会顺手降级
card profile。于是 `ready` 从 `True` 掉回 `False`，界面以为还在协商。

**关键认识**：「协商」只发生在设备刚连上那几秒。一旦这个设备在本会话里
成功出过声，之后再检测不到节点，那是**播放结束**，不是**还在协商**。

**修法**：`_a2dp_ever_ready` 记住本会话成功就绪过的设备 MAC。之后检测
不到时，`reason` 标记为 `idle` 并带 `stale: true`，前端据此不再显示
协商提示。设备断开后从集合移除，重新连上重新判断。

### 2. 撤掉：卸载时的「系统还原」

v3.3.3 曾把「禁用插件后手机还能放歌」当成插件残留来修，理由是
「配置片段卸载后依然生效」。v3.3.4 又在此基础上加了「断开所有已连接
设备」「关闭可被发现」「还原 DiscoverableTimeout」。

**这一整套的前提是错的。**

SteamOS 3.7+ 的 WirePlumber 默认 `bluez5.roles` 就含 `a2dp_sink`。
**不装这个插件，Deck 也能当蓝牙音箱**——README 开头第一句就写着这件事，
是写代码时忘了。实测验证：**完全卸载插件后，已配对的手机仍能连上并放歌。**

插件改的那几项（`roles` / `hw-volume` / `autoswitch` / `media-source-role`）
全是「让它更好用」的调优，删掉也不会让它「不再当音箱」。

更严重的是，`disconnect_all()` 会**把用户自己连着的蓝牙耳机一起断掉**。
一边在注释里写「不能关适配器，会连累耳机」，一边写断所有设备的代码——
这是自相矛盾的，也是本版必须撤掉它的直接原因。

所以 v3.3.5 的 `_unload` 只做该做的事：停配对 agent、停保活循环、停
睡眠监听、结束息屏会话。**不碰任何系统状态。**

### 3. README 同步修正

「已知限制」里那一节改成准确表述：禁用/卸载插件不会移除音箱能力（那是
系统自带），插件卸载时也只停自己的后台工作，不断你的设备。

想彻底让 Deck 不再当音箱：手机侧取消配对，或在 Deck 上关蓝牙。

---

## [3.3.2] - 2026-11-28

**准备提交插件商店：对照官方审核要求做合规清理**

这一版**没有任何功能改动**，全部是为了通过 Decky 插件商店审核。
参考文档：

- [Review and Testing Process](https://wiki.deckbrew.xyz/en/plugin-dev/review-and-testing)
- [Submitting Plugins](https://wiki.deckbrew.xyz/en/plugin-dev/submitting-plugins)

### 1. `dist/` 移出版本控制

商店 CI（`decky-plugin-database` 的 `build-plugins.yml`）会自己跑
`decky plugin build -b` 重新构建，用的是仓库里的 `src/`。把
`dist/index.js` 提交上去有两个问题：

1. 那是压缩后的产物，审核员按「混淆代码」逐案审，增加不必要的摩擦
2. 产物和源码可能不同步 —— 本项目就出过一次：改了版本号忘重建，
   `dist` 里还是旧版本（`pack.py` 自检 9 抓到的）

现在 `.gitignore` 里加了 `dist/`，本地开发和打 Release 时照常
`rollup -c`，只是不进 git。

### 2. LICENSE 换成 BSD 3-Clause，并保留模板版权

官方模板（`decky-plugin-template`）是 **BSD 3-Clause**，而商店明确要求：

> If your plugin is based on the plugin template, copy your desired license
> to the top of the original LICENSE file that already exists in the repo.
> The original license must be included as per the terms of the template's
> license and is required for distribution on the store.

原来只有一份 MIT，没有模板的原始版权 —— 这会被审核打回。现在文件里
同时包含 Steam Deck Homebrew 的原始声明和本项目的声明。

### 3. `package.json` 补全元数据

补了 `license`（BSD-3-Clause）、`repository`、`keywords`、`author`。
审核会检查 npm 包名是否规范、依赖是否清晰，这些字段缺了不好过。

### 4. 清掉测试临时文件

`_test_settings.json` 是 `tests_rpc.py` 运行时写出来的，被误提交进了仓库。
已移出版本控制并加进 `.gitignore`。

### 5. 新增 `tests_store.py`：合规自检

把审核员会逐条看的点固化成可执行检查，避免以后改动时悄悄退化：

- 清单字段（`name` / `author` / `api_version` / `publish.*`）
- 许可证（必须含模板原始版权 + BSD 3-Clause 条款）
- 不该入库的文件（`dist/`、`node_modules`、`*.zip`、`__pycache__`）
- `backend/` / `assets/` / `defaults/` 目录要么不存在、要么有实质内容
- `pnpm-lock.yaml` 的 `lockfileVersion` 必须是 9.0（CI 要求）
- 没有 `remote-binary` 标记
- 前端没有 `fetch` / `eval` / `new Function`
- 后端只用标准库（PyInstaller 冻结环境里第三方库会 ImportError）
- 没有 `shell=True` / `os.system` / `os.popen`

### 升级提示

无功能变更，无需重装。

---

## [3.3.1] - 2026-11-28

**一次深度审计后修掉的问题：一个能卡死插件的死循环、几个「一直在悄悄失效」的功能**

这一版全部来自对后端 17 个文件的逐行审计 + 逐条实测复现。
**每一条都先写脚本复现，再改代码，再补回归测试。**

### 1. 曲名解析会死循环，卡死整个插件（严重）

`decode_octal_escapes()` 用 `isdigit()` 判断「是不是八进制」，但
**`isdigit()` 对 `899` 也返回 True**，而 `int("899", 8)` 会抛 `ValueError`。
捕获后 `break` 跳出内层循环，可 `i` **没有前进** —— 外层 `continue`
回到同一个反斜杠，又走一遍。死循环。

后果不是「某首歌显示错」，而是**整个 asyncio 事件循环被卡死**，
所有 RPC 永久无响应，插件等于挂了。

触发条件极低：歌名里带 `\999` 这种文本就够了（某些 ID3 标签就有）。

**修法**：用 `_OCT_RE = re.compile(r"\\([0-7]{3})")` 显式匹配合法八进制，
非法的 `\899` 根本进不了内层循环。内层循环保证 `i` 一定前进。

> 实测验证：修复前子进程 3 秒超时未返回；修复后立即返回 `'\899'`。

### 2. 内置麦克风被当成「外部蓝牙源」

`find_bt_input()` 的兜底是「Sources 里名字不含内置关键词就当蓝牙源」，
而关键词只有 `built-in` / `alsa_input` / `internal` 四个。Deck 内置
麦克风的真实友好名是：

```
Family 17h/19h HD Audio Controller Headset Microphone
```

四个词一个都不含 → 被判成外部音源。连锁后果：

- 没有手机连接时 `status().live` 也不为 None，界面显示「正在播放」
- 自动增益会把**内置麦克风节点**的音量拉到 100%
- 前端因为 `live` 非空，永远按 2 秒高频轮询（白耗电）

**修法**：新增 `_looks_builtin()`，覆盖 AMD/Intel/Realtek 的常见命名
（`family 17h`、`hd audio controller`、`hda intel`、`sof-hda`、
`analog-input`、`microphone` 等）。宁可多列，因为漏一个词就会误判。

### 3. 多输出 sink 列表永远是空的

`list_sinks()` 的正则以 `^\s*(\*)?\s*(\d+)\.` 开头，但真实
`wpctl status` 的行首是**树形字符**：

```
 │  *   48. Family 17h/19h HD Audio Controller Speaker [vol: 0.65]
```

`│`（U+2502）不是 `\s`，所以**一行都匹配不上，永远返回空列表**。

`nodes.py` 的 `_NODE_RE` 早就把 `\u2502\u251c\u2514` 写进字符类了，
说明这个坑踩过一次，这里漏了。现在复用同一套定义。

### 4. 默认 sink 的名字带着 `[vol: 0.65]` 尾巴

`parse_default_sink()` 的正则要求音量方括号前有**两个**空格
（`\s{2,}\[`），而真实输出只有一个。于是 `.+?` 吞到行尾，界面把
音量后缀当设备名显示。

旧测试只断言 `"Speaker" in sink`，所以这个 bug 一直没被发现。
现在断言精确匹配。

### 5. A2DP 在多卡场景会选错卡

`read_cards()` 调 `parse_cards(out)` **不带 mac**，于是每张卡的
`matches_mac` 恒为 False，`find_sink_card(cards, mac)` 的 MAC 参数
形同虚设，退化成「第一张有 a2dp-sink profile 的卡」。

系统里留着旧设备卡时会选中错的那张 → `status()` 误报「正在协商」。

**修法**：`read_cards(mac=None)` 把 mac 传下去，三个调用点全部更新。

### 6. 音质预设会把「对端抢音量」的老 bug 带回来

`bt.py` 的 `50-bt-speaker.conf` 特意只留 `bluez5.hw-volume = [ a2dp_source ]`，
并用大段注释解释了原因：带上 `a2dp_sink` 会把音量控制权通过 AVRCP
绝对音量交给对端，Windows 的滑块会直接改 Deck 音量。

而 `quality.py` 写的是 `[ a2dp_sink a2dp_source ]`，且 `55-` 排在
`50-` 后面**覆盖**了前者 —— 用户一切换音质预设，那个已修好的 bug
就回来了。现在统一只留 `a2dp_source`。

### 7. 「重采样质量」这一项从未生效

`default.clock.rate` / `resample.quality` 是 **PipeWire 主配置**的键，
WirePlumber 不认。原来写在 `wireplumber.conf.d/` 下，等于安慰剂。

**修法**：拆成两个文件 —— 蓝牙部分留在 WirePlumber，重采样写到
`~/.config/pipewire/pipewire.conf.d/`。删除时两个一起删。

### 8. `set_setting` 绕过校验直接落盘

同文件里有一套很完善的 `_setting_ok()`（类型/范围/枚举白名单），
但 `set_setting` **完全没调用**，只检查 key 存在就把任意 JSON 值
写进 settings.json。外部 RPC 可以把 `discoverable` 写成字符串、
把 `silence_disconnect` 写成 -5，污染持久化状态直到重启。

现在走 `_setting_ok` 校验，并且给 `discoverable` 加了立即生效的副作用
（原来要等下一次保活循环，最长 60 秒，用户以为开关坏了）。

### 9. 静音自动断开被「可被发现」开关连带关掉

`_check_silence()` 排在 `if not discoverable: continue` **之后**，
于是用户一关掉「可被发现」（配对完成后很常见），静音自动断开
这个完全不相关的功能也跟着失效。

现在拆成 `_keep_discoverable()` 和 `_check_silence()` 两段独立逻辑。
轮询间隔也从固定 60 秒改成 15 秒 —— 静音超时最短可设 30 秒，
60 秒一跳意味着最坏要 120 秒才触发。

### 10. 缓存层的三个问题

- **并发无去重**：`_cached_async` 先查、再 await、最后写回，中间没有
  互斥。QAM 和全屏页并发进来会同时 miss，各自 fork 一遍。现在同一 key
  的并发请求共享同一个 future。
- **时间戳用开始时刻**：慢调用（`wifi.detect` 3 秒）写进去时已过期一半。
  改用写入时刻。
- **失败污染缓存**：factory 抛异常时把 `None` 写进缓存并刷新时间戳，
  一次瞬时失败会让 Wi-Fi 信息整块消失 60 秒。现在失败不写缓存，
  下次调用重试。

### 11. 子进程回收

`run_cmd()` 只在超时时 `kill()`，既不 `wait()`，也不处理调用方被取消
的情况 —— 子进程变僵尸或孤儿。现在统一在 `finally` 里 kill + wait
（等待本身也有超时）。

### 12. 顺手清理

- 删除无人调用的 `nodes.find_bt_output()`、`_MAC_RE`
- 修正测试里一条**断言了错误行为**的用例（`hw-volume 含 a2dp_sink`）

### 测试

`tests_perf.py` 从 8 个用例扩到 13 个，新增：并发缓存去重、失败不污染
缓存、保活与静音守卫解耦（用 AST 检查，避免被 docstring 误伤）。

`tests_offline.py` 新增：非法八进制不死循环（用子进程 + 超时）、
内置麦克风不误判、sink 名精确匹配、list_sinks 能解析出内容、
多卡场景选对卡、hw-volume 不含 a2dp_sink、重采样配置写到 PipeWire 目录。

### 升级提示

无配置变更。若之前设过音质预设，重新应用一次即可让重采样配置
落到正确位置。

---

## [3.3.0] - 2026-11-28

**减轻系统压力：一次轮询从 17 个进程降到 8 个，顺便修掉一批手柄和稳定性问题**

这一版没有新功能，全部是「让它更省、更稳、更好按」。

### 1. 轮询开销减半（真机最直接的感受）

`status()` 是轮询主力，播歌时每 2 秒跑一次。原来一次要 fork
**约 17 个外部进程**，其中一大半是白烧的：

| 问题 | 原来 | 现在 |
|---|---|---|
| `pactl list cards` 在同一次调用里被读两遍 | 2 个进程 | 1 个 |
| `wpctl status` 被读两遍（音量 + sinks） | 2 个进程 | 1 个 |
| `pw-dump` 被读两遍（静音守卫 + A2DP 就绪） | 2 个进程 | 1 个 |
| 版本号每次轮询重查（一辈子不变） | 3 个进程 | 0（只查一次） |
| `busctl tree` 每次轮询重列（播放期间不变） | 1 个进程 | 0（缓存 8 秒） |
| 读曲目要发 3 条 `busctl get-property` | 3 个进程 | 1 条（多属性合并） |

**实现**：新增 `btutil.run_cached()` —— 一个只给**只读**命令用的
共享短缓存（TTL 1.5 秒）。它只覆盖「同一次 RPC 内的重复调用」，
不会让用户看到过期数据。写操作一律不走缓存。

> ⚠️ 顺手加了回归测试 `tests_perf.py`：把 `run_cmd` 换成记账版，
> 直接断言「同一条命令在一次轮询里只该跑 1 次」。这类问题改回去
> 不会报错，只会悄悄变慢，必须用测试锁住。

### 2. 能并行的都并行了

`status()` 原来是一串 `await`，总耗时 = 各命令之和。现在按依赖关系
拆成 4 个任务并发（适配器 / 音量 / 设备列表 / 编码器），总耗时
≈ 最慢的那一个。加上第 1 条的进程数下降，单次轮询的墙钟时间
明显缩短，于是播放档位从 4 秒提到 **2 秒**。

### 3. 进度条不再「一跳一跳」

真机反馈「歌词有点跟不上的感觉」。根因是位置每 4 秒才更新一次，
而播放位置本身是**匀速推进**的。

**修法**：新增 `src/progress.ts` —— 把后端给的位置当锚点，用本地
时钟往前插值，每 500ms 推进一次（只重渲染这一个组件，不碰后端）。
边界都处理了：暂停不推进、换歌/seek 以后端为准、不超过总时长。

### 4. 手柄用户终于能看到操作反馈了

这是本次最严重的问题。历史上 `Focusable` 同时挂了 `onClick` 和
`onActivate`，而两者**内容不一样**：

- `onClick` 是完整版（有 toast、有错误处理）
- `onActivate` 是简版（`catch { /* ignore */ }`，静默吞错）

Deck 上主要输入方式是手柄（走 `onActivate`），于是**手柄用户永远
看不到任何提示**，失败时界面毫无变化。更糟的是两个都挂会导致
双触发 —— 开关按一下等于按两下，看起来完全没反应。

**修法**：统一只留 `onActivate`，且用完整版（10 处）。

### 5. 改名和 EQ 导入在手柄下不可用

裸 `<input>` / `<textarea>` 不在 `Focusable` 树里，Steam 的手柄焦点
系统选不中，也唤不起软键盘。两个核心功能等于对柄用户不存在。

**修法**：都包进 `Focusable`，A 键聚焦输入框。

### 6. 息屏后可能永久黑屏（隐患）

`enterDim()` 第一步是 `Navigation.CloseSideMenus()`，它会让 QAM
面板立刻卸载；而卸载清理只做了 `clearTimeout`，**从不调
`undimScreen()`** —— 唯一的兜底（`max_seconds` 定时器）也跟着
组件一起被清掉。一旦遮罩唤醒链路失效，屏幕就永久黑着。

**修法**：用 `dimmedRef` 记住「背光是不是我们关的」，卸载时
一定还回去。

### 7. 自动增益的「会话」边界

注释里一直写「每个音源会话只补一次」，但 _auto_gain_done 和
_last_manual_volume **从来没有被重置过** —— 实际语义是
「整个插件生命周期只补一次」。后果：手机 A 补过之后，换手机 B
连上来就不补了；用户手动调过一次音量，之后换设备也永久不再增益。

现在用 _gain_session（当前外部源节点 id）标记会话，节点变了就重置。

### 8. 内部缓存不再无限增长

self._cache 的 key 里含 MAC（dev_info:CC:42:...），连过的设备越多
条目越涨，而且**过期条目从不清理**。Deck 上插件常常一开好几天，
这就是慢性内存泄漏。现在写入时按最久未更新淘汰，并加 64 条硬上限。

### 9. 其他修复

- **全屏页被误降频**：QAM 和全屏页共用一个可见性标志，QAM 卸载时
  会把仍在前台的全屏页降频到 30 秒（表现为播放进度半天不动）。
  改成**引用计数**。
- **合成层请求泄漏**：`useUIComposition` 在渲染期间做副作用且丢弃
  返回的 `releaseComposition`，每次渲染都多注册一条请求。改名为
  `acquireComposition`，在 effect 里调用并正确释放。
- **拖动滑杆打爆后端**：`SliderField` 只有 `onChange`（拖动中每格都
  触发），原来直接调后端 + `refresh()`，滑一下就是二十来次 RPC。
  改成停手 400ms 后才提交。
- **`refresh(force)` 绕过去重**：轮询进行中任何一次显式刷新都会再起
  一个 `status()`。改成「记下意愿，等当前请求结束再补一次」。
- **切走 tab 不停扫描**：后端会继续扫描到 20 秒超时，白占射频。
  卸载时主动 `scanStop()`。
- **「显示无名设备」偏好丢失**：存在组件内，切 tab 就重置。提到模块级。
- **呼吸点不动**：`animation: "pulse"` 引用了不存在的关键帧，改成
  `btPulse`。
- **诊断页加「合成层」一节**：旧版 loader 上遮罩压不住 Steam 顶栏，
  现在用户能自己看出来是环境限制而不是插件 bug。
- **补全 i18n**：硬编码英文（multi-output、resample、client too slow、
  `Profile：` 等）全部走 `t()`，新增 13 个 key（EN/ZH 各 239 个）。
- **清理死代码**：删掉 `route.ts` 整个文件、`IconButton`、`Dot`、
  三个按钮样式常量、7 个无人调用的导出。

### 升级提示

无配置变更，直接覆盖安装即可。

---

## [3.2.2] - 2026-11-28

**修曲名显示成反斜杠数字、状态徽章带 `s "` 前缀**

真机截图里两个明显的问题：

```
曲名：\347\272\257\351\237\263\347\272\257\351\237\263...
状态：s "playing
```

### 1. 曲名是一串八进制数字

**根因**：`busctl` 在非 UTF-8 locale 下会把非 ASCII 字节输出成
`\\NNN` 八进制转义。「纯音」的 UTF-8 是 `E7 BA AF E9 9F B3`，
busctl 给成 `\347\272\257\351\237\263`。插件直接把这串东西塞进界面。

**修法**：新增 `decode_octal_escapes()` —— 把连续的 `\\NNN` 收集成字节，
再**整体按 UTF-8 解码**。

> ⚠️ 关键：不能逐个字节 `chr()` —— 那会把多字节序列拆坏，
> 变成 `çº¯é³` 这种乱码。必须收集完再整体 decode。

### 2. 状态徽章显示 `s "playing`

**根因**：`busctl get-property ... Status` 返回的是 **`s "playing"`** ——
带 D-Bus 类型签名。早期代码只做了 `strip('"')`：

```python
status = (status_raw or "").strip().strip('"')   # -> s "playing   ❌
```

引号去掉了，但类型前缀 `s ` 和开头的引号还在。

**修法**：新增 `parse_busctl_string()` —— 先剥类型签名，再去外层引号，
最后解码八进制。`Position` 也用 `parse_busctl_uint()` 统一处理。

### 新增工具函数

| 函数 | 作用 |
|---|---|
| `decode_octal_escapes(text)` | `\\NNN` 八进制 → UTF-8 文本 |
| `parse_busctl_string(text)` | 解析单个字符串属性（剥签名 + 引号 + 解码） |
| `parse_busctl_uint(text)` | 解析无符号整数属性 |

### 测试

新增 25 项：

```
PASS  解码中文「纯音」
PASS  解码中英混合
PASS  解码单字符（é）
PASS  Status 去类型前缀
PASS  Status 无前缀也接受
PASS  Status 里带中文
PASS  Position 带前缀 / 无前缀 / 零 / 空 / None
PASS  parse_track 解出曲名（纯音）
PASS  parse_track 格式化时长（3:27）
...
```

其中一项是**回归锁**：用 `ast` 检查源码里**没有** `strip('"')` 这类
手工剥引号的调用。之所以用 AST 而不是字符串匹配 —— 第一版用字符串匹配时，
被 docstring 里引用的旧写法误报了。

### 验证

```
tests_offline / i18n(226) / api / rpc(48) / bundle / tsc / pack   全过
```

---

## [3.2.1] - 2026-11-28

**修「对端设备未提供曲目信息」—— 其实是我们自己没找到 player 路径**

### 现象

QAM 的「正在播放」卡片显示「对端设备未提供曲目信息」，但手机明明在放歌。

### 根因（两个都是我们自己的问题）

`metadata.py` 读 AVRCP 元数据时，**靠拼字符串猜 D-Bus 对象路径**：

```python
# 错误写法
return "/org/bluez/%s/dev_%s/player0" % (adapter, mac)   # adapter 硬编码 "hci0"
```

两个坑：

| 坑 | 说明 |
|---|---|
| **适配器名硬编码 `hci0`** | 多适配器 / 改名时路径就错了 |
| **player 编号猜 `player0`** | BlueZ 的 MediaPlayer 对象编号取决于注册顺序，可能是 `player1` / `player2` |

猜不中 → `busctl get-property` 返回非 0 → 代码认为「对端没提供元数据」→
界面显示「未提供曲目信息」。**而对端其实提供了。**

### 修复

1. **动态发现**：用 `busctl tree org.bluez` 列出系统里**真实存在**的
   MediaPlayer 路径，再按 MAC 匹配。

```python
paths = [p for p in await self._list_players() if mac_from_path(p) == want]
```

2. **兜底**：`busctl tree` 不可用时，退回拼路径，但把 `player0`~`player3`
   **都试一遍**，而不是只试 0。

3. 新增纯函数（可单独测试）：
   - `parse_player_paths(tree_text)` —— 从 busctl tree 输出提取 player 路径
   - `mac_from_path(path)` —— 从路径反推 MAC
   - `player_path(mac, adapter, index)` —— 支持任意编号

4. 找不到时**记日志**（写清楚是「对端可能不支持 AVRCP」还是「路径没匹配上」），
   下次排查不用再猜。

### 测试

新增 13 项：

```
PASS  player_path 默认 player0
PASS  player_path 支持 player2
PASS  非法 MAC 返回空
PASS  解析出 2 个 player 路径
PASS  认出 player0
PASS  认出 player1（编号非 0）
PASS  从路径取 MAC
PASS  从 hci1 路径也能取
PASS  非 player 路径返回空
PASS  源码里有动态发现（_list_players）
PASS  源码里会尝试多个 player 编号
...
```

后两项是**回归锁**：防止有人把逻辑改回「只拼 player0」。

### 验证

```
tests_offline / i18n(226) / api / rpc(48) / bundle / tsc / pack   全过
```

---

## [3.2.0] - 2026-11-28

**QAM 的「正在播放」改成纯信息卡片；删掉不起作用的外部源音量**

### 1. 同一个面板里有两套音量控件

**现象**：QAM 上半是「正在播放」卡片，里面带 `−10% / 静音 / +10%`；
下面又是整排主音量 `−10% / −5% / 静音 / +5% / +10%`。

**真机反馈**：「这个的音量控件和下边音量调节重复了」。

**修法**：把「正在播放」改成**纯信息卡片** —— 去掉全部按钮，换成：

- 曲名（加粗）+ 歌手 · 专辑
- 播放状态点（播放中常亮、暂停变暗）
- 来源徽章（外部音源 / 播放中）
- **进度条 + 左右时间**（原来是干巴巴一行 `01:23 / 04:56`）
- 对端不提供元数据时给一句说明，卡片不至于空着

### 2. 删掉「外部源独立音量」—— 它根本不起作用

**真机反馈**：「它并不能控制我手机音量大小」。

**根因**：这个功能调的是 **Deck 端 PipeWire 里 `bluez_input` 节点的增益**，
而手机音量是**手机自己通过 AVRCP 控制的** —— 两者根本不是同一个东西。
所以这个 UI 不但多余，还会误导用户以为能遥控手机音量。

**删除范围**（只删对外暴露的入口）：

| 位置 | 删除内容 |
|---|---|
| `main.py` | `set_source_volume` / `step_source_volume` / `set_source_mute` 三个 RPC |
| `backend.ts` | `stepSourceVolume` / `setSourceMute` 两个方法 |
| `Speaker.tsx` | 卡片里的三个按钮（已改成纯信息卡片） |

**⚠️ 刻意保留** `bt.py` 的 `Wp.get_volume_of / set_volume_of / step_volume_of / set_mute_of`：

它们还被 `boost_volume`（一键增益）和 `_apply_auto_gain`（自动增益）用着。
那是「把偏轻的音源在 Deck 端整体拉响」，**效果真实存在**，
和「遥控手机音量」是两回事，不能一起删。

### 3. 顺带清理

- 删掉 9 个确认无引用的 i18n key（`qam.boost` / `qam.boosted` /
  `qam.clipping` / `qam.dimHint` / `common.cancel` / `dev.connecting` /
  `dev.notConnected` / `dev.pairedTag` / `dev.searching`）
- 清掉因此变成死代码的 `act2` 辅助函数
- i18n key 总数 235 → 226
- **修复 CHANGELOG 本身**：开头有两条编码损坏的重复条目（2.0.3 / 2.0.1
  @ 2026-11-26），已删除；缺失的 3.1.1 已补上

> 注意：`codec.*` / `eq.*` / `lat.*` / `tab.*` 在静态扫描里「看不到引用」，
> 但它们是**动态翻译**（后端返回 key，前端 `t(p.label_key)`），属正常用法，没有删。

### 验证

```
tests_offline / i18n(226) / api / rpc(48) / bundle / tsc / pack   全过
```

RPC 数量从 51 降到 48，与删除的 3 个一致。

---

## [3.1.1] - 2026-11-28

**补上真机截图（已打码）+ 填好商店封面图**

### Added

- **9 张真机截图**（1280x800，英文界面），按功能归类到 `docs/screenshots/`：
  均衡器预设 / QAM 上下半 / 设备与配对 / 设置 / 编码器 /
  音频焦点 / 音量归一化与延迟 / 行为与系统信息

  每张都配了说明，完整清单见 `docs/screenshots/README.md`。

- README 新增「Screenshots / 截图」区（中英各一份），嵌入 6 张关键图。

### 隐私处理

截图里包含真实设备信息，全部做了处理：

| 项目 | 出现在 | 方式 |
|---|---|---|
| Steam 头像（右上角） | 全部 9 张 | 像素化 |
| 蓝牙适配器 MAC 地址 | 04、05 | 像素化 |
| 已配对设备名 | 04 | 像素化 |
| 家目录路径 `/home/deck/` | 05 | 像素化 |
| 游戏库背景封面 | 02、03 | 高斯模糊 |
| 第三方截图工具浮层 | 06 | 改用同页无浮层版本 |

> **一次自查失误记录**：第一版想用「饱和度」判断是否像素化 —— 错的。
> 像素化只是把颜色**平均成块**，色块仍有颜色，饱和度照样高。
> 改用「原图 vs 成品逐像素比对 + 颜色数下降」才靠得住。

### Fixed

- **`plugin.json` 的 `publish.image` 指向不存在的文件**

  原本是 `docs/screenshot.png` —— 该文件根本不存在，商店提交会被直接拒。
  现在指向 `docs/screenshots/02-qam-panel-top.jpg`（真实截图）。

---

## [3.1.0] - 2026-11-28

**修「切英文界面后预设列表还是中文」+ 配置文件注释改中英双语**

### 1. 预设列表没英文化

**现象**：真机截图——界面切成英文后，三个预设列表仍然整块中文：

- 音质预设：`均衡（推荐）` / `音质优先` / `稳定优先`
- 延迟档位：`低延迟` / `均衡（推荐）` / `抗卡顿`
- EQ 预设：`平直（关闭）` / `低音增强` / `人声清晰` / `明亮通透` / `等响补偿`

**根因**：后端直接返回了中文字符串，前端只是原样显示。

```python
# quality.py —— 错误写法
CODEC_PRESETS = {
    "balanced": {
        "label": "均衡（推荐）",              # ← 后端返回中文
        "desc": "SBC-XQ + AAC，音质与兼容性兼顾",
        ...
```

**这和 v2.5.0 修过的「自检项返回中文」是同一类问题** —— 当时只修了自检项，
漏了这三个预设列表。

**修法**：后端只返回 i18n key，文案由前端按当前语言翻译。

```python
CODEC_PRESETS = {
    "balanced": {
        "label_key": "codec.balanced",
        "desc_key": "codec.balancedDesc",
        ...
```

前端：

```tsx
<div>{t(p.label_key)}</div>
<div>{t(p.desc_key)}</div>
```

新增 36 条 i18n 文案（中英各 18 条）：`eq.*` / `codec.*` / `lat.*`。

### 2. 配置文件注释改中英双语

这些 `.conf` 文件会留在用户的 `~/.config` 里（`50-bt-speaker.conf` 等）。
英文用户打开看到一屏中文注释会一头雾水。

改成每条注释 `# English / 中文` 双语形式，涉及 5 个模板：

| 文件 | 模板 |
|---|---|
| `bt.py` | `WP_CONF_TEMPLATE`（音箱优化） |
| `quality.py` | 音质配置 |
| `output.py` | 延迟配置 / 多输出（启用）/ 多输出（关闭） |
| `eq.py` | 均衡器配置 |

> Python 源码里的注释**没有动** —— 那是给开发者看的，双语反而增加噪音。
> 只有**写进用户目录**的内容才需要双语。

### 3. 顺带修掉一个真 bug

`current_preset()` / `current_latency()` / `current()` 三个方法用正则从
配置文件的注释里**反推当前预设**：

```python
m = re.search(r"预设：(\w+)", text)      # ← 匹配全角冒号
```

注释改成 `Preset / 预设: bass`（半角冒号 + 中英双语）后，这个正则匹配不到，
表现为**「切完预设再打开页面，选中状态丢了」**。

修法：新正则同时兼容两种格式：

```python
m = re.search(r"(?:Preset / 预设|预设)[:：]\s*(\w+)", text)
```

> 这个 bug 是跑测试时发现的（3 个 `current_*` 反推测试失败）。
> 如果只改注释不改正则，它会静默失效 —— 用户不会看到报错，只会觉得「设置没保存」。

### 4. 新增回归测试

`tests_i18n.py` 新增 7 项检查，专门锁住这类问题：

```
PASS  quality.py 无中文 label/desc 字面量
PASS  quality.py 使用 *_key 字段
PASS  output.py 无中文 label/desc 字面量
PASS  output.py 使用 *_key 字段
PASS  eq.py 无中文 label/desc 字面量
PASS  eq.py 使用 *_key 字段
PASS  预设 key 全部有翻译
```

原理：正则扫描后端源码，找形如 `"label": "含中文"` 的字面量。
已验证它能抓到旧写法、放行新写法。

### 验证

```
tests_offline.py   全部通过（10 项断言已同步更新到新结构）
tests_i18n.py      234 key 一致（原 212 + 新增 22）
tests_api.py       接口自检通过
tests_rpc.py       51 个 RPC 无代码级错误
tests_bundle.py    8 项全过
tsc --noEmit       exit 0
pack.py            22 文件
```

---

## [3.0.1] - 2026-11-28

**修 v3.0.0 的崩溃：`AttributeError: 'DimSession' object has no attribute 'session'`**

### 问题

真机一打开插件就报错，QAM 面板完全不可用。

### 原因

v3.0.0 把 `DimSession` 实例存进 `self.dim`，但调用处写成了：

```python
self.dim.session.screen_status()   # ❌ self.dim 本身就是 DimSession
```

把 `self.dim` 当成「容器」了，而它实际就是会话对象本身。
5 处调用全错，任何一条都会炸。

**为什么测试没抓到？** —— 这是这一版真正的教训：

| 检查 | 结果 | 为什么没抓到 |
|---|---|---|
| `tests_offline.py` | 全绿 | 它测的是**纯函数**（解析、状态机），从不访问 `self.dim` |
| `tests_i18n.py` | 全绿 | 只管文案 |
| `tests_bundle.py` | 全绿 | 只加载前端产物，不碰 Python |
| `tsc` / `rollup` | 全绿 | TypeScript 看不到 Python |
| `pack.py` | 全绿 | 只检查文件结构 |

**没有任何一处真正去访问那个属性。** 静态检查（`py_compile`）也查不出——
`self.dim.session` 是合法的 Python 语法，只是运行时才发现属性不存在。

### Fixed

- 5 处 `self.dim.session.xxx()` 改为 `self.dim.xxx()`
- `DimSession` 新增 `inhibit_dict()`：`diagnose()` 需要同步取抑制锁状态，
  原来直接在 `main.py` 里穿透访问 `self.dim.session._inhibitor.status()`，
  既用错了层级、又暴露了私有属性

### Added

- **`tests_api.py`：接口自检**

  用 `ast` 解析 `main.py`，收集所有 `self.X` 的**读取**与**赋值**，
  然后检查每个读取是否都能在「类属性 ∪ `_main()` 里赋值的实例属性」里找到。
  这样 `self.dim.session` 这种「访问了不存在的属性」能被静态抓出来。

  另附：`DimSession` 的公开方法清单校验、`self.dim.session` 写法的回归锁。

- **`tests_rpc.py`：RPC 冒烟测试**

  真正实例化 `Plugin`，把外部依赖（`bluetoothctl` / `wpctl` / `pactl`）
  全部 mock 掉，然后**挨个 `await` 全部 51 个 RPC**。

  判定标准很重要：返回 `__bt_error__` **不算失败**（环境里没蓝牙，报错正常）。
  真正的失败是出现 `AttributeError` / `NameError` / `TypeError` 这类**代码错误**。

  第一次跑就抓出 5 个问题（其中 4 个是我假对象写错、1 个是参数签名不符），
  说明这个测试确实在起作用。

- **`_decky_stub.py`**：`decky` 模块的最小桩，让上面两个测试能在开发机上
  导入 `main.py`（真机上 Decky 会注入，开发机没有）

- `tsconfig.json` 开启 `noUnusedLocals`：重构中漏掉的未使用 import
  现在会直接编译报错

### 顺带修的（都是 v3.0.0 重构的疏漏）

- **`SettingsTab` / `EqTab` 根本没迁移到 token** —— 它们只是被搬了个位置，
  里面还有 27 + 8 处硬编码样式（`padding: "12px 14px"`、`borderRadius: 11`、
  `fontSize: 14.5`）。v3.0.0 的 CHANGELOG 说「样式全部收敛」是不准确的，
  实际只改了 `DevicesTab` 和 `DiagTab`。现在补齐：27 → 0、8 → 0。
- **大量未使用 import** —— 拆文件时给每个文件套了同一份 import 模板，
  `SettingsTab` 里有 5 个、`DiagTab` 里有 3 个从未使用。已全部清除。
- **`Speaker.tsx` 里 `dimmed` 状态只写不读** —— 遮罩移到全局组件后，
  QAM 面板不需要知道息屏状态。删掉这个死状态。

### 验证

```
python tests_api.py       接口自检全部通过
python tests_rpc.py       51 个 RPC，无代码级错误
python tests_offline.py   全部通过
python tests_i18n.py      212 key 一致
python tests_bundle.py    8 项全过
tsc --noEmit              exit 0（已开 noUnusedLocals）
pack.py                   自检 1~9 全过，22 文件
```

另做了**产物验证**：解包 zip，确认 `main.py` 里 8 处 `self.dim.*` 调用
全部对应 `dimsession.py` 的真实方法，且无 `self.dim.session` 残留。

---

## [3.0.0] - 2026-11-28

**结构与视觉重构：不改功能，只让代码和界面变得可维护**

这一版**没有新增任何功能，也没有修 bug**。改的全是「内在质量」——
拆文件、收敛样式、删死代码。之所以跳大版本号，是因为文件结构变了
（后端多了一个模块、前端 views 下多了一层目录），对后续维护有实质影响。

### 重构前的问题

| 文件 | 行数 | 问题 |
|---|---|---|
| `main.py` | 1608 | 8 类职责混在一起：息屏 / 睡眠恢复 / A2DP / 音量 / EQ / 诊断… |
| `bt.py` | 962 | （本次未动，见下方「为什么没拆」） |
| `BtSpeakerPage.tsx` | 1255 | 4 个 Tab 的内容全塞在一个文件里 |

样式更乱。同一个「胶囊按钮」在不同地方有 **3 种 padding**：

```
padding: "7px 14px", borderRadius: 18   ← 信任 / 修复 / 移除
padding: "7px 16px", borderRadius: 18   ← 连接按钮
padding: "8px 16px", borderRadius: 18   ← 诊断页按钮
```

同一种卡片有 `10px 12px` / `11px 14px` / `12px 14px` 三种；
字号有 11 / 11.5 / 12 / 12.5 / 13 / 13.5 / 14.5 / 15 / 18 九种。
肉眼看得出「不齐」，但改的时候又不敢动 —— 因为不知道哪处是刻意的。

### Added

- **`src/theme.ts`：设计令牌层**

  颜色 / 间距（4px 栅格）/ 字号（9 种收敛到 6 种）/ 圆角，
  外加组合样式（`CARD_STYLE` / `PRIMARY_BTN_STYLE` / `ELLIPSIS` 等）。

  ⚠️ 设计原则：**token 只描述视觉，不描述语义**。
  不写 `buttonPrimaryPadding` 这种名字 —— 那样加个新按钮就得加个新 token。
  用 `SPACE.md` / `FONT.body` / `RADIUS.md` 这类「量」的名字组合出样式。

- **`src/styles.ts`：全局样式注入**

  React 内联 style 不支持 `@keyframes` 和 `::-webkit-scrollbar`，
  而这两样是「界面看起来精致」的必要条件：状态点的呼吸动画、
  深色滚动条（默认浅色条在深色界面上非常刺眼）。

  用 `<style>` 注入而不是 CSS 文件，因为 Decky 的 rollup 对 .css 的处理
  取决于 loader 版本，`<style>` 在所有版本上都可靠。注入幂等，卸载时移除。

- **`dimsession.py`：息屏会话**

  把散在 `main.py` 里跨 200 多行、7 个方法的息屏逻辑收进一个类：
  `dim_screen` / `undim_screen` / `_start_dim_guard` / `_keep_link_alive` /
  `get_screen` / `get_screen_diag` / `get_inhibit`。

  为什么值得单独成类？因为它们共享 3 个状态（`dimmer` / `inhibitor` /
  定时器）且**有严格顺序要求**：先拿抑制锁再关屏、先开背光再放锁。
  散着写时这些约束只存在于注释里，后续改动很容易破坏。
  收进一个类后只有一条路径，漏掉清理变得不可能。

  新增测试**专门锁住顺序**：
  ```
  PASS  enter 先 hold 再 dim
  PASS  exit 先 restore 再 release
  PASS  拿锁失败仍息屏（但如实汇报）
  ```

- **`src/views/page/`：按 Tab 拆分全屏页**

  `DevicesTab` / `SettingsTab` / `EqTab` / `DiagTab` 各自一个文件，
  主页面退化成 154 行的壳层（布局 + 头部 + Tab 切换）。

### Changed

- **`components.tsx` 重写为统一的控件库**

  一种控件只有一种尺寸：`Btn` 组件接管所有按钮，需要不同视觉重量就换
  `variant`（primary / ghost / danger / ok）+ `small`，不再自己写 style。
  新增 `Toggle` / `ToggleRow` / `GroupTitle` / `Dot` / `Stack` / `Row`。

- **设备行的按钮分层**：原来「连接 / 信任 / 修复 / 移除」4 个同样大小的
  按钮挤在一行，Deck 屏幕上很挤。现在「连接」是主操作（大按钮），
  其余三个收成 `small` 尺寸。

- **QAM 面板（`Speaker.tsx`）也迁到新 token**：字号从 6 种收敛到 3 种，
  圆角统一。

- `route.ts` 退化成 re-export（颜色移入 `theme.ts`），保留兼容。

### Removed

- **`Speaker.tsx` 里的音量同步死代码**

  `vol` / `srcVol` / `dragging` / `dragTimer` / `settleTimer` / `srcTimer`
  这套状态是「滑杆时代」留下的。v2.4.3 改用相对调节按钮后，
  它已经完全不参与逻辑了 —— `changeVolume` / `showVol` / `volFailed`
  三个标识符在整个文件里只出现 1 次（就是定义处）。
  删掉约 60 行死代码。

- `main.py` 里的 `dimmer` / `inhibitor` / `_dim_task` 三个属性，
  以及 `_start_dim_guard` / `_keep_link_alive` 两个方法（已移入 `dimsession.py`）。

### 测试

- 新增 `test_dimsession`（14 项）：用假对象验证顺序约束、幂等性、
  「拿锁失败不算息屏失败」、无 dimmer 时不崩
- `tests_i18n.py` 改为**递归扫描** `src/` 下所有 `.tsx`/`.ts`。
  原来写死了 3 个文件路径，拆目录后漏掉了 `views/page/*`，
  表现为「源码有引用」从 184 掉到 39
- `tests_i18n.py` 增强行内注释识别：原来只判断「整行是否以 `//` 或 `/*`
  开头」，所以 `} catch { /* 中文 */ }` 和 `const X = 1;  // 中文`
  会被误报成硬编码中文

### 为什么没拆 bt.py

`bt.py`（962 行）里是 `BlueZ` 和 `Wp` 两个类，各约 500 行。
它们虽然大，但**内聚度很高**（一个是蓝牙封装，一个是 PipeWire 封装），
再拆会变成「为拆而拆」——比如把 `device_action` 的十几个 action
拆到不同文件，读代码时要来回跳。

本次优先拆的是「职责混杂」的地方（`main.py` 的 8 类职责、
`BtSpeakerPage.tsx` 的 4 个 Tab），那些是真正的痛点。

### 验证

```
python tests_offline.py   全部通过（含新增 14 项 DimSession 测试）
python tests_i18n.py      212 key 一致，178 处引用全部有定义
python tests_bundle.py    8 项全过
tsc --noEmit              exit 0
pack.py                   自检 1~9 全过，22 文件
```

---

## [2.9.3] - 2026-11-27

**修「息屏后还显示 QAM 面板」+ 「音频在放却一直说协商中」**

两个真机反馈的 bug，根因都是**本鱼用错了数据源/层级**。

### 1. 息屏了，但 QAM 面板还亮着

真机截图：屏幕暗下来了，但右侧 QAM 面板整块可见，还显示着插件内容。

**根因**：QAM 面板在 Steam 的 `OverlayQAM` 合成层（枚举值 5），
而遮罩只提到了 `Overlay`（值 2）—— 层级比 QAM 低，自然被压住。

**修法（两层）**：

1. **进息屏时先收起 QAM**：调 `Navigation.CloseSideMenus()`
   （MagicBlack 也是这么干的）。这样屏幕上只剩游戏画面，遮罩能完整盖住。
2. **遮罩提到 `OverlayQAM` 层**：和 QAM 同层，即使 QAM 又弹出来也压不住它。

为什么两层都要？因为第 1 步是「尽量」—— 用户可能在遮罩显示后又按 QAM 键。
第 2 步保证那种情况下屏幕仍是黑的（而按 QAM 本身会触发输入监听 → 自动唤醒）。

### 2. 音频还在放，界面却一直显示「正在协商」

v2.9.1 加的「强判据」是：在 `wpctl status` 输出里搜 `bluez_input`。

**这个判据永远返回 False** —— 因为：

```
wpctl status 显示的是节点的**友好名**：
    Sources:
        49. Built-in Audio Microphone [vol: 1.00]
        51. Ciallo [vol: 0.80]        <- 蓝牙输入，但名字是设备名

真正带 bluez_input.MAC 的是 node.name 属性，只能从 pw-dump 拿
```

所以判据压根没生效，界面永远说「正在协商」。

**修法**：改用 `pw-dump` 读 `node.name` ——
和 `silence.py` 里 `parse_node_states` 用的是同一个可靠来源
（那边早就在用了，本鱼这里重复踩了一遍）。

### 顺带修掉一个更隐蔽的老 bug

**`nodes.find_bt_input()` 一直是坏的**，同样的原因：它在 `wpctl status`
的 Sources 分节里搜 `bluez_input`，而那里只有友好名。

后果：「谁在放歌」「外部音源独立音量」这两块功能**从来没有真正生效过** ——
`live` 一直是 `None`。这个 bug 从 v1.2.0 就存在，一直没被发现，因为
界面上「外部音源」那块只是不显示，不报错。

修法：保留 `bluez_input` 匹配（某些 PipeWire 版本会显示 node.name），
再加**兜底**：Sources 里凡不是内置设备的（名字不含 `built-in` /
`alsa_input` / `internal`），就认为是外部蓝牙输入。

### 测试

新增 12 项，其中两项是**回归锁**：

- `wpctl 友好名里确实没有 bluez_input` —— 如果有人把判据改回
  「在 wpctl status 里搜」，这条会立刻失败并提醒他行不通
- `只有内置设备时不误判` —— 确保兜底逻辑不会把内置麦克风当成蓝牙输入

其余覆盖：`pw-dump` 节点列表解析、按 MAC 过滤、横线 MAC 匹配、
文本降级路径、`_has_bluez_input` 对空列表 / None 的安全性。

---

## [2.9.2] - 2026-11-27

（此版本未单独发布，修复已并入 v2.9.3）

---

## [2.9.1] - 2026-11-27

**修「音频已经能放了，界面还一直显示正在协商」**

### 现象

真机反馈：接上音频之后，QAM 面板仍然显示「正在协商音频（A2DP）…」，
而且一直不消失。

### 原因

v2.9.0 判断「就绪」**只看一个判据**：`pactl list cards` 里
`Active Profile` 是不是 `a2dp-sink-*`。

这个判据不可靠 —— 有些对端（尤其 Windows）协商完成后，`Active Profile`
仍可能显示成别的名字，或者 `pactl` 输出格式和正则对不上，
于是插件认为「还没就绪」，而实际音频早就通了。

### 修复

**加了第二个、更强的判据**：PipeWire 里有没有 `bluez_input.<MAC>` 节点。

为什么这个更可靠？—— 那个节点是 **A2DP 流真的建起来才会出现的**
（PipeWire 在 transport 启动时才创建它），拿它当判据几乎不会误判。
`pactl` 的 profile 名只是一个「配置意图」，节点存在才是「流真的通了」。

现在两个判据**任一成立**就算就绪：

| 判据 | 可靠性 | 说明 |
|---|---|---|
| `bluez_input` 节点存在 | **强** | 流真建起来才有，几乎不会误判 |
| 卡片 profile 是 `a2dp-sink` | 弱 | 有些对端会显示成别的名字 |

### Added

- `a2dp.has_input_node(mac)` / `a2dp._has_bluez_input(text, mac)`：
  用 `wpctl status` 判断有没有 `bluez_input` 节点（纯函数可单独测试）
- `status()` 的 `a2dp` 字段新增 `via`：`node` / `profile` / 空串，
  说明「凭什么认为就绪」—— 下次再遇到「显示不对」可以直接看这个值定位
- `wait_for_sink()` 的返回值同样带上 `via`

### 测试

新增 9 项节点判据测试：

- 识别 `bluez_input` 节点 / 没有时返回 False / 空输入与 None 不崩
- 按 MAC 过滤：匹配的算、不匹配的不算
- 不传 MAC 时任何 `bluez_input` 都算（AVDTP 只允许一台设备当接收端）
- **横线写法 MAC 也能匹配**（复用 `normalize_mac`，和 v2.9.0 那个 bug 同一类）

---

## [2.9.0] - 2026-11-27

**A2DP 协商过程变得可见，并在卡住时能一键补救**

### 现象

真机反馈：「连接了，但是电脑好像没有把它识别为音箱」，
补充说明是「要一段时间才能识别为音箱」。

### 这不是 bug，是协议流程本身要时间

`bluetoothctl connect` 返回时只完成了第一步：

```
1. ACL 链路建立          bluetoothctl connect 返回时完成   ← 以前插件到这里就说「已连接」
2. SDP 服务发现          对端要知道 Deck 提供 A2DP Sink
3. AVDTP 能力协商        交换 SEP / 编码器能力，选定 codec
4. WirePlumber 建卡      创建 bluez_input.<MAC>、切到 a2dp-sink profile  ← 到这里才算「能放歌」
```

第 2~4 步的耗时取决于对端实现，实测常见 1~6 秒。PipeWire 官方在
[MR !1107](https://gitlab.freedesktop.org/pipewire/pipewire/-/merge_requests/1107)
里把 device profile 超时从 3 秒**加到 6 秒**，理由正是：

> In some cases, BlueZ can take more than the previous 3sec to connect all profiles.

[bluez#205](https://github.com/bluez/bluez/issues/205) 也说明了原因：
两端可能同时抢着连 profile，AVDTP 命令来回要好几秒。

**所以以前的体验问题是**：插件发完 `connect` 立刻返回「已连接」，
用户去电脑里找音箱找不到，就以为坏了 —— 而它其实正在协商。

### Added

- **`a2dp.py`：等待 A2DP Sink 就绪**

  - 连接后轮询 `pactl list cards`，一旦 `a2dp-sink` profile 生效就**立刻返回**
    （不必死等固定时长），并汇报实际耗时
  - 超过 4 秒还没就绪就**主动切一次 profile** —— 有时 WirePlumber 建好了卡
    却把 profile 留在 `off` 或停在 HFP，单纯等是等不好的，必须显式
    `pactl set-card-profile`。这是社区脚本里最有效的补救手段
  - 12 秒仍不就绪也**不报错**，返回 `ready=False` + 原因
    （`negotiating` / `no-card` / `wrong-profile`）

  ⚠️ 设计约束：**未就绪不等于失败**。蓝牙协商慢是常态，报错只会误导用户。

- **界面显示「正在协商音频（A2DP）…」**

  QAM 面板在「已连接但 profile 还没就绪」时显示这个状态 + 说明文字，
  而不是干巴巴一个「已连接」。同时提供一个「强制切到 A2DP 接收模式」按钮，
  协商卡住时手动补救。

- **`status()` 新增 `a2dp` 字段**

  轮询里顺带读一次卡片状态。为什么需要？因为用户可能在**电脑那边**发起连接
  （不是从插件里点连接），那时 `device_action` 根本没被调用，
  插件不知道协商进行到哪一步。开销：一次 `pactl list cards`，
  且只在「有设备已连接」时才跑。

- 新增 RPC：`wait_a2dp`（可反复调用来刷新）、`fix_a2dp`（强制切 profile）

### Fixed

- **`a2dp.parse_cards` 的 MAC 匹配只认冒号写法**

  写测试时发现的：原来用 `mac.replace(":", "_")`，遇到横线 / 点分 / 小写
  的 MAC 就匹配不上。改成复用 `btutil.normalize_mac()` ——
  和 v2.5.3 修「设备地址不合法」是同一个坑，那次只修了 `bt.py`，漏了这里。

### 测试

新增 30 项 A2DP 测试，重点是**边界语义**：

- `a2dp-sink` / `a2dp_sink`（下划线写法）都算就绪
- `off` / `headset-head-unit` / 空 / `a2dp-source` **都不算就绪**
  —— 尤其是 `a2dp-source`（Deck 推给耳机，方向相反），不能误判成接收端就绪
- 挑 profile 时优先 SBC-XQ > LDAC > AAC > aptS > SBC；
  **没有 sink profile 时返回空串，绝不瞎选 `a2dp-source`**
- 等待上限 ≥ 6 秒（PipeWire 自己的超时）且 ≤ 30 秒
- 修复时机必须早于超时

---

## [2.8.3] - 2026-11-27

**界面显示版本号；新增「产物冒烟测试」**

### 背景：为什么还要一版

v2.8.2 已经修好了 `DFL.findVar` 崩溃，但真机装上去**报的还是同一个错**。
排查时最难受的一点：**没法确认用户机器上跑的到底是哪一版** ——
界面里没有任何版本信息，只能靠截图时间、界面有没有新功能去猜，
而「CEF 缓存了旧 `dist/index.js`」和「代码没修好」在现象上完全一样。

所以这一版不猜了，直接把「能证明版本的东西」和「能证明产物不会崩的测试」都做出来。

### Added

- **QAM 面板底部显示版本号 + 构建时间**

  形如 `v2.8.3 · 11-27 22:04`。如果这里显示的不是最新版本，
  就说明装的是旧包、或前端缓存了旧脚本 —— 不用再猜。

  实现：`rollup.config.js` 里一个极小的插件，在 `intro` 阶段注入
  `var __BT_META__ = {"version":"...","build":"..."};`。

  ⚠️ 踩了一个坑记录在此：第一版是用正则替换标识符 `__BT_VERSION__`，
  结果把**字符串字面量**里的同名内容也替换了
  （`name === "__BT_VERSION__"` → `name === ""2.8.3""`），
  生成非法语法、构建直接失败。字符串替换天然分不清标识符和字符串内容，
  改成注入一个普通对象就完全没这个问题。

- **`tests_bundle.py`：产物冒烟测试**

  静态检查（4 项）+ **真·加载测试**（4 项）：

  1. 造一个只有基础 UI 组件、**没有 `findVar` / `findModuleExport`** 的假 `DFL`
     —— 正是 v2.8.0 崩掉的那台机器的环境
  2. 真的 `import()` 打包产物，看它能不能加载完成
  3. 断言错误信息里**不出现** `findVar is not a function`
  4. 检查版本号注入是否生效、是否与 `package.json` 一致

  这是 `tsc` 和 `rollup` 都查不出来的那一类问题
  （`@decky/ui` 的类型声明里有 `findVar`，编译期一切正常）。

- `pack.py` 新增自检 9：产物里必须有 `__BT_META__`，
  且 `version` 与 `package.json` 一致 —— 防止「忘了重新构建就打包」，
  那种情况下界面显示旧版本号，会把人带进沟里。

### 验证

```
产物静态检查
  PASS  顶层无危险 DFL 调用
  PASS  有 typeof 函数判断
  PASS  有 __BT_META__ 注入
  PASS  注入的 version 非空
  PASS  注入的 build 非空
  PASS  version 与 package.json 一致

在「旧版 loader」假环境中加载产物
  PASS  产物能在无 findVar 环境加载
  PASS  没有 'findVar is not a function'
```

---

## [2.8.2] - 2026-11-27

**修复 v2.8.0 / v2.8.1 导致插件完全无法加载的事故**

### 现象

真机截图：打开 QAM 面板直接报错，连插件界面都出不来。

```
错误
TypeError: DFL.findVar is not a function
    at http://127.0.0.1:1337/plugins/Bluetooth Speaker/dist/index.js

加载 Bluetooth Speaker 时引起了上述异常。这通常意味着插件需要更新
以适应 SteamUI 的新版本。
```

### 原因

v2.8.0 为了做息屏遮罩，引入了 `src/uiComposition.ts`，里面有这么一行：

```ts
const resolvedHook = findVar(isUICompositionHook) ?? findModuleExport(isUICompositionHook);
```

它在**模块顶层**执行。rollup 用 `external-globals` 把 `@decky/ui`
映射成全局对象 `DFL`，所以产物变成：

```js
const resolvedHook = DFL.findVar(isUICompositionHook) ?? DFL.findModuleExport(isUICompositionHook);
```

而 `findVar` 是 `@decky/ui` **5.x** 才有的 API。用户机器上那版 Decky loader
提供的 `DFL` 对象里**没有这个函数**（但 `PanelSection` 等组件都在，所以
`DFL` 本身是存在的）。于是模块一加载就抛 `TypeError`，
**整个插件包挂掉** —— 不只是遮罩不工作，是插件完全打不开。

`@decky/ui` 的类型声明里确实写了 `findVar`（我们的 `node_modules` 是 5.0.2），
所以 `tsc` 检查通过、构建也没报错。**类型检查查不出「运行时没有」这件事。**

### 修复

1. **`uiComposition.ts` 全部重写**：所有对宿主 API 的访问都改成
   - 惰性（第一次真正用到时才解析，不在模块顶层）
   - 带 `typeof === "function"` 判断
   - 包在 try/catch 里
   - 逐级降级：`findVar` → `findModuleExport` → `findModuleChild` → 放弃

2. **遮罩改挂全局组件**（`routerHook.addGlobalComponent`）

   顺便解决了 v2.8.0 遗留的「遮罩盖不住顶栏」问题。原因不是 z-index 不够，
   而是 QAM 面板的 DOM 被 Steam 容器包着、容器带 `transform`，
   会让 `position: fixed` 的包含块退化成那个容器。
   挂到 Steam UI 顶层的 React 树里才不受祖先布局影响
   （参考 [steam3d/MagicBlackDecky](https://github.com/steam3d/MagicBlackDecky) 的 `BlackOverlay`）。

   新增 `src/dimState.ts` 作为 QAM 按钮与全局遮罩之间的共享状态。

3. **`pack.py` 新增自检 8：禁止在模块顶层裸调宿主 API**

   静态扫描产物里「缩进为 0 的行」，只要出现 `DFL.<不在白名单里的名字>`
   就拒绝打包，并打印修法。已验证：**旧的错误写法会被拦住，
   新写法能通过**。

   白名单只放所有 loader 版本都保证存在的 UI 组件
   （`PanelSection` / `Focusable` / `Navigation` 等）。

### 教训

- **类型检查通过 ≠ 运行时存在**。宿主（loader / Steam）注入的全局对象
  必须按「可能缺字段」对待，永远先 `typeof` 判断
- **不要在模块顶层调用任何可选 API**。顶层抛错 = 整个插件加载失败，
  而且用户看到的是「插件坏了」，不是「某个功能不可用」
- 可选功能必须能**静默降级**：拿不到合成层 hook 就只用普通遮罩，
  息屏功能照样能用

### 测试

- 用模拟的旧版 loader 对象（`DFL` 上无 `findVar`）验证：
  旧写法 → 崩溃；新写法 → 降级为 `null` 并继续工作
- `pack.py` 自检 8 验证：旧写法被拦截，新写法通过

---

## [2.8.1] - 2026-11-27

**删掉一个「照着做也没用」的误导入口**

### 问题

v2.7.1 在 QAM 里加了一个「修复权限」按钮，让用户执行
`sudo chmod a+w /sys/class/backlight/amdgpu_bl0/bl_power`，
并配了红框警告「屏幕只是变暗，因为 bl_power 是 root 只读」。

但真机实测早就证明：**chmod 之后写进去，这台 Deck 的驱动也完全不理**，
屏幕照旧亮着。所以这个按钮让用户照着做一件注定没用的事 ——
比不给指引更糟，因为它会让人以为「再折腾一下就能关屏」。

### Removed

- `fix_screen_permission` RPC
- `screen.ensure_permission()` / `screen._sudo_chmod()`
- `screen.diagnose()` 的 `can_turn_off` / `manual_command` 两个字段
- QAM 的「背光没能完全关闭」红框警告与「修复权限」按钮
- 6 条对应 i18n 文案（`qam.dimPartial` / `dimPartialBody` / `dimNeedFix` /
  `fixPermission` / `fixOk` / `fixOkBody` / `fixManual`）

### Changed

- **「背光没能完全关掉」从故障降级为正常现象**

  不再弹红框、不再提示修复。`screen.Dimmer.dim()` 的返回值里
  `backlight_off` 保留，但只作为**事实汇报**（诊断页会显示），
  不再驱动任何「请修复」的交互。

  关屏的实际手段是上层 `DimOverlay` 的纯黑遮罩 —— OLED 上黑像素不发光，
  等效于关屏。背光归 0 只是顺手省一点电，能关就关，关不掉不报错。

- `screen.py` 顶部文档重写：把「这台机器上没有任何 sysfs 途径能真正关屏」
  这个结论写在最前面，并说明 `bl_power` 即使可写也被驱动忽略。

### 测试

新增 4 项**回归测试**，锁住这条死路不要被加回来：
`ensure_permission` / `_sudo_chmod` 不存在、`diagnose()` 不再返回
`can_turn_off` / `manual_command`。

---

## [2.8.0] - 2026-11-27

**修复真机反馈：息屏后蓝牙自动断连（疑似进入休眠）**

### 结论先说

不是「疑似」——**就是整机休眠**。而且这跟息屏本身没有因果关系，
真正的链条是：

```
点「息屏当音箱」 → 用户不再碰 Deck → SteamOS 空闲计时器走完
→ Steam 调用 logind 的 Suspend() → 整机进 S3
→ 蓝牙适配器随总线一起挂起 → 手机/电脑看到「放着放着就断了」
```

之前几个版本只处理了「屏幕亮着」这一层（背光归 0 + 黑遮罩），
**完全没有碰休眠**。所以「屏幕确实黑了，但蓝牙照样断」——
这两个现象本来就互不相干。

### 为什么光靠背光/遮罩拦不住

Steam 客户端有**自己的**电源计时器（设置 > 电源 > 闲置后休眠），
到点后它请求的是**系统级 suspend**，跟显示子系统无关。实测确认：
即使背光真的关掉了，蓝牙也照样掉。

### Added

- **`inhibit.py`：logind 休眠抑制锁**

  息屏时同时持有一个 `systemd-inhibit --what=idle:sleep --mode=block` 的锁，
  期间 Steam 发来的睡眠请求会被 logind 直接拒绝
  （`org.freedesktop.login1.BlockedByInhibitorLock`），Deck 保持醒着，
  蓝牙链路不断。释放锁后一切恢复原状。

  **为什么用 `systemd-inhibit` 子进程而不是直接调 D-Bus `Inhibit()`？**
  logind 的 `Inhibit()` 返回的是**文件描述符**，锁的生命周期等于 fd
  保持打开的时间。用 `busctl` 拿 fd 要维持交互式会话并解析 SCM_RIGHTS，
  实现脆弱且容易泄漏；`systemd-inhibit` 就是官方为此提供的封装
  （持 fd、跑子进程、进程退出自动释放锁）。用它最稳。

  **为什么只抑制 `idle:sleep`？**
  **绝不能**抑制 `handle-power-key` / `handle-lid-switch`：
  抑制电源键会让用户按电源键也睡不了（只能长按强制断电），
  抑制合盖会让 Deck 塞进包里还发烫。只挡「自动休眠」这一种，
  手动操作一律照旧。

- **息屏期间蓝牙链路看护**

  休眠抑制是主防线，但它有可能因为权限 / 系统版本拿不到。
  所以加了第二道防线：息屏期间每 15 秒检查一次息屏时连着的设备，
  **发现断了就自动重连**。只在确实断开时才动作 ——
  对已连接的设备反复发 `connect` 会让对端闪断，反而更糟。

- **如实报告抑制失败**

  拿不到锁时 QAM 会明确提示「息屏期间蓝牙可能会断」，
  并说明原因和手动解法（关掉 Steam 的闲置休眠），
  而不是让用户自己去猜「为什么放着放着就断了」。

- 新增 RPC：`get_inhibit`（抑制状态 + `systemd-inhibit --list` 原始输出）
- `status()` 的 `screen` 字段新增 `inhibit_held` / `inhibit_available`
- 诊断页新增 `chk.inhibit` 自检项；诊断报告新增「休眠抑制」段落
  （含 logind 的 `IdleAction` / `IdleHint` / `PreparingForSleep` 原始值）

### Fixed

- **`report()` 会抛 `KeyError: 'name'`**

  自检项的字段名是 `key`（后端只返回 i18n key，文案由前端翻译），
  但 `report()` 里写的是 `c["name"]`。点「复制诊断报告」必定崩溃。
  这是 v2.5.0 做英文化时引入的，一直没被发现。

- **`chk.modules` 的详情硬编码成 `"8/8"`**

  新增模块后这个数字就永远是错的。改成按实际数量计算。

- **删掉「修复 bl_power 权限」这个误导入口**

  v2.7.1 加了一个「修复权限」按钮，让用户执行 `sudo chmod a+w bl_power`。
  但真机实测已经证明：**chmod 之后写进去，这台 Deck 的驱动也完全不理**，
  屏幕照旧亮着。让用户照着做一件注定没用的事，比不给指引更糟。

  删掉的东西：`fix_screen_permission` RPC、`screen.ensure_permission`、
  `screen._sudo_chmod`、`diagnose()` 的 `can_turn_off` / `manual_command`、
  QAM 的红框警告和按钮、对应的 6 条 i18n 文案。

  「背光没能完全关掉」也从**故障**降级为**正常现象**：不再弹红框、
  不再提示修复。关屏的实际手段是上层黑遮罩（OLED 上黑像素不发光）。

  同时在 `screen.py` 顶部把这个结论写成文档，并加了 4 项回归测试锁住，
  防止以后又把这条死路加回来。

### Changed

- **息屏遮罩改用 Steam 内部的 `UIComposition` 合成层**

  真机反馈「屏幕只是变暗，还能看到 Steam 头像和菜单图标」——
  单纯 `position: fixed` + 高 `z-index` **盖不住 Steam 的顶栏和 QAM**，
  因为它们在自己的合成层里，层级比插件的 DOM 更高。
  `createPortal` 到 `document.body` 也没用，问题不在 DOM 层级。

  改用 Steam 内部的 composition state 机制
  （`AddMinimumCompositionStateRequest` / `ChangeMinimumCompositionStateRequest`
  / `RemoveMinimumCompositionStateRequest`）把内容提升到 `Overlay` 合成层。
  参考实现：[steam3d/MagicBlackDecky](https://github.com/steam3d/MagicBlackDecky)。

  新增 `src/uiComposition.ts`（按源码特征匹配 hook，不靠函数名 ——
  打包后名字会被压缩）和 `src/views/DimOverlay.tsx`。
  ⚠️ 这是 Steam 的**内部 API**，不是公开接口，Steam 更新后可能失效，
  所以做了完整降级：找不到 hook 就只用普通遮罩（至少能变黑），且只警告一次。

- **息屏遮罩补上手柄输入捕获**

  Steam 的手柄输入由 `SteamUIStore.NavigationManager` 统一分发，
  **不产生 DOM keydown**。原来只监听 window 键盘事件，
  息屏后按 A 键屏幕不亮 —— 而手柄恰好是 Deck 上最常用的唤醒方式。
  现在额外用 `SetCatchAllGamepadInput` 捕获全部手柄输入。

### 测试

新增 22 项休眠抑制测试，重点是**安全边界**：
只抑制 `idle:sleep`、绝不抑制电源键 / 合盖 / 关机、
`hold()` / `release()` 的幂等性、没有 `systemd-inhibit` 时如实失败而不崩。

---

## [2.7.2] - 2026-11-27

### Fixed

- **「显示没有名称的设备」开关仍会漏出无名称设备**

  BlueZ 对没有广播名称的设备会生成 `Alias`，格式是 `AA-BB-CC-DD-EE-FF`
  （**横线**），而 `Name` / `Address` 用冒号。原来的 `is_mac()` 只认冒号写法，
  于是横线 Alias 被当成「真实名字」，`has_real_name` 错判为 `True`，
  过滤开关自然失效。改用 `is_mac_like()`（内部复用 `normalize_mac`）。

- **以前连过的设备扫不出来**

  `bluetoothctl devices` 只列已配对设备，未配对的历史设备不会出现。
  改为默认 `include_paired=True`，并对 BlueZ < 5.66 用 `paired-devices`
  子命令兜底（`devices Paired` 是 5.66+ 才有的）。

- **英文界面仍有中文残留**

  后端自检项直接返回了中文文案，前端切英文后照旧显示中文。
  改为只返回 `chk.*` i18n key，文案由前端按当前语言翻译。

### Changed

- 搜索改为**流式扫描**：边扫边出结果（2 秒轮询 + 已用时间 + 停止按钮 +
  信号强度条），不再是「等 20 秒一次性出列表」
- 设备列表与扫描结果共享同一个「显示没有名称的设备」状态

---

## [2.7.1] - 2026-11-27

### Fixed

- **息屏只变暗，屏幕仍然发亮**

  `brightness = 0` 在 Deck OLED 上会被内核**钳制**到最小值，屏幕仍微微发亮
  （真机反馈「很低亮度，但能看到 Steam 头像和菜单」）。
  OLED 的亮度是「硬件背光 + gamma 混合」实现的
  （kernel commit [44b0fed0](https://github.com/torvalds/linux/commit/44b0fed0a5947f54fd14255cd0766df952267bc5)），
  所以写 0 并不等于关屏。

  改为优先写 `bl_power`（真正切断背光电源），失败才降级到 `brightness=0`，
  并且**回读验证**实际生效值 —— 不假装成功。

- **遮罩没盖住顶栏**

  见 v2.8.0 的 `UIComposition` 改动（此版本先做了 `position: fixed` 全屏，
  仍在真机上确认盖不住，问题在 v2.8.0 才真正解决）。

### Notes

真机上确认的边界条件（记录下来避免以后重复踩）：

- `bl_power` 是 `-r--r--r-- root root`（0444），deck 用户写不了
- `steamos-priv-write` 这个 polkit 助手**只白名单了 `brightness`，不含 `bl_power`**
- 实测 `sudo chmod a+w bl_power` + `echo 1 > bl_power` **依然不能关屏** ——
  该驱动根本不理 `bl_power`。所以「修复权限」这条路在这台机器上无效，
  真正管用的是 v2.8.0 的 `UIComposition` 遮罩

> 这条结论后来变成了 v2.8.0 的一个修复项：既然路走不通，就把那个
> 「修复权限」入口整个删掉（见 v2.8.0 的对应条目）。

---

## [2.7.0] - 2026-11-27

### Added

- **息屏当音箱**

  QAM 面板新增「息屏当音箱（继续播放）」。当蓝牙音箱时屏幕常亮既费电
  又容易烧屏，现在可以真正关掉屏幕，音频不受影响。

  **为什么不用现有插件的做法？**

  MagicBlack 这类插件是往界面上盖一层纯黑。OLED 机型上黑像素不发光，
  等于关了；但 **LCD 机型（初代 Deck）背光仍然全亮**，一点电都省不了。

  **为什么不用 `xset dpms force off`？**

  Deck 跑在 gamescope（Wayland 合成器）上，X11 的 DPMS 命令对它无效
  （[ArchWiki](https://wiki.archlinux.org/title/Display_Power_Management_Signaling)
  明确说明「Wayland 下由合成器控制屏幕」）。

  **本插件的做法**：直接写背光 sysfs，把亮度置 0 —— 真正的硬件级关屏，
  LCD / OLED 都有效。SteamOS 提供
  `/usr/bin/steamos-polkit-helpers/steamos-priv-write` 这个 polkit 助手，
  **无需 root 密码**就能写 `/sys/class/backlight/*/brightness`
  （Steam 自己的亮度滑块走的就是这条路径），写完还会 `chmod a+w`，
  之后普通用户可以直接写。

  ### 安全边界（三重保护）

  背光归 0 后屏幕全黑，如果唤醒失败用户只能硬重启。所以：

  1. **超时兜底**：息屏后最多 5 分钟自动恢复，即使所有输入监听都失效
     也不会永久黑屏（前端和后端各有一个定时器）
  2. **任何输入立即恢复**：遮罩层接住 pointerdown / keydown / click
  3. **卸载自愈**：插件卸载或重载时，`_do_unload` 第一件事就是恢复背光

  恢复值是**息屏前实测的亮度**，不是硬编码，不会改变用户原有设置。

- 新增 `screen.py`（`find_backlight` / `read_brightness` / `write_brightness`
  / `Dimmer` / `parse_input_events`）
- 新增 RPC：`get_screen` / `dim_screen` / `undim_screen`
- `status()` 新增 `screen` 字段

### 测试

新增 16 项息屏测试：输入事件识别（键盘/触摸/指针/手势）、
兜底时限合理性、`Dimmer` 状态机（未息屏时 restore 是安全空操作）。

---

## [2.6.0] - 2026-11-27

代码质量重构，不改变用户可见行为。

### 类型安全（收益最大）

视图里 45 处 `any`，其中 `state: any` 等于关掉了整个状态树的类型检查 ——
这也是反复踩 bug 的根源（字段拼错、类型不匹配都不会报错）。

- `SettingsTab` / `EqTab` 的 `state: any` → `SpeakerStatus`
- `devLabel(d: any)` → `devLabel(d: BtDevice)`
- 预设列表、WiFi 列表、延迟档位、sink 列表全部用真实类型
- `catch (e: any)` → `catch (e)` + 新增 `errMsg(e: unknown)` 辅助函数

**立刻抓出 4 个真实缺陷**（补上后编译才通过）：
- `BtDevice` 缺 `rssi` / `uuids` / `services_resolved` 字段
- `Settings` 缺 `codec_preset` 字段
- `CheckItem` 的字段名是 `name`，但后端和代码都用 `key`
- 视图里 `c.name` 兜底分支引用了不存在的字段

### 死代码清理

- `backend.ts` 删除 11 个从未被视图调用的 api 方法（48 → 25 个）
- `main.py` 删除 4 个被新接口取代的旧 RPC：
  `scan_devices` / `stop_scan`（→ `scan_start`/`scan_list`/`scan_stop`）、
  `get_autoswitch` / `set_autoswitch`（无对应 UI）

### 重复逻辑合并

`Wp` 类的 6 个音量方法各自拼一遍 `wpctl` 命令，共 10 处重复。

抽出统一内核：
- `_vol_cmd(verb, node_id, arg, limit)` — 唯一入口，负责拼 target、
  加 `-l` 限幅、失败回退
- `_target(node_id)` — None 表示默认 sink，否则节点 id
- `_parse_vol(text)` — 统一解析音量与静音状态
- `_step(node_id, delta)` — 相对加减共用实现

**`wpctl` 调用点从 10 处降到 2 处。**

### 轮询开销

`status()` 每次要 fork 6~7 个外部进程。按变化频率分层缓存：
- Wi-Fi 频段：60 秒（原本每次轮询都跑一次 `iw dev`）
- 编码器预设列表：600 秒（静态数据）
- 设备 info：30 秒（图标/类别几乎不变）

**适配器、音量、设备列表、元数据全部保持实时查询**，不受缓存影响。

### 文件拆分

`bt.py` 1513 行混了三类职责，拆出 `btutil.py`：
- `btutil.py`（320 行）— 通用工具：MAC 归一化、命令执行、设备名推断、对端类型识别
- `bt.py`（1068 行）— BlueZ 封装

`bt.py` 保留 re-export，`bt.normalize_mac(...)` 等老写法仍然可用。

### 验证

- 后端离线测试：全部通过
- i18n 测试：EN/ZH 各 199 个 key，无硬编码中文残留
- 前端类型检查：通过
- 打包自检：7 项全过

---

## [2.5.5] - 2026-11-27

### Fixed

- **电脑推流声音小、手机没问题**（AVRCP 绝对音量把控制权交给了对端）

  根因是 `bluez5.hw-volume = [ a2dp_sink a2dp_source ]` 里的 `a2dp_sink`。
  启用后音量控制权通过 AVRCP 绝对音量交给对端，而不同对端实现差异极大：
  - 手机：多数不实现或实现不完整 → Deck 自己控制，正常
  - Windows：完整实现 → 电脑的音量滑块直接决定 Deck 音量

  修法一（根本）：`hw-volume` 只保留 `a2dp_source`，
  接收方向完全由 PipeWire 软件音量控制。

  修法二（补偿）：新增 `classify_peer()` 识别对端类型
  （Icon → Class of Device → 名字关键词三层兜底），
  识别到电脑推流时额外再给 1.2 倍增益。

---

## [2.5.4] - 2026-11-27

### Fixed

- **一键增益完全失效**

  它先调 `wpctl get-volume` 读当前值再算目标值：

  ```python
  cur = await self.wp.get_volume()      # 真机上读不到，抛异常
  target = max(cur["volume"], g)
  await self.wp.set_volume(target)      # 整段被 except 吞掉
  ```

  而 `get_volume` 在真机上一直不可靠，一旦抛异常整段就被跳过 ——
  用户点了按钮，音量毫无变化。

  改成直接设绝对值，完全不读。前端从单个按钮改成
  100% / 130% / 150% / 200% 四档，`MAX_GAIN` 提到 2.5。

---

## [2.5.3] - 2026-11-27

### Fixed

- **配对电脑时报「设备地址不合法」**

  `is_mac()` 的正则只接受「大写冒号」格式，但 BlueZ 在不同场合给的
  格式不一致（横线 Alias、小写输出），前端传进来校验就失败。

  新增 `normalize_mac()`：去分隔符 → 校验 12 位十六进制 → 重新按冒号
  分组大写。`is_mac` / `is_mac_like` 都改为复用它，5 处校验点全部
  改成「先归一化再用」。

---

## [2.5.2] - 2026-11-27

### Fixed

- **「显示没有名称的设备」开关对已配对列表无效**

  开关只作用于扫描结果，用户看到的「未知设备」其实来自已配对列表。

  - `showUnnamed` 状态提到 `DevicesTab` 层，两个列表共用
  - 后端 `friendly_device_name` 的中文兜底改为中性的 `? · XX:XX`
  - 前端新增 `devLabel()`，无名设备按当前语言显示

---

## [2.5.1] - 2026-11-27

### Fixed

- **无名称设备过滤失效**

  BlueZ 对没广播名字的设备会自动生成 `Alias`，格式是
  `AA-BB-CC-DD-EE-FF`（**横线**），而 `is_mac()` 只认冒号，
  于是横线 MAC 被当成「真实名字」，`has_real_name` 错判为 True。

  新增 `is_mac_like()` 统一处理各种写法。

- **以前连接过的设备扫不出来**

  `list_discovered` 里 `if not include_paired: continue` 把所有已配对
  设备过滤掉了。默认改为 True，扫描列表里已配对设备显示「已配对」
  标签、按钮变成「连接」。

- **连接管理不完整**

  参考 [DeckyLoader-Bluetooth](https://github.com/introkun/DeckyLoader-Bluetooth) 补齐：
  - `device_action` 新增 `block` / `unblock` / `alias`
  - 新增 `disconnect_all`
  - `info()` 新增 `services_resolved` 和 `uuids`
  - **`bluetoothctl` 版本兼容**：`devices Paired` 是 5.66 才有的子命令，
    旧版本退回 `paired-devices`
  - 已配对设备支持一键切换信任/取消信任

---

## [2.5.0] - 2026-11-27

### Added

- **流式扫描**（非阻塞，边扫边出）

  之前是阻塞扫描：点一下要干等 20 秒，界面上只有静止的「正在搜索…」，
  无法中途停止，也没有信号强度。

  - 拆成 `scan_start` / `scan_list` / `scan_stop` 三个 RPC
  - `start_discovery` 改为后台任务（非阻塞）
  - 前端每 2 秒轮询，显示已用秒数和已找到数量
  - 新增 RSSI 解析和 4 格信号强度条
  - 排序：已连接 > 已配对 > 有名字 > 信号强

- **「显示没有名称的设备」开关**

- **i18n 补全**

  诊断页自检项原来是后端返回硬编码中文，切英文后仍是中文。
  改为后端只返回 i18n key（`chk.*`），前端按语言翻译。
  另修掉 13 处残留硬编码中文。

  新增 `tests_i18n.py` 长期校验：词典一致性、源码引用完整性、
  后端 key 有翻译、无硬编码中文残留。

---

## [2.4.5] - 2026-11-27

真机反馈：音量调节正常了、卸载安装正常了。

### Fixed

- **卸载慢**

  `_unload()` 里有两处阻塞等待，Decky 要等它返回才算卸载完：
  - `bt.stop_agent()` → `await wait_for(proc.wait(), 3.0)` 最坏 3 秒
  - `power.stop()` → `await wait_for(proc.wait(), 2.0)` 最坏 2 秒

  合计最坏 **5 秒**。

  修法：
  - `stop_agent(quick=True)` / `SleepWatcher.stop(quick=True)`：
    kill 后**不等子进程退出**（由系统回收）
  - `_unload` 拆成 `_do_unload` + `asyncio.wait_for(..., timeout=2.0)` 整体兜底
  - 正常路径等待也从 3.0s/2.0s 缩短到 1.5s/1.0s

  这个 bug 从 v1.0.0 就存在（`stop_agent` 的 3 秒等待），一直没被发现，
  因为之前没人真正卸载过。

### Notes

**一次误判的教训**

真机曾出现 `TypeError: Failed to fetch dynamically imported module`，
当时判断为「`plugin.json` 的 `name` 含空格导致 URL 404」，并把
`Bluetooth Speaker` 改成了 `BluetoothSpeaker`。

**这个判断是错的。** 实测证明 `name` 含空格完全正常（前端会做 URL 编码），
那次加载失败是替换文件过程中的暂时状态。`name` 已改回 `Bluetooth Speaker`。

`pack.py` 的自检也相应放宽：只拦截真正会破坏 URL 的字符
（`/ \ ? # % & +`），空格与中文都放行。

教训：**看到报错先要证据，不要凭症状联想就改配置。**

---

## [2.4.4] - 2026-11-27

### Fixed

- **外部音源滑条没删干净**

  v2.4.3 只删了 QAM 的主音量滑条，「正在播放」卡片里还留了一个外部音源
  `SliderField` —— 用户看到的就是这个。

  外部源也改成 `-10% / 静音 / +10%` 三个按钮，新增
  `bt.step_volume_of()` 与 `step_source_volume` RPC。
  现在 QAM 面板里没有任何音量滑条。

---

## [2.4.3] - 2026-11-27

### Changed

- **删掉音量滑条，改为相对调节按钮**

  真机上 `wpctl get-volume` 读取一直不可靠（滑杆在最右却显示 0%）。
  与其显示错误数据，不如不显示。

  - 移除主音量 `SliderField`（不再依赖读取当前值）
  - 改为 5 个相对调节按钮：`-10% / -5% / 静音 / +5% / +10%`
  - 新增 `bt.step_volume()`：用 wpctl 的相对语法（`10%+` / `5%-`），
    加减由 wpctl 内部完成，**不需要先读到当前值**，因此永远有效
  - 提示用户用 Steam 音量键查看精确数值

---

## [2.4.2] - 2026-11-27

### Fixed

- **`run_cmd()` 没传会话环境变量**（音量读取失败的真正根因）

  真机现象：滑杆在最右边但显示 0%，Steam 自己的音量条是满的。
  这说明 `wpctl` 读取失败被当成 0。

  根因：所有 `wpctl` / `pactl` / `pw-dump` 调用都缺 `XDG_RUNTIME_DIR`。
  PipeWire 客户端靠它定位 socket，缺失时报：

  ```
  pipewire-0 is not an absolute path and no runtime dir found.
  Set one of PIPEWIRE_RUNTIME_DIR, XDG_RUNTIME_DIR
  ```

  之前只在 `systemctl --user` 那条路径补了环境变量，漏掉了 `wpctl`。

  - `run_cmd()` 默认注入 `_user_session_env()`
    （`XDG_RUNTIME_DIR` + `DBUS_SESSION_BUS_ADDRESS` + `PIPEWIRE_RUNTIME_DIR`）
  - 配对 agent 的两处 `create_subprocess_exec` 同样补上
  - `get_volume()` 读失败返回 `ok=False` + error，不再静默返回 0
  - 前端读取失败显示「读取失败」而非误导性的 0%

---

## [2.4.1] - 2026-11-27

### Fixed

- **`auto_gain` 在 90 秒保护期后仍会覆盖用户设置**

  用户把音量调到 50%，90 秒后自动增益发现 50% < 75% 阈值，又拉回 100%。
  感受就是「调了没用、自己会跳」。

  - `auto_gain` 默认改为 `False`
  - 即使开启也只在「每个音源会话补一次」（`_auto_gain_done` 标记）
  - 用户手动调过后，本次会话内永久不再干预
  - 不再动总音量，只处理外部源偏轻

- **前端 3 秒交还控制权，但空闲轮询间隔是 10 秒**

  3 秒时后端读到的还是旧值，滑杆立刻跳回去。

  - 改为「确认式交还」：后端值与我们设的值相差 ≤2% 才交还
  - 15 秒上限兜底，防止写入失败时永远卡在本地值

---

## [2.4.0] - 2026-11-27

按一份外部代码评审意见逐条自查，修复 3 项同类问题。

### Changed

- **依赖升级**
  - `@decky/ui` 4.16.5 → **5.0.2**
  - `@types/react` 18.3.31 → **19.1.1**
  - `@types/react-dom` 18.3.7 → **19.1.1**
  - `typescript` 5.6 → 5.9.3

  验证：`@decky/ui` 5.x + React 19 类型对本插件无破坏性变更。

- **轮询节流**（评审意见「2 秒轮询太频繁」）

  后端每次 `status` 要 fork+exec 4~6 个外部命令，比网络请求更重。

  - **可见性感知**：不可见时降频到 30s（不停掉，避免过期数据）
  - **自适应**：有音源播放 4s / 空闲 10s
  - `setTimeout` 链替代 `setInterval`，间隔可动态变化
  - 请求去重：`_inflight` 保证同一时刻只有一个 `status`

- **设置项类型校验**（评审意见「后端不该假设读到的是自己的数据」）

  - 新增 `_setting_ok()`：逐项校验类型/范围/枚举白名单
  - bool/int/str 严格区分（含 `bool` 是 `int` 子类这个 Python 坑）
  - `last_device` 必须是空或合法 MAC
  - 字符串长度上限 200
  - 类型不对就丢弃该项回退默认值，并记日志

### 未采纳的评审意见

- **`ssl=False` 不安全** —— 本插件后端零网络请求，不适用
- **列表要虚拟化** —— 设备列表通常 <10 条，EQ 预设固定 5 条
- **`dist` 不该进仓库** —— Decky 商店要求装即可用，参考项目也提交产物

---

## [2.3.0] - 2026-11-27

### Added

- **无名称设备的可读标签**

  `bluetoothctl devices` 对没广播名称的设备只输出 MAC，之前界面直接显示
  一串地址，用户不知道是什么设备。

  新增 `friendly_device_name()` 推断链：
  1. `Name`（设备广播名）
  2. `Alias`（BlueZ 侧别名）
  3. **按 Icon / Class 推断类型 + MAC 后四位**，如「手机 · EE:FF」
  4. 纯 MAC 兜底

  无真实名称的设备标注「设备未广播名称」，排序时排在有名字的后面
  （没名字的通常是不该连的杂项设备）。

- **i18n：默认英文，跟随 Steam 界面语言**

  新增 `src/i18n.ts`，**153 个 key** 的中英双语词典。

  语言探测顺序：
  1. `SteamClient.Settings.GetLanguage()`（最准）
  2. `navigator.language`
  3. 兜底 `en`

  `schinese` / `tchinese` / `zh-*` 归一化为 `zh`。插件显示名也跟随语言。

---

## [2.2.1] - 2026-11-27

### Fixed

- **音量条与实际音量不同步**（第一次尝试，未彻底解决）

  自动增益每轮轮询强行拉回 100%，用户刚拖动就被拽回去。
  加了 90 秒保护期 + 前端拖动状态 —— 但没抓到真正根因，
  最终在 v2.4.1 / v2.4.2 / v2.4.3 才彻底解决。

- **滑杆下方横线遮挡音量数字**

  去掉 `marginTop: -2` 负边距，音量数字移到滑杆上方，
  避开 `SliderField` 自带底边框。

### Added

- **音质优化**（`quality.py`）
  - 三档编码器预设：均衡（SBC-XQ + AAC）/ 音质优先（LDAC）/ 稳定（SBC）
  - `bluez5.enable-sbc-xq = true`，码率 328 → 452 kbps
  - `resample.quality` 提到 10，改善 44.1→48 重采样劣化

- **Wi-Fi 干扰检测**（`wifi.py`）

  蓝牙与 2.4GHz Wi-Fi 共用射频，是音频卡顿的头号原因。
  插件检测 Wi-Fi 频段并提示切 5GHz。

---

## [2.1.1] - 2026-11-27

### Fixed

- **爆音**（部分是本鱼造成的）

  v2.0.4 把 `MAX_GAIN` 提到 3.0，软件增益超 100% 必然削波。

  - `SAFE_GAIN=1.5` / `MAX_GAIN=2.0`，一键增益默认 1.3
  - EQ filter-chain 末尾串 `clamp`（内置零延迟硬限幅，钳 ±1.0）
  - 左右声道各一个 clamp，正确连线
  - 滑杆上限 300% → 150%，超 100% 明确标注「可能破音」

- **卡顿**（`client too slow`）

  - `node.pause-on-idle = false`（避免恢复播放爆点）
  - `session.suspend-timeout-seconds = 0`（不自动挂起）
  - `node.quantum = 1024`（给足缓冲）

---

## [2.1.0] - 2026-11-27

### Added

- **插件内搜索配对**

  真机反馈：配对只能自己去系统蓝牙设置里手动做，体验很差。
  根因是插件只有「被搜索」能力，没有「主动搜索对端」的能力。

  - `bt.py` 新增 `start_discovery` / `stop_discovery` /
    `list_discovered` / `pair_and_trust`
  - 前端新增 `ScanPanel`：搜索 20 秒 → 列出未配对设备 →
    一键配对 + 信任 + 连接
  - 设备按类型显示图标（手机/电脑/音箱），已连接的排前面

---

## [2.0.5] - 2026-11-27

### Fixed

- **平直模式仍挂着空 EQ 虚拟 sink，导致声音偏小**

  真机 `wpctl status` 显示即使选了「平直（关闭）」，
  `filter-chain` 虚拟 sink 依然存在：

  ```
  effect_input.bt_speaker_eq   [Audio/Sink]
  effect_output.bt_speaker_eq  [Stream/Output/Audio]
  ```

  这导致所有音频多绕一级虚拟设备，叠加总音量 0.75 后明显偏轻。

  `eq.apply("flat")` 改为直接删除配置文件，不创建节点。

---

## [2.0.4] - 2026-11-27

### Added

- **音量增益**（解决蓝牙接收声音小）

  - `MAX_GAIN` 提到 3.0（wpctl 软件音量可超 100%）
  - QAM 滑杆上限 150% → 300%，显示当前百分比与增益标记
  - 一键增益按钮（`boost_volume`，总音量 + 外部源同时拉高）
  - 自动增益（`auto_gain`，外部源 <75% 时自动拉满）

  > ⚠️ 这个版本的 3.0 上限后来在 v2.1.1 被降回 2.0 —— 它直接导致了爆音。

---

## [2.0.3] - 2026-11-27

真机验证反馈的三个问题。

### Fixed

- **切换均衡器报「重启 PipeWire 失败」**

  Decky 后端进程没继承 `XDG_RUNTIME_DIR`，`systemctl --user` 连不上
  会话总线（`Failed to connect to bus: No medium found`）。

  新增 `bt._user_session_env()`，`systemctl --user` 调用显式带环境变量，
  并加 `sudo -n` 兜底。

- **配对码 / 通行密钥不正确，无法配对**

  BlueZ 的 Just-Works 重配对问题（[bluez#428](https://github.com/bluez/bluez/issues/428)、
  [bluez#798](https://github.com/bluez/bluez/issues/798)）：两端密钥不一致时
  `JustWorksRepairing = never` 拒绝替换。

  新增「修复配对」（`repair_device`）：删记录（含密钥）→ 重启 agent →
  重新配对 + 信任。

- **全屏页标题被 Steam 状态栏遮挡**

  外层容器用 padding 让位（顶 58px / 底 62px，叠加 `env(safe-area-inset-*)`），
  内层单独做滚动容器。

### Added

- rfkill 阻挡识别（`PowerState: off-blocked` 时给出准确提示）
- 配对 agent 改用 `bluetoothctl --agent=NoInputNoOutput` 启动参数
- 配对状态显示，可一键重启 agent

---

## [2.0.1] - 2026-11-27

**修复真机上「插件加载失败：SyntaxError: Unexpected token 'export'」**

### Fixed

- **`pack.py` 漏打 `package.json`**

  Decky Loader 靠 `package.json` 的 `type` 字段决定前端加载方式：

  | 条件 | 加载方式 | 结果 |
  |---|---|---|
  | 有 `package.json` 且 `type == "module"` | ESM：`import(url)` | ✅ |
  | 没有 `package.json` | 旧版 IIFE：`eval(源码)` | ❌ ESM 产物抛语法错 |

  rollup 产物是 ESM，但 zip 里没 `package.json`，于是走了 `eval()` 路径。

  **对比验证**：`decky-netease-music.zip` 有 `package.json` + `type: module`
  所以能加载；两个包的 `dist/index.js` 结尾格式完全一致，差异只在 `package.json`。

  - `pack.py` 加入 `package.json`，新增 3 项自检
    （存在性 / `type` 必须是 module / dist 必须是 ESM）
  - `install.sh` 同步校验

---

## [2.0.0] - 2026-11-26

综合打磨：诊断完善、报告导出、文档重写。

### Added

- **12 项自检**（`_run_checks`）：把「能不能用」从让用户猜变成明确的 ✅/❌
  - bluetoothctl / busctl / wpctl 可用性
  - 检测到适配器、支持 A2DP Sink、已上电、agent 在跑、可被发现
  - PipeWire 有音频输出、版本可读
  - 8 个后端模块是否全部加载
- **一键复制诊断报告**（`report` RPC）：生成纯文本报告，含版本、自检、工具、模块、设置、原始输出
- **前端诊断页重做**：自检结果用颜色区分、模块加载状态、报告预览

### Changed

- **README 完全重写**：定位、功能矩阵、原理图、硬性约束、版本历史、致谢
- 诊断页的「命令可用性」从 5 个扩到 9 个（新增 `pactl` / `pw-dump` / `pw-link` / `gdbus`）

### Docs

- 明确写出 5 条硬性约束，供后续开发者参考：
  1. 后端只用标准库（PyInstaller 冻结环境）
  2. 命令探测走绝对路径（Decky v3.2.6 前不继承 PATH）
  3. 不用 `wpctl set-default` 做自动切换（会永久记住并压过优先级）
  4. `flags` 写 `"root"` 不是 `"_root"`（loader 源码实证）
  5. 常驻用 `systemctl --user`

---

## [1.7.0] - 2026-11-26

AVRCP 元数据 —— Deck 屏幕不再黑着。

手机连上放歌后，QAM 里之前只知道「有个外部音源」。但 AVRCP 协议一直在传曲名 / 歌手 / 专辑 / 时长，BlueZ 已经解析好放在 D-Bus 上，只是没人读。

### Added

- **`metadata.py`**：读取 `org.bluez.MediaPlayer1` 的曲目信息
  - 路径：`/org/bluez/hci0/dev_XX_XX_XX_XX_XX_XX/player0`
  - 属性：`Track`（dict）、`Position`（毫秒）、`Status`
  - `parse_busctl_dict()` 手写 `a{sv}` 解析器（busctl 的输出格式没有现成库可用）
- **QAM 显示**：歌名 / 歌手 / 专辑、播放位置与总时长、播放状态徽章（播放中 / 已暂停 / 已停止）
- 状态指示点按 `playing` / 非 playing 区分明暗

### Design Notes

**读不到时静默降级，不报错。** 不是所有手机都实现 AVRCP 元数据（尤其部分 Android 自带播放器）。这不是错误，只是对方没提供 —— 报错反而会误导用户。

`busctl` 输出 `Track` 的格式形如：
```
a{sv} 3 "Title" s "夜曲" "Artist" s "周杰伦" "Duration" u 210000
```
没有现成的 Python 库能直接解析这个文本（`dbus-python` 在 Decky 冻结环境里 import 不到），所以手写了个正则解析器，覆盖 `s`/`u`/`i`/`x`/`t`/`q`/`o`/`b`/`d` 几种类型。

### Tests

- 新增 27 项元数据自检（路径构造、`a{sv}` 解析、缺失字段容错、状态文案、时长格式化）

---

## [1.6.0] - 2026-11-26

延迟档位 + 多输出同步。

### Added

- **`output.py`**：延迟档位与多输出配置
- **延迟档位**（三选一，显示估算 ms）
  - `low` 低延迟（约 60ms）：缓冲小，看视频口型更同步
  - `balanced` 均衡（约 120ms，默认）
  - `stable` 抗卡顿（约 240ms）：干扰环境下更稳
  - 用 `node.latency` + `bluez5.decode-buffer.latency` 实现
- **多输出同步**（`libpipewire-module-combine-stream`）
  - 创建虚拟 sink「Deck 多输出（同步）」，声音同时送到内置喇叭 + 蓝牙耳机 + 有线耳机
  - `combine.latency-compensate = true` 尝试对齐各流延迟
  - 用 match 规则动态匹配，新插入的设备也能自动加入
- 新增 RPC：`set_latency_profile` / `set_multi_output` / `list_outputs`
- 设置页新增延迟档位卡片与多输出开关

### Design Notes

**方向很重要。** 这是 Deck **同时推流到多个输出设备**（喇叭 + 多副耳机），不是「多个蓝牙源同时连 Deck」。

后者受协议限制做不到：AVDTP v1.3 §5.3 规定同一适配器上一个本地 SEP 只能连一个远端 SEP，PipeWire 作者 Wim Taymans 的提交原文是「bluez5: endpoint can be used only by one device at a time ... Trying to have it connected to multiple remotes either fails or causes misbehavior later on」（a58d815）。

UI 上直接把这句限制写出来了，避免用户误解。

### Tests

- 新增 22 项 output 自检（档位顺序、配置生成、指定/不指定 sink、开关状态、配置文件生命周期）

---

## [1.5.0] - 2026-11-26

均衡器 —— 占住 Decky 生态里 EasyEffects 的空白位。

调研确认：**Decky 生态没有任何 EasyEffects 包装**（GitHub 搜索 0 结果），而 Deck 自带喇叭与便宜蓝牙音箱的频响都不怎么样，EQ 是感知提升最大的一项。

### Added

- **`eq.py`**：基于 PipeWire 内置 `param_eq` 的均衡器
- **5 个预设**
  - `flat` 平直（关闭）
  - `bass` 低音增强（补 Deck 喇叭偏薄的低频）
  - `vocal` 人声清晰（抬中频、削低频浑浊，适合播客）
  - `bright` 明亮通透（抬高频细节，适合古典）
  - `loudness` 等响补偿（小音量下补两端，夜间用）
- **AutoEQ / Squiglink 曲线导入**：粘贴 `ParametricEQ.txt` 内容即可
  - 自动转换 `PK`/`LSC`/`HSC`/`LPQ`/`HPQ`/`BP` → PipeWire 的 `bq_peaking`/`bq_lowshelf`/`bq_highshelf`/...
  - 解析 `Preamp`，跳过 `OFF` 的行，报告无法识别的行数
  - 最多 20 段
- 新增 RPC：`set_eq_preset` / `remove_eq` / `import_autoeq`
- 新增「均衡器」标签页

### Design Notes

**为什么不用 EasyEffects？** 它是 flatpak，需要用户手动装 + 手动常驻（flatpak 版没配自动启动的 dbus service），还依赖一大堆 LSP / Calf / ZamAudio 插件。对「只想调个低音」的用户太重。

**为什么用 `param_eq`？** 它是 PipeWire **内置**的 builtin 滤波器，不依赖任何外部插件，纯配置文件，随 PipeWire 启动自动加载。`filters` 数组可以直接内联曲线，不需要外部文件。

**配置结构**：虚拟 sink（`Audio/Sink`，应用往这里输出）→ `param_eq` → 真实扬声器（`node.passive = true`）。

### Fixed

- `build_conf` 未知预设回退时，注释里写的还是传入的原名而不是 `flat`（测试抓到的）

### Tests

- 新增 30 项 EQ 自检（5 个预设的 type 合法性、配置生成、AutoEQ 三种类型转换、OFF 行跳过、垃圾输入、配置文件生命周期）

---

## [1.4.0] - 2026-11-26

静音自动断开 + 音量归一化。两个来自成熟产品的启发，针对掌机场景改造。

### Added

- **`silence.py`**：静音守卫与音量归一化
- **静音自动断开**（抄 Airfoil 的 Silence Monitor）
  - 手机放完歌常忘了断开，A2DP 链路继续占着蓝牙射频，既耗电又让手机通知音被吞掉
  - 可设 0–600 秒（0 = 关闭），超时自动断开所有已连接设备
  - QAM 显示倒计时
- **音量归一化**（抄 Sonos 音量体验规范）
  - 记录外部源音量基线，跳变超过 25% 时提示并计数
  - **温和方案**：只提示不粗暴改写，避免「一插上就炸音」
- 新增 RPC：`set_silence_timeout` / `set_volume_baseline` / `reset_volume_baseline`

### Design Notes

**为什么不用 `pw-record` 采电平判静音？**

真正判断「有没有声音」需要采集 sink monitor 的采样算 RMS，代价是：持续占用一个 capture 流（额外 CPU 与延迟）、需要解析裸 PCM、在省电场景下得不偿失。

改用 **`pw-dump` 的 `node.state`** 判断：没有音频流时节点会进入 idle/suspended。零额外开销，且比猜电平可靠得多。拿不到 `pw-dump` 时退回「有没有 `bluez_input` 节点」这个弱信号。

### Tests

- 新增 17 项静音/归一化自检（超时触发、从未活跃不触发、坏 JSON、跳变检测）

---

## [1.3.0] - 2026-11-26

音频焦点策略 + 编码器可见性。

### Added

- **`focus.py`**：音频焦点策略执行器
  - `coexist`（默认）：手机推流与游戏声音共存
  - `receiver_first`：优先保证推流音质，自动关闭「切通话模式」
  - `manual`：插件完全不插手
- **编码器显示**：读 `pactl list cards` 的 `Active Profile`，翻译成「SBC / SBC-XQ / AAC / LDAC / aptX」，并标明方向（接收 / 发送 / 通话）
- **`set_autoswitch` / `get_autoswitch`**：直接控制 `bluetooth.autoswitch-to-headset-profile`
- **前端设置页**：三选一焦点模式（单选卡片）、编码器信息面板

### Design Notes

**刻意不使用 `wpctl set-default` 做自动切换。** 两个真实原因：

1. `wpctl set-default` 的选择会被**永久记住**在 default-streams 状态文件里，并且在 `find-selected-default-node.lua` 里获得 `priority = 30000 + priority` 的加成，压过所有 `priority.session`。一旦设过，用户之后在系统里怎么切都会被抢回去，只有 `wpctl clear-default` 能忘掉。
2. [GNOME #3800](https://gitlab.gnome.org/GNOME/gnome-control-center/-/work_items/3800) 就是这个机制导致的：设备移除时被改写成 fallback，之后内置扬声器永远抢不走默认。

所以插件只在「外部源出现/消失」时做一次性路由修正，**不写入持久状态**，用户自己选的默认设备永远优先。

### Fixed

- `summarize_profile` 的两个漏判：
  - `sbc_xq`（下划线）之前只匹配 `sbc-xq`（连字符），不同 PipeWire 版本两种写法都出现过
  - `headset-head-unit`（PulseAudio 传统通话 profile 名）里没有 `hfp` 字样，之前翻译不出来

### Tests

- 新增 12 项焦点/编码器自检（含 6 种 profile 名变体）

---

## [1.2.0] - 2026-11-26

「谁在放歌」实时显示 + 外部音源独立音量控制。

之前连上手机后 QAM 里一片空白——不知道谁在放、音量多大、能不能单独调。
这个版本把这条链路补完了。

### Added

- **`nodes.py`**：PipeWire 节点图解析
  - 从 `wpctl status` 解析出 Sinks / Sources / Streams / Devices / Clients 五节
  - `find_bt_input()` 认出 `bluez_input.<MAC>` 节点（外部设备推流进 Deck）
  - 正确跳过 Streams 里的端口子行（`61. output_FL > ...`）
  - 正确处理 `wpctl status` 的 box-drawing 前缀（`│ ├ └ ─`）与默认节点 `*` 标记
- **QAM「正在播放」卡片**：显示外部音源设备名 + 绿点脉冲 + 「外部音源」徽章
- **外部音源独立音量**：`wpctl set-volume <节点id>` 单独调节，**不影响游戏声音**
- **外部音源独立静音**：`set_source_mute`
- 新增 RPC：`set_source_volume` / `set_source_mute`
- `bt.py` 新增 `get_volume_of` / `set_volume_of` / `set_mute_of`（按节点 id 操作）

### Fixed

- **`pack.py` 漏包自检**：v1.1.0 漏打了 `power.py`，这次加的自检立刻抓到了 `nodes.py` 漏打
- **`package.json` BOM**：PowerShell `Set-Content -Encoding UTF8` 会写入 BOM，导致 rollup 报 `Unexpected token '\ufeff'`

### Tests

- 新增 13 项节点解析自检（真实 `wpctl status` 格式，含 box-drawing 与端口子行）

---

## [1.1.0] - 2026-11-26

跨睡眠保活与自动重连 —— 掌机独有的场景，桌面软件不需要处理，因此没有现成方案可抄。

### Added

- **睡眠/唤醒监听**（`power.py`）：订阅 logind 的 `PrepareForSleep` 信号
  - 优先用 `busctl monitor --match`，退回 `gdbus monitor`
  - **不用 `dbus-monitor --system`**：它首步请求 `org.freedesktop.DBus.Monitoring.BecomeMonitor`，系统总线上该权限只给 root，普通用户会被 AccessDenied 并退回已弃用的 eavesdropping 模式
- **睡前快照**：记录 `powered` / `discoverable` / 已连接设备列表 / 上次设备 MAC
- **唤醒恢复**：按固定顺序执行，顺序有讲究
  1. 上电（睡眠时可能被 rfkill 关掉）
  2. 重启配对 agent（子进程被内核冻结过，很可能已失联）
  3. 恢复可发现（`DiscoverableTimeout` 在睡眠期间照常计时）
  4. 重连睡前连着的设备（优先 `last_device`）
- **唤醒延迟**：等待 4 秒让 BlueZ / WirePlumber 重新枚举设备后再恢复
- **设置项** `resume_restore`（默认开）、`last_device`（自动记录）
- **前端**：设置页新增「睡眠唤醒后自动恢复」开关，显示已捕获事件数与最近一次事件

### Technical

- `SleepWatcher.parse_sleep_state()` 同时兼容 `busctl` 的多行输出与 `gdbus` 的单行 `(true,)` 格式
- 监听进程退出不抛异常，仅记录日志 —— 睡眠监听失败不影响主功能
- 新增 8 项离线自检覆盖两种信号格式

---

## [1.0.0] - 2026-11-26

首个可用版本。把 Steam Deck 变成一台可被手机 / 电脑连接的蓝牙音箱（A2DP Sink）。

### Added

- **QAM 快捷面板**：状态徽章（蓝牙开关 / 可被发现 / 已连接数）、可发现开关、已连接设备一键断开、音量滑杆
- **全屏管理页**：三个标签页
  - 已配对设备：连接 / 断开 / 移除
  - 设置：设备改名、自动启动、可发现保活开关、系统信息
  - 诊断：命令可用性、`bluetoothctl show` 原始输出、`wpctl status`、插件日志
- **免 PIN 配对**：后端常驻 `bluetoothctl` + `agent NoInputNoOutput`，手机侧点一下即配对
- **可发现性保活**：把 `DiscoverableTimeout` 设为 0，并每 60 秒复查一次（BlueZ 默认 180 秒隐身）
- **「音箱优化」一键配置**：写入用户级 `~/.config/wireplumber/wireplumber.conf.d/50-bt-speaker.conf`
  - 收窄 `bluez5.roles` 到 A2DP 两个角色，规避双角色设备协商成 `audio-gateway` 导致没声音
  - `bluez5.media-source-role = "playback"`：外部推流直出到本机扬声器
  - 关闭 `autoswitch-to-headset-profile`：防止掉成 mSBC 单声道
  - 给 `a2dp_sink` 补上 `bluez5.hw-volume`（默认值里没有）
- **音量控制**：走 `wpctl`，与 Steam 音量键、系统音量条同一个音量
- **零 root 依赖**：只用系统自带的 `bluetoothctl` / `busctl` / `wpctl`，`flags: []`
- **离线自检**：`tests_offline.py` 覆盖解析逻辑（真实 `bluetoothctl show` / `wpctl status` 样例、MAC 注入防护、配置生成与清理）

### Technical

- 后端纯标准库（`asyncio` / `subprocess` / `json` / `re`），不依赖 `dbus-python` 等第三方包
- 命令探测走绝对路径（`/usr/bin` 等），规避 Decky v3.2.6 之前子进程不继承 PATH 的问题
- 前端状态单例 + 4 秒轮询，QAM 与全屏页共用一份
- 所有 RPC 包 `_safe` 装饰器，错误以 `{"__bt_error__": "..."}` 回传前端

### Docs

- `docs/功能拓展与竞品调研.md`：118 个 Decky 插件全量扫描、硬约束（AVDTP SEP 限制）、三层路线图、参考来源

### Known Limitations

- 同一适配器同一时刻只能有一个 A2DP 源设备（AVDTP v1.3 §5.3 协议限制）
- 有 150–300ms 延迟（蓝牙 A2DP 固有）
- 编码以 SBC 为主
- 不支持麦克风回传
- **未在真机上验证**（polkit 是否放行 `deck` 用户调 `org.bluez` 待实测）

---

## [Unreleased]

见 [功能拓展与竞品调研](docs/功能拓展与竞品调研.md) 的路线图章节。
