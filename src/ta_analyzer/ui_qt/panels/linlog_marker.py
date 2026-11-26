# -*- coding: utf-8 -*-
"""Interactive on-axis Lin-Log breakpoint slider badge and reference line."""
import math
import time

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from ..plotting import (
    linlog_inverse,
    linlog_threshold_bounds,
    sanitize_linlog_threshold,
)
from ..strings import ui_text


class _LinLogBadge(QtWidgets.QGraphicsObject):
    """Draggable triangle badge positioned at u = 1.0 on the time axis."""

    def __init__(self, owner, parent=None, orientation="bottom"):
        super().__init__(parent)
        self._owner = owner
        self._orientation = "left" if orientation == "left" else "bottom"
        self._hovered = False
        self.setZValue(40)
        self.setAcceptHoverEvents(True)
        self.setAcceptedMouseButtons(QtCore.Qt.LeftButton)
        self.setFlag(QtWidgets.QGraphicsItem.ItemIgnoresTransformations, True)
        self.setCursor(
            QtCore.Qt.SizeVerCursor
            if self._orientation == "left"
            else QtCore.Qt.SizeHorCursor
        )

    def boundingRect(self):
        if self._orientation == "left":
            return QtCore.QRectF(-14.0, -9.0, 18.0, 18.0)
        return QtCore.QRectF(-9.0, -4.0, 18.0, 18.0)

    def shape(self):
        path = QtGui.QPainterPath()
        path.addRect(self.boundingRect())
        return path

    def paint(self, painter, _option, _widget=None):
        painter.save()
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        accent = self._owner._accent_color()
        fill_color = pg.mkColor(accent)
        if self._hovered or self._owner.is_dragging():
            fill_color = fill_color.lighter(115)
        border_color = pg.mkColor(self._owner._border_color())
        painter.setPen(QtGui.QPen(border_color, 1.2))
        painter.setBrush(QtGui.QBrush(fill_color))
        if self._orientation == "left":
            poly = QtGui.QPolygonF([
                QtCore.QPointF(2.0, 0.0),
                QtCore.QPointF(-10.0, -6.0),
                QtCore.QPointF(-10.0, 6.0),
            ])
        else:
            poly = QtGui.QPolygonF([
                QtCore.QPointF(0.0, -2.0),
                QtCore.QPointF(-6.0, 10.0),
                QtCore.QPointF(6.0, 10.0),
            ])
        painter.drawPolygon(poly)
        painter.restore()

    def hoverEnterEvent(self, event):
        self._hovered = True
        self.update()
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event):
        self._hovered = False
        self.update()
        super().hoverLeaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            event.accept()
            self._owner.begin_drag(event.scenePos())
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._owner.is_dragging():
            event.accept()
            self._owner.move_drag(event.scenePos())
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton and self._owner.is_dragging():
            event.accept()
            self._owner.end_drag(event.scenePos())
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class LinLogAxisMarker(QtCore.QObject):
    """Manages the u = 1.0 breakpoint badge, reference line, capsule, and drag math."""

    threshold_changed = QtCore.Signal(float)
    threshold_finished = QtCore.Signal(float)
    edit_requested = QtCore.Signal()

    def __init__(self, plot_widget, orientation="bottom"):
        super().__init__(plot_widget)
        self.plot = plot_widget
        self.plot_item = plot_widget.getPlotItem()
        self.view_box = self.plot_item.getViewBox()
        self.orientation = "left" if orientation == "left" else "bottom"
        self._active = False
        self._threshold_ps = 1.0
        self._times = np.array([], dtype=float)
        self._spec = {}
        self._lang = "EN"
        self._dragging = False
        self._drag_moved = False
        self._panel_captured = False
        self._press_scene_pos = None
        self._drag_state = None
        self._drag_press_seq = None
        self._finished_press_seq = None
        self._pending_threshold = None
        self._last_emit_time = 0.0

        self._throttle_timer = QtCore.QTimer(self)
        self._throttle_timer.setSingleShot(True)
        self._throttle_timer.setInterval(16)
        self._throttle_timer.timeout.connect(self._flush_live_threshold)

        angle = 0 if self.orientation == "left" else 90
        self.ref_line = pg.InfiniteLine(
            pos=1.0, angle=angle, movable=False, pen=self._ref_pen()
        )
        self.ref_line.setObjectName("linlog_ref_line_%s" % self.orientation)
        self.ref_line.setZValue(18)
        try:
            self.ref_line.setAcceptedMouseButtons(QtCore.Qt.NoButton)
        except Exception:       # noqa: BLE001
            pass
        self.plot_item.addItem(self.ref_line, ignoreBounds=True)
        self.ref_line.setVisible(False)

        self.badge = _LinLogBadge(
            self, parent=self.plot_item, orientation=self.orientation
        )
        self.badge.setVisible(False)

        self.capsule = QtWidgets.QLabel("", self.plot.viewport())
        self.capsule.setObjectName("linlog_drag_capsule_%s" % self.orientation)
        self.capsule.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        self.capsule.setAlignment(QtCore.Qt.AlignCenter)
        self.capsule.hide()

        self.view_box.sigRangeChanged.connect(self.sync_position)
        self.view_box.sigResized.connect(self.sync_position)
        self._apply_styles()

    def _accent_color(self):
        spec = self._spec or {}
        return spec.get("accent") or spec.get("tr") or "#2563EB"

    def _border_color(self):
        spec = self._spec or {}
        return spec.get("axes_bg") or "#FFFFFF"

    def _ref_pen(self):
        color = pg.mkColor(self._accent_color())
        color.setAlphaF(0.45)
        return pg.mkPen(color, width=1.0, style=QtCore.Qt.DotLine)

    def _apply_styles(self):
        self.ref_line.setPen(self._ref_pen())
        accent = self._accent_color()
        self.capsule.setStyleSheet(
            "QLabel {"
            " background-color: %s;"
            " color: #FFFFFF;"
            " border-radius: 6px;"
            " padding: 2px 7px;"
            " font-family: 'Cascadia Mono', 'Consolas', monospace;"
            " font-size: 9pt;"
            " font-weight: 600;"
            "}" % accent
        )
        self._update_tooltip()
        self.badge.update()

    def _update_tooltip(self):
        tip = ui_text(self._lang, "linlog_marker_tip").format(
            t=float(self._threshold_ps)
        )
        self.badge.setToolTip(tip)

    def set_spec(self, spec):
        self._spec = dict(spec or {})
        self._apply_styles()

    def set_language(self, lang):
        self._lang = str(lang or "EN")
        self._update_tooltip()

    def set_active(
        self,
        active,
        *,
        threshold_ps=None,
        times=None,
        spec=None,
        lang=None,
    ):
        self._active = bool(active)
        if threshold_ps is not None:
            self._threshold_ps = sanitize_linlog_threshold(threshold_ps, 1.0)
        if times is not None:
            self._times = np.asarray(times, dtype=float)
        if spec is not None:
            self._spec = dict(spec)
        if lang is not None:
            self._lang = str(lang)
        self._apply_styles()
        if not self._active:
            self.cancel_drag()
        self.sync_position()

    def cancel_drag(self):
        """Abort any active marker drag cleanly and restore badge state."""
        self._throttle_timer.stop()
        self._dragging = False
        self._drag_moved = False
        self._panel_captured = False
        self._press_scene_pos = None
        self._drag_state = None
        self._drag_press_seq = None
        self._finished_press_seq = None
        self._pending_threshold = None
        self.capsule.hide()
        self.badge.setOpacity(1.0)
        self.badge.update()

    def hover_cursor(self):
        return (
            QtCore.Qt.SizeVerCursor
            if self.orientation == "left"
            else QtCore.Qt.SizeHorCursor
        )

    def is_dragging(self):
        return bool(self._dragging)

    def is_panel_captured(self):
        return bool(self._panel_captured)

    def just_finished(self, press_seq=None):
        if self._finished_press_seq is None or press_seq is None:
            return False
        return int(press_seq) == int(self._finished_press_seq)

    def is_marker_visible(self):
        return bool(
            self._active
            and self.badge.isVisible()
            and self.badge.opacity() > 0.0
        )

    def marker_scene_pos(self):
        if not self.is_marker_visible():
            return None
        return QtCore.QPointF(self.badge.scenePos())

    def drag_capsule_text(self):
        return self.capsule.text() if self.capsule.isVisible() else ""

    def sync_position(self, *_args):
        if not self._active:
            if self._dragging:
                self.cancel_drag()
            self.ref_line.setVisible(False)
            self.badge.setVisible(False)
            self.badge.setOpacity(1.0)
            return
        try:
            x_range, y_range = self.view_box.viewRange()
            axis_range = y_range if self.orientation == "left" else x_range
            lo = min(float(axis_range[0]), float(axis_range[1]))
            hi = max(float(axis_range[0]), float(axis_range[1]))
        except Exception:       # noqa: BLE001
            self.ref_line.setVisible(False)
            if self._dragging:
                self.badge.setOpacity(0.0)
                self.badge.setVisible(True)
            else:
                self.badge.setVisible(False)
                self.badge.setOpacity(1.0)
            return
        if not (math.isfinite(lo) and math.isfinite(hi)) or not (lo - 1e-9 <= 1.0 <= hi + 1e-9):
            self.ref_line.setVisible(False)
            if self._dragging:
                if math.isfinite(lo) and math.isfinite(hi):
                    try:
                        u_edge = min(max(1.0, lo), hi)
                        vb_rect = self.view_box.sceneBoundingRect()
                        if self.orientation == "left":
                            mapped = self.view_box.mapViewToScene(QtCore.QPointF(0.0, u_edge))
                            edge_scene = QtCore.QPointF(vb_rect.left(), mapped.y())
                        else:
                            mapped = self.view_box.mapViewToScene(QtCore.QPointF(u_edge, 0.0))
                            edge_scene = QtCore.QPointF(mapped.x(), vb_rect.bottom())
                        self.badge.setPos(self.plot_item.mapFromScene(edge_scene))
                    except Exception:   # noqa: BLE001
                        pass
                self.badge.setOpacity(0.0)
                self.badge.setVisible(True)
            else:
                self.badge.setVisible(False)
                self.badge.setOpacity(1.0)
            return
        self.ref_line.setPos(1.0)
        self.ref_line.setVisible(True)
        try:
            vb_rect = self.view_box.sceneBoundingRect()
            if self.orientation == "left":
                mapped = self.view_box.mapViewToScene(QtCore.QPointF(0.0, 1.0))
                target_scene = QtCore.QPointF(vb_rect.left(), mapped.y())
            else:
                mapped = self.view_box.mapViewToScene(QtCore.QPointF(1.0, 0.0))
                target_scene = QtCore.QPointF(mapped.x(), vb_rect.bottom())
            self.badge.setPos(self.plot_item.mapFromScene(target_scene))
            self.badge.setOpacity(1.0)
            self.badge.setVisible(True)
        except Exception:       # noqa: BLE001
            if self._dragging:
                self.badge.setOpacity(0.0)
                self.badge.setVisible(True)
            else:
                self.badge.setVisible(False)
                self.badge.setOpacity(1.0)

    def hit_test(self, scene_pos, pad=8.0):
        if not self.is_marker_visible() or scene_pos is None:
            return False
        try:
            rect = self.badge.mapRectToScene(self.badge.boundingRect()).adjusted(
                -pad, -pad, pad, pad
            )
            if rect.contains(scene_pos):
                return True
            pos = self.badge.scenePos()
            if math.hypot(scene_pos.x() - pos.x(), scene_pos.y() - pos.y()) <= 14.0:
                return True
        except Exception:       # noqa: BLE001
            return False
        return False

    def request_edit(self):
        if self._active:
            self.edit_requested.emit()

    def _compute_candidate(self, scene_pos):
        state = self._drag_state
        if state is None or scene_pos is None:
            return float(self._threshold_ps)
        coord = float(
            scene_pos.y() if self.orientation == "left" else scene_pos.x()
        )
        s_adj = coord - state["press_offset"]
        p_lo, p_hi = state["scene_span_start"]
        span_p = p_hi - p_lo
        if abs(span_p) <= 1e-12:
            frac = 0.5
        else:
            frac = (s_adj - p_lo) / span_p
        u_lo, u_hi = state["u_range_start"]
        u_frozen = u_lo + frac * (u_hi - u_lo)
        t_cand = float(linlog_inverse(u_frozen, state["t_start_lin"]))
        if not math.isfinite(t_cand):
            t_cand = state["t_bounds"][1]
        b_lo, b_hi = state["t_bounds"]
        return float(min(max(t_cand, b_lo), b_hi))

    def _show_capsule(self, t_val):
        text = ui_text(self._lang, "linlog_drag_label").format(t=float(t_val))
        self.capsule.setText(text)
        self.capsule.adjustSize()
        vp = self.plot.viewport()
        vp_w = max(1, int(vp.width()))
        vp_h = max(1, int(vp.height()))
        cw = int(self.capsule.width())
        ch = int(self.capsule.height())
        scene_pt = (
            QtCore.QPointF(self.badge.scenePos())
            if (self._active and self.badge.isVisible())
            else None
        )
        if scene_pt is not None:
            vp_pt = self.plot.mapFromScene(scene_pt)
            if self.orientation == "left":
                x = int(vp_pt.x()) + 12
                y = int(vp_pt.y()) - ch // 2
            else:
                x = int(vp_pt.x()) - cw // 2
                y = int(vp_pt.y()) - ch - 14
        else:
            x, y = 12, 12
        x = max(4, min(x, max(4, vp_w - cw - 4)))
        y = max(4, min(y, max(4, vp_h - ch - 4)))
        self.capsule.move(x, y)
        self.capsule.show()
        self.capsule.raise_()

    def _flush_live_threshold(self):
        if self._pending_threshold is None:
            return
        val = float(self._pending_threshold)
        self._last_emit_time = time.monotonic()
        self.threshold_changed.emit(val)

    def begin_drag(self, scene_pos=None, *, panel_captured=False):
        if not self._active:
            return False
        axis_idx = 1 if self.orientation == "left" else 0
        u_lo, u_hi = [float(v) for v in self.view_box.viewRange()[axis_idx]]
        if axis_idx == 1:
            p_lo_pt = self.view_box.mapViewToScene(QtCore.QPointF(0.0, u_lo))
            p_hi_pt = self.view_box.mapViewToScene(QtCore.QPointF(0.0, u_hi))
            m_pt = self.view_box.mapViewToScene(QtCore.QPointF(0.0, 1.0))
            p_lo, p_hi = float(p_lo_pt.y()), float(p_hi_pt.y())
            marker_coord = float(m_pt.y())
            press_coord = marker_coord if scene_pos is None else float(scene_pos.y())
        else:
            p_lo_pt = self.view_box.mapViewToScene(QtCore.QPointF(u_lo, 0.0))
            p_hi_pt = self.view_box.mapViewToScene(QtCore.QPointF(u_hi, 0.0))
            m_pt = self.view_box.mapViewToScene(QtCore.QPointF(1.0, 0.0))
            p_lo, p_hi = float(p_lo_pt.x()), float(p_hi_pt.x())
            marker_coord = float(m_pt.x())
            press_coord = marker_coord if scene_pos is None else float(scene_pos.x())
        t_start = sanitize_linlog_threshold(self._threshold_ps, 1.0)
        t_view_lo = float(linlog_inverse(u_lo, t_start))
        t_view_hi = float(linlog_inverse(u_hi, t_start))
        self._drag_state = {
            "t_start_lin": t_start,
            "u_range_start": (u_lo, u_hi),
            "scene_span_start": (p_lo, p_hi),
            "t_view_bounds": (min(t_view_lo, t_view_hi), max(t_view_lo, t_view_hi)),
            "press_offset": press_coord - marker_coord,
            "t_bounds": linlog_threshold_bounds(self._times),
        }
        self._dragging = True
        self._drag_moved = False
        self._panel_captured = bool(panel_captured)
        self._press_scene_pos = (
            QtCore.QPointF(scene_pos) if scene_pos is not None else None
        )
        self._drag_press_seq = getattr(self.plot, "_press_seq", None)
        self._finished_press_seq = None
        self._pending_threshold = t_start
        self._last_emit_time = time.monotonic()
        self._show_capsule(t_start)
        self.badge.update()
        return True

    def _axis_drag_distance(self, pos_a, pos_b):
        if self.orientation == "left":
            return abs(float(pos_a.y()) - float(pos_b.y()))
        return abs(float(pos_a.x()) - float(pos_b.x()))

    def move_drag(self, scene_pos):
        if not self._dragging or self._drag_state is None:
            return None
        if not self._drag_moved:
            press_pos = self._press_scene_pos
            if press_pos is None or scene_pos is None:
                self._drag_moved = True
            else:
                if self._axis_drag_distance(scene_pos, press_pos) <= 1.0:
                    return float(self._threshold_ps)
                self._drag_moved = True
        t_cand = self._compute_candidate(scene_pos)
        self._pending_threshold = t_cand
        self._threshold_ps = t_cand
        self._show_capsule(t_cand)
        now = time.monotonic()
        if now - self._last_emit_time >= 0.016:
            self._throttle_timer.stop()
            self._flush_live_threshold()
        elif not self._throttle_timer.isActive():
            self._throttle_timer.start()
        return t_cand

    def end_drag(self, scene_pos=None):
        if not self._dragging:
            return None
        self._throttle_timer.stop()
        t_start = (
            self._drag_state["t_start_lin"]
            if self._drag_state
            else self._threshold_ps
        )
        moved = bool(self._drag_moved)
        if not moved and scene_pos is not None and self._press_scene_pos is not None:
            if self._axis_drag_distance(scene_pos, self._press_scene_pos) > 1.0:
                moved = True
        if moved:
            t_final = (
                self._compute_candidate(scene_pos)
                if scene_pos is not None
                else float(
                    self._pending_threshold
                    if self._pending_threshold is not None
                    else self._threshold_ps
                )
            )
        else:
            t_final = float(t_start)
        self._dragging = False
        self._drag_moved = False
        self._panel_captured = False
        self._press_scene_pos = None
        self._drag_state = None
        self._finished_press_seq = self._drag_press_seq
        self._drag_press_seq = None
        self._pending_threshold = None
        self._threshold_ps = float(t_final)
        self.capsule.hide()
        self.badge.setOpacity(1.0)
        self.badge.update()
        self._update_tooltip()
        self.sync_position()
        if moved:
            self.threshold_changed.emit(t_final)
            self.threshold_finished.emit(t_final)
        return float(t_final)
