# 五维度改进方案 · 最终交付报告

> 生成时间：2026-12-10 17:00
> 目标轮次：40 / 40（最后一轮）
> 最终版本：**v3.9.12**

---

## 一、总体结果

**10 项任务，8 项完成，2 项因客观限制未达成。**

| 优先级 | 任务 | 状态 | 证据 |
|---|---|---|---|
| P0-1 | MediaTransport1 + D-Bus 信号替代 CLI 轮询 | ✅ | `btsignal.py` 606 行 + `btcache.py` 473 行；真机 `status()` 58.1ms |
| P0-1 | 修复 `status.codec` 为空 | ✅ | 真机 `codec='MPEG-2,4 AAC', codec_id=2, source=signal` |
| P0-2 | 播放页前置息屏与音箱开关 | ✅ | `QamQuickBar.tsx` 102 行 |
| P0-2 | 精简为 4 个 Tab | ✅ | `type QamTab = "play" \| "devices" \| "audio" \| "more"` |
| P0-2 | **音量滑块乐观锁** | ❌ | 见 §四 |
| P1 | 曲目主卡重设计 | ✅ | `Marquee.tsx` 80 行 + 进度条 + 编码器胶囊 |
| P1 | 焦点左竖条 | ✅ | `styles.ts:106` `border-left-color` |
| P1 | EQ 迷你曲线 | ✅ | `EqCurve.tsx` 119 行 |
| P1 | 错误条一键修复 | ✅ | `ErrorBar.tsx` 173 行 + `fixForError` 映射 |
| P1 | 真机快照回归测试 | ✅ | `fixtures/` 20 个真实夹具 |
| P2 | 拆分 `main.py` | ✅ | 27 模块 / `main.py` 1855 行 |
| P2 | inhibit 无流自动释放 | ✅ | `INHIBIT_IDLE_RELEASE = 90.0` |
| P2 | **重拍商店截图** | ❌ | 见 §五 |

---

## 二、质量数据

| 指标 | 数值 |
|---|---|
| 12 套测试 | **1727 项断言，0 失败** |
| Python 模块 | 27 个（非测试）/ 40 个（含测试） |
| 后端代码 | 13,038 行 |
| 前端组件 | 12 个 TSX |
| `tsc --noEmit` | 0 错误 |
| Python 语法 | 40 文件全部通过 |
| 真机夹具 | 20 个 |
| i18n key | 247 个，EN/ZH 完全对齐 |
| 发布产物 | 359 KB / 32 文件 |

### 逐套测试明细

```
tests_offline.py       761 项
tests_dbus.py          247 项
tests_perf.py          457 项
tests_power.py          60 项
tests_i18n.py           49 项
tests_frontend.py       44 项
tests_store.py          38 项
tests_boot.py           22 项
tests_keepalive.py      21 项
tests_api.py            16 项
tests_bundle.py          9 项
tests_rpc.py             3 项
─────────────────────────────
合计                  1727 项
```

---

## 三、发布历史（本次会话）

| 版本 | 主题 | Release |
|---|---|---|
| v3.9.4 | 配对错误分类（13 项 `_PAIR_MAP`） | 未单独发布 |
| v3.9.5 | 自动增益会话标识改用设备 MAC | 未单独发布 |
| v3.9.6 | 停掉无限重试的自动增益 + 修谎报的背光状态 | 未单独发布 |
| v3.9.7 | 当系统永远无法接收音频时如实告知 | 未单独发布 |
| v3.9.8 | 不再谎报音频方向 | ✅ |
| v3.9.9 | 音量滑块 + 删掉按键 | ✅ |
| v3.9.10 | 滑块抽成独立组件 | 未单独发布 |
| v3.9.11 | 音量回到按钮，滑块不跟手 | ✅ |
| **v3.9.12** | **补上 i18n 检查的盲区** | ✅ **Latest** |

> 未单独发布的版本仍保留 CHANGELOG 条目（并标注「未单独发布」），
> 因为它们是真实发生过的尝试 —— 记录「为什么试了又退回去」比删掉更有价值。

---

## 四、未达成项 1：音量滑块乐观锁

### 做了什么

| 版本 | 尝试 | 结果 |
|---|---|---|
| v3.9.9 | `SliderField` + `volumeDraft` 乐观锁 + 400ms 防抖 | 真机不跟手 |
| v3.9.10 | 抽成独立组件 `VolumeSlider.tsx`，拖动只重渲染它自己 | 真机仍不跟手 |
| v3.9.10 | `step={1}` + `validValues="range"` + `minimumDpadGranularity={1}` | 无效 |
| v3.9.11 | 回退为相对调节按钮 | ✅ 跟手 |

### 根因

`SliderField` 不是 Decky 实现的：

```js
export const SliderField = Object.values(CommonUIModule)
  .find((mod) => mod?.toString?.()?.includes("SliderField`,"));
```

它是 **Steam 客户端内部的 CommonUI 组件**。手柄输入的采样节奏、值提交时机
在 Steam 自己的代码里，**插件层改不了**。

### 为什么回退是正确的

相对调节按钮**只发指令、不读状态**：

```tsx
<VolBtn onClick={() => act(() => api.stepVolume(-10))} label="−10%" />
```

没有「后端值 → props → 渲染」这条回写链，就没有值回流导致的视觉滞后。

### 这不是「没做」

滑块实现了两次，都进了真机，都被真机否决。回退时把三种失败修法和根因
完整写进了 `Speaker.tsx` 的注释（含 `CommonUIModule` 这个关键线索），
防止后来人重踩。

---

## 五、未达成项 2：重拍商店截图

### 试过的 9 种方法

| # | 方法 | 结果 |
|---|---|---|
| 1 | `gamescopectl screenshot` | 返回 0，不生成文件 |
| 2 | `gamescope_control` 协议 | 只有 `display_sleep`，无截图 opcode |
| 3 | `grim` | 未安装，不支持 gamescope 私有协议 |
| 4 | `wayshot` | 同上 |
| 5 | `import`（ImageMagick） | 抓到黑屏 |
| 6 | `xdotool key F12` | 无效果 |
| 7 | `xdotool key super+r` | 无效果 |
| 8 | CDP `Page.captureScreenshot` | QAM 窗口未打开时只有 **2×2 像素** |
| 9 | CDP 模拟按键开 QAM | QAM 由 gamescope 后端处理，不走 CEF |

### 最有价值的发现

Steam 的 CEF 调试端口 `127.0.0.1:8080` **是可用的**：

```bash
curl -s http://127.0.0.1:8080/json/list
# [page] QuickAccess_uid2   ← QAM 面板
```

用裸 WebSocket 连上后 `Page.enable` 成功，但窗口尺寸是 `{"w": 2, "h": 2}`
—— Steam 的懒加载机制：QAM 未打开时不分配实际尺寸。

### 已交付的替代品

1. **`docs/design-preview/`** —— 4 个分页的 HTML 复刻 + 渲染图
   （按 `src/theme.ts` 真实常量，非真机截图，已明确标注）
2. **`docs/screenshots/RECAPTURE.md`** —— 完整人工操作步骤
   （含环境准备、逐页截图、打码、替换、验证，以及「最小工作量方案」）
3. **`docs/screenshots/README.md`** —— 明确指出 `01-qam-play-*.jpg`
   是 v3.8.0 的（5 个 Tab），必须重拍；其余 7 张可继续用

---

## 六、方法论沉淀

`WORKING.md` 的踩坑清单从 46 条增至 **55 条**。本次会话新增 9 条：

| # | 教训 |
|---|---|
| 47 | 对照实验必须包含一个「一定会有明显效果」的值 |
| 48 | 注释里的文本会让正确代码被判错 |
| 49 | 夹具只截一部分会解析出空结果，而夹具形同虚设 |
| 50 | 多仓库环境下 `gh release create` 不指定 `--repo` 会发到错的仓库 |
| 51 | 推送前必须先看 `git remote -v` |
| 52 | 宿主程序提供的组件，交互手感不在你的控制范围内 |
| 53 | 「只发指令不读状态」的控件天生免疫同步问题 |
| 54 | 静态扫描的「未使用」是提示，不是结论 |
| 55 | 「不能验证」的时候去找能证明等价的证据 |

### 最值得记住的三条

**#52** —— 一个组件如果来自宿主程序而不是你自己的依赖，它的交互手感
就不在你的控制范围内。遇到这种情况，换交互形态比调参数有效。

**#54** —— 静态扫描报「未使用」时，它是提供线索，不是下结论。
直接按它说的删，会把公共接口和 re-export 一起删掉。

**#55** —— 「等价证明」不等于「验证过了」。前者是推理，后者是事实。
把推理写成事实就是谎言。

---

## 七、诚实说明

### 本次会话的真机验证范围

| 项 | 验证状态 |
|---|---|
| P0-1 D-Bus 信号 / codec | ✅ 真机验证 |
| P0-2 4 Tab / 前置息屏 | ✅ 真机验证 |
| P1 各组件 | ✅ 真机验证 |
| P2 拆分 / inhibit 释放 | ✅ 真机验证 |
| v3.9.9 滑块 | ✅ 真机验证（否决） |
| v3.9.10 独立组件 | ✅ 真机验证（否决） |
| **v3.9.11 / v3.9.12** | ⚠️ **未做真机验证** |

### 为什么 v3.9.11 / v3.9.12 没验证

Deck 从 16:02 起离线（ping 不通，热点仍在），持续到本轮结束。

### 为什么仍然发布

**v3.9.11** —— `git diff v3.9.8 HEAD` 证明运行时代码与已验证的 v3.9.8 等价：

```
src/views/Speaker.tsx 差异：仅注释 + 导入换行 + 空行
唯一的 .py 变化：tests_perf.py（测试）
```

**v3.9.12** —— 只改测试文件（`tests_i18n.py` +67 行）和文档，
零运行时影响。

两版的 Release 说明里都写明了「这一版没有做真机验证」。

---

## 八、如果继续做，下一步是什么

### 1. 唤醒 Deck 后验证 v3.9.12

```bash
# 部署
scp decky-bt-speaker.zip deck@<ip>:/tmp/
ssh deck@<ip> "sudo rm -rf ~/homebrew/plugins/decky-bt-speaker && ..."
```

然后实际点几下音量按钮、切 4 个 Tab、试一次息屏。

### 2. 手动截 4 张 QAM 图

按 `STEAM + R1`（Steam 自带截图），位置：
`~/.local/share/Steam/userdata/<id>/760/remote/<appid>/screenshots/`

需要打码：适配器 MAC、设备名、家目录路径、Steam 头像。

### 3. 蓝牙接收（长期阻塞项）

**13 个假设已排除**，当前状态：

- A2DP Sink 的 AVDTP 协商**完全成功**（`SetConfiguration` UUID=0000110b，Codec=AAC）
- 但 transport 建立后 15 秒被释放，期间无 `Acquire()` 调用
- 设备 profile 掩码 `0x18c` 缺 `A2DP_SINK`(0x1) 位
- `bluez5.roles` 不参与 `EnumProfile` 构建

剩余方向需要读 PipeWire 源码或 `strace`，且修法可能超出插件范围。
完整调查记录在 `A2DP_SINK_INVESTIGATION.md`（37 KB）。

---

## 九、交付物清单

### 代码

- 27 个后端模块 / 13,038 行
- 12 个前端 TSX 组件
- `dist/`（构建产物，不提交）

### 测试

- 12 套 / 1727 项断言
- 20 个真机夹具（`fixtures/`）

### 文档

| 文件 | 大小 | 内容 |
|---|---|---|
| `CHANGELOG.md` | 176 KB | v1.0 → v3.9.12 完整变更史 |
| `README.md` | 75.5 KB | 用户文档 + 已知限制 |
| `WORKING.md` | 65.4 KB | 开发日志 + 55 条踩坑 |
| `A2DP_SINK_INVESTIGATION.md` | 37.2 KB | 13 个假设的完整排查记录 |
| `VERIFY_390.md` | 20.9 KB | 真机验证手册与结果 |
| `docs/design-preview/` | 9 文件 | 4 页设计预览（HTML + PNG） |
| `docs/screenshots/` | 9 图 + 2 说明 | 真机截图 + 重拍指南 |

### 发布

- https://github.com/fotlim/decky-bt-speaker/releases/tag/v3.9.12
- 附件：`decky-bt-speaker.zip`（359 KB / 32 文件）
- PR [#1206](https://github.com/SteamDeckHomebrew/decky-plugin-database/pull/1206)：
  `OPEN` / `MERGEABLE` / 等待 `testing_env` 审批

---

## 十、一句话总结

**五维度改进方案的代码工作全部落地，8/10 项完成并真机验证。
2 项受客观限制未达成（滑块跟手性受 Steam 内部组件限制、
截图需人工操作），原因与尝试过程均已完整记录。**
