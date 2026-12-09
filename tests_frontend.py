"""前端纯逻辑测试（v3.9.0）。

## 为什么需要这一套

后端有十套测试，**前端只有静态字符串检查**（`tests_perf.py` 里那些
`check("含 QuickBtn", "QuickBtn" in src)`）。这类检查只能证明
「代码里写了这几个字」，证明不了「它算得对」。

而前端有几个**纯函数**，它们的正确性直接影响用户看到的东西：

| 函数 | 出错的表现 |
|---|---|
| `fmtMs()` | 歌曲时长显示成 `712582:47`（v3.8.6 真实 bug） |
| `theme.COLORS` | 颜色格式非法 → React 静默忽略该样式 |
| `versionLabel()` | 版本号显示为空 |

所以用 `tsc` 把这些模块编译成 CommonJS，在 Node 里**真的调用它们**。

## 为什么不用 jest / vitest

这个项目没有前端测试基础设施（`package.json` 里只有
`@decky/rollup` / `typescript` / `@types/*`）。引入 vitest + jsdom
会让依赖树大一圈，而收益只是「更漂亮的断言语法」。

`tsc` 本来就在依赖里，Node 本来就有 —— 编译后用 `require()` 直接调，
零新增依赖。

## React 怎么处理

`progress.ts` 顶层 `import { useRef } from "react"`（因为
`useSmoothPosition` 是 hook）。但 `fmtMs` 是纯函数，不需要 React 运行时。

所以造一个 `react` stub 放在 `_tsout/node_modules/` 里，
让 `require("react")` 命中它。stub 只提供 hook 的空实现 ——
我们只测纯函数，不渲染组件。

## `@decky/ui` 为什么测不了

`uiComposition.ts` 依赖 `@decky/ui`，而那个包的 ESM 解析在裸 Node 里
跑不起来（`ERR_MODULE_NOT_FOUND`，它期望被 bundler 处理）。
所以那个模块只能做静态检查，不能运行时测试。

**这是诚实的限制，不是遗漏** —— 记在这里，避免以后误以为它被测过。
"""

import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "_tsout")

FAILED = []
CHECKS = [0]


def check(name, ok, detail=""):
    CHECKS[0] += 1
    if ok:
        print("  PASS  %s" % name)
    else:
        print("  FAIL  %s  %s" % (name, detail))
        FAILED.append(name)


def _find_node():
    """找 node 可执行文件。"""
    node = shutil.which("node")
    if node:
        return node
    # 项目约定的运行时路径
    cand = (r"C:\Users\LinOcean\.dsh\dsh-runtimes\dsh-primary-runtime"
            r"\dependencies\node\bin\node.exe")
    if os.path.exists(cand):
        return cand
    return None


def _find_tsc():
    p = os.path.join(ROOT, "node_modules", "typescript", "bin", "tsc")
    return p if os.path.exists(p) else None


def _prepare():
    """编译纯逻辑模块 + 造 react stub。

    返回 (node, ok, detail)。
    """
    node = _find_node()
    if node is None:
        return None, False, "找不到 node"
    tsc = _find_tsc()
    if tsc is None:
        return node, False, "找不到 node_modules/typescript"

    if os.path.isdir(OUT):
        shutil.rmtree(OUT, ignore_errors=True)
    os.makedirs(OUT, exist_ok=True)

    # ⚠️ 必须放 package.json 覆盖 "type": "module"，
    # 否则 Node 把编译出的 .js 当 ESM，`exports is not defined`。
    with open(os.path.join(OUT, "package.json"), "w", encoding="utf-8") as f:
        f.write('{ "type": "commonjs" }')

    # react stub：progress.ts 顶层 import react，但 fmtMs 不需要它
    stub_dir = os.path.join(OUT, "node_modules", "react")
    os.makedirs(stub_dir, exist_ok=True)
    with open(os.path.join(stub_dir, "index.js"), "w", encoding="utf-8") as f:
        f.write(
            "module.exports = {\n"
            "  useState: (i) => [typeof i === 'function' ? i() : i, () => {}],\n"
            "  useEffect: () => {}, useRef: (v) => ({ current: v }),\n"
            "  useLayoutEffect: () => {}, useMemo: (fn) => fn(),\n"
            "  useCallback: (fn) => fn, createElement: () => null,\n"
            "};\n")
    with open(os.path.join(stub_dir, "package.json"), "w", encoding="utf-8") as f:
        f.write('{ "name": "react", "version": "0.0.0-stub", "main": "index.js" }')

    files = ["src/progress.ts", "src/theme.ts", "src/version.ts", "src/dimState.ts"]
    cmd = [node, tsc] + files + [
        "--outDir", OUT, "--module", "commonjs", "--target", "es2020",
        "--skipLibCheck", "--esModuleInterop",
    ]
    try:
        r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=180)
    except Exception as e:  # noqa: BLE001
        return node, False, "tsc 执行失败: %s" % e
    if r.returncode != 0:
        return node, False, "tsc 返回 %d: %s" % (r.returncode, (r.stderr or "")[:300])
    return node, True, ""


NODE_TEST = r"""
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
"""


def test_frontend_logic():
    print("前端纯逻辑（编译后实际调用）")

    node, ok, detail = _prepare()
    if node is None:
        print("  SKIP  %s" % detail)
        return
    check("tsc 编译纯逻辑模块", ok, detail)
    if not ok:
        return

    runner = os.path.join(OUT, "run.cjs")
    with open(runner, "w", encoding="utf-8") as f:
        f.write(NODE_TEST)

    try:
        r = subprocess.run([node, runner], cwd=ROOT, capture_output=True,
                           text=True, timeout=120, encoding="utf-8",
                           errors="replace")
    except Exception as e:  # noqa: BLE001
        check("Node 测试可执行", False, str(e))
        return

    out = (r.stdout or "") + (r.stderr or "")
    for line in out.splitlines():
        if line.strip().startswith(("PASS", "FAIL", "  PASS", "  FAIL")):
            print("  " + line.strip())
    check("Node 测试全部通过", r.returncode == 0,
          (r.stderr or "")[-300:] if r.returncode != 0 else "")


def test_frontend_limits_documented():
    """诚实记录哪些前端模块**没有**运行时测试。

    这一项看起来多余，但它防的是一种具体的错觉：
    看到「前端有测试」就以为前端都被覆盖了。

    实际情况：
      ✅ progress.ts（fmtMs）、theme.ts、version.ts、dimState.ts —— 运行时测
      ❌ uiComposition.ts —— 依赖 @decky/ui，裸 Node 解析不了
      ❌ 所有 .tsx 组件 —— 需要 React 渲染环境，没有
    """
    print("前端测试覆盖边界（诚实记录）")

    src = os.path.join(ROOT, "src")
    tested = {"progress.ts", "theme.ts", "version.ts", "dimState.ts"}
    all_ts = [f for f in os.listdir(src)
              if f.endswith((".ts", ".tsx")) and os.path.isfile(os.path.join(src, f))]

    untested = sorted(set(all_ts) - tested)
    check("已记录未测的前端模块", len(untested) > 0, "")

    # 本文件必须提到这个限制
    me = os.path.abspath(__file__)
    with open(me, encoding="utf-8") as f:
        text = f.read()
    check("本文件说明了 @decky/ui 的限制",
          "@decky/ui" in text and "ERR_MODULE_NOT_FOUND" in text, "")
    check("本文件说明了 tsx 未测", ".tsx" in text, "")

    print("    已运行时测试: %s" % ", ".join(sorted(tested)))
    print("    未测（依赖 React/@decky/ui）: %d 个文件" % len(untested))


def main():
    print("=" * 60)
    print("前端纯逻辑测试")
    print("=" * 60)
    print()

    test_frontend_logic()
    print()
    test_frontend_limits_documented()

    print()
    if FAILED:
        print("失败 %d 项：%s" % (len(FAILED), ", ".join(FAILED)))
        sys.exit(1)
    print("前端逻辑测试全部通过 ✅  （%d 项检查）" % CHECKS[0])


if __name__ == "__main__":
    main()
