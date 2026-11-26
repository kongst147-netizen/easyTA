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


if __name__ == "__main__":
    unittest.main()
