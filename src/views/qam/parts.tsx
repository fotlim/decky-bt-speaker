/**
 * QAM 分页共用的基础件：分节标题 + 整行按钮。
 *
 * 为什么单独一个文件？
 * ------------------
 * 这两个组件被 4 个分页同时使用。放在任一分页文件里会让其他分页
 * 反向依赖那个文件（`QamConnect` → `QamAudio` 只是为了拿一个标题），
 * 既难看清依赖方向，也容易变成循环导入。
 * 抽成 `qam/parts.tsx` 之后依赖是单向的：所有分页 → parts。
 */
import { Focusable } from "@decky/ui";
import { COLORS, RADIUS, FONT, SPACE } from "../../theme";

/** 分节标题 + 可选说明 —— QAM 里的统一小节形态。 */
export function QamSection({
  label, hint, children,
}: {
  label: string; hint?: string; children: any;
}) {
  return (
    <div style={{ marginBottom: SPACE.lg }}>
      <div style={{
        fontSize: FONT.small, fontWeight: 600, color: COLORS.text,
        marginBottom: hint ? 2 : 4,
      }}>
        {label}
      </div>
      {hint && (
        <div style={{
          fontSize: FONT.caption, color: COLORS.dim, lineHeight: 1.5, marginBottom: 2,
        }}>
          {hint}
        </div>
      )}
      {children}
    </div>
  );
}

/**
 * QAM 里的整行按钮。
 *
 * 视觉：左侧一条 2px 强调线 + 深色底，不用边框也不用圆角胶囊 ——
 * 这是 SteamOS 自己的列表项语言（选中/可点靠左侧色条指示）。
 *
 * `data-bt-row` 是给全局焦点样式用的标记（见 styles.ts）：
 * 聚焦时底色切到 surfaceActive、左竖条变亮、右移 2px。
 * 用 CSS 而不是内联样式，是因为内联样式拿不到「聚焦中」这个状态。
 */
export function QamBtn({
  onClick, children, disabled = false,
}: {
  onClick: () => void; children: any; disabled?: boolean;
}) {
  return (
    <Focusable
      data-bt-row
      onActivate={() => { if (!disabled) onClick(); }}
      style={{
        display: "flex", alignItems: "center", justifyContent: "center", gap: 6,
        padding: "8px 10px", borderRadius: RADIUS.sm,
        background: disabled ? COLORS.surface : COLORS.surfaceHover,
        borderLeft: `2px solid ${disabled ? "transparent" : COLORS.accent}`,
        fontSize: FONT.small, color: disabled ? COLORS.dim : COLORS.text,
        cursor: disabled ? "default" : "pointer",
        opacity: disabled ? 0.6 : 1,
        pointerEvents: disabled ? "none" : "auto",
      }}
    >
      {children}
    </Focusable>
  );
}
