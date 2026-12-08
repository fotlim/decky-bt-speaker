/**
 * 通用控件库。
 *
 * 重构原则
 * --------
 * 1. **所有视觉值都从 `theme.ts` 取**，不在组件里写字面量
 * 2. **一种控件只有一种尺寸**。重构前「胶囊按钮」有 3 种 padding，
 *    现在统一走 `Btn` 组件，需要强调就换 `variant`，不要自己写 style
 * 3. **组件保持无状态**，只负责渲染；状态由调用方管
 *
 * 为什么不直接用 `@decky/ui` 的 ButtonItem / ToggleField？
 * ------------------------------------------------------
 * 那些是给 QAM 面板设计的（整行、带 Steam 原生样式），在全屏页里
 * 尺寸和间距都不对。全屏页需要更紧凑、更可控的控件，所以自己实现。
 * QAM 面板（Speaker.tsx）仍然用原生控件，那是对的。
 */
import { Focusable } from "@decky/ui";
import {
  COLORS, TONES, SPACE, FONT, RADIUS,
  CARD_STYLE, ELLIPSIS, HINT_STYLE,
  type Tone,
} from "./theme";
// ---------------------------------------------------------------------------
// 工具函数
// ---------------------------------------------------------------------------
/**
 * 从 catch 到的任意值里取出可读的错误文本。
 *
 * 为什么需要它？
 * ------------
 * TS 4.4+ 的 `useUnknownInCatchVariables` 下，`catch (e)` 里的 e 是 `unknown`，
 * 直接读 `e.message` 会编译报错。早期代码为了省事全写成 `catch (e: any)`，
 * 但那等于关掉了类型检查 —— 后端返回什么形状都不会被发现。
 *
 * 统一走这个函数，既能拿到消息，又保持 unknown 的类型安全。
 */
/**
 * 从异常里取出**给用户看**的文案。
 *
 * ⚠️ v3.8.4：优先用后端翻译好的 `hint`（人话 + 该怎么做），
 * 只有认不出错误类型时才退回原始文本。
 *
 * 原始文本仍然有用（排查时要看 BlueZ 的 reason），所以 `BtError.raw`
 * 保留着 —— 只是不该出现在 toast 里。
 */
export function errMsg(e: unknown): string {
  if (e == null) return "unknown error";
  if (typeof e === "string") return e;
  if (e instanceof Error) {
    // BtError 的 message 已经是 hint（构造时设的），直接用
    return e.message;
  }
  if (typeof e === "object") {
    const m = (e as { message?: unknown }).message;
    if (typeof m === "string") return m;
    try {
      return JSON.stringify(e);
    } catch {
      return String(e);
    }
  }
  return String(e);
}

/**
 * 取出错误的**技术细节**（原始 BlueZ 文本），给「诊断」类界面用。
 *
 * 和 `errMsg` 的分工：`errMsg` 面向普通用户，`errRaw` 面向排查。
 * 两者分开是因为把 `org.bluez.Error.Failed br-connection-unknown`
 * 糊到用户脸上毫无意义，但排查时又离不开它。
 */
export function errRaw(e: unknown): string {
  if (e && typeof e === "object" && "raw" in e) {
    const raw = (e as { raw?: unknown }).raw;
    if (typeof raw === "string") return raw;
  }
  return errMsg(e);
}
// ---------------------------------------------------------------------------
// 按钮
// ---------------------------------------------------------------------------
type BtnVariant = "primary" | "ghost" | "danger" | "ok";
const BTN_VARIANTS: Record<BtnVariant, { bg: string; fg: string }> = {
  primary: { bg: COLORS.accent, fg: "#fff" },
  ghost: { bg: COLORS.surfaceHover, fg: COLORS.text },
  danger: { bg: TONES.warn.bg, fg: TONES.warn.fg },
  ok: { bg: TONES.ok.bg, fg: TONES.ok.fg },
};
/**
 * 胶囊按钮 —— 全屏页里**唯一**的按钮形态。
 *
 * 重构前这个按钮在 3 个地方有 3 种 padding（7/14、7/16、8/16），
 * 现在统一到一处。需要不同视觉重量就用 `variant`。
 */
export function Btn({
  onClick, children, variant = "ghost", disabled = false, small = false, title,
}: {
  onClick: () => void;
  children: any;
  variant?: BtnVariant;
  disabled?: boolean;
  /** 紧凑尺寸：用于卡片内的次要操作 */
  small?: boolean;
  title?: string;
}) {
  const v = BTN_VARIANTS[variant];
  const fire = () => {
    if (!disabled) onClick();
  };
  return (
    <Focusable
      // ⚠️ 只挂 onActivate，**不要**同时挂 onClick。
      //
      // 为什么：Steam 在焦点元素上按 A 键时，NavigationManager 会调用
      // onActivate，**并且**合成一次 DOM click 事件。两个都挂就是双触发 ——
      // 表现是「开关按一下等于按两下」= 看起来完全没反应，
      // 或者音量键一下跳两档（真机反馈过）。
      //
      // 代价：鼠标点击依赖 Focusable 自己的 click 转发。@decky/ui 的
      // Focusable 会把 click 映射到 onActivate，所以鼠标路径依然可用。
      onActivate={fire}
      title={title}
      style={{
        display: "inline-flex", alignItems: "center", justifyContent: "center",
        gap: SPACE.xs,
        padding: small ? `${SPACE.xs}px ${SPACE.lg}px` : `${SPACE.md}px ${SPACE.xl}px`,
        borderRadius: RADIUS.md,
        fontSize: small ? FONT.small : FONT.body,
        cursor: disabled ? "default" : "pointer",
        whiteSpace: "nowrap",
        flexShrink: 0,
        background: disabled ? COLORS.surface : v.bg,
        color: disabled ? COLORS.dim : v.fg,
        opacity: disabled ? 0.6 : 1,
        // disabled 时不让指针事件触发（onActivate 内部也会判断 disabled）
        pointerEvents: disabled ? "none" : "auto",
      }}
    >
      {children}
    </Focusable>
  );
}
// ---------------------------------------------------------------------------
// 标签 / 徽章
// ---------------------------------------------------------------------------
/** 小徽章。`tone` 决定配色，全部来自 TONES。 */
export function Pill({ children, tone = "neutral" }: { children: any; tone?: Tone }) {
  const c = TONES[tone] || TONES.neutral;
  return (
    <span style={{
      display: "inline-flex", alignItems: "center", gap: SPACE.xs,
      padding: `2px ${SPACE.md}px`, borderRadius: RADIUS.sm, fontSize: FONT.caption,
      background: c.bg, color: c.fg, whiteSpace: "nowrap",
    }}>{children}</span>
  );
}
// ---------------------------------------------------------------------------
// 布局
// ---------------------------------------------------------------------------
/** 分节标题 */
export function SectionTitle({ children, right }: { children: any; right?: any }) {
  return (
    <div style={{
      display: "flex", alignItems: "center", justifyContent: "space-between",
      margin: `${SPACE.section}px ${SPACE.xs}px ${SPACE.md}px`,
    }}>
      <div style={{ fontSize: FONT.title, fontWeight: 600, color: COLORS.text }}>{children}</div>
      {right}
    </div>
  );
}
/** 分组小标题（比分节标题低一级） */
export function GroupTitle({ children }: { children: any }) {
  return (
    <div style={{
      fontSize: FONT.small, fontWeight: 600, color: COLORS.sub,
      letterSpacing: 0.4, textTransform: "uppercase",
      margin: `${SPACE.lg}px ${SPACE.xs}px ${SPACE.sm}px`,
    }}>{children}</div>
  );
}
/** 卡片容器（纯容器，不带交互） */
export function Card({ children, onClick, active = false }: {
  children: any; onClick?: () => void; active?: boolean;
}) {
  const inner = (
    <div style={{
      ...CARD_STYLE,
      background: active ? TONES.accent.bg : COLORS.surface,
      border: `1px solid ${active ? TONES.accent.border : COLORS.border}`,
    }}>{children}</div>
  );
  if (!onClick) return inner;
  return (
    <Focusable onActivate={onClick} style={{ cursor: "pointer", marginBottom: SPACE.md }}>
      {inner}
    </Focusable>
  );
}
/** 横向排列的 Focusable 容器（手柄导航需要 flow-children） */
export function Row({ children, gap = SPACE.md, align = "center", wrap = false }: {
  children: any; gap?: number; align?: string; wrap?: boolean;
}) {
  return (
    <Focusable
      flow-children={wrap ? "row" : "row"}
      style={{ display: "flex", gap, alignItems: align as any, flexWrap: wrap ? "wrap" : "nowrap" }}
    >
      {children}
    </Focusable>
  );
}
/** 纵向排列的 Focusable 容器 */
export function Stack({ children, gap = SPACE.md }: { children: any; gap?: number }) {
  return (
    <Focusable flow-children="column" style={{ display: "flex", flexDirection: "column", gap }}>
      {children}
    </Focusable>
  );
}
// ---------------------------------------------------------------------------
// 文字
// ---------------------------------------------------------------------------
/**
 * 加载占位。
 *
 * ⚠️ 默认文案故意留空 —— 组件本身不该写死任何语言。
 * 调用方传 `text={t("common.reading")}` 这样才是对的。
 * 早期这里默认 `"加载中…"`，英文界面下就会漏出中文。
 */
export function Loading({ text = "" }: { text?: string }) {
  return (
    <div style={{ padding: 24, color: COLORS.sub, fontSize: FONT.bodyLg, textAlign: "center" }}>
      {text || "…"}
    </div>
  );
}
export function ErrorText({ text }: { text: string }) {
  return (
    <div style={{
      margin: `${SPACE.md}px ${SPACE.xs}px`, padding: `${SPACE.lg}px ${SPACE.xl}px`,
      borderRadius: RADIUS.sm, fontSize: FONT.small, lineHeight: 1.6,
      color: "#ffb3b3", background: TONES.warn.bg, border: `1px solid ${TONES.warn.border}`,
      whiteSpace: "pre-wrap", wordBreak: "break-word",
    }}>{text}</div>
  );
}
/** 说明文字 */
export function Hint({ children }: { children: any }) {
  return <div style={{ margin: `${SPACE.sm}px ${SPACE.xs}px`, ...HINT_STYLE }}>{children}</div>;
}
/** 单行截断的文字 */
export function EllipsisText({ children, size = FONT.body, color = COLORS.text, bold = false }: {
  children: any; size?: number; color?: string; bold?: boolean;
}) {
  return (
    <div style={{
      fontSize: size, color, fontWeight: bold ? 600 : 400, ...ELLIPSIS,
    }}>{children}</div>
  );
}
// ---------------------------------------------------------------------------
// 开关
// ---------------------------------------------------------------------------
/**
 * 开关（Toggle）。手写而不是用 `ToggleField`，因为全屏页需要
 * 「一行内放标签 + 开关」的紧凑布局，原生控件会撑满整行。
 */
export function Toggle({ checked, onChange, disabled = false }: {
  checked: boolean; onChange: (v: boolean) => void; disabled?: boolean;
}) {
  return (
    <Focusable
      // ⚠️ 同 Btn：只挂 onActivate。onClick 和 onActivate 同时挂会双触发，
      //    开关按一下等于按两下 = 看起来毫无反应。
      onActivate={() => { if (!disabled) onChange(!checked); }}
      style={{
        width: 42, height: 24, borderRadius: RADIUS.full, flexShrink: 0,
        position: "relative", cursor: disabled ? "default" : "pointer",
        background: checked ? COLORS.accent : COLORS.surfaceActive,
        opacity: disabled ? 0.5 : 1,
        transition: "background 0.15s",
        pointerEvents: disabled ? "none" : "auto",
      }}
    >
      <div style={{
        position: "absolute", top: 3, left: checked ? 21 : 3,
        width: 18, height: 18, borderRadius: RADIUS.full,
        background: "#fff", transition: "left 0.15s",
      }} />
    </Focusable>
  );
}
/** 带标签和说明的一整行开关 */
export function ToggleRow({ label, desc, checked, onChange, disabled = false }: {
  label: string; desc?: string; checked: boolean;
  onChange: (v: boolean) => void; disabled?: boolean;
}) {
  return (
    <div style={{
      display: "flex", alignItems: "center", gap: SPACE.lg,
      padding: `${SPACE.lg}px ${SPACE.xl}px`, marginBottom: SPACE.md,
      borderRadius: RADIUS.lg, background: COLORS.surface,
      border: `1px solid ${COLORS.border}`,
    }}>
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ fontSize: FONT.bodyLg, color: COLORS.text }}>{label}</div>
        {desc && (
          <div style={{ fontSize: FONT.small, color: COLORS.dim, marginTop: 3, lineHeight: 1.5 }}>
            {desc}
          </div>
        )}
      </div>
      <Toggle checked={checked} onChange={onChange} disabled={disabled} />
    </div>
  );
}
// ---------------------------------------------------------------------------
// 设备头像
// ---------------------------------------------------------------------------
export function Avatar({ icon, connected }: { icon?: string; connected?: boolean }) {
  const isPhone = (icon || "").includes("phone");
  const glyph = isPhone ? "📱" : (icon || "").includes("computer") ? "💻" : "🔊";
  return (
    <div style={{
      width: 40, height: 40, borderRadius: RADIUS.full, flexShrink: 0,
      display: "flex", alignItems: "center", justifyContent: "center", fontSize: 18,
      background: connected ? TONES.ok.bg : COLORS.surface,
      border: `1px solid ${connected ? TONES.ok.border : COLORS.border}`,
    }}>{glyph}</div>
  );
}
