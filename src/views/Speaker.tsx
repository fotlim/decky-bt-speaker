/**
 * QAM 面板 —— 外壳：状态摘要 + 分页条 + 当前页内容。
 *
 * 为什么要分页（v3.6.0）
 * ---------------------
 * v3.5.0 把编码器 / 延迟档位 / 静音断开塞进 QAM 后，面板变成一条很长的
 * 单列滚动列表：状态、设备、播放卡片、音量、增益、三个设置、息屏、
 * 两个按钮、版本号。**用户要滚很久才能找到想要的那一项**，
 * 而且新加功能就只能继续往下堆 —— 这就是「打架」。
 *
 * 分页把内容按**使用场景**切开，每页都能在视口内看完：
 *
 *   播放  —— 正在播放、音量、增益（播放时最常看）
 *   连接  —— 可发现开关、已连接设备、A2DP 协商
 *   音质  —— 编码器、延迟档位、均衡器
 *   电源  —— 息屏、静音断开
 *   更多  —— 自动行为开关、诊断、版本号
 *
 * 为什么是「场景」而不是「控件大小」？因为用户找东西是按意图找的
 * （「我想省电」→ 电源页），不是按控件形态找的。
 *
 * ⚠️ 分页状态用 useState 保存在本组件里。QAM 收起时 Steam 会卸载面板，
 *    所以再次打开会回到第一页 —— 这是**期望行为**：
 *    面板总是从「播放」开始，那是打开 QAM 最可能想看的。
 *    刻意不持久化到 settings：那会让用户偶尔打开一次却在「更多」页，
 *    还得先切回来。
 */
import { useEffect, useRef, useState } from "react";
import {
  PanelSection, ToggleField, Navigation, Focusable, SliderField } from "@decky/ui";
import { toaster } from "@decky/api";
import { FaBluetooth, FaVolumeUp, FaVolumeMute } from "react-icons/fa";
import { api } from "../backend";
import { useSpeaker } from "../store";
import { COLORS, RADIUS, FONT, TONES } from "../theme";
import { Pill, errMsg } from "../components";
import { ErrorBar, fixForError } from "./qam/ErrorBar";
import { t } from "../i18n";
import { setDimmed as setDimState } from "../dimState";
import { versionLabel } from "../version";
import { useSmoothPosition, fmtMs } from "../progress";
import { QamTabs, type QamTabDef } from "./qam/QamTabs";
import { QamDevices } from "./qam/QamDevices";
import { QamAudio } from "./qam/QamAudio";
import { QamQuickBar } from "./qam/QamQuickBar";
import { Marquee } from "./qam/Marquee";
import { QamMore } from "./qam/QamMore";

type QamTab = "play" | "devices" | "audio" | "more";

/**
 * 音量调节按钮：只发指令不读状态，因此不存在同步问题。
 *
 * ⚠️ v3.7.0 硬朗化：去掉边框和半透明白底，改成不透明色阶 + 方角。
 * 一排 5 个带边框的胶囊在窄栏里像「一堆按钮」，去掉边框后
 * 视觉上是一组关联控件，符合 SteamOS 的紧凑风格。
 */
function VolBtn({ onClick, label }: { onClick: () => void; label: string }) {
  return (
    <Focusable
      onActivate={onClick}
      style={{
        flex: 1, minWidth: 0, padding: "9px 0", borderRadius: RADIUS.sm, cursor: "pointer",
        display: "flex", alignItems: "center", justifyContent: "center",
        background: COLORS.surface, fontSize: FONT.small,
        color: COLORS.text, whiteSpace: "nowrap",
      }}
    >
      {label}
    </Focusable>
  );
}

export function Speaker() {
  const { state, error, errCode, errRaw, refresh } = useSpeaker();
  const [busy, setBusy] = useState(false);
  const [tab, setTab] = useState<QamTab>("play");

  /**
   * 静音断开的滑杆草稿。
   *
   * `SliderField` 只有 `onChange`，拖动过程中**每一格**都会触发一次。
   * 0~600 / 30 = 21 档，直接调后端 + refresh 就是二十来次 RPC，
   * 每次 refresh 还要 fork 一堆命令。所以拖动只改本地草稿，
   * 停手 400ms 后才提交一次。
   */
  const [silenceDraft, setSilenceDraft] = useState<number | null>(null);
  const silenceTimer = useRef<any>(null);

  /**
   * 音量滑块的乐观锁草稿（v3.9.9）。
   *
   * ## 为什么需要乐观锁
   *
   * `SliderField` 只有 `onChange`，拖动过程中**每一格**都触发一次。
   * 0~200% / 5% = 40 档，直接调后端 + refresh 就是四十来次 RPC，
   * 每次 refresh 还要 fork 一堆命令。
   *
   * ## 乐观锁的含义
   *
   * - **拖动时只改本地草稿** —— 界面立即跟手，不等后端
   * - **停手 400ms 后提交一次** —— 一次拖动 = 一次 RPC
   * - **提交后不回写草稿** —— 否则用户看到滑块跳回去
   *
   * ## 为什么不能直接绑 `state.volume`
   *
   * `state.volume` 来自后端轮询（最快 2 秒一次）。
   * 若直接绑它，拖动时滑块会被下一次轮询拉回旧值。
   *
   * ⚠️ 草稿与后端值的关系：`volumeDraft ?? state.volume.volume`
   * —— 草稿为 null 时显示后端真实值，非 null 时显示用户拖到的位置。
   */
  const [volumeDraft, setVolumeDraft] = useState<number | null>(null);
  const volumeTimer = useRef<any>(null);
  /** 复制诊断报告时防连点（report 要跑一遍完整 diagnose）。 */
  const [copying, setCopying] = useState(false);

  // ⚠️ 可见性由 `useSpeaker()` 内部统一管理（引用计数），
  //    这里**不要**再调 setPanelVisible —— 那会让计数减两次，
  //    导致全屏页还开着却被判为「不可见」而降频到 30 秒。

  // ---- 息屏 ------------------------------------------------------------
  //
  // ⚠️ 遮罩不在这里渲染。它挂成**全局组件**（见 index.tsx），
  //    因为 QAM 面板的 DOM 被 Steam 容器包着、容器带 transform，
  //    会让 position:fixed 的包含块退化，盖不住顶栏。
  //    这里只负责「按按钮 → 调后端 → 更新共享状态」。
  //
  // v3.4.1：原来的 `dimTimer` 已删除 —— 「该不该恢复」完全由后端
  // 按「有没有音频」判断，前端不再起定时器（那正是自动亮屏 bug 的来源）。
  /**
   * 卸载时「是否已经处于息屏状态」。
   *
   * ⚠️ 为什么需要它（真机隐患，必须修）
   * ---------------------------------
   * `enterDim()` 第一步是 `Navigation.CloseSideMenus()` —— 它会让 QAM
   * 面板立刻卸载。一旦遮罩唤醒链路失效（手柄事件没接上、
   * 合成层没挂上），屏幕就永久黑着，用户只能长按电源键硬重启。
   *
   * 正确语义：**只要背光是被我们关掉的，组件离开时就必须还回去。**
   * 用 ref 而不是 state，因为清理函数要读最新值且不触发重渲染。
   */
  const dimmedRef = useRef(false);

  // 组件卸载时一定恢复背光，避免留下黑屏
  useEffect(() => () => {
    if (dimmedRef.current) {
      dimmedRef.current = false;
      setDimState(false);
      // 卸载路径无法 await，用 catch 兜住（失败也不该阻塞卸载）
      api.undimScreen().catch(() => { /* 卸载中失败只能静默 */ });
    }
  }, []);

  // 卸载时清掉静音提交定时器（避免切页/收起后还打后端）
  useEffect(() => () => {
    if (silenceTimer.current) clearTimeout(silenceTimer.current);
    if (volumeTimer.current) clearTimeout(volumeTimer.current);
  }, []);

  const enterDim = async () => {
    try {
      // ⚠️ 第一步：先关掉 QAM 侧边菜单，再让遮罩接管。
      // QAM 面板在**更高的合成层**（OverlayQAM），遮罩挂在全局组件里
      // 压不住它，所以必须先收起。
      try {
        Navigation.CloseSideMenus();
      } catch {
        /* 老版本没有这个 API，忽略 */
      }
      const r: any = await api.dimScreen();
      if (r.ok) {
        dimmedRef.current = true;
        setDimState(true);
      }
      // ⚠️ 休眠抑制没拿到 ≠ 息屏失败。
      // 屏幕已经关了、音乐还在放，只是「防自动挂起」没拿到（权限限制）。
      // 后端把人话放在 `error` 里，原始文本放 `raw`（只给诊断页/日志）。
      if (r.inhibit && r.inhibit.ok === false) {
        toaster.toast({
          title: t("qam.inhibitFailed"),
          body: r.inhibit.error || t("qam.inhibitFailedBody"),
        });
      }
    } catch (e) {
      toaster.toast({ title: t("qam.dimFailed"), body: errMsg(e) });
    }
  };

  // ⚠️ v3.4.1：后端可能**自己**结束息屏（音频停了 5 分钟 / 到达绝对上限）。
  // 以**后端状态为准**：轮询到 `screen.dimmed` 变回 false 就撤掉遮罩。
  // 「用户主动唤醒」走另一条路：`DimOverlay` 捕获任意输入后调
  // `setWakeHandler`（见 index.tsx），由那里调 `undimScreen()`。
  useEffect(() => {
    if (!dimmedRef.current) return;
    if (state?.screen?.dimmed === false) {
      dimmedRef.current = false;
      setDimState(false);
    }
  }, [state?.screen?.dimmed]);

  const ad = state?.adapter;
  const connected = state?.connected || [];

  // 播放进度插值：后端最快 2 秒才给一次位置，这里按本地时钟平滑推进，
  // 否则进度条看起来是「一跳一跳」的（真机反馈「跟不上」）。
  const smoothPos = useSmoothPosition(
    state?.track && state.track.duration_ms > 0
      ? {
          positionMs: state.track.position_ms,
          durationMs: state.track.duration_ms,
          status: state.track.status,
        }
      : null,
  );

  const act = async (fn: () => Promise<any>, okMsg?: string) => {
    if (busy) return;
    setBusy(true);
    try {
      await fn();
      if (okMsg) toaster.toast({ title: okMsg, body: "" });
      // ⚠️ v3.9.0：操作成功后**立刻刷新**，不等下一次轮询。
      //
      // 原来这里不刷新，界面上的音量数字要等 2~8 秒后的下一次 status()
      // 才变。用户连点几下「+10%」看不到任何反馈，会以为按钮坏了 ——
      // 这类「操作没反馈」比功能缺失更伤体感。
      //
      // 为什么放在 act() 里而不是每个调用点：这里所有操作都改了后端状态，
      // 改完就该同步界面。逐个加容易漏（原来 8 个音量按钮一个都没加）。
      refresh();
    } catch (e) {
      toaster.toast({ title: t("toast.failed"), body: errMsg(e) });
    } finally {
      setBusy(false);
    }
  };

  const toggleDiscoverable = async (on: boolean) => {
    await act(
      () => api.setDiscoverable(on),
      on ? t("qam.discoverable") : t("qam.notVisible"),
    );
  };
  const toggleMute = () => {
    if (!state) return;
    const muted = !!state.volume?.muted;
    act(() => api.setMute(!muted), muted ? t("qam.unmute") : t("qam.mute"));
  };

  const commitSilence = async (sec: number) => {
    try {
      await api.setSilenceTimeout(sec);
      refresh();
    } catch (e) {
      toaster.toast({ title: t("toast.saveFailed"), body: errMsg(e) });
    }
  };
  const scheduleSilence = (sec: number) => {
    setSilenceDraft(sec);
    if (silenceTimer.current) clearTimeout(silenceTimer.current);
    silenceTimer.current = setTimeout(() => {
      silenceTimer.current = null;
      setSilenceDraft(null);       // 提交后交还给后端真实值
      commitSilence(sec);
    }, 400);
  };

  /**
   * 音量滑块的提交节流（v3.9.9）。
   *
   * 拖动时只改草稿，停手 400ms 后提交一次。
   * 与 `scheduleSilence` 同一个模式，区别是这里要把 0~1 的滑块值
   * 乘 100 换算成百分比。
   *
   * ⚠️ 提交成功后**不立即清空草稿** —— 先让后端回写真实值，
   * 否则滑块会在两个值之间闪一下。
   * 清空放在 `refresh()` 之后的下一帧。
   */
  const commitVolume = async (v: number) => {
    try {
      await api.setVolume(v);
      refresh();
    } catch (e) {
      toaster.toast({ title: t("toast.saveFailed"), body: errMsg(e) });
      setVolumeDraft(null);       // 失败时回到后端真实值
    }
  };
  const scheduleVolume = (v: number) => {
    setVolumeDraft(v);
    if (volumeTimer.current) clearTimeout(volumeTimer.current);
    volumeTimer.current = setTimeout(() => {
      volumeTimer.current = null;
      commitVolume(v);
      // 等一帧让 refresh 把新值写回 state，再清草稿
      setTimeout(() => setVolumeDraft(null), 120);
    }, 400);
  };


  /**
   * 复制诊断报告到剪贴板。
   *
   * 为什么放在 QAM：审核者 ynhhoJ 在 #1206 里担心「用户看不懂日志、
   * 没法自己解决问题」。全屏页早就有这个按钮，但用户报问题时
   * 通常正卡在游戏里 —— 让他先跳一次全屏页，等于把自助排查的门槛
   * 抬高一跳。一个按钮的成本，直接消掉这个门槛。
   */
  const copyReport = async () => {
    if (copying) return;
    setCopying(true);
    try {
      const r = await api.report();
      await navigator.clipboard.writeText(r.text);
      toaster.toast({ title: t("diag.copied"), body: t("diag.copiedBody") });
    } catch (e) {
      toaster.toast({ title: t("toast.failed"), body: errMsg(e) });
    } finally {
      setCopying(false);
    }
  };

  // ⚠️ v3.8.0：全屏页已删除，`openFullPage` / `Navigation.Navigate(ROUTE)`
  //    一并移除。所有功能都在 QAM 的 5 个分页里，不再有「跳到别处」的路径。
  //    这也顺带消灭了「返回时退回主面板」那类导航栈问题 —— 因为根本没有跳转。

  // ⚠️ v3.9.0：分页从 5 个精简到 4 个。
  //
  // 原来「电源」页只有 104 行、两个控件，却占了一个导航格子 ——
  // 在 415px 里每个格子只有 ~70px，标签被挤得很紧。
  //
  // 拆分依据是**使用频率**而不是功能类别：
  //   - 息屏：每次当音箱用都会碰（核心场景就是关屏省电）→ 提到播放页快捷栏
  //   - 静音断开：设一次就不动的配置项 → 移到「更多」页
  //
  // 收益：日常流程「连手机 → 放歌 → 关屏」全程零切页。
  const tabs: QamTabDef[] = [
    { key: "play", label: t("qam.tabPlay") },
    { key: "devices", label: t("qam.tabDevices"), badge: connected.length },
    { key: "audio", label: t("qam.tabAudio") },
    { key: "more", label: t("qam.tabMore") },
  ];

  return (
    <PanelSection>
      {/* ---- 状态摘要（所有页共用，不随分页切换）----
          ⚠️ v3.7.0 硬朗化：图标底色从圆角胶囊改成方角色块，
          并去掉 rgba 叠色 —— 用不透明色阶，在 QAM 半透明背景上不发灰。 */}
      <div style={{ display: "flex", alignItems: "center", gap: 10, padding: "2px 2px 8px" }}>
        <div style={{
          width: 34, height: 34, borderRadius: RADIUS.sm, display: "flex",
          alignItems: "center", justifyContent: "center",
          background: ad?.discoverable ? TONES.accent.bg : COLORS.surface,
          color: ad?.discoverable ? COLORS.accent : COLORS.dim, flexShrink: 0,
        }}>
          <FaBluetooth size={15} />
        </div>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{
            fontSize: FONT.bodyLg, fontWeight: 600, color: COLORS.text,
            whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis",
          }}>
            {ad ? ad.alias : t("plugin.name")}
          </div>
          <div style={{ display: "flex", gap: 4, marginTop: 4, flexWrap: "wrap" }}>
            {ad?.powered
              ? <Pill tone="ok">{t("qam.btOn")}</Pill>
              : <Pill tone="warn">{t("qam.btOff")}</Pill>}
            {ad?.discoverable
              ? <Pill tone="accent">{t("qam.discoverable")}</Pill>
              : <Pill>{t("qam.notVisible")}</Pill>}
            {connected.length > 0 && (
              <Pill tone="ok">{t("qam.connectedCount", { n: connected.length })}</Pill>
            )}
          </div>
        </div>
      </div>

      {/* v3.9.0：依赖缺失提示。
          ⚠️ 必须排在 error 之前 —— 它比普通错误更根本：
          整个蓝牙功能都没起来，不是某次操作失败。

          原来这种情况后端只是 `_main()` 里 return，前端看到的是
          「适配器关着、没有设备」—— 用户会以为是自己没开蓝牙，
          而真实原因是插件找不到 `bluetoothctl`。
          说清楚原因，用户才知道该查什么。 */}
      {state?.unavailable_reason && (
        <div style={{
          margin: "4px 0 6px", padding: "8px 10px", borderRadius: RADIUS.sm,
          background: TONES.warn.bg, border: `1px solid ${TONES.warn.border}`,
          fontSize: FONT.caption, color: COLORS.text, lineHeight: 1.5,
        }}>
          {t("unavail." + state.unavailable_reason)}
        </div>
      )}

      {error && (
        <ErrorBar
          text={error}
          raw={errRaw}
          busy={busy}
          fix={fixForError(errCode, {
            // rfkill 锁死：先试解除，失败会在 act 里弹 toast
            onUnblockRfkill: () => act(() => api.unblockRfkill()),
            onPowerOn: () => act(() => api.setPower(true)),
            // 编码器协商失败：让后端重推一次 A2DP
            onFixA2dp: () => {
              const mac = state?.connected?.[0]?.mac;
              act(() => api.fixA2dp(mac), t("fix.a2dp"));
            },
            // 对端缓存了坏的服务记录：走 repair_device
            onRepair: () => {
              const mac = state?.connected?.[0]?.mac || state?.paired?.[0]?.mac;
              if (!mac) return;
              act(() => api.repairDevice(mac), t("fix.repair"));
            },
          })}
        />
      )}

      {/* ---- 分页条 ---- */}
      <QamTabs tabs={tabs} active={tab} onChange={(k) => setTab(k as QamTab)} />

      {/* ---- 分页内容 ----
          ⚠️ 只在 state 就绪时渲染：各页都要读 adapter / settings，
          null 会让它们各自再写一遍判空。 */}
      {state && tab === "play" && (
        <>
          {/* v3.9.0：息屏 + 可发现开关提到播放页顶部，日常流程零切页 */}
          <QamQuickBar
            screenAvailable={!!state.screen?.available}
            dimmed={!!state.screen?.dimmed}
            discoverable={!!ad?.discoverable}
            powered={!!ad?.powered}
            busy={busy}
            onDim={enterDim}
            onToggleDiscoverable={() => toggleDiscoverable(!ad?.discoverable)}
          />
          <QamPlay
            state={state}
            smoothPos={smoothPos}
            onMute={toggleMute}
            act={act}
            volumeDraft={volumeDraft}
            onVolumeChange={scheduleVolume}
          />
        </>
      )}
      {state && tab === "devices" && (
        <>
          <ToggleField
            label={t("qam.allowDiscover")}
            description={
              ad?.discoverable
                ? t("qam.allowDiscoverDescOn")
                : t("qam.allowDiscoverDescOff")
            }
            checked={!!ad?.discoverable}
            disabled={busy || !ad?.powered}
            onChange={toggleDiscoverable}
          />
          <QamDevices state={state} busy={busy} act={act} refresh={refresh} />
        </>
      )}
      {state && tab === "audio" && (
        <QamAudio state={state} busy={busy} act={act} refresh={refresh} />
      )}
      {state && tab === "more" && (
        <QamMore
          state={state}
          act={act}
          refresh={refresh}
          copying={copying}
          onCopyReport={copyReport}
          silenceDraft={silenceDraft}
          onSilenceChange={scheduleSilence}
        />
      )}

      {/* 版本号 + 构建时间 —— 所有页都显示。
          排查「装了新版还报旧错」时，这行是唯一可靠的判断依据：
          如果这里显示的不是最新版本，说明装的是旧包或 CEF 缓存了旧
          index.js，而不是代码没修好。 */}
      {versionLabel() && (
        <div style={{
          fontSize: 11, color: COLORS.dim, textAlign: "center",
          marginTop: 8, letterSpacing: 0.3, userSelect: "text",
        }}>
          {versionLabel()}
        </div>
      )}

      {/* 息屏遮罩**不在这里渲染** —— 它挂在全局组件上（见 index.tsx），
          因为 QAM 面板的 DOM 被 Steam 容器包着且带 transform，
          position:fixed 的包含块会退化，盖不住顶栏和 QAM 自己。 */}
    </PanelSection>
  );
}

// ---------------------------------------------------------------------------
// 播放页：正在播放卡片 + 音量 + 增益
// ---------------------------------------------------------------------------
/**
 * 为什么单独抽出来：这一段原来是内联在 Speaker 里的 200 行 JSX，
 * 而它只依赖「播放状态 + 音量」这几个值，和分页逻辑无关。
 * 抽出来之后分页外壳能一眼看完，改播放卡片也不用翻过设置代码。
 */
function QamPlay({
  state, smoothPos, onMute, act, volumeDraft, onVolumeChange,
}: {
  state: NonNullable<ReturnType<typeof useSpeaker>["state"]>;
  smoothPos: number;
  onMute: () => void;
  act: (fn: () => Promise<any>, okMsg?: string) => Promise<void>;
  volumeDraft: number | null;
  onVolumeChange: (v: number) => void;
}) {
  return (
    <>
      {/* 正在播放：纯信息卡片。
          ⚠️ 这里**不放音量按钮** —— 下面已经有一整排主音量调节，
          同一个面板里两套音量控件既重复又让人分不清哪个管什么。

          v3.9.0 视觉重构（415px 窄屏信息层级）：
          --------------------------------------
          1. **顶部微状态栏**：呼吸圆点 + 设备名 + 右侧紧凑胶囊
             （编码器 · 延迟），一眼扫清「连的是谁、用什么在传」
          2. **长标题低速滚动**：415px 里长歌名会撑变形，用 CSS 动画
             做单行横向滚动（悬停不触发，手柄场景没有 hover）
          3. **未知时长优雅降级**：对端报 0xFFFFFFFF 时不画僵硬的空进度条，
             改成脉冲细线 + 已播时间 */}
      {state.live ? (
        <div style={{
          margin: "4px 0 6px", padding: "9px 11px", borderRadius: RADIUS.sm,
          background: TONES.accent.bg, border: `1px solid ${TONES.accent.border}`,
        }}>
          {/* ---- 微状态栏 ---- */}
          <div style={{
            display: "flex", alignItems: "center", gap: 6,
            marginBottom: 7, minWidth: 0,
          }}>
            <span style={{
              width: 7, height: 7, borderRadius: RADIUS.full, background: COLORS.ok,
              flexShrink: 0,
              // 播放中呼吸，暂停时静止变暗
              animation: state.track?.status === "playing" ? "btPulse 2.4s ease-in-out infinite" : "none",
              opacity: state.track?.status === "playing" ? 1 : 0.4,
            }} />
            <div style={{
              flex: 1, minWidth: 0, fontSize: FONT.caption, color: COLORS.sub,
              whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis",
            }}>
              {state.live.name}
            </div>
            {/* 紧凑胶囊：编码器 · 延迟。拿不到就整块不渲染，不留空占位 */}
            {(state.codec?.codec || state.settings?.latency_profile) && (
              <div style={{
                display: "flex", alignItems: "center", gap: 3, flexShrink: 0,
                fontSize: 10, color: COLORS.dim,
                padding: "1px 5px", borderRadius: RADIUS.sm,
                background: COLORS.surface,
                fontVariantNumeric: "tabular-nums",
              }}>
                {state.codec?.codec && <span>{state.codec.codec}</span>}
                {state.codec?.codec && state.settings?.latency_profile && (
                  <span style={{ opacity: 0.5 }}>·</span>
                )}
                {state.settings?.latency_profile && (
                  <span>{t("lat." + state.settings.latency_profile)}</span>
                )}
              </div>
            )}
          </div>

          {/* ---- 曲目 ---- */}
          <div style={{ minWidth: 0, marginBottom: 6 }}>
            <Marquee text={
              state.track?.title || t("qam.playing", { name: state.live.name })
            } />
            <div style={{
              fontSize: FONT.caption, color: COLORS.sub, marginTop: 1,
              whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis",
            }}>
              {state.track?.artist
                ? (state.track.album
                    ? `${state.track.artist} · ${state.track.album}`
                    : state.track.artist)
                : (state.track?.status_label || t("qam.externalSource"))}
            </div>
          </div>

          {/* 进度条 + 时间。
              ⚠️ v3.8.8（真机确认）：这里的条件原来把**进度条**和
              「对端设备未提供曲目信息」的提示绑在一起：

                  {state.track && state.track.duration_ms > 0 ? <进度条/> : <未提供提示/>}

              但 duration_ms 为 0 有两种完全不同的情况：
                a) 对端真的没提供元数据 → 该显示「未提供曲目信息」
                b) 对端提供了曲名/歌手，但 Duration 是 0xFFFFFFFF 哨兵值
                   （表示「时长未知」）→ 曲目信息明明有，只是没有时长

              真机上就撞到了 b：曲名「HACK」、歌手「末吉秀太」都正常显示，
              下面却写着「对端设备未提供曲目信息」—— 自相矛盾。

              现在拆成两层判断：
                - 有没有曲目信息 → 看 title（或 artist）
                - 能不能画进度条 → 看 duration_ms */}
          {state.track && state.track.duration_ms > 0 ? (
            <div>
              <div style={{
                height: 3, borderRadius: 2, background: "rgba(255,255,255,0.12)",
                overflow: "hidden",
              }}>
                <div style={{
                  height: "100%",
                  width: `${Math.min(100, (smoothPos / state.track.duration_ms) * 100)}%`,
                  background: COLORS.accent,
                  borderRadius: 2,
                  // 插值每 500ms 推进一次，用同样时长的线性过渡把台阶抹平
                  transition: "width 0.5s linear",
                }} />
              </div>
              <div style={{
                display: "flex", justifyContent: "space-between",
                fontSize: FONT.caption, color: COLORS.dim, marginTop: 3,
                fontVariantNumeric: "tabular-nums",
              }}>
                <span>{fmtMs(smoothPos)}</span>
                <span>{state.track.duration}</span>
              </div>
            </div>
          ) : (state.track && (state.track.title || state.track.artist)) ? (
            // 有曲目信息、只是没时长：显示**脉冲细线** + 已播时间 + 「时长未知」。
            //
            // ⚠️ 为什么不是空的静态进度条（v3.9.0）：
            //    一条完全不动的空条会让人以为「卡住了」。脉冲线表达的是
            //    「在播，但不知道还剩多久」—— 这比对端上报的 0xFFFFFFFF
            //    诚实，也比假装有进度好。
            <div>
              <div style={{
                height: 3, borderRadius: 2, background: "rgba(255,255,255,0.10)",
                overflow: "hidden", position: "relative",
              }}>
                <div style={{
                  position: "absolute", top: 0, left: 0,
                  width: "25%", height: "100%",
                  background: COLORS.accent,
                  opacity: 0.75,
                  borderRadius: 2,
                  animation: "btPulseLine 2.6s ease-in-out infinite",
                }} />
              </div>
              <div style={{
                display: "flex", justifyContent: "space-between",
                fontSize: FONT.caption, color: COLORS.dim, marginTop: 3,
                fontVariantNumeric: "tabular-nums",
              }}>
                <span>{fmtMs(smoothPos)}</span>
                <span>{t("qam.durationUnknown")}</span>
              </div>
            </div>
          ) : (
            <div style={{ fontSize: FONT.caption, color: COLORS.dim }}>
              {t("qam.noTrackInfo")}
            </div>
          )}
        </div>
      ) : (
        <div style={{
          margin: "4px 0 6px", padding: "10px", borderRadius: RADIUS.sm,
          background: COLORS.surface, borderLeft: `2px solid ${COLORS.borderStrong}`,
          fontSize: FONT.small, color: COLORS.dim, lineHeight: 1.6,
        }}>
          {t("qam.notPlaying")}
        </div>
      )}

      {/* 音量滑块（v3.9.9）。
          ====================
          v3.8.x 这里曾经**只有相对调节按钮**，注释理由是：
          「真机上 wpctl 读取一直失败，显示出来的数字是错的
           （滑杆在最右却显示 0%）」。

          那个理由在 v3.9.9 之前已经不再成立 —— 2026-12-10 真机实测：

              wpctl set-volume 0.30 -> get-volume 0.30
              wpctl set-volume 0.75 -> get-volume 0.75
              wpctl set-volume 1.50 -> get-volume 1.50

          端到端（走插件 RPC）也一致，6/6 全对，`ok` 恒为 true：

              设 0.00/0.25/0.50/1.00/1.50/2.00 -> 回读全部相符

          当年读不准的原因是 `get_volume()` 静默返回 0（见 bt.py 的注释），
          现在它带 `ok` 标记，调用方能区分「真的是 0」和「读失败」。

          ⚠️ 滑块显示的值优先级：`volumeDraft ?? state.volume.volume`
             —— 拖动中用草稿（立即跟手），停手后交还后端真实值。 */}
      <div style={{ width: "100%", marginTop: 8 }}>
        <div style={{
          display: "flex", alignItems: "center", gap: 6, padding: "0 2px",
          marginBottom: 6, color: COLORS.sub, fontSize: 12,
        }}>
          {state.volume?.muted ? <FaVolumeMute size={12} /> : <FaVolumeUp size={12} />}
          <span>{t("qam.volume")}</span>
          <span style={{ fontSize: 11, color: COLORS.dim, marginLeft: "auto" }}>
            {t("qam.volumeHint")}
          </span>
        </div>
        {/* 音量滑块（v3.9.9 新增）。
            乐观锁：拖动只改本地草稿，停手 400ms 提交一次。 */}
        <SliderField
          value={Math.round((volumeDraft ?? state.volume?.volume ?? 0) * 100)}
          min={0}
          max={200}
          step={5}
          showValue
          label={t("qam.volume")}
          onChange={(v: number) => onVolumeChange(v / 100)}
        />
      </div>
      {/* 声音小：直接设绝对音量，不依赖读取当前值 */}
      <div style={{ marginTop: 8 }}>
        <div style={{
          fontSize: 12, color: COLORS.dim, marginBottom: 6, padding: "0 2px",
        }}>
          {t("qam.boostHint")}
        </div>
        <Focusable flow-children="row" style={{ display: "flex", gap: 8 }}>
          <VolBtn onClick={() => act(() => api.boostVolume(1.0), t("qam.boosted100"))} label="100%" />
          <VolBtn onClick={() => act(() => api.boostVolume(1.3), t("qam.boosted130"))} label="130%" />
          <VolBtn onClick={() => act(() => api.boostVolume(1.5), t("qam.boosted150"))} label="150%" />
          <VolBtn onClick={() => act(() => api.boostVolume(2.0), t("qam.boosted200"))} label="200%" />
        </Focusable>
      </div>
    </>
  );
}
