"""保活与静音守卫测试（v3.9.0）。

## 为什么单独测

`_keep_alive_loop` 每 15 秒跑一次，做两件**完全独立**的事：

1. **可被发现保活** —— BlueZ 的 `DiscoverableTimeout` 默认 180 秒，
   到期就自动关闭可发现。不复查的话，用户配对完过几分钟就搜不到了。
2. **静音守卫** —— 对端停止推流后自动断开，省电。

这两件事**必须解耦**。v3.3.1 修过一个真实 bug：静音守卫写在
`if not discoverable: continue` 之后，于是用户一关掉「可被发现」
（配对完成后很常见的选择），静音断开也跟着失效了。

## 这个测试怎么测「不产生即时反馈」的逻辑

保活和静音断开都**不弹任何提示**：
- 保活失败 → 用户只是「搜不到设备了」
- 静音断开失败 → 设备一直连着，电池慢慢耗光

所以必须断言「**该做的事真的做了**」，而不是「没抛异常」。

用三样替身：
- `FakeBz` 记录调用（`show` / `set_discoverable` / `start_agent` / `device_action`）
- `FakeGuard` 控制 `observe()` 的返回值（模拟「超时了」）
- 直接调 `_keep_discoverable()` / `_check_silence()`，绕开 15 秒 sleep

## 为什么不用假时钟

`asyncio.sleep(15)` 在循环里，但循环体只有两行 `if`。与其伪造时钟，
不如**直接调那两个方法** —— 被测逻辑在方法里，循环只是调度。
这样测试是同步的、瞬间完成的，也不会因为「刚好在 sleep 中间」而 flaky。
"""

import asyncio
import os
import shutil
import sys
import traceback

ROOT = os.path.dirname(os.path.abspath(__file__))

FAILED = []
CHECKS = [0]


def check(name, ok, detail=""):
    CHECKS[0] += 1
    if ok:
        print("  PASS  %s" % name)
    else:
        print("  FAIL  %s  %s" % (name, detail))
        FAILED.append(name)


class FakeBz:
    def __init__(self, powered=True, discoverable=True, agent_up=True):
        self.powered = powered
        self.discoverable = discoverable
        self.agent_up = agent_up
        self.devices = []
        self.calls = []

    async def show(self, force=False):
        self.calls.append("show")
        return {"powered": self.powered, "discoverable": self.discoverable}

    async def set_discoverable(self, on):
        self.calls.append("set_discoverable:%s" % on)
        self.discoverable = on
        return True

    async def start_agent(self):
        self.calls.append("start_agent")
        self.agent_up = True
        return True

    def agent_alive(self):
        return self.agent_up

    async def list_devices(self, flt=""):
        self.calls.append("list_devices:%s" % flt)
        if flt == "Connected":
            return list(self.devices)
        return []

    async def device_action(self, mac, action):
        self.calls.append("device_action:%s:%s" % (mac, action))
        return True


class FakeGuard:
    """假静音守卫。

    `timeout_after` 次 `observe(active=False)` 之后返回 True（表示该断开了）。
    """

    def __init__(self, enabled=True, timeout_after=2):
        self.enabled = enabled
        self._timeout_after = timeout_after
        self._silent_count = 0
        self.observations = []

    def observe(self, active):
        self.observations.append(active)
        if active:
            self._silent_count = 0
            return False
        self._silent_count += 1
        return self._silent_count >= self._timeout_after

    def reset(self):
        self._silent_count = 0


def _install_stub():
    stub = os.path.join(ROOT, "_decky_stub.py")
    if not os.path.exists(stub):
        return False
    tmp = os.path.join(ROOT, "_decky_ka_tmp.py")
    shutil.copy(stub, tmp)
    try:
        sys.modules["decky"] = __import__("_decky_ka_tmp")
    except Exception:  # noqa: BLE001
        return False
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    return True


def test_keep_discoverable():
    """可发现保活：agent 死了要重启、可发现掉了要恢复。"""
    print("可发现保活")

    if not _install_stub():
        print("  SKIP  找不到 _decky_stub.py")
        return
    sys.path.insert(0, ROOT)
    try:
        import main
    except Exception as e:  # noqa: BLE001
        check("模块可导入", False, "%s: %s" % (type(e).__name__, e))
        return
    check("模块可导入", True)

    async def _run():
        p = main.Plugin()
        await asyncio.wait_for(p._main(), timeout=30)
        return p

    try:
        p = asyncio.run(_run())
    except Exception as e:  # noqa: BLE001
        check("Plugin 可启动", False, "%s: %s" % (type(e).__name__, e))
        return
    check("Plugin 可启动", True)

    # ---- 场景 1：agent 死了 + 可发现掉了 ----
    async def _case1():
        p.bz = FakeBz(powered=True, discoverable=False, agent_up=False)
        await asyncio.wait_for(p._keep_discoverable(), timeout=15)
        return p.bz

    try:
        bz = asyncio.run(_case1())
    except Exception as e:  # noqa: BLE001
        check("保活可执行", False, "%s: %s" % (type(e).__name__, e))
        print(traceback.format_exc())
        return

    check("保活可执行", True)
    check("agent 死了会重启", "start_agent" in bz.calls, str(bz.calls))
    check("可发现掉了会恢复",
          "set_discoverable:True" in bz.calls, str(bz.calls))
    check("恢复后可发现为真", bz.discoverable is True, "")

    # ---- 场景 2：一切正常，不该有多余操作 ----
    async def _case2():
        p.bz = FakeBz(powered=True, discoverable=True, agent_up=True)
        await asyncio.wait_for(p._keep_discoverable(), timeout=15)
        return p.bz

    try:
        bz2 = asyncio.run(_case2())
    except Exception as e:  # noqa: BLE001
        check("正常时不报错", False, "%s: %s" % (type(e).__name__, e))
        return

    check("正常时不重启 agent", "start_agent" not in bz2.calls, str(bz2.calls))
    check("正常时不重设可发现",
          not any("set_discoverable" in c for c in bz2.calls), str(bz2.calls))

    # ---- 场景 3：适配器关着，不该设可发现（会失败）----
    async def _case3():
        p.bz = FakeBz(powered=False, discoverable=False, agent_up=True)
        await asyncio.wait_for(p._keep_discoverable(), timeout=15)
        return p.bz

    try:
        bz3 = asyncio.run(_case3())
    except Exception as e:  # noqa: BLE001
        check("适配器关着时不报错", False, "%s: %s" % (type(e).__name__, e))
        return

    check("适配器关着时不设可发现",
          not any("set_discoverable" in c for c in bz3.calls), str(bz3.calls))


def test_silence_guard():
    """静音守卫：对端停止推流超时后断开。"""
    print("静音守卫")

    if "main" not in sys.modules:
        print("  SKIP  main 未加载")
        return
    main = sys.modules["main"]

    async def _run():
        p = main.Plugin()
        await asyncio.wait_for(p._main(), timeout=30)
        return p

    try:
        p = asyncio.run(_run())
    except Exception as e:  # noqa: BLE001
        check("Plugin 可启动", False, "%s: %s" % (type(e).__name__, e))
        return

    # 静音守卫依赖 silence.read_node_states()，开发机上会返回 None，
    # 然后退回 nodes.has_external_source(wpctl 文本)。两种都不可用时
    # 会走 except 分支直接 return —— 那时不会有任何断开动作。
    #
    # 为了测「超时后真的断开」，这里直接替换 guard 并桩掉状态读取。
    import silence as silence_mod

    orig_read = silence_mod.read_node_states

    async def _case_timeout():
        # 桩掉状态读取：返回「有节点但都不活跃」
        async def _fake_states():
            return [{"name": "bluez_input.AA", "active": False}]
        silence_mod.read_node_states = _fake_states

        p.bz = FakeBz()
        p.bz.devices = [{"mac": "AA:BB:CC:DD:EE:FF", "name": "Phone",
                         "connected": True}]
        p.guard = FakeGuard(enabled=True, timeout_after=1)
        await asyncio.wait_for(p._check_silence(), timeout=15)
        return p.bz, p.guard

    try:
        bz, guard = asyncio.run(_case_timeout())
    except Exception as e:  # noqa: BLE001
        check("静音检查可执行", False, "%s: %s" % (type(e).__name__, e))
        print(traceback.format_exc())
        silence_mod.read_node_states = orig_read
        return
    finally:
        silence_mod.read_node_states = orig_read

    check("静音检查可执行", True)
    check("观察到「不活跃」", guard.observations == [False], str(guard.observations))
    check("超时后断开了设备",
          any("device_action" in c and "disconnect" in c for c in bz.calls),
          str(bz.calls))
    check("断开后重置了计时器",
          guard._silent_count == 0, str(guard._silent_count))

    # ---- 有音频在播时不该断开 ----
    async def _case_active():
        async def _fake_states():
            return [{"name": "bluez_input.AA", "active": True}]
        silence_mod.read_node_states = _fake_states

        p.bz = FakeBz()
        p.bz.devices = [{"mac": "AA:BB:CC:DD:EE:FF", "name": "Phone",
                         "connected": True}]
        p.guard = FakeGuard(enabled=True, timeout_after=1)
        await asyncio.wait_for(p._check_silence(), timeout=15)
        return p.bz, p.guard

    try:
        bz2, guard2 = asyncio.run(_case_active())
    except Exception as e:  # noqa: BLE001
        check("有音频时不报错", False, "%s: %s" % (type(e).__name__, e))
        silence_mod.read_node_states = orig_read
        return
    finally:
        silence_mod.read_node_states = orig_read

    check("观察到「活跃」", guard2.observations == [True], str(guard2.observations))
    check("有音频时不断开",
          not any("disconnect" in c for c in bz2.calls), str(bz2.calls))



def _strip_docstring(src):
    """剥掉函数源码里的 docstring，只留可执行代码。

    为什么需要：这个函数的 docstring 描述了 v3.3.1 修的 bug，
    里面有 `if not discoverable: continue` 这样的**示例代码**。
    直接对整段源码做子串匹配会把注释当成代码，产生假警报。

    用 ast 取函数体、跳过第一个 Expr（docstring），再 unparse 回源码 ——
    比手写正则可靠。
    """
    import ast
    try:
        tree = ast.parse(_dedent(src))
    except SyntaxError:
        return src
    fn = tree.body[0] if tree.body else None
    if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and fn.body:
        first = fn.body[0]
        if (isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)):
            fn.body = fn.body[1:]
    return ast.unparse(tree)


def _dedent(src):
    """去掉公共缩进（`inspect.getsource` 返回的代码带 4 空格缩进）。"""
    import textwrap
    return textwrap.dedent(src)


def test_discoverable_and_silence_are_decoupled():
    """v3.3.1 的回归：关掉「可被发现」不能连带静音守卫失效。

    这是真机 bug：静音守卫原来写在 `if not discoverable: continue` 之后，
    用户配对完成后关掉「可被发现」（很常见的操作），
    「静音自动断开」这个完全不相关的功能也跟着失效了 ——
    而且没有任何提示，用户只会觉得「这功能没用」。
    """
    print("解耦回归（v3.3.1）")

    if "main" not in sys.modules:
        print("  SKIP  main 未加载")
        return
    main = sys.modules["main"]

    import inspect
    try:
        src = inspect.getsource(main.Plugin._keep_alive_loop)
    except Exception as e:  # noqa: BLE001
        check("能读到循环源码", False, str(e))
        return

    check("能读到循环源码", True)

    # ⚠️ 必须先剥掉 docstring 再判断 ——
    #    docstring 里**描述了**那个历史 bug（含 "continue" 字样），
    #    直接搜 `"continue" in src` 会命中注释而不是代码。
    #    我第一次就是这么写的，测试报「可能又嵌套了」—— 假警报。
    body = _strip_docstring(src)

    check("可发现判断存在", "discoverable" in body, "")
    check("静音判断存在", "_check_silence" in body, "")
    check("静音守卫不在可发现分支内部（解耦）",
          "continue" not in body, "代码里还有 continue，可能又嵌套了")

    # 两个 if 应该在同一缩进层级（并列而非嵌套）
    lines = [ln for ln in body.splitlines() if ln.strip().startswith("if ")]
    indents = set(len(ln) - len(ln.lstrip()) for ln in lines)
    check("两个判断同级缩进（并列而非嵌套）",
          len(indents) == 1, "缩进层级: %s" % sorted(indents))


def main():
    print("=" * 60)
    print("保活与静音守卫")
    print("=" * 60)
    print()

    test_keep_discoverable()
    print()
    test_silence_guard()
    print()
    test_discoverable_and_silence_are_decoupled()

    print()
    if FAILED:
        print("失败 %d 项：%s" % (len(FAILED), ", ".join(FAILED)))
        sys.exit(1)
    print("保活与静音测试全部通过 ✅  （%d 项检查）" % CHECKS[0])


if __name__ == "__main__":
    main()
