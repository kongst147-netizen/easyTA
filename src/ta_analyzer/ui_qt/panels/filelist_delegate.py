# -*- coding: utf-8 -*-
"""数据集列表自绘 delegate（v3.3.0 U4：列表主副层级 + 派生 badge + 选中/hover）。

契约：`QListWidgetItem.text()` 逐字保持 v1 文案 `"%s   %d×%d"`（冒烟 #16 直接
断言），所以层级信息（名称 / 维度 / 派生算子）放自定义 item data role，由本模块
按 role 绘制；**禁止**改 item 文本内容。

颜色不在这里硬编码：ControlsPanel.apply_colors() 把当前主题的 UI token
（theme.PALETTES，与 QSS 同源）注入 set_colors()，主题切换时整体刷新重绘。

行内布局（单行，行高 44）：
    [2px ACCENT 竖条] 主名 10pt（elide + tooltip 全名） … [badge] … 维度 9pt
    等宽 / 右对齐 / MUTED
"""
from PySide6 import QtCore, QtGui, QtWidgets

from ...core.kernel import PIPELINE_OP_LABELS
from ..strings import ui_text
from ..theme import FONT_FAMILIES

# item data role：层级信息只放 role，item.text() 仍是冒烟 #16 冻结的文案。
ROLE_NAME = QtCore.Qt.UserRole + 101
ROLE_DIMS = QtCore.Qt.UserRole + 102
ROLE_OP = QtCore.Qt.UserRole + 103
# v3.4.8 折叠行：数据集下标 / 折叠组（组头下标）/ 缩进层级。
ROLE_INDEX = QtCore.Qt.UserRole + 104
ROLE_GROUP = QtCore.Qt.UserRole + 105
ROLE_DEPTH = QtCore.Qt.UserRole + 106
ROLE_FOLDED = QtCore.Qt.UserRole + 107

ROW_HEIGHT = 44                 # 列表行高（delegate.sizeHint，v3.3.0 规格）
NAME_POINT_SIZE = 10.0          # 主名：body 字阶
DIMS_POINT_SIZE = 9.0           # 维度：aux 字阶 + 等宽
BADGE_POINT_SIZE = 8.0          # 派生 badge：chip 字阶
BADGE_HEIGHT = 16.0
BADGE_RADIUS = 4.0
BADGE_PAD_H = 6.0
ROW_PAD = 8.0                   # 行内左内边距（折叠按钮列之外）
DEPTH_INDENT = 14.0             # 折叠组展开后中间结果的缩进（每层）

# dataset.op -> badge 短标签；view op 不生成派生节点，未知算子不画 badge。
OP_BADGES = {
    "background_subtract": "BG",
    "smooth": "SMOOTH",
    "t0_shift": "t0",
    "chirp_correct": "CHIRP",
    "average": "AVG",
    "sum": "SUM",
    "subtract": "DIFF",
    "scaled_difference": "DIFF",
}


class FileListDelegate(QtWidgets.QStyledItemDelegate):
    """文件列表行绘制（主名 / 派生 badge / 维度 / 选中 / hover）。"""

    def __init__(self, view=None, colors=None, parent=None):
        super().__init__(parent)
        self._view = view
        self._lang = "EN"
        self._colors = dict(colors or {})
        self._font_cache = {}
        self._hover_row = -1
        self._viewport = None
        # v3.4.8：折叠按钮列宽（ControlsPanel 有折叠组时 > 0），文字整体右移。
        self._fold_column = 0.0
        if view is not None:
            # 自绘 hover 需要持续收到 mouse move；viewport 属性保证 Hover 事件。
            view.setMouseTracking(True)
            viewport = view.viewport()
            viewport.setMouseTracking(True)
            viewport.setAttribute(QtCore.Qt.WA_Hover, True)
            viewport.installEventFilter(self)
            self._viewport = viewport

    # ------------------------------------------------------------------ #
    # 外部同步（ControlsPanel.apply_colors / set_language 调用）
    # ------------------------------------------------------------------ #
    def set_colors(self, colors):
        """主题切换：替换 token 并重绘（dark 下不能残留浅色文字）。"""
        self._colors = dict(colors or {})
        self._font_cache.clear()
        self._repaint()

    def set_language(self, lang):
        """语言切换：badge tooltip 文案跟着换。"""
        self._lang = str(lang or "EN")
        self._repaint()

    def set_fold_column(self, width):
        """折叠组存在时在行首留出按钮列宽（0 = 普通行布局）。"""
        width = float(width or 0.0)
        if width == self._fold_column:
            return
        self._fold_column = width
        self._repaint()

    def row_inset(self):
        """行内文字的左内边距（折叠按钮列 + 固定 8px）。"""
        return self._fold_column + ROW_PAD

    def reset_hover(self):
        """列表重建后清掉旧 hover 行，避免残留高亮。"""
        if self._hover_row != -1:
            self._hover_row = -1
            self._repaint()

    def _repaint(self):
        viewport = self._viewport
        if viewport is None:
            return
        try:
            viewport.update()
        except RuntimeError:      # C++ 侧已销毁（窗口/面板析构阶段）
            self._view = None
            self._viewport = None

    # ------------------------------------------------------------------ #
    # 行高 / hover 跟踪
    # ------------------------------------------------------------------ #
    def sizeHint(self, option, index):
        # 宽度返回 0：QListView 会把行拉满视口宽度（长名在 paint 里 elide，
        # 不再出现横向滚动；item.text() 仍保持冒烟 #16 的文案不受影响）。
        return QtCore.QSize(0, ROW_HEIGHT)

    def eventFilter(self, obj, event):
        view = self._view
        if view is not None and obj is self._viewport:
            try:
                self._track_hover(view, event)
            except RuntimeError:      # C++ 侧已销毁（窗口/面板析构阶段）
                self._view = None
                self._viewport = None
        return super().eventFilter(obj, event)

    def _track_hover(self, view, event):
        etype = event.type()
        if etype in (QtCore.QEvent.MouseMove, QtCore.QEvent.HoverMove):
            point = event.position().toPoint()
            index = view.indexAt(point)
            row = index.row() if index.isValid() else -1
            if row != self._hover_row:
                self._hover_row = row
                self._repaint()
        elif etype in (QtCore.QEvent.Leave, QtCore.QEvent.HoverLeave):
            self.reset_hover()

    # ------------------------------------------------------------------ #
    # badge tooltip：命中 badge 显示 PIPELINE_OP_LABELS 全名，其余走 item tooltip
    # ------------------------------------------------------------------ #
    def helpEvent(self, event, view, option, index):
        if event.type() == QtCore.QEvent.ToolTip:
            op = str(index.data(ROLE_OP) or "")
            if op:
                geometry = self._row_geometry(QtCore.QRect(option.rect), index)
                badge_rect = geometry["badge_rect"]
                if (not badge_rect.isEmpty()
                        and badge_rect.contains(QtCore.QPointF(event.pos()))):
                    label = PIPELINE_OP_LABELS.get(op)
                    if label:
                        text = ui_text(self._lang, "derived_tooltip") % label
                        QtWidgets.QToolTip.showText(event.globalPos(), text, view)
                        return True
        return super().helpEvent(event, view, option, index)

    # ------------------------------------------------------------------ #
    # 字体 / 颜色
    # ------------------------------------------------------------------ #
    def _font(self, key, point_size, weight=None, mono=False):
        cached = self._font_cache.get(key)
        if cached is not None:
            return cached
        font = QtGui.QFont()
        if mono:
            # token 形如 "Cascadia Mono, Consolas, monospace"（QSS 语法）。
            token = str(self._colors.get("mono_family") or "")
            families = [part.strip() for part in token.split(",") if part.strip()]
            families = [name for name in families
                        if name.lower() not in ("monospace", "sans-serif", "serif")]
            if families:
                font.setFamilies(families)
            font.setStyleHint(QtGui.QFont.Monospace)
        else:
            font.setFamilies(list(FONT_FAMILIES))
        font.setPointSizeF(float(point_size))
        if weight is not None:
            font.setWeight(weight)
        self._font_cache[key] = font
        return font

    def _color(self, key):
        value = self._colors.get(key)
        if not value:
            # 理论上 token 总会在构造/apply_colors 时注入；兜底用同组文字色避免空笔。
            value = self._colors.get("text")
        return QtGui.QColor(value)

    # ------------------------------------------------------------------ #
    # 行内几何：名称区 / badge / 维度区
    # ------------------------------------------------------------------ #
    def _row_geometry(self, rect, index):
        name_font = self._font("name", NAME_POINT_SIZE)
        dims_font = self._font("dims", DIMS_POINT_SIZE, mono=True)
        badge_font = self._font("badge", BADGE_POINT_SIZE,
                                weight=QtGui.QFont.DemiBold)
        name_metrics = QtGui.QFontMetrics(name_font)
        dims_metrics = QtGui.QFontMetrics(dims_font)
        badge_metrics = QtGui.QFontMetrics(badge_font)

        name = str(index.data(ROLE_NAME) or "")
        dims = str(index.data(ROLE_DIMS) or "")
        op = str(index.data(ROLE_OP) or "")
        badge = OP_BADGES.get(op, "") if op else ""

        inner = QtCore.QRectF(rect).adjusted(3.0, 2.0, -3.0, -2.0)
        text_height = float(max(name_metrics.height(), dims_metrics.height()))
        center_y = inner.center().y()
        dims_width = float(dims_metrics.horizontalAdvance(dims)) if dims else 0.0
        dims_rect = QtCore.QRectF(inner.right() - 8.0 - dims_width,
                                  center_y - text_height / 2.0,
                                  dims_width, text_height)
        badge_rect = QtCore.QRectF()
        badge_width = 0.0
        if badge:
            text_width = float(badge_metrics.horizontalAdvance(badge))
            badge_width = text_width + 2.0 * BADGE_PAD_H
            badge_rect = QtCore.QRectF(
                dims_rect.left() - 8.0 - badge_width,
                center_y - BADGE_HEIGHT / 2.0,
                badge_width, BADGE_HEIGHT)
        depth = int(index.data(ROLE_DEPTH) or 0)
        indent = DEPTH_INDENT * max(0, depth)
        name_left = inner.left() + self.row_inset() + 4.0 + indent
        name_right = (badge_rect.left() if badge else dims_rect.left()) - 8.0
        name_rect = QtCore.QRectF(name_left, center_y - text_height / 2.0,
                                  max(0.0, name_right - name_left), text_height)
        return {
            "name": name,
            "dims": dims,
            "badge": badge,
            "name_rect": name_rect,
            "dims_rect": dims_rect,
            "badge_rect": badge_rect,
            "name_font": name_font,
            "dims_font": dims_font,
            "badge_font": badge_font,
            "name_metrics": name_metrics,
        }

    # ------------------------------------------------------------------ #
    # paint
    # ------------------------------------------------------------------ #
    def paint(self, painter, option, index):
        selected = bool(option.state & QtWidgets.QStyle.State_Selected)
        hovered = (not selected and index.row() == self._hover_row)
        painter.save()
        try:
            painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
            painter.setRenderHint(QtGui.QPainter.TextAntialiasing, True)
            rect = QtCore.QRect(option.rect)
            if selected or hovered:
                self._paint_background(painter, rect, selected)
            geometry = self._row_geometry(rect, index)
            self._paint_name(painter, geometry)
            if geometry["badge"]:
                self._paint_badge(painter, geometry)
            self._paint_dims(painter, geometry)
        finally:
            painter.restore()

    def _paint_background(self, painter, rect, selected):
        background = QtCore.QRectF(rect).adjusted(2.0, 2.0, -2.0, -2.0)
        painter.setPen(QtCore.Qt.NoPen)
        if selected:
            painter.setBrush(self._color("chip_active_bg"))
            painter.drawRoundedRect(background, 8.0, 8.0)
            # 左侧 2px ACCENT 竖条（选中态不用整行强调色）。
            bar = QtCore.QRectF(background.left() + 1.0,
                                background.top() + 7.0,
                                2.0,
                                max(2.0, background.height() - 14.0))
            painter.setBrush(self._color("accent"))
            painter.drawRoundedRect(bar, 1.0, 1.0)
        else:
            hover_color = self._color("hover_bg")
            hover_color.setAlpha(150)      # 半透明底：暗/亮主题都不过分抢眼
            painter.setBrush(hover_color)
            painter.drawRoundedRect(background, 8.0, 8.0)

    def _paint_name(self, painter, geometry):
        rect = geometry["name_rect"]
        if rect.width() <= 0.0:
            return
        painter.setPen(self._color("text"))
        painter.setFont(geometry["name_font"])
        text = geometry["name_metrics"].elidedText(
            geometry["name"], QtCore.Qt.ElideRight, int(round(rect.width())))
        painter.drawText(rect,
                         QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft, text)

    def _paint_badge(self, painter, geometry):
        rect = geometry["badge_rect"]
        if rect.isEmpty():
            return
        pen = QtGui.QPen(self._color("chip_border"), 1.0)
        painter.setPen(pen)
        painter.setBrush(self._color("chip_bg"))
        painter.drawRoundedRect(rect, BADGE_RADIUS, BADGE_RADIUS)
        painter.setPen(self._color("muted"))
        painter.setFont(geometry["badge_font"])
        painter.drawText(rect, QtCore.Qt.AlignCenter, geometry["badge"])

    def _paint_dims(self, painter, geometry):
        rect = geometry["dims_rect"]
        if rect.isEmpty():
            return
        painter.setPen(self._color("muted"))
        painter.setFont(geometry["dims_font"])
        painter.drawText(rect,
                         QtCore.Qt.AlignVCenter | QtCore.Qt.AlignRight,
                         geometry["dims"])
