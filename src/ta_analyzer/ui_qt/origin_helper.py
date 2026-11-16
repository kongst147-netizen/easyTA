# -*- coding: utf-8 -*-
"""Origin 导出隔离子进程入口（v3.3.9）。

父进程（GUI）通过环境变量启动本入口；本进程**不创建 Qt/GUI**，只做：

1. 读父进程写好的 pickle 请求（`{plot_key, payload, selftest}`）；
2. 调用 :func:`ta_analyzer.ui_qt.origin_export.export`（真正的 Origin COM 写表）；
3. 把结果 JSON 原子写回 result 路径；
4. `os._exit` 退出（跳过解释器退出阶段的 COM Detach/COM 对象释放，规避
   0xC0000005；v3.1.1 已确认退出期 COM teardown 会偶发 access violation）。

约定（由 `QtApp._origin_export_isolated_sync` 设置）：
* `TA_ORIGIN_HELPER=1` —— 入口标志（`ta_analyzer.__main__.main` 最前分支）；
* `TA_ORIGIN_HELPER_REQUEST` —— pickle 请求路径；
* `TA_ORIGIN_HELPER_RESULT` —— JSON 结果路径；
* `TA_ORIGIN_HELPER_LOG` —— 导出诊断日志路径（与 GUI 共用同一文件）。

selftest 请求（`TA_QT_ORIGIN_SMOKE=selftest`）不触碰 COM、不起 Origin，只用
于验证打包 exe 的 helper 启动/回传链路（T3）。
"""
import json
import os
import pickle
import sys
import traceback

from . import origin_export

ENV_FLAG = "TA_ORIGIN_HELPER"
ENV_REQUEST = "TA_ORIGIN_HELPER_REQUEST"
ENV_RESULT = "TA_ORIGIN_HELPER_RESULT"
ENV_LOG = "TA_ORIGIN_HELPER_LOG"


def _write_result(path, result):
    """原子写 JSON（避免父进程读到半截文件）。"""
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2,
                  allow_nan=False)
    os.replace(temporary, path)


def _failure(exc, log_path):
    details = origin_export.error_details(exc)
    return {"ok": False, "selftest": False,
            "error": details["message"] or repr(exc),
            "type": details["type"], "hresult": details["hresult"],
            "traceback": traceback.format_exc(), "title": None,
            "columns": None, "elapsed_ms": None, "attempts": 0,
            "log": log_path, "warnings": []}


def run_from_env():
    """helper 子进程主函数；总是以 os._exit 结束（never returns）。"""
    log_path = os.environ.get(ENV_LOG) or None
    result_path = os.environ.get(ENV_RESULT) or ""
    exit_code = 2
    try:
        request_path = os.environ.get(ENV_REQUEST) or ""
        with open(request_path, "rb") as handle:
            request = pickle.load(handle)
        origin_export.suppress_crash_dialogs()
        if not isinstance(request, dict):
            raise ValueError("origin helper request is not a dict")
        if request.get("selftest"):
            result = {"ok": True, "selftest": True, "error": None,
                      "type": None, "hresult": None, "traceback": None,
                      "title": "Origin helper self-test", "columns": 0,
                      "elapsed_ms": 0.0, "attempts": 0,
                      "log": log_path, "warnings": []}
        else:
            result = origin_export.export(
                request.get("payload"),
                str(request.get("plot_key") or "export"),
                log_path=log_path)
        exit_code = 0 if result.get("ok") else 1
    except BaseException as exc:        # noqa: BLE001 - helper 绝不能抛到外壳
        result = _failure(exc, log_path)
        exit_code = 2
    try:
        if not result_path:
            raise RuntimeError("origin helper result path is missing")
        _write_result(result_path, result)
    except Exception:                   # noqa: BLE001
        try:
            exit_code = 3
            origin_export.append_log(
                "origin helper failed to write result: %s"
                % traceback.format_exc(limit=3), log_path)
        except Exception:               # noqa: BLE001
            pass
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:                   # noqa: BLE001
        pass
    # 关键：跳过 atexit/COM teardown（v3.1.1 的 0xC0000005 退出期崩溃）。
    os._exit(int(exit_code))
