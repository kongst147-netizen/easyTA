# -*- coding: utf-8 -*-
"""曲线图例（v3.8.0 重做）：自绘卡片 + 可见性开关 + 色样 + 值/单位排版。

沿用 v3.4.6 起的交互契约（冒烟 #48/#74/#77/#85 依赖）：

* LegendWidget._rows[key] = (row, checkbox, label, hidden, selected, text, tip)，
  checkbox 是 QCheckBox（checked = 曲线可见），label 是带
  clicked(str) / activated(str) 的 _LegendLabel；
* rows_info() / row_count() / clear() / set_entries()；
* 图例层吞掉鼠标按压/释放，避免事件穿透到绘图区触发点选；
* 浮窗（右上动力学，v3.7.3）由 ProfilePanel._build_floating_legend 包一层
  无边框窗口，本模块只负责卡片外观、拖拽抓取区与关闭按钮。

视觉：圆角卡片 + 发丝描边 + 半透明底；每行「可见性开关 / 曲线色样 / 波长数值 +
单位」。配色全部从绘图 spec（text / muted / accent / legend_bg / legend_edge）
派生，因此 light/dark 与四套 Plot Style 自动跟随，不新增 i18n 文案。
"""
from PySide6 import QtCore, QtGui, QtWidgets

from .legend_geometry import FLOATING_MARGIN, HEADER_HEIGHT, clamp_drag_pos

# 浮窗四周留给阴影的透明边距（ProfilePanel 定位时按此偏移）。
CARD_RADIUS_FLOAT = 12
CARD_RADIUS_EMBED = 9
ROW_HEIGHT = 26
VALUE_FONT_POINT = 9.0
UNIT_FONT_POINT = 8.0
VALUE_UNIT_GAP = 4
VALUE_COLUMN_MIN = 34
CURRENT_DOT_RADIUS = 2.0
CURRENT_DOT_GAP = 6.0
# 图例最小尺寸（冒烟 #74/#85 断言 >= 60x40）。
LEGEND_MIN_SIZE = (60, 40)

def _qcolor(value, fallback="#000000"):
    if isinstance(value, QtGui.QColor):
        color = QtGui.QColor(value)
    else:
        color = QtGui.QColor(str(value)) if value else QtGui.QColor()
    if not color.isValid():
        color = QtGui.QColor(fallback)
    return color


def _blend(base, over, amount):
    """把 over 以 amount（0..1）混进 base，返回不透明 QColor。"""
    amount = max(0.0, min(1.0, float(amount)))
    a, b = _qcolor(base), _qcolor(over)
    return QtGui.QColor(
        int(round(a.red() + (b.red() - a.red()) * amount)),
        int(round(a.green() + (b.green() - a.green()) * amount)),
        int(round(a.blue() + (b.blue() - a.blue()) * amount)))


def _with_alpha(color, alpha):
    color = QtGui.QColor(color)
    color.setAlphaF(max(0.0, min(1.0, float(alpha))))
    return color


def _ui_font(point_size, weight=QtGui.QFont.Normal):
    font = QtGui.QFont()
    try:
        font.setFamilies(["Segoe UI Variable Text", "Segoe UI",
                          "Microsoft YaHei UI"])
    except AttributeError:          # 极旧绑定没有 setFamilies
        font.setFamily("Segoe UI")
    font.setPointSizeF(float(point_size))
    font.setWeight(weight)
    return font


def _mono_font(point_size, weight=QtGui.QFont.Normal):
    font = QtGui.QFont()
    try:
        font.setFamilies(["Cascadia Mono", "Consolas", "monospace"])
    except AttributeError:          # 极旧绑定没有 setFamilies
        font.setFamily("Consolas")
    font.setPointSizeF(float(point_size))
    font.setWeight(weight)
    try:
        font.setStyleHint(QtGui.QFont.Monospace)
    except AttributeError:
        pass
    return font


def _eyebrow_font(point_size=8.0):
    """浮窗眉标：小号全大写 + 字距（与 COLOR MAP 等图表眉标同族）。"""
    font = _ui_font(point_size, QtGui.QFont.DemiBold)
    try:
        font.setLetterSpacing(QtGui.QFont.AbsoluteSpacing, 1.0)
    except AttributeError:      # 极旧绑定没有字距 API
        pass
    font.setCapitalization(QtGui.QFont.AllUppercase)
    return font


def _split_label(text):
    """'571.3 nm' -> ('571.3', 'nm')；非数值标签原样返回 (text, '')。"""
    text = str(text)
    head, sep, tail = text.rpartition(" ")
    if not sep or not head or not tail or len(tail) > 5:
        return text, ""
    if not tail.isalpha():
        return text, ""
    try:
        float(head)
    except ValueError:
        return text, ""
    return head, tail


def _colors_from_spec(spec):
    """绘图 spec -> 图例调色板（不新增 PALETTES 键，跟着 Plot Style 走）。"""
    spec = spec or {}
    surface = _qcolor(spec.get("legend_bg") or spec.get("axes_bg"),
                      "#FFFFFF")
    dark = surface.lightnessF() < 0.5
    text = _qcolor(spec.get("text"), "#172033")
    muted = _qcolor(spec.get("muted"), "#64748B")
    accent = _qcolor(spec.get("accent") or spec.get("tr"), "#2563EB")
    edge = _qcolor(spec.get("legend_edge") or spec.get("axis"), "#B8B8B8")
    return {
        "surface": surface,
        "dark": dark,
        "text": text,
        "muted": muted,
        "accent": accent,
        "border": edge,
        "hover_bg": _blend(surface, muted, 0.14 if dark else 0.09),
        "selected_bg": _blend(surface, accent, 0.18 if dark else 0.09),
        "check_bg": _blend(surface, accent, 0.20 if dark else 0.12),
        "check_edge": _blend(surface, accent, 0.45 if dark else 0.32),
        "check_idle": _blend(surface, muted, 0.52 if dark else 0.42),
        "separator": _blend(surface, edge, 0.55),
        "marker": _qcolor(spec.get("marker"), "#E11D48"),
    }


class _LegendLabel(QtWidgets.QLabel):
    """图例文字：单击选中/取消，双击导出单条曲线（v1 _on_tr_pick 语义）。

    v3.4.6：图例点击必须由图例层消化（accept），不能让未处理的事件冒泡到
    下面的绘图区——否则"点击图例选中曲线"会同时触发一次绘图区点选。

    v3.8.0：自绘「数值（等宽数字）+ 单位（小一号、次级色）」，选中/当前/隐藏
    三种状态用字重与颜色区分；标签仍保留 text() 供旧代码读取。
    """

    clicked = QtCore.Signal(str)
    activated = QtCore.Signal(str)

    def __init__(self, text, label, parent=None):
        super().__init__("", parent)
        self._label = str(label)
        self._plain = str(text)
        self._value, self._unit = _split_label(self._plain)
        self._colors = _colors_from_spec({})
        self._selected = False
        self._current = False
        self._hidden = False
        self._value_column = 0
        self._ui_font = _ui_font(VALUE_FONT_POINT)
        self._unit_font = _ui_font(UNIT_FONT_POINT)
        self._value_font = _mono_font(VALUE_FONT_POINT)
        self.setText(self._plain)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self._sync_fonts()

    # ---- 状态 / 配色 ----
    def set_colors(self, colors):
        self._colors = colors
        self.update()

    def set_value_column(self, width):
        # 数值列宽：等宽数字右对齐，保证所有行的单位起始 x 一致。
        self._value_column = max(0, int(width))
        self.updateGeometry()
        self.update()

    def set_state(self, selected=False, current=False, hidden=False):
        self._selected = bool(selected)
        self._current = bool(current)
        self._hidden = bool(hidden)
        self._sync_fonts()
        self.update()

    def _sync_fonts(self):
        weight = (QtGui.QFont.DemiBold
                  if (self._selected or self._current) and not self._hidden
                  else QtGui.QFont.Normal)
        self._value_font = _mono_font(VALUE_FONT_POINT, weight)
        self._ui_font = _ui_font(VALUE_FONT_POINT, weight)
        self._unit_font = _ui_font(UNIT_FONT_POINT, QtGui.QFont.Medium)
        self.updateGeometry()
        self.update()

    def _value_color(self):
        colors = self._colors
        if self._hidden:
            # 隐藏行仍要可读（评审：原 2.5:1 太低）；靠虚线色样表达隐藏即可。
            return colors["muted"]
        return colors["text"]

    def _unit_color(self):
        colors = self._colors
        if self._hidden:
            return _with_alpha(colors["muted"], 0.85)
        return _with_alpha(colors["muted"], 0.95)

    def _font_for_value(self):
        if self._unit:
            return self._value_font
        return self._ui_font

    # ---- 尺寸 ----
    def sizeHint(self):
        value_font = self._font_for_value()
        metrics = QtGui.QFontMetrics(value_font)
        width = metrics.horizontalAdvance(self._value)
        height = metrics.height()
        if self._unit:
            unit_metrics = QtGui.QFontMetrics(self._unit_font)
            column = max(self._value_column, width)
            width = column + VALUE_UNIT_GAP + unit_metrics.horizontalAdvance(
                self._unit)
            height = max(height, unit_metrics.height())
            if self._current and not self._hidden:
                width += int(CURRENT_DOT_GAP + CURRENT_DOT_RADIUS * 2 + 2)
        # +4：留出 1px 描边余量与 2px 防裁切余量，避免 sizeHint 边界上误省略。
        return QtCore.QSize(width + 4, height + 1)

    def minimumSizeHint(self):
        return self.sizeHint()

    # ---- 绘制 ----
    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        painter.setRenderHint(QtGui.QPainter.TextAntialiasing, True)
        value_font = self._font_for_value()
        value_metrics = QtGui.QFontMetrics(value_font)
        value_text = self._value
        unit_text = self._unit
        dot = bool(self._current and not self._hidden)
        dot_space = int(CURRENT_DOT_GAP + CURRENT_DOT_RADIUS * 2 + 2) if dot else 0
        available = max(1, self.width() - dot_space - 2)
        if unit_text:
            unit_metrics = QtGui.QFontMetrics(self._unit_font)
            unit_width = unit_metrics.horizontalAdvance(unit_text)
            column = max(self._value_column,
                         value_metrics.horizontalAdvance(value_text))
            column = min(column, max(1, available - VALUE_UNIT_GAP - unit_width))
            value_text = value_metrics.elidedText(
                value_text, QtCore.Qt.ElideRight, column)
            value_width = value_metrics.horizontalAdvance(value_text)
            value_x = 1 + max(0, column - value_width)
            unit_x = 1 + column + VALUE_UNIT_GAP
            painter.setFont(value_font)
            painter.setPen(QtGui.QPen(self._value_color()))
            painter.drawText(QtCore.QPointF(value_x,
                                            self._baseline(value_metrics)),
                             value_text)
            painter.setFont(self._unit_font)
            painter.setPen(QtGui.QPen(self._unit_color()))
            painter.drawText(QtCore.QPointF(unit_x,
                                            self._baseline(value_metrics)),
                             unit_text)
            if dot:
                painter.setPen(QtCore.Qt.NoPen)
                painter.setBrush(self._colors["accent"])
                center = QtCore.QPointF(
                    unit_x + unit_width + CURRENT_DOT_GAP + CURRENT_DOT_RADIUS,
                    self._baseline(value_metrics) - 3.4)
                painter.drawEllipse(center, CURRENT_DOT_RADIUS,
                                    CURRENT_DOT_RADIUS)
            return
        value_text = value_metrics.elidedText(
            value_text, QtCore.Qt.ElideRight, available)
        painter.setFont(value_font)
        painter.setPen(QtGui.QPen(self._value_color()))
        painter.drawText(QtCore.QPointF(1, self._baseline(value_metrics)),
                         value_text)

    def _baseline(self, metrics):
        return (self.height() + metrics.ascent() - metrics.descent()) / 2.0

    # ---- 交互（保持 v3.4.6 的 accept 语义）----
    def mousePressEvent(self, event):
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            self.clicked.emit(self._label)
        event.accept()

    def mouseDoubleClickEvent(self, event):
        self.activated.emit(self._label)
        event.accept()


class _LegendCheck(QtWidgets.QCheckBox):
    """可见性开关：自绘 15px 圆角方框（checked = 显示），保留 QCheckBox 语义。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(24, 24)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self._colors = _colors_from_spec({})
        self._hover = False

    def set_colors(self, colors):
        self._colors = colors
        self.update()

    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event):
        colors = self._colors
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        rect = QtCore.QRectF(2.0, 2.0, 14.0, 14.0)
        checked = self.isChecked()
        if checked:
            fill = colors["check_bg"] if not self._hover else _blend(
                colors["check_bg"], colors["accent"], 0.12)
            border = colors["accent"] if self._hover else colors["check_edge"]
            pen = QtGui.QPen(border, 1.0)
            painter.setPen(pen)
            painter.setBrush(fill)
            painter.drawRoundedRect(rect, 4.0, 4.0)
            pen = QtGui.QPen(colors["accent"], 1.7)
            pen.setCapStyle(QtCore.Qt.RoundCap)
            pen.setJoinStyle(QtCore.Qt.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(QtCore.Qt.NoBrush)
            path = QtGui.QPainterPath()
            path.moveTo(5.3, 9.3)
            path.lineTo(8.1, 11.9)
            path.lineTo(12.8, 6.1)
            painter.drawPath(path)
            return
        pen = QtGui.QPen(colors["accent"] if self._hover else colors["check_idle"],
                         1.5 if self._hover else 1.3)
        painter.setPen(pen)
        painter.setBrush(QtCore.Qt.NoBrush)
        painter.drawRoundedRect(rect, 4.0, 4.0)


class _Swatch(QtWidgets.QWidget):
    """曲线色样：2.4px 圆头短线；隐藏态改为低透明度虚线。"""

    def __init__(self, color="#2563EB", hidden=False, parent=None):
        super().__init__(parent)
        self._color = _qcolor(color)
        self._hidden = bool(hidden)
        self.setFixedSize(22, 16)

    def set_state(self, color, hidden):
        self._color = _qcolor(color)
        self._hidden = bool(hidden)
        self.update()

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        pen = QtGui.QPen(self._color)
        if self._hidden:
            pen.setColor(_with_alpha(self._color, 0.55))
            pen.setWidthF(2.0)
            pen.setStyle(QtCore.Qt.CustomDashLine)
            pen.setDashPattern([3.0, 2.0])
        else:
            pen.setWidthF(2.4)
        pen.setCapStyle(QtCore.Qt.RoundCap)
        painter.setPen(pen)
        painter.drawLine(QtCore.QPointF(2.5, 8.0), QtCore.QPointF(19.5, 8.0))


class _LegendRow(QtWidgets.QWidget):
    """一行图例：悬停/选中/当前三种行底色 + 开关 + 色样 + 文本。"""

    hidden_requested = QtCore.Signal(str, bool)
    selection_requested = QtCore.Signal(str, bool)
    export_requested = QtCore.Signal(str)
    hover_changed = QtCore.Signal(bool)

    def __init__(self, entry, colors, parent=None, value_column=0):
        super().__init__(parent)
        key, text_value, color, hidden, selected, is_current = entry[:6]
        tooltip = str(entry[6]) if len(entry) > 6 and entry[6] else ""
        self._key = str(key)
        self._colors = colors
        self._hidden = bool(hidden)
        self._selected = bool(selected)
        self._current = bool(is_current)
        self._hover = False
        self.setFixedHeight(ROW_HEIGHT)
        self.setAttribute(QtCore.Qt.WA_Hover, True)
        layout = QtWidgets.QHBoxLayout(self)
        # 左侧 7px：给选中态的 2px accent 导轨留位（内容列对齐不变）。
        layout.setContentsMargins(7, 0, 2, 0)
        layout.setSpacing(0)
        self.checkbox = _LegendCheck(self)
        self.checkbox.setObjectName("legend_check_" + str(key))
        self.checkbox.setChecked(not self._hidden)
        self.checkbox.set_colors(colors)
        self.checkbox.toggled.connect(
            lambda checked, name=self._key:
            self.hidden_requested.emit(name, not bool(checked)))
        layout.addWidget(self.checkbox, 0, QtCore.Qt.AlignVCenter)
        layout.addSpacing(3)
        self.swatch = _Swatch(color, self._hidden, self)
        layout.addWidget(self.swatch, 0, QtCore.Qt.AlignVCenter)
        layout.addSpacing(6)
        self.label = _LegendLabel(str(text_value), str(key), self)
        self.label.set_colors(colors)
        self.label.set_value_column(value_column)
        self.label.set_state(self._selected, self._current, self._hidden)
        self.label.clicked.connect(
            lambda name, on=self._selected:
            self.selection_requested.emit(name, not on))
        self.label.activated.connect(self.export_requested.emit)
        layout.addWidget(self.label, 1, QtCore.Qt.AlignVCenter)
        if tooltip:
            self.setToolTip(tooltip)
            self.checkbox.setToolTip(tooltip)
            self.swatch.setToolTip(tooltip)
            self.label.setToolTip(tooltip)
        else:
            self.checkbox.setToolTip("Show / hide this curve")

    def set_colors(self, colors):
        self._colors = colors
        self.checkbox.set_colors(colors)
        self.label.set_colors(colors)

    def enterEvent(self, event):
        self._hover = True
        self.update()
        self.hover_changed.emit(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        self.hover_changed.emit(False)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        # 行背景也吞点击：避免事件冒泡成"拖动浮窗"或穿透到绘图区。
        event.accept()

    def mouseReleaseEvent(self, event):
        event.accept()

    def paintEvent(self, _event):
        colors = self._colors
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        rect = QtCore.QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        if self._hidden:
            return
        if self._selected:
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(colors["selected_bg"])
            painter.drawRoundedRect(rect, 6.0, 6.0)
            # 选中态的非色彩编码：左侧 2px accent 导轨。
            painter.setBrush(colors["accent"])
            painter.drawRoundedRect(
                QtCore.QRectF(2.0, 3.0, 2.0, self.height() - 6.0), 1.0, 1.0)
        elif self._hover:
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(colors["hover_bg"])
            painter.drawRoundedRect(rect, 6.0, 6.0)


class _LegendGrip(QtWidgets.QWidget):
    """拖拽抓取区（2x3 点阵）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(12, 14)
        self._color = _qcolor("#64748B")
        self.setCursor(QtCore.Qt.SizeAllCursor)
        self.setToolTip("Drag to move")

    def set_color(self, color):
        self._color = _qcolor(color)
        self.update()

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(_with_alpha(self._color, 0.7))
        for y in (3.5, 7.0, 10.5):
            for x in (3.5, 8.0):
                painter.drawEllipse(QtCore.QPointF(x, y), 1.05, 1.05)


class _LegendClose(QtWidgets.QPushButton):
    """无边框浮窗的关闭按钮（悬停给软底 + 深色叉）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(18, 18)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setToolTip("Hide legend")
        self.setFocusPolicy(QtCore.Qt.NoFocus)
        self._colors = _colors_from_spec({})
        self.setStyleSheet(
            "QPushButton { background: transparent; border: none; }")

    def set_colors(self, colors):
        self._colors = colors
        self.update()

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        colors = self._colors
        if self.underMouse():
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(colors["hover_bg"])
            painter.drawRoundedRect(QtCore.QRectF(1.0, 1.0, 22.0, 22.0), 6.0, 6.0)
            color = colors["text"]
        else:
            color = _with_alpha(colors["muted"], 0.95)
        pen = QtGui.QPen(color, 1.5)
        pen.setCapStyle(QtCore.Qt.RoundCap)
        painter.setPen(pen)
        painter.drawLine(QtCore.QPointF(8.6, 8.6), QtCore.QPointF(15.4, 15.4))
        painter.drawLine(QtCore.QPointF(15.4, 8.6), QtCore.QPointF(8.6, 15.4))


class LegendWidget(QtWidgets.QFrame):
    """自绘图例卡片：勾选隐藏、单击选中、双击导出；浮窗模式带抓取条/关闭钮。"""

    hidden_toggled = QtCore.Signal(str, bool)
    selection_toggled = QtCore.Signal(str, bool)
    export_requested = QtCore.Signal(str)
    retained_context_requested = QtCore.Signal(str, QtCore.QPoint)
    current_context_requested = QtCore.Signal(str, QtCore.QPoint)
    entries_changed = QtCore.Signal()
    close_requested = QtCore.Signal()
    hover_hint_changed = QtCore.Signal(str)
    curve_hovered = QtCore.Signal(str)

    def __init__(self, parent=None, *, manage_retained=False):
        super().__init__(parent)
        self.setObjectName("legend_overlay")
        self.setAttribute(QtCore.Qt.WA_StyledBackground, True)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self.setMinimumSize(*LEGEND_MIN_SIZE)
        self._rows = {}
        self._last_hover_hint = ""
        self._manage_retained = manage_retained
        self.manage_current = False
        self._spec = None
        self._colors = _colors_from_spec({})
        self._floating = False
        self._drag_origin = None
        self._drag_window_pos = None
        self._layout = QtWidgets.QVBoxLayout(self)
        self._layout.setContentsMargins(6, 5, 6, 6)
        self._layout.setSpacing(0)
        self._header = None
        self._title_text = ""
        self._rows_host = QtWidgets.QWidget(self)
        self._rows_host.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self._rows_layout = QtWidgets.QVBoxLayout(self._rows_host)
        self._rows_layout.setContentsMargins(0, 0, 0, 0)
        self._rows_layout.setSpacing(2)
        self._layout.addWidget(self._rows_host, 1)
        self._build_header()

    # ------------------------------------------------------------------ #
    # 结构
    # ------------------------------------------------------------------ #
    def _build_header(self):
        header = QtWidgets.QWidget(self)
        header.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        header.setFixedHeight(HEADER_HEIGHT)
        layout = QtWidgets.QHBoxLayout(header)
        layout.setContentsMargins(4, 0, 0, 0)
        layout.setSpacing(2)
        self._grip = _LegendGrip(header)
        layout.addWidget(self._grip, 0, QtCore.Qt.AlignVCenter)
        layout.addSpacing(6)
        self._title = QtWidgets.QLabel("", header)
        self._title.setFont(_eyebrow_font())
        self._title.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self._title.setToolTip("")
        layout.addWidget(self._title, 0, QtCore.Qt.AlignVCenter)
        layout.addStretch(1)
        self._close = _LegendClose(header)
        self._close.clicked.connect(self.close_requested.emit)
        layout.addWidget(self._close, 0, QtCore.Qt.AlignVCenter)
        header.setCursor(QtCore.Qt.SizeAllCursor)
        header.installEventFilter(self)
        self._header = header
        self._layout.insertWidget(0, header, 0)
        header.hide()

    def set_title(self, text):
        """浮窗眉标（KINETICS / SPECTRUM）；空串隐藏，内嵌模式不显示。"""
        self._title_text = str(text or "")
        self._title.setText(self._title_text)
        self._title.setVisible(bool(self._title_text))
        self._sync_title_color()
        self._layout.activate()

    def _sync_title_color(self):
        colors = self._colors
        color = _with_alpha(colors["muted"], 0.9)
        self._title.setStyleSheet(
            "color: rgba(%d, %d, %d, %d); background: transparent;"
            % (color.red(), color.green(), color.blue(), color.alpha()))

    def set_floating(self, floating):
        """浮窗模式：显示抓取条/关闭钮，加大圆角与内边距并挂阴影。"""
        self._floating = bool(floating)
        self._header.setVisible(self._floating)
        self._title.setVisible(bool(self._floating and self._title_text))
        self._layout.setSpacing(3 if self._floating else 0)
        margins = (6, 2, 6, 5) if self._floating else (8, 6, 8, 6)
        self._layout.setContentsMargins(*margins)
        if self._floating:
            shadow = QtWidgets.QGraphicsDropShadowEffect(self)
            shadow.setBlurRadius(24)
            shadow.setOffset(0, 5)
            shadow.setColor(QtGui.QColor(15, 23, 42, 60))
            self.setGraphicsEffect(shadow)
        else:
            self.setGraphicsEffect(None)
        self.updateGeometry()
        self.update()

    # ------------------------------------------------------------------ #
    # 主题 / 内容
    # ------------------------------------------------------------------ #
    def set_language(self, lang):
        from ..strings import ui_text
        if getattr(self, "_close", None) is not None:
            self._close.setToolTip(ui_text(lang, "legend_close_tooltip"))

    def set_spec(self, spec):
        self._spec = spec
        self._colors = _colors_from_spec(spec)
        if self._header is not None:
            self._grip.set_color(self._colors["muted"])
            self._close.set_colors(self._colors)
            self._sync_title_color()
        for row in self._rows.values():
            row[0].set_colors(self._colors)
        self.update()

    def _emit_hover_hint(self, hint):
        hint = str(hint or "")
        if hint != self._last_hover_hint:
            self._last_hover_hint = hint
            self.hover_hint_changed.emit(hint)

    def clear_hover_hint_cache(self):
        """Reset cached hover hint so the next hover re-emits cleanly."""
        self._last_hover_hint = ""

    def _on_row_hover_changed(self, hovered):
        row = self.sender() if hovered else None
        self.curve_hovered.emit(row._key if row and not row._hidden else "")
        self._emit_hover_hint("hint_legend_row" if hovered else "")

    def clear(self):
        self.curve_hovered.emit("")
        while self._rows_layout.count():
            item = self._rows_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                # 先 hide 再解除父子关系：否则 setParent(None) 会让这些行
                # 变成可见的顶层窗口，冒烟的"关窗后无可见顶层"断言会失败。
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        self._rows = {}
        self._emit_hover_hint("")

    def set_entries(self, entries):
        """entries: [(key, text, color, hidden, selected, is_current, tip)]。

        key 是隐藏/选中状态的身份（保留曲线用唯一标签；当前曲线用
        CURRENT_CURVE_KEY），text 是显示文案——两者分离后，同一坐标来自
        不同数据集的曲线不会互相牵连。
        """
        self.clear()
        value_column = self._measure_value_column(entries)
        for entry in entries:
            row = _LegendRow(entry, self._colors, self._rows_host,
                             value_column=value_column)
            row.hidden_requested.connect(self.hidden_toggled.emit)
            row.selection_requested.connect(self.selection_toggled.emit)
            row.export_requested.connect(self.export_requested.emit)
            row.hover_changed.connect(self._on_row_hover_changed)
            if (entry[5] and self.manage_current
                    or not entry[5] and self._manage_retained):
                context = (self.current_context_requested if entry[5]
                           else self.retained_context_requested)
                row.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
                row.customContextMenuRequested.connect(
                    lambda pos, row=row, key=str(entry[0]), context=context:
                    context.emit(key, row.mapToGlobal(pos)))
            self._rows_layout.addWidget(row)
            # 图例已可见时 Qt 不会自动 show 刚加进布局的子控件；隐藏行会被
            # 布局当空项忽略 -> sizeHint 退化，浮层缩成空卡片。
            row.show()
            self._rows[str(entry[0])] = (
                row, row.checkbox, row.label, bool(entry[3]),
                bool(entry[4]), str(entry[1]),
                str(entry[6]) if len(entry) > 6 and entry[6] else "")
        self._rows_layout.activate()
        self._layout.activate()
        self.adjustSize()
        self.updateGeometry()
        self.entries_changed.emit()

    @staticmethod
    def _measure_value_column(entries):
        # 所有带单位行的数值列宽（等宽数字右对齐 -> 单位起始 x 一致）。
        regular = QtGui.QFontMetrics(_mono_font(VALUE_FONT_POINT))
        bold = QtGui.QFontMetrics(_mono_font(VALUE_FONT_POINT,
                                             QtGui.QFont.DemiBold))
        width = 0
        for entry in entries:
            value, unit = _split_label(entry[1])
            if not unit:
                continue
            width = max(width, regular.horizontalAdvance(value),
                        bold.horizontalAdvance(value))
        return max(VALUE_COLUMN_MIN, width + 2)

    def rows_info(self):
        """供冒烟断言：[(显示文案, hidden, selected)]。"""
        return [(row[5] if len(row) > 5 else label, bool(row[3]), bool(row[4]))
                for label, row in self._rows.items()]

    def row_count(self):
        return len(self._rows)

    # ------------------------------------------------------------------ #
    # 绘制 / 拖拽
    # ------------------------------------------------------------------ #
    def paintEvent(self, _event):
        colors = self._colors
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        radius = CARD_RADIUS_FLOAT if self._floating else CARD_RADIUS_EMBED
        rect = QtCore.QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        background = _with_alpha(colors["surface"], 0.97)
        painter.setPen(QtGui.QPen(_with_alpha(colors["border"], 0.95), 1.0))
        painter.setBrush(background)
        painter.drawRoundedRect(rect, radius, radius)
        if (self._floating and self._header is not None
                and self._header.isVisible()):
            y = self._header.geometry().bottom() + 1.5
            painter.setPen(QtGui.QPen(
                _with_alpha(_blend(colors["surface"], colors["muted"], 0.40),
                            0.9), 1.0))
            painter.drawLine(QtCore.QPointF(8.0, y),
                             QtCore.QPointF(self.width() - 8.0, y))

    def _move_floating_window(self, global_pos):
        window = self.window()
        if (window is None or self._drag_origin is None
                or self._drag_window_pos is None):
            return
        delta = global_pos - self._drag_origin
        target = self._drag_window_pos + delta
        screens = QtGui.QGuiApplication.screens() or []
        screen_rects = [s.availableGeometry().getRect() for s in screens]
        size = window.size()
        cx, cy = clamp_drag_pos(
            (target.x(), target.y()),
            (size.width(), size.height()),
            (global_pos.x(), global_pos.y()),
            screen_rects,
            margin=FLOATING_MARGIN,
            header_height=HEADER_HEIGHT,
        )
        window.move(cx, cy)

    def eventFilter(self, watched, event):
        """抓取条拖动窗口（装在 header 上：子控件忽略的事件会冒泡到这里）。"""
        if self._floating and watched is self._header:
            kind = event.type()
            if (kind == QtCore.QEvent.MouseButtonPress
                    and event.button() == QtCore.Qt.LeftButton):
                self._drag_origin = event.globalPosition().toPoint()
                self._drag_window_pos = self.window().pos()
                return True
            if kind == QtCore.QEvent.MouseMove and self._drag_origin is not None:
                if not (event.buttons() & QtCore.Qt.LeftButton):
                    self._drag_origin = None
                    self._drag_window_pos = None
                    return False
                self._move_floating_window(event.globalPosition().toPoint())
                return True
            if kind in (QtCore.QEvent.MouseButtonRelease,
                        QtCore.QEvent.Hide,
                        QtCore.QEvent.WindowDeactivate):
                self._drag_origin = None
                self._drag_window_pos = None
                if kind == QtCore.QEvent.MouseButtonRelease:
                    return True
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event):
        # 图例覆盖层吞掉点击（行背景/色块等未处理的事件也会冒泡到这里），
        # 避免穿透到绘图区触发点选（同 v1 _in_legend 的提前 return）。
        event.accept()

    def mouseMoveEvent(self, event):
        if self._drag_origin is not None:
            if not (event.buttons() & QtCore.Qt.LeftButton):
                self._drag_origin = None
                self._drag_window_pos = None
            else:
                self._move_floating_window(event.globalPosition().toPoint())
        event.accept()

    def mouseReleaseEvent(self, event):
        self._drag_origin = None
        self._drag_window_pos = None
        event.accept()

    def leaveEvent(self, event):
        for row_tuple in self._rows.values():
            row_tuple[0]._hover = False
        self.curve_hovered.emit("")
        self._emit_hover_hint("")
        super().leaveEvent(event)

    def hideEvent(self, event):
        for row_tuple in self._rows.values():
            row_tuple[0]._hover = False
        self.curve_hovered.emit("")
        self._emit_hover_hint("")
        super().hideEvent(event)
