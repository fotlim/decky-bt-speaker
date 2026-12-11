# 截图重拍指南

> 这份文档是为了让「重拍商店截图」这件事**可以被任何人完成**，
> 而不是卡在「自动化做不了」这个结论上。

---

## 为什么需要重拍

现有 8 张 JPG 截于 **2026-12-08（v3.9.0）**。之后的版本改了这几处 UI：

| 版本 | 变化 | 是否影响现有截图 |
|---|---|---|
| v3.9.7 | 设备页新增红色警示「当前系统无法接收蓝牙音频」 | 是（设备页多一种状态） |
| v3.9.8 | 曲目卡在方向推不出时不再显示「接收」 | 是（播放页文字变了） |
| v3.9.11 | 音量滑块回退为按钮（v3.9.9/v3.9.10 试过滑块，不跟手） | **否** —— 外观与 v3.9.0 一致 |
| v3.9.13 | 诊断报告多一行 `Plugin: vX.Y.Z` | 是（更多 → 诊断 展开后） |
| v3.9.14 | `status()` 并行化 | 否（纯后端） |

**布局、配色、字号、分页结构没有变化** —— 所以现有截图仍然能正确表达
设计意图，只是少数文字状态过时。

> ⚠️ **但 `01-qam-play-*.jpg` 那两张是 v3.8.0 的，不是 v3.9.0 的。**
> 它们有 **5 个分页**（播放 / 设备 / 音质 / 电源 / 更多），而 v3.9.0 起是 4 个。
> **这两张必须重拍。**

---

## 为什么不能用脚本自动截

已经试过 5 种方法，全部失败：

| # | 方法 | 结果 |
|---|---|---|
| 1 | `gamescopectl screenshot` | 返回 0，**不生成文件**（非游戏模式） |
| 2 | `gamescope_control` 协议 | 只有 `display_sleep`，**无截图 opcode** |
| 3 | `grim` | 未安装，不支持 gamescope 私有协议 |
| 4 | `wayshot` | 同上 |
| 5 | `import`（ImageMagick）| 抓到黑屏（面板已关时） |
| 6 | `xdotool key F12` | 无效果（游戏模式下也不行） |
| 7 | `xdotool key super+r` | 无效果 |
| 8 | CDP `Page.captureScreenshot` | **QAM 窗口未打开时只有 2×2 像素** |
| 9 | CDP 模拟按键开 QAM | QAM 由 gamescope 后端处理，不走 CEF |

### 第 8 项的技术细节（重要）

Steam 的 CEF 调试端口 `127.0.0.1:8080` **是可用的**：

```bash
curl -s http://127.0.0.1:8080/json/list
```

能列出 5 个 target，其中 `QuickAccess_uid2` 就是 QAM 面板。

用裸 WebSocket 连上后，`Page.enable` 成功，但查窗口尺寸：

```json
{"w": 2, "h": 2, "dpr": 1.5, "title": "QuickAccess_uid2"}
```

**2×2 像素** —— Steam 的懒加载机制：QAM 未打开时不分配
实际尺寸。所以 `Page.captureScreenshot` 只能截到空图。

而 QAM 的打开动作由 **gamescope 后端**处理（`...` 按键事件），
不经过 CEF，所以 CDP 的 `Input.dispatchKeyEvent` 无法触发它。

`gamescopectl` 二进制里确实有 `take_screenshot` 和
`Screenshot taken to: %s`，但它在**非游戏模式**下不工作。

> ⚠️ 结论：截图必须**人工在游戏模式下**完成。

---

## 操作步骤

### 1. 准备环境

```bash
# 在 Deck 上
# 确保插件已安装并运行
systemctl status plugin_loader

# 进入游戏模式（如果不在）
# 桌面模式 → 双击「返回游戏模式」
```

### 2. 准备状态

截图要展示**有代表性**的状态。建议：

**A. 设备已连接（播放页/设备页需要）**

```bash
bluetoothctl connect <你的手机或电脑 MAC>
sleep 15
```

**B. 屏幕亮度调到合适值**（太暗截图看不清）

```bash
# 当前值
cat /sys/class/backlight/amdgpu_bl0/brightness
# 调到 11069（约 17%）
echo 11069 | sudo tee /sys/class/backlight/amdgpu_bl0/brightness
```

### 3. 打开 QAM 面板

1. 按 `...`（三点键）打开快速访问菜单
2. 找到「蓝牙音箱」图标并点击
3. 面板展开

### 4. 逐页截图

需要 4 个分页 × 2 种语言 = 8 张（或按需减少）：

| 文件名 | 分页 | 语言 |
|---|---|---|
| `01-qam-play-en.jpg` | 播放 | English |
| `01-qam-play-zh.jpg` | 播放 | 简体中文 |
| `02-qam-devices-en.jpg` | 设备 | English |
| `02-qam-devices-zh.jpg` | 设备 | 简体中文 |
| `03-qam-audio-en.jpg` | 音频 | English |
| `03-qam-audio-zh.jpg` | 音频 | 简体中文 |
| `04-qam-more-en.jpg` | 更多 | English |
| `04-qam-more-zh.jpg` | 更多 | 简体中文 |

**切换语言**：Steam 设置 → 界面 → 语言（需要重启 Steam）

**截图快捷键**：`STEAM + R1`（Steam 自带截图）

截图保存位置：

```
~/.local/share/Steam/userdata/<id>/760/remote/<appid>/screenshots/
```

或者用手机拍屏幕（更简单，但质量略低）。

### 5. 打码隐私信息

必须处理的：

- 适配器 MAC 地址（如 `14:F6:D8:33:D4:42`）
- 已配对设备名（如 `LIBERTYLIN`）
- 家目录路径（如 `/home/deck/...`）
- Steam 头像

工具：任何图片编辑器（GIMP、Photoshop、甚至手机自带的马赛克功能）。

**打码方式**：用纯色块覆盖，不要用模糊（模糊可能被还原）。

### 6. 替换文件

```bash
cp 01-qam-play-en.jpg ~/path/to/decky-bt-speaker/docs/screenshots/
# ... 其他 7 张
```

### 7. 更新文档

编辑 `docs/screenshots/README.md`，把顶部那段「截图与当前代码的差异」
删掉（因为已经重拍了）：

```markdown
> ⚠️ **截图与当前代码的差异（截至 v3.9.14）**
>
> 下面的 JPG 截于 2026-12-08（v3.9.0）。之后的变化：
> ...
```

改成：

```markdown
所有截图截于 2026-12-XX（v3.9.14），与当前代码一致。
```

### 8. 验证

```bash
cd decky-bt-speaker
python tests_store.py    # 检查截图文件存在
python tests_bundle.py
```

---

## 如果只想做最小工作量

**优先重拍 `01-qam-play-*.jpg` 那两张** —— 它们是 v3.8.0 的，有 **5 个分页**，
和现在的 4 个分页对不上，是唯一「结构就错了」的两张。

其次是覆盖 v3.9.7 的红色警示：

1. `01-qam-play-zh.jpg` —— 4 个分页（当前结构），不是 5 个
2. `02-qam-devices-zh.jpg` —— 展示新的红色警示样式

其余 6 张保持不动，因为布局没变。

---

## 一个注意点

如果你**这台 Deck 上蓝牙接收不工作**（见 README 的已知限制），
设备页会显示红色警示「当前系统无法接收蓝牙音频」。

**这本身是一个真实的 UI 状态，值得截图** —— 它展示了插件在
「系统不支持」时的诚实反馈，比一张「一切正常」的截图更有信息量。

如果你想让截图看起来「功能可用」，需要一台蓝牙接收正常的 Deck。
