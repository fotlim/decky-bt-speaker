/**
 * QAM 分页：电源 —— 息屏当音箱、静音断开。
 *
 * 把「息屏」和「静音断开」放同一页是因为它们回答同一个问题：
 * **不用的时候怎么省电 / 怎么收尾**。用户想到「省电」会来这一页，
 * 而不是去「音质」里找。
 *
 * 息屏按钮的遮罩**不在这里渲染** —— 它挂在全局组件上（index.tsx），
 * 因为 QAM 的 DOM 被 Steam 容器包着且带 transform，
 * position:fixed 会退化成相对容器，盖不住顶栏。这里只负责调后端。
 */
import { Focusable, SliderField } from "@decky/ui";
import type { SpeakerStatus } from "../../types";
import { COLORS, RADIUS, FONT, SPACE } from "../../theme";
import { t } from "../../i18n";
import { FaMoon } from "react-icons/fa";
import { QamSection } from "./parts";

/** 秒数说成人话：`5 min` / `90 s`（与 Speaker.tsx 里同一套规则）。 */
function fmtSec(sec: number): string {
  if (sec <= 0) return "0";
  if (sec < 60) return `${Math.round(sec)}s`;
  const m = sec / 60;
  return Number.isInteger(m) ? `${m} min` : `${m.toFixed(1)} min`;
}

export function QamPower({
  state, enterDim, silenceDraft, onSilenceChange,
}: {
  state: SpeakerStatus;
  enterDim: () => void;
  /** 滑杆拖动中的草稿；null = 用后端真实值 */
  silenceDraft: number | null;
  onSilenceChange: (sec: number) => void;
}) {
  const s = state.settings || ({} as any);
  const silenceVal = silenceDraft ?? (s.silence_disconnect ?? 0);
  const screen = state.screen;

  return (
    <>
      {/* ---- 息屏 ----
          ⚠️ v3.8.1：原来标题和按钮文字都用 `qam.dimScreen`，
          界面上就是「息屏当音箱（继续播放）」连着显示两遍 ——
          截图里一眼可见的重复。标题改成 `qam.dimSection`。 */}
      <QamSection label={t("qam.dimSection")}>
        {screen?.available ? (
          <>
            <Focusable
              onActivate={enterDim}
              style={{
                display: "flex", alignItems: "center", justifyContent: "center", gap: 6,
                padding: "9px 10px", borderRadius: RADIUS.sm, cursor: "pointer",
                background: COLORS.surface, borderLeft: `2px solid ${COLORS.accent}`,
                fontSize: FONT.small, color: COLORS.text,
              }}
            >
              <FaMoon size={10} /> {t("qam.dimScreen")}
            </Focusable>
            <div style={{
              fontSize: FONT.caption, color: COLORS.dim, margin: "5px 2px 0", lineHeight: 1.5,
            }}>
              {screen.inhibit_held
                ? t("qam.dimKeepAwake")
                : (screen.inhibit_available === false
                  ? t("qam.inhibitFailedBody")
                  : t("qam.dimScreenHint"))}
            </div>
            {/* 区分「真关屏」与「只是调暗」—— 两者省电效果差很多 */}
            {screen.dimmed && (
              <div style={{
                fontSize: FONT.caption, color: COLORS.dim, margin: "3px 2px 0", lineHeight: 1.5,
              }}>
                {screen.panel_off ? t("qam.panelOff") : t("qam.panelDimOnly")}
              </div>
            )}
          </>
        ) : (
          <div style={{
            fontSize: FONT.caption, color: COLORS.dim, margin: "2px", lineHeight: 1.6,
          }}>
            {t("qam.noScreenControl")}
          </div>
        )}
      </QamSection>

      {/* ---- 静音断开 ---- */}
      <div style={{ marginTop: SPACE.sm }}>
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
          // ⚠️ SliderField 只有 onChange，拖动时每一格都触发一次
          //    （0~600 / 30 = 21 档）。父组件负责防抖，这里只上报。
          onChange={onSilenceChange}
        />
      </div>
    </>
  );
}
