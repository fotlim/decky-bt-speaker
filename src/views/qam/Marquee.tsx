/**
 * 单行文字：放得下就正常显示，放不下就低速横向滚动。
 *
 * ## 为什么不用 CSS `text-overflow: ellipsis`
 *
 * 截断在 415px 的 QAM 里丢信息太狠。真实歌名经常是
 * 「末吉秀太 - 夏恋バスケット♪ (Instrumental Ver.)」这种，
 * 截断后只剩「末吉秀太 - 夏恋…」，用户认不出是哪首。
 *
 * ## 为什么不用 `@decky/ui` 的 `Marquee`
 *
 * 它要求父容器有确定宽度并且会在挂载时测量，在 QAM 的动态布局里
 * 偶尔测不到宽度就完全不滚。自己用 CSS 动画更可控，也不需要
 * ResizeObserver。
 *
 * ## 滚动实现
 *
 * 用 `transform: translateX` + `@keyframes`，而不是 `scrollLeft` 轮询：
 *   - 不占 JS 主线程，游戏内 QAM 掉帧风险更低
 *   - 不需要 requestAnimationFrame
 *
 * 只在**确实溢出**时才滚 —— 用 `text-overflow` 的 `clip` 兜底，
 * 短标题完全静止（滚动短文字看起来很傻）。
 *
 * ⚠️ 手柄场景没有 hover，所以不能靠 `:hover` 触发滚动。
 *    这里用 `animation-play-state: running` 常开，靠动画本身的
 *    长间隔（每轮停 2 秒）避免视觉疲劳。
 */
import { useRef, useState, useLayoutEffect } from "react";
import { COLORS, FONT } from "../../theme";

export function Marquee({
  text, size = FONT.small, bold = true,
}: {
  text: string;
  size?: number;
  bold?: boolean;
}) {
  const boxRef = useRef<HTMLDivElement | null>(null);
  const textRef = useRef<HTMLSpanElement | null>(null);
  const [overflow, setOverflow] = useState(false);

  useLayoutEffect(() => {
    const box = boxRef.current;
    const inner = textRef.current;
    if (!box || !inner) return;
    // 比较「文字自然宽度」与「容器宽度」。留 2px 容差避免亚像素误判。
    setOverflow(inner.scrollWidth > box.clientWidth + 2);
  }, [text]);

  return (
    <div
      ref={boxRef}
      style={{
        overflow: "hidden",
        whiteSpace: "nowrap",
        // 容器必须有确定宽度，否则 scrollWidth 永远等于 clientWidth
        width: "100%",
        // 溢出时靠动画移动，不溢出时静止
        fontSize: size,
        fontWeight: bold ? 600 : 400,
        color: COLORS.text,
        lineHeight: 1.35,
      }}
    >
      <span
        ref={textRef}
        style={{
          display: "inline-block",
          // 溢出才滚动；动画名见 styles.ts 的 btMarquee
          animation: overflow ? "btMarquee 14s linear infinite" : "none",
          // 让文字在滚动时不被裁掉边缘
          paddingRight: overflow ? 24 : 0,
        }}
      >
        {text}
      </span>
    </div>
  );
}
