# -*- coding: utf-8 -*-
"""Origin COM 导出的可进程隔离实现（v3.3.9）。

**为什么独立成模块**：`OriginExt._OriginExt.pyd` 在 Origin 忙/异常时可能
访问违例（0xC0000005），Python 无法捕获，进程会被 Windows 直接终止。v3.3.9
起 GUI 只把导出的数据快照交给 `origin_helper` 子进程，由本模块在子进程里执行
COM；子进程崩溃/挂起不再影响主窗口（见 docs/origin-isolation-plan.md）。

本模块**不 import Qt 与 originpro**（originpro 只在函数内惰性 import），因此
GUI 进程 import 它是安全的；数值/列结构/重试语义与 v3.1.1/v3.1.2 逐行一致。

对外入口：
* :func:export —— payload -> result dict（ok/error/type/hresult/... 与 v3.1.2 同）；
* :func:run_with_retry / wait_until_ready / ensure_application / write_columns ——
  供 `QtApp._origin_*` 薄封装与 `tools/check_ui_qt_origin.py` 使用；
* :func:append_log / default_log_path —— 导出诊断日志；
* :func:suppress_crash_dialogs —— helper 子进程里屏蔽 COM 崩溃的 WER 弹窗。
"""
import os
import tempfile
import threading
import time
import traceback
from datetime import datetime

import numpy as np

# COM 瞬时错误（Origin 忙/未就绪）：可重试
TRANSIENT_HRESULTS = (0x80010001,   # RPC_E_CALL_REJECTED
                      0x8001010A,   # RPC_E_SERVERCALL_RETRYLATER
                      0x8001010D)   # RPC_E_CANTCALLOUT_ININPUTSYNCCALL
RETRY_DELAYS = (0.5, 1.0, 2.0, 5.0, 10.0)
MAX_ATTEMPTS = 6
# Origin 冷启动（首次导出）实测可达 ~34 s；helper 进程隔离后 ensure 只跑一次，
# 因此就绪窗口放宽到 60 s，避免慢启动机器一次超时即失败（helper 总超时 180 s）。
READY_TIMEOUT = 60.0
READY_INTERVAL = 0.5
LOG_FILENAME = "TA_Data_Viewer_origin_export.log"

# Windows 进程错误模式：抑制 COM 崩溃时的 WER/系统错误对话框
_SEM_FAILCRITICALERRORS = 0x0001
_SEM_NOGPFAULTERRORBOX = 0x0002


class OriginNotReadyError(RuntimeError):
    """Origin 未就绪/无法创建工作表（可重试；不暴露 AttributeError）。"""


def suppress_crash_dialogs():
    """helper 子进程启动即调用：COM 崩溃时不要弹 Windows 错误对话框。"""
    if os.name != "nt":
        return False
    try:
        import ctypes
        ctypes.windll.kernel32.SetErrorMode(
            _SEM_FAILCRITICALERRORS | _SEM_NOGPFAULTERRORBOX)
        return True
    except Exception:       # noqa: BLE001 - 屏蔽失败不影响导出
        return False


def default_log_path():
    """Origin 导出诊断日志：prefs 目录（用户可访问），否则 %TEMP%。"""
    base = None
    try:
        from ..io.prefs import prefs_path
        candidate = os.path.dirname(prefs_path())
        if candidate:
            base = candidate
    except Exception:       # noqa: BLE001 - 日志路径绝不能影响导出
        base = None
    if not base:
        base = tempfile.gettempdir()
    return os.path.join(base, LOG_FILENAME)


def append_log(text, preferred=None):
    """Append one diagnostic line; fall back to %TEMP% when prefs is read-only.

    Returns the path actually written, or None when every candidate failed.
    """
    preferred = preferred or default_log_path()
    fallback = os.path.join(tempfile.gettempdir(), LOG_FILENAME)
    candidates = [preferred]
    if os.path.normcase(preferred) != os.path.normcase(fallback):
        candidates.append(fallback)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for path in candidates:
        try:
            directory = os.path.dirname(os.path.abspath(path))
            if directory:
                os.makedirs(directory, exist_ok=True)
            with open(path, "a", encoding="utf-8") as handle:
                handle.write("[%s] %s\n" % (stamp, str(text).rstrip()))
            return path
        except Exception:       # noqa: BLE001 - 继续尝试下一个位置
            continue
    return None


class _Logger:
    """把日志行写到 preferred 路径（失败回退 %TEMP%）并记录实际路径。"""

    def __init__(self, preferred=None):
        self.preferred = preferred or default_log_path()
        self.actual = None

    def __call__(self, text):
        path = append_log(text, self.preferred)
        if path:
            self.actual = path
        return path

    def path(self):
        return self.actual or self.preferred


def error_details(exc):
    """Exception -> {message,type,hresult,hresult_int}（pywintypes.com_error 带 hresult）。"""
    hresult = getattr(exc, "hresult", None)
    args = getattr(exc, "args", ()) or ()
    if hresult is None:
        for arg in args:
            if isinstance(arg, int):
                hresult = arg
                break
    message = str(exc) or (str(args[0]) if args else type(exc).__name__)
    # pywintypes.com_error 的 str() 是整段 tuple；取第二项人可读文案
    if (len(args) >= 2 and isinstance(args[1], str) and args[1]
            and not isinstance(exc, OriginNotReadyError)):
        message = args[1]
    hresult_int = hresult if isinstance(hresult, int) else None
    return {"message": message,
            "type": type(exc).__name__,
            "hresult": ("0x%08X" % (hresult_int & 0xFFFFFFFF))
            if hresult_int is not None else None,
            "hresult_int": hresult_int}


def is_transient(exc):
    """True for COM busy/rejected + Origin-not-ready errors worth retrying."""
    if isinstance(exc, OriginNotReadyError):
        return True
    details = error_details(exc)
    hresult = details.get("hresult_int")
    if hresult is not None:
        code = hresult & 0xFFFFFFFF
        if code in TRANSIENT_HRESULTS:
            return True
        if code in (0x80010108, 0x800706BA):  # disconnected / server unavailable
            return False
    text = (details.get("message") or "").lower()
    markers = ("call was rejected by callee",
               "rpc_e_call_rejected",
               "rpc_e_servercall_retrylater",
               "server busy",
               "application is busy",
               "the message filter indicated",
               "call was rejected")
    return any(marker in text for marker in markers)


def probe_ready(op):
    """One non-invasive readiness probe: org_ver() + get_show().

    Never creates a worksheet (a probe book would pollute the user's
    Origin project).  COM rejected / version 0 / NaN -> not ready.
    """
    try:
        version_getter = getattr(op, "org_ver", None)
        version = (version_getter() if callable(version_getter)
                   else version_getter)
        if isinstance(version, (int, float)):
            if not (version == version and version > 0):
                return False
        elif version in (None, "", 0):
            return False
        show = getattr(op, "get_show", None)
        if callable(show):
            show()
        return True
    except Exception:       # noqa: BLE001 - 任何 COM 错误都视为“未就绪”
        return False


def wait_until_ready(op, write_log=None, timeout=None, interval=None,
                     probe=None):
    """Poll Origin readiness after launch; COM rejected counts as not ready."""
    log = write_log or (lambda _text: None)
    timeout = READY_TIMEOUT if timeout is None else float(timeout)
    interval = READY_INTERVAL if interval is None else float(interval)
    probe = probe or probe_ready
    started = time.monotonic()
    polls = 0
    last_log = 0.0
    while True:
        polls += 1
        if probe(op):
            elapsed = time.monotonic() - started
            log("Origin ready after %.1fs (%d probe(s))" % (elapsed, polls))
            return {"polls": polls, "waited_s": round(elapsed, 2)}
        elapsed = time.monotonic() - started
        if elapsed >= timeout:
            log("Origin did not become ready within %.1fs (%d probes)"
                % (timeout, polls))
            raise OriginNotReadyError(
                "Origin did not become ready within %.0f s (%d probes). "
                "请等待 Origin 启动完成、关闭其模态窗口后重试。"
                % (timeout, polls))
        if elapsed - last_log >= 5.0:
            log("still waiting for Origin ... %.1fs/%.0fs"
                % (elapsed, timeout))
            last_log = elapsed
        time.sleep(interval)


def run_with_retry(action, write_log=None, label="Origin export",
                   max_attempts=None):
    """Run one COM sequence; transient busy errors get retries.

    Backoff 0.5 / 1.0 / 2.0 / 5.0 / 10.0 s (total attempts = 6 by default).
    Non-transient errors and the final attempt raise to the caller for
    logging + dialog.  The failing exception gets `origin_attempts` so the
    caller can report the real attempt count.
    """
    log = write_log or (lambda _text: None)
    attempts = 0
    last_error = None
    max_attempts = MAX_ATTEMPTS if max_attempts is None else int(max_attempts)
    for attempt in range(1, max_attempts + 1):
        attempts = attempt
        try:
            return action(), attempts
        except Exception as exc:        # noqa: BLE001
            last_error = exc
            details = error_details(exc)
            log("%s attempt %d/%d failed: %s %s (%s)"
                % (label, attempt, max_attempts, details["type"],
                   details["hresult"], details["message"]))
            if is_transient(exc) and attempt < max_attempts:
                delay = RETRY_DELAYS[
                    min(attempt - 1, len(RETRY_DELAYS) - 1)]
                log("%s transient/not-ready -> retry in %.1fs"
                    % (label, delay))
                time.sleep(delay)
                continue
            try:
                exc.origin_attempts = attempts
            except Exception:       # noqa: BLE001 - 某些异常不可写属性
                pass
            raise
    try:
        last_error.origin_attempts = attempts
    except Exception:           # noqa: BLE001
        pass
    raise last_error


def ensure_application(op, write_log=None):
    """First export: attach if possible, then force lazy launch + show.

    OriginExt.Application() is lazy; touching any COM attribute starts
    Origin (and waits for it) - do that explicitly before writing sheets so
    a slow first launch does not surface as a write failure.

    只调用一次：v3.3.9 起重试循环不再重复本函数，避免每次重试都新起一个
    Origin 实例（用户 2026-10-19 现场：6 次重试留下 5 个 Origin64.exe）。
    """
    log = write_log or (lambda _text: None)
    warnings_made = []
    if getattr(op, "oext", False) and callable(getattr(op, "attach", None)):
        try:
            op.attach()
        except Exception as exc:    # noqa: BLE001 - attach 失败仍可新启实例
            details = error_details(exc)
            message = ("attach() failed: %s %s (%s)" % (
                details["type"], details["hresult"], details["message"]))
            warnings_made.append(message)
            log("warning: " + message)
    if callable(getattr(op, "set_show", None)):
        try:
            op.set_show(True)       # 触发 OriginExt.Application() 启动
        except Exception as exc:    # noqa: BLE001 - 未就绪交给下面的轮询
            log("warning: set_show failed while starting Origin: %s" % exc)
    # 关键：Origin 启动/恢复响应需要时间；new_sheet 在未就绪时会返回
    # None（v3.1.1 的 AttributeError 根因）。先轮询到 org_ver 可用再写表；
    # COM rejected 一律视为未就绪继续等，超时才报可重试错误。
    wait_until_ready(op, log)
    return warnings_made


def is_page_creation_error(exc):
    """True if exc means 'cannot create an Origin window/worksheet' (v3.3.11)."""
    if isinstance(exc, OriginNotReadyError):
        return True
    text = str(exc) if exc is not None else ""
    return ("CreatePage" in text) or ("new_sheet returned None" in text)


def start_dedicated_application(op, write_log=None):
    """Detach from the attached Origin and start a dedicated automation instance.

    v3.3.11 fallback：用户现场（破解/repack 的 Origin）中出现 `attach` 到的既有
    Origin 实例 `org_ver()` 可应答、但 `CreatePage/new_sheet` 恒失败的异常状态；
    而 originpro 惰性 `OriginExt.Application()` 启动的**专用实例**可以正常建表。
    因此 detach（只释放 COM 引用，不关闭用户的 Origin）后触发 Application() 启动
    并等待就绪，再重写工作表；数据会出现在新的 Origin 窗口里，helper 退出后实例
    保持运行（与用户手动打开 Origin 等价）。
    """
    log = write_log or (lambda _text: None)
    log("fallback: detach from attached Origin and start a dedicated instance")
    detach(log)
    try:
        if callable(getattr(op, "set_show", None)):
            op.set_show(True)       # 触发惰性 OriginExt.Application()（专用实例）
    except Exception as exc:        # noqa: BLE001 - 未就绪交给下面的轮询
        log("warning: set_show failed while starting dedicated Origin: %s" % exc)
    info = wait_until_ready(op, log)
    log("fallback: dedicated Origin instance ready (%s)" % (info,))
    return info


def unique_labels(labels):
    """Make readable, non-empty, unique Origin column long names (v1 同)."""
    used = set()
    result = []
    for raw in labels:
        base = str(raw).strip() or "Signal"
        label = base
        suffix = 2
        while label in used:
            label = "%s (%d)" % (base, suffix)
            suffix += 1
        used.add(label)
        result.append(label)
    return result


def _new_worksheet(op, title):
    worksheet = op.new_sheet("w", title)
    if worksheet is None:
        # originpro 在 Origin 未完全就绪/有模态窗口时会返回 None 而不是抛
        # 异常（用户 v3.1.1 的 AttributeError 根因）。转成可重试错误。
        raise OriginNotReadyError(
            "Origin is not ready / could not create a worksheet "
            "(new_sheet returned None). 请等待 Origin 启动完成/关闭其模态"
            "窗口后重试。")
    return worksheet


def _fill_worksheet(worksheet, arrays, labels, units, axes, write_log=None):
    for index, array in enumerate(arrays):
        values = array.tolist()
        run_with_retry(lambda: worksheet.from_list(index, values), write_log,
                       label="Origin write column %d" % (index + 1))

    def set_metadata():
        worksheet.set_labels(unique_labels(labels), "L")
        worksheet.set_labels(list(units), "U")
        worksheet.cols_axis("".join(axes))
        worksheet.header_rows("lu")

    run_with_retry(set_metadata, write_log, label="Origin worksheet metadata")


def write_columns(op, title, columns, labels, units, axes):
    """Write variable-length columns to one Origin worksheet (v1 同)."""
    arrays = [np.asarray(col, dtype=float).ravel() for col in columns or ()]
    if not any(arr.size for arr in arrays):
        return None
    worksheet = _new_worksheet(op, title)
    _fill_worksheet(worksheet, arrays, labels, units, axes)
    return worksheet


def detach(write_log=None):
    """Release the COM application reference (只释放引用，不关闭 Origin)。"""
    log = write_log or (lambda _text: None)
    try:
        import originpro as op
    except Exception:       # noqa: BLE001 - 不可用环境无需 detach
        return False
    detach_fn = getattr(op, "detach", None)
    if not callable(detach_fn):
        return False
    try:
        detach_fn()
        return True
    except Exception as exc:        # noqa: BLE001
        log("warning: Origin detach failed: %s" % exc)
        return False


def export(payload, plot_key, log_path=None):
    """In-process COM export (called by the helper child).

    payload = (title, columns, labels, units, axes) 或 None。
    attempts counts worksheet creation attempts. Column retries are logged separately.
    Returns v3.1.2-compatible result dict; never raises (except native crash,
    which is contained by the helper process boundary).
    """
    logger = _Logger(log_path)
    started = time.perf_counter()
    result = {"ok": False, "error": None, "type": None, "hresult": None,
              "traceback": None, "title": None, "columns": None,
              "elapsed_ms": None, "attempts": 0,
              "log": logger.path(), "warnings": []}
    pythoncom = None
    com_initialized = False
    attempts = 0
    worksheet = None
    try:
        try:
            import pythoncom
            pythoncom.CoInitialize()
            com_initialized = True
        except ImportError:
            pythoncom = None
        except Exception as exc:    # noqa: BLE001 - COM 初始化失败进日志
            logger("warning: CoInitialize failed: %s" % exc)
            pythoncom = None
        if payload is None:
            raise RuntimeError("No visible data curves to export.")
        title, columns, labels, units, axes = payload
        arrays = [np.asarray(col, dtype=float).ravel() for col in columns]
        if not any(arr.size for arr in arrays):
            raise RuntimeError("No visible data curves to export.")
        result["title"] = title
        result["columns"] = len(columns)
        import originpro as op
        # 仅建表阶段可切换到专用实例。拿到工作表后，写列重试在同一张表完成。
        def create_worksheet():
            return _new_worksheet(op, title)

        create_label = "Origin %s" % plot_key
        force_dedicated = (
            os.environ.get("TA_ORIGIN_FORCE_DEDICATED") == "1")
        dedicated_used = False
        warnings_made = []
        attempts = 0
        if force_dedicated:
            logger("TA_ORIGIN_FORCE_DEDICATED=1: skip attach path")
            start_dedicated_application(op, logger)
            dedicated_used = True
            warnings_made = ["forced dedicated Origin instance"]
        else:
            try:
                warnings_made = ensure_application(op, logger)
            except Exception as ensure_exc:     # noqa: BLE001 - 切专用实例
                logger("attached Origin unusable at ensure stage (%s); "
                       "trying a dedicated Origin instance"
                       % type(ensure_exc).__name__)
                try:
                    start_dedicated_application(op, logger)
                except Exception:
                    raise ensure_exc
                dedicated_used = True
                warnings_made = [
                    "attached Origin unusable at ensure stage (%s); "
                    "exported via a dedicated Origin instance"
                    % type(ensure_exc).__name__]
        try:
            worksheet, first_attempts = run_with_retry(
                create_worksheet, logger, label=create_label,
                max_attempts=1)
            attempts = first_attempts
        except Exception as first_exc:      # noqa: BLE001 - 按错误类型分流
            first_attempts = getattr(first_exc, "origin_attempts", 0) or 1
            attempts = first_attempts
            if is_page_creation_error(first_exc) and not dedicated_used:
                logger("attached Origin cannot create worksheets (%s); "
                       "retrying with a dedicated Origin instance"
                       % type(first_exc).__name__)
                start_dedicated_application(op, logger)
                try:
                    worksheet, retry_attempts = run_with_retry(
                        create_worksheet, logger, label=create_label)
                except Exception as retry_exc:      # noqa: BLE001 - 计数后外抛
                    attempts += getattr(retry_exc, "origin_attempts", 0) or 0
                    raise
                dedicated_used = True
                attempts += retry_attempts
                warnings_made = list(warnings_made) + [
                    "attached Origin could not create worksheets; exported "
                    "via a dedicated Origin instance"]
            elif (not is_page_creation_error(first_exc)
                  and is_transient(first_exc)):
                # 普通忙碌只重试建表，ensure 不重跑。
                try:
                    worksheet, retry_attempts = run_with_retry(
                        create_worksheet, logger, label=create_label,
                        max_attempts=max(1, MAX_ATTEMPTS - first_attempts))
                except Exception as retry_exc:      # noqa: BLE001 - 计数后外抛
                    attempts += getattr(retry_exc, "origin_attempts", 0) or 0
                    raise
                attempts += retry_attempts
            else:
                raise
        _fill_worksheet(worksheet, arrays, labels, units, axes, logger)
        result.update({"ok": True, "attempts": attempts,
                       "warnings": warnings_made,
                       "dedicated_instance": dedicated_used})
    except Exception as exc:        # noqa: BLE001 - 所有错误都进结果/日志
        details = error_details(exc)
        tb = traceback.format_exc()
        if not attempts:
            attempts = getattr(exc, "origin_attempts", 0)
        result.update({"error": details["message"] or repr(exc),
                       "type": details["type"],
                       "hresult": details["hresult"],
                       "traceback": tb,
                       "partial_worksheet": worksheet is not None})
        logger("Origin %s export FAILED: %s %s (%s)\n%s"
               % (plot_key, details["type"], details["hresult"],
                  details["message"], tb))
    finally:
        # 主线程保留 COM 初始化到进程退出：originpro 在 atexit 里 Detach()，
        # 若提前 CoUninitialize，解释器退出时释放 COM 对象可能触发 access
        # violation。工作线程仍按配对原则反初始化。
        if (com_initialized and pythoncom is not None
                and threading.current_thread() is not threading.main_thread()):
            try:
                pythoncom.CoUninitialize()
            except Exception:       # noqa: BLE001
                pass
        result["elapsed_ms"] = round(
            (time.perf_counter() - started) * 1000.0, 1)
        if attempts:
            result["attempts"] = attempts
        result["log"] = logger.path()
        logger("Origin %s export %s: columns=%s attempts=%s elapsed=%.0fms "
               "hresult=%s error=%s"
               % (plot_key, "OK" if result["ok"] else "FAILED",
                  result.get("columns"), result.get("attempts"),
                  result.get("elapsed_ms") or 0.0,
                  result.get("hresult"), result.get("error")))
    return result
