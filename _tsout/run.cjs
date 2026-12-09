
const path = require("path");
const out = __dirname;
let pass = 0, fail = 0;
function check(name, ok, detail) {
  if (ok) { console.log("  PASS  " + name); pass++; }
  else { console.log("  FAIL  " + name + "  " + (detail || "")); fail++; }
}

// ---- fmtMs：时长格式化 ----
const { fmtMs } = require(path.join(out, "progress.js"));
const cases = [
  [0, "0:00"], [999, "0:00"], [1000, "0:01"], [59000, "0:59"],
  [60000, "1:00"], [213000, "3:33"], [3600000, "60:00"],
  [-5000, "0:00"], [NaN, "0:00"], [null, "0:00"], [undefined, "0:00"],
];
for (const [input, want] of cases) {
  const got = fmtMs(input);
  check("fmtMs(" + JSON.stringify(input) + ") = " + want, got === want, "got " + got);
}
// 负数、NaN、null 都要钳到 0:00 —— 否则界面显示 "-1:-1" 或 "NaN:NaN"
check("fmtMs 不产生负数", !fmtMs(-1).includes("-"), fmtMs(-1));
check("fmtMs 不产生 NaN", !fmtMs(NaN).includes("NaN"), fmtMs(NaN));
// 秒数必须两位补零
check("秒数两位补零", fmtMs(5000) === "0:05", fmtMs(5000));
check("分钟不补零", fmtMs(300000) === "5:00", fmtMs(300000));

// ---- theme：调色板格式 ----
const theme = require(path.join(out, "theme.js"));
for (const k of ["COLORS", "RADIUS", "FONT", "TONES"]) {
  check("导出 " + k, theme[k] !== undefined, "");
}
const hexRe = /^#[0-9a-fA-F]{6}$/;
let bad = [];
for (const [k, v] of Object.entries(theme.COLORS || {})) {
  if (typeof v === "string" && v.startsWith("#") && !hexRe.test(v)) bad.push(k + "=" + v);
}
check("所有 hex 颜色格式合法", bad.length === 0, bad.join(", "));
// RADIUS / FONT 的数值必须是非负数
for (const [k, v] of Object.entries(theme.RADIUS || {})) {
  if (typeof v === "number") check("RADIUS." + k + " >= 0", v >= 0, String(v));
}
for (const [k, v] of Object.entries(theme.FONT || {})) {
  if (typeof v === "number") check("FONT." + k + " > 0", v > 0, String(v));
}

// ---- version ----
//
// ⚠️ `__BT_META__` 由 rollup 在**构建时**注入，裸 Node 里不存在。
// 所以 `versionLabel()` 在这里返回**空串是正确的降级行为**，
// 不是 bug。（我第一版断言「非空」，测试自己错了 —— 见下方注释。）
//
// 要验证真实输出，必须注入 meta 再调：
const ver = require(path.join(out, "version.js"));
check("导出 versionLabel", typeof ver.versionLabel === "function", "");

// 1. 无注入时优雅降级为空串（不能让插件加载失败）
let bare;
try {
  bare = ver.versionLabel();
  check("无 __BT_META__ 时不抛异常", true, "");
} catch (e) {
  check("无 __BT_META__ 时不抛异常", false, e.message);
}
check("无 __BT_META__ 时返回空串（降级）", bare === "", JSON.stringify(bare));

// 2. 注入后格式正确 —— 这是真正要测的逻辑
globalThis.__BT_META__ = { version: "3.9.0", build: "12-09 15:30" };
const full = ver.versionLabel();
check("有 version+build 时格式为 v3.9.0 · 12-09 15:30",
      full === "v3.9.0 \u00b7 12-09 15:30", JSON.stringify(full));

globalThis.__BT_META__ = { version: "3.9.0" };
check("只有 version 时显示 v3.9.0",
      ver.versionLabel() === "v3.9.0", JSON.stringify(ver.versionLabel()));

globalThis.__BT_META__ = { build: "12-09 15:30" };
check("只有 build 时显示构建时间",
      ver.versionLabel() === "12-09 15:30", JSON.stringify(ver.versionLabel()));

globalThis.__BT_META__ = { version: 123 };
check("version 不是字符串时降级为空",
      ver.versionLabel() === "", JSON.stringify(ver.versionLabel()));

delete globalThis.__BT_META__;

// ---- dimState ----
const ds = require(path.join(out, "dimState.js"));
check("dimState 有导出", Object.keys(ds).length > 0, Object.keys(ds).join(","));

console.log("");
console.log(pass + " passed, " + fail + " failed");
process.exit(fail > 0 ? 1 : 0);
