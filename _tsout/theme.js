"use strict";
/**
 * 设计令牌（design tokens）：颜色 + 间距 + 字号 + 圆角。
 *
 * ⚠️ v3.7.0 重新设计：从「圆润」改为「硬朗清爽」，贴合 SteamOS 原生风格。
 *
 * 为什么改？
 * ---------
 * 之前 RADIUS.md = 18px，按钮全是胶囊形，配上 rgba 半透明白底和
 * 多重边框，视觉上「软」且噪音多 —— 和 SteamOS 自己的界面放在一起
 * 像两个应用。SteamOS 的原生语言是：
 *
 *   - **小圆角**：Steam 自己的按钮基本是 2~4px，几乎方角
 *   - **少用半透明**：靠深浅分层，不靠 rgba 叠色
 *   - **边框极淡**：分隔靠留白和色阶，不靠描边
 *   - **紧凑**：QAM 空间有限，行高和内边距都比网页设计小
 *
 * 所以这一版：
 *   1. RADIUS 全部降到 2~4px（`full` 保留给状态点这类真正需要圆的）
 *   2. 底色改成不透明的深色阶，不用 rgba 叠色
 *   3. 边框透明度降到 0.06，几乎只在需要时出现
 *   4. 强调色改用 Steam 的蓝（#1a9fff 更接近原生），并去掉发光感
 *
 * ⚠️ 原则：**token 只描述视觉，不描述语义**。
 * 不要写 `buttonPrimaryPadding` 这种名字 —— 那样加个新按钮就得加个新 token。
 */
Object.defineProperty(exports, "__esModule", { value: true });
exports.HINT_STYLE = exports.ELLIPSIS = exports.CARD_STYLE = exports.RADIUS = exports.FONT = exports.SPACE = exports.TONES = exports.COLORS = void 0;
// ---------------------------------------------------------------------------
// 颜色
// ---------------------------------------------------------------------------
exports.COLORS = {
    /** 页面底色（Steam 深色主题的近似值） */
    bg: "#0e141b",
    /** 卡片/面板底色（比 bg 略亮一层，不透明） */
    panel: "#161d26",
    panelAlt: "#1b232e",
    /** 主强调色 —— Steam 的蓝 */
    accent: "#1a9fff",
    /** 危险/警告色 */
    accentWarm: "#e2453c",
    /** 成功/已连接 */
    ok: "#59bf40",
    /** 提示性黄色（无名称设备等） */
    warn: "#d7a41a",
    /** 主文字 */
    text: "#dbe2e9",
    /** 次要文字 */
    sub: "#8f9ba8",
    /** 最弱的文字（提示、脚注） */
    dim: "#66707a",
    /** 边框 —— 极淡，只在需要区分层级时用 */
    border: "rgba(255,255,255,0.06)",
    /** 更明显的边框（卡片轮廓） */
    borderStrong: "rgba(255,255,255,0.10)",
    /**
     * 表面层：从最弱到最强。
     *
     * ⚠️ 改成不透明色阶，不再用 `rgba(255,255,255,0.045)`。
     * 半透明白叠在深色上，在 QAM 的半透明背景里会显得「发灰」，
     * 而且和 Steam 自己的面板叠加时颜色不可控。
     */
    surface: "#1a222c",
    surfaceHover: "#222c38",
    surfaceActive: "#2a3644",
};
/**
 * 语义色板：给 Pill / 提示框这类需要「同色系背景 + 前景」的地方用。
 *
 * ⚠️ 改成不透明深色底 + 亮前景，比 rgba 叠色更硬朗、对比更清楚。
 */
exports.TONES = {
    ok: { bg: "#16281a", fg: "#59bf40", border: "rgba(89,191,64,0.30)" },
    warn: { bg: "#2a1512", fg: "#e2453c", border: "rgba(226,69,60,0.30)" },
    accent: { bg: "#0f2233", fg: "#1a9fff", border: "rgba(26,159,255,0.30)" },
    neutral: { bg: exports.COLORS.surface, fg: exports.COLORS.sub, border: exports.COLORS.border },
};
// ---------------------------------------------------------------------------
// 间距（4px 基准栅格）
// ---------------------------------------------------------------------------
exports.SPACE = {
    xs: 4,
    sm: 6,
    md: 8,
    lg: 12,
    xl: 16,
    xxl: 20,
    /** 分节之间的大间距 */
    section: 18,
};
// ---------------------------------------------------------------------------
// 字号
// ---------------------------------------------------------------------------
/**
 * 收敛后的字号阶梯（原来有 9 种，现在 6 种）。
 *
 * - `caption` 11   —— 脚注、Pill、状态小字
 * - `small`   12   —— 辅助说明
 * - `body`    13   —— 正文（最常用）
 * - `bodyLg`  14   —— 卡片标题、按钮
 * - `title`   18   —— 分节标题
 * - `page`    26   —— 页面主标题
 */
exports.FONT = {
    caption: 11,
    small: 12,
    body: 13,
    bodyLg: 14,
    title: 18,
    page: 26,
};
// ---------------------------------------------------------------------------
// 圆角
// ---------------------------------------------------------------------------
/**
 * ⚠️ v3.7.0：从「圆润」改为「硬朗」。
 *
 * 旧值：sm=10 / md=18 / lg=11 —— md 甚至是胶囊形，按钮两端全圆。
 * 新值贴近 SteamOS 原生：绝大多数元素 2~4px，几乎方角。
 *
 * `full` 保留 999，因为状态点、头像这类**真的应该是圆的**东西需要它。
 * 不是所有东西都该变方 —— 圆形状态点是通用的视觉语言。
 */
exports.RADIUS = {
    /** 小元素：Pill、标签、按钮 */
    sm: 3,
    /** 中元素：输入框、下拉 */
    md: 3,
    /** 大元素：卡片、面板 */
    lg: 4,
    /** 正圆（状态点、头像） */
    full: 999,
};
// ---------------------------------------------------------------------------
// 组合样式：把常用搭配固化成对象，避免每处手写
// ---------------------------------------------------------------------------
/** 卡片容器：设备行、设置分组用 */
exports.CARD_STYLE = {
    display: "flex",
    alignItems: "center",
    gap: exports.SPACE.lg,
    padding: `${exports.SPACE.lg}px ${exports.SPACE.xl}px`,
    borderRadius: exports.RADIUS.lg,
    background: exports.COLORS.surface,
    border: `1px solid ${exports.COLORS.border}`,
};
/** 文字截断（设备名等长文本） */
exports.ELLIPSIS = {
    whiteSpace: "nowrap",
    overflow: "hidden",
    textOverflow: "ellipsis",
};
/** 单行说明文字 */
exports.HINT_STYLE = {
    fontSize: exports.FONT.small,
    lineHeight: 1.65,
    color: exports.COLORS.dim,
};
