/**
 * QAM 分页：音质 —— 编码器、延迟档位、均衡器预设、AutoEQ 导入。
 *
 * ⚠️ v3.8.0：全屏页已删除，AutoEQ 曲线导入搬到这里。
 *
 * 为什么粘贴框能放进 QAM？
 * ----------------------
 * 原来认为多行 textarea 必须宽屏，所以留在全屏页。实际上：
 *   - textarea 是**竖向**长的，宽度需求不高（QAM 的 415px 够用）
 *   - 粘贴是「一次性动作」，收起状态只占一行按钮
 * 所以改成折叠式：默认收起，点「粘贴曲线」才展开。
 * 这样既不占日常空间，又不牺牲功能。
 */
import { useRef, useState } from "react";
import { Focusable } from "@decky/ui";
import { toaster } from "@decky/api";
import { api } from "../../backend";
import type { SpeakerStatus, CodecPreset, LatencyProfile, EqPreset } from "../../types";
import { COLORS, RADIUS, FONT, SPACE } from "../../theme";
import { errMsg } from "../../components";
import { t } from "../../i18n";
import { QamOptionRows } from "./QamTabs";
import { QamSection, QamBtn } from "./parts";

export function QamAudio({
  state, busy, act, refresh,
}: {
  state: SpeakerStatus;
  busy: boolean;
  act: (fn: () => Promise<any>, okMsg?: string) => Promise<void>;
  refresh: () => void;
}) {
  const s = state.settings || ({} as any);
  const presets: CodecPreset[] = state.quality?.presets || [];
  const latencies: LatencyProfile[] = state.output?.latency_profiles || [];
  const eqPresets: EqPreset[] = state.eq?.presets || [];

  const pickCodec = async (key: string) => {
    await act(async () => {
      const r = await api.setCodecPreset(key);
      // ⚠️ v3.9.1 真机缺陷：重启 WirePlumber 会摧毁 A2DP transport。
      //
      // 后端会尝试自动重建，但对端（手机）拒绝时无法自救：
      //
      //     org.bluez.Error.Failed br-connection-create-socket
      //
      // 这时必须**明确告诉用户**去手机侧重新连接。
      // 否则用户只看到「音质切成了但没声音」，
      // 以为插件坏了 —— 而且试什么都没用（因为拒绝来自手机）。
      if (r.a2dp_lost) {
        toaster.toast({
          title: t("set.codec"),
          body: t("set.codecA2dpLost"),
          duration: 8000,
        });
      } else {
        toaster.toast({
          title: `${t("set.codec")}: ${t(`codec.${key}`)}`,
          body: r.active_profile ? t("set.codecCurrent", { codec: r.active_profile }) : "",
        });
      }
      // WirePlumber 重启 + 重新协商要几秒
      setTimeout(refresh, 1500);
    });
  };
  const pickLatency = async (key: string) => {
    await act(async () => {
      await api.setLatencyProfile(key);
      toaster.toast({ title: t(`lat.${key}`), body: "" });
      setTimeout(refresh, 1200);
    });
  };
  const pickEq = async (key: string) => {
    await act(async () => {
      await api.setEqPreset(key);
      toaster.toast({ title: t("eq.applied"), body: t("eq.appliedBody") });
      setTimeout(refresh, 1500);
    });
  };

  return (
    <>
      {/* ⚠️ v3.8.1（截图反馈）：音质页原来三段都用完整描述
          （编码器 3 项 × 2 行 + 延迟 3 项 × 2 行 + 均衡器 5 项 × 2 行），
          总高度超过 QAM 视口，延迟档位被截在屏幕外 —— 用户得滚很久。

          现在只给**当前选中项**显示描述，其余选项只显示名称：
            - 收起时能一眼看完所有选项
            - 选中项的描述仍然在，不影响理解
          这是「可扫描性」优先于「信息完整」的取舍：描述是辅助，
          而看得到有哪些选项才是首要的。 */}
      <QamSection label={t("set.codec")} hint={t("qam.codecDesc")}>
        <QamOptionRows
          options={presets.map((p) => ({
            key: p.key,
            label: t(p.label_key),
            desc: t(p.desc_key),
          }))}
          value={s.codec_preset || "balanced"}
          onPick={pickCodec}
          disabled={busy}
          compact
        />
      </QamSection>

      <QamSection label={t("set.latency")} hint={t("qam.latencyDesc")}>
        <QamOptionRows
          options={latencies.map((p) => ({
            key: p.key,
            label: `${t(p.label_key)} · ~${p.latency_ms}ms`,
            desc: t(p.desc_key),
          }))}
          value={s.latency_profile || "balanced"}
          onPick={pickLatency}
          disabled={busy}
          compact
        />
      </QamSection>

      <QamSection label={t("eq.presets")} hint={t("qam.eqDesc")}>
        <QamOptionRows
          options={[
            ...eqPresets.map((p) => ({
              key: p.key,
              label: t(p.label_key),
              desc: t(p.desc_key),
              // v3.9.0：迷你频响曲线。数据来自后端（`eq.preset_list()` 的
              // `curve` 字段），不在前端硬编码 —— 否则改 EQ 会忘了改图。
              curve: p.curve,
            })),
            // 自定义曲线（AutoEQ 导入的）不在预设列表里，单独给一项。
            // 它的曲线形状运行时才知道，由后端从解析出的 filters 提供。
            ...(state.eq?.preset === "custom"
              ? [{
                  key: "custom",
                  label: t("eq.custom"),
                  desc: t("eq.customActive"),
                  curve: state.eq?.custom_curve,
                }]
              : []),
          ]}
          value={state.eq?.preset || "flat"}
          onPick={pickEq}
          disabled={busy}
          compact
        />
        {/* AutoEQ 导入：折叠式，不占日常空间 */}
        <EqImport busy={busy} refresh={refresh} installed={!!state.eq?.installed} />
      </QamSection>

      {/* 当前实际生效的编码器 —— 预设是「期望」，这里才是「现实」，
          两者可能不一致（对端不支持时协商会降级），所以单独显示。

          v3.9.0 补上三样后端早就算好、但前端一直没显示的东西：
            - state：idle / pending / active。`active` 是「音频链路真的
              在传流」的权威判据 —— 比看进度条动不动更早、更准
            - volume_pct：音源（手机侧）音量。Deck 自己的音量条管不到
              这个，两边音量是独立的，用户经常以为是插件的问题
            - source：数据来自信号缓存还是 D-Bus 直读。只在诊断页显示，
              这里不占空间

          为什么都挤在一行：415px 宽度里，这三样都是「瞄一眼」级别的
          信息，各占一行会把下面的 EQ 预设挤下去。 */}
      {state.codec?.codec && (
        <div style={{
          fontSize: FONT.caption, color: COLORS.dim,
          margin: `${SPACE.sm}px 2px 0`, lineHeight: 1.6,
        }}>
          {t("set.codecActive")}:{" "}
          <span style={{ color: COLORS.sub }}>{state.codec.codec}</span>
          {state.codec.profile ? ` · ${state.codec.profile}` : ""}
          {codecStateLabel(state.codec.state) && (
            <span style={{ color: state.codec.active ? COLORS.ok : COLORS.dim }}>
              {" · "}{codecStateLabel(state.codec.state)}
            </span>
          )}
          {typeof state.codec.volume_pct === "number" && (
            <span>
              {" · "}{t("codec.volume")}{" "}
              <span style={{ color: COLORS.sub }}>{state.codec.volume_pct}%</span>
            </span>
          )}
        </div>
      )}
    </>
  );
}

// ---------------------------------------------------------------------------
// 编码器状态标签
// ---------------------------------------------------------------------------

/**
 * 把 transport 的 `state` 翻成人话。
 *
 * 为什么要显示这个：`codec` 只说明「协商出了什么编码器」，不说明
 * 「现在有没有在传流」。对端暂停时编码器还是那个编码器，但
 * `state` 会从 `active` 掉到 `idle` —— 这两个信息回答的是不同的问题，
 * 混在一起会让用户以为「编码器显示 SBC，所以应该正在出声」。
 *
 * 未知值返回空字符串（不显示），而不是原样吐出来 ——
 * 上游哪天加了新状态，界面不该冒出一个英文单词。
 */
function codecStateLabel(state?: string): string {
  if (state === "active") return t("codec.stateActive");
  if (state === "idle") return t("codec.stateIdle");
  if (state === "pending") return t("codec.statePending");
  return "";
}

// ---------------------------------------------------------------------------
// AutoEQ 曲线导入（折叠）
// ---------------------------------------------------------------------------
function EqImport({
  busy, refresh, installed,
}: {
  busy: boolean;
  refresh: () => void;
  installed: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [importing, setImporting] = useState(false);
  const ref = useRef<HTMLTextAreaElement | null>(null);

  const doImport = async () => {
    if (!text.trim() || importing) return;
    setImporting(true);
    try {
      const r = await api.importAutoeq(text);
      toaster.toast({
        title: t("eq.imported", { n: r.bands }),
        body: r.skipped ? t("eq.skipped", { n: r.skipped }) : "",
      });
      setOpen(false);
      setText("");
      setTimeout(refresh, 1500);
    } catch (e) {
      toaster.toast({ title: t("toast.failed"), body: errMsg(e) });
    } finally {
      setImporting(false);
    }
  };

  const removeEq = async () => {
    try {
      await api.removeEq();
      toaster.toast({ title: t("eq.removeEq"), body: "" });
      setTimeout(refresh, 1500);
    } catch (e) {
      toaster.toast({ title: t("toast.failed"), body: errMsg(e) });
    }
  };

  return (
    <>
      <div style={{ display: "flex", flexDirection: "column", gap: 4, marginTop: 6 }}>
        <QamBtn onClick={() => setOpen(!open)} disabled={busy}>
          {open ? t("eq.collapse") : t("eq.paste")}
        </QamBtn>
        {installed && (
          <QamBtn onClick={removeEq} disabled={busy}>
            {t("eq.removeEq")}
          </QamBtn>
        )}
      </div>

      {open && (
        <div style={{ marginTop: 6 }}>
          {/* ⚠️ 必须包 Focusable：裸 `<textarea>` 在手柄焦点树里选不中，
              这个功能在游戏模式下就等于不存在。 */}
          <Focusable onActivate={() => { try { ref.current?.focus(); } catch { /* 忽略 */ } }}>
            <textarea
              ref={ref}
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder={"Preamp: -6.8 dB\nFilter 1: ON PK Fc 21 Hz Gain 6.7 dB Q 1.100"}
              style={{
                width: "100%", minHeight: 88, boxSizing: "border-box",
                padding: 8, borderRadius: RADIUS.sm,
                fontSize: FONT.caption, color: COLORS.text, fontFamily: "monospace",
                background: COLORS.bg, border: `1px solid ${COLORS.border}`,
                outline: "none", resize: "vertical", lineHeight: 1.5,
              }}
            />
          </Focusable>
          <div style={{ marginTop: 4 }}>
            <QamBtn onClick={doImport} disabled={importing || !text.trim()}>
              {importing ? t("eq.importing") : t("eq.applyImport")}
            </QamBtn>
          </div>
        </div>
      )}
    </>
  );
}
