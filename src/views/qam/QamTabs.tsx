/**
 * QAM 分页条 —— 在窄栏里放 5 个分页。
 *
 * ⚠️ v3.7.0：从「分段胶囊」改为「底部指示线」，贴合 SteamOS 原生分页。
 *
 * 为什么不用 `@decky/ui` 的 `Tabs`？
 * --------------------------------
 * 那个组件是给**全屏设置页**设计的：横向排列、带下划线和较大内边距，
 * 5 个英文标签在 QAM 的 ~415px 内容区里会溢出。全屏页继续用它没问题。
 *
 * 为什么从胶囊改成下划线？
 * ----------------------
 * 胶囊（每项一个圆角背景）在窄栏里视觉噪音太大：5 个色块并排，
 * 加上面板本身的边框，看起来像一堆按钮。SteamOS 自己的分页是
 * **文字 + 选中项底部一条线**，更清爽也更省垂直空间。
 *
 * 设计约束
 * --------
 * 1. **flex: 1 均分**，而不是按文字宽度自适应 —— 均分后每个标签的宽度
 *    固定，切换分页时整条不会跳动（自适应会让相邻标签左右乱窜）。
 * 2. **只挂 `onActivate`，不挂 `onClick`** —— Steam 在焦点元素上按 A 键
 *    会调用 onActivate **并且**合成一次 DOM click，两个都挂就是双触发。
 * 3. 选中态用**颜色 + 字重 + 底线**三重区分，不只用颜色。
 */
import { Focusable } from "@decky/ui";
import { COLORS, RADIUS, FONT } from "../../theme";
import { EqCurve } from "./EqCurve";

export interface QamTabDef {
  key: string;
  /** 已翻译的短标签 */
  label: string;
  /** 可选的角标数字（例如已连接设备数） */
  badge?: number;
}

export function QamTabs({
  tabs, active, onChange,
}: {
  tabs: QamTabDef[];
  active: string;
  onChange: (key: string) => void;
}) {
  return (
    <Focusable
      flow-children="row"
      style={{
        display: "flex", gap: 2,
        margin: "0 0 10px",
        borderBottom: `1px solid ${COLORS.border}`,
      }}
    >
      {tabs.map((tab) => {
        const on = tab.key === active;
        return (
          <Focusable
            key={tab.key}
            onActivate={() => onChange(tab.key)}
            style={{
              flex: 1, minWidth: 0,
              padding: "7px 2px 8px",
              cursor: "pointer",
              textAlign: "center",
              fontSize: FONT.small,
              fontWeight: on ? 600 : 400,
              color: on ? COLORS.text : COLORS.dim,
              // 选中项底部一条线，不占额外高度（用 box-shadow 而非 border，
              // 否则选中/未选中会让文字上下位移 1px）
              boxShadow: on ? `inset 0 -2px 0 ${COLORS.accent}` : "none",
              transition: "color 0.12s, box-shadow 0.12s",
              whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis",
            }}
          >
            {tab.label}
            {tab.badge ? (
              <span style={{
                marginLeft: 3, color: COLORS.ok, fontWeight: 600,
              }}>
                {tab.badge}
              </span>
            ) : null}
          </Focusable>
        );
      })}
    </Focusable>
  );
}

// ---------------------------------------------------------------------------
// 内联选项组 —— 替代 DropdownItem
// ---------------------------------------------------------------------------
/**
 * 为什么不用 `DropdownItem`（真机 bug）
 * -----------------------------------
 * 用户反馈：「点击选项返回后会退回插件主面板」。
 *
 * `DropdownItem` 会弹出 **Steam 的原生菜单**（ContextMenu），选中后菜单
 * 关闭。此时 Steam 的 `NavigationManager` 要把焦点还给「打开菜单的元素」，
 * 但那个元素在 QAM 面板里，而 QAM 面板本身是一个可关闭的侧栏 ——
 * 焦点恢复失败时 Steam 会走「关闭当前侧栏」的兜底路径，
 * 于是整个插件面板被收起。这不是我们能改的 Steam 内部行为。
 *
 * 内联选项完全避开这个问题：没有弹出菜单，就没有焦点往返，
 * 选中后焦点留在原地。附带好处是**所有选项一眼可见**，
 * 不用先点开再看 —— 在只有 2~5 个选项的场景下这反而更快。
 *
 * 为什么用「行」而不是「横排按钮」？
 * 选项文字有长有短（"Stability first" vs "SBC only"），横排会挤成一团；
 * 竖排每行一个，文字能完整显示，也符合 Steam 设置项的排布习惯。
 */
export function QamOptionRows({
  options, value, onPick, disabled = false, compact = false,
}: {
  options: {
    key: string;
    label: string;
    desc?: string;
    /**
     * 迷你频响曲线的数据点（v3.9.0）。
     *
     * 只有 EQ 预设会传 —— 编码器/延迟选项没有「形状」可画。
     * 数据来自后端的 `eq.preset_list()`，不在前端硬编码，
     * 否则改 EQ 会忘了改图，两处漂移。
     */
    curve?: [number, number][];
  }[];
  value: string;
  onPick: (key: string) => void;
  disabled?: boolean;
  /**
   * 紧凑模式：只给**选中项**显示描述，其余只显示名称。
   *
   * ⚠️ v3.8.1（真机截图发现）：音质页三组选项都带完整描述时，
   * 总高度超过 QAM 视口，「延迟档位」被截在屏幕外 —— 用户得滚很久
   * 才能发现下面还有东西。
   *
   * 取舍：描述是辅助信息，**看得到有哪些选项**才是首要的。
   * 只给选中项留描述，既压缩了高度，又不丢失理解当前选择的线索。
   */
  compact?: boolean;
}) {
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 3, margin: "6px 0" }}>
      {options.map((o) => {
        const on = o.key === value;
        const showDesc = !!o.desc && (!compact || on);
        return (
          <Focusable
            key={o.key}
            data-bt-row
            onActivate={() => { if (!disabled) onPick(o.key); }}
            style={{
              display: "flex", alignItems: "center", gap: 9,
              padding: compact ? "6px 9px" : "8px 10px",
              borderRadius: RADIUS.sm,
              cursor: disabled ? "default" : "pointer",
              // 选中：左侧一条强调线 + 略亮的底，不整块变蓝（那样太吵）
              background: on ? COLORS.surfaceHover : COLORS.surface,
              borderLeft: `2px solid ${on ? COLORS.accent : "transparent"}`,
              opacity: disabled ? 0.55 : 1,
              pointerEvents: disabled ? "none" : "auto",
            }}
          >
            {/* 单选指示：方块而不是圆点，更硬朗 */}
            <span style={{
              width: 11, height: 11, flexShrink: 0,
              borderRadius: 2,
              border: `1.5px solid ${on ? COLORS.accent : COLORS.borderStrong}`,
              background: on ? COLORS.accent : "transparent",
              display: "flex", alignItems: "center", justifyContent: "center",
            }}>
              {on && (
                <span style={{
                  width: 4, height: 4, borderRadius: 1, background: "#fff",
                }} />
              )}
            </span>
            <span style={{ flex: 1, minWidth: 0 }}>
              <span style={{
                display: "block", fontSize: FONT.small,
                color: on ? COLORS.text : COLORS.sub,
                fontWeight: on ? 600 : 400,
              }}>
                {o.label}
              </span>
              {showDesc && (
                <span style={{
                  display: "block", fontSize: FONT.caption,
                  color: COLORS.dim, marginTop: 2, lineHeight: 1.45,
                }}>
                  {o.desc}
                </span>
              )}
              {/* v3.9.0：EQ 预设的迷你频响曲线。
                  只在**选中项**画 —— 五个预设全画会让列表高度翻倍，
                  而用户只需要确认「我选的这条长什么样」。
                  未选中项的文字名已经足够区分。 */}
              {on && o.curve && (
                <span style={{ display: "block", marginTop: 4 }}>
                  <EqCurve curve={o.curve} active />
                </span>
              )}
            </span>
          </Focusable>
        );
      })}
    </div>
  );
}
