# Design Preview / 设计预览

> ⚠️ **这里的图片不是真机截图。**
>
> 它们是按 `src/theme.ts` 里的真实样式常量渲染的 **HTML 复刻**，
> 用来展示**当前代码的视觉设计**。
>
> 真机截图在 [`../screenshots/`](../screenshots/)，那是 2026-12-08
> （v3.9.0）在 Steam Deck 上实际截取的。

---

## 四个分页（v3.9.14）

| 分页 | 预览 | 对应源码 |
|---|---|---|
| 播放 | [`qam-play-zh.png`](qam-play-zh.png) | `Speaker.tsx` 的 `QamPlay` |
| 设备 | [`qam-devices-zh.png`](qam-devices-zh.png) | `qam/QamDevices.tsx` |
| 音质 | [`qam-audio-zh.png`](qam-audio-zh.png) | `qam/QamAudio.tsx` |
| 更多 | [`qam-more-zh.png`](qam-more-zh.png) | `qam/QamMore.tsx` |

每个 `.png` 旁边有同名 `.html`，那是渲染用的源文件。改样式后重新渲染：

```bash
chrome --headless --window-size=1280,800 \
       --screenshot=qam-play-zh.png \
       file:///absolute/path/to/qam-play-zh.html
```

---

## 为什么有两种图

| | `docs/screenshots/` | `docs/design-preview/` |
|---|---|---|
| 来源 | 真机截屏 | HTML 渲染 |
| 时间 | 2026-12-08（v3.9.0） | 2026-12-11（v3.9.14） |
| 可信度 | **真实运行效果** | **设计意图** |
| 用途 | 商店列表、README | 设计参考、布局对比 |
| 局限 | 版本略旧 | 不是真实渲染 |

**两者不能互相替代。** 商店列表应该用真机截图，因为它展示用户实际会看到什么。

---

## 为什么真机截图没更新

已经试过 9 种方法，全部失败：

| # | 方法 | 结果 |
|---|---|---|
| 1 | `gamescopectl screenshot` | 返回 0，不生成文件 |
| 2 | `gamescope_control` 协议 | 只有 `display_sleep`，无截图 opcode |
| 3 | `grim` | 未安装，不支持 gamescope 私有协议 |
| 4 | `wayshot` | 同上 |
| 5 | `import`（ImageMagick） | 抓到黑屏（面板已关时） |
| 6 | `xdotool key F12` | 无效果 |
| 7 | `xdotool key super+r` | 无效果 |
| 8 | CDP `Page.captureScreenshot` | **QAM 窗口未打开时只有 2×2 像素** |
| 9 | CDP 模拟按键开 QAM | QAM 由 gamescope 后端处理，不走 CEF |

### 第 8 项的技术细节

Steam 的 CEF 调试端口 `127.0.0.1:8080` 是**可用的**：

```bash
curl -s http://127.0.0.1:8080/json/list
```

能列出 5 个 target，其中 `QuickAccess_uid2` 就是 QAM 面板。用裸 WebSocket
连上后 `Page.enable` 成功，但查窗口尺寸得到：

```json
{"w": 2, "h": 2, "dpr": 1.5, "title": "QuickAccess_uid2"}
```

**2×2 像素** —— Steam 的懒加载机制：QAM 未打开时不分配实际尺寸。

而 QAM 的打开动作由 **gamescope 后端**处理（`...` 按键），不经过 CEF，
所以 CDP 的 `Input.dispatchKeyEvent` 无法触发它。

---

## 现有真机截图与当前代码的差异

9 张 JPG 截于 v3.9.0。之后的 UI 变化：

| 版本 | 变化 | 影响哪张 |
|---|---|---|
| v3.9.7 | 设备页新增红色警示「当前系统无法接收蓝牙音频」 | 设备页 |
| v3.9.8 | 曲目卡在方向推不出时不再显示「接收」 | 播放页 |
| v3.9.11 | 音量回到按钮（v3.9.9/v3.9.10 试过滑块，不跟手已回退） | 播放页 |
| v3.9.13 | 诊断报告多一行 `Plugin: vX.Y.Z` | 更多 → 诊断 |
| v3.9.14 | `status()` 并行化，纯后端 | 无 |

**布局、配色、字号、分页结构没有变化。**

> ⚠️ 但 `01-qam-play-*.jpg` 那两张更旧 —— 它们是 **v3.8.0** 的，
> 当时有 **5 个 Tab**（播放 / 设备 / 音质 / 电源 / 更多）。
> 当前是 4 个 Tab（电源页已在 v3.9.0 删除，内容并入「更多」）。
>
> **这两张确实需要重拍**，其余 7 张可以继续用。

---

## 如何真正重拍

见 [`../screenshots/RECAPTURE.md`](../screenshots/RECAPTURE.md)。

---

## 这个目录怎么来的

2026-12-10，在尝试 9 种自动截图方法全部失败后，用
`src/theme.ts` 的常量手写 HTML 复刻，Chrome headless 渲染成 PNG。

**它的价值**：

1. 证明当前代码的视觉设计是自洽的（4 个 Tab、间距、色阶）
2. 给「重拍」提供构图参考
3. HTML 源码本身可以当作设计规范文档

**它的局限**：

1. 不是真实渲染 —— Steam 的实际字体、抗锯齿、面板透明度都不同
2. 不含真实数据（曲目名、编码器、设备名都是示例）
3. **不能用于商店列表**

> 一张诚实的「设计预览」比一张伪装的「真机截图」有用。
> 前者告诉你看的是什么，后者会让你在评审时被问住。
