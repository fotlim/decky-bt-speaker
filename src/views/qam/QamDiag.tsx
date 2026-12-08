/**
 * QAM 诊断面板 —— 12 项自检 + 模块/工具状态 + 原始输出 + 日志。
 *
 * ⚠️ v3.8.0：全屏页删除后从 `page/DiagTab.tsx` 移植过来。
 *
 * 窄栏里怎么显示自检清单？
 * ----------------------
 * 全屏页是两列「✓ 名称 — 详情」，QAM 只有 415px，改成单列：
 *   第一行：✓/✗ + 名称
 *   第二行：详情（小字、灰）
 * 这样不丢信息，只是行数变多 —— 而且诊断本来就要滚动着看。
 *
 * 默认只显示**失败项**。12 项全绿时列出来是噪音，用户只需要知道
 * 「都正常」；有问题时才展开细节。
 */
import { useEffect, useState } from "react";
import { toaster } from "@decky/api";
import { api } from "../../backend";
import type { CheckItem } from "../../types";
import { COLORS, RADIUS, FONT, SPACE } from "../../theme";
import { errMsg } from "../../components";
import { t } from "../../i18n";
import { compositionDiagnostics } from "../../uiComposition";
import { QamBtn } from "./parts";

export function QamDiag() {
  const [data, setData] = useState<any>(null);
  const [log, setLog] = useState<{ path: string; text: string } | null>(null);
  const [loading, setLoading] = useState(false);
  const [showAll, setShowAll] = useState(false);
  /** 合成层能力探测是纯前端、同步的，算一次就够（后端不知道 loader 版本）。 */
  const [composition] = useState(() => compositionDiagnostics());

  const load = async () => {
    setLoading(true);
    try {
      setData(await api.diagnose());
    } catch (e) {
      toaster.toast({ title: t("toast.failed"), body: errMsg(e) });
    } finally {
      setLoading(false);
    }
  };

  const loadLog = async () => {
    try {
      setLog(await api.getLog(200));
    } catch (e) {
      toaster.toast({ title: t("toast.failed"), body: errMsg(e) });
    }
  };

  useEffect(() => { load(); }, []);

  const checks: CheckItem[] = data?.checks || [];
  const failed = checks.filter((c) => !c.ok);
  const shown = showAll ? checks : (failed.length > 0 ? failed : checks);

  const box: React.CSSProperties = {
    marginTop: 5, padding: 8, borderRadius: RADIUS.sm,
    background: COLORS.bg, fontSize: FONT.caption, color: COLORS.sub,
    fontFamily: "monospace", whiteSpace: "pre-wrap",
    maxHeight: 220, overflowY: "auto", lineHeight: 1.5,
    border: `1px solid ${COLORS.border}`,
  };

  return (
    <>
      {/* 自检结果 */}
      {checks.length > 0 && (
        <>
          <div style={{
            display: "flex", alignItems: "center", gap: 6, marginBottom: 5,
          }}>
            <span style={{
              fontSize: FONT.small, fontWeight: 600,
              color: failed.length === 0 ? COLORS.ok : COLORS.accentWarm,
            }}>
              {failed.length === 0
                ? t("diag.allOk", { n: checks.length })
                : t("diag.someFailed", { n: failed.length, total: checks.length })}
            </span>
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
            {shown.map((c) => (
              <div key={c.key} style={{
                display: "flex", alignItems: "flex-start", gap: 6,
                padding: "5px 7px", borderRadius: RADIUS.sm,
                background: COLORS.surface,
                borderLeft: `2px solid ${c.ok ? COLORS.ok : COLORS.accentWarm}`,
              }}>
                <span style={{
                  fontSize: FONT.caption, flexShrink: 0,
                  color: c.ok ? COLORS.ok : COLORS.accentWarm,
                }}>
                  {c.ok ? "✓" : "✗"}
                </span>
                <span style={{ flex: 1, minWidth: 0 }}>
                  <span style={{ display: "block", fontSize: FONT.caption, color: COLORS.text }}>
                    {t(c.key)}
                  </span>
                  {c.detail && (
                    <span style={{
                      display: "block", fontSize: FONT.caption,
                      color: COLORS.dim, marginTop: 1, lineHeight: 1.4,
                    }}>
                      {c.detail}
                    </span>
                  )}
                </span>
              </div>
            ))}
          </div>
          {/* 全部通过时默认只显示一行汇总，这里给展开入口 */}
          {failed.length === 0 && (
            <div style={{ marginTop: 4 }}>
              <QamBtn onClick={() => setShowAll(!showAll)}>
                {showAll ? t("diag.hideAll") : t("diag.showAll")}
              </QamBtn>
            </div>
          )}
        </>
      )}

      {/* 合成层能力：旧版 loader 上遮罩压不住 Steam 顶栏，
          用户会看到「息屏后顶栏还在」。列出来免得以为是插件 bug。 */}
      <div style={{
        display: "flex", flexWrap: "wrap", gap: 3, marginTop: SPACE.md,
      }}>
        <Chip ok={composition.available}>
          {composition.available ? t("diag.compOk") : t("diag.compMissing")}
        </Chip>
        {(["findVar", "findModuleExport", "findModuleChild"] as const).map((k) => (
          <Chip key={k} ok={composition[k]}>{k}</Chip>
        ))}
      </div>

      {/* 模块 / 工具 */}
      {data?.modules && (
        <div style={{ display: "flex", flexWrap: "wrap", gap: 3, marginTop: 5 }}>
          {Object.entries(data.modules as Record<string, boolean>).map(([k, v]) => (
            <Chip key={k} ok={v}>{k}</Chip>
          ))}
        </div>
      )}

      {/* 操作 */}
      <div style={{ display: "flex", flexDirection: "column", gap: 4, marginTop: SPACE.md }}>
        <QamBtn onClick={load} disabled={loading}>
          {loading ? t("common.reading") : t("common.retry")}
        </QamBtn>
        <QamBtn onClick={loadLog}>{t("diag.viewLog")}</QamBtn>
      </div>

      {data?.adapter_raw && (
        <>
          <div style={{ fontSize: FONT.caption, color: COLORS.dim, marginTop: 6 }}>
            {t("diag.adapterRaw")}
          </div>
          <div style={box}>{data.adapter_raw}</div>
        </>
      )}

      {data?.wp_status && (
        <>
          <div style={{ fontSize: FONT.caption, color: COLORS.dim, marginTop: 6 }}>
            {t("diag.wpStatus")}
          </div>
          <div style={box}>{data.wp_status}</div>
        </>
      )}

      {log && (
        <>
          <div style={{ fontSize: FONT.caption, color: COLORS.dim, marginTop: 6 }}>
            {t("diag.pluginLog")}
          </div>
          <div style={{ ...box, maxHeight: 260 }}>{log.text || t("common.empty")}</div>
        </>
      )}
    </>
  );
}

/** 小状态块。 */
function Chip({ ok, children }: { ok: boolean; children: any }) {
  return (
    <span style={{
      fontSize: FONT.caption, padding: "2px 6px", borderRadius: RADIUS.sm,
      background: COLORS.surface,
      color: ok ? COLORS.ok : COLORS.accentWarm,
    }}>
      {children}
    </span>
  );
}
