/**
 * 带「一键修复」按钮的错误条（v3.9.0）。
 *
 * ## 为什么需要它
 *
 * `bterr.py` 把 BlueZ 错误码翻译成了人话 + 处置动作，例如：
 *
 *     手机拒绝了音频连接。请先在手机的蓝牙设置里「忘记」这台 Deck，再重新配对。
 *
 * 但用户看完这句还得自己去「设备」页找对应按钮 —— 多两次切页 + 一次找入口。
 * 而错误码本身已经明确告诉我们该调哪个 RPC 了，为什么不直接给按钮？
 *
 * ## 设计原则
 *
 * 1. **只在有明确 RPC 对应时才给按钮**。有些错误（如「对端拒绝」）需要用户
 *    在**手机上**操作，插件这边没有能一键解决的动作 —— 这种情况只显示文案，
 *    硬塞一个按钮反而误导。
 * 2. **一个错误最多一个按钮**。两个按钮等于让用户做选择，而这时他只想赶紧好。
 * 3. **按钮文案是动词**（「解锁」「修复」「重置配对」），不是「点击这里」。
 *
 * ## 映射表放在前端而不是后端
 *
 * 后端只回 `__bt_error_code__`（如 `createSocket`），前端决定这个码对应
 * 哪个修复动作。理由：**修复动作是 UI 概念**（要调哪个 RPC、要不要先刷新），
 * 后端不该知道按钮怎么排。
 */
import { Focusable } from "@decky/ui";
import { COLORS, RADIUS, FONT, SPACE, TONES } from "../../theme";
import { t } from "../../i18n";

/** 错误码 → 修复动作。只有确实存在「一键解决」路径的码才在这里。 */
export type FixAction = {
  /** 按钮文案（动词短语） */
  labelKey: string;
  /** 执行修复 */
  run: () => Promise<void> | void;
};

/**
 * 哪些错误码可以一键修复？
 *
 * - `adapterOff`：rfkill 或适配器断电 → `unblock_rfkill` / `set_power(true)`
 * - `sepFailed` / `profileUnavailable`：编码器协商失败 → `fix_a2dp`
 * - `createSocket` / `refused`：对端缓存了坏的服务记录 → `repair_device`
 *
 * 其余码（`busy` / `timeout` / `pageTimeout`）本质是「等一等」，
 * 没有可执行的修复动作，所以**故意不映射** —— 给个「重试」按钮
 * 只是把用户已经在做的事包了一层壳。
 */
export function fixForError(
  code: string | undefined,
  handlers: {
    onUnblockRfkill?: () => void;
    onPowerOn?: () => void;
    onFixA2dp?: () => void;
    onRepair?: () => void;
  },
): FixAction | null {
  if (!code) return null;
  switch (code) {
    case "adapterOff":
      // 优先尝试解除 rfkill；没有这个入口就退回「打开蓝牙」
      if (handlers.onUnblockRfkill) {
        return { labelKey: "fix.unblock", run: handlers.onUnblockRfkill };
      }
      if (handlers.onPowerOn) {
        return { labelKey: "fix.powerOn", run: handlers.onPowerOn };
      }
      return null;
    case "sepFailed":
    case "profileUnavailable":
      if (handlers.onFixA2dp) {
        return { labelKey: "fix.a2dp", run: handlers.onFixA2dp };
      }
      return null;
    case "createSocket":
    case "refused":
    // ⚠️ v3.9.4：配对失败也走「重新配对」。
    //
    // 这些错误码之前压根不会出现（后端认不出），
    // 现在能认出了，就必须给对应的修复入口 ——
    // 否则用户看到「配对码不匹配」这句话，却不知道怎么办。
    //
    // `alreadyPaired` 也归这里：它意味着记录不一致，
    // 重新配对比「直接连接」更可靠。
    case "authFailed":
    case "authCanceled":
    case "authRejected":
    case "authTimeout":
    case "alreadyPaired":
      if (handlers.onRepair) {
        return { labelKey: "fix.repair", run: handlers.onRepair };
      }
      return null;
    default:
      return null;
  }
}

/**
 * 错误条：文案 + 可选的一键修复按钮。
 *
 * `text` 是翻译后的人话（来自 `BtError.hint`，没有就退回原文）。
 * `raw` 是可选的原始技术文本，折叠在「详情」里给排查用 ——
 * 默认不显示，因为 `org.bluez.Error.Failed` 对普通用户毫无意义。
 */
export function ErrorBar({
  text, raw, fix, busy = false,
}: {
  text: string;
  raw?: string;
  fix?: FixAction | null;
  busy?: boolean;
}) {
  return (
    <div style={{
      margin: `${SPACE.md}px ${SPACE.xs}px`,
      padding: `${SPACE.lg}px ${SPACE.xl}px`,
      borderRadius: RADIUS.sm,
      background: TONES.warn.bg,
      border: `1px solid ${TONES.warn.border}`,
    }}>
      <div style={{
        fontSize: FONT.small, lineHeight: 1.6,
        color: "#ffb3b3",
        whiteSpace: "pre-wrap", wordBreak: "break-word",
      }}>
        {text}
      </div>

      {/* 技术细节：只在和文案不同时显示，且折叠起来 */}
      {raw && raw !== text && (
        <details style={{ marginTop: 4 }}>
          <summary style={{
            fontSize: FONT.caption, color: COLORS.dim, cursor: "pointer",
            userSelect: "none",
          }}>
            {t("fix.details")}
          </summary>
          <div style={{
            fontSize: FONT.caption, color: COLORS.dim, marginTop: 3,
            fontFamily: "monospace", lineHeight: 1.45,
            whiteSpace: "pre-wrap", wordBreak: "break-all",
            maxHeight: 90, overflowY: "auto",
          }}>
            {raw}
          </div>
        </details>
      )}

      {fix && (
        <Focusable
          data-bt-row
          onActivate={() => { if (!busy) fix.run(); }}
          style={{
            marginTop: SPACE.md,
            display: "flex", alignItems: "center", justifyContent: "center",
            padding: "7px 10px", borderRadius: RADIUS.sm,
            background: COLORS.surfaceActive,
            borderLeft: `2px solid ${COLORS.accent}`,
            fontSize: FONT.small, fontWeight: 600,
            color: COLORS.text,
            cursor: busy ? "default" : "pointer",
            opacity: busy ? 0.5 : 1,
            pointerEvents: busy ? "none" : "auto",
          }}
        >
          {t(fix.labelKey)}
        </Focusable>
      )}
    </div>
  );
}
