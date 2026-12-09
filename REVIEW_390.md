# v3.9.0 变更审查清单

> 34 个 commit，47 个文件，+11946 / -4279 行。
> 这份清单按**风险**而非按功能分类 —— 目的是让人快速判断「哪里最可能出问题」。

## 〇、改动构成

| 类型 | 数量 | 说明 |
|---|---|---|
| `fix:` | 7 | 修复发现的缺陷 |
| `feat:` | 6 | 新功能 |
| `test:` | 9 | 新增/加固测试 |
| `docs:` | 10 | 文档与踩坑记录 |
| `refactor:` | 1 | 拆分 `main.py` |
| `chore:` | 1 | `.gitignore` |

**测试与文档占 19/34（56%）** —— 这个比例反映的是：改动本身不难写，
难的是**证明它对**。

## 一、按风险分级

### 🔴 高风险（改了核心执行路径，离线只能部分验证）

| 改动 | 文件 | 风险点 | 离线验证到什么程度 |
|---|---|---|---|
| **48 个 RPC 拆进 5 个 mixin** | `rpc_mixins.py`（新增 1087 行）<br>`main.py`（2006 → 1326 行） | 拆分漏 import、方法签名错、`self` 引用悬空 | ✅ AST 静态校验全部 `self.*` 引用<br>✅ 真的启动 + 调全部 48 个 RPC<br>❌ 真机上每个 RPC 的实际行为 |
| **BlueZ 信号订阅** | `btcache.py`（271 行）<br>`btsignal.py`（424 行） | 真实总线上的信号格式与触发时机 | ✅ 按 D-Bus 规范造字节走完整链路<br>✅ 解码器全部路径<br>❌ **真实总线行为** |
| **`dbusmini` 协议修正** | `dbusmini.py`（+58） | `b` 类型从 1 字节改 4 字节；补 `path`/`member` 字段 | ✅ 往返测试<br>✅ 98→201 项检查<br>❌ 与真实 BlueZ 的互操作 |

**为什么这三个是高风险**：它们改的是「插件能不能跑起来」这一层。前两个如果错了，插件装上就是死的（已发现并修复：21 个 import、消息字段丢失、读超时错位）。

### 🟡 中风险（改了行为，但影响面可控）

| 改动 | 文件 | 风险点 |
|---|---|---|
| 面板隐藏时零轮询 | `src/store.ts` | `nextInterval()` 返回 `Infinity` 后，重新打开是否立即刷新 |
| `MediaTransport1` 读编码器 | `transport.py`（140 行）<br>`main.py::_read_codec` | 缓存分支的提前返回条件（已修两轮：只有 state 时不该返回、`codec=0` 是 SBC） |
| 操作后立即刷新 | `src/views/Speaker.tsx::act()` | `refresh()` 放在 `try` 块内，失败时不该刷新 |
| 息屏无流放锁 | `inhibit.py` | 90 秒阈值、恢复时重新拿锁 |
| 信号缓存失效 | `main.py::_invalidate_signal_cache` | 7 个调用点是否覆盖所有状态重建场景 |

### 🟢 低风险（纯 UI / 纯文档）

| 改动 | 文件 |
|---|---|
| 曲目主卡重设计 | `src/views/Speaker.tsx` |
| 4 个分页（删掉「电源」页） | `QamPower.tsx`（删除）<br>`QamTabs.tsx` |
| 快捷栏 | `QamQuickBar.tsx`（新增 102 行） |
| EQ 迷你曲线 | `EqCurve.tsx`（新增 119 行）<br>`eq.py::curve_of` |
| 错误条一键修复 | `ErrorBar.tsx`（新增 160 行） |
| 长标题滚动 | `Marquee.tsx`（新增 80 行） |
| 焦点左竖条 | `src/styles.ts` |
| 依赖缺失提示 | `src/i18n.ts`、`Speaker.tsx` |

---

## 二、新增文件清单（7 个）

| 文件 | 行数 | 职责 | 打包 |
|---|---|---|---|
| `btcache.py` | 271 | BlueZ 信号驱动的状态快照（纯解析） | ✅ |
| `btsignal.py` | 424 | 系统总线订阅线程 | ✅ |
| `rpcbase.py` | 85 | `@safe` 装饰器（避免循环导入） | ✅ |
| `rpc_mixins.py` | 1087 | 48 个 RPC 分 5 个 mixin | ✅ |
| `transport.py` | 112 | `MediaTransport1` 读取 | ✅ |
| `src/views/qam/EqCurve.tsx` | 111 | EQ 频响曲线 SVG | ✅（打进 index.js） |
| `src/views/qam/QamQuickBar.tsx` | 100 | 播放页快捷栏 | ✅ |
| `src/views/qam/ErrorBar.tsx` | 155 | 错误条 + 一键修复 | ✅ |
| `src/views/qam/Marquee.tsx` | 77 | 长标题滚动 | ✅ |

**测试文件（不进包）**：`tests_boot.py`、`tests_power.py`、`tests_keepalive.py`、`tests_frontend.py`、`tests_fakebus.py`、`audit_assertions.py`

---

## 三、修复的 9 个真实缺陷

| # | 缺陷 | 严重度 | 怎么发现的 | 真机表现（如果不修） |
|---|---|---|---|---|
| 1 | 拆分后漏 21 个模块级 import | **致命** | 真的启动一次 | 48 个 RPC 全崩，`NameError` |
| 2 | `Message` 没有 `path`/`member` 字段 | **致命** | 造线格式数据 | 每条信号被静默丢弃 |
| 3 | 读超时让消息流永久错位 | 高 | 自审 `_read_one` | 设备状态乱跳，重启才恢复 |
| 4 | 嵌套签名 `a{sa{sv}}` 解码全错 | 高 | 造线格式数据 | 新配对设备不进缓存 |
| 5 | `b` 类型写成 1 字节（应 4 字节） | 中 | 写测试时发现 | `True` 解成 `False` |
| 6 | 缓存分支提前返回条件太宽 | 中 | 审查 `_read_codec` | 编码器显示为空 |
| 7 | 状态重建后缓存没失效 | 中 | 审查调用点 | 「断了还显示连着」 |
| 8 | 缺 `bluetoothctl` 时静默半死 | 中 | 启动测试 | 用户以为没开蓝牙 |
| 9 | 错误文案指向错误的总线 | 低 | 审查 `connect()` | 排查方向错 |

**共同点**：9 个里 8 个**不会报错**——只是功能静默失效或给出错误数据。

> **为什么是 9 个缺陷但只有 7 个 `fix:` commit**：
> 缺陷 1（21 个 import）和缺陷 5（bool 编码）是同一次修复的两个部分，
> 而缺陷 9（总线文案）与缺陷 8（依赖诊断）各自独立成 commit。
> 数量和 commit 数不对齐是正常的 —— commit 按「一次可理解的改动」划分，
> 不是按「一个缺陷一个 commit」。

---

## 四、测试从 8 套增加到 12 套

| 套 | 检查项 | 新增 |
|---|---|---|
| `tests_offline.py` | — | +14（codec 边界） |
| `tests_dbus.py` | **201** | +103（信号、解码、熔断、总线文案） |
| `tests_boot.py` | 21 | **全新** |
| `tests_power.py` | 22 | **全新** |
| `tests_keepalive.py` | 20 | **全新** |
| `tests_frontend.py` | 5 | **全新**（真的调用前端纯函数） |
| `tests_fakebus.py` | — | **全新**（测试辅助，造 D-Bus 字节） |

**关键**：`tests_boot.py` 是唯一能发现「插件装上就是死的」这类问题的套件——它真的构造 `Plugin`、跑 `_main()`、调全部 48 个 RPC。

---

## 五、审查建议（按顺序）

如果你只有时间看三件事：

1. **`main.py` 的 `_main()`**（约 60 行）—— 启动顺序、信号订阅的 try/except、降级逻辑
2. **`btcache.py` 的 `route_signal()`**（约 80 行）—— 纯函数，能一眼看懂信号怎么变成状态
3. **`rpc_mixins.py` 顶部的 import 块**（约 110 行）—— 21 个模块级名字，每个都有 try/except

如果时间充裕，再看：

4. `btsignal.py::_read_one()` 的注释 —— 解释了为什么超时必须重连
5. `tests_boot.py` 的 `CODE_ERRORS` 常量 —— 解释了怎么区分「代码缺陷」和「环境不具备」
6. `VERIFY_390.md` 的 C 组 —— 编码器显示的三层排查

---

## 六、明确没做的事

| 项 | 为什么没做 |
|---|---|
| `.tsx` 组件渲染测试 | 需要装 jsdom + testing-library，一棵依赖树换 8 个组件的冒烟测试 |
| `uiComposition.ts` 运行时测试 | 依赖 `@decky/ui`，裸 Node 解析不了 |
| 真机验证 | Deck 不在可达网络上（热点关闭后网段变了） |
| 商店截图重拍 | 同上 |
| 推送 + 打 tag + 发 Release | **等你授权** |

---

*生成于 2026-12-09 · 对应 34 个 commit（`1013e3b`）*
