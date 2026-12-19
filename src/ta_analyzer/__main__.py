# -*- coding: utf-8 -*-
"""python -m ta_analyzer [--qt] [--recipe ...]

B6 起只保留 PySide6 Qt UI（Tk 层已删除，--tk 不再存在）：

* 无参数 / 非 "-" 开头参数：启动 QtApp（默认）；
* --qt：显式 Qt（与默认等价，兼容 B4 之前的旧脚本）；
* 其它以 "-" 开头的参数：仍走 headless CLI（run_recipe_cli），行为与 v1 一致。

v3.2.4 启动优化：GUI 路径**先建 QApplication + 启动画面**（只依赖 PySide6），
再延迟 import CLI/core 与 ui_qt.app 等重模块；主窗口 show() 后关闭启动画面。
启动画面可用 TA_QT_NO_SPLASH=1 禁用。

自动化冒烟钩子（仅测试用，正常用户启动不受影响）：

* TA_QT_AUTO_CLOSE_MS=<毫秒>：窗口显示后 QTimer.singleShot(ms, app.quit)；
* TA_QT_EXPORT_SMOKE=<目录或 .png 路径>（配合 TA_QT_EXPORT_SMOKE_CSV=<csv>）：
  QtApp 初始化后自动导出一次 heatmap PNG 并退出，供打包闭环冒烟
  （实现见 ui_qt/app.py 的 export smoke 钩子）。

Origin 导出隔离（v3.3.9）：

* TA_ORIGIN_HELPER=1：本进程是 Origin 导出的 helper 子进程（不创建 Qt/GUI，
  环境变量协议见 ui_qt/origin_helper.py）。该分支必须在任何 GUI/CLI 解析前处理。
"""
import os
import sys

# 打包/CI 冒烟用环境变量：窗口启动后自动退出（仅测试）
AUTO_CLOSE_ENV = "TA_QT_AUTO_CLOSE_MS"


def _auto_close_ms():
    """TA_QT_AUTO_CLOSE_MS -> 非负整数毫秒（非法/未设置为 0 = 不自动关闭）。"""
    raw = os.environ.get(AUTO_CLOSE_ENV)
    if raw is None or str(raw).strip() == "":
        return 0
    try:
        value = int(float(str(raw).strip()))
    except (TypeError, ValueError):
        return 0
    return max(0, value)


# --------------------------------------------------------------------------- #
# CLI 延迟导入（v3.2.4）：模块级保持同名可 monkeypatch 的包装函数，
# 真正的 cli/core/numpy 只在 CLI 分支才 import，GUI 启动不再先拉一遍。
# --------------------------------------------------------------------------- #
def _enable_cli_output():
    """配置 CLI 输出编码（实现见 cli._enable_cli_output）。"""
    from .cli import _enable_cli_output as impl
    return impl()


def run_recipe_cli(argv):
    """headless 批处理入口（实现见 cli.run_recipe_cli）。"""
    from .cli import run_recipe_cli as impl
    return impl(argv)


def _run_gui_qt():
    """启动 PySide6 QtApp（默认且唯一的 GUI 路径）。"""
    # pyqtgraph 的 ImageView 首次构造会经 colormap 列表间接 import
    # matplotlib.pyplot；固定 Agg，避免它去探测交互后端（HANDOFF §9.2）。
    os.environ["MPLBACKEND"] = "Agg"
    try:
        from PySide6 import QtCore, QtGui
        QtGui.QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
            QtCore.Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    except Exception:       # 旧版 Qt / 无 GUI 环境时退回 Qt 默认的 DPI 策略
        pass

    # v3.2.4：先拉起 QApplication + 启动画面（只依赖 PySide6），再 import 重模块，
    # 让用户在重模块加载/主窗口构造期间看到反馈而不是“双击没反应”。
    splash = None
    try:
        from .ui_qt.splash import ensure_application, show_startup_splash
        app = ensure_application([sys.argv[0]])
        splash = show_startup_splash(app)
    except Exception:       # noqa: BLE001 - 启动画面失败不得阻塞主流程
        splash = None

    from .ui_qt.app import create_app

    try:
        app, window = create_app([sys.argv[0]])
    except Exception:
        if splash is not None:
            try:
                splash.close()
            except Exception:       # noqa: BLE001
                pass
        raise
    window.show()
    if splash is not None:
        try:
            from .ui_qt.splash import finish_startup_splash
            finish_startup_splash(splash, window)
        except Exception:       # noqa: BLE001
            pass
    auto_close_ms = _auto_close_ms()
    if auto_close_ms > 0:
        # 仅测试：打包/CI 冒烟无法人工关窗，用它让事件循环自动退出。
        from PySide6 import QtCore

        QtCore.QTimer.singleShot(auto_close_ms, app.quit)
    return app.exec()


def main(argv=None):
    # v3.3.9：Origin 导出隔离子进程入口（不建 QApplication，直接跑 COM 写表）。
    # 必须最先处理：helper 由 GUI 以「同一 exe / python -m ta_analyzer + 环境变量」
    # 启动，不能落入 GUI 或 headless CLI 分支。
    if os.environ.get("TA_ORIGIN_HELPER") == "1":
        from .ui_qt.origin_helper import run_from_env
        return run_from_env()
    args = list(sys.argv[1:] if argv is None else argv)
    if args:
        first = args[0]
        if first == "--bridge":
            os.environ["TA_BRIDGE"] = "1"
            return _run_gui_qt()
        if first == "ctl":
            _enable_cli_output()
            from .ctl import run_ctl_cli
            return run_ctl_cli(args[1:])
        if first == "batch":
            _enable_cli_output()
            from .batch_cli import run_batch_cli
            return run_batch_cli(args[1:])
        if first == "mcp":
            from .mcp_server import run_mcp_stdio
            return run_mcp_stdio(args[1:])
        if first == "--qt":                 # 兼容 B4 前的显式 Qt 开关
            return _run_gui_qt()
        if first.startswith("-"):
            # 任何其它前导开关都按 v1 语义走 headless CLI（--tk 也已不存在，
            # 现在同 --help 一样由 run_recipe_cli 报用法）
            _enable_cli_output()
            return run_recipe_cli(args)
    return _run_gui_qt()


if __name__ == "__main__":
    sys.exit(main())
