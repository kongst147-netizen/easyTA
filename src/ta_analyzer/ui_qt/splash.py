# -*- coding: utf-8 -*-
"""轻量启动画面（v3.2.4 启动优化；位于 ui_qt/ 使启动依赖仍在 UI 层内）。

背景：主窗口构造前要先 import PySide6/pyqtgraph/numpy 等重模块；在此之前用户
看不到任何反馈（"双击没反应"）。本模块只依赖 PySide6（以及极轻的 io.prefs），
在 __main__._run_gui_qt 里先建 QApplication + 显示启动画面，再 import
ui_qt.app / 构造主窗口，主窗口 show() 后关闭画面。

（v3.2.4：本模块原在包根 ui_splash.py，因 check_layering 的 UI-free 规则
要求非 UI 模块不得 import PySide6，故移入 UI 层 ui_qt/splash.py。）

约定：
* 模块级不 import Qt（import 本模块本身零开销）；所有 Qt 操作在函数内延迟导入。
* 任何步骤失败都静默降级（不显示启动画面，不影响主流程）。
* TA_QT_NO_SPLASH=1 可禁用（自动化/调试用）。
"""
import os
import sys

APP_NAME = "TA Data Viewer"
ORG_NAME = "TA Analyzer"
SPLASH_DISABLE_ENV = "TA_QT_NO_SPLASH"
SPLASH_SIZE = (460, 170)


def ensure_application(argv=None):
    """创建/复用 QApplication（与 ui_qt.app.create_app 相同的应用名与 Fusion 样式）。"""
    from PySide6 import QtWidgets

    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication(list(argv or sys.argv))
        app.setApplicationName(APP_NAME)
        app.setOrganizationName(ORG_NAME)
        try:
            app.setStyle("Fusion")
        except Exception:       # noqa: BLE001 - 样式不可用时退回平台默认
            pass
    return app


def _icon_path():
    """应用图标：源码 ta_analyzer/assets 或打包 _MEIPASS/assets。"""
    candidates = [
        os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "assets", "ta_icon.ico"),
    ]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(os.path.join(meipass, "assets", "ta_icon.ico"))
    for path in candidates:
        if os.path.isfile(path):
            return path
    return ""


def _theme_colors():
    """启动画面的 light/dark 配色（读 prefs 的 theme；失败按 light）。"""
    mode = "light"
    try:
        from ..io.prefs import read_prefs
        mode = str(read_prefs().get("theme") or "light").lower()
    except Exception:       # noqa: BLE001 - 启动画面不得因偏好读取失败而报错
        mode = "light"
    if mode == "dark":
        return "#0F172A", "#E2E8F0", "#94A3B8", "#334155"
    return "#F2F6FC", "#172033", "#64748B", "#E2E8F2"


def _font(size, bold=False):
    from PySide6 import QtGui

    font = QtGui.QFont()
    try:
        font.setFamilies(["Segoe UI Variable Text", "Segoe UI",
                          "Microsoft YaHei UI"])
    except AttributeError:      # 旧 Qt 无多字体族 API
        font.setFamily("Segoe UI")
    font.setPointSizeF(float(size))
    font.setBold(bool(bold))
    return font


def _render_pixmap():
    from PySide6 import QtCore, QtGui

    bg, fg, muted, border = _theme_colors()
    width, height = SPLASH_SIZE
    pixmap = QtGui.QPixmap(width, height)
    pixmap.fill(QtGui.QColor(bg))
    painter = QtGui.QPainter(pixmap)
    try:
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        painter.setPen(QtGui.QPen(QtGui.QColor(border), 1.0))
        painter.setBrush(QtCore.Qt.NoBrush)
        painter.drawRoundedRect(
            QtCore.QRectF(0.5, 0.5, width - 1.0, height - 1.0), 12.0, 12.0)
        left = 32
        icon_path = _icon_path()
        if icon_path:
            painter.drawPixmap(24, 59, QtGui.QIcon(icon_path).pixmap(52, 52))
            left = 96
        painter.setFont(_font(16.0, bold=True))
        painter.setPen(QtGui.QColor(fg))
        painter.drawText(QtCore.QRect(left, 40, width - left - 24, 34),
                         QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, APP_NAME)
        painter.setFont(_font(9.0))
        painter.setPen(QtGui.QColor(muted))
        painter.drawText(QtCore.QRect(left, 80, width - left - 24, 22),
                         QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                         "Starting\u2026  \u542f\u52a8\u4e2d\u2026")
    finally:
        painter.end()
    return pixmap


def show_startup_splash(app):
    """显示启动画面；返回 QSplashScreen 或 None（禁用/失败时）。"""
    flag = str(os.environ.get(SPLASH_DISABLE_ENV) or "").strip().lower()
    if flag not in ("", "0", "false", "no"):
        return None
    try:
        from PySide6 import QtCore, QtGui, QtWidgets

        splash = QtWidgets.QSplashScreen(_render_pixmap())
        splash.setWindowFlag(QtCore.Qt.WindowStaysOnTopHint, True)
        screen = QtGui.QGuiApplication.primaryScreen()
        if screen is not None:
            center = screen.availableGeometry().center()
            rect = splash.rect()
            splash.move(center.x() - rect.width() // 2,
                        center.y() - rect.height() // 2)
        splash.show()
        app.processEvents()
        return splash
    except Exception:       # noqa: BLE001 - 启动画面失败不影响主流程
        return None


def finish_startup_splash(splash, window):
    """主窗口 show() 之后关闭启动画面（任何异常都静默）。"""
    if splash is None:
        return
    try:
        from PySide6 import QtWidgets

        if isinstance(window, QtWidgets.QWidget):
            splash.finish(window)
        else:
            splash.close()
    except Exception:       # noqa: BLE001
        try:
            splash.close()
        except Exception:   # noqa: BLE001
            pass
    try:
        splash.deleteLater()
    except Exception:       # noqa: BLE001
        pass