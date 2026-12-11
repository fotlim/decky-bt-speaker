# Screenshots / 截图

All captured on a real Steam Deck (1280×800, SteamOS 3.9.5, Game Mode).
Privacy details (adapter MAC, paired device names, home path, Steam avatar)
are pixelated.

全部在真机 Steam Deck 上截取（1280×800，SteamOS 3.9.5，游戏模式）。
隐私信息（适配器 MAC、已配对设备名、家目录路径、Steam 头像）已打码。

---

## QAM panel — four tabs / QAM 面板 —— 4 个分页

The panel is split by **intent**, not by control size: you look for things
by what you want to do, not by what widget it is. Screen-off and mute-
disconnect are low-frequency actions, so they live inside **More** instead
of taking a tab of their own.

面板按**使用意图**划分，而不是按控件形态。息屏和静音断开是低频操作，
收在「更多」里，不单独占一个分页。

> 📸 **需要重拍？见 [RECAPTURE.md](RECAPTURE.md)（含完整操作步骤）**
>
> ⚠️ **截图与当前代码的差异（截至 v3.9.14）**
>
> 下面的 JPG 截于 2026-12-08（v3.9.0）。之后的变化：
>
> - **v3.9.7**：设备页多了一种红色警示（「当前系统无法接收蓝牙音频」），
>   用于 profile 列表里根本没有 `a2dp-sink` 的情况。之前这种情况会显示
>   蓝色的「正在协商」（但它永远不会好）。
> - **v3.9.8**：曲目卡不再显示「接收」当方向推不出时（之前写死报 `receive`）。
> - **v3.9.11**：音量控件试过两版滑块（v3.9.9 / v3.9.10），真机都不跟手，
>   已回退为 `−10% / −5% / 静音 / +5% / +10%` 按钮。**外观与 v3.9.0 截图一致**，
>   但如果你手上的截图是 v3.9.9 或 v3.9.10 截的，那里是滑块。
> - **v3.9.13**：诊断报告多一行 `Plugin: vX.Y.Z`（在「更多 → 诊断」里）。
> - **v3.9.14**：`status()` 并行化，纯后端，界面无变化。
>
> 截图本身仍然准确反映了布局、配色、字号与分页结构 ——
> 这些在 v3.9.0 之后没有变化。
>
> ⚠️ **`01-qam-play-*.jpg` 那两张更旧，是 v3.8.0 的**，当时有 **5 个分页**
> （播放 / 设备 / 音质 / 电源 / 更多）。v3.9.0 删掉「电源」页后才是 4 个。
> **这两张必须重拍**，其余 7 张可以继续用。

### Play / 播放

| English | 简体中文 |
|---|---|
| ![](01-qam-play-en.jpg) | ![](01-qam-play-zh.jpg) |

Track card with progress, volume steps, absolute gain.

> ⚠️ These shots predate v3.8.1. They show `Now playing: filter-…` with
> no phone connected — that was a **real bug**, now fixed: the plugin's own
> equalizer node (`filter-chain-capture`) was being mistaken for an external
> source. See CHANGELOG 3.8.1.

曲目卡片与进度、音量档位、绝对增益。

> ⚠️ 这两张是 v3.8.1 之前的截图。当时没连手机却显示「正在播放：filter-…」
> —— 那是个**真 bug**，已修：插件自己的均衡器节点（`filter-chain-capture`）
> 被误判成了外部音源。详见 CHANGELOG 3.8.1。

### Devices / 设备

| English | 简体中文 |
|---|---|
| ![](02-qam-devices-en.jpg) | ![](02-qam-devices-zh.jpg) |

Discoverable switch, rename, paired devices (tap `⋯` to expand trust /
repair / re-pair / remove), then scanning.

> The device icons in these shots are all laptops — also a **real bug**,
> fixed in v3.8.1: only `Icon` values containing `phone` were recognised,
> so earbuds and speakers fell back to the computer icon.

可发现开关、改名、已配对设备（点 `⋯` 展开信任 / 修复 / 重新配对 / 移除），
再往下是扫描。

> 这两张里设备图标全是笔记本 —— 同样是**真 bug**，v3.8.1 已修：
> 原来只认 `Icon` 里含 `phone` 的，耳机和音箱都回退成电脑图标。

### Audio / 音质

| English | 简体中文 |
|---|---|
| ![](03-qam-audio-en.jpg) | ![](03-qam-audio-zh.jpg) |

Codec preset, latency profile, equalizer presets, AutoEQ import (collapsed).

> In these shots every option shows its description, which pushed the
> latency section off-screen. v3.8.1 made descriptions appear only on the
> selected option, so all options fit at a glance.

编码器预设、延迟档位、均衡器预设、AutoEQ 导入（折叠）。

> 这两张里每个选项都带描述，把延迟档位挤到了屏幕外。
> v3.8.1 改成只有选中项显示描述，所有选项一眼可见。

### More / 更多

| English | 简体中文 |
|---|---|
| ![](04-qam-more-en.jpg) | ![](04-qam-more-zh.jpg) |

Screen off lives on the **Play** tab's quick bar (it is a per-session action);
the silence auto-disconnect slider and the behavior switches stay here;
diagnostics are collapsible groups.

> ⚠️ These shots show 息屏 inside this tab — that was the v3.9.0 layout.
> Screen-off has since moved to the Play tab, because using the Deck as a
> speaker almost always means turning the screen off first.
>
> v3.8.1 added a one-line summary under each collapsed group, so you can
> tell what is inside without opening it.

行为开关常显；音频优化、高级、诊断是可折叠分组。

> ⚠️ 这两张里的「息屏」还在这页 —— 那是 v3.9.0 的布局。
> 现在息屏已移到**播放页**的快捷栏，因为当音箱用时几乎每次都要先关屏。
>
> v3.8.1 给每个折叠组加了一行内容摘要，不展开也能知道里面有什么。

---

## Capturing your own / 自己截图

Game Mode: hold **STEAM** + **R1**, or press the `···` button and use the
screenshot entry. Files land in `/home/deck/Pictures/`.

游戏模式：按住 **STEAM** + **R1**，或按 `···` 键选择截图。
文件保存在 `/home/deck/Pictures/`。
