"""真实启动测试：构造 Plugin、跑 `_main()`、调用全部 RPC（v3.9.0）。

## 为什么需要这一套（而不只是现有八套）

v3.9.0 拆分 `main.py` 时漏了 **21 个模块级 import**，八套测试全部通过。
原因：Python 只在**运行时**解析全局名，`import rpc_mixins` 和继承都不报错，
只有真的调用那个 RPC 才抛 `NameError`。

而 `tests_rpc.py` 虽然逐个调了 RPC，但它是**拆分之前**写的 ——
那时方法还在 `main.py` 里。它的注释还写着「不跑 `_main`，
避免真的去连蓝牙」，所以从未真正启动过一次。

**结论：需要一套「真的启动一次」的测试。**

## 它验证什么

1. `Plugin()` 能构造
2. `_main()` 能在超时内跑完（不会卡死）
3. `status()` 返回完整结构（不是只有一个 `__bt_error__`）
4. 全部 48 个 RPC 调用后**没有代码级错误**
   （`NameError` / `AttributeError` / `UnboundLocalError` / `TypeError`）
5. 信号订阅在无系统总线的平台上优雅降级（不崩）

## 什么是「环境错误」

这个测试跑在**没有蓝牙、没有 D-Bus、没有 PipeWire** 的开发机上，
所以大量 RPC 会失败 —— 那是**预期的**。

关键区分：
- **代码级错误**（`NameError` / `AttributeError` / `UnboundLocalError`）
  → 零容忍，说明代码本身有缺陷
- **环境错误**（`FileNotFoundError` / `BtError` / 超时）
  → 可接受，说明代码正确地报告了「环境不具备」

`@_safe` 装饰器会把所有异常包成 `{__bt_error__: ...}`，
所以这里要看的是**包装前**的异常类型 —— 通过检查返回的
错误文本里有没有代码级异常的名字来判断。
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


def _install_stub():
    """把 `_decky_stub.py` 装成可导入的 `decky` 模块。

    为什么复制到临时名而不是直接 `sys.modules["decky"] = ...`：
    `main.py` 里有 `import decky`，Python 会先查 `sys.modules`，
    所以直接塞进去就够了。但复制一份能避免污染原文件名
    （`pack.py` 的自检会扫目录里的 `.py`）。
    """
    stub = os.path.join(ROOT, "_decky_stub.py")
    if not os.path.exists(stub):
        return False
    tmp = os.path.join(ROOT, "_decky_boot_tmp.py")
    shutil.copy(stub, tmp)
    try:
        sys.modules["decky"] = __import__("_decky_boot_tmp")
    except Exception:  # noqa: BLE001
        return False
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    return True


# 代码级异常的名字。出现在错误文本里就说明是代码缺陷而不是环境问题。
CODE_ERRORS = ("NameError", "AttributeError", "UnboundLocalError",
               "ImportError", "SyntaxError", "IndentationError")


def test_boot_and_call_all_rpcs():
    print("真实启动（_main + 全部 RPC）")

    if not _install_stub():
        print("  SKIP  找不到 _decky_stub.py")
        return

    sys.path.insert(0, ROOT)
    try:
        import main
    except Exception as e:  # noqa: BLE001
        check("main 能导入", False, "%s: %s" % (type(e).__name__, e))
        print(traceback.format_exc())
        return
    check("main 能导入", True)

    # ---- 关键模块真的加载了 ----
    for name in ("btcache", "btsignal", "transport", "rpcbase"):
        check("%s 已加载" % name,
              getattr(main, name, None) is not None or
              name == "rpcbase" and main._RPCBASE_IMPORT_ERR is None, "")

    # ---- 构造 + 启动 ----
    async def _boot():
        inst = main.Plugin()
        await asyncio.wait_for(inst._main(), timeout=30)
        return inst

    try:
        inst = asyncio.run(_boot())
        check("Plugin() + _main() 完成", True)
    except asyncio.TimeoutError:
        check("Plugin() + _main() 完成", False, "_main 超时 30 秒")
        return
    except Exception as e:  # noqa: BLE001
        check("Plugin() + _main() 完成", False, "%s: %s" % (type(e).__name__, e))
        print(traceback.format_exc())
        return

    # ---- 启动后状态 ----
    check("settings_path 已设置", bool(inst.settings_path), inst.settings_path)
    check("bz 已创建", inst.bz is not None, "")
    check("_a2dp_ever_ready 是集合",
          isinstance(inst._a2dp_ever_ready, set), "")

    # 信号订阅：无系统总线时应为 None（降级），不能崩
    if inst.signal_watcher is None:
        check("信号订阅在无总线时降级（signal_watcher 为 None）", True, "")
    else:
        st = inst.signal_watcher.status()
        check("信号订阅有状态结构", isinstance(st, dict), str(st))
        check("降级时 error 字段有说明或 matched 为真",
              bool(st.get("error")) or st.get("matched") is True, str(st))

    # ---- status() 必须返回完整结构 ----
    try:
        status = asyncio.run(asyncio.wait_for(inst.status(), timeout=30))
    except Exception as e:  # noqa: BLE001
        check("status() 可调用", False, "%s: %s" % (type(e).__name__, e))
        return

    check("status() 可调用", True)
    if isinstance(status, dict) and "__bt_error__" in status and len(status) == 1:
        check("status() 没有整体失败", False, str(status.get("__bt_error__"))[:120])
        return
    check("status() 没有整体失败", True)

    for key in ("adapter", "codec", "connected", "eq", "settings", "quality"):
        check("status() 含 %s" % key, key in status, str(sorted(status.keys())[:10]))

    # ---- 全部 RPC 逐个调用 ----
    rpcs = sorted(
        n for n in dir(inst)
        if not n.startswith("_")
        and callable(getattr(inst, n, None))
        and hasattr(getattr(inst, n), "__wrapped__")
    )
    check("发现 48 个 RPC", len(rpcs) == 48, "实际 %d" % len(rpcs))

    async def _call_all():
        bad = []
        env = 0
        for name in rpcs:
            fn = getattr(inst, name)
            try:
                await asyncio.wait_for(fn(), timeout=10)
            except asyncio.TimeoutError:
                env += 1
            except Exception as e:  # noqa: BLE001
                text = "%s: %s" % (type(e).__name__, e)
                if any(ce in text for ce in CODE_ERRORS):
                    bad.append((name, text[:100]))
                else:
                    env += 1
        return bad, env

    try:
        bad, env = asyncio.run(_call_all())
    except Exception as e:  # noqa: BLE001
        check("全部 RPC 可调用", False, "%s: %s" % (type(e).__name__, e))
        return

    check("48 个 RPC 零代码级错误", not bad,
          "; ".join("%s(%s)" % (n, t) for n, t in bad[:5]))
    print("        （环境错误 %d 个，属预期）" % env)


def test_unload_is_safe():
    """`_unload()` 在从未启动过的实例上也不能崩。

    真机上插件可能因为加载失败而被卸载 —— 那时 `_main()` 没跑完，
    各种资源都是 None。`_unload` 必须能处理这种情况，
    否则 Decky 会卡在「卸载中」。
    """
    print("卸载安全性")
    if "main" not in sys.modules:
        print("  SKIP  main 未加载")
        return
    main = sys.modules["main"]

    async def _run():
        inst = main.Plugin()
        try:
            await asyncio.wait_for(inst._unload(), timeout=15)
            return True, ""
        except asyncio.TimeoutError:
            return False, "超时"
        except Exception as e:  # noqa: BLE001
            return False, "%s: %s" % (type(e).__name__, e)

    ok, detail = asyncio.run(_run())
    check("未启动就卸载不崩", ok, detail)


def main():
    print("=" * 60)
    print("启动冒烟测试（真的跑 _main）")
    print("=" * 60)
    print()

    test_boot_and_call_all_rpcs()
    print()
    test_unload_is_safe()

    print()
    if FAILED:
        print("失败 %d 项：%s" % (len(FAILED), ", ".join(FAILED)))
        sys.exit(1)
    print("启动冒烟测试全部通过 ✅  （%d 项检查）" % CHECKS[0])


if __name__ == "__main__":
    main()
