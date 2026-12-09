/**
 * QAM 分页：更多 —— 高级设置与诊断。
 *
 * ⚠️ v3.8.0：全屏页已删除，原来「设置」和「诊断」两个 Tab 的内容并入这里。
 *
 * 怎么把原来一整页设置塞进 QAM？
 * ----------------------------
 * 用**分组折叠**。这些都是一次性配置或排查工具，不是日常操作：
 *
 *   行为开关   → 默认展开（三个开关，最常用）
 *   音频优化   → 折叠（音箱优化、多输出）
 *   高级       → 折叠（音频焦点、配对 agent、抖动排查）
 *   诊断       → 折叠（自检、报告、日志）
 *
 * 默认全部折叠的话，用户永远不知道下面有什么；全部展开又会变成
 * 一条长滚动。所以只把「行为开关」留在展开态。
 */
import { useState } from "react";
import { Focusable, SliderField, ToggleField } from "@decky/ui";
import { toaster } from "@decky/api";
import { api } from "../../backend";
import type { SpeakerStatus } from "../../types";
import { COLORS, RADIUS, FONT, SPACE } from "../../theme";
import { errMsg } from "../../components";
import { t } from "../../i18n";
import { FaChevronDown, FaChevronRight, FaCopy, FaSync } from "react-icons/fa";
import { QamBtn } from "./parts";
import { QamDiag } from "./QamDiag";

/** 秒数说成人话：`5 min` / `90 s`（与 QamPower 里同一套规则）。 */
function fmtSec(sec: number): string {
  if (sec <= 0) return "0";
  if (sec < 60) return `${Math.round(sec)}s`;
  const m = sec / 60;
  return Number.isInteger(m) ? `${m} min` : `${m.toFixed(1)} min`;
}

export function QamMore({
  state, act, refresh, copying, onCopyReport,
  silenceDraft, onSilenceChange,
}: {
  state: SpeakerStatus;
  act: (fn: () => Promise<any>, okMsg?: string) => Promise<void>;
  refresh: () => void;
  copying: boolean;
  onCopyReport: () => void;
  /** 滑杆拖动中的草稿；null = 用后端真实值 */
  silenceDraft?: number | null;
  onSilenceChange?: (sec: number) => void;
}) {
  const s = state.settings || ({} as any);
  const [openAudio, setOpenAudio] = useState(false);
  const [openAdv, setOpenAdv] = useState(false);
  const [openDiag, setOpenDiag] = useState(false);

  const save = async (key: string, value: boolean | number | string, label: string) => {
    try {
      await api.setSetting(key, value);
      toaster.toast({ title: label, body: "" });
      refresh();
    } catch (e) {
      toaster.toast({ title: t("toast.saveFailed"), body: errMsg(e) });
    }
  };

  const silenceVal = silenceDraft ?? (s.silence_disconnect ?? 0);

  return (
    <>
      {/* ---- 行为开关（默认展开）---- */}
      <ToggleField
        label={t("set.autoStart")}
        description={t("set.autoStartDesc")}
        checked={!!s.auto_start}
        onChange={(v) => save("auto_start", v, t("common.ok"))}
      />
      <ToggleField
        label={t("set.keepAlive")}
        description={t("set.keepAliveDesc")}
        checked={!!s.keep_alive}
        onChange={(v) => save("keep_alive", v, t("common.ok"))}
      />
      <ToggleField
        label={t("set.resume")}
        description={
          state.power?.watching
            ? t("set.resumeDescOn", { backend: state.power.backend })
            : t("set.resumeDescOff")
        }
        checked={!!s.resume_restore}
        onChange={(v) => save("resume_restore", v, t("common.ok"))}
      />
      {/* ⚠️ v3.9.0：静音断开从「电源」页移到这里。
          它是**配置项**（设一次就不动），不是每次使用都会碰的操作 ——
          而息屏是日常动作，所以两者分开：息屏提到播放页快捷栏，
          静音断开留在配置区。 */}
      {onSilenceChange && (
        <SliderField
          label={t("set.silence")}
          description={
            silenceVal > 0
              ? t("qam.silenceOn", { n: fmtSec(silenceVal) })
              : t("qam.silenceOffDesc")
          }
          value={silenceVal}
          min={0}
          max={600}
          step={30}
          showValue={false}
          onChange={onSilenceChange}
        />
      )}

      {/* ---- 音频优化（折叠）---- */}
      <Fold
        title={t("qam.audioOpt")}
        summary={t("qam.audioOptSummary")}
        open={openAudio}
        onToggle={() => setOpenAudio(!openAudio)}
      >
        {/* 音箱优化：写 WirePlumber 配置，一次性 */}
        <ToggleField
          label={t("set.audioTuningLabel")}
          description={t("set.audioTuningDesc")}
          checked={!!state.tuning?.installed}
          onChange={async (v) => {
            await act(async () => {
              if (v) {
                await api.applyTuning();
                toaster.toast({ title: t("set.tuningOn"), body: "" });
              } else {
                await api.removeTuning();
                toaster.toast({ title: t("set.tuningOff"), body: "" });
              }
              refresh();
            });
          }}
        />
        {/* 多输出同步 */}
        <ToggleField
          label={t("set.multiOutput")}
          description={t("set.multiOutputDesc")}
          checked={!!s.multi_output}
          onChange={async (v) => {
            await act(async () => {
              await api.setMultiOutput(v);
              toaster.toast({ title: v ? t("set.multiOn") : t("set.multiOff"), body: "" });
              setTimeout(refresh, 1500);
            });
          }}
        />
        <div style={{ fontSize: FONT.caption, color: COLORS.dim, margin: "4px 2px", lineHeight: 1.5 }}>
          {t("set.outputsNow")}{" "}
          {(state.output?.sinks || []).map((k) => k.name).join(" · ") || t("common.reading")}
        </div>

        {/* 音量归一化：手机换歌时音量忽大忽小，这里记一个基线来判断跳变。
            ⚠️ v3.8.0：全屏页删除时这个功能一度丢了入口（后端 RPC 还在，
            但没有任何界面能调）—— 补回来。 */}
        <div style={{ marginTop: SPACE.md }}>
          <div style={{ fontSize: FONT.small, color: COLORS.text, marginBottom: 3 }}>
            {t("set.normalize")}
          </div>
          <div style={{ fontSize: FONT.caption, color: COLORS.dim, marginBottom: 5, lineHeight: 1.5 }}>
            {t("set.normalizeHint", {
              base: state.normalize?.baseline != null
                ? Math.round(state.normalize.baseline * 100) + "%"
                : t("set.normUnset"),
            })}
            {state.normalize?.jumps ? t("set.normJumps", { n: state.normalize.jumps }) : ""}
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
            <QamBtn
              onClick={async () => {
                await act(async () => {
                  await api.setVolumeBaseline(state.live?.volume ?? state.volume?.volume ?? 0);
                  toaster.toast({ title: t("set.setBaseline"), body: "" });
                  refresh();
                });
              }}
            >
              {t("set.setBaseline")}
            </QamBtn>
            <QamBtn
              onClick={async () => {
                await act(async () => {
                  await api.resetVolumeBaseline();
                  toaster.toast({ title: t("set.resetBaseline"), body: "" });
                  refresh();
                });
              }}
            >
              {t("set.resetBaseline")}
            </QamBtn>
          </div>
        </div>
      </Fold>

      {/* ---- 高级（折叠）---- */}
      <Fold
        title={t("qam.advanced")}
        summary={t("qam.advancedSummary")}
        open={openAdv}
        onToggle={() => setOpenAdv(!openAdv)}
      >
        {/* 音频焦点 */}
        <div style={{ fontSize: FONT.small, color: COLORS.text, marginBottom: 4 }}>
          {t("set.focus")}
        </div>
        <div style={{ fontSize: FONT.caption, color: COLORS.dim, marginBottom: 5, lineHeight: 1.5 }}>
          {t("set.focusHint")}
        </div>
        <div style={{ display: "flex", flexDirection: "column", gap: 3 }}>
          {([
            ["receiver_first", "set.focusReceiver", "set.focusReceiverDesc"],
            ["coexist", "set.focusCoexist", "set.focusCoexistDesc"],
            ["manual", "set.focusManual", "set.focusManualDesc"],
          ] as const).map(([key, labelKey, descKey]) => {
            const active = (s.focus_mode || "coexist") === key;
            return (
              <Focusable
                key={key}
                onActivate={async () => {
                  try {
                    const r = await api.setFocusMode(key);
                    toaster.toast({
                      title: t(labelKey),
                      body: r.applied && r.applied.length ? r.applied.join("、") : "",
                    });
                    refresh();
                  } catch (e) {
                    toaster.toast({ title: t("toast.switchFailed"), body: errMsg(e) });
                  }
                }}
                style={{
                  padding: "7px 9px", borderRadius: RADIUS.sm, cursor: "pointer",
                  background: COLORS.surface,
                  borderLeft: `2px solid ${active ? COLORS.accent : "transparent"}`,
                }}
              >
                <div style={{
                  fontSize: FONT.small, color: active ? COLORS.text : COLORS.sub,
                  fontWeight: active ? 600 : 400,
                }}>
                  {t(labelKey)}
                </div>
                <div style={{ fontSize: FONT.caption, color: COLORS.dim, marginTop: 2, lineHeight: 1.4 }}>
                  {t(descKey)}
                </div>
              </Focusable>
            );
          })}
        </div>

        {/* 配对 agent */}
        <div style={{ marginTop: SPACE.md }}>
          <div style={{ display: "flex", alignItems: "center", gap: 7, marginBottom: 5 }}>
            <span style={{
              width: 6, height: 6, borderRadius: RADIUS.full, flexShrink: 0,
              background: state.agent_registered ? COLORS.ok : COLORS.accentWarm,
            }} />
            <span style={{ flex: 1, fontSize: FONT.caption, color: COLORS.sub }}>
              {state.agent_registered
                ? t("set.agentReady")
                : state.agent ? t("set.agentRunning") : t("set.agentDown")}
            </span>
          </div>
          <QamBtn
            onClick={async () => {
              await act(async () => {
                const r = await api.restartAgent();
                toaster.toast({
                  title: t("set.restartAgent"),
                  body: r.registered ? t("set.agentReady") : t("set.agentDown"),
                });
                refresh();
              });
            }}
          >
            <FaSync size={9} /> {t("set.restartAgent")}
          </QamBtn>
        </div>

        {/* 抖动排查 */}
        <div style={{ marginTop: SPACE.md }}>
          <div style={{ fontSize: FONT.small, color: COLORS.text, marginBottom: 4 }}>
            {t("set.stutter")}
          </div>
          {/* 2.4GHz 干扰是蓝牙卡顿的头号原因，直接显示出来 */}
          {state.wifi && state.wifi.risk === "high" && (
            <div style={{
              padding: "7px 9px", borderRadius: RADIUS.sm, marginBottom: 5,
              fontSize: FONT.caption, lineHeight: 1.5,
              background: COLORS.surface, borderLeft: `2px solid ${COLORS.accentWarm}`,
              color: "#e8a5a1",
            }}>
              <b>⚠️ {t("set.stutterWifi")}</b>
              <br />
              {state.wifi.wifi_24g.map((w) =>
                `${w.ssid || w.interface} (ch ${w.channel})`).join(" / ")}
            </div>
          )}
          <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
            <QamBtn
              onClick={async () => {
                await act(async () => {
                  const r = await api.fixStutter();
                  toaster.toast({
                    title: t("set.fixStutter"),
                    body: (r.applied || []).join("、"),
                  });
                  setTimeout(refresh, 1500);
                });
              }}
            >
              {t("set.fixStutter")}
            </QamBtn>
            <QamBtn
              onClick={async () => {
                await act(async () => {
                  const r = await api.diagnoseStutter();
                  const lines: string[] = [];
                  if (r.too_slow?.count > 0) {
                    lines.push(t("set.tooSlow", { n: r.too_slow.count }));
                  } else if (r.too_slow?.checked) {
                    lines.push(t("set.noTooSlow"));
                  }
                  if (r.codec) lines.push(t("set.codecCurrent", { codec: r.codec }));
                  if (r.wifi?.advice) lines.push(r.wifi.advice);
                  toaster.toast({
                    title: t("set.diagStutter"),
                    body: lines.join("; ").slice(0, 260) || t("common.none"),
                  });
                });
              }}
            >
              {t("set.diagStutter")}
            </QamBtn>
          </div>
        </div>
      </Fold>

      {/* ---- 诊断（折叠）---- */}
      <Fold
        title={t("tab.diag")}
        summary={t("qam.diagSummary")}
        open={openDiag}
        onToggle={() => setOpenDiag(!openDiag)}
      >
        <div style={{ marginBottom: 6 }}>
          <QamBtn onClick={onCopyReport} disabled={copying}>
            <FaCopy size={9} /> {copying ? t("qam.copyingReport") : t("qam.copyReport")}
          </QamBtn>
        </div>
        <QamDiag />
      </Fold>

      {/* ---- 版本信息 ---- */}
      <div style={{
        fontSize: FONT.caption, color: COLORS.dim,
        margin: `${SPACE.md}px 2px 0`, lineHeight: 1.6,
      }}>
        {state.versions && (
          <div>
            PipeWire {state.versions.pipewire || "?"} · WirePlumber{" "}
            {state.versions.wireplumber || "?"} · BlueZ {state.versions.bluez || "?"}
          </div>
        )}
      </div>
    </>
  );
}

/**
 * 折叠分组。
 *
 * ⚠️ v3.8.1（截图反馈）：原来只有一个「>」和标题，用户不知道里面有什么、
 * 也不知道该不该点。现在加一行**内容摘要**（收起时显示），
 * 让人一眼能判断要不要展开。
 */
function Fold({
  title, summary, open, onToggle, children,
}: {
  title: string;
  /** 收起时显示的内容摘要 —— 让用户知道点开有什么 */
  summary?: string;
  open: boolean;
  onToggle: () => void;
  children: any;
}) {
  return (
    <div style={{ marginBottom: SPACE.sm }}>
      <Focusable
        onActivate={onToggle}
        style={{
          display: "flex", alignItems: "center", gap: 6,
          padding: "8px 9px", borderRadius: RADIUS.sm, cursor: "pointer",
          background: open ? COLORS.surfaceHover : COLORS.surface, marginTop: 6,
          borderLeft: `2px solid ${open ? COLORS.accent : "transparent"}`,
        }}
      >
        <span style={{ color: COLORS.dim, flexShrink: 0 }}>
          {open ? <FaChevronDown size={8} /> : <FaChevronRight size={8} />}
        </span>
        <span style={{ flex: 1, minWidth: 0 }}>
          <span style={{
            display: "block", fontSize: FONT.small, fontWeight: 600, color: COLORS.text,
          }}>
            {title}
          </span>
          {/* 摘要只在收起时显示 —— 展开后内容自己会说话，摘要就是噪音 */}
          {!open && summary && (
            <span style={{
              display: "block", fontSize: FONT.caption, color: COLORS.dim, marginTop: 1,
            }}>
              {summary}
            </span>
          )}
        </span>
      </Focusable>
      {open && <div style={{ padding: "6px 0 0" }}>{children}</div>}
    </div>
  );
}
