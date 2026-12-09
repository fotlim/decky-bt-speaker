/**
 * EQ 预设的迷你频响曲线（v3.9.0）。
 *
 * ## 为什么要有它
 *
 * 原来预设只显示文字（「低音增强」「人声」「明亮」）。用户得靠想象判断
 * 「明亮」到底比「低音增强」差多少 —— 而 EQ 本来就是**形状**问题，
 * 一条曲线比四个字直观得多。
 *
 * ## 为什么是内联 SVG 而不是图片
 *
 * - 零外部依赖：`@decky/ui` 不带资源文件，装包体积也不该为几条折线变大
 * - 能跟随主题色（`COLORS.accent`）
 * - 数据驱动：曲线来自后端的 `curve` 字段，改 EQ 不用重新出图
 *
 * ## 尺寸约束
 *
 * QAM 内容区 415px，五个预设并排时每个只有 ~75px。所以：
 * - 宽度用 flex 自适应，不写死
 * - 高度固定 22px —— 再高就挤占文字行
 * - 只画 5~10 段折线，不画刻度（这个尺寸下刻度是噪点）
 *
 * ## 为什么用对数频率轴
 *
 * 人耳对频率的感知是对数的：100Hz→200Hz 听起来的变化，和
 * 1000Hz→2000Hz 一样大。线性轴会把低频全挤在左边几像素里，
 * 看起来所有预设都差不多。
 */
import { COLORS, RADIUS } from "../../theme";

/** 迷你曲线的频率范围（Hz）。20Hz~20kHz 是人耳可听范围。 */
const F_MIN = 20;
const F_MAX = 20000;

/** 把频率映射到 0~1 的横坐标（对数轴）。 */
function freqToX(freq: number): number {
  const f = Math.max(F_MIN, Math.min(F_MAX, freq));
  return Math.log10(f / F_MIN) / Math.log10(F_MAX / F_MIN);
}

/**
 * 把 [[freq, gain], ...] 画成一条折线。
 *
 * `gainRange` 是纵轴的 ±dB 范围。固定成 12dB 而不是按数据自适应 ——
 * 自适应会让「+2dB 的微调」看起来和「+8dB 的大改」一样陡，
 * 失去跨预设对比的意义。
 */
function buildPath(curve: [number, number][], w: number, h: number, gainRange = 12): string {
  const midY = h / 2;
  const scaleY = (h / 2) / gainRange;

  if (!curve || curve.length === 0) {
    // flat：一条水平直线
    return `M 0 ${midY} L ${w} ${midY}`;
  }

  // 曲线两端延伸到边界外，避免「只有中间一段有折线」的突兀感
  const pts: [number, number][] = [];
  pts.push([0, curve[0][1]]);
  for (const [f, g] of curve) {
    pts.push([freqToX(f) * w, midY - g * scaleY]);
  }
  pts.push([w, curve[curve.length - 1][1]]);

  return pts
    .map(([x, y], i) => `${i === 0 ? "M" : "L"} ${x.toFixed(1)} ${y.toFixed(1)}`)
    .join(" ");
}

export function EqCurve({
  curve, active = false, height = 22,
}: {
  /** [[freq, gain], ...]；空数组表示 flat */
  curve: [number, number][];
  /** 选中的预设用强调色，未选中用暗色 */
  active?: boolean;
  height?: number;
}) {
  // viewBox 宽度固定 100，实际宽度靠 CSS 拉伸 —— 这样不用测量容器
  const W = 100;
  const H = height;
  const d = buildPath(curve || [], W, H);
  const color = active ? COLORS.accent : COLORS.dim;

  return (
    <svg
      viewBox={`0 0 ${W} ${H}`}
      preserveAspectRatio="none"
      style={{
        width: "100%",
        height: H,
        display: "block",
        borderRadius: RADIUS.sm,
        // 底色用比卡片更深一档，让曲线浮起来
        background: active ? COLORS.surfaceActive : COLORS.surface,
        opacity: active ? 1 : 0.75,
      }}
    >
      {/* 0dB 基准线：有它才看得出「增强」还是「衰减」 */}
      <line
        x1={0} y1={H / 2} x2={W} y2={H / 2}
        stroke={COLORS.border}
        strokeWidth={1}
        vectorEffect="non-scaling-stroke"
      />
      <path
        d={d}
        fill="none"
        stroke={color}
        strokeWidth={1.6}
        strokeLinejoin="round"
        strokeLinecap="round"
        // preserveAspectRatio="none" 会把描边横向拉伸变形，
        // non-scaling-stroke 让线宽保持视觉一致
        vectorEffect="non-scaling-stroke"
      />
    </svg>
  );
}
