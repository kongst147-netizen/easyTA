# -*- coding: utf-8 -*-
"""v3.2.0 现代 UI 图标：QPainter 线性图标 + QSS 图片生成。

模块级不 import Qt（`ui_qt.theme` 被 headless 的 export_figs 复用；图标只在
有 Qt 的调用点延迟导入）。两类使用者：

* 主窗口面板：:func:`axis_range_icon` 生成范围按钮的 QIcon（Normal/On 两态，
  随主题刷新）；
* QSS：:func:`qss_icon_url` 把箭头/勾选/圆点画成临时 PNG 并返回可写进 QSS
  `url()` 的绝对路径（Qt 样式表不能内嵌 SVG/位图，也不便引入 QtSvg —— 打包
  已显式排除 QtSvg）。
"""
import hashlib
import os
import tempfile

_ICON_DIR = None
_URL_CACHE = {}


def _icon_dir():
    """临时图标目录（打包/源码运行都可写；%TEMP% 不可写时退回当前目录）。"""
    global _ICON_DIR
    if _ICON_DIR is not None:
        return _ICON_DIR
    candidates = [os.path.join(tempfile.gettempdir(), "ta_analyzer_ui_icons"),
                  os.path.join(os.getcwd(), ".ta_ui_icons")]
    for path in candidates:
        try:
            os.makedirs(path, exist_ok=True)
            probe = os.path.join(path, ".write_test")
            with open(probe, "wb") as handle:
                handle.write(b"ok")
            os.remove(probe)
            _ICON_DIR = path
            return path
        except OSError:
            continue
    _ICON_DIR = candidates[-1]
    return _ICON_DIR


def _save_image(image, name):
    """把 QImage 存成 PNG，返回正斜杠绝对路径；失败返回空字符串。"""
    try:
        path = os.path.join(_icon_dir(), str(name))
        if image.save(path, "PNG"):
            return path.replace("\\", "/")
    except Exception:       # noqa: BLE001 - 图标失败不应影响主界面
        pass
    return ""


def qss_icon_url(name, draw, size=24):
    """生成 QSS 用 PNG 图标；返回绝对路径（失败时返回 ""）。

    draw(painter, size) 负责画内容；相同 name+size 只渲染一次（主题切换复用）。
    """
    key = (str(name), int(size))
    if key in _URL_CACHE:
        return _URL_CACHE[key]
    try:
        from PySide6 import QtCore, QtGui

        image = QtGui.QImage(int(size), int(size),
                             QtGui.QImage.Format_ARGB32)
        image.fill(QtCore.Qt.transparent)
        painter = QtGui.QPainter(image)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        try:
            draw(painter, float(size))
        finally:
            painter.end()
        url = _save_image(image, "%s_%d.png" % (key[0], key[1]))
    except Exception:       # noqa: BLE001
        url = ""
    _URL_CACHE[key] = url
    return url


# --------------------------------------------------------------------------- #
# QSS 图形（颜色由调用方传入，主题切换时生成不同文件）
# --------------------------------------------------------------------------- #
def _pen(painter, color, width, cap="round"):
    from PySide6 import QtCore, QtGui

    pen = QtGui.QPen(QtGui.QColor(color), float(width))
    pen.setCapStyle(QtCore.Qt.RoundCap if cap == "round" else QtCore.Qt.FlatCap)
    pen.setJoinStyle(QtCore.Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(QtCore.Qt.NoBrush)
    return pen


def draw_chevron_down(painter, size, color, width=None):
    w = float(width if width is not None else max(1.6, size * 0.12))
    _pen(painter, color, w)
    s = float(size)
    painter.drawPolyline([
        _pt(s * 0.29, s * 0.42), _pt(s * 0.50, s * 0.63),
        _pt(s * 0.71, s * 0.42)])


def draw_chevron_right(painter, size, color, width=None):
    w = float(width if width is not None else max(1.6, size * 0.12))
    _pen(painter, color, w)
    s = float(size)
    painter.drawPolyline([
        _pt(s * 0.42, s * 0.29), _pt(s * 0.63, s * 0.50),
        _pt(s * 0.42, s * 0.71)])


def draw_check(painter, size, color, width=None):
    from PySide6 import QtCore, QtGui

    w = float(width if width is not None else max(2.0, size * 0.14))
    pen = QtGui.QPen(QtGui.QColor(color), w)
    pen.setCapStyle(QtCore.Qt.RoundCap)
    pen.setJoinStyle(QtCore.Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(QtCore.Qt.NoBrush)
    s = float(size)
    painter.drawPolyline([
        _pt(s * 0.25, s * 0.52), _pt(s * 0.43, s * 0.70),
        _pt(s * 0.76, s * 0.30)])


def draw_radio_dot(painter, size, color):
    from PySide6 import QtCore, QtGui

    s = float(size)
    painter.setPen(QtCore.Qt.NoPen)
    painter.setBrush(QtGui.QBrush(QtGui.QColor(color)))
    painter.drawEllipse(_pt(s * 0.5, s * 0.5), s * 0.20, s * 0.20)


def _pt(x, y):
    from PySide6 import QtCore
    return QtCore.QPointF(float(x), float(y))


# --------------------------------------------------------------------------- #
# 面板 QIcon（范围按钮）
# --------------------------------------------------------------------------- #
def _draw_hand_pan(painter, size, color):
    """Open-hand pan icon on a size×size canvas (Normal/On two-state)."""
    from PySide6 import QtCore, QtGui

    s = float(size)
    pen = QtGui.QPen(QtGui.QColor(color), max(1.35, s * 0.072))
    pen.setCapStyle(QtCore.Qt.RoundCap)
    pen.setJoinStyle(QtCore.Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(QtCore.Qt.NoBrush)

    path = QtGui.QPainterPath()
    # Start at bottom-left wrist, trace thumb -> 4 fingers -> right palm -> wrist.
    path.moveTo(s * 0.36, s * 0.83)
    path.lineTo(s * 0.28, s * 0.70)
    path.lineTo(s * 0.18, s * 0.54)
    path.quadTo(s * 0.16, s * 0.46, s * 0.24, s * 0.45)
    path.lineTo(s * 0.34, s * 0.55)
    # Index finger
    path.lineTo(s * 0.34, s * 0.28)
    path.quadTo(s * 0.39, s * 0.20, s * 0.44, s * 0.28)
    path.lineTo(s * 0.44, s * 0.46)
    # Middle finger
    path.lineTo(s * 0.44, s * 0.22)
    path.quadTo(s * 0.495, s * 0.14, s * 0.55, s * 0.22)
    path.lineTo(s * 0.55, s * 0.45)
    # Ring finger
    path.lineTo(s * 0.55, s * 0.25)
    path.quadTo(s * 0.605, s * 0.17, s * 0.66, s * 0.25)
    path.lineTo(s * 0.66, s * 0.47)
    # Pinky finger
    path.lineTo(s * 0.66, s * 0.34)
    path.quadTo(s * 0.715, s * 0.27, s * 0.77, s * 0.34)
    # Right side of palm down to wrist
    path.lineTo(s * 0.77, s * 0.62)
    path.quadTo(s * 0.75, s * 0.77, s * 0.67, s * 0.83)
    path.closeSubpath()
    painter.drawPath(path)


def _draw_axis_range(painter, size, color, kind):
    from PySide6 import QtCore, QtGui

    s = float(size)
    width = max(1.5, s * 0.085)
    pen = QtGui.QPen(QtGui.QColor(color), width)
    pen.setCapStyle(QtCore.Qt.RoundCap)
    pen.setJoinStyle(QtCore.Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(QtCore.Qt.NoBrush)
    lo = s * 0.24
    hi = s * 0.76
    if kind.startswith("y"):
        # 垂直双向箭头 + 箭头端
        mid_x = s * 0.5
        painter.drawLine(_pt(mid_x, lo), _pt(mid_x, hi))
        head = s * 0.13
        painter.drawLine(_pt(mid_x, lo), _pt(mid_x - head, lo + head))
        painter.drawLine(_pt(mid_x, lo), _pt(mid_x + head, lo + head))
        painter.drawLine(_pt(mid_x, hi), _pt(mid_x - head, hi - head))
        painter.drawLine(_pt(mid_x, hi), _pt(mid_x + head, hi - head))
        if kind == "y_all":
            # 两条短横线表示多条曲线
            painter.drawLine(_pt(s * 0.20, s * 0.40), _pt(s * 0.34, s * 0.40))
            painter.drawLine(_pt(s * 0.20, s * 0.60), _pt(s * 0.34, s * 0.60))
    if not kind.startswith("y"):
        mid_y = s * 0.5
        painter.drawLine(_pt(lo, mid_y), _pt(hi, mid_y))
        head = s * 0.13
        painter.drawLine(_pt(lo, mid_y), _pt(lo + head, mid_y - head))
        painter.drawLine(_pt(lo, mid_y), _pt(lo + head, mid_y + head))
        painter.drawLine(_pt(hi, mid_y), _pt(hi - head, mid_y - head))
        painter.drawLine(_pt(hi, mid_y), _pt(hi - head, mid_y + head))
        if kind == "x_all":
            painter.drawLine(_pt(s * 0.40, s * 0.20), _pt(s * 0.40, s * 0.34))
            painter.drawLine(_pt(s * 0.60, s * 0.20), _pt(s * 0.60, s * 0.34))
    if kind in ("y_current", "x_current"):
        # 实心小圆点：当前曲线/当前数据集
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(QtGui.QBrush(QtGui.QColor(color)))
        painter.drawEllipse(_pt(s * 0.5, s * 0.5), s * 0.075, s * 0.075)


def _draw_box(painter, size, color):
    from PySide6 import QtCore, QtGui

    s = float(size)
    pen = QtGui.QPen(QtGui.QColor(color), max(1.4, s * 0.075))
    pen.setStyle(QtCore.Qt.DashLine)
    pen.setCapStyle(QtCore.Qt.RoundCap)
    painter.setPen(pen)
    painter.setBrush(QtCore.Qt.NoBrush)
    rect = QtCore.QRectF(s * 0.20, s * 0.24, s * 0.60, s * 0.52)
    painter.drawRoundedRect(rect, s * 0.06, s * 0.06)


def _draw_avg(painter, size, color):
    """Shaded interval band with vertical boundaries and mean curve line."""
    from PySide6 import QtCore, QtGui

    s = float(size)
    fill = QtGui.QColor(color)
    fill.setAlpha(60)
    band = QtCore.QRectF(s * 0.30, s * 0.22, s * 0.40, s * 0.56)
    painter.setPen(QtCore.Qt.NoPen)
    painter.setBrush(QtGui.QBrush(fill))
    painter.drawRect(band)

    pen = QtGui.QPen(QtGui.QColor(color), max(1.4, s * 0.08))
    pen.setCapStyle(QtCore.Qt.RoundCap)
    painter.setPen(pen)
    painter.setBrush(QtCore.Qt.NoBrush)
    painter.drawLine(_pt(s * 0.30, s * 0.20), _pt(s * 0.30, s * 0.80))
    painter.drawLine(_pt(s * 0.70, s * 0.20), _pt(s * 0.70, s * 0.80))
    painter.drawPolyline([
        _pt(s * 0.16, s * 0.62), _pt(s * 0.36, s * 0.44),
        _pt(s * 0.64, s * 0.44), _pt(s * 0.84, s * 0.62)])


def _draw_norm(painter, size, color):
    """Normalized level guide line at top + aligned curves peaking at 1."""
    from PySide6 import QtCore, QtGui

    s = float(size)
    guide = QtGui.QPen(QtGui.QColor(color), max(1.1, s * 0.06))
    guide.setStyle(QtCore.Qt.DashLine)
    guide.setCapStyle(QtCore.Qt.RoundCap)
    painter.setPen(guide)
    painter.setBrush(QtCore.Qt.NoBrush)
    painter.drawLine(_pt(s * 0.18, s * 0.24), _pt(s * 0.82, s * 0.24))

    pen = QtGui.QPen(QtGui.QColor(color), max(1.4, s * 0.08))
    pen.setCapStyle(QtCore.Qt.RoundCap)
    pen.setJoinStyle(QtCore.Qt.RoundJoin)
    painter.setPen(pen)
    painter.drawPolyline([
        _pt(s * 0.18, s * 0.78),
        _pt(s * 0.34, s * 0.24),
        _pt(s * 0.54, s * 0.46),
        _pt(s * 0.82, s * 0.68),
    ])
    painter.drawPolyline([
        _pt(s * 0.18, s * 0.78),
        _pt(s * 0.34, s * 0.24),
        _pt(s * 0.48, s * 0.62),
        _pt(s * 0.82, s * 0.78),
    ])


def axis_range_icon(kind, color, active_color=None):
    """范围按钮图标：Normal=color，On=active_color（未选中/选中两态）。"""
    from PySide6 import QtGui

    active = active_color or color
    size = 20
    icon = QtGui.QIcon()
    for state_color, icon_state in ((color, QtGui.QIcon.Off),
                                    (active, QtGui.QIcon.On)):
        image = QtGui.QImage(size, size, QtGui.QImage.Format_ARGB32)
        image.fill(0)
        painter = QtGui.QPainter(image)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        try:
            if kind == "box":
                _draw_box(painter, size, state_color)
            elif kind == "avg":
                _draw_avg(painter, size, state_color)
            elif kind == "norm":
                _draw_norm(painter, size, state_color)
            elif kind == "drag":
                _draw_hand_pan(painter, size, state_color)
            else:
                _draw_axis_range(painter, size, state_color, kind)
        finally:
            painter.end()
        icon.addPixmap(QtGui.QPixmap.fromImage(image), QtGui.QIcon.Normal,
                       icon_state)
    return icon

def _draw_trash(painter, size, color):
    """回收站线性图标（删除数据集按钮）。"""
    from PySide6 import QtCore, QtGui

    s = float(size)
    pen = QtGui.QPen(QtGui.QColor(color), max(1.3, s * 0.072))
    pen.setCapStyle(QtCore.Qt.RoundCap)
    pen.setJoinStyle(QtCore.Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(QtCore.Qt.NoBrush)
    # 盖沿 + 提手
    painter.drawLine(_pt(s * 0.24, s * 0.31), _pt(s * 0.76, s * 0.31))
    painter.drawPolyline([
        _pt(s * 0.40, s * 0.31), _pt(s * 0.44, s * 0.20),
        _pt(s * 0.56, s * 0.20), _pt(s * 0.60, s * 0.31)])
    # 桶身
    painter.drawPolyline([
        _pt(s * 0.31, s * 0.31), _pt(s * 0.35, s * 0.80),
        _pt(s * 0.65, s * 0.80), _pt(s * 0.69, s * 0.31)])
    # 两条竖肋
    painter.drawLine(_pt(s * 0.44, s * 0.42), _pt(s * 0.455, s * 0.70))
    painter.drawLine(_pt(s * 0.56, s * 0.42), _pt(s * 0.545, s * 0.70))


def delete_icon(color, active_color=None):
    """数据集删除按钮图标（Normal/On 两态，随主题刷新）。"""
    from PySide6 import QtGui

    active = active_color or color
    size = 18
    icon = QtGui.QIcon()
    for state_color, icon_state in ((color, QtGui.QIcon.Off),
                                    (active, QtGui.QIcon.On)):
        image = QtGui.QImage(size, size, QtGui.QImage.Format_ARGB32)
        image.fill(0)
        painter = QtGui.QPainter(image)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        try:
            _draw_trash(painter, size, state_color)
        finally:
            painter.end()
        icon.addPixmap(QtGui.QPixmap.fromImage(image), QtGui.QIcon.Normal,
                       icon_state)
    return icon
