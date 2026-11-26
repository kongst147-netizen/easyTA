# -*- coding: utf-8 -*-
"""Unit, Matplotlib FuncScale, and offscreen Qt tests for Stage 2 Topic 6B (Lin-Log)."""
import math
import os
import sys
import tempfile
import types
import unittest
import warnings
from unittest import mock

import numpy as np

from ta_analyzer.core import data as core_data
from ta_analyzer.ui_qt import plotting, project_io, retained_ops
from ta_analyzer.ui_qt.state import ViewState
from ta_analyzer.ui_qt.strings import STRINGS, ui_text
from tests.test_app_decoupling import SYNTHETIC_CSV, _FakeApp

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_MPL_AVAILABLE = False
_MPL_SKIP_REASON = "Matplotlib export unavailable"
export_figs = None
try:
    from ta_analyzer.ui_qt import export_figs as _export_figs

    export_figs = _export_figs
    _MPL_AVAILABLE = True
except Exception as _exc:  # pragma: no cover - depends on host matplotlib DLLs
    _MPL_SKIP_REASON = f"Matplotlib unavailable in this environment: {_exc}"

_QT_AVAILABLE = False
_QT_SKIP_REASON = "PySide6.QtWidgets is unavailable"
try:
    from PySide6 import QtCore, QtTest, QtWidgets  # noqa: F401

    _QT_AVAILABLE = True
except Exception as _exc:  # pragma: no cover - depends on host Qt DLLs
    _QT_SKIP_REASON = f"PySide6 unavailable in this environment: {_exc}"


class LinLogMathAndUnitTests(unittest.TestCase):
    """Pure numerical and contract tests for Topic 6B (Qt/MPL-free)."""

    def test_scale_helpers_and_threshold_sanitization(self):
        self.assertTrue(plotting.is_linlog_scale("linlog"))
        self.assertTrue(plotting.is_linlog_scale("Lin-Log"))
        self.assertFalse(plotting.is_linlog_scale("linear"))
        self.assertFalse(plotting.is_linlog_scale("log"))
        self.assertFalse(plotting.is_linlog_scale(True))
        self.assertFalse(plotting.is_linlog_scale(None))

        self.assertEqual(plotting.normalize_time_scale("linlog"), "linlog")
        self.assertEqual(plotting.normalize_time_scale("Lin-Log"), "linlog")
        self.assertEqual(plotting.normalize_time_scale("LOG"), "log")
        self.assertEqual(plotting.normalize_time_scale(True), "log")
        self.assertEqual(plotting.normalize_time_scale(False, default="log"), "linear")
        self.assertEqual(plotting.normalize_time_scale("unknown", default="log"), "log")

        self.assertEqual(plotting.sanitize_linlog_threshold(2.5), 2.5)
        self.assertEqual(plotting.sanitize_linlog_threshold(-1.0, default=0.5), 0.5)
        self.assertEqual(plotting.sanitize_linlog_threshold(0.0, default=0.5), 0.5)
        self.assertEqual(plotting.sanitize_linlog_threshold(float("nan"), default=0.5), 0.5)
        self.assertEqual(plotting.sanitize_linlog_threshold(float("inf"), default=0.5), 0.5)
        self.assertEqual(plotting.sanitize_linlog_threshold(True, default=0.5), 0.5)

    def test_c1_continuity_value_and_first_derivative(self):
        h = 1e-6
        for t_lin in (0.2, 0.5, 1.0, 2.5, 10.0):
            with self.subTest(t_lin=t_lin):
                u_at = float(plotting.linlog_forward([t_lin], t_lin)[0])
                self.assertAlmostEqual(u_at, 1.0, places=14)

                u_left = float(plotting.linlog_forward([t_lin - h], t_lin)[0])
                u_right = float(plotting.linlog_forward([t_lin + h], t_lin)[0])
                deriv_left = (u_at - u_left) / h
                deriv_right = (u_right - u_at) / h
                expected_slope = 1.0 / t_lin
                self.assertAlmostEqual(deriv_left, expected_slope, delta=1e-5 * expected_slope)
                self.assertAlmostEqual(deriv_right, expected_slope, delta=1e-5 * expected_slope)
                self.assertAlmostEqual(deriv_left, deriv_right, delta=1e-5 * expected_slope)

    def test_roundtrip_monotonicity_and_overflow_safety(self):
        t_samples = np.array(
            [-100.0, -5.0, -0.5, -1e-4, 0.0, 1e-4, 0.2, 0.5, 1.0, 2.5, 10.0, 100.0, 1e4, 1e6],
            dtype=float,
        )
        for t_lin in (0.2, 0.5, 1.0, 3.0):
            with self.subTest(t_lin=t_lin):
                u = plotting.linlog_forward(t_samples, t_lin)
                self.assertEqual(u.dtype, np.dtype(float))
                self.assertTrue(np.all(np.isfinite(u)))
                self.assertTrue(np.all(np.diff(u) > 0.0))
                t_back = plotting.linlog_inverse(u, t_lin)
                self.assertTrue(np.allclose(t_back, t_samples, rtol=1e-12, atol=1e-12))

        # Safety against NaN, +/-inf, and extreme u overflow in exp without warnings
        special = np.array([np.nan, -np.inf, np.inf, -1e6, 1000.0, 1e6], dtype=float)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            fwd = plotting.linlog_forward(special, 1.0)
            inv = plotting.linlog_inverse(special, 1.0)
        self.assertEqual(caught, [])
        self.assertTrue(np.isnan(fwd[0]) and np.isnan(inv[0]))
        self.assertEqual(fwd[1], -np.inf)
        self.assertEqual(fwd[2], np.inf)
        self.assertEqual(inv[1], -np.inf)
        self.assertEqual(inv[2], np.inf)
        self.assertEqual(inv[4], np.inf)
        self.assertEqual(inv[5], np.inf)

    def test_default_threshold_and_drag_bounds(self):
        wide = np.array([-2.0, -0.5, 0.0, 0.2, 1.0, 100.0, 1000.0])
        self.assertEqual(plotting.default_linlog_threshold(wide), 1.0)
        lo_w, hi_w = plotting.linlog_threshold_bounds(wide)
        self.assertGreater(lo_w, 0.0)
        self.assertAlmostEqual(hi_w, 900.0)
        self.assertLess(lo_w, plotting.default_linlog_threshold(wide))
        self.assertLess(plotting.default_linlog_threshold(wide), hi_w)

        narrow = np.array([-0.5, 0.0, 0.05, 0.2, 1.0, 5.0])
        t_narrow = plotting.default_linlog_threshold(narrow)
        self.assertEqual(t_narrow, 0.5)
        lo_n, hi_n = plotting.linlog_threshold_bounds(narrow)
        self.assertGreater(lo_n, 0.0)
        self.assertAlmostEqual(hi_n, 4.5)
        self.assertLess(lo_n, t_narrow)
        self.assertLess(t_narrow, hi_n)

        # Edge cases: minimal positive range and shifted positive range
        for arr in (np.array([0.0, 5.0]), np.array([50.0, 1000.0]), np.array([-0.1, 0.8])):
            t_def = plotting.default_linlog_threshold(arr)
            b_lo, b_hi = plotting.linlog_threshold_bounds(arr)
            t_max = float(np.max(arr))
            self.assertGreater(t_def, 0.0)
            self.assertLess(t_def, t_max)
            self.assertGreater(b_lo, 0.0)
            self.assertLess(b_lo, b_hi)
            self.assertAlmostEqual(b_hi, 0.9 * t_max)

    def test_linlog_tick_pairs_structure_and_subdecade(self):
        # Wide [-2, 1000] with t_lin = 1.0
        u_lo = float(plotting.linlog_forward([-2.0], 1.0)[0])
        u_hi = float(plotting.linlog_forward([1000.0], 1.0)[0])
        ticks = plotting.linlog_tick_pairs(u_lo, u_hi, threshold_ps=1.0)
        self.assertIsNotNone(ticks)
        majors, minors = ticks
        labels = [lbl for _pos, lbl in majors]
        self.assertIn("0", labels)
        self.assertIn("1", labels)
        self.assertIn("10", labels)
        self.assertIn("100", labels)
        self.assertIn("1000", labels)
        self.assertTrue(any(lbl.startswith("-") for lbl in labels))
        # Breakpoint label is strictly at u=1.0
        bp = [pos for pos, lbl in majors if lbl == "1"]
        self.assertEqual(len(bp), 1)
        self.assertAlmostEqual(bp[0], 1.0, places=9)
        # Minor ticks include 2..9 * 10^k > t_lin
        minor_t = plotting.linlog_inverse([pos for pos, _ in minors], 1.0)
        self.assertTrue(np.any(np.isclose(minor_t, 2.0)))
        self.assertTrue(np.any(np.isclose(minor_t, 50.0)))

        # Sub-decade log window [1.0, 5.0] with t_lin = 1.0 triggers 2/5 fallback
        u_sub_lo, u_sub_hi = plotting.linlog_forward([-0.5, 5.0], 1.0)
        sub_majors, _ = plotting.linlog_tick_pairs(u_sub_lo, u_sub_hi, threshold_ps=1.0)
        sub_labels = [lbl for _pos, lbl in sub_majors]
        self.assertIn("0", sub_labels)
        self.assertIn("1", sub_labels)
        self.assertIn("2", sub_labels)
        self.assertIn("5", sub_labels)

        # Crowding avoidance: t_lin=0.9 puts 10^0=1.0 very close to u=1.0 over wide span
        u_cr_lo, u_cr_hi = plotting.linlog_forward([-5.0, 1000.0], 0.9)
        cr_majors, _ = plotting.linlog_tick_pairs(u_cr_lo, u_cr_hi, threshold_ps=0.9)
        cr_labels = [lbl for _pos, lbl in cr_majors]
        self.assertIn("0.9", cr_labels)
        self.assertNotIn("1", cr_labels)

    def test_transform_helpers_and_zoom_interval(self):
        edges_1d = np.array([-2.0, 0.0, 1.0, 10.0])
        y1 = plotting.transform_heat_y(edges_1d, "linlog", linlog_threshold_ps=2.0)
        self.assertTrue(np.allclose(y1, plotting.linlog_forward(edges_1d, 2.0)))

        edges_2d = np.array([[-1.0, 0.0], [1.0, 2.0], [10.0, 20.0]])
        y2 = plotting.transform_heat_y(edges_2d, "linlog", linlog_threshold_ps=1.0)
        self.assertEqual(y2.shape, edges_2d.shape)
        self.assertTrue(np.all(np.isfinite(y2)))

        u_vals = plotting.data_to_plot_y([-2.0, 0.0, 1.0, 100.0], "linlog", linlog_threshold_ps=2.0)
        t_vals = plotting.plot_to_data_y(u_vals, "linlog", linlog_threshold_ps=2.0)
        self.assertTrue(np.allclose(t_vals, [-2.0, 0.0, 1.0, 100.0], rtol=1e-12, atol=1e-12))

        # zoom_interval in u-space stays finite and preserves anchor fraction
        lo_u, hi_u = float(u_vals[0]), float(u_vals[-1])
        anchor_u = 1.0
        z_lo, z_hi = plotting.zoom_interval(lo_u, hi_u, anchor_u, steps=2.0, bounds=(lo_u, hi_u))
        self.assertLess(z_hi - z_lo, hi_u - lo_u)
        self.assertAlmostEqual((anchor_u - z_lo) / (z_hi - z_lo), (anchor_u - lo_u) / (hi_u - lo_u), places=9)

    def test_strings_en_zh_parity_and_preserved_scale_keys(self):
        en = STRINGS["EN"]
        zh = STRINGS["ZH"]
        self.assertEqual(set(en.keys()), set(zh.keys()))
        required = (
            "scale_lin",
            "scale_log",
            "scale_linlog",
            "act_analysis_heatmap_time_axis_scale_linlog",
            "heat_scale_tooltip",
            "profile_scale_tip",
            "linlog_marker_tip",
            "linlog_drag_label",
            "linlog_dlg_title",
            "linlog_dlg_threshold",
            "linlog_dlg_tmin",
            "linlog_dlg_tmax",
            "linlog_dlg_hint",
            "linlog_dlg_err_threshold",
            "linlog_dlg_err_range",
        )
        for key in required:
            self.assertIn(key, en)
            self.assertIn(key, zh)
            self.assertTrue(ui_text("EN", key).strip())
            self.assertTrue(ui_text("ZH", key).strip())
        self.assertEqual(en["scale_lin"], "Lin")
        self.assertEqual(en["scale_log"], "Log")

    def test_tas_save_restore_and_legacy_fallback(self):
        vs = ViewState()
        self.assertEqual(vs.linlog_threshold_ps, 1.0)

        app = _FakeApp()
        app.load_paths([SYNTHETIC_CSV])
        app.view.tr_scale = "linlog"
        app.view.heatmap_time_scale = "linlog"
        app.view.linlog_threshold_ps = 2.5
        app.ranges.tr_xlim = (-3.0, 80.0)

        with tempfile.TemporaryDirectory() as tmpdir:
            tas_path = os.path.join(tmpdir, "linlog.tas")
            self.assertEqual(app.save_project(tas_path), tas_path)

            # Dirty fingerprint responds to linlog_threshold_ps changes
            self.assertFalse(project_io.is_workspace_dirty(app))
            app.view.linlog_threshold_ps = 3.0
            self.assertTrue(project_io.is_workspace_dirty(app))

            app2 = _FakeApp()
            reopened = app2.open_project(tas_path, show_notes=False)
            self.assertIsNone(reopened["replay_error"])
            self.assertEqual(app2.view.tr_scale, "linlog")
            self.assertEqual(app2.view.heatmap_time_scale, "linlog")
            self.assertAlmostEqual(app2.view.linlog_threshold_ps, 2.5)
            self.assertEqual(app2.ranges.tr_xlim, (-3.0, 80.0))

            # Legacy .tas without linlog_threshold_ps falls back to 1.0
            app2._set_project_settings({"tr_scale": "linlog", "heatmap_time_scale": "linlog"})
            self.assertEqual(app2.view.linlog_threshold_ps, 1.0)

            app2.new_project(confirm=False)
            self.assertEqual(app2.view.linlog_threshold_ps, 1.0)

    def test_extreme_scale_overflow_and_tiny_threshold(self):
        u_huge = plotting.linlog_forward([1e210], 1e-100)
        self.assertTrue(np.isfinite(u_huge[0]))

        u_max = plotting.linlog_forward([sys.float_info.max], 1e-100)
        self.assertTrue(np.isfinite(u_max[0]))
        t_back = plotting.linlog_inverse(u_max, 1e-100)
        self.assertTrue(np.isfinite(t_back[0]))
        self.assertTrue(math.isclose(float(t_back[0]), sys.float_info.max, rel_tol=1e-11))

        ticks_subnormal = plotting.linlog_tick_pairs(0.0, 2.0, 5e-324)
        self.assertIsNotNone(ticks_subnormal)
        self.assertTrue(any(lbl == "0" for _pos, lbl in ticks_subnormal[0]))

        ticks_huge_tlin = plotting.linlog_tick_pairs(-2.0, 1.0, 1e308)
        self.assertIsNotNone(ticks_huge_tlin)
        self.assertTrue(any(lbl == "0" for _pos, lbl in ticks_huge_tlin[0]))

        ticks = plotting.linlog_tick_pairs(-1.0, 800.0, 1.0)
        self.assertIsNotNone(ticks)
        self.assertGreater(len(ticks[0]), 0)

        t_def = plotting.default_linlog_threshold([0.0, 1e-12])
        self.assertGreater(t_def, 0.0)
        self.assertLess(t_def, 1e-12)
        b_lo, b_hi = plotting.linlog_threshold_bounds([0.0, 1e-13, 1e-12])
        self.assertGreater(b_lo, 0.0)
        self.assertLess(b_lo, b_hi)

    def test_tick_zero_preserved_and_tiny_breakpoint_nonzero(self):
        u_lo, u_hi = plotting.linlog_forward([-100.0, 1000.0], 1.0)
        majors, _minors = plotting.linlog_tick_pairs(u_lo, u_hi, threshold_ps=1.0)
        labels = [lbl for _pos, lbl in majors]
        self.assertIn("0", labels)

        self.assertEqual(plotting._format_linlog_tick(1e-15, ref=None), "1e-15")
        u_t_lo, u_t_hi = plotting.linlog_forward([-5e-16, 1e-12], 1e-15)
        t_majors, _ = plotting.linlog_tick_pairs(u_t_lo, u_t_hi, threshold_ps=1e-15)
        t_labels = [lbl for _pos, lbl in t_majors]
        self.assertIn("1e-15", t_labels)
        self.assertIn("0", t_labels)


@unittest.skipUnless(_MPL_AVAILABLE, _MPL_SKIP_REASON)
class LinLogMatplotlibExportTests(unittest.TestCase):
    """Offscreen Matplotlib FuncScale consistency tests for export_figs."""

    def test_render_heat_and_tr_linlog_funcscale_and_png(self):
        ds = core_data.Dataset(SYNTHETIC_CSV)
        state = export_figs.ExportState(
            dataset=ds,
            wl_idx=2,
            t_idx=3,
            tr_scale="linlog",
            heatmap_time_scale="linlog",
            linlog_threshold_ps=2.0,
            retained=[(ds.times, ds.data[4], "540.0 nm")],
            tr_fit_overlays=((ds.times, ds.data[2] * 1000.0, "Fit"),),
            lang="EN",
        )
        fig_heat = export_figs.render_heat(state)
        ax_heat = fig_heat.axes[0]
        self.assertEqual(ax_heat.get_yscale(), "function")
        y_lo, y_hi = ax_heat.get_ylim()
        self.assertLess(y_lo, 0.0)
        self.assertGreater(y_hi, 50.0)
        png_heat = export_figs.figure_png_bytes(fig_heat)
        self.assertTrue(png_heat.startswith(b"\x89PNG"))

        fig_tr = export_figs.render_tr(state)
        ax_tr = fig_tr.axes[0]
        self.assertEqual(ax_tr.get_xscale(), "function")
        x_lo, x_hi = ax_tr.get_xlim()
        self.assertLess(x_lo, 0.0)
        self.assertGreater(x_hi, 50.0)
        png_tr = export_figs.figure_png_bytes(fig_tr)
        self.assertTrue(png_tr.startswith(b"\x89PNG"))

        # Mixed chirp modes: common heatmap + individual kinetics still honors tr_xlim in Lin-Log
        mixed_state = export_figs.ExportState(
            dataset=ds,
            wl_idx=2,
            t_idx=3,
            tr_scale="linlog",
            heatmap_time_scale="linlog",
            heatmap_mode="common",
            chirp_kinetics_mode="individual",
            tr_xlim=(-1.0, 20.0),
            linlog_threshold_ps=1.0,
            lang="EN",
        )
        fig_mixed = export_figs.render_heat(mixed_state)
        my_lo, my_hi = fig_mixed.axes[0].get_ylim()
        self.assertAlmostEqual(my_lo, -1.0, places=6)
        self.assertAlmostEqual(my_hi, 20.0, places=6)


@unittest.skipUnless(_QT_AVAILABLE, _QT_SKIP_REASON)
class LinLogQtIntegrationTests(unittest.TestCase):
    """Offscreen Qt dual-panel sync, anti-jitter drag, dialog, zoom, and avg tests."""

    def setUp(self):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        os.environ["TA_QT_NO_SPLASH"] = "1"
        from ta_analyzer.ui_qt.app import create_app

        self.qapp, self.win = create_app(
            theme_mode="light", lang="EN", load_paths=[SYNTHETIC_CSV]
        )
        self.win.resize(1280, 860)
        self.win.show()
        self.qapp.processEvents()
        self.tmpdir = tempfile.TemporaryDirectory()

    def tearDown(self):
        try:
            self.win.new_project(confirm=False)
            self.win.close()
            self.win.deleteLater()
            self.qapp.processEvents()
        finally:
            self.tmpdir.cleanup()

    def test_dual_panel_sync_from_tr_heat_and_menu(self):
        win = self.win
        self.assertFalse(win.tr_panel.linlog_marker_visible())
        self.assertFalse(win.heat_panel.linlog_marker_visible())

        # Switch from kinetics combo -> both sync to linlog
        idx_ll = win.tr_panel.scale_combo.findData("linlog")
        self.assertGreaterEqual(idx_ll, 0)
        win.tr_panel.scale_combo.setCurrentIndex(idx_ll)
        self.qapp.processEvents()
        self.assertEqual(win.view.tr_scale, "linlog")
        self.assertEqual(win.view.heatmap_time_scale, "linlog")
        self.assertTrue(win.tr_panel.linlog_marker_visible())
        self.assertTrue(win.heat_panel.linlog_marker_visible())
        self.assertTrue(win._actions["action_analysis_heatmap_time_axis_scale_linlog"].isChecked())

        # Switch away and back via heatmap menu action
        win._on_heatmap_scale_action("linear")
        self.assertFalse(win.heat_panel.linlog_marker_visible())
        win._on_tr_scale_changed("linear")
        self.assertFalse(win.tr_panel.linlog_marker_visible())

        win._actions["action_analysis_heatmap_time_axis_scale_linlog"].trigger()
        self.qapp.processEvents()
        self.assertEqual(win.view.tr_scale, "linlog")
        self.assertEqual(win.view.heatmap_time_scale, "linlog")
        self.assertTrue(win.tr_panel.linlog_marker_visible())
        self.assertTrue(win.heat_panel.linlog_marker_visible())

    def test_anti_jitter_drag_preserves_zoom_and_never_picks(self):
        win = self.win
        win._on_tr_scale_changed("linlog")
        self.qapp.processEvents()

        # Zoom heatmap first and verify physical limits are preserved during TR marker drag
        u_zoom = plotting.linlog_forward([-2.0, 40.0], win.view.linlog_threshold_ps)
        x_cur = tuple(float(v) for v in win.heat_panel.view_box.viewRange()[0])
        win.heat_panel._zoom_to((x_cur, (float(u_zoom[0]), float(u_zoom[1]))))
        self.qapp.processEvents()
        zoom_ps_before = win.heat_panel.visible_time_limits()

        picked_tr = []
        picked_heat = []
        win.tr_panel.picked.connect(lambda v: picked_tr.append(v))
        win.heat_panel.picked.connect(lambda w, t: picked_heat.append((w, t)))

        # Drag on TR marker
        start_pos = win.tr_panel.linlog_marker_scene_pos()
        self.assertIsNotNone(start_pos)
        # Target scene pos corresponding to u=2.0 (t = 1 * exp(1) ~ 2.718 ps)
        target_pt = win.tr_panel.view_box.mapViewToScene(QtCore.QPointF(2.0, 0.0))
        target_pos = QtCore.QPointF(target_pt.x(), start_pos.y())

        win.tr_panel.begin_linlog_drag(start_pos)
        t1 = win.tr_panel.move_linlog_drag(target_pos)
        self.qapp.processEvents()
        capsule = win.tr_panel.linlog_drag_capsule_text()
        self.assertIn("Lin | Log:", capsule)
        # Moving again to the exact same pixel must yield identical t_lin (zero oscillation!)
        t2 = win.tr_panel.move_linlog_drag(target_pos)
        self.assertAlmostEqual(t1, t2, places=9)
        t_final = win.tr_panel.end_linlog_drag(target_pos)
        self.qapp.processEvents()

        self.assertEqual(win.tr_panel.linlog_drag_capsule_text(), "")
        self.assertAlmostEqual(win.view.linlog_threshold_ps, t_final, places=6)
        self.assertGreater(t_final, 1.5)
        self.assertEqual(picked_tr, [])
        self.assertEqual(picked_heat, [])

        zoom_ps_after = win.heat_panel.visible_time_limits()
        self.assertAlmostEqual(zoom_ps_after[0], zoom_ps_before[0], places=3)
        self.assertAlmostEqual(zoom_ps_after[1], zoom_ps_before[1], places=3)

        # Real press/drag on HeatPanel marker must not pick crosshair
        h_pos = win.heat_panel.linlog_marker_scene_pos()
        self.assertIsNotNone(h_pos)
        vp_h = win.heat_panel.plot.mapFromScene(h_pos)
        QtTest.QTest.mousePress(win.heat_panel.plot.viewport(), QtCore.Qt.LeftButton, pos=vp_h)
        QtTest.QTest.mouseRelease(win.heat_panel.plot.viewport(), QtCore.Qt.LeftButton, pos=vp_h)
        self.qapp.processEvents()
        self.assertEqual(picked_heat, [])

    def test_double_click_marker_opens_dialog_with_priority(self):
        win = self.win
        win._on_tr_scale_changed("linlog")
        self.qapp.processEvents()

        from ta_analyzer.ui_qt.dialogs.linlog_range import LinLogRangeDialog

        opened = []

        def fake_exec(dlg):
            opened.append(dlg)
            dlg.threshold_edit.setText("3.5")
            dlg.tmin_edit.setText("-4.0")
            dlg.tmax_edit.setText("80.0")
            dlg._accept()
            return QtWidgets.QDialog.Accepted

        marker_pos = win.tr_panel.linlog_marker_scene_pos()
        self.assertIsNotNone(marker_pos)
        axis_reqs = []
        win.tr_panel.axis_range_requested.connect(lambda a: axis_reqs.append(a))

        with mock.patch.object(LinLogRangeDialog, "exec", fake_exec):
            # Synthetic plot.double_clicked hit-test
            win.tr_panel.plot.double_clicked.emit(marker_pos)
            self.qapp.processEvents()
            self.assertEqual(len(opened), 1)
            self.assertEqual(axis_reqs, [])
            self.assertAlmostEqual(win.view.linlog_threshold_ps, 3.5)
            self.assertEqual(win.ranges.tr_xlim, (-4.0, 80.0))

            # Real Qt double-click on heat marker
            h_marker_pos = win.heat_panel.linlog_marker_scene_pos()
            self.assertIsNotNone(h_marker_pos)
            h_vp = win.heat_panel.plot.mapFromScene(h_marker_pos)
            QtTest.QTest.mouseDClick(win.heat_panel.plot.viewport(), QtCore.Qt.LeftButton, pos=h_vp)
            self.qapp.processEvents()
            self.assertEqual(len(opened), 2)

    def test_wheel_zoom_box_zoom_avg_band_and_tas_roundtrip(self):
        win = self.win
        win._on_tr_scale_changed("linlog")
        self.qapp.processEvents()

        # Wheel zoom in u-space keeps negative times legal
        vb_center = win.tr_panel.view_box.sceneBoundingRect().center()
        win.tr_panel._on_wheel_zoom(vb_center, 2.0, QtCore.Qt.ShiftModifier)
        self.qapp.processEvents()
        self.assertIsNotNone(win.ranges.tr_xlim)
        self.assertLess(win.ranges.tr_xlim[0], 0.0)

        # Box zoom including negative delay
        win._apply_box_zoom("tr", -4.5, 50.0, -1.0, 3.0)
        self.assertEqual(win.ranges.tr_xlim, (-4.5, 50.0))

        # Avg band in linlog mode works with negative times
        self.assertTrue(win.start_avg_band("tr"))
        self.assertTrue(win.is_avg_band_active("tr"))
        win.tr_panel._avg_from_edit.setText("-3.0")
        win.tr_panel._avg_to_edit.setText("2.0")
        win.tr_panel._mark_avg_from_dirty()
        win.tr_panel._mark_avg_to_dirty()
        label = win.retain_avg_band()
        self.assertIsNotNone(label)
        win.cancel_avg_band()

        # .tas save & reload restores linlog + threshold + markers
        win._on_linlog_threshold_changed(2.25, final=True)
        tas_path = os.path.join(self.tmpdir.name, "qt_linlog.tas")
        self.assertEqual(win.save_project(tas_path), tas_path)
        win.new_project(confirm=False)
        self.assertFalse(win.tr_panel.linlog_marker_visible())
        reopened = win.open_project(tas_path, show_notes=False)
        self.assertIsNone(reopened["replay_error"])
        self.assertEqual(win.view.tr_scale, "linlog")
        self.assertEqual(win.view.heatmap_time_scale, "linlog")
        self.assertAlmostEqual(win.view.linlog_threshold_ps, 2.25)
        self.assertTrue(win.tr_panel.linlog_marker_visible())
        self.assertTrue(win.heat_panel.linlog_marker_visible())

    def test_tas_save_in_linear_before_first_linlog_uses_dataset_default(self):
        win = self.win
        times = np.array([-0.5, 0.0, 0.2, 1.0, 5.0], dtype=float)
        wls = np.array([500.0, 550.0], dtype=float)
        data = np.ones((2, 5), dtype=float) * 0.01
        narrow_ds = core_data.Dataset.derived(times, wls, data, "narrow")
        narrow_csv = os.path.join(self.tmpdir.name, "narrow.csv")
        core_data.write_dataset_csv(narrow_csv, narrow_ds)

        win.new_project(confirm=False)
        win.load_paths([narrow_csv], show_errors=False)
        self.assertEqual(win.view.tr_scale, "linear")
        tas_path = os.path.join(self.tmpdir.name, "pre_linlog.tas")
        self.assertEqual(win.save_project(tas_path), tas_path)

        win.new_project(confirm=False)
        reopened = win.open_project(tas_path, show_notes=False)
        self.assertIsNone(reopened["replay_error"])
        win._on_tr_scale_changed("linlog")
        self.qapp.processEvents()
        self.assertAlmostEqual(win.view.linlog_threshold_ps, 0.5, places=9)

    def test_real_qt_drag_past_zoomed_view_ends_cleanly(self):
        win = self.win
        win._on_tr_scale_changed("linlog")
        self.qapp.processEvents()

        u_zoom = plotting.linlog_forward([0.8, 2.1], win.view.linlog_threshold_ps)
        x_cur = tuple(float(v) for v in win.heat_panel.view_box.viewRange()[0])
        win.heat_panel._zoom_to((x_cur, (float(u_zoom[0]), float(u_zoom[1]))))
        self.qapp.processEvents()

        h_pos = win.heat_panel.linlog_marker_scene_pos()
        self.assertIsNotNone(h_pos)
        vp_start = win.heat_panel.plot.mapFromScene(h_pos)
        vb_rect = win.heat_panel.view_box.sceneBoundingRect()
        vp_past = win.heat_panel.plot.mapFromScene(
            QtCore.QPointF(h_pos.x(), vb_rect.top() - 40.0)
        )

        QtTest.QTest.mousePress(
            win.heat_panel.plot.viewport(), QtCore.Qt.LeftButton, pos=vp_start
        )
        self.assertTrue(win.heat_panel.linlog_marker.is_dragging())
        QtTest.QTest.mouseMove(win.heat_panel.plot.viewport(), pos=vp_past)
        QtTest.QTest.qWait(30)
        self.qapp.processEvents()
        self.assertTrue(win.heat_panel.linlog_marker.is_dragging())
        self.assertTrue(win.heat_panel.linlog_marker.badge.isVisible())

        QtTest.QTest.mouseRelease(
            win.heat_panel.plot.viewport(), QtCore.Qt.LeftButton, pos=vp_past
        )
        self.qapp.processEvents()
        self.assertFalse(win.heat_panel.linlog_marker.is_dragging())
        self.assertEqual(win.heat_panel.linlog_drag_capsule_text(), "")

        win.new_project(confirm=False)
        self.assertFalse(win.heat_panel.linlog_marker.is_dragging())
        self.assertEqual(win.heat_panel.linlog_drag_capsule_text(), "")

    def test_padded_hit_capture_and_stationary_click_preserves_manual_threshold(self):
        win = self.win
        times = np.array([-2.0, 0.0, 1.0, 10.0, 100.0], dtype=float)
        wls = np.array([500.0, 550.0], dtype=float)
        data = np.ones((2, 5), dtype=float) * 0.01
        wide_ds = core_data.Dataset.derived(times, wls, data, "wide100")
        wide_csv = os.path.join(self.tmpdir.name, "wide100.csv")
        core_data.write_dataset_csv(wide_csv, wide_ds)

        win.new_project(confirm=False)
        win.load_paths([wide_csv], show_errors=False)
        win._on_tr_scale_changed("linlog")
        win._on_linlog_threshold_changed(95.0, final=True)
        self.qapp.processEvents()

        picked_tr = []
        picked_heat = []
        win.tr_panel.picked.connect(lambda v: picked_tr.append(v))
        win.heat_panel.picked.connect(lambda w, t: picked_heat.append((w, t)))

        # Stationary click on TR marker preserves manual 95.0 ps without clamping
        m_pos = win.tr_panel.linlog_marker_scene_pos()
        self.assertIsNotNone(m_pos)
        vp_m = win.tr_panel.plot.mapFromScene(m_pos)
        QtTest.QTest.mousePress(win.tr_panel.plot.viewport(), QtCore.Qt.LeftButton, pos=vp_m)
        QtTest.QTest.mouseRelease(win.tr_panel.plot.viewport(), QtCore.Qt.LeftButton, pos=vp_m)
        self.qapp.processEvents()
        self.assertAlmostEqual(win.view.linlog_threshold_ps, 95.0, places=9)
        self.assertEqual(picked_tr, [])

        # Padded hit-area press + move into plot does not emit picked
        pad_scene = QtCore.QPointF(m_pos.x() + 11.0, m_pos.y())
        self.assertTrue(win.tr_panel.linlog_marker.hit_test(pad_scene))
        self.assertFalse(
            win.tr_panel.linlog_marker.badge.contains(
                win.tr_panel.linlog_marker.badge.mapFromScene(pad_scene)
            )
        )
        vp_pad = win.tr_panel.plot.mapFromScene(pad_scene)
        vb_center = win.tr_panel.view_box.sceneBoundingRect().center()
        vp_plot = win.tr_panel.plot.mapFromScene(
            QtCore.QPointF(m_pos.x() + 25.0, vb_center.y())
        )
        QtTest.QTest.mousePress(win.tr_panel.plot.viewport(), QtCore.Qt.LeftButton, pos=vp_pad)
        QtTest.QTest.mouseMove(win.tr_panel.plot.viewport(), pos=vp_plot)
        QtTest.QTest.mouseRelease(win.tr_panel.plot.viewport(), QtCore.Qt.LeftButton, pos=vp_plot)
        self.qapp.processEvents()
        self.assertEqual(picked_tr, [])
        self.assertFalse(win.tr_panel.linlog_marker.is_dragging())

        # Same check on HeatPanel padded area
        h_pos = win.heat_panel.linlog_marker_scene_pos()
        self.assertIsNotNone(h_pos)
        h_pad = QtCore.QPointF(h_pos.x(), h_pos.y() - 11.0)
        self.assertTrue(win.heat_panel.linlog_marker.hit_test(h_pad))
        vp_h_pad = win.heat_panel.plot.mapFromScene(h_pad)
        vp_h_in = win.heat_panel.plot.mapFromScene(
            QtCore.QPointF(win.heat_panel.view_box.sceneBoundingRect().center().x(), h_pos.y() - 25.0)
        )
        QtTest.QTest.mousePress(win.heat_panel.plot.viewport(), QtCore.Qt.LeftButton, pos=vp_h_pad)
        QtTest.QTest.mouseMove(win.heat_panel.plot.viewport(), pos=vp_h_in)
        QtTest.QTest.mouseRelease(win.heat_panel.plot.viewport(), QtCore.Qt.LeftButton, pos=vp_h_in)
        self.qapp.processEvents()
        self.assertEqual(picked_heat, [])
        self.assertFalse(win.heat_panel.linlog_marker.is_dragging())

    def test_threshold_only_dialog_preserves_zoom_and_individual_heatmap_edit(self):
        win = self.win
        win._on_tr_scale_changed("linlog")
        win.ranges.auto_x_tr = True
        self.qapp.processEvents()

        u_zoom = plotting.linlog_forward([-2.0, 40.0], win.view.linlog_threshold_ps)
        x_cur = tuple(float(v) for v in win.heat_panel.view_box.viewRange()[0])
        win.heat_panel._zoom_to((x_cur, (float(u_zoom[0]), float(u_zoom[1]))))
        self.qapp.processEvents()
        zoom_before = win.heat_panel.visible_time_limits()

        from ta_analyzer.ui_qt.dialogs.linlog_range import LinLogRangeDialog

        def fake_threshold_only(dlg):
            dlg.threshold_edit.setText("2.5")
            dlg._accept()
            return QtWidgets.QDialog.Accepted

        with mock.patch.object(LinLogRangeDialog, "exec", fake_threshold_only):
            res = win._edit_linlog_range(source="heat")
            self.assertIsNotNone(res)
        self.assertTrue(win.heat_panel.can_reset_zoom())
        self.assertTrue(win.ranges.auto_x_tr)
        zoom_after = win.heat_panel.visible_time_limits()
        self.assertAlmostEqual(zoom_after[0], zoom_before[0], places=3)
        self.assertAlmostEqual(zoom_after[1], zoom_before[1], places=3)

        # Per-wavelength heatmap honors explicit time edits from LinLogRangeDialog
        times = np.array([-2.0, 0.0, 1.0, 5.0, 20.0], dtype=float)
        wls = np.array([500.0, 550.0], dtype=float)
        data = np.ones((2, 5), dtype=float) * 0.01
        ind_times = np.vstack([times, times + 1.5])
        ind_ds = core_data.Dataset.derived(
            times, wls, data, "ind_ds",
            chirp_individual_data=data.copy(),
            chirp_individual_times=ind_times,
        )
        win.data.files = [ind_ds]
        win.set_current(0)
        win.view.heatmap_mode = "individual"
        win._on_tr_scale_changed("linlog")
        self.qapp.processEvents()

        def fake_edit_range(dlg):
            dlg.threshold_edit.setText("1.5")
            dlg.tmin_edit.setText("-1")
            dlg.tmax_edit.setText("10")
            dlg._accept()
            return QtWidgets.QDialog.Accepted

        with mock.patch.object(LinLogRangeDialog, "exec", fake_edit_range):
            win._edit_linlog_range(source="tr")
        self.assertEqual(win.ranges.tr_xlim, (-1.0, 10.0))
        vis = win.heat_panel.visible_time_limits()
        self.assertAlmostEqual(vis[0], -1.0, places=3)
        self.assertAlmostEqual(vis[1], 10.0, places=3)

    def test_individual_heatmap_pick_uses_chirp_individual_times(self):
        win = self.win
        times = np.array([0.0, 1.0, 2.0, 3.0, 4.0], dtype=float)
        wls = np.array([500.0, 600.0], dtype=float)
        data = np.arange(10, dtype=float).reshape(2, 5) * 0.001
        ind_times = np.vstack([times, times + 5.0])
        ind_ds = core_data.Dataset.derived(
            times, wls, data, "ind_pick",
            chirp_individual_data=data.copy(),
            chirp_individual_times=ind_times,
        )
        win.data.files = [ind_ds]
        win.set_current(0)
        win.view.heatmap_mode = "individual"
        win.view.show_crosshair = True
        win._on_tr_scale_changed("linlog")
        self.qapp.processEvents()

        u_target = float(
            plotting.linlog_forward([8.0], win.view.linlog_threshold_ps)[0]
        )
        scene_pt = win.heat_panel.view_box.mapViewToScene(
            QtCore.QPointF(600.0, u_target)
        )
        picked = win.heat_panel.pick_scene(scene_pt, zone="both")
        self.assertEqual(picked, (1, 3))

    def test_empty_workspace_tr_linlog_updates_heat_scale_combo(self):
        win = self.win
        win.new_project(confirm=False)
        self.assertIsNone(win.data.dataset)
        idx_ll = win.tr_panel.scale_combo.findData("linlog")
        self.assertGreaterEqual(idx_ll, 0)
        win.tr_panel.scale_combo.setCurrentIndex(idx_ll)
        self.qapp.processEvents()
        self.assertEqual(win.heat_panel.scale_combo.currentData(), "linlog")

    @unittest.skipUnless(_MPL_AVAILABLE, _MPL_SKIP_REASON)
    def test_render_plot_view_includes_breakpoint_when_zoomed_out(self):
        win = self.win
        win._on_tr_scale_changed("linlog")
        win._on_linlog_threshold_changed(2.0, final=True)
        win.ranges.tr_xlim = (4.0, 50.0)
        win.redraw_tr()
        win.redraw_heatmap()
        self.qapp.processEvents()

        u_zoom = plotting.linlog_forward([-2.0, 40.0], 2.0)
        x_cur = tuple(float(v) for v in win.heat_panel.view_box.viewRange()[0])
        win.heat_panel._zoom_to((x_cur, (float(u_zoom[0]), float(u_zoom[1]))))
        self.qapp.processEvents()

        fig = win._render_plot_view("heatmap")
        ax = fig.axes[0]
        self.assertTrue(
            any(np.allclose(line.get_ydata(), [2.0, 2.0]) for line in ax.lines)
        )

    def test_round2_gesture_and_small_edit_regressions(self):
        win = self.win
        win._on_tr_scale_changed("linlog")
        win._on_linlog_threshold_changed(1.0, final=True)
        self.qapp.processEvents()

        # 1. Selection drag inside kinetics plot crossing marker must NOT capture marker
        m_pos = win.tr_panel.linlog_marker_scene_pos()
        self.assertIsNotNone(m_pos)
        vb_rect = win.tr_panel.view_box.sceneBoundingRect()
        start_vp = win.tr_panel.plot.mapFromScene(
            QtCore.QPointF(vb_rect.left() + 20.0, vb_rect.center().y())
        )
        cross_vp = win.tr_panel.plot.mapFromScene(
            QtCore.QPointF(m_pos.x(), vb_rect.bottom() - 2.0)
        )
        end_vp = win.tr_panel.plot.mapFromScene(
            QtCore.QPointF(m_pos.x() + 30.0, vb_rect.center().y())
        )
        QtTest.QTest.mousePress(win.tr_panel.plot.viewport(), QtCore.Qt.LeftButton, pos=start_vp)
        QtTest.QTest.mouseMove(win.tr_panel.plot.viewport(), pos=cross_vp)
        QtTest.QTest.mouseMove(win.tr_panel.plot.viewport(), pos=end_vp)
        QtTest.QTest.mouseRelease(win.tr_panel.plot.viewport(), QtCore.Qt.LeftButton, pos=end_vp)
        self.qapp.processEvents()
        self.assertAlmostEqual(win.view.linlog_threshold_ps, 1.0, places=6)
        self.assertFalse(win.tr_panel.is_dragging())
        self.assertFalse(win.tr_panel.linlog_marker.is_dragging())

        # 2. Immediate crosshair click after marker click must not leave heat_panel.is_dragging() True
        win.view.show_crosshair = True
        win.redraw_heatmap()
        self.qapp.processEvents()
        h_m_pos = win.heat_panel.linlog_marker_scene_pos()
        h_m_vp = win.heat_panel.plot.mapFromScene(h_m_pos)
        QtTest.QTest.mouseClick(win.heat_panel.plot.viewport(), QtCore.Qt.LeftButton, pos=h_m_vp)
        ch = win.heat_panel.crosshair_scene_positions()
        ch_vp = win.heat_panel.plot.mapFromScene(ch["center"])
        QtTest.QTest.mousePress(win.heat_panel.plot.viewport(), QtCore.Qt.LeftButton, pos=ch_vp)
        QtTest.QTest.mouseMove(
            win.heat_panel.plot.viewport(),
            pos=QtCore.QPoint(ch_vp.x() + 6, ch_vp.y() + 6),
        )
        QtTest.QTest.mouseRelease(
            win.heat_panel.plot.viewport(),
            QtCore.Qt.LeftButton,
            pos=QtCore.QPoint(ch_vp.x() + 6, ch_vp.y() + 6),
        )
        self.qapp.processEvents()
        self.assertFalse(win.heat_panel.is_dragging())

        # 3. Perpendicular 4px movement on marker must NOT clamp manual 95 ps threshold
        win._on_linlog_threshold_changed(95.0, final=True)
        self.qapp.processEvents()
        m95_pos = win.tr_panel.linlog_marker_scene_pos()
        m95_vp = win.tr_panel.plot.mapFromScene(m95_pos)
        QtTest.QTest.mousePress(win.tr_panel.plot.viewport(), QtCore.Qt.LeftButton, pos=m95_vp)
        QtTest.QTest.mouseMove(
            win.tr_panel.plot.viewport(),
            pos=QtCore.QPoint(m95_vp.x(), m95_vp.y() - 4),
        )
        QtTest.QTest.mouseRelease(
            win.tr_panel.plot.viewport(),
            QtCore.Qt.LeftButton,
            pos=QtCore.QPoint(m95_vp.x(), m95_vp.y() - 4),
        )
        self.qapp.processEvents()
        self.assertAlmostEqual(win.view.linlog_threshold_ps, 95.0, places=6)

        # 4. Small endpoint edits (1e-12 -> 5e-13 ps) must not be ignored
        from ta_analyzer.ui_qt.dialogs.linlog_range import LinLogRangeDialog

        win.ranges.tr_xlim = (-1e-12, 1e-12)
        win._on_linlog_threshold_changed(1e-13, final=True)
        self.qapp.processEvents()

        def fake_small_edit(dlg):
            dlg.tmax_edit.setText("5e-13")
            dlg._accept()
            return QtWidgets.QDialog.Accepted

        with mock.patch.object(LinLogRangeDialog, "exec", fake_small_edit):
            res = win._edit_linlog_range(source="tr")
        self.assertIsNotNone(res)
        self.assertAlmostEqual(win.ranges.tr_xlim[1], 5e-13, places=20)


if __name__ == "__main__":
    unittest.main()
