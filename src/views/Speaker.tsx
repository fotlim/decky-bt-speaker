import { useEffect, useRef, useState } from "react";
import {
  PanelSection, PanelSectionRow, ButtonItem, ToggleField, Navigation, Focusable,
  DropdownItem, SliderField,
} from "@decky/ui";
import { toaster } from "@decky/api";
import {
  FaBluetooth, FaVolumeUp, FaVolumeMute, FaMobileAlt, FaLaptop, FaCog, FaMoon,
  FaCopy,
} from "react-icons/fa";
import { api } from "../backend";
import { useSpeaker } from "../store";
import { COLORS, ROUTE, RADIUS, SPACE, FONT, TONES } from "../theme";
import { Pill, ErrorText, errMsg } from "../components";
import { t } from "../i18n";
import { setDimmed as setDimState } from "../dimState";
import { versionLabel } from "../version";
import { useSmoothPosition, fmtMs } from "../progress";
/**
 * 把秒数说成人话：`5 min` / `90 s`。
 *
 * 为什么不用 `Math.floor(sec/60)` 直接拼：滑杆 30 秒一档，
 * 中间档位会出现 90 / 150 / 210 秒这种，直接显示 "1 分" 会丢精度，
 * 而显示 "90 秒" 又不如 "1.5 min" 直观。这里按 60 秒以上取一位小数。
 */
function fmtSec(sec: number): string {
  if (sec <= 0) return "0";
  if (sec < 60) return `${Math.round(sec)}s`;
  const m = sec / 60;
  return Number.isInteger(m) ? `${m} min` : `${m.toFixed(1)} min`;
}

/** 音量调节按钮：只发指令不读状态，因此不存在同步问题。 */function VolBtn({ onClick, label }: { onClick: () => void; label: string }) {
  return (
    <Focusable
      onActivate={onClick}
      style={{
        flex: 1, minWidth: 0, padding: "9px 0", borderRadius: RADIUS.sm, cursor: "pointer",
        display: "flex", alignItems: "center", justifyContent: "center",
        background: "rgba(255,255,255,0.07)", border: `1px solid ${COLORS.border}`,
        fontSize: 12, color: COLORS.text, whiteSpace: "nowrap",
      }}
    >
      {label}
    </Focusable>
  );
}
export function Speaker() {
  const { state, error, refresh } = useSpeaker();
  const [busy, setBusy] = useState(false);
  /**
   * 静音断开的滑杆草稿（v3.5.0）。
   *
   * 和全屏页的 SettingsTab 同样的理由：`SliderField` 只有 `onChange`，
   * 拖动过程中**每一格**都会触发一次。0~600 / 30 = 21 档，直接在这里
   * 调后端 + refresh 就是二十来次 RPC，每次 refresh 还要 fork 一堆命令。
   * 所以拖动只改本地草稿，停手 400ms 后才提交一次。
   */
  const [silenceDraft, setSilenceDraft] = useState<number | null>(null);
  const silenceTimer = useRef<any>(null);
  /** 复制诊断报告时防连点（report 要跑一遍完整 diagnose）。 */
  const [copying, setCopying] = useState(false);
  // ⚠️ 可见性由 `useSpeaker()` 内部统一管理（引用计数），
  //    这里**不要**再调 setPanelVisible —— 那会让计数减两次，
  //    导致全屏页还开着却被判为「不可见」而降频到 30 秒。
  // ---- 息屏（当音箱时省电 / 防烧屏）--------------------------------------
  //
  // ⚠️ 遮罩不在这里渲染。它挂成**全局组件**（见 index.tsx），
  //    因为 QAM 面板的 DOM 被 Steam 容器包着、容器带 transform，
  //    会让 position:fixed 的包含块退化，盖不住顶栏。
  //    这里只负责「按按钮 → 调后端 → 更新共享状态」。
  //
  // 注意：QAM 里**不需要**读 `dimmed` 状态 —— 遮罩是全局的，
  // 面板本身不因息屏而改变（息屏时 QAM 已被 CloseSideMenus 收起）。
  // 早期这里留了一个只写不读的 useState，是死代码。
  //
  // v3.4.1：原来的 `dimTimer` ref 已删除 —— 「该不该恢复」现在完全由后端
  // 按「有没有音频」判断，前端不再起定时器（那正是自动亮屏 bug 的来源）。
  /**
   * 卸载时「是否已经处于息屏状态」。
   *
   * ⚠️ 为什么需要它（真机隐患，必须修）
   * ---------------------------------
   * 早期卸载清理什么都不做，**从不调 `undimScreen()`**。
   * 而 `enterDim()` 第一步是 `Navigation.CloseSideMenus()` —— 它会让 QAM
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
  const enterDim = async () => {
    try {
      // ⚠️ 第一步：先关掉 QAM 侧边菜单，再让遮罩接管。
      //
      // 真机反馈「可以息屏，但是会显示一个 QAM 面板」—— 根因是
      // QAM 面板在**更高的合成层**，而遮罩挂在全局组件里，压不住它。
      // 光靠 z-index 或 UIComposition.Overlay 都不够，因为 QAM 是 Steam
      // 自己的 OverlayQAM 层。
      //
      // 正确做法是先把 QAM 收起来（`Navigation.CloseSideMenus()`，
      // MagicBlack 也是这么干的），这样屏幕上只剩游戏画面，
      // 遮罩就能完整盖住。用户想看插件面板时按 QAM 键，
      // 那时会触发输入 → 自动唤醒 → 遮罩消失。
      try {
        Navigation.CloseSideMenus();
      } catch {
        /* 老版本没有这个 API，忽略 */
      }
      const r: any = await api.dimScreen();
      // 通知全局遮罩显示，再更新本地按钮状态
      dimmedRef.current = true;
      setDimState(true);
      // ⚠️ v3.4.1：**不要**在这里起「到点自动恢复」的定时器。
      //
      // 旧版在这里 `setTimeout(exitDim, max_seconds * 1000)`，而
      // `max_seconds` 当时是 300（5 分钟）。结果是：即使音乐一直在放，
      // 5 分钟后前端也会主动把屏幕点亮 —— 真机反馈
      // 「点息屏后 5~10 分钟自己又亮了」正是它（和后端 guard 各触发一次）。
      //
      // 现在「该不该恢复」完全由后端决定：后端每 5 秒观测一次音频，
      // 还在放就一直息屏，停了 5 分钟才恢复。前端只负责响应状态。
      //
      // 前端**唯一**的兜底是组件卸载时恢复（见上面的 useEffect），
      // 那条路径和「息屏时长」无关，不会误伤。
      // ⚠️ 休眠抑制没拿到 ≠ 息屏失败。
      //
      // 屏幕已经关了、音乐还在放，只是「防自动挂起」没拿到（权限限制）。
      // 真机反馈（PR #1206, Jenomorph）：原来这里把 systemd-inhibit 的原始
      // 报错直接拼进去，用户看到 `access denied as requested` 完全不懂。
      // 后端现在把人话放在 `error` 里，原始文本放 `raw`（只给诊断页/日志）。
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
  //
  // 旧版只靠前端定时器恢复，后端那条路径（`dimsession._guard()`）恢复时
  // 前端完全不知道 —— 遮罩还挂着，但面板已经被后端点亮了。
  // 现在以**后端状态为准**：轮询到 `screen.dimmed` 变回 false 就撤掉遮罩。
  //
  // 注意：这里只同步遮罩，不再调 `undimScreen()`（后端已经恢复过了，
  // 重复调用虽幂等但会多跑一次 Gamescope 往返）。
  //
  // 「用户主动唤醒」走的是另一条路：`DimOverlay` 捕获任意输入后调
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
  const s = state?.settings || ({} as any);

  // 播放进度插值：后端最快 4 秒才给一次位置，这里按本地时钟平滑推进，
  // 否则进度条和歌词位置看起来是「一跳一跳」的（真机反馈「跟不上」）。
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
    } catch (e) {
      toaster.toast({ title: t("toast.failed"), body: errMsg(e) });
    } finally {
      setBusy(false);
    }
  };
  const toggleDiscoverable = async (on: boolean) => {
    await act(() => api.setDiscoverable(on), on ? t("qam.discoverable") : t("qam.notVisible"));
  };
  const toggleMute = () => {
    if (!state) return;
    const muted = !!state.volume?.muted;
    act(() => api.setMute(!muted), muted ? t("qam.unmute") : t("qam.mute"));
  };

  // ---- v3.5.0：把三个最常改的设置搬进 QAM -------------------------------
  //
  // 为什么搬这三个？
  // --------------
  // 真机使用下来，编码器 / 延迟档位 / 静音断开是**改得最频繁**的三项
  // （换手机、Wi-Fi 干扰、换耳机都会想调），而它们原来只能
  // QAM →「设备/设置」→ 全屏跳转 → 滚动找到 → 改 → 返回。
  // 在游戏里这一跳会把画面切走，代价远高于这三个控件的复杂度。
  //
  // 为什么是这三个而不是别的？
  // ------------------------
  // 它们都是「N 选一 / 单值」的小控件，在 415px 宽度里放得下。
  // 扫描配对、AutoEQ 粘贴、诊断日志需要宽屏和键盘，留在全屏页。
  const pickCodec = async (key: string) => {
    await act(async () => {
      const r = await api.setCodecPreset(key);
      toaster.toast({
        title: `${t("set.codec")}: ${t(`codec.${key}`)}`,
        body: r.active_profile ? t("set.codecCurrent", { codec: r.active_profile }) : "",
      });
      // WirePlumber 重启 + 重新协商要几秒，等一下再刷新才看得到新编码
      setTimeout(() => refresh(), 1500);
    });
  };
  const pickLatency = async (key: string) => {
    await act(async () => {
      await api.setLatencyProfile(key);
      toaster.toast({ title: t(`lat.${key}`), body: "" });
      setTimeout(() => refresh(), 1200);
    });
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
    if (silenceTimer.current) clearTimeout(silenceTimer.current);
    silenceTimer.current = setTimeout(() => {
      silenceTimer.current = null;
      setSilenceDraft(null);       // 提交后交还给后端真实值
      commitSilence(sec);
    }, 400);
  };
  useEffect(() => () => {
    if (silenceTimer.current) clearTimeout(silenceTimer.current);
  }, []);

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
  return (
    <PanelSection>
      {/* 状态摘要 */}
      <div style={{ display: "flex", alignItems: "center", gap: 10, padding: "2px 2px 8px" }}>
        <div style={{
          width: 38, height: 38, borderRadius: 19, display: "flex", alignItems: "center", justifyContent: "center",
          background: ad?.discoverable ? "rgba(76,154,255,0.18)" : "rgba(255,255,255,0.06)",
          color: ad?.discoverable ? COLORS.accent : COLORS.dim, flexShrink: 0,
        }}>
          <FaBluetooth size={17} />
        </div>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ fontSize: 14, fontWeight: 600, color: COLORS.text, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
            {ad ? ad.alias : t("plugin.name")}
          </div>
          <div style={{ display: "flex", gap: 6, marginTop: 4, flexWrap: "wrap" }}>
            {ad?.powered ? <Pill tone="ok">{t("qam.btOn")}</Pill> : <Pill tone="warn">{t("qam.btOff")}</Pill>}
            {ad?.discoverable ? <Pill tone="accent">{t("qam.discoverable")}</Pill> : <Pill>{t("qam.notVisible")}</Pill>}
            {connected.length > 0 && <Pill tone="ok">{t("qam.connectedCount", { n: connected.length })}</Pill>}
          </div>
        </div>
      </div>

      {error && <ErrorText text={error} />}

      {/* 主开关 */}
      <PanelSectionRow>
        <ToggleField
          label={t("qam.allowDiscover")}
          description={ad?.discoverable ? t("qam.allowDiscoverDescOn") : t("qam.allowDiscoverDescOff")}
          checked={!!ad?.discoverable}
          disabled={busy || !ad?.powered}
          onChange={toggleDiscoverable}
        />
      </PanelSectionRow>

      {/* 蓝牙本身关着时，给一个直接打开的入口 */}
      {ad && !ad.powered && (
        <>
          {/* rfkill 阻挡是最常见的原因，单独提示 */}
          {state?.rfkill?.found && (state.rfkill.soft || state.rfkill.hard) && (
            <div style={{
              margin: "6px 0", padding: "9px 11px", borderRadius: 8, fontSize: 12, lineHeight: 1.6,
              background: "rgba(236,65,65,0.10)", border: "1px solid rgba(236,65,65,0.28)",
              color: "#ffb3b3",
            }}>
              {state.rfkill.hard
                ? t("qam.rfkillHard")
                : t("qam.rfkillSoft")}
            </div>
          )}
          <PanelSectionRow>
            <ButtonItem
              layout="below"
              onClick={() => act(() => api.setPower(true), t("qam.btOn"))}
            >
              {t("qam.turnOnBt")}
            </ButtonItem>
          </PanelSectionRow>
          {state?.rfkill?.soft && !state.rfkill.hard && (
            <PanelSectionRow>
              <ButtonItem
                layout="below"
                onClick={() => act(() => api.unblockRfkill(), t("qam.unblockRfkill"))}
              >
                {t("qam.unblockRfkill")}
              </ButtonItem>
            </PanelSectionRow>
          )}
        </>
      )}

      {/* 已连接设备 */}
      {connected.length > 0 && (
        <div style={{ margin: "6px 0 2px" }}>
          {connected.map((d) => (
            <div key={d.mac} style={{
              display: "flex", alignItems: "center", gap: 10, padding: "8px 10px", marginBottom: 6,
              borderRadius: 9, background: "rgba(76,195,138,0.10)", border: "1px solid rgba(76,195,138,0.25)",
            }}>
              <div style={{ color: COLORS.ok, flexShrink: 0 }}>
                {(d.icon || "").includes("phone") ? <FaMobileAlt size={15} /> : <FaLaptop size={15} />}
              </div>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ fontSize: 13, color: COLORS.text, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                  {d.display || d.name}
                </div>
                <div style={{ fontSize: 11, color: COLORS.dim, marginTop: 1 }}>
                  {/* 只有真的在放歌时才说「正在播放」，否则说「已连接」——
                      早期无条件写「正在播放」，没放歌时是错误信息 */}
                  {state?.live ? t("qam.playingLabel") : t("qam.connectedLabel")}
                </div>
              </div>
              <Focusable
                onActivate={() => act(() => api.deviceAction(d.mac, "disconnect"), t("dev.disconnected") + " " + (d.display || d.name))}
                style={{ fontSize: 12, color: COLORS.sub, padding: "4px 9px", borderRadius: 7, background: "rgba(255,255,255,0.07)", cursor: "pointer", flexShrink: 0 }}
              >{t("qam.disconnect")}</Focusable>
            </div>
          ))}
        </div>
      )}

      {/* 已连接但 A2DP 还没就绪：显示「正在协商音频…」。
          这不是错误 —— 蓝牙连上后还要走 SDP / AVDTP / 建卡三步，
          常见 1~6 秒。以前界面只显示「已连接」，用户去电脑里找不到音箱
          就以为坏了。

          ⚠️ 但「暂停播放」不等于「还在协商」：暂停后 PipeWire 会回收
          空闲的 bluez_input 节点，部分手机还会降级 profile，ready 会掉回
          false。后端用 stale 标记这种「本会话成功出过声、现在只是没流」的
          情况，这里就不该再显示协商提示，否则用户会以为坏了。
          （真机反馈：PR #1206, nicholasyoannou） */}
      {connected.length > 0 && state?.a2dp && !state.a2dp.ready && !state.a2dp.stale && (
        <div style={{
          margin: "6px 0 2px", padding: "9px 11px", borderRadius: 8, fontSize: 12,
          lineHeight: 1.6, background: "rgba(76,154,255,0.10)",
          border: "1px solid rgba(76,154,255,0.28)", color: "#a8c8ff",
        }}>
          <div style={{ display: "flex", alignItems: "center", gap: 7 }}>
            <span style={{
              width: 6, height: 6, borderRadius: 3, background: COLORS.accent,
              animation: "btPulse 1.2s ease-in-out infinite",
            }} />
            {t("qam.negotiating")}
          </div>
          <div style={{ marginTop: 5, color: COLORS.dim, fontSize: 11 }}>
            {t("qam.negotiatingHint")}
          </div>
          <Focusable
            onActivate={() => act(async () => {
              const r = await api.fixA2dp(connected[0]?.mac);
              if (r.ok) {
                toaster.toast({ title: t("qam.a2dpFixed"), body: r.profile || "" });
              } else {
                toaster.toast({
                  title: t("qam.a2dpFixFailed"),
                  body: r.detail || r.reason || "",
                });
              }
            })}
            style={{
              marginTop: 7, padding: "7px 11px", borderRadius: 7, cursor: "pointer",
              display: "flex", alignItems: "center", justifyContent: "center",
              background: "rgba(76,154,255,0.18)", fontSize: 12, color: "#fff",
            }}
          >
            {t("qam.a2dpForce")}
          </Focusable>
        </div>
      )}

      {/* 正在播放：纯信息卡片。
          ⚠️ 这里**不再放音量按钮** —— 下面已经有一整排主音量调节，
          同一个面板里两套音量控件既重复又让人分不清哪个管什么。
          （真机反馈：「这个的音量控件和下边音量调节重复了」。）
          外部源的独立音量调节挪到全屏页的「设置」里，需要时再去调。 */}
      {state?.live && (
        <div style={{
          margin: "8px 0 2px", padding: "10px 12px", borderRadius: RADIUS.sm,
          background: TONES.accent.bg, border: `1px solid ${TONES.accent.border}`,
        }}>
          {/* 第一行：状态点 + 曲名 + 来源徽章 */}
          <div style={{ display: "flex", alignItems: "center", gap: SPACE.md, marginBottom: 6 }}>
            <span style={{
              width: 7, height: 7, borderRadius: RADIUS.full, background: COLORS.ok,
              flexShrink: 0,
              // 播放中常亮，暂停时变暗
              opacity: state.track?.status === "playing" ? 1 : 0.4,
            }} />
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{
                fontSize: FONT.small, color: COLORS.text, fontWeight: 600,
                whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis",
              }}>
                {state.track?.title || t("qam.playing", { name: state.live.name })}
              </div>
              <div style={{
                fontSize: FONT.caption, color: COLORS.sub, marginTop: 1,
                whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis",
              }}>
                {state.track?.artist
                  ? (state.track.album
                      ? `${state.track.artist} · ${state.track.album}`
                      : state.track.artist)
                  : state.live.name}
              </div>
            </div>
            <Pill tone="accent">
              {state.track?.status_label || t("qam.externalSource")}
            </Pill>
          </div>

          {/* 第二行：进度条 + 时间（有元数据才显示） */}
          {state.track && state.track.duration_ms > 0 && (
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
          )}

          {/* 没有元数据时给一句说明，避免卡片显得空 */}
          {(!state.track || state.track.duration_ms <= 0) && (
            <div style={{ fontSize: FONT.caption, color: COLORS.dim }}>
              {t("qam.noTrackInfo")}
            </div>
          )}
        </div>
      )}

      {/* 音量：不再显示滑杆。
          真机上 wpctl 读取一直失败，显示出来的数字是错的（滑杆在最右却显示 0%），
          与其显示错误数据，不如只保留「相对调节」按钮 —— 它们只发指令、不读状态，
          因此不存在同步问题。想看具体数值请用 Steam 自己的音量键或系统音量面板。 */}
      <div style={{ width: "100%", marginTop: 8 }}>
        <div style={{
          display: "flex", alignItems: "center", gap: 6, padding: "0 2px", marginBottom: 6,
          color: COLORS.sub, fontSize: 12,
        }}>
          {state?.volume?.muted ? <FaVolumeMute size={12} /> : <FaVolumeUp size={12} />}
          <span>{t("qam.volume")}</span>
          <span style={{ fontSize: 11, color: COLORS.dim, marginLeft: "auto" }}>
            {t("qam.volumeHint")}
          </span>
        </div>
        <Focusable flow-children="row" style={{ display: "flex", gap: 8 }}>
          <VolBtn onClick={() => act(() => api.stepVolume(-10))} label="−10%" />
          <VolBtn onClick={() => act(() => api.stepVolume(-5))} label="−5%" />
          <VolBtn onClick={toggleMute} label={state?.volume?.muted ? t("qam.unmute") : t("qam.mute")} />
          <VolBtn onClick={() => act(() => api.stepVolume(5))} label="+5%" />
          <VolBtn onClick={() => act(() => api.stepVolume(10))} label="+10%" />
        </Focusable>
      </div>

      {/* 声音小：直接设绝对音量，不依赖读取当前值 */}
      <div style={{ marginTop: 8 }}>
        <div style={{ fontSize: 12, color: COLORS.dim, marginBottom: 6, padding: "0 2px" }}>
          {t("qam.boostHint")}
        </div>
        <Focusable flow-children="row" style={{ display: "flex", gap: 8 }}>
          <VolBtn onClick={() => act(() => api.boostVolume(1.0), t("qam.boosted100"))} label="100%" />
          <VolBtn onClick={() => act(() => api.boostVolume(1.3), t("qam.boosted130"))} label="130%" />
          <VolBtn onClick={() => act(() => api.boostVolume(1.5), t("qam.boosted150"))} label="150%" />
          <VolBtn onClick={() => act(() => api.boostVolume(2.0), t("qam.boosted200"))} label="200%" />
        </Focusable>
      </div>

      {/* ---- v3.5.0：三个最常改的设置，直接放 QAM ------------------------
          编码器 / 延迟档位 / 静音断开。三者都是「N 选一」的小控件，
          415px 宽度放得下；而它们原来藏在「设备/设置」的一次全屏跳转后面，
          在游戏里那一跳会把画面切走。
          需要宽屏的（扫描配对、AutoEQ 粘贴、诊断日志）仍然留在全屏页。 */}
      {state && (
        <>
          <DropdownItem
            label={t("set.codec")}
            description={t("qam.codecDesc")}
            menuLabel={t("set.codec")}
            rgOptions={(state.quality?.presets || []).map((p) => ({
              data: p.key,
              label: t(p.label_key),
            }))}
            selectedOption={s.codec_preset || "balanced"}
            disabled={busy}
            onChange={(opt) => pickCodec(opt.data)}
          />

          <DropdownItem
            label={t("set.latency")}
            description={t("qam.latencyDesc")}
            menuLabel={t("set.latency")}
            rgOptions={(state.output?.latency_profiles || []).map((p) => ({
              data: p.key,
              label: `${t(p.label_key)} · ~${p.latency_ms}ms`,
            }))}
            selectedOption={s.latency_profile || "balanced"}
            disabled={busy}
            onChange={(opt) => pickLatency(opt.data)}
          />

          {/* 静音断开：滑杆。0 = 关闭，所以值要显式说明，不能只靠档位刻度。 */}
          <SliderField
            label={t("set.silence")}
            description={
              (silenceDraft ?? (s.silence_disconnect ?? 0)) > 0
                ? t("qam.silenceOn", { n: fmtSec(silenceDraft ?? (s.silence_disconnect ?? 0)) })
                : t("qam.silenceOffDesc")
            }
            value={silenceDraft ?? (s.silence_disconnect ?? 0)}
            min={0}
            max={600}
            step={30}
            showValue={false}
            onChange={(v) => { setSilenceDraft(v); scheduleSilence(v); }}
          />
        </>
      )}

      {connected.length === 0 && ad?.discoverable && (
        <div style={{ fontSize: 12, color: COLORS.dim, margin: "4px 4px 0", lineHeight: 1.6 }}>
          {t("qam.hintFind", { alias: ad.alias })}
        </div>
      )}

      {/* 息屏当音箱：背光归 0 省电、防烧屏。任何按键 / 触摸立即恢复。
          同时会拿一个 logind 抑制锁阻止系统自动休眠 —— 否则闲置计时器走完
          Deck 会整机睡下去，蓝牙链路跟着断（真机踩过这个坑）。 */}
      {state?.screen?.available && (
        <>
          <Focusable
            onActivate={enterDim}
            style={{
              marginTop: 8, padding: "10px 12px", borderRadius: RADIUS.sm, cursor: "pointer",
              display: "flex", alignItems: "center", justifyContent: "center", gap: 8,
              background: "rgba(255,255,255,0.06)", border: `1px solid ${COLORS.border}`,
              fontSize: 12, color: COLORS.text,
            }}
          >
            <FaMoon size={11} /> {t("qam.dimScreen")}
          </Focusable>
          <div style={{ fontSize: 11, color: COLORS.dim, margin: "5px 4px 0", lineHeight: 1.5 }}>
            {state.screen.inhibit_held
              ? t("qam.dimKeepAwake")
              : (state.screen.inhibit_available === false
                ? t("qam.inhibitFailedBody")
                : t("qam.dimScreenHint"))}
          </div>
          {/* v3.4.0：区分「真关屏」与「只是调暗」——两者省电效果差很多 */}
          {state.screen.dimmed && (
            <div style={{ fontSize: 11, color: COLORS.dim, margin: "3px 4px 0", lineHeight: 1.5 }}>
              {state.screen.panel_off ? t("qam.panelOff") : t("qam.panelDimOnly")}
            </div>
          )}
        </>
      )}

      {/* 背光只变暗（bl_power 是 root 只读）时，给一键修复入口 */}

      {/* v3.5.0：复制诊断报告。
          审核者担心用户没法自己排查（#1206），而全屏页那个按钮
          要先跳一次页面才够得着。报问题时用户通常正卡在游戏里，
          所以这里放一个直达入口。 */}
      <PanelSectionRow>
        <ButtonItem layout="below" onClick={copyReport} disabled={copying}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "center", gap: 8 }}>
            <FaCopy size={11} /> {copying ? t("qam.copyingReport") : t("qam.copyReport")}
          </div>
        </ButtonItem>
      </PanelSectionRow>

      <PanelSectionRow>
        <ButtonItem layout="below" onClick={() => Navigation.Navigate(ROUTE)}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "center", gap: 8 }}>
            <FaCog size={12} /> {t("qam.manage")}
          </div>
        </ButtonItem>
      </PanelSectionRow>

      {/* 版本号 + 构建时间。
          排查「装了新版还报旧错」时，这行是唯一可靠的判断依据 ——
          如果这里显示的不是最新版本，说明装的是旧包或 CEF 缓存了旧 index.js，
          而不是代码没修好。 */}
      {versionLabel() && (
        <div style={{
          fontSize: 11, color: COLORS.dim, textAlign: "center",
          marginTop: 6, letterSpacing: 0.3, userSelect: "text",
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
