"""
把插件打包成 Decky 可安装的 zip。

Decky 要求：zip 里恰好有一个 depth==1 的 plugin.json，即
    decky-bt-speaker/plugin.json
    decky-bt-speaker/main.py
    decky-bt-speaker/dist/index.js

⚠️ 重要：**必须包含 package.json，且其中 `type` 必须是 `module`。**
Decky Loader 靠这个字段决定前端加载方式（loader.py / plugin.py）：
  - 有 package.json 且 type == "module" → 按 ESM 加载（`import(url)`）
  - 没有 package.json（或 type 不是 module）→ 按旧版 IIFE 加载，
    用 `eval()` 执行 —— 而我们的产物是 ESM，eval 会直接抛
    `SyntaxError: Unexpected token 'export'`，表现为插件加载失败。

⚠️ 另一个重要点：**不要**把中文文件名打进安装包。
Decky 后端解压 zip 时按 ASCII 处理文件名，含非 ASCII 字符的路径会解压失败，
表现为「安装无反应 / 装完看不到插件」。文档类文件请留在仓库里，不要进 zip。

用法：python pack.py
"""

import os
import re
import sys
import json
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
PLUGIN_DIR_NAME = "decky-bt-speaker"
OUT_ZIP = os.path.join(os.path.dirname(ROOT), PLUGIN_DIR_NAME + ".zip")

# 只带这些文件（白名单），避免把 node_modules / 源码 / 测试塞进包里。
# 刻意不含 docs/：那里有中文文件名，会触发 Decky 解压问题。
# package.json 是**必需**的 —— 见上面说明，缺了会按 IIFE 加载导致 export 报错。
INCLUDE_FILES = [
    "plugin.json",
    "package.json",
    "main.py",
    "bt.py",
    "btutil.py",
    "screen.py",
    "inhibit.py",
    "gamescope.py",
    "dbusmini.py",
    "a2dp.py",
    "dimsession.py",
    "power.py",
    "nodes.py",
    "focus.py",
    "silence.py",
    "eq.py",
    "output.py",
    "metadata.py",
    "wifi.py",
    "quality.py",
    "bterr.py",
    "transport.py",
    "rpc_mixins.py",
    "rpcbase.py",
    "btcache.py",
    "btsignal.py",
    "dist/index.js",
    "README.md",
    "CHANGELOG.md",
    # v3.9.0：把验证手册和审查清单一起带上。
    #
    # 理由：这两个文件是**给装机的人看的** —— 用户遇到问题时，
    # 手册里有具体的排查命令，清单里说明了改了什么、哪些还没验证。
    # 不带上它们，用户在 Deck 上只能看到一堆 .py 文件。
    "VERIFY_390.md",
    "REVIEW_390.md",
    "LICENSE",
]
INCLUDE_DIRS: list[str] = []

def main():
    missing = []
    for rel in INCLUDE_FILES:
        if not os.path.isfile(os.path.join(ROOT, rel)):
            missing.append(rel)
    if missing:
        print("缺少文件：%s" % ", ".join(missing))
        print("先跑 `pnpm run build` 生成 dist/index.js")
        return 1

    if os.path.exists(OUT_ZIP):
        os.remove(OUT_ZIP)

    count = 0
    with zipfile.ZipFile(OUT_ZIP, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel in INCLUDE_FILES:
            src = os.path.join(ROOT, rel)
            arc = "%s/%s" % (PLUGIN_DIR_NAME, rel.replace(os.sep, "/"))
            zf.write(src, arc)
            count += 1
        for d in INCLUDE_DIRS:
            base = os.path.join(ROOT, d)
            for dirpath, _dirnames, filenames in os.walk(base):
                for fn in filenames:
                    src = os.path.join(dirpath, fn)
                    relp = os.path.relpath(src, ROOT).replace(os.sep, "/")
                    zf.write(src, "%s/%s" % (PLUGIN_DIR_NAME, relp))
                    count += 1

    # 自检 1：必须恰好一个 depth==1 的 plugin.json
    with zipfile.ZipFile(OUT_ZIP) as zf:
        names = zf.namelist()
    roots = [n for n in names if n.count("/") == 1 and n.endswith("plugin.json")]
    if len(roots) != 1:
        print("自检失败：depth==1 的 plugin.json 数量 = %d" % len(roots))
        return 1

    # 自检 2：目录里所有 .py（除测试/打包脚本）都必须进包，防止新增模块漏打
    packaged = set(n.split("/", 1)[1] for n in names if n.count("/") >= 1)
    # ⚠️ 这里列的是「不该进包的文件」。新增测试文件必须加进来，
    #    否则自检会误报「漏打」。
    #    判断标准：**只有插件运行时需要的模块才进包**，
    #    测试和测试辅助（如 tests_fakebus.py）都不该进。
    skip = {"pack.py", "tests_offline.py", "tests_i18n.py", "tests_bundle.py",
            "tests_api.py", "tests_rpc.py", "tests_perf.py", "tests_store.py",
            "tests_dbus.py", "tests_fakebus.py", "tests_boot.py",
            "tests_power.py", "tests_keepalive.py",
            "tests_frontend.py", "audit_assertions.py",
            "_decky_stub.py"}
    missing_modules = []
    for fn in os.listdir(ROOT):
        if fn.endswith(".py") and fn not in skip and fn not in packaged:
            missing_modules.append(fn)
    if missing_modules:
        print("自检失败：这些 Python 模块没打进包里：%s" % ", ".join(missing_modules))
        print("请把它们加到 INCLUDE_FILES")
        return 1

    # 自检 3：文件名必须是纯 ASCII。
    # Decky 解压时按 ASCII 处理路径，含中文的条目会失败 ——
    # 表现为「安装无反应」或「装完看不到插件」，而且没有任何报错提示。
    bad_names = [n for n in names if any(ord(c) > 127 for c in n)]
    if bad_names:
        print("自检失败：zip 里有非 ASCII 文件名，Decky 会解压失败：")
        for n in bad_names:
            print("  " + n)
        print("请把这些文件移出安装包（或改成英文名）。")
        return 1

    # 自检 4：必须包含后端入口与前端产物
    required = [
        "%s/main.py" % PLUGIN_DIR_NAME,
        "%s/dist/index.js" % PLUGIN_DIR_NAME,
        "%s/plugin.json" % PLUGIN_DIR_NAME,
    ]
    missing_required = [r for r in required if r not in names]
    if missing_required:
        print("自检失败：缺少必需文件：%s" % ", ".join(missing_required))
        return 1

    # 自检 5（关键）：package.json 必须存在，且 type == "module"。
    # 缺了它 Decky 会按旧版 IIFE 用 eval() 加载 ESM 产物，直接抛
    # "SyntaxError: Unexpected token 'export'"，插件在 QAM 里显示加载错误。
    pkg_entry = "%s/package.json" % PLUGIN_DIR_NAME
    if pkg_entry not in names:
        print("自检失败：zip 里没有 package.json")
        print("  Decky 靠 package.json 的 type 字段决定加载方式：")
        print("    有 package.json + type=module -> ESM 加载（import）")
        print("    没有 -> 旧版 IIFE 加载（eval），ESM 产物会报 Unexpected token 'export'")
        return 1
    with zipfile.ZipFile(OUT_ZIP) as zf:
        try:
            pkg = json.loads(zf.read(pkg_entry).decode("utf-8"))
        except Exception as e:  # noqa: BLE001
            print("自检失败：package.json 解析不了：%s" % e)
            return 1
    if pkg.get("type") != "module":
        print("自检失败：package.json 的 type 必须是 \"module\"，当前是 %r"
              % pkg.get("type"))
        print("  否则 Decky 会走 IIFE 加载，ESM 产物会报 Unexpected token 'export'")
        return 1

    # 自检 6：dist/index.js 必须是 ESM（以 import/export 结尾而非 IIFE 包装）
    with zipfile.ZipFile(OUT_ZIP) as zf:
        dist_src = zf.read("%s/dist/index.js" % PLUGIN_DIR_NAME).decode("utf-8", "replace")
    if "export {" not in dist_src and "export default" not in dist_src:
        print("警告：dist/index.js 看起来不是 ESM 产物（没有 export 语句）")
        print("  如果它是 IIFE，package.json 的 type=module 反而不对，请检查 rollup 配置")

    # 自检 8（v2.8.2 事故后新增）：不许在**模块顶层**裸调宿主 API。
    #
    # 背景
    # ----
    # v2.8.0 里写了这么一行（在模块顶层执行）：
    #
    #     const resolvedHook = findVar(f) ?? findModuleExport(f);
    #
    # rollup 用 external-globals 把 `@decky/ui` 映射成全局 `DFL`，于是产物是：
    #
    #     const resolvedHook = DFL.findVar(f) ?? DFL.findModuleExport(f);
    #
    # 但 `findVar` 是 @decky/ui **5.x** 才有的 API，旧版 loader 的 `DFL` 上
    # 没有这个函数 —— 插件一加载就 `TypeError: DFL.findVar is not a function`，
    # **整个插件包挂掉，连 QAM 面板都打不开**（真机截图确认）。
    #
    # 正确做法：把可选 API 访问包进函数，先 `typeof === "function"` 判断。
    # 这里做静态检查，把「顶层直接调用 DFL.<可能不存在的 API>」拦下来。
    #
    # 白名单是那些**所有 loader 版本都保证存在**的 UI 组件（只在渲染时用，
    # 而且即使缺失也只是渲染报错，不会导致插件加载失败）。
    SAFE_DFL = {
        "PanelSection", "PanelSectionRow", "ButtonItem", "ToggleField",
        "SliderField", "Focusable", "Navigation", "Dropdown", "Field",
        "TextField", "DialogButton", "staticClasses", "ModalRoot",
        "showModal", "joinClassNames", "gamepadDialogClasses",
        "quickAccessControlsClasses", "ScrollPanel", "ScrollPanelGroup",
        "ConfirmModal", "Menu", "MenuItem", "ProgressBar", "Spinner",
        "ToggleFieldProps", "createReactTreePatcher",
    }
    # 只检查「缩进为 0 的行」= 模块顶层
    bad_calls = []
    for raw in dist_src.splitlines():
        if raw[:1] in (" ", "\t", "/", "*"):
            continue
        for m in re.finditer(r"DFL\.([A-Za-z_$][\w$]*)", raw):
            name = m.group(1)
            if name not in SAFE_DFL:
                bad_calls.append((name, raw.strip()[:110]))
    if bad_calls:
        print("自检失败：模块顶层直接调用了不保证存在的 DFL API")
        for name, line in bad_calls:
            print("  DFL.%s  <-  %s" % (name, line))
        print()
        print("旧版 Decky loader 的 DFL 上没有这些新 API（如 findVar 是 5.x 才有的），")
        print("顶层调用会让整个插件加载失败：TypeError: DFL.xxx is not a function")
        print("修法：包进函数 + typeof 判断，例如")
        print("    const fn = (DFL as any)[\"findVar\"];")
        print("    if (typeof fn === \"function\") { ... }")
        return 1

    # 自检 9：版本号必须真的注入进产物。
    #
    # 为什么检查这个？—— 排查「装了新版还报旧错」时，界面上显示的版本号
    # 是唯一可靠的判断依据。如果注入插件失效，界面上就没有版本号，
    # 用户和作者都只能靠猜（这正是 v2.8.2 排查时踩的坑）。
    pkg_ver = ""
    try:
        with open(os.path.join(ROOT, "package.json"), encoding="utf-8") as f:
            pkg_ver = json.load(f).get("version", "")
    except Exception:  # noqa: BLE001
        pass
    meta_m = re.search(r'__BT_META__\s*=\s*(\{[^}]*\})', dist_src)
    if not meta_m:
        print("自检失败：产物里没有 __BT_META__，版本号注入失效")
        print("  检查 rollup.config.js 里的 injectMeta 插件是否还在")
        return 1
    try:
        meta = json.loads(meta_m.group(1))
    except Exception as e:  # noqa: BLE001
        print("自检失败：__BT_META__ 不是合法 JSON：%s" % e)
        return 1
    if pkg_ver and meta.get("version") != pkg_ver:
        print("自检失败：注入的版本号 %r 与 package.json 的 %r 不一致"
              % (meta.get("version"), pkg_ver))
        print("  先跑 `pnpm run build` 重新生成 dist/index.js")
        return 1
    if not meta.get("build"):
        print("自检失败：__BT_META__ 里没有 build 时间")
        return 1
    print("  版本号注入：v%s（构建 %s）" % (meta.get("version"), meta.get("build")))

    # 自检 7：plugin.json 的 name 不能含「会破坏 URL 的字符」。
    #
    # 背景（一次误判的教训）
    # --------------------
    # Decky 用 name 拼前端资源 URL（loader.py）：
    #     web.get("/plugins/{plugin_name}/dist/{path:.*}", handle_plugin_dist)
    # 前端再 `import()` 这个 URL。
    #
    # 但实测证明：**name 含空格是安全的** —— 前端会做 URL 编码，
    # 「Bluetooth Speaker」加载完全正常。
    # 所以这里只拦截真正会出问题的字符：URL 保留字符与路径分隔符。
    # 非 ASCII（中文）也放行，v2.3.0 之前的「蓝牙音箱」一直能用。
    pj_entry = "%s/plugin.json" % PLUGIN_DIR_NAME
    with zipfile.ZipFile(OUT_ZIP) as zf:
        pj = json.loads(zf.read(pj_entry).decode("utf-8"))
    pj_name = str(pj.get("name", ""))
    problems = []
    if not pj_name:
        problems.append("name 为空")
    for ch in ("/", "\\", "?", "#", "%", "&", "+"):
        if ch in pj_name:
            problems.append("含 URL 保留字符 %r（会破坏资源 URL）" % ch)
    if problems:
        print("自检失败：plugin.json 的 name 不合规（当前 %r）" % pj_name)
        for p in problems:
            print("  - " + p)
        print()
        print("Decky 用 name 拼前端资源 URL：/plugins/<name>/dist/index.js")
        print("含 URL 保留字符会导致 404，前端报：")
        print("  TypeError: Failed to fetch dynamically imported module")
        return 1

    size = os.path.getsize(OUT_ZIP)
    print("已生成 %s" % OUT_ZIP)
    print("  文件数：%d  大小：%.1f KB" % (count, size / 1024.0))
    print("  plugin.json 位置：%s" % roots[0])
    return 0


if __name__ == "__main__":
    sys.exit(main())
