/**
 * QAM 分页：设备 —— 改名、扫描配对、已配对设备管理、已连接设备。
 *
 * ⚠️ v3.8.0：全屏页已删除，原来设备 Tab 的能力全部并入这里。
 *
 * 怎么在 415px 里放下「信任 / 修复 / 移除」三个管理按钮？
 * ------------------------------------------------------
 * 用**展开式**：默认只显示设备名 + 连接按钮，点设备行右侧的「⋯」
 * 才展开管理操作。日常只连接/断开，管理是低频动作，不该常驻占位。
 *
 * 这是全屏页删掉后最关键的设计取舍：不是把宽屏布局压窄，
 * 而是把低频操作藏进展开层。
 */
import { useEffect, useRef, useState } from "react";
import { Focusable } from "@decky/ui";
import { toaster } from "@decky/api";
import { api } from "../../backend";
import type { SpeakerStatus, BtDevice } from "../../types";
import { COLORS, RADIUS, FONT, TONES } from "../../theme";
import { t } from "../../i18n";
import { errMsg } from "../../components";
import {
  FaMobileAlt, FaLaptop, FaSearch, FaPowerOff, FaStop, FaEllipsisH, FaPen,
  FaHeadphones, FaKeyboard, FaBluetooth,
} from "react-icons/fa";
import { QamSection, QamBtn } from "./parts";

export function QamDevices({
  state, busy, act, refresh,
}: {
  state: SpeakerStatus;
  busy: boolean;
  act: (fn: () => Promise<any>, okMsg?: string) => Promise<void>;
  refresh: () => void;
}) {
  const ad = state.adapter;
  const connected = state.connected || [];
  const paired = state.paired || [];
  const connectedMacs = new Set(connected.map((d) => d.mac));
  const blocked = state.rfkill?.found && (state.rfkill.soft || state.rfkill.hard);

  return (
    <>
      {/* 蓝牙关着：rfkill 是最常见原因，先解释再给按钮 */}
      {ad && !ad.powered && (
        <>
          {blocked && (
            <div style={{
              margin: "6px 0", padding: "8px 10px", borderRadius: RADIUS.sm,
              fontSize: FONT.small, lineHeight: 1.55,
              background: COLORS.surface, borderLeft: `2px solid ${COLORS.accentWarm}`,
              color: "#e8a5a1",
            }}>
              {state.rfkill.hard ? t("qam.rfkillHard") : t("qam.rfkillSoft")}
            </div>
          )}
          <QamBtn onClick={() => act(() => api.setPower(true), t("qam.btOn"))} disabled={busy}>
            <FaPowerOff size={10} /> {t("qam.turnOnBt")}
          </QamBtn>
          {state.rfkill?.soft && !state.rfkill.hard && (
            <div style={{ marginTop: 4 }}>
              <QamBtn
                onClick={() => act(() => api.unblockRfkill(), t("qam.unblockRfkill"))}
                disabled={busy}
              >
                {t("qam.unblockRfkill")}
              </QamBtn>
            </div>
          )}
        </>
      )}

      {/* ---- 设备名 ---- */}
      <RenameRow alias={ad?.alias || ""} refresh={refresh} />

      {/* ---- 已连接 ---- */}
      {connected.length > 0 && (
        <QamSection label={t("qam.connectedCount", { n: connected.length })}>
          {connected.map((d) => (
            <DeviceRow
              key={d.mac}
              device={d}
              connected
              live={!!state.live}
              refresh={refresh}
            />
          ))}
        </QamSection>
      )}

      {/* A2DP 未就绪提示。
          ⚠️ 必须排除 stale —— 暂停播放后 PipeWire 会回收空闲节点，
          ready 掉回 false，这时显示「正在协商」是错误信息。

          ⚠️ v3.9.7 真机缺陷：区分「真在协商」和「永远不会好」。
          之前所有未就绪都显示「正在协商音频…」，让用户一直等。
          但当 profile 列表里根本没有 a2dp-sink 时，等多久都不会好 ——
          那是 SteamOS 层的限制（详见 A2DP_SINK_INVESTIGATION.md）。
          这时应该**如实告知**，而不是让他无限等待。 */}
      {connected.length > 0 && state.a2dp && !state.a2dp.ready && !state.a2dp.stale && (
        state.a2dp.reason === "no-sink-profile" ? (
          <div style={{
            margin: "6px 0", padding: "8px 10px", borderRadius: RADIUS.sm,
            fontSize: FONT.small, lineHeight: 1.55,
            background: TONES.warn.bg, borderLeft: `2px solid ${COLORS.accentWarm}`,
            color: COLORS.sub,
          }}>
            <div style={{ fontWeight: 600, color: COLORS.accentWarm }}>
              {t("qam.noSinkProfile")}
            </div>
            <div style={{ marginTop: 4, color: COLORS.dim, fontSize: FONT.caption }}>
              {t("qam.noSinkProfileHint")}
            </div>
          </div>
        ) : (
          <div style={{
            margin: "6px 0", padding: "8px 10px", borderRadius: RADIUS.sm,
            fontSize: FONT.small, lineHeight: 1.55,
            background: COLORS.surface, borderLeft: `2px solid ${COLORS.accent}`,
            color: COLORS.sub,
          }}>
            <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
              <span style={{
                width: 5, height: 5, borderRadius: RADIUS.full, background: COLORS.accent,
                animation: "btPulse 1.2s ease-in-out infinite",
              }} />
              {t("qam.negotiating")}
            </div>
            <div style={{ marginTop: 4, color: COLORS.dim, fontSize: FONT.caption }}>
              {t("qam.negotiatingHint")}
            </div>
            <Focusable
              onActivate={() => act(async () => {
                const r = await api.fixA2dp(connected[0]?.mac);
                if (r.ok) {
                  toaster.toast({ title: t("qam.a2dpFixed"), body: r.profile || "" });
                } else {
                  toaster.toast({
                    title: t("qam.a2dpFixFailed"),
                    body: r.detail || r.reason || "",
                  });
                }
              })}
              style={{
                marginTop: 6, padding: "6px 10px", borderRadius: RADIUS.sm, cursor: "pointer",
                display: "flex", alignItems: "center", justifyContent: "center",
                background: COLORS.surfaceHover, fontSize: FONT.caption, color: COLORS.text,
              }}
            >
              {t("qam.a2dpForce")}
            </Focusable>
          </div>
        )
      )}

      {/* ---- 已配对设备（可展开管理）---- */}
      {paired.length > 0 && (
        <QamSection label={t("qam.pairedDevices", { n: paired.length })}>
          {paired.map((d) => (
            <DeviceRow
              key={d.mac}
              device={d}
              connected={connectedMacs.has(d.mac)}
              refresh={refresh}
            />
          ))}
        </QamSection>
      )}

      {/* ---- 扫描配对 ---- */}
      <QamScan discoverable={!!ad?.discoverable} alias={ad?.alias || ""} onPaired={refresh} />
    </>
  );
}

// ---------------------------------------------------------------------------
// 设备行：默认简洁，展开后显示管理操作
// ---------------------------------------------------------------------------
function DeviceRow({
  device, connected, live, refresh,
}: {
  device: BtDevice;
  connected: boolean;
  live?: boolean;
  refresh: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const label = device.display || device.name || device.mac;

  const run = async (action: string, okMsg: string) => {
    if (busy) return;
    setBusy(true);
    try {
      await api.deviceAction(device.mac, action as any);
      toaster.toast({ title: okMsg, body: "" });
      refresh();
    } catch (e) {
      toaster.toast({ title: t("toast.failed"), body: errMsg(e) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div style={{
      marginBottom: 3, borderRadius: RADIUS.sm, background: COLORS.surface,
      borderLeft: `2px solid ${connected ? COLORS.ok : "transparent"}`,
      opacity: busy ? 0.6 : 1,
    }}>
      <div style={{ display: "flex", alignItems: "center", gap: 8, padding: "7px 9px" }}>
        <span style={{ color: connected ? COLORS.ok : COLORS.dim, flexShrink: 0 }}>
          <DeviceIcon icon={device.icon} />
        </span>
        <span style={{ flex: 1, minWidth: 0 }}>
          <span style={{
            display: "block", fontSize: FONT.small, color: COLORS.text,
            whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis",
          }}>
            {label}
          </span>
          <span style={{ display: "block", fontSize: FONT.caption, color: COLORS.dim, marginTop: 1 }}>
            {connected
              ? (live ? t("qam.playingLabel") : t("qam.connectedLabel"))
              : device.mac}
          </span>
        </span>
        {/* 主操作 */}
        <Focusable
          onActivate={() => run(
            connected ? "disconnect" : "connect",
            connected ? t("dev.disconnected") : t("dev.connectedToast", { name: label }),
          )}
          style={{
            fontSize: FONT.caption, padding: "4px 8px", borderRadius: RADIUS.sm,
            background: connected ? COLORS.surfaceHover : COLORS.accent,
            color: connected ? COLORS.sub : "#fff",
            cursor: "pointer", flexShrink: 0,
          }}
        >
          {busy ? "…" : connected ? t("qam.disconnect") : t("dev.connect")}
        </Focusable>
        {/* 展开管理 */}
        <Focusable
          onActivate={() => setOpen(!open)}
          style={{
            fontSize: FONT.caption, padding: "4px 6px", borderRadius: RADIUS.sm,
            background: open ? COLORS.surfaceActive : "transparent",
            color: COLORS.dim, cursor: "pointer", flexShrink: 0,
          }}
        >
          <FaEllipsisH size={10} />
        </Focusable>
      </div>

      {open && (
        <div style={{
          display: "flex", gap: 4, padding: "0 9px 8px", flexWrap: "wrap",
        }}>
          <MiniBtn
            onClick={() => run(
              device.trusted === false ? "trust" : "untrust",
              device.trusted === false ? t("dev.trustedOn") : t("dev.trustedOff"),
            )}
            active={device.trusted !== false}
          >
            {device.trusted === false ? t("dev.trust") : t("dev.untrust")}
          </MiniBtn>
          <MiniBtn onClick={() => run("repair", t("dev.repairing"))}>
            {t("dev.repair")}
          </MiniBtn>
          {/* 「修复配对」= 清掉 Deck 端的旧绑定密钥再重配。
              和上面的 repair（deviceAction 的 repair）不是一回事：
              那个走 BlueZ 的 pair 流程，这个走插件自己的 repair_device
              封装（会先 remove 再 pair，专治「配对码不正确」）。
              ⚠️ v3.8.0：全屏页删除时这个入口一度丢了，补回来。 */}
          <MiniBtn
            onClick={async () => {
              if (busy) return;
              setBusy(true);
              try {
                await api.repairDevice(device.mac);
                toaster.toast({ title: t("dev.repairing"), body: "" });
                refresh();
              } catch (e) {
                toaster.toast({ title: t("dev.pairFailed"), body: errMsg(e) });
              } finally {
                setBusy(false);
              }
            }}
          >
            {t("dev.repairFull")}
          </MiniBtn>
          <MiniBtn onClick={() => run("remove", t("dev.removed"))} danger>
            {t("common.remove")}
          </MiniBtn>
        </div>
      )}
    </div>
  );
}

/** 管理操作的小按钮。 */
function MiniBtn({
  onClick, children, active = false, danger = false,
}: {
  onClick: () => void; children: any; active?: boolean; danger?: boolean;
}) {
  return (
    <Focusable
      onActivate={onClick}
      style={{
        fontSize: FONT.caption, padding: "3px 7px", borderRadius: RADIUS.sm,
        cursor: "pointer",
        background: COLORS.surfaceHover,
        color: danger ? COLORS.accentWarm : (active ? COLORS.ok : COLORS.sub),
      }}
    >
      {children}
    </Focusable>
  );
}

/**
 * 设备图标 —— 按 BlueZ 的 `Icon` 属性映射。
 *
 * ⚠️ v3.8.1（真机截图发现）：原来只判断 `icon.includes("phone")`，
 * 其余一律显示**电脑图标**。结果蓝牙耳机（Icon 是 `audio-card`）
 * 和音箱都显示成笔记本，截图里 Redmi Buds 就是电脑图标。
 *
 * BlueZ 的 Icon 取值是 freedesktop 图标名，常见：
 *   phone          → 手机
 *   computer       → 电脑
 *   audio-card     → 耳机 / 音箱
 *   audio-headset  → 头戴耳机
 *   input-keyboard / input-mouse → 键鼠
 *   unknown / 空   → 未知，用通用蓝牙图标
 */
function DeviceIcon({ icon }: { icon?: string }) {
  const i = (icon || "").toLowerCase();
  if (i.includes("phone")) return <FaMobileAlt size={12} />;
  if (i.includes("audio") || i.includes("headset") || i.includes("headphone")) {
    return <FaHeadphones size={12} />;
  }
  if (i.includes("keyboard") || i.includes("mouse")) return <FaKeyboard size={12} />;
  if (i.includes("computer") || i.includes("laptop")) return <FaLaptop size={12} />;
  // 未知类型：用通用蓝牙标，比错误地显示成电脑诚实
  return <FaBluetooth size={12} />;
}

// ---------------------------------------------------------------------------
// 设备名（改名）
// ---------------------------------------------------------------------------
function RenameRow({ alias, refresh }: { alias: string; refresh: () => void }) {
  const [open, setOpen] = useState(false);
  const [value, setValue] = useState(alias);
  const [busy, setBusy] = useState(false);
  const ref = useRef<HTMLInputElement | null>(null);

  useEffect(() => { setValue(alias); }, [alias]);

  const save = async () => {
    const v = value.trim();
    if (!v || busy) return;
    setBusy(true);
    try {
      await api.setAlias(v);
      toaster.toast({ title: t("toast.nameChanged", { name: v }), body: "" });
      setOpen(false);
      refresh();
    } catch (e) {
      toaster.toast({ title: t("toast.renameFailed"), body: errMsg(e) });
    } finally {
      setBusy(false);
    }
  };

  if (!open) {
    return (
      <div style={{ margin: "4px 0" }}>
        <QamBtn onClick={() => setOpen(true)}>
          <FaPen size={9} /> {t("qam.rename", { name: alias })}
        </QamBtn>
      </div>
    );
  }

  return (
    <div style={{ margin: "4px 0" }}>
      {/* ⚠️ 必须包 Focusable：裸 `<input>` 在游戏模式手柄选不中，
          也就唤不起软键盘 —— 改名功能会完全不可用。 */}
      <Focusable
        onActivate={() => { try { ref.current?.focus(); } catch { /* 忽略 */ } }}
        style={{ display: "flex" }}
      >
        <input
          ref={ref}
          value={value}
          onChange={(e) => setValue(e.target.value)}
          maxLength={40}
          placeholder="Steam Deck"
          style={{
            flex: 1, padding: "7px 9px", borderRadius: RADIUS.sm,
            fontSize: FONT.small, boxSizing: "border-box",
            background: COLORS.bg, border: `1px solid ${COLORS.border}`,
            color: COLORS.text, outline: "none",
          }}
        />
      </Focusable>
      <div style={{ display: "flex", gap: 4, marginTop: 4 }}>
        <div style={{ flex: 1 }}>
          <QamBtn onClick={save} disabled={busy || !value.trim()}>
            {busy ? t("common.saving") : t("common.save")}
          </QamBtn>
        </div>
        <div style={{ flex: 1 }}>
          <QamBtn onClick={() => { setOpen(false); setValue(alias); }}>
            {t("common.cancel")}
          </QamBtn>
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// 扫描面板
// ---------------------------------------------------------------------------
function QamScan({
  discoverable, alias, onPaired,
}: {
  discoverable: boolean;
  alias: string;
  onPaired: () => void;
}) {
  const [scanning, setScanning] = useState(false);
  const [devices, setDevices] = useState<BtDevice[]>([]);
  const [scanned, setScanned] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [busyMac, setBusyMac] = useState<string | null>(null);
  const pollRef = useRef<any>(null);
  const tickRef = useRef<any>(null);
  const autoRef = useRef<any>(null);

  const stopTimers = () => {
    if (pollRef.current) { clearInterval(pollRef.current); pollRef.current = null; }
    if (tickRef.current) { clearInterval(tickRef.current); tickRef.current = null; }
    if (autoRef.current) { clearTimeout(autoRef.current); autoRef.current = null; }
  };

  const finishScan = async () => {
    stopTimers();
    try { await api.scanStop(); } catch { /* ignore */ }
    try {
      const r = await api.scanList();
      setDevices(r.devices || []);
    } catch { /* ignore */ }
    setScanning(false);
    setScanned(true);
  };

  const startScan = async () => {
    if (scanning) return;
    setScanning(true);
    setScanned(false);
    setDevices([]);
    setElapsed(0);
    try {
      await api.scanStart(20);
      const started = Date.now();
      tickRef.current = setInterval(() => {
        setElapsed(Math.floor((Date.now() - started) / 1000));
      }, 1000);
      pollRef.current = setInterval(async () => {
        try {
          const r = await api.scanList();
          setDevices(r.devices || []);
        } catch { /* 轮询失败不打断扫描 */ }
      }, 2000);
      const r0 = await api.scanList();
      setDevices(r0.devices || []);
      autoRef.current = setTimeout(() => finishScan(), 20500);
    } catch (e) {
      toaster.toast({ title: t("toast.failed"), body: errMsg(e) });
      finishScan();
    }
  };

  // 卸载时清定时器并**主动停止后端扫描**。
  // ⚠️ 只清定时器不够：切走分页后后端仍在扫，白占蓝牙射频直到 20 秒超时。
  const scanningRef = useRef(false);
  scanningRef.current = scanning;
  useEffect(() => () => {
    stopTimers();
    if (scanningRef.current) {
      api.scanStop().catch(() => { /* 卸载中失败只能静默，后端 20 秒自停 */ });
    }
  }, []);

  const pair = async (mac: string, name: string, alreadyPaired: boolean) => {
    if (busyMac) return;
    setBusyMac(mac);
    try {
      if (alreadyPaired) {
        await api.deviceAction(mac, "connect");
        toaster.toast({ title: t("dev.connectedToast", { name }), body: "" });
      } else {
        await api.pairDeviceFull(mac);
        toaster.toast({ title: t("dev.paired", { name }), body: "" });
      }
      setDevices((prev) => prev.filter((d) => d.mac !== mac));
      onPaired();
    } catch (e) {
      toaster.toast({
        title: alreadyPaired ? t("dev.connectFailed") : t("dev.pairFailed"),
        body: errMsg(e),
      });
    } finally {
      setBusyMac(null);
    }
  };

  // 只显示有真名的设备 —— 无名设备在窄栏里全是「未知设备 · XX:XX」，
  // 无法分辨，纯噪音。
  const shown = devices.filter((d) => d.has_real_name !== false);

  return (
    <QamSection
      label={t("dev.search")}
      hint={discoverable ? undefined : t("dev.searchHintWarn")}
    >
      <Focusable
        onActivate={scanning ? finishScan : startScan}
        style={{
          display: "flex", alignItems: "center", justifyContent: "center", gap: 6,
          padding: "8px 10px", borderRadius: RADIUS.sm, cursor: "pointer",
          background: scanning ? COLORS.surfaceHover : COLORS.surface,
          borderLeft: `2px solid ${scanning ? COLORS.accentWarm : COLORS.accent}`,
          fontSize: FONT.small, color: COLORS.text,
        }}
      >
        {scanning ? <FaStop size={10} /> : <FaSearch size={10} />}
        {scanning ? `${t("dev.stopScan")} · ${elapsed}s` : t("dev.search")}
      </Focusable>

      {scanning && devices.length > 0 && (
        <div style={{ fontSize: FONT.caption, color: COLORS.dim, margin: "5px 2px 0" }}>
          {t("dev.foundCount", { n: devices.length })}
        </div>
      )}

      {shown.map((d) => {
        const busy = busyMac === d.mac;
        const already = !!d.paired;
        return (
          <div key={d.mac} style={{
            display: "flex", alignItems: "center", gap: 8, padding: "7px 9px",
            marginTop: 3, borderRadius: RADIUS.sm, background: COLORS.surface,
          }}>
            <span style={{ flex: 1, minWidth: 0 }}>
              <span style={{
                display: "block", fontSize: FONT.small, color: COLORS.text,
                whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis",
              }}>
                {d.display || d.name}
              </span>
              <span style={{
                display: "flex", alignItems: "center", gap: 5,
                fontSize: FONT.caption, color: COLORS.dim, marginTop: 1,
              }}>
                <span style={{ whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                  {d.mac}
                </span>
                {typeof d.rssi === "number" && <RssiBars rssi={d.rssi} />}
              </span>
            </span>
            <Focusable
              onActivate={() => pair(d.mac, d.display || d.name, already)}
              style={{
                fontSize: FONT.caption, padding: "4px 9px", borderRadius: RADIUS.sm,
                background: already ? COLORS.surfaceHover : COLORS.accent,
                color: already ? COLORS.sub : "#fff",
                cursor: busy ? "default" : "pointer", flexShrink: 0,
                opacity: busy ? 0.6 : 1,
                pointerEvents: busy ? "none" : "auto",
              }}
            >
              {busy ? "…" : already ? t("dev.connect") : t("dev.pair")}
            </Focusable>
          </div>
        );
      })}

      {scanned && shown.length === 0 && (
        <div style={{ fontSize: FONT.caption, color: COLORS.dim, margin: "5px 2px 0", lineHeight: 1.5 }}>
          {devices.length > 0 ? t("dev.allHidden", { n: devices.length }) : t("dev.noneFound")}
        </div>
      )}

      {!discoverable && (
        <div style={{ fontSize: FONT.caption, color: COLORS.dim, margin: "5px 2px 0", lineHeight: 1.5 }}>
          {t("qam.hintFind", { alias })}
        </div>
      )}
    </QamSection>
  );
}

/** 信号强度：4 格，越强越亮。 */
function RssiBars({ rssi }: { rssi: number }) {
  const level = rssi >= -55 ? 4 : rssi >= -67 ? 3 : rssi >= -78 ? 2 : 1;
  return (
    <span
      style={{ display: "inline-flex", alignItems: "flex-end", gap: 1.5, flexShrink: 0 }}
      title={`${rssi} dBm`}
    >
      {[1, 2, 3, 4].map((n) => (
        <span key={n} style={{
          width: 2, height: 2 + n * 2,
          background: n <= level ? COLORS.ok : COLORS.surfaceActive,
        }} />
      ))}
    </span>
  );
}
