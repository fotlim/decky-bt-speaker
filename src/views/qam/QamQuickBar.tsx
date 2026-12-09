/**
 * 播放页顶部的**快捷操作栏**（v3.9.0）。
 *
 * ## 为什么把它挪到播放页
 *
 * 原来「息屏」独占一个「电源」分页，而那页只有 104 行、两个控件。
 * 结果是：
 *   - 顶部导航占 5 个格子，在 415px 里每个只有 ~70px，标签挤
 *   - 日常流程「连手机 → 放歌 → 关屏」要切两次页
 *
 * 息屏是**每次使用都会碰**的操作（当音箱用的核心场景就是关屏省电），
 * 不该藏在第三个分页里。所以提到播放页顶部做成紧凑快捷栏。
 *
 * 「静音自动断开」是配置项而非日常操作，移到「更多」页。
 *
 * ## 为什么不是 ToggleField
 *
 * 这里要的是**动作**（点一下执行），不是开关状态。`ToggleField` 会
 * 渲染一个开关并把 checked 绑到某个状态上，语义不对 —— 息屏是一次性
 * 动作，执行完屏幕就黑了，没有「开/关」两个稳定状态可绑。
 */
import { Focusable } from "@decky/ui";
import { COLORS, RADIUS, FONT } from "../../theme";
import { t } from "../../i18n";
import { FaMoon, FaBluetooth } from "react-icons/fa";

/** 快捷按钮：图标 + 短文字，一行放两个。 */
function QuickBtn({
  onClick, icon, label, tone = "normal", disabled = false, title,
}: {
  onClick: () => void;
  icon: React.ReactNode;
  label: string;
  tone?: "normal" | "accent";
  disabled?: boolean;
  title?: string;
}) {
  const accent = tone === "accent";
  return (
    <Focusable
      data-bt-row
      onActivate={() => { if (!disabled) onClick(); }}
      style={{
        flex: 1, minWidth: 0,
        display: "flex", alignItems: "center", justifyContent: "center", gap: 5,
        padding: "8px 6px",
        borderRadius: RADIUS.sm,
        background: accent ? COLORS.surfaceActive : COLORS.surface,
        borderLeft: `2px solid ${accent ? COLORS.accent : "transparent"}`,
        color: disabled ? COLORS.dim : (accent ? COLORS.text : COLORS.sub),
        fontSize: FONT.small,
        cursor: disabled ? "default" : "pointer",
        opacity: disabled ? 0.5 : 1,
        pointerEvents: disabled ? "none" : "auto",
        whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis",
      }}
      title={title}
    >
      {icon}
      <span style={{ overflow: "hidden", textOverflow: "ellipsis" }}>{label}</span>
    </Focusable>
  );
}

export function QamQuickBar({
  screenAvailable,
  dimmed,
  discoverable,
  powered,
  busy,
  onDim,
  onToggleDiscoverable,
}: {
  screenAvailable: boolean;
  dimmed: boolean;
  discoverable: boolean;
  powered: boolean;
  busy: boolean;
  onDim: () => void;
  onToggleDiscoverable: () => void;
}) {
  return (
    <div style={{ display: "flex", gap: 6, margin: "2px 0 8px" }}>
      <QuickBtn
        onClick={onDim}
        disabled={!screenAvailable || busy}
        icon={<FaMoon size={10} />}
        // 已经息屏时按钮文案改成「亮屏」，避免用户以为点不动
        label={dimmed ? t("qam.wakeScreen") : t("qam.dimShort")}
        tone="accent"
        title={screenAvailable ? t("qam.dimScreenHint") : t("qam.noScreenControl")}
      />
      <QuickBtn
        onClick={onToggleDiscoverable}
        disabled={busy || !powered}
        icon={<FaBluetooth size={10} />}
        label={discoverable ? t("qam.visibleShort") : t("qam.hiddenShort")}
        title={t("qam.allowDiscover")}
      />
    </div>
  );
}
