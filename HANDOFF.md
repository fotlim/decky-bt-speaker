# decky-bt-speaker · 交接文档（HANDOFF）

> 写于 2026-12-26 ｜ 读者：**重置电脑后接手的 Agent** ＋ **想回看开发记录的你**
> 一句话：源码全在 GitHub，当前 **v3.9.14**，商店 PR #1206 只差审批。

---

## 0. 30 秒速览

| 项 | 值 |
|---|---|
| 源码仓库 | https://github.com/fotlim/decky-bt-speaker （**public**） |
| main 分支 HEAD | `094c126`（v3.9.14 + 文档） |
| 当前版本 | **v3.9.14**（2026-12-10 发布，Latest） |
| 规模 | 183 个 commit · 30 个 Release · 84 个 CHANGELOG 版本条目 |
| 代码 | 27 个后端 .py / 13,094 行 · 24 个 src 文件 / 5,646 行 · 20 个夹具 |
| 测试 | 12 套 · **1727 项断言 · 0 失败** |
| 商店 PR | [#1206](https://github.com/SteamDeckHomebrew/decky-plugin-database/pull/1206) — `OPEN` / `MERGEABLE` / `BLOCKED` |
| 卡在哪 | `Build plugin (decky-bt-speaker, true)` 等 `testing_env` 审批（团队内部操作，**别催**） |

**新 Agent 的第一件事**：照 §1 的 5 分钟清单做。

---

## 1. 新 Agent 5 分钟上手

```powershell
# ① 克隆（约 10 MB）
cd $HOME\Documents
git clone https://github.com/fotlim/decky-bt-speaker.git
cd decky-bt-speaker

# ② 看文档（按这个顺序）
#   README.md        → 用户文档（功能 / 安装 / 已知限制）
#   CHANGELOG.md     → 最前面 3 个版本 = 最近发生了什么
#   WORKING.md       → §8「踩过的坑」57 条（很贵，必读）
#   FINAL_REPORT.md  → 五维度改进方案的最终交付报告

# ③ 跑测试（全离线，不需要 Deck）
$env:PYTHONIOENCODING='utf-8'      # ← Windows 必须先设，否则中文输出 GBK 崩
python tests_offline.py            # 761 项
python tests_perf.py               # 457 项
python tests_dbus.py               # 247 项
python tests_power.py              # 60 项
python tests_i18n.py               # 49 项
python tests_frontend.py           # 44 项
python tests_store.py              # 38 项
python tests_boot.py               # 22 项
python tests_keepalive.py          # 21 项
python tests_api.py                # 16 项
python tests_bundle.py             # 9 项
python tests_rpc.py                # 3 项

# ④ 查 PR 状态
gh pr view 1206 --repo SteamDeckHomebrew/decky-plugin-database `
    --json state,mergeable,mergeStateStatus,headRefOid
```

### 文档地图（都在仓库里）

| 文件 | 大小 | 什么时候看 |
|---|---|---|
| `README.md` | 77 KB | 用户文档：功能、用法、已知限制、Development |
| `CHANGELOG.md` | 188 KB | **研发记录主库**：84 个版本，每条都有「现象 / 根因 / 修法」 |
| `WORKING.md` | 69 KB | 工作日志 + 踩坑清单（编号到 57）+ 架构设计 |
| `FINAL_REPORT.md` | 11 KB | 五维度改进方案最终报告（10 项：8 完成 · 2 未达成） |
| `VERIFY_390.md` | 21 KB | 真机验证手册 + 结果 |
| `A2DP_SINK_INVESTIGATION.md` | 38 KB | A2DP Sink 不工作的 13 个假设全记录 |
| `REVIEW_390.md` | 7.5 KB | 商店审核回复草稿 |
| `docs/screenshots/README.md` | — | 9 张真机截图 + 与当前代码的差异 |
| `docs/screenshots/RECAPTURE.md` | — | 截图重拍步骤（9 种自动方法都失败过） |
| `docs/design-preview/` | — | 4 页 HTML 设计预览（**非真机截图**，已标注） |
| `docs/功能拓展与竞品调研.md` · `docs/商店提交指南.md` | — | 前期调研 / 商店提交流程 |
| `fixtures/` | 21 文件（20 夹具 + README） | 真机采集的文本夹具（测试用） |

---

## 2. 从源码重新本地编译（重置电脑后照这个做）

> 本节是「**用源码重新本地编译**」的完整步骤，验证过（2026-12-10 ~ 12-14 实际照此跑过）。

### 2.1 装工具

| 工具 | 说明 |
|---|---|
| Git for Windows | 克隆仓库 |
| **Node.js 20+** | 本次实际用 **v24.22.3**；pnpm **11.28.5** |
| pnpm | `npm i -g pnpm`（或 `corepack enable`） |
| Python 3.11+ | 本次用 3.11.9；后端**只用标准库**，不需要 pip 安装 |
| gh CLI（可选） | 查 PR / Release；需 `gh auth login`（原来登录的是 fotlim） |
| Chrome（可选） | 重新渲染 `docs/design-preview/*.png` 用 headless |

### 2.2 克隆

```powershell
git clone https://github.com/fotlim/decky-bt-speaker.git
cd decky-bt-speaker
```

### 2.3 装依赖 + 构建（前端）

```powershell
pnpm install            # 读 pnpm-lock.yaml（node_modules/ 不在仓库里）
pnpm run typecheck      # tsc --noEmit → 期望 0 错误
pnpm run build          # rollup -c → 生成 dist/index.js（约 183 KB）
```

> **`dist/` 和 `node_modules/` 都在 .gitignore 里，仓库里没有 —— 必须自己 build。**
> 这是故意的：商店 CI 会自己 `decky plugin build -b`（从 src/ 重建），
> 提交压缩后的 dist 反而会被审核当成「混淆代码」。
> 改完版本号**一定要重新 build**（出过「改了版本号忘重建」的翻车）。

### 2.4 打包成可安装 zip

```powershell
python pack.py
# 输出在上一级目录：..\decky-bt-speaker.zip   （359~362 KB / 32 个文件）
```

`pack.py` 自带多项自检：package.json 在 zip 里且 `type: module`、插件版本与
package.json 一致、必需文件齐全…… 自检不过会直接报错退出。

### 2.5 跑测试（12 套，全离线）

```powershell
$env:PYTHONIOENCODING='utf-8'
$suites = @('tests_offline.py','tests_api.py','tests_rpc.py','tests_perf.py',
            'tests_bundle.py','tests_store.py','tests_i18n.py','tests_dbus.py',
            'tests_boot.py','tests_power.py','tests_keepalive.py','tests_frontend.py')
foreach ($s in $suites) { python $s }
```

**期望：12 套全绿、共 1727 项断言 0 失败。** 各套数量见 §1。
另有 `tests_fakebus.py`（D-Bus 线格式构造器，被 tests_dbus 引用，不是独立执行套）。

### 2.6 装到 Deck（真要上机时）

```bash
# 1) 传 zip 上去（Deck IP 上次是 192.168.137.238，见 §7）
scp decky-bt-speaker.zip deck@<DECK_IP>:/tmp/

# 2) 插件目录是 root 所有，需要 sudo
sudo rm -rf /home/deck/homebrew/plugins/decky-bt-speaker
sudo mkdir -p /home/deck/homebrew/plugins/decky-bt-speaker
sudo unzip -q /tmp/decky-bt-speaker.zip -d /home/deck/homebrew/plugins/
sudo chmod -R a+rX /home/deck/homebrew/plugins/decky-bt-speaker
sudo systemctl restart plugin_loader

# 3) 看状态
systemctl is-active plugin_loader          # → active
```

> ⚠️ Deck 的 sudo 密码**不要写进任何文件** —— 用户在场时问。
> SSH 用 `deck@<ip>` + `~/.ssh/id_ed25519`（**重置后要重新配 key**）。

日志：`/home/deck/homebrew/logs/decky-bt-speaker/bt-speaker.log`

### 2.7 常见坑（编译相关）

- **Windows 控制台 GBK**：先 `$env:PYTHONIOENCODING='utf-8'`，否则打中文会 `UnicodeEncodeError`。
- **CRLF**：`main.py`/`screen.py`/`rpc_mixins.py`/`src/views/Speaker.tsx`/`package.json` 等是 CRLF；
  用 Python 改文件要 `newline=""`，否则整个文件换行会重写。
- **`pnpm exec tsc --noEmit`** 等价 `pnpm run typecheck`。
- **`pack.py` 写 `..\decky-bt-speaker.zip`**（上一级目录），不是当前目录。

---

## 3. 仓库结构（v3.9.14 真实）

```
decky-bt-speaker/
├── main.py               Plugin 类 / 生命周期（约 1855 行）
├── rpc_mixins.py         48 个公开 RPC（5 个 mixin）
├── rpcbase.py            RPC 基础设施
├── bt.py                 BlueZ + PipeWire 封装（64 KB，最大模块）
├── btcache.py            D-Bus 信号驱动的 StateCache
├── btsignal.py           裸 D-Bus 信号监听（自管理读缓冲）
├── dbusmini.py           极简 D-Bus 线协议编解码
├── bterr.py              错误文案分类（_REASON_MAP / _PAIR_MAP）
├── btutil.py             run_cmd / which / 短缓存
├── a2dp.py               A2DP Sink 判定 / profile / 节点状态
├── screen.py             息屏 / 唤醒（gamescope display_sleep + backlight）
├── gamescope.py          gamescope_control 私有协议
├── dimsession.py         inhibit 无流自动释放（INHIBIT_IDLE_RELEASE=90s）
├── inhibit.py            Steam inhibitor / logind
├── power.py              休眠/唤醒 watcher
├── nodes.py eq.py output.py quality.py focus.py silence.py
├── metadata.py transport.py wifi.py
├── pack.py               打包 zip + 自检
├── audit_assertions.py   断言审计
├── tests_*.py            12 套测试 + tests_fakebus.py
├── fixtures/             21 个真机夹具
├── src/                  前端 24 个文件 / 5,646 行
│   ├── index.tsx backend.ts store.ts i18n.ts types.ts theme.ts styles.ts
│   ├── components.tsx uiComposition.ts version.ts progress.ts dimState.ts
│   └── views/Speaker.tsx  views/DimOverlay.tsx
│       views/qam/{QamTabs,QamQuickBar,QamDevices,QamAudio,QamDiag,QamMore,
│                  EqCurve,ErrorBar,Marquee,parts}.tsx
└── docs/                 22 个文件（design-preview / screenshots / 调研 / 提交指南）
```

> ⚠️ README 的 `## Development` 目录树是 v3.9.0 之前的旧版（还提到 QamConnect /
> QamPower / 全屏页）—— **以本节为准**（全屏页在 v3.8.0 删除，电源页 v3.9.0 并入「更多」）。

### 关键架构（一句话版）

- **D-Bus 信号优先**：`btsignal.py` 监听 BlueZ 的 `PropertiesChanged` → 写入 `btcache.StateCache` → `status()` 读缓存（60ms 内）。冷启动用 CLI 兜底。
- **前端 4 个 Tab**：`播放 / 设备 / 音质 / 更多`。息屏 + 音箱开关在播放页的 `QamQuickBar`。
- **后端只用标准库**（Decky 是 PyInstaller frozen 环境，装不了第三方包）。
- **子进程必须注入 session env**（`XDG_RUNTIME_DIR` 等；`run_cmd()` 已处理）。
- **`flags: []`**：不需要 root。

---

## 4. 发布流程（下次改代码要做的事）

1. 改代码 → 全量测试绿 + `pnpm run typecheck` 0 错误
2. **改版本号**：`package.json` 的 `version` + `README.md` 徽章两处 `version-x.y.z`
3. **CHANGELOG.md 最上面插 `## [x.y.z] - YYYY-MM-DD`**（格式：现象 → 根因 → 修法 → 测试）
4. `pnpm run build` → `python pack.py`（→ `..\decky-bt-speaker.zip`）
5. `git add -A && git commit`（Conventional Commits，头部写结论；末尾括版本号，如 `(v3.9.14)`）
6. `git tag -a vX.Y.Z -m "..."` → `git push origin main && git push origin vX.Y.Z`
7. **`gh release create vX.Y.Z ..\decky-bt-speaker.zip --repo fotlim/decky-bt-speaker --title "..." --notes-file ... --latest`**

   ⚠️ **一定要带 `--repo`** —— 不带会发到 `gh` 上次用的别的仓库（踩过：发到 `decky-netease-music` 去了，要删了重发）。
8. **更新商店 PR 的 submodule 指针**（需要时）：
   - `_db` 仓库 = `https://github.com/fotlim/decky-plugin-database`，分支 `add/decky-bt-speaker`
   - 在 `_db/plugins/decky-bt-speaker` 里 `git fetch origin main && git checkout <新的 main sha>`
   - `cd _db && git add plugins/decky-bt-speaker && git commit -m "chore: bump decky-bt-speaker to vX.Y.Z"`
   - `git push origin add/decky-bt-speaker`
   - 验证：`gh pr diff 1206 --repo SteamDeckHomebrew/decky-plugin-database | grep "Subproject commit"`

### 冲突／推送的坑（都踩过）

- **PR 的 `mergeable` 只看冲突，不看「代码是不是旧的」**：更新完版本要 `gh pr diff` 看 `Subproject commit` 是否等于 main 的 HEAD。
- 上游改了 `.gitmodules` 同一位置会 `CONFLICTING`：`git rebase upstream/main` → 两段都保留 → `git rebase --continue` → 强制推送。
- **`--force-with-lease` 在只 fetch 了 main 的仓库里会报 `stale info`**（没有 `origin/add/decky-bt-speaker` 引用）。
  解法：显式指定旧 SHA ——
  `git push --force-with-lease="add/decky-bt-speaker:<旧sha>" origin add/decky-bt-speaker`
- 备份分支：`backup/before-rebase-20261214-1031`（指向 `610105d`，2026-12-14 rebase 前）

---

## 5. 当前状态（2026-12-26 查）

```
PR #1206   state=OPEN  mergeable=MERGEABLE  mergeStateStatus=BLOCKED
           headRefOid=d53a91a (store fork 的 HEAD，不是插件仓库的)
           submodule → 094c126
检查项      [SUCCESS] Find plugins to be built
           [SUCCESS] label-by-description
           [WAITING] Build plugin (decky-bt-speaker, true)   ← 等 testing_env 审批
```

- 最后一次维护者评论：**2026-12-07**（之后没有动静）；最后一次 PR 更新：**2026-12-14**（我 rebase+force push）。
- 上游 main 自 12-14 后又多了 8 个 commit，但**没有再冲突**（`git merge-tree` exit 0）。
- 插件仓库：`main @ 094c126`，v3.9.14，工作区干净，0 待推送。
- **Deck 当前离线**（ping 192.168.137.238 不通，2026-12-26 查）。

---

## 6. 未完成的事（接手时最可能被问到的）

### ① 重拍商店截图（唯一我们能做的）

- 现有 9 张 `docs/screenshots/*.jpg` 是 12-08 截的（v3.9.0）。
- **最要紧的两张：`01-qam-play-en.jpg` / `01-qam-play-zh.jpg` 是 v3.8.0 的，有 5 个 Tab；现在是 4 个。必须重拍。**
- 其余 7 张可用，只是少数文字状态过时。
- 办法：Deck 上按 **STEAM + R1** 截 4 张（播放/设备/音质/更多）→ 发我打码替换，或照 `docs/screenshots/RECAPTURE.md` 操作。
- 9 种自动截图方法都失败过（gamescopectl / CDP / xdotool / grim 等）—— 别再走弯路，看 RECAPTURE.md 的失败表。

### ② 蓝牙 A2DP Sink 不工作（长期阻塞项）

- **13 个假设已排除**。最有说服力的证据：AVDTP 协商**完全成功**（`SetConfiguration` UUID=0000110b
  Codec=AAC），但 transport 15 秒后就被释放、期间无 `Acquire()` 调用；设备 profile 掩码 `0x18c`
  缺 `A2DP_SINK`(0x1) 位；`bluez5.roles` 不参与 `EnumProfile` 构建。
- 完整排查见 `A2DP_SINK_INVESTIGATION.md`（38 KB）。剩余方向要读 PipeWire 源码 / strace，可能超出插件范围。

### ③ PR 等审批（我们做不了）

- 不能催、不能评论（除非用户明确授权）。

---

## 7. 真机环境（Deck）—— 重置后要重新配

| 项 | 值 |
|---|---|
| IP（上次） | `192.168.137.238`（Windows 热点是 `192.168.137.1`） |
| SSH | `ssh -i ~/.ssh/id_ed25519 deck@192.168.137.238`（**key 重置后要重配**） |
| 插件目录 | `/home/deck/homebrew/plugins/decky-bt-speaker`（root 所有） |
| 日志 | `/home/deck/homebrew/logs/decky-bt-speaker/bt-speaker.log` |
| 设置 | `/home/deck/homebrew/data/decky-bt-speaker/settings.json` |
| 系统 | SteamOS · PipeWire 1.6.8 · WirePlumber 0.5.18 · BlueZ 5.87 |

常用探针：

```bash
export XDG_RUNTIME_DIR=/run/user/1000
wpctl get-volume @DEFAULT_AUDIO_SINK@
bluetoothctl devices Connected
cat /sys/class/drm/card0-eDP-1/dpms ; cat /sys/class/backlight/amdgpu_bl0/brightness
pgrep -f gamepadui          # 游戏模式检测（不要 pgrep "steam -gamepadui"，匹配不到）
```

Deck 的 **SSH 可能不稳定**（掉线后重试；重启 wireplumber 会话可能断）。
**Deck 的 sudo 密码不许写进文档/日志/代码** —— 需要时问用户。

---

## 8. 五维度改进方案 · 最终结果（上一次大目标）

| 优先级 | 任务 | 状态 |
|---|---|---|
| P0-1 | MediaTransport1 + D-Bus 信号替代 CLI 轮询 | ✅ 真机验证（status() 60ms） |
| P0-1 | 修复 `status.codec` 为空 | ✅ 真机验证（codec=MPEG-2,4 AAC, codec_id=2） |
| P0-2 | 播放页前置息屏 + 音箱开关 | ✅ |
| P0-2 | 精简为 4 个 Tab | ✅ |
| P0-2 | 音量滑块乐观锁 | ❌ 做了两版真机都不跟手，**v3.9.11 回退为按钮** |
| P1 | 曲目主卡重设计 / 焦点左竖条 / EQ 迷你曲线 / 错误条一键修复 | ✅ |
| P1 | 真机快照回归测试 | ✅ 20 个夹具 |
| P2 | 拆分 main.py | ✅ 27 模块 |
| P2 | inhibit 无流自动释放 | ✅ 90s |
| P2 | 重拍商店截图 | ❌ 9 种自动方法失败，交付 4 页设计预览 + RECAPTURE 指南 |

**8/10 完成。** 详细见 `FINAL_REPORT.md`。

---

## 9. 版本记录（最近 22 个版本，看 CHANGELOG.md 有全文）

| 版本 | 一句话 |
|---|---|
| v3.9.14 | `status()` 提速 21%：三个串行读取改并行（75.5→59.6ms） |
| v3.9.13 | 诊断报告补上插件自己的版本号（`Plugin: v3.9.13`） |
| v3.9.12 | i18n 检查补盲区：4 个动态拼接 key（`lat.*` / `codec.*` / `unavail.*`） |
| v3.9.11 | **音量回退到按钮** —— 滑块在 QAM 里就是不跟手 |
| v3.9.10 | 滑块抽成独立组件（未单独发布） |
| v3.9.9 | 音量滑块 + 乐观锁，删掉按键 |
| v3.9.8 | 不再谎报音频方向（codec role） |
| v3.9.7 | 系统永远无法接收音频时如实告知（no-sink-profile 警示） |
| v3.9.6 | 停掉无限重试的自动增益 + 修谎报的背光状态 |
| v3.9.5 | 自动增益会话标识改 MAC |
| v3.9.4 | 配对错误分类（13 项 _PAIR_MAP） |
| v3.9.3 | 修配置错误 + 「连上就断」 |
| v3.9.0 | **五维度第一批**：降开销/提流畅/理逻辑/美界面/固底座（4 Tab、息屏前置…） |
| v3.8.8 | 曲目信息与时长是两个独立判断 |
| v3.8.7 | 0xFFFFFFFF 是 AVRCP「时长未知」哨兵 |
| v3.8.6 | AVRCP Duration 单位是微秒不是毫秒 |
| v3.8.5 | 「能出声但界面说没在播放」——live 检测数据源错 |
| v3.8.4 | BlueZ 错误码翻译成人话 + 处置动作 |
| v3.8.3 | 三个预设 RPC 的 KeyError: 'label' |
| v3.8.2 | `wpctl status` 的 Video 区块被当音频设备 |
| v3.8.1 | 真机截图暴露的 4 个 bug |
| v3.8.0 | 删除全屏页：功能并入 QAM 的 5 个分页 |

更早的版本（v1.0 → v3.7.0）在 `CHANGELOG.md` 里。

---

## 10. 最值钱的几条教训（WORKING.md §8 的踩坑清单，编号到 57）

1. **`SliderField` 是 Steam 客户端内部 CommonUI 组件**（`Object.values(CommonUIModule).find(...)`）——
   手柄输入节流不受插件控制。试过乐观锁/独立组件/参数三版，都不跟手 → 回退按钮。
   教训：**宿主提供的组件，交互手感不在你的控制范围内；换形态比调参数有效。**
2. **`path_namespace='/org/bluez'` 会过滤掉这台 Deck 上所有 BlueZ 信号**（0 vs 10）。
3. **`select.select()` 对 D-Bus 系统总线 socket 永远返回空** —— 必须自己管理读缓冲（`timeout=1.0` 会切碎消息）。
4. **`codec_id == 0` 是 SBC** —— 必须 `is not None`，不能用真值判断。
5. **`bluez5.roles` 不参与 `EnumProfile` 构建**；单独设 `roles = "[ a2dp_sink ]"` 会让卡直接消失。
6. **`systemctl --user` 在 sudo 下会失败** —— 要用 deck 用户跑。
7. **`gh release create` 必须带 `--repo`** —— 不带会发到上次用的仓库（踩过）。
8. **`--force-with-lease` 只 fetch 了 main 的仓库会 `stale info`** → 显式指定旧 SHA。
9. **PR 的 `mergeable` 不等于「代码是新的」** → 要看 `gh pr diff` 的 `Subproject commit`。
10. **静态扫描的「未使用」是提示不是结论** —— re-export / 公共接口别乱删。
11. **设计预览一旦不跟代码，就变成假证据** —— 删改 UI 必须重渲染 `docs/design-preview/`。
12. **删 UI 后要同步改测试**（断言旧控件的测试是「规格变了」不是 flaky）。
13. **诊断报告要能自证版本**（`Plugin: vX.Y.Z` 那行）—— 否则「装了新版还报旧错」无从判断。
14. **`io.open(path,'w')` 会先截断文件** → 写临时文件 + `os.replace`。
15. **Windows GBK 终端**：`$env:PYTHONIOENCODING='utf-8'`。

---

## 11. 只在本机、重置会丢的东西（已备份 / 可放弃）

| 路径 | 内容 | 重置后 |
|---|---|---|
| `C:\Users\LinOcean\Documents\deepseek-harness\SteamOS_MOD\decky-bt-speaker\` | 主仓库克隆（与 GitHub 一致） | `git clone` 即可 |
| `…\SteamOS_MOD\_db\` | store fork 克隆（`fotlim/decky-plugin-database`，分支 `add/decky-bt-speaker`） | 从 GitHub 重新 clone |
| `…\SteamOS_MOD\_scratch\` | 230 个临时脚本/中间稿（**未入 git**） | 可放弃（重要的都已写进 CHANGELOG/WORKING） |
| `…\SteamOS_MOD\SteamOS-Decky插件开发指南.md` | 118 KB 开发指南（在 **decky-netease-music** 仓库里也有） | 见下 |
| `C:\Users\LinOcean\Documents\DSH每日任务简报\` | 每日简报 | 会丢（内容已并入本文档） |
| `D:\KnowledgeBase\笔记库\` | Obsidian 知识库（`项目\SteamOS-Decky\现状.md` 等） | 会丢 |

> 开发指南 `SteamOS-Decky插件开发指南.md` 在 GitHub 的 `fotlim/decky-netease-music`
> 仓库里有一份（`docs/` 下）。**主仓库之外的知识都在别的 repo。**

---

## 12. 新 Agent 的 checklist（照抄）

- [ ] `git clone https://github.com/fotlim/decky-bt-speaker.git`
- [ ] 读 `README.md`（用户向）→ `CHANGELOG.md` 前 3 节 → `WORKING.md` §8 → `FINAL_REPORT.md`
- [ ] `pnpm install && pnpm run typecheck && pnpm run build`
- [ ] 跑 12 套测试：期望 1727 项 0 失败
- [ ] `gh pr view 1206 --repo SteamDeckHomebrew/decky-plugin-database --json state,mergeable,mergeStateStatus`
- [ ] `Test-Connection 192.168.137.238` 看 Deck 是否在线
- [ ] 若改代码 → 走 §4 发布流程 + §4 的 submodule 指针提醒
- [ ] 不要：给 PR 发评论 / 催审核（除非用户明确说可以）
- [ ] 不要：把 Deck 的 sudo 密码写进文件

---

*本文档与仓库同源：https://github.com/fotlim/decky-bt-speaker/blob/main/HANDOFF.md*
*最后更新：2026-12-26*
