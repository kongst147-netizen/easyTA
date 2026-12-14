"""Shared data-coordinate selection and export for analysis plots."""
import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets as Q

from ...core.analysis_tables import tsv
from .. import plot_actions
from ..plotting import linlog_inverse


def time_value(x, scale, threshold=1.):
    if scale == "linlog":
        return float(linlog_inverse([x], threshold)[0])
    if scale == "log":
        return float(np.power(10., x))
    return float(x)


def snapped(axis, a, b):
    ends = [float(axis[np.argmin(abs(axis-v))]) for v in (a, b)]
    return sorted(ends)


def task_bar(labels, spec):
    tabs = Q.QTabBar()
    tabs.setObjectName("analysis_tasks")
    tabs.setExpanding(False)
    tabs.setUsesScrollButtons(False)
    tabs.setSizePolicy(Q.QSizePolicy.Minimum, Q.QSizePolicy.Fixed)
    tabs.setDrawBase(False)
    tabs.setStyleSheet("""
        QTabBar#analysis_tasks::tab { padding: 8px 16px; margin-right: 4px;
            color: %s; background: transparent; border: none; border-bottom: 3px solid transparent; }
        QTabBar#analysis_tasks::tab:selected { color: %s; border-bottom-color: %s; font-weight: 600; }
        QTabBar#analysis_tasks::tab:hover { background: %s; }
    """ % (spec["text"], spec["palette"][0], spec["palette"][0], spec["axes_bg"]))
    for label in labels:
        tabs.addTab(label)
    return tabs


def origin_payload(title, table):
    if not table:
        return None
    labels, rows = table
    data = np.asarray(list(rows), dtype=float)
    if not data.size:
        return None
    x_names = {"delay_ps", "wavelength_nm", "power_uW", "time_ps", "occupancy"}
    axes = ["x" if i == 0 or key in x_names else "y" for i, key in enumerate(labels)]
    units = [next((unit for unit in ("mOD", "ps", "nm", "uW") if str(label).endswith("_"+unit)), "")
             for label in labels]
    return title, [col.copy() for col in data.T], list(map(str, labels)), units, axes


class PlotActions(QtCore.QObject):
    """Intercept only a plot's data area. Axis editing and wheel zoom stay native."""
    def __init__(self, plot, app, title, data, *, drag=None, click=None, extras=None):
        super().__init__(plot)
        self.plot, self.app = plot, app
        self.title, self.data = title, data
        self.drag, self.click, self.extras = drag, click, extras
        self.start = self.shade = None
        plot.analysis_actions = self
        plot.getPlotItem().setMenuEnabled(False)
        plot.getViewBox().setMenuEnabled(False)
        plot.viewport().installEventFilter(self)

    def tr_text(self, zh, en):
        return zh if self.app.lang == "ZH" else en

    def notify(self, text):
        Q.QToolTip.showText(QtGui.QCursor.pos(), text, self.plot)

    def copy(self):
        text = tsv(self.data())
        if text:
            plot_actions.set_clipboard(text)
        self.notify(self.tr_text("已复制", "Copied") if text else self.tr_text("暂无数据", "No data"))
        return bool(text)

    def image(self, path=None):
        if path is None:
            path, _ = Q.QFileDialog.getSaveFileName(self.plot, self.title, self.title+".png", "PNG (*.png)")
        if not path:
            return False
        if not path.lower().endswith(".png"):
            path += ".png"
        image = QtGui.QImage(self.plot.size()*2, QtGui.QImage.Format_ARGB32)
        image.fill(QtCore.Qt.transparent)
        image.setDevicePixelRatio(2.)
        painter = QtGui.QPainter(image)
        try:
            self.plot.render(painter)
        finally:
            painter.end()
        ok = image.save(path)
        if not ok:
            self.notify(self.tr_text("无法保存图片", "Image save failed"))
        return ok

    def origin(self):
        from ..origin_controller import export_origin_payload
        payload = origin_payload(self.title, self.data())
        if not payload:
            self.notify(self.tr_text("暂无数据", "No data"))
            return False
        return export_origin_payload(self.app, "analysis", payload, log_label=self.title)

    def menu(self):
        menu = Q.QMenu(self.plot)
        menu.setAttribute(QtCore.Qt.WA_DeleteOnClose)
        t = self.tr_text
        if self.extras:
            self.extras(menu)
            menu.addSeparator()
        for label, callback in ((t("复制图中数据", "Copy plot data"), self.copy),
                                (t("导出图片…", "Save PNG…"), self.image),
                                (t("发送到 Origin", "Send to Origin"), self.origin)):
            menu.addAction(label).triggered.connect(lambda checked=False, f=callback: f())
        return menu

    def clear_drag(self):
        self.start = None
        if self.shade is not None:
            self.plot.removeItem(self.shade)
            self.shade = None

    def eventFilter(self, obj, event):
        E = QtCore.QEvent.Type
        kind = event.type()
        if kind == E.Hide and self.start is not None:
            self.clear_drag()
        if kind == E.ContextMenu:
            return True
        if kind not in (E.MouseButtonPress, E.MouseMove, E.MouseButtonRelease):
            return False
        if kind == E.MouseMove and self.start is None:
            return False
        point = event.position().toPoint()
        view = self.plot.getViewBox()
        scene = self.plot.mapToScene(point)
        inside = view.sceneBoundingRect().contains(scene)
        if kind != E.MouseMove and event.button() == QtCore.Qt.RightButton:
            if not inside:
                return False
            if kind == E.MouseButtonPress:
                self.menu().popup(event.globalPosition().toPoint())
            return True
        if not self.drag and not self.click:
            return False
        if kind != E.MouseMove and event.button() != QtCore.Qt.LeftButton:
            return False
        x = view.mapSceneToView(scene).x()
        if kind == E.MouseButtonPress:
            if not inside:
                return False
            self.start = (point.x(), x)
            return True
        if self.start is None:
            return False
        px, a = self.start
        moved = abs(point.x()-px) >= 5
        if kind == E.MouseMove:
            if moved and self.drag:
                if self.shade is None:
                    self.shade = pg.LinearRegionItem((a, x), movable=False,
                                                      brush=pg.mkBrush(48, 119, 240, 50))
                    self.plot.addItem(self.shade, ignoreBounds=True)
                self.shade.setRegion((a, x))
            return True
        self.clear_drag()
        if moved and self.drag:
            self.drag(*sorted((a, x)))
        elif self.click and inside:
            self.click(x, bool(event.modifiers() & QtCore.Qt.ShiftModifier))
        return True
