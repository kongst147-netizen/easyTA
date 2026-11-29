# -*- coding: utf-8 -*-
"""Unit, contract, and offscreen Qt tests for Stage 2 Topic 3 & retained_ops."""
import os
import unittest
from unittest import mock

import numpy as np

from ta_analyzer.core import averages as averages_core
from ta_analyzer.core import data as core_data
from ta_analyzer.ui_qt import icons as icons_mod
from ta_analyzer.ui_qt import menus_shortcuts, retained_ops
from ta_analyzer.ui_qt.state import CURRENT_CURVE_KEY
from ta_analyzer.ui_qt.strings import STRINGS, ui_text
from tests.test_app_decoupling import SYNTHETIC_CSV, _FakeApp

EV_NM_FACTOR = 1239.84193

_QT_AVAILABLE = False
_QT_SKIP_REASON = "PySide6.QtWidgets is unavailable"
try:
    from PySide6 import QtCore, QtGui, QtWidgets  # noqa: F401

    _QT_AVAILABLE = True
except Exception as _exc:  # pragma: no cover - depends on host Qt DLLs
    _QT_SKIP_REASON = f"PySide6 unavailable in this environment: {_exc}"


class _FakeProfilePanel:
    """Qt-free stand-in for ProfilePanel used in unit tests."""

    def __init__(self, which):
        self.which = which
        self.active = False
        self.band = None
        self.bounds = None
        self.focus_input = False
        self.info = ""
        self.valid = True
        self.tooltip = ""
        self.preview = None
        self.box_zoom = False
        self.tool_states = {}
        self.xlim = None
        self.commit_ok = True

    def current_xlim(self):
        return self.xlim

    def is_box_zoom(self):
        return self.box_zoom

    def set_box_zoom(self, armed):
        self.box_zoom = bool(armed)

    def set_tool_state(self, key, active):
        self.tool_states[key] = bool(active)

    def start_avg_band(self, lo, hi, bounds=None, focus_input=False):
        self.active = True
        self.band = (float(lo), float(hi))
        self.bounds = bounds
        self.focus_input = bool(focus_input)
        self.tool_states["avg"] = True
        return True

    def stop_avg_band(self):
        self.active = False
        self.band = None
        self.tool_states["avg"] = False

    def commit_avg_inputs(self):
        return self.commit_ok

    def avg_band_range(self):
        return self.band

    def set_avg_pill_status(self, info, valid=True, tooltip=""):
        self.info = info
        self.valid = bool(valid)
        self.tooltip = tooltip

    def set_avg_preview(self, x_data, y_data, state=None):
        self.preview = (
            np.asarray(x_data, dtype=float).copy(),
            np.asarray(y_data, dtype=float).copy(),
            state,
        )

    def clear_avg_preview(self):
        self.preview = None


class _FakeHeatPanel:
    def __init__(self):
        self.band = None

    def set_avg_band(self, axis, lo, hi):
        self.band = (axis, float(lo), float(hi))

    def clear_avg_band(self):
        self.band = None


class _FakeAvgApp(_FakeApp):
    """FakeApp extended with fake panels and retained_ops delegation."""

    def __init__(self):
        super().__init__()
        self.bl_panel = _FakeProfilePanel("bl")
        self.tr_panel = _FakeProfilePanel("tr")
        self.heat_panel = _FakeHeatPanel()
        self.tr_box_zoom = False
        self.bl_box_zoom = False
        self._avg_band_state = None
        self.clipboard_text = ""

    def _tr_t_index(self):
        return self.data.tr_t_idx if self.data.tr_t_idx is not None else self.data.t_idx

    def _current_tr_values(self):
        ds = self._tr_view_dataset()
        idx = int(self._tr_wl_index() or 0)
        return np.asarray(ds.data[idx], dtype=float) * self.view.unit_scale

    def _current_bl_values(self):
        idx = int(self.data.t_idx or 0)
        return np.asarray(self.data.dataset.data[:, idx], dtype=float)

    def _current_tr_label(self):
        ds = self._tr_view_dataset()
        idx = int(self._tr_wl_index() or 0)
        return "%.2f nm" % float(ds.wavelengths[idx])

    def _current_bl_label(self):
        return "%.3f ps" % self._current_crosshair_time()

    def _unique_retained_label(self, which, base, dataset):
        return retained_ops.unique_retained_label(self, which, base, dataset)

    def _dataset_source_tip(self, dataset):
        return retained_ops.dataset_source_tip(dataset)

    def _register_norm_factor(self, which, label, source_label):
        return None

    def _drop_norm_scale(self, which, label):
        return None

    def _sync_recorded_norm_factors(self, which):
        return None

    def _current_spectrum_key(self):
        return CURRENT_CURVE_KEY

    def _apply_tr_norm(self, y, t=None, label=None):
        return np.asarray(y, dtype=float)

    def _apply_bl_norm(self, y, label=None):
        return np.asarray(y, dtype=float)

    def _record_view_op(self, op, params, replace_existing=False, coalesce=True):
        self.pipeline.append({"op": op, "params": params})
        return self.pipeline[-1]

    def _update_window_title(self):
        return None

    def redraw_tr(self):
        self.redraw_calls += 1

    def redraw_bl(self):
        self.redraw_calls += 1

    def _sync_toolbars(self):
        self.tr_panel.set_tool_state("avg", self.is_avg_band_active("tr"))
        self.bl_panel.set_tool_state("avg", self.is_avg_band_active("bl"))

    def _make_tsv(self, headers, cols):
        return "\t".join(headers) + "\n"

    def _set_clipboard(self, text):
        self.clipboard_text = str(text)

    # Delegated retained_ops methods
    def retain_kinetics(self, _checked=False):
        return retained_ops.retain_kinetics(self, _checked=_checked)

    def retain_spectrum(self, _checked=False):
        return retained_ops.retain_spectrum(self, _checked=_checked)

    def remove_last_retained_kinetics(self):
        return retained_ops.remove_last_retained_kinetics(self)

    def _remove_retained_kinetics_at(self, index, undo_label, operation):
        return retained_ops.remove_retained_kinetics_at(self, index, undo_label, operation)

    def remove_last_retained_spectrum(self):
        return retained_ops.remove_last_retained_spectrum(self)

    def _remove_retained_spectrum_at(self, index, undo_label, operation):
        return retained_ops.remove_retained_spectrum_at(self, index, undo_label, operation)

    def clear_retained_kinetics(self, _checked=False):
        return retained_ops.clear_retained_kinetics(self, _checked=_checked)

    def clear_retained_spectra(self, _checked=False):
        return retained_ops.clear_retained_spectra(self, _checked=_checked)

    def _remove_selected_retained_curves(self, which):
        return retained_ops.remove_selected_retained_curves(self, which)

    def average_kinetics(self):
        return retained_ops.average_kinetics(self)

    def average_kinetics_range(self, lo, hi):
        return retained_ops.average_kinetics_range(self, lo, hi)

    def average_spectrum(self):
        return retained_ops.average_spectrum(self)

    def average_spectrum_range(self, lo, hi):
        return retained_ops.average_spectrum_range(self, lo, hi)

    def toggle_avg_band(self, which):
        return retained_ops.toggle_avg_band(self, which)

    def start_avg_band(self, which, focus_input=False):
        return retained_ops.start_avg_band(self, which, focus_input=focus_input)

    def cancel_avg_band(self):
        return retained_ops.cancel_avg_band(self)

    def retain_avg_band(self):
        return retained_ops.retain_avg_band(self)

    def is_avg_band_active(self, which=None):
        return retained_ops.is_avg_band_active(self, which=which)

    def _on_avg_band_changed(self, which, lo, hi):
        return retained_ops.on_avg_band_changed(self, which, lo, hi)

    def _resync_avg_band(self):
        return retained_ops.resync_avg_band(self)


class RetainedOpsAndTopic3UnitTests(unittest.TestCase):
    def test_strings_and_icons_contracts(self):
        expected_keys = (
            "range_tip_avg_bl",
            "range_tip_avg_tr",
            "avg_pill_from",
            "avg_pill_to",
            "avg_pill_retain",
            "avg_pill_retain_tip",
            "avg_pill_cancel_tip",
            "avg_pill_pts",
            "avg_pill_invalid",
            "avg_no_pos_times",
            "avg_retained_toast",
        )
        for key in expected_keys:
            self.assertIn(key, STRINGS["EN"])
            self.assertIn(key, STRINGS["ZH"])
            self.assertTrue(ui_text("EN", key))
            self.assertTrue(ui_text("ZH", key))
        self.assertTrue(hasattr(icons_mod, "_draw_avg"))

    def test_empty_dataset_guards(self):
        app = _FakeAvgApp()
        self.assertIsNone(app.average_kinetics())
        self.assertIsNone(app.average_spectrum())
        self.assertFalse(app.start_avg_band("bl"))
        self.assertFalse(app.is_avg_band_active())
        self.assertTrue(app.toasts)

    def test_retain_dedupe_remove_and_undo(self):
        app = _FakeAvgApp()
        app.load_paths([SYNTHETIC_CSV])
        app.retain_kinetics()
        app.retain_kinetics()
        self.assertEqual(len(app.retained.curves), 2)
        self.assertNotEqual(app.retained.curves[0][2], app.retained.curves[1][2])

        app.retain_spectrum()
        self.assertEqual(len(app.retained.spectra), 1)

        app.retained.tr_selected.add(app.retained.curves[0][2])
        removed = app._remove_selected_retained_curves("tr")
        self.assertEqual(removed, 1)
        self.assertEqual(len(app.retained.curves), 1)
        app.undo_workspace()
        self.assertEqual(len(app.retained.curves), 2)

    def test_avg_band_lifecycle_mutual_exclusion_and_tr_independent_dataset(self):
        app = _FakeAvgApp()
        app.load_paths([SYNTHETIC_CSV])
        ds_main = app.data.dataset

        # Create a second independent dataset with distinct amplitude & shifted times
        ds_other = core_data.Dataset(SYNTHETIC_CSV)
        ds_other.name = "other_pump.csv"
        ds_other.data = ds_other.data * 3.5
        app._ensure_node_id(ds_other)
        app.data.files.append(ds_other)
        app.data.tr_dataset = ds_other
        app.data.tr_wl_idx = 0
        app.data.tr_t_idx = 2

        # Arm box zoom on BL, then activate BL avg band -> box disarmed
        app.bl_box_zoom = True
        app.bl_panel.set_box_zoom(True)
        self.assertTrue(app.average_kinetics())
        self.assertTrue(app.is_avg_band_active("bl"))
        self.assertFalse(app.bl_box_zoom)
        self.assertFalse(app.bl_panel.is_box_zoom())
        self.assertTrue(app.bl_panel.focus_input)
        self.assertIsNotNone(app.tr_panel.preview)
        self.assertEqual(app.heat_panel.band[0], "wl")

        # Switch to eV mode -> info text includes eV range
        app.view.wl_mode = "eV"
        app._resync_avg_band()
        lo, hi = app.bl_panel.band
        self.assertIn("eV)", app.bl_panel.info)
        self.assertIn("%.3f" % (EV_NM_FACTOR / hi), app.bl_panel.info)

        # Zero-point interval disables retain & clears preview
        mid = 0.5 * (float(ds_main.wavelengths[0]) + float(ds_main.wavelengths[1]))
        app._on_avg_band_changed("bl", mid, mid)
        self.assertFalse(app.bl_panel.valid)
        self.assertIsNone(app.tr_panel.preview)
        self.assertIn("0 pts", app.bl_panel.info)

        # Mutual exclusion: starting TR cancels BL and uses tr_dataset (ds_other)
        self.assertTrue(app.average_spectrum())
        self.assertTrue(app.is_avg_band_active("tr"))
        self.assertFalse(app.is_avg_band_active("bl"))
        self.assertFalse(app.bl_panel.active)
        self.assertIsNotNone(app.bl_panel.preview)
        self.assertEqual(app.heat_panel.band[0], "t")
        self.assertIn("other_pump", app.bl_panel.info + app.tr_panel.info)

        # Verify preview matches ds_other (3.5x scaled), not ds_main
        t_lo, t_hi = app.tr_panel.band
        expected_other = averages_core.average_dataset_spectrum(ds_other, t_lo, t_hi)
        self.assertTrue(np.allclose(app.bl_panel.preview[1], expected_other["y"]))

        # Retain from TR avg band records ds_other's node_id and origin
        retained_label = app.retain_avg_band()
        self.assertIsNotNone(retained_label)
        self.assertTrue(app.is_avg_band_active("tr"))  # stays active for next interval
        self.assertEqual(
            app.retained.recipes["bl"][retained_label]["target"],
            ds_other.node_id,
        )
        self.assertEqual(
            app.retained.bl_origins[retained_label],
            ds_other.path,
        )

        # Cancel clears band, preview, and heat guides
        app.cancel_avg_band()
        self.assertFalse(app.is_avg_band_active())
        self.assertIsNone(app.bl_panel.preview)
        self.assertIsNone(app.heat_panel.band)

    def test_log_mode_no_positive_times_aborts_cleanly(self):
        app = _FakeAvgApp()
        app.load_paths([SYNTHETIC_CSV])
        app.data.dataset.times = np.array([-5.0, -2.0, -1.0, 0.0], dtype=float)
        app.data.dataset.data = app.data.dataset.data[:, :4]
        app.view.tr_scale = "log"
        self.assertFalse(app.start_avg_band("tr"))
        self.assertFalse(app.is_avg_band_active())
        self.assertIn("positive", app.toasts[-1][0].lower())


@unittest.skipUnless(_QT_AVAILABLE, _QT_SKIP_REASON)
class OffscreenTopic3QtTests(unittest.TestCase):
    def setUp(self):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        os.environ["TA_QT_NO_SPLASH"] = "1"
        from ta_analyzer.ui_qt.app import create_app

        self.qt_app, self.win = create_app(theme_mode="light", lang="EN")
        self.win.load_paths([SYNTHETIC_CSV], show_errors=False)
        self.win.show()
        self.qt_app.processEvents()

    def tearDown(self):
        try:
            self.win.new_project(confirm=False)
            self.win.close()
            self.win.deleteLater()
            self.qt_app.processEvents()
        except Exception:
            pass

    def test_avg_buttons_menu_entry_preview_no_legend_and_drag_no_pick(self):
        win = self.win
        bl_btn = win.findChild(QtWidgets.QAbstractButton, "bl_avg_btn")
        tr_btn = win.findChild(QtWidgets.QAbstractButton, "tr_avg_btn")
        self.assertIsNotNone(bl_btn)
        self.assertIsNotNone(tr_btn)
        self.assertIs(bl_btn.parentWidget().parentWidget(), win.bl_panel.range_group)
        self.assertIs(tr_btn.parentWidget().parentWidget(), win.tr_panel.range_group)

        # Menu entry activates BL avg band and focuses bl_avg_from_edit
        win._actions["action_analysis_average_kinetics"].trigger()
        self.qt_app.processEvents()
        self.assertTrue(win.is_avg_band_active("bl"))
        self.assertTrue(bl_btn.isChecked())
        self.assertTrue(win.bl_panel.avg_pill.isVisible())
        self.assertTrue(win.bl_panel._avg_region.isVisible())
        self.assertIsNotNone(win.tr_panel.avg_preview_data())
        self.assertEqual(win.heat_panel.avg_band_positions()[0], "wl")
        # Preview is NOT added to legend_widget entries
        self.assertEqual(win.tr_panel.legend_widget.row_count(), 1)

        # Crosshair update_current must not erase avg preview
        win._refresh_current_curves()
        self.assertIsNotNone(win.tr_panel.avg_preview_data())

        # Pressing/dragging inside active LinearRegionItem does NOT pick crosshair
        before_wl = win.data.wl_idx
        r_lo, r_hi = win.bl_panel._avg_region.getRegion()
        mid_scene = win.bl_panel.view_box.mapViewToScene(
            QtCore.QPointF(0.5 * (r_lo + r_hi), 0.0))
        picked_calls = []
        win.bl_panel.picked.connect(lambda v: picked_calls.append(v))
        win.bl_panel._on_pressed(mid_scene)
        win.bl_panel._on_dragged(mid_scene)
        win.bl_panel._on_released(mid_scene)
        self.assertEqual(picked_calls, [])
        self.assertEqual(win.data.wl_idx, before_wl)

        # Editing From/To (even swapped) updates band, preview, and retains accurately on Enter
        win.bl_panel._avg_from_edit.setText("560")
        win.bl_panel._avg_to_edit.setText("500")
        enter_ev = QtGui.QKeyEvent(
            QtCore.QEvent.KeyPress, QtCore.Qt.Key_Return, QtCore.Qt.NoModifier)
        handled = menus_shortcuts.handle_key_press(
            win, enter_ev, watched=win.bl_panel._avg_to_edit)
        self.assertTrue(handled)
        self.qt_app.processEvents()
        self.assertEqual(len(win.retained.curves), 1)
        self.assertIn("500.0\u2013560.0 nm avg", win.retained.curves[0][2])
        # Band stays active for retaining another interval
        self.assertTrue(win.is_avg_band_active("bl"))

        # Esc cancels active avg band FIRST without resetting zoomed plot range
        win.ranges.bl_xlim = (460.0, 620.0)
        esc_ev = QtGui.QKeyEvent(
            QtCore.QEvent.KeyPress, QtCore.Qt.Key_Escape, QtCore.Qt.NoModifier)
        self.assertTrue(menus_shortcuts.handle_key_press(
            win, esc_ev, watched=win.bl_panel._avg_from_edit))
        self.assertFalse(win.is_avg_band_active())
        self.assertEqual(win.ranges.bl_xlim, (460.0, 620.0))
        self.assertIsNone(win.tr_panel.avg_preview_data())
        self.assertIsNone(win.heat_panel.avg_band_positions())

    def test_tr_avg_band_log_mode_ev_mode_theme_lang_and_mutual_exclusion(self):
        win = self.win
        # Switch TR to log mode and activate TR avg band via Avg button
        win._on_tr_scale_changed("log")
        tr_btn = win.findChild(QtWidgets.QAbstractButton, "tr_avg_btn")
        tr_btn.click()
        self.qt_app.processEvents()

        self.assertTrue(win.is_avg_band_active("tr"))
        lo, hi = win.tr_panel.avg_band_range()
        self.assertGreater(lo, 0.0)
        self.assertGreater(hi, lo)
        r_lo, r_hi = win.tr_panel._avg_region.getRegion()
        self.assertAlmostEqual(10.0 ** r_lo, lo, places=5)
        self.assertAlmostEqual(10.0 ** r_hi, hi, places=5)
        self.assertEqual(win.heat_panel.avg_band_positions()[0], "t")

        # Edit physical ps in pill and commit via editingFinished
        win.tr_panel._avg_from_edit.setText("1.0")
        win.tr_panel._avg_to_edit.setText("20.0")
        win.tr_panel._avg_to_edit.editingFinished.emit()
        self.qt_app.processEvents()
        self.assertAlmostEqual(win.tr_panel.avg_band_range()[0], 1.0, places=5)
        self.assertAlmostEqual(win.tr_panel.avg_band_range()[1], 20.0, places=5)

        # Retain via button
        win.tr_panel._avg_retain_btn.click()
        self.qt_app.processEvents()
        self.assertEqual(len(win.retained.spectra), 1)
        self.assertIn("1.00\u201320.00 ps avg", win.retained.spectra[0][2])

        # Switch theme and language while active -> no errors, info label translated
        win.set_theme("dark", persist=False)
        win.set_language("ZH", persist=False)
        self.qt_app.processEvents()
        self.assertIn("点", win.tr_panel._avg_info_label.text())
        self.assertTrue(win.is_avg_band_active("tr"))

        # Arming box zoom cancels TR avg band
        win._toggle_box_zoom("tr")
        self.assertFalse(win.is_avg_band_active())
        self.assertTrue(win.tr_box_zoom)

        # Clicking BL Avg disarms BL box zoom if armed, and new_project cancels avg band
        win._toggle_box_zoom("bl")
        self.assertTrue(win.bl_box_zoom)
        win.toggle_avg_band("bl")
        self.assertTrue(win.is_avg_band_active("bl"))
        self.assertFalse(win.bl_box_zoom)
        win._on_wl_mode_action("eV")
        self.assertIn("eV)", win.bl_panel._avg_info_label.text())
        win.new_project(confirm=False)
        self.assertFalse(win.is_avg_band_active())
        self.assertIsNone(win.tr_panel.avg_preview_data())

    def test_retain_flushes_pending_drag_preserves_zero_pts_and_pill_fits_viewport(self):
        win = self.win
        win.resize(1040, 720)
        self.qt_app.processEvents()

        # Activate BL avg band -> pill, Retain/Cancel buttons, and status text fit without clipping
        win.start_avg_band("bl", focus_input=False)
        self.qt_app.processEvents()
        vp_rect = win.bl_panel.plot.viewport().rect()
        pill = win.bl_panel.avg_pill
        self.assertGreaterEqual(pill.geometry().left(), 0)
        self.assertLessEqual(pill.geometry().right(), vp_rect.right())
        for btn in (win.bl_panel._avg_retain_btn, win.bl_panel._avg_cancel_btn):
            btn_top_left = btn.mapTo(win.bl_panel.plot.viewport(), QtCore.QPoint(0, 0))
            btn_bot_right = btn.mapTo(
                win.bl_panel.plot.viewport(),
                QtCore.QPoint(btn.width() - 1, btn.height() - 1),
            )
            self.assertGreaterEqual(btn_top_left.x(), 0)
            self.assertLessEqual(btn_bot_right.x(), vp_rect.right())
        info_lbl = win.bl_panel._avg_info_label
        needed_nm = info_lbl.fontMetrics().horizontalAdvance(info_lbl.text())
        self.assertGreaterEqual(info_lbl.width(), needed_nm)

        # In eV mode at 1040 px, status text still fits cleanly (wrapped or full width)
        win._on_wl_mode_action("eV")
        self.qt_app.processEvents()
        self.assertLessEqual(pill.geometry().right(), vp_rect.right())
        needed_ev = info_lbl.fontMetrics().horizontalAdvance(info_lbl.text())
        self.assertTrue(
            info_lbl.width() >= needed_ev or info_lbl.wordWrap(),
            f"eV status clipped: width={info_lbl.width()} needed={needed_ev}",
        )
        win._on_wl_mode_action("nm")
        self.qt_app.processEvents()

        # Simulate a live drag move on one boundary line (starts 15 ms throttle timer)
        # and press Enter BEFORE the timer fires -> retains exact 508.21325 nm bound
        win.bl_panel._avg_region.setRegion((519.46, 540.0))
        win.bl_panel._avg_region.lines[0].setValue(508.21325)
        self.assertTrue(win.bl_panel._avg_throttle_timer.isActive())
        enter_ev = QtGui.QKeyEvent(
            QtCore.QEvent.KeyPress, QtCore.Qt.Key_Return, QtCore.Qt.NoModifier)
        self.assertTrue(menus_shortcuts.handle_key_press(win, enter_ev, watched=win))
        self.assertEqual(len(win.retained.curves), 1)
        label = win.retained.curves[0][2]
        rec_range = win.retained.recipes["tr"][label]["range"]
        self.assertAlmostEqual(rec_range[0], 508.21325, places=4)
        self.assertAlmostEqual(rec_range[1], 540.0, places=4)

        # Editing ONLY From on 505..549.999 nm must preserve exact untouched To (549.999, 4 pts)
        win.bl_panel._avg_region.setRegion((505.0, 549.999))
        self.qt_app.processEvents()
        self.assertIn("4 pts", win.bl_panel._avg_info_label.text())
        win.bl_panel._avg_from_edit.setText("506")
        win.bl_panel._avg_from_edit.editingFinished.emit()
        self.qt_app.processEvents()
        self.assertAlmostEqual(win.bl_panel.avg_band_range()[0], 506.0, places=6)
        self.assertAlmostEqual(win.bl_panel.avg_band_range()[1], 549.999, places=6)
        self.assertIn("4 pts", win.bl_panel._avg_info_label.text())

        # Commit an interval with 0 points that rounds to "730.00" -> Enter MUST NOT retain 730 nm
        win.bl_panel._avg_from_edit.setText("729.991")
        win.bl_panel._avg_to_edit.setText("729.999")
        win.bl_panel._avg_to_edit.editingFinished.emit()
        self.assertFalse(win.bl_panel._avg_retain_btn.isEnabled())
        self.assertIn("0 pts", win.bl_panel._avg_info_label.text())
        self.assertIsNone(win.retain_avg_band())
        self.assertEqual(len(win.retained.curves), 1)

        # Typing a valid bound after 0 pts re-enables Retain so ONE click retains immediately
        win.bl_panel._avg_from_edit.setText("710")
        self.assertTrue(win.bl_panel._avg_retain_btn.isEnabled())
        win.bl_panel._avg_retain_btn.click()
        self.qt_app.processEvents()
        self.assertEqual(len(win.retained.curves), 2)

    def test_dataset_switch_and_undo_redo_keep_avg_band_consistent(self):
        from ta_analyzer.core import data as core_data

        win = self.win
        # Append a second dataset with a completely different time axis [9995..10100] ps
        ds2 = core_data.Dataset.derived(
            np.linspace(9995.0, 10100.0, 12),
            np.asarray(win.data.dataset.wavelengths, dtype=float),
            np.ones((win.data.dataset.wavelengths.size, 12)) * 0.002,
            "shifted.csv",
        )
        win.data.files.append(ds2)
        win._sync_file_list()

        # Activate TR avg band on first dataset (-5..100 ps), then select ds2 via keep_tr=True
        win.start_avg_band("tr")
        self.assertTrue(win.is_avg_band_active("tr"))
        win.set_current(1, keep_tr=True)
        self.qt_app.processEvents()
        self.assertFalse(win.is_avg_band_active())
        self.assertIsNone(win.bl_panel.avg_preview_data())
        self.assertIsNone(win.heat_panel.avg_band_positions())

        # Start avg band on ds2, then delete ds2 -> undo_workspace restores ds2 & cancels stale band
        win.start_avg_band("tr")
        self.assertTrue(win.is_avg_band_active("tr"))
        win._push_undo("Delete dataset")
        win.data.files.pop(1)
        win.set_current(0)
        win.start_avg_band("bl")
        self.assertTrue(win.is_avg_band_active("bl"))
        win.undo_workspace()
        self.qt_app.processEvents()
        self.assertFalse(win.is_avg_band_active())
        self.assertIsNone(win.tr_panel.avg_preview_data())

        # Emptying workspace via undo_workspace/redo_workspace must clear is_avg_band_active()
        win.start_avg_band("bl")
        win._push_undo("Clear all files")
        win.data.files.clear()
        win.data.dataset = None
        win.data.tr_dataset = None
        win.redraw_all()
        self.assertFalse(win.is_avg_band_active())
        win.undo_workspace()
        win.start_avg_band("bl")
        win.redo_workspace()
        self.qt_app.processEvents()
        self.assertFalse(win.is_avg_band_active())

    def _settle_events(self, wait_ms=25):
        from PySide6 import QtTest

        QtTest.QTest.qWait(int(wait_ms))
        self.qt_app.processEvents()
        self.qt_app.processEvents()

    def _backing_store_viewport_image(self, win, viewport):
        """Sample live offscreen backing-store pixels for ``viewport`` without forcing a fresh render."""
        bs = win.backingStore()
        self.assertIsNotNone(bs)
        dev = bs.paintDevice()
        self.assertIsInstance(dev, QtGui.QImage)
        full_img = dev.convertToFormat(QtGui.QImage.Format.Format_ARGB32)
        dpr = float(
            dev.devicePixelRatio() or viewport.devicePixelRatioF() or 1.0
        )
        top_left = viewport.mapTo(win, QtCore.QPoint(0, 0))
        crop = QtCore.QRect(
            int(round(top_left.x() * dpr)),
            int(round(top_left.y() * dpr)),
            int(round(viewport.width() * dpr)),
            int(round(viewport.height() * dpr)),
        )
        self.assertTrue(
            full_img.rect().contains(crop),
            f"Viewport crop {crop} outside backing store {full_img.rect()}",
        )
        img = full_img.copy(crop)
        img.setDevicePixelRatio(dpr)
        return img

    @staticmethod
    def _fresh_viewport_image(viewport):
        """Force a fresh full render of ``viewport`` as the ground-truth reference."""
        return viewport.grab().toImage().convertToFormat(
            QtGui.QImage.Format.Format_ARGB32
        )

    def _assert_backing_matches_fresh(self, win, viewport, label=""):
        """Verify live offscreen backing store matches a fresh render (sampled backing store first)."""
        backing = self._backing_store_viewport_image(win, viewport)
        fresh = self._fresh_viewport_image(viewport)
        self.assertEqual(backing.size(), fresh.size(), label)
        backing.setDevicePixelRatio(fresh.devicePixelRatio())
        self.assertEqual(backing, fresh, label)
        return backing

    def test_item_scene_rects_and_viewport_update_mode_contract(self):
        import pyqtgraph as pg
        from ta_analyzer.ui_qt import plotting

        win = self.win
        full_mode = QtWidgets.QGraphicsView.ViewportUpdateMode.FullViewportUpdate
        min_mode = QtWidgets.QGraphicsView.ViewportUpdateMode.MinimalViewportUpdate

        self.assertEqual(plotting.item_scene_rects(None), [])

        # Outside averaging mode, all three plots stay on MinimalViewportUpdate
        self.assertEqual(win.bl_panel.plot.viewportUpdateMode(), min_mode)
        self.assertEqual(win.tr_panel.plot.viewportUpdateMode(), min_mode)
        self.assertEqual(win.heat_panel.plot.viewportUpdateMode(), min_mode)

        # PlotDataItem.sceneBoundingRect() is null, but item_scene_rects collects child curve/scatter rects
        cur = win.bl_panel._current_curve
        self.assertIsInstance(cur, pg.PlotDataItem)
        self.assertTrue(cur.sceneBoundingRect().isNull())
        cur_rects = plotting.item_scene_rects(cur)
        self.assertTrue(cur_rects)
        self.assertTrue(all(not r.isNull() for r in cur_rects))

        # Hidden PlotDataItem returns []
        cur.setVisible(False)
        try:
            self.assertEqual(plotting.item_scene_rects(cur), [])
        finally:
            cur.setVisible(True)

        # LinearRegionItem returns non-null rects when visible, [] when hidden;
        # FullViewportUpdate is scoped strictly to the active avg band & preview lifecycle
        self.assertEqual(plotting.item_scene_rects(win.bl_panel._avg_region), [])
        self.assertTrue(win.start_avg_band("bl", focus_input=False))
        self.qt_app.processEvents()
        reg_rects = plotting.item_scene_rects(win.bl_panel._avg_region)
        self.assertTrue(reg_rects)
        self.assertTrue(all(not r.isNull() for r in reg_rects))
        self.assertEqual(win.bl_panel.plot.viewportUpdateMode(), full_mode)
        self.assertEqual(win.tr_panel.plot.viewportUpdateMode(), full_mode)
        self.assertEqual(win.heat_panel.plot.viewportUpdateMode(), min_mode)

        # Clearing TR preview restores TR to MinimalViewportUpdate while BL band stays FullViewportUpdate
        win.tr_panel.clear_avg_preview()
        self.qt_app.processEvents()
        self.assertEqual(win.bl_panel.plot.viewportUpdateMode(), full_mode)
        self.assertEqual(win.tr_panel.plot.viewportUpdateMode(), min_mode)

        # Cancelling avg band restores both ProfilePanels to MinimalViewportUpdate
        win.cancel_avg_band()
        self.qt_app.processEvents()
        self.assertEqual(plotting.item_scene_rects(win.bl_panel._avg_region), [])
        self.assertEqual(win.bl_panel.plot.viewportUpdateMode(), min_mode)
        self.assertEqual(win.tr_panel.plot.viewportUpdateMode(), min_mode)
        self.assertEqual(win.heat_panel.plot.viewportUpdateMode(), min_mode)

    def test_avg_band_invalidation_and_last_rects_lifecycle(self):
        from ta_analyzer.ui_qt import plotting
        from ta_analyzer.ui_qt.panels import profile as profile_mod

        win = self.win
        with mock.patch.object(
            profile_mod,
            "invalidate_scene_rects",
            wraps=plotting.invalidate_scene_rects,
        ) as inv_spy:
            self.assertTrue(win.start_avg_band("bl", focus_input=False))
            self.qt_app.processEvents()
            self.assertTrue(win.bl_panel._avg_region_last_rects)
            start_calls = [
                c for c in inv_spy.call_args_list if c.args[0] is win.bl_panel.plot
            ]
            self.assertTrue(start_calls)
            self.assertTrue(any(not r.isNull() for r in start_calls[-1].args[1]))

            # Move/shrink region -> invalidates both previous and new region rects
            prev_rects = list(win.bl_panel._avg_region_last_rects)
            inv_spy.reset_mock()
            win.bl_panel._avg_region.setRegion((530.0, 560.0))
            win.bl_panel._on_avg_region_finished()
            self.qt_app.processEvents()
            move_calls = [
                c for c in inv_spy.call_args_list if c.args[0] is win.bl_panel.plot
            ]
            self.assertTrue(move_calls)
            invalidated = move_calls[-1].args[1]
            self.assertGreaterEqual(len(invalidated), len(prev_rects) + 1)
            self.assertTrue(all(r is not None and not r.isNull() for r in invalidated))

            # Commit edited bounds -> invalidates previous and new region rects
            inv_spy.reset_mock()
            win.bl_panel._avg_from_edit.setText("540")
            win.bl_panel._avg_to_edit.setText("550")
            self.assertTrue(win.bl_panel.commit_avg_inputs())
            self.qt_app.processEvents()
            commit_calls = [
                c for c in inv_spy.call_args_list if c.args[0] is win.bl_panel.plot
            ]
            self.assertTrue(commit_calls)
            self.assertTrue(any(not r.isNull() for r in commit_calls[-1].args[1]))

            # Cancel clears _avg_region_last_rects and invalidates last rects
            last_before_cancel = list(win.bl_panel._avg_region_last_rects)
            self.assertTrue(last_before_cancel)
            inv_spy.reset_mock()
            win.cancel_avg_band()
            self.qt_app.processEvents()
            self.assertEqual(win.bl_panel._avg_region_last_rects, [])
            cancel_calls = [
                c for c in inv_spy.call_args_list if c.args[0] is win.bl_panel.plot
            ]
            self.assertTrue(cancel_calls)
            self.assertTrue(any(not r.isNull() for r in cancel_calls[-1].args[1]))

    def test_many_retained_curves_avg_preview_and_update_current_no_residue(self):
        from PySide6 import QtTest
        from ta_analyzer.ui_qt import plotting
        from ta_analyzer.ui_qt.panels import profile as profile_mod

        win = self.win
        min_mode = QtWidgets.QGraphicsView.ViewportUpdateMode.MinimalViewportUpdate
        win.resize(1100, 760)
        QtTest.QTest.qWaitForWindowExposed(win)
        self.qt_app.processEvents()

        # Retain >= 10 spectra and >= 10 kinetics and fit Y All so Y range stays wide/stable
        ds = win.data.dataset
        for idx in range(10):
            win.data.wl_idx = idx % ds.wavelengths.size
            win.data.t_idx = idx % ds.times.size
            win.retain_kinetics()
            win.retain_spectrum()
        self.assertGreaterEqual(len(win.retained.curves), 10)
        self.assertGreaterEqual(len(win.retained.spectra), 10)

        win.findChild(QtWidgets.QAbstractButton, "tr_auto_btn").click()
        win.findChild(QtWidgets.QAbstractButton, "bl_auto_btn").click()
        self._settle_events(40)

        bl_vp = win.bl_panel.plot.viewport()
        tr_vp = win.tr_panel.plot.viewport()
        bl_clean = self._assert_backing_matches_fresh(win, bl_vp, "bl baseline")
        tr_clean = self._assert_backing_matches_fresh(win, tr_vp, "tr baseline")

        def _bl_vp_point(wl_val, y_frac=0.65):
            vb_rect = win.bl_panel.view_box.sceneBoundingRect()
            y_scene = vb_rect.top() + y_frac * vb_rect.height()
            x_scene = win.bl_panel.view_box.mapViewToScene(
                QtCore.QPointF(float(wl_val), 0.0)
            ).x()
            return win.bl_panel.plot.mapFromScene(QtCore.QPointF(x_scene, y_scene))

        def _sample_strip_pixels(img, wl_lo, wl_hi, y_frac=0.65):
            dpr = float(img.devicePixelRatio() or bl_vp.devicePixelRatioF() or 1.0)
            pt_lo = _bl_vp_point(wl_lo, y_frac=y_frac)
            pt_hi = _bl_vp_point(wl_hi, y_frac=y_frac)
            vx0 = max(0, int(round(min(pt_lo.x(), pt_hi.x()) * dpr)))
            vx1 = min(img.width() - 1, int(round(max(pt_lo.x(), pt_hi.x()) * dpr)))
            vy = max(0, min(img.height() - 1, int(round(pt_lo.y() * dpr))))
            self.assertGreater(vx1, vx0 + int(round(5 * dpr)))
            step = max(1, int(round(2 * dpr)))
            return [img.pixelColor(vx, vy) for vx in range(vx0, vx1 + 1, step)]

        with mock.patch.object(
            profile_mod,
            "invalidate_scene_rects",
            wraps=plotting.invalidate_scene_rects,
        ) as inv_spy:
            # Start in-range BL avg band [510..680] nm -> updates TR preview and invalidates both plots
            self.assertTrue(win.start_avg_band("bl", focus_input=False))
            win.bl_panel._avg_from_edit.setText("510")
            win.bl_panel._avg_to_edit.setText("680")
            self.assertTrue(win.bl_panel.commit_avg_inputs())
            self._settle_events(30)
            self.assertIsNotNone(win.tr_panel.avg_preview_data())

            bl_wide = self._assert_backing_matches_fresh(win, bl_vp, "bl wide band")
            tr_with_preview = self._assert_backing_matches_fresh(
                win, tr_vp, "tr wide preview"
            )
            self.assertNotEqual(tr_with_preview, tr_clean)
            # Confirm the [520..550] nm strip is actually covered by the initial blue band
            clean_strip = _sample_strip_pixels(bl_clean, 520.0, 550.0)
            wide_strip = _sample_strip_pixels(bl_wide, 520.0, 550.0)
            self.assertNotEqual(wide_strip, clean_strip)

            bl_rects = [
                r
                for c in inv_spy.call_args_list
                if c.args[0] is win.bl_panel.plot
                for r in (c.args[1] or [])
                if r is not None and not r.isNull()
            ]
            tr_rects = [
                r
                for c in inv_spy.call_args_list
                if c.args[0] is win.tr_panel.plot
                for r in (c.args[1] or [])
                if r is not None and not r.isNull()
            ]
            self.assertTrue(bl_rects)
            self.assertTrue(tr_rects)

            # Drive a real QTest drag via QWindow overload on the in-range left edge (510 -> 570 -> 610 nm)
            inv_spy.reset_mock()
            win_handle = win.windowHandle()
            self.assertIsNotNone(win_handle)
            wl_before_drag = win.data.wl_idx
            win_start = bl_vp.mapTo(win, _bl_vp_point(510.0, y_frac=0.65))
            win_step1 = bl_vp.mapTo(win, _bl_vp_point(570.0, y_frac=0.65))
            win_step2 = bl_vp.mapTo(win, _bl_vp_point(610.0, y_frac=0.65))

            QtTest.QTest.mouseMove(win_handle, pos=win_start)
            QtTest.QTest.mousePress(win_handle, QtCore.Qt.LeftButton, pos=win_start)
            self.qt_app.processEvents()

            QtTest.QTest.mouseMove(win_handle, pos=win_step1)
            self._settle_events(35)
            r_lo_1, _r_hi_1 = win.bl_panel._avg_region.getRegion()
            self.assertGreater(r_lo_1, 555.0)
            self.assertEqual(win.data.wl_idx, wl_before_drag)
            bl_drag_1 = self._assert_backing_matches_fresh(
                win, bl_vp, "bl drag frame 1"
            )
            self._assert_backing_matches_fresh(win, tr_vp, "tr drag frame 1")
            self.assertEqual(
                _sample_strip_pixels(bl_drag_1, 520.0, 550.0), clean_strip
            )

            QtTest.QTest.mouseMove(win_handle, pos=win_step2)
            self._settle_events(35)
            r_lo_2, _r_hi_2 = win.bl_panel._avg_region.getRegion()
            self.assertGreater(r_lo_2, r_lo_1 + 20.0)
            self.assertEqual(win.data.wl_idx, wl_before_drag)
            bl_drag_2 = self._assert_backing_matches_fresh(
                win, bl_vp, "bl drag frame 2"
            )
            self._assert_backing_matches_fresh(win, tr_vp, "tr drag frame 2")
            self.assertEqual(
                _sample_strip_pixels(bl_drag_2, 520.0, 585.0),
                _sample_strip_pixels(bl_clean, 520.0, 585.0),
            )

            QtTest.QTest.mouseRelease(win_handle, QtCore.Qt.LeftButton, pos=win_step2)
            self._settle_events(25)
            self.assertEqual(win.data.wl_idx, wl_before_drag)
            self._assert_backing_matches_fresh(win, bl_vp, "bl drag release")
            self._assert_backing_matches_fresh(win, tr_vp, "tr drag release")

            # Clear TR preview -> returns to MinimalViewportUpdate and leaves zero backing-store residue
            inv_spy.reset_mock()
            win.tr_panel.clear_avg_preview()
            self._settle_events(25)
            clear_tr_rects = [
                r
                for c in inv_spy.call_args_list
                if c.args[0] is win.tr_panel.plot
                for r in (c.args[1] or [])
                if r is not None and not r.isNull()
            ]
            self.assertTrue(clear_tr_rects)
            self.assertEqual(win.tr_panel.plot.viewportUpdateMode(), min_mode)
            tr_cleared = self._assert_backing_matches_fresh(
                win, tr_vp, "tr after clear_avg_preview"
            )
            self.assertEqual(tr_cleared, tr_clean)

        # Cancel BL avg band -> both panels return to MinimalViewportUpdate with zero backing-store residue
        win.cancel_avg_band()
        self._settle_events(25)
        self.assertEqual(win.bl_panel.plot.viewportUpdateMode(), min_mode)
        self.assertEqual(win.tr_panel.plot.viewportUpdateMode(), min_mode)
        bl_cancelled = self._assert_backing_matches_fresh(
            win, bl_vp, "bl after cancel_avg_band"
        )
        self.assertEqual(bl_cancelled, bl_clean)

        # Ordinary update_current() under MinimalViewportUpdate with many retained curves ->
        # invalidates non-null rects and leaves zero backing-store ghosting across multiple wavelengths
        with mock.patch.object(
            profile_mod,
            "invalidate_scene_rects",
            wraps=plotting.invalidate_scene_rects,
        ) as inv_spy:
            for step in (3, 7, 11, 2):
                inv_spy.reset_mock()
                other_wl_idx = (win.data.wl_idx + step) % ds.wavelengths.size
                win.tr_panel.update_current(
                    ds.times,
                    ds.data[other_wl_idx] * win.view.unit_scale,
                    "%.2f nm" % float(ds.wavelengths[other_wl_idx]),
                )
                self._settle_events(20)
                cur_tr_rects = [
                    r
                    for c in inv_spy.call_args_list
                    if c.args[0] is win.tr_panel.plot
                    for r in (c.args[1] or [])
                    if r is not None and not r.isNull()
                ]
                self.assertTrue(cur_tr_rects)
                self._assert_backing_matches_fresh(
                    win, tr_vp, f"tr update_current step={step}"
                )


if __name__ == "__main__":
    unittest.main()
