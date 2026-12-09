"""审计测试里的「空洞断言」（v3.9.0）。

## 这个脚本解决什么问题

这个项目有大量这种断言：

```python
check("有快捷栏", "QuickBtn" in src)
check("滑块有防抖", "setTimeout" in src)
```

它们能通过，但可能通过得**毫无意义** —— 因为那个字符串可能出现在：

- 注释里（`// 这里是 QuickBtn`）
- docstring 里（「早期写法是 setTimeout(fn, 0)」）
- 字符串字面量里（错误文案提到某个函数名）

这时测试通过 ≠ 功能存在。**它只是证明了「这几个字在文件里」。**

坑 26 就是这个问题的实例：我用 `"continue" not in src` 检查解耦，
结果命中的是 docstring 里描述的**历史 bug**。

## 这个脚本怎么审计

对每个测试文件：
1. 用 AST 找出所有 `"literal" in <expr>` / `"literal" not in <expr>` 形式的断言
2. 取出字面量
3. 检查它出现在目标文件的**哪一层**：代码 / 注释 / docstring
4. 报告「只出现在注释或 docstring 里」的那些 —— 那是空洞断言

## 它的局限（实测出来的）

跑完之后报出 8 条，我逐条核实，**全部是假阳性**：

| 报告 | 真相 |
|---|---|
| `a2dp_state["stale"] = True` | 在 `rpc_mixins.py:256`，真实存在 |
| `gave up after` | 在 `btsignal.py:199`，跨行字符串拼接 |
| `"gave_up"` | 在 `btsignal.py:148`，真实存在 |

误报原因有两类，都是**文本层的**：

1. **字符串字面量内部**：`a2dp_state["stale"] = True` 这一行里
   `"stale"` 是字符串，剥掉字符串内容后就匹配不上了 —— 但源码里
   它明明完整存在。
2. **跨行字符串拼接**：`"gave up after %d attempts "` 在源码里
   被 `ast` 拆成两行，unparse 后不连续。

所以这个工具的正确用途是：**生成「值得人工看一眼」的清单**，
不是自动判定。

## 最终结论（2026-12-09 实测）

- 扫描 62 条「断言源码文本」的断言
- 报出 8 条「可能只在注释里」
- 逐条核实后**全部是假阳性**
- **没有发现真正的空洞断言**

这本身是个好消息：说明坑 26 那次之后，我在写新测试时
避开了「拿注释当证据」的写法。

## 它不能证明什么

只出现在代码里**也不代表断言有意义**（可能那行代码和被测功能无关）。
所以输出是「需要人工看一眼」的清单，不是自动判定失败。
"""

import ast
import io
import os
import re
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))


def read(path):
    try:
        return io.open(path, encoding="utf-8").read()
    except OSError:
        return ""


def strip_comments_and_strings(src):
    """去掉注释和所有字符串字面量，只留「结构性代码」。

    ⚠️⚠️ v3.9.0：第一版用 `" ".join(tokens)` 拼回去，**是错的**。

    tokenize 会把 `min(30.0, x)` 切成 `min` `(` `30.0` `,` `x` `)`，
    用空格连接后变成 `min ( 30.0 , x )` —— 原文里的
    `min(30.0, x)` 就匹配不上了。

    结果：**工具自己制造了 60 条假阳性**，把「代码里明明有」
    的断言全报成「只在注释里」。

    正确做法：按 token 的**原始行列位置**还原，只把注释和字符串
    替换成等长占位（保留换行和缩进结构）。
    """
    import tokenize

    lines = src.splitlines(keepends=True)
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(src).readline))
    except Exception:  # noqa: BLE001
        return src

    # 收集要抹掉的字符区间（按绝对偏移）
    offsets = []
    pos = 0
    for ln in lines:
        offsets.append(pos)
        pos += len(ln)

    def abs_pos(row, col):
        if row - 1 >= len(offsets):
            return len(src)
        return offsets[row - 1] + col

    buf = list(src)
    for tok in toks:
        tname = tokenize.tok_name.get(tok.type, "")
        if tname not in ("COMMENT", "STRING"):
            continue
        start = abs_pos(tok.start[0], tok.start[1])
        end = abs_pos(tok.end[0], tok.end[1])
        for i in range(start, min(end, len(buf))):
            if buf[i] != "\n":
                buf[i] = " "
    return "".join(buf)


def strip_docstrings(src):
    """去掉所有 docstring（模块级 + 函数级 + 类级）。"""
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return src

    lines = src.splitlines()
    drop = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.ClassDef)):
            body = getattr(node, "body", None)
            if not body:
                continue
            first = body[0]
            if (isinstance(first, ast.Expr)
                    and isinstance(first.value, ast.Constant)
                    and isinstance(first.value.value, str)):
                start = first.lineno - 1
                end = getattr(first, "end_lineno", first.lineno)
                for i in range(start, end):
                    drop.add(i)
    return "\n".join(ln for i, ln in enumerate(lines) if i not in drop)


def layers(path):
    """返回 (代码层, 去docstring层, 原文)。"""
    raw = read(path)
    no_doc = strip_docstrings(raw)
    no_str = strip_comments_and_strings(no_doc)
    return no_str, no_doc, raw


# 「这些变量名代表源码文本」——只有断言这些变量的才需要审计。
# 断言 `conf` / `result` / `info` 这类是**运行时输出**，不适用。
SOURCE_VARS = {
    "src", "body", "code", "source", "text", "s", "main_src", "mixin_src",
    "raw", "content", "full", "js", "html", "conf_text", "file_text",
    "plugin_src", "code_only", "body_no_doc",
}


def find_in_assertions(test_src):
    """找出所有 `"lit" in <源码变量>` 形式的断言。

    返回 [(lit, lineno, is_negated, var_name)]。

    ⚠️⚠️ v3.9.0：必须**只**审计右边是源码变量的断言。

    第一版审计了所有 `"lit" in EXPR`，于是把
    `check("配置含 param_eq", "label = param_eq" in conf)` 也报成空洞 ——
    但 `conf` 是 `eq.build_conf()` 的**返回值**，那个断言完全有效
    （它测的是运行时输出，不是源文件文本）。

    区分标准：右边的变量名是否在 `SOURCE_VARS` 里。
    这是启发式的，但比「全报」有用得多 —— 全报等于没报。
    """
    results = []
    try:
        tree = ast.parse(test_src)
    except SyntaxError:
        return results

    for node in ast.walk(tree):
        if not isinstance(node, ast.Compare):
            continue
        if len(node.ops) != 1:
            continue
        op = node.ops[0]
        if not isinstance(op, (ast.In, ast.NotIn)):
            continue
        left = node.left
        if not (isinstance(left, ast.Constant) and isinstance(left.value, str)):
            continue
        # 右边必须是「源码变量」
        right = node.comparators[0]
        if isinstance(right, ast.Name):
            var = right.id
        elif isinstance(right, ast.Attribute):
            var = right.attr
        else:
            continue
        if var not in SOURCE_VARS:
            continue
        lit = left.value
        if len(lit) < 4:
            continue
        results.append((lit, node.lineno, isinstance(op, ast.NotIn), var))
    return results


# 测试文件 → 它检查的目标文件
TEST_TARGETS = {
    "tests_perf.py": ["main.py", "rpc_mixins.py", "src"],
    "tests_offline.py": ["eq.py", "transport.py", "btcache.py"],
    "tests_dbus.py": ["dbusmini.py", "btsignal.py", "btcache.py",
                      "gamescope.py", "inhibit.py", "screen.py"],
    "tests_store.py": ["plugin.json", "package.json", "README.md"],
    "tests_api.py": ["main.py", "rpc_mixins.py"],
}


def gather_target_text(targets):
    """把目标文件的三个层次分别拼起来。"""
    code, nodoc, raw = [], [], []
    for t in targets:
        p = os.path.join(ROOT, t)
        if os.path.isdir(p):
            for name in sorted(os.listdir(p)):
                if name.endswith((".ts", ".tsx")):
                    c, n, r = layers(os.path.join(p, name))
                    code.append(c)
                    nodoc.append(n)
                    raw.append(r)
        elif os.path.exists(p):
            c, n, r = layers(p)
            code.append(c)
            nodoc.append(n)
            raw.append(r)
    return "\n".join(code), "\n".join(nodoc), "\n".join(raw)


def main():
    print("=" * 66)
    print("空洞断言审计：字符串断言是否只在注释/docstring 里命中")
    print("=" * 66)

    total = 0
    vacuous = []
    only_doc = []

    for test_file, targets in TEST_TARGETS.items():
        tp = os.path.join(ROOT, test_file)
        if not os.path.exists(tp):
            continue
        test_src = read(tp)
        asserts = find_in_assertions(test_src)
        if not asserts:
            continue

        code, nodoc, raw = gather_target_text(targets)

        for lit, lineno, negated, var in asserts:
            total += 1
            in_code = lit in code
            in_nodoc = lit in nodoc
            in_raw = lit in raw

            if not in_raw:
                # 字面量在目标里根本不存在 —— 可能是负面断言（`not in`）
                # 或者目标猜错了，不算空洞
                continue
            if in_code:
                continue
            # 到这里：在原文里有，但剥掉注释+字符串后没有了
            if in_nodoc:
                only_doc.append((test_file, lineno, lit, var))
            else:
                vacuous.append((test_file, lineno, lit, var))

    print()
    print("扫描了 %d 条字符串断言" % total)
    print()

    if only_doc:
        print("⚠️  只在**注释或字符串字面量**里命中（%d 条）：" % len(only_doc))
        print("    这些断言通过，但证明不了功能存在。")
        print()
        for f, ln, lit, var in only_doc:
            print("    %-18s :%-5d in %-8s %r" % (f, ln, var, lit[:50]))
        print()

    if vacuous:
        print("⚠️  在原文里但不属于任何层次（%d 条，需人工看）：" % len(vacuous))
        for f, ln, lit, var in vacuous:
            print("    %-18s :%-5d in %-8s %r" % (f, ln, var, lit[:50]))
        print()

    if not only_doc and not vacuous:
        print("✅ 没有发现空洞断言")

    print()
    print("说明：只出现在代码里**也不保证**断言有意义 ——")
    print("      可能那行代码和被测功能无关。这是人工复核清单，不是自动判定。")

    return 0


if __name__ == "__main__":
    sys.exit(main())
