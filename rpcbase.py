"""RPC 装饰器与错误包装（v3.9.0 从 main.py 抽出）。

## 为什么单独一个模块

`main.py` 的 `Plugin` 类现在继承 `rpc_mixins.py` 里的 5 个 mixin，
而 mixin 里的方法都要用 `@_safe`。如果 `_safe` 留在 `main.py`：

    main.py      → import rpc_mixins
    rpc_mixins   → import main._safe        ← 循环导入

Python 对循环导入的处理很脆（取决于导入顺序），实测直接 `NameError`。

把 `_safe` / `_err_payload` 提到这里之后依赖是单向的：

    rpc_mixins  →  rpcbase  ←  main

## 这个模块为什么不用 bt / bterr

它要能被 mixin 无条件导入。`bt` 和 `bterr` 都是 `try/except` 保护的
可选模块（缺了插件仍要能起来），如果在这里硬导入，可选性就没了。

所以 `_safe` 通过**延迟查找**取它们：

    import bt        → 由调用方在 `set_deps()` 里注入

这样这个模块本身零依赖，可以被任何一方安全导入。
"""

import functools
import traceback

# 错误字段名。前端按这三个 key 取内容（见 src/backend.ts）。
_ERR = "__bt_error__"
_ERR_KEY = "__bt_error_key__"
_ERR_CODE = "__bt_error_code__"

# 由 main.py 在初始化时注入的可选依赖。
# 不在模块顶层 import，避免破坏 bt/bterr 的「缺失也能启动」特性。
_bt = None
_bterr = None


def set_deps(bt_mod=None, bterr_mod=None):
    """注入可选依赖（`main.py` 在 import 完 bt / bterr 后调用一次）。

    为什么用注入而不是直接 import：
    ------------------------------
    `bt.py` 依赖 `decky` stub，在测试环境里是通过 sys.path 塞进去的假模块。
    如果这里顶层 `import bt`，导入时机就会早于测试准备好 stub，
    导致整个包在测试里 import 失败。
    """
    global _bt, _bterr
    if bt_mod is not None:
        _bt = bt_mod
    if bterr_mod is not None:
        _bterr = bterr_mod


def err_payload(text):
    """把错误文本包成前端可用的 dict，附带可读的 i18n key。"""
    payload = {_ERR: text}
    if _bterr is not None:
        try:
            code, key = _bterr.hint_for(text)
            if key:
                payload[_ERR_KEY] = key
                payload[_ERR_CODE] = code
        except Exception:  # noqa: BLE001
            # 翻译失败绝不能影响错误本身的回传
            pass
    return payload


def safe(fn):
    """RPC 兜底：把真实错误文本回传给前端（否则只有笼统的 Python Exception）。

    ⚠️ v3.8.4 起额外回传 `_ERR_KEY`（i18n key）和 `_ERR_CODE`（短标识）。

    为什么需要：真机上用户看到的是

        操作失败
        connect failed: Failed to connect: org.bluez.Error.Failed br-connection-unknown

    这句话既没说发生了什么，也没说该做什么。而每种 BlueZ 错误码其实都
    对应一个明确动作（忘记设备重配、等一下再试、换编码器预设……）。

    分工：**后端只认码、给 key，文案全在前端 i18n 表**。
    这样中文不会写进 Python，也不会和 i18n 表脱钩。
    """

    @functools.wraps(fn)
    async def wrapper(self, *args, **kwargs):
        if _bt is None:
            return {_ERR: "Backend initialization failed: the bt module is not loaded"}
        try:
            return await fn(self, *args, **kwargs)
        except _bt.BtError as e:
            _log_safe(self, "RPC %s failed: %s" % (getattr(fn, "__name__", "?"), e))
            return err_payload(str(e))
        except Exception as e:  # noqa: BLE001
            tb = traceback.format_exc()
            _log_safe(self, "RPC %s raised: \n%s" % (getattr(fn, "__name__", "?"), tb))
            return err_payload("%s: %s" % (type(e).__name__, e))

    return wrapper


def _log_safe(inst, msg):
    """调用实例的 `_log`；它不存在时静默（测试里的假实例可能没有）。"""
    try:
        log = getattr(inst, "_log", None)
        if callable(log):
            log(msg)
    except Exception:  # noqa: BLE001
        pass
