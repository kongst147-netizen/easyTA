# -*- coding: utf-8 -*-
"""Stage 1 Topic 1, 2, 4 unit and offscreen Qt interaction regression tests."""
import ast
import math
import os
import tempfile
import types
import unittest
from unittest import mock

import numpy as np

from ta_analyzer.io import prefs as prefs_mod
from ta_analyzer.ui_qt.state import CURRENT_CURVE_KEY
from ta_analyzer.ui_qt.strings import STRINGS, ui_text

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLOTTING_PATH = os.path.join(ROOT_DIR, "src", "ta_analyzer", "ui_qt", "plotting.py")
SYNTHETIC_CSV = os.path.join(ROOT_DIR, "examples", "synthetic-ta.csv")
BGSUB_RECIPE = os.path.join(ROOT_DIR, "examples", "background-subtraction.tas")

_QT_AVAILABLE = False
_QT_SKIP_REASON = "PySide6.QtWidgets is unavailable"
try:
    from PySide6 import QtCore, QtGui, QtWidgets

    _QT_AVAILABLE = True
except Exception as _exc:  # pragma: no cover - depends on host Qt DLLs
    _QT_SKIP_REASON = f"PySide6 unavailable in this environment: {_exc}"


def _load_zoom_helpers():
    """Load zoom/color helpers directly or via AST fallback."""
    if _QT_AVAILABLE:
        from ta_analyzer.ui_qt import plotting

        return (
            plotting.zoom_interval,
            plotting.wheel_zoom_axes,
            plotting.cell_lut_indices,
            plotting.two_slope_lut_positions,
            plotting.two_slope_colorbar_ticks,
        )

    with open(PLOTTING_PATH, "r", encoding="utf-8") as handle:
        src = handle.read()
    tree = ast.parse(src, filename=PLOTTING_PATH)
    wanted = {
        "zoom_interval",
        "wheel_zoom_axes",
        "cell_lut_indices",
        "two_slope_lut_positions",
        "_nice_step",
        "_fmt_colorbar_tick",
        "two_slope_colorbar_ticks",
    }
    nodes = [
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name in wanted
    ]
    mod_ast = ast.Module(body=nodes, type_ignores=[])
    ns = {"math": math, "np": np, "LUT_SIZE": 256}
    exec(compile(mod_ast, PLOTTING_PATH, "exec"), ns)
    return (
        ns["zoom_interval"],
        ns["wheel_zoom_axes"],
        ns["cell_lut_indices"],
        ns["two_slope_lut_positions"],
        ns["two_slope_colorbar_ticks"],
    )


(
    zoom_interval,
    wheel_zoom_axes,
    cell_lut_indices,
    two_slope_lut_positions,
    two_slope_colorbar_ticks,
) = _load_zoom_helpers()


class PrefsMruTests(unittest.TestCase):
    """Topic 2 preferences isolation and MRU list persistence."""

    def test_prefs_isolation_and_override_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            prefs_file = os.path.join(tmp, "custom_prefs.json")
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}, clear=False):
                os.environ.pop(prefs_mod.PREFS_ENV_VAR, None)
                self.assertTrue(prefs_mod.is_prefs_isolated())
                self.assertEqual(prefs_mod.read_prefs(), {})
                self.assertIsNone(prefs_mod.write_prefs(theme="dark"))

            with mock.patch.dict(
                os.environ,
                {"QT_QPA_PLATFORM": "offscreen", prefs_mod.PREFS_ENV_VAR: prefs_file},
                clear=False,
            ):
                self.assertFalse(prefs_mod.is_prefs_isolated())
                written = prefs_mod.write_prefs(theme="dark", custom_flag=42)
                self.assertEqual(written, os.path.abspath(prefs_file))
                loaded = prefs_mod.read_prefs()
                self.assertEqual(loaded["theme"], "dark")
                self.assertEqual(loaded["custom_flag"], 42)

    def test_mru_add_dedupe_cap_remove_and_clear(self):
        with tempfile.TemporaryDirectory() as tmp:
            prefs_file = os.path.join(tmp, "mru_prefs.json")
            with mock.patch.dict(
                os.environ, {prefs_mod.PREFS_ENV_VAR: prefs_file}, clear=False
            ):
                paths = [os.path.join(tmp, f"sample_{i:02d}.csv") for i in range(12)]
                for path in paths:
                    prefs_mod.add_recent_path(prefs_mod.RECENT_FILES_KEY, path)
                recent = prefs_mod.get_recent_list(prefs_mod.RECENT_FILES_KEY)
                self.assertEqual(len(recent), prefs_mod.RECENT_LIMIT)
                self.assertEqual(recent[0], os.path.abspath(paths[-1]))
                self.assertNotIn(os.path.abspath(paths[0]), recent)
                self.assertNotIn(os.path.abspath(paths[1]), recent)

                # Re-adding an older item promotes it without duplicating.
                target = paths[4]
                prefs_mod.add_recent_path(prefs_mod.RECENT_FILES_KEY, target.upper()
                                          if os.name == "nt" else target)
                promoted = prefs_mod.get_recent_list(prefs_mod.RECENT_FILES_KEY)
                self.assertEqual(len(promoted), prefs_mod.RECENT_LIMIT)
                self.assertEqual(
                    os.path.normcase(promoted[0]),
                    os.path.normcase(os.path.abspath(target)),
                )

                # Removing an entry updates persisted list.
                after_remove = prefs_mod.remove_recent_path(
                    prefs_mod.RECENT_FILES_KEY, paths[7])
                self.assertNotIn(os.path.abspath(paths[7]), after_remove)

                # Clear removes both recent files and recent projects.
                prefs_mod.add_recent_path(
                    prefs_mod.RECENT_PROJECTS_KEY, os.path.join(tmp, "demo.tas"))
                prefs_mod.clear_recent_paths()
                self.assertEqual(
                    prefs_mod.get_recent_list(prefs_mod.RECENT_FILES_KEY), [])
                self.assertEqual(
                    prefs_mod.get_recent_list(prefs_mod.RECENT_PROJECTS_KEY), [])


class ZoomMathUnitTests(unittest.TestCase):
    """Topic 1 cursor-anchored interval scaling and modifier axis matrix."""

    def test_zoom_interval_anchor_invariance_bounds_and_min_span(self):
        lo, hi = 400.0, 800.0
        anchor = 520.0
        alpha_before = (anchor - lo) / (hi - lo)
        new_lo, new_hi = zoom_interval(lo, hi, anchor, steps=2.0, gamma=1.2)
        self.assertLess(new_hi - new_lo, hi - lo)
        alpha_after = (anchor - new_lo) / (new_hi - new_lo)
        self.assertAlmostEqual(alpha_after, alpha_before, places=10)

        # Zooming out past data bounds clamps cleanly to full bounds.
        clamped_lo, clamped_hi = zoom_interval(
            new_lo, new_hi, anchor, steps=-20.0, bounds=(400.0, 800.0))
        self.assertEqual((clamped_lo, clamped_hi), (400.0, 800.0))

        # Zooming in respects min_span.
        min_lo, min_hi = zoom_interval(
            500.0, 502.0, 501.0, steps=50.0, min_span=0.5)
        self.assertAlmostEqual(min_hi - min_lo, 0.5, places=10)

        # Degenerate zero-span returns unchanged tuple.
        self.assertEqual(zoom_interval(5.0, 5.0, 5.0, steps=1.0), (5.0, 5.0))

    def test_wheel_zoom_axes_matrix(self):
        self.assertEqual(wheel_zoom_axes("x", False), (True, False))
        self.assertEqual(wheel_zoom_axes("y", False), (False, True))
        self.assertEqual(wheel_zoom_axes(None, False), (False, False))
        self.assertEqual(wheel_zoom_axes(None, True), (True, True))
        self.assertEqual(wheel_zoom_axes(None, True, shift=True), (True, False))
        self.assertEqual(wheel_zoom_axes(None, True, ctrl=True), (False, True))
        self.assertEqual(
            wheel_zoom_axes(None, True, shift=True, ctrl=True), (True, True))


class TwoSlopeColorMathTests(unittest.TestCase):
    """Pure unit tests for TwoSlopeNorm LUT index and ColorMap stop positions."""

    def test_cell_lut_indices_two_slope_and_fallbacks(self):
        from ta_analyzer.ui_qt.normalization import resolve_color_levels

        z = np.array([-20.0, -19.92, 0.0, 2.5, 4.023437499999999, 5.0, float("nan"), -30.0, 10.0])
        idx = cell_lut_indices(z, (-20.0, 5.0), n_lut=256, vcenter=0.0)
        self.assertEqual(int(idx[0]), 0)
        # Exact Matplotlib TwoSlopeNorm + Colormap bin parity across boundary values.
        self.assertEqual(int(idx[1]), 0)
        self.assertEqual(int(idx[2]), 128)
        self.assertEqual(int(idx[3]), 192)
        self.assertEqual(int(idx[4]), 231)
        self.assertEqual(int(idx[5]), 255)
        self.assertEqual(int(idx[6]), -1)
        self.assertEqual(int(idx[7]), 0)
        self.assertEqual(int(idx[8]), 255)

        # One-sided range (1.0, 10.0) falls back cleanly to linear mapping.
        z_pos = np.array([1.0, 5.5, 10.0, float("nan")])
        idx_one_sided = cell_lut_indices(z_pos, (1.0, 10.0), n_lut=256, vcenter=0.0)
        idx_linear = cell_lut_indices(z_pos, (1.0, 10.0), n_lut=256, vcenter=None)
        np.testing.assert_array_equal(idx_one_sided, idx_linear)

        # Constant one-sided datasets (+0.25 and tiny +1e-13) stay strictly positive -> linear.
        (lo_c, hi_c), vc_c = resolve_color_levels(
            np.full((3, 3), 0.25), center_zero=True)
        self.assertAlmostEqual(lo_c, 0.225, places=9)
        self.assertAlmostEqual(hi_c, 0.275, places=9)
        self.assertIsNone(vc_c)

        (lo_tiny, hi_tiny), vc_tiny = resolve_color_levels(
            np.full((3, 3), 1e-13), center_zero=True)
        self.assertGreater(lo_tiny, 0.0)
        self.assertGreater(hi_tiny, lo_tiny)
        self.assertIsNone(vc_tiny)

        # Constant 0.0 dataset pads symmetrically -> (-0.5, 0.5) with vcenter=0.0.
        (lo_z, hi_z), vc_z = resolve_color_levels(
            np.zeros((3, 3)), center_zero=True)
        self.assertEqual((lo_z, hi_z), (-0.5, 0.5))
        self.assertEqual(vc_z, 0.0)

    def test_two_slope_colorbar_ticks_extreme_asymmetry(self):
        ticks = two_slope_colorbar_ticks(-1.0, 10000.0, vcenter=0.0)
        self.assertIsNotNone(ticks)
        major = ticks[0]
        zero_ticks = [pos for pos, lbl in major if lbl == "0"]
        self.assertEqual(zero_ticks, [0.5])
        neg_ticks = [(pos, lbl) for pos, lbl in major if pos < 0.5]
        pos_ticks = [(pos, lbl) for pos, lbl in major if pos > 0.5]
        self.assertTrue(len(neg_ticks) >= 1)
        self.assertTrue(len(pos_ticks) >= 1)
        self.assertIsNone(two_slope_colorbar_ticks(1.0, 10.0, vcenter=0.0))

        # Tiny negative bound (-1e-13, 10) must label only u=0.5 as "0".
        ticks_tiny = two_slope_colorbar_ticks(-1e-13, 10.0, vcenter=0.0)
        self.assertIsNotNone(ticks_tiny)
        zero_tiny = [pos for pos, lbl in ticks_tiny[0] if lbl == "0"]
        self.assertEqual(zero_tiny, [0.5])

    def test_two_slope_lut_positions_monotonic_straddle_and_extremes(self):
        pos = two_slope_lut_positions(256, (-20.0, 5.0), vcenter=0.0)
        self.assertEqual(pos.shape, (256,))
        self.assertEqual(float(pos[0]), 0.0)
        self.assertEqual(float(pos[-1]), 1.0)
        self.assertTrue(np.all(np.diff(pos) >= 0.0))
        # p0 = (0 - (-20)) / (5 - (-20)) = 0.8; indices 127 & 128 straddle p0.
        self.assertLessEqual(float(pos[127]), 0.8)
        self.assertGreaterEqual(float(pos[128]), 0.8)

        # Extreme asymmetric bounds stay finite, clamped, and monotonic.
        pos_ext = two_slope_lut_positions(256, (-1e-9, 1e6), vcenter=0.0)
        self.assertTrue(np.all(np.isfinite(pos_ext)))
        self.assertEqual(float(pos_ext[0]), 0.0)
        self.assertEqual(float(pos_ext[-1]), 1.0)
        self.assertTrue(np.all(np.diff(pos_ext) >= 0.0))

        # One-sided falls back to uniform linspace.
        pos_one = two_slope_lut_positions(256, (1.0, 10.0), vcenter=0.0)
        np.testing.assert_allclose(pos_one, np.linspace(0.0, 1.0, 256))


class Stage1ContractTests(unittest.TestCase):
    """Verify Topic 2 & 4 strings parity and pure helper edge behavior."""

    def test_topic2_and_topic4_strings_exist_in_en_and_zh(self):
        required_keys = (
            "drop_extra_tas_ignored",
            "open_recent",
            "recent_projects_header",
            "recent_files_header",
            "recent_empty",
            "recent_missing_title",
            "recent_missing_body",
            "clear_recent",
            "save_pipeline_as",
            "unsaved_title",
            "unsaved_prompt",
            "unsaved_save",
            "unsaved_discard",
            "unsaved_cancel",
            "toast_removed_retained_curves",
            "cbar_sym_max",
            "cbar_sym_robust",
            "cbar_robust",
            "cbar_reset_auto",
            "cbar_edit_range",
            "cbar_center_zero",
            "cbar_center_zero_btn",
            "cbar_center_zero_one_sided_hint",
            "cbar_colormap",
            "heat_zero_center_btn",
            "heat_zero_center_tooltip",
            "cbar_dialog_title",
            "cbar_min",
            "cbar_max",
            "cbar_chip_sym",
            "cbar_chip_robust",
            "cbar_chip_auto",
            "cbar_invalid_number",
            "cbar_invalid_order",
        )
        for key in required_keys:
            self.assertIn(key, STRINGS["EN"], f"Missing EN string {key}")
            self.assertIn(key, STRINGS["ZH"], f"Missing ZH string {key}")
            self.assertTrue(ui_text("EN", key))
            self.assertTrue(ui_text("ZH", key))

    def test_menus_shortcuts_step_crosshair_linear_reversed_and_independent_tr(self):
        from ta_analyzer.ui_qt import menus_shortcuts

        ds_main = types.SimpleNamespace(
            times=np.array([0.0, 1.0, 2.0, 5.0, 10.0, 20.0, 50.0]),
            wavelengths=np.array([700.0, 650.0, 600.0, 550.0, 500.0, 450.0]),
        )
        ds_tr = types.SimpleNamespace(
            times=np.array([0.0, 2.0, 4.0]),
            wavelengths=np.array([480.0, 520.0, 560.0]),
        )

        class _FakeApp:
            def __init__(self):
                self.data = types.SimpleNamespace(
                    dataset=ds_main,
                    tr_dataset=None,
                    wl_idx=2,
                    t_idx=1,
                    tr_wl_idx=2,
                    tr_t_idx=1,
                )
                self.view = types.SimpleNamespace(show_crosshair=False)
                self._key_scanning = False
                self.heat_panel = types.SimpleNamespace(plot=object())
                self.tr_panel = types.SimpleNamespace(plot=object(), legend_window=None)
                self.bl_panel = types.SimpleNamespace(plot=object(), legend_window=None)
                self.controls_panel = types.SimpleNamespace(file_list=object())
                self.updates = 0

            def _tr_view_dataset(self):
                return self.data.tr_dataset if self.data.tr_dataset is not None else self.data.dataset

            def _tr_wl_index(self):
                return self.data.tr_wl_idx

            def _update_selection_views(self):
                self.updates += 1

        fake = _FakeApp()
        # Step right by +5 samples clamps cleanly to last time index (6).
        self.assertTrue(menus_shortcuts.step_crosshair(fake, "t", 5, auto_repeat=True))
        self.assertTrue(fake.view.show_crosshair)
        self.assertTrue(fake._key_scanning)
        self.assertEqual(fake.data.t_idx, 6)
        self.assertEqual(fake.data.tr_t_idx, 6)

        # Reversed wavelength array: +1 moves toward longer wavelength (index 2->1).
        with mock.patch.object(menus_shortcuts, "_focused_panel_key", return_value="heat"):
            self.assertTrue(menus_shortcuts.step_crosshair(fake, "wl", 1))
        self.assertEqual(fake.data.wl_idx, 1)
        self.assertEqual(fake.data.tr_wl_idx, 1)

        # Secondary dataset displayed in TR + TR focus steps only tr_wl_idx.
        fake.data.tr_dataset = ds_tr
        fake.data.tr_wl_idx = 0
        with mock.patch.object(menus_shortcuts, "_focused_panel_key", return_value="tr"):
            self.assertTrue(
                menus_shortcuts.step_crosshair(fake, "wl", 1, watched=fake.tr_panel.plot)
            )
        self.assertEqual(fake.data.tr_wl_idx, 1)
        self.assertEqual(fake.data.wl_idx, 1)

        # Stepping wl outside TR re-pins tr_dataset back to ds_main via _pin_tr_view or fallback.
        with mock.patch.object(menus_shortcuts, "_focused_panel_key", return_value="heat"):
            self.assertTrue(
                menus_shortcuts.step_crosshair(fake, "wl", 1, watched=fake.heat_panel.plot)
            )
        self.assertEqual(fake.data.wl_idx, 0)
        self.assertIs(fake.data.tr_dataset, ds_main)
        self.assertEqual(fake.data.tr_wl_idx, 0)

        pinned_calls = []
        fake._pin_tr_view = lambda wl_idx=None, t_idx=None: (
            pinned_calls.append((wl_idx, t_idx)),
            setattr(fake.data, "tr_dataset", ds_main),
            setattr(fake.data, "tr_wl_idx", wl_idx),
        )
        fake.data.tr_dataset = ds_tr
        fake.data.tr_wl_idx = 0
        with mock.patch.object(menus_shortcuts, "_focused_panel_key", return_value="heat"):
            self.assertTrue(menus_shortcuts.step_crosshair(fake, "wl", -1))
        self.assertEqual(fake.data.wl_idx, 1)
        self.assertEqual(pinned_calls, [(1, None)])
        self.assertIs(fake.data.tr_dataset, ds_main)

    def test_project_dirty_fingerprint_and_open_reloads_saved_payload(self):
        from ta_analyzer.ui_qt import project_io
        from tests.test_app_decoupling import _FakeApp

        app = _FakeApp()
        app.open_project(BGSUB_RECIPE, show_notes=False)
        self.assertFalse(project_io.is_workspace_dirty(app))

        # Changing current dataset in a 2-dataset project marks dirty without mutating _node_ids.
        nodes_before = set(app._node_ids)
        app.set_current(0)
        self.assertEqual(app._node_ids, nodes_before)
        self.assertTrue(project_io.is_workspace_dirty(app))

        # spectrum_selection and kinetics_selection affect fingerprint when active.
        from ta_analyzer.ui_qt import normalization as normalization_mod

        project_io.mark_workspace_clean(app)
        app.spectrum_norm = normalization_mod.make_time_state(550.0, "550 nm", {"c": 1.0}, 1000.0)
        app.data.wl_idx = 1
        fp1 = project_io.workspace_dirty_fingerprint(app)
        app.data.wl_idx = 2
        fp2 = project_io.workspace_dirty_fingerprint(app)
        self.assertNotEqual(fp1, fp2)

        app._kinetics_selection = lambda: {
            "node": getattr(app.data.tr_dataset, "node_id", None),
            "wl_idx": app.data.tr_wl_idx,
            "t_idx": app.data.tr_t_idx,
        }
        app.data.tr_dataset = app.data.files[1]
        fp3 = project_io.workspace_dirty_fingerprint(app)
        app.data.tr_wl_idx = 3
        fp4 = project_io.workspace_dirty_fingerprint(app)
        self.assertNotEqual(fp3, fp4)

        # Save to temp .tas, mutate retained curve, reopen SAME .tas choosing Save -> reads new JSON.
        with tempfile.TemporaryDirectory() as tmp:
            tas_path = os.path.join(tmp, "same.tas")
            app.save_project(tas_path)
            app.retained.spectra.append((np.array([500.0, 510.0]), np.array([1.0, 2.0]), "extra"))
            self.assertTrue(project_io.is_workspace_dirty(app))

            def _save_and_proceed(_app, confirm=True):
                _app.save_project()
                return True

            with mock.patch.object(project_io, "confirm_discard_or_save", side_effect=_save_and_proceed):
                reopened = project_io.open_project(app, path=tas_path, show_notes=True)
            self.assertIsNotNone(reopened)
            self.assertEqual(len(app.retained.spectra), 1)
            self.assertFalse(project_io.is_workspace_dirty(app))

    def test_color_center_zero_undo_project_roundtrip_and_dirty_fingerprint(self):
        from ta_analyzer.ui_qt import project_io
        from tests.test_app_decoupling import _FakeApp

        app = _FakeApp()
        self.assertTrue(app.ranges.color_center_zero)

        # Scratch CSV browsing stays clean when toggling color_center_zero.
        app.load_paths([SYNTHETIC_CSV])
        self.assertFalse(project_io.is_workspace_dirty(app))
        app.ranges.color_center_zero = False
        self.assertFalse(project_io.is_workspace_dirty(app))

        # Undo/redo snapshot preserves color_center_zero.
        app._push_undo("Toggle Colorbar Center at 0")
        app.ranges.color_center_zero = True
        app.undo_workspace()
        self.assertFalse(app.ranges.color_center_zero)
        app.redo_workspace()
        self.assertTrue(app.ranges.color_center_zero)

        # Saved .tas project round-trip & dirty detection.
        with tempfile.TemporaryDirectory() as tmp:
            tas_false = os.path.join(tmp, "center_false.tas")
            app.ranges.color_center_zero = False
            app.save_project(tas_false)
            self.assertFalse(project_io.is_workspace_dirty(app))

            app.ranges.color_center_zero = True
            self.assertTrue(project_io.is_workspace_dirty(app))

            app2 = _FakeApp()
            app2.open_project(tas_false, show_notes=False)
            self.assertFalse(app2.ranges.color_center_zero)
            self.assertFalse(project_io.is_workspace_dirty(app2))

            app2.new_project(confirm=False)
            self.assertTrue(app2.ranges.color_center_zero)


class _OffscreenAppMixin:
    """Shared setup/teardown helpers for real offscreen QtApp regression tests."""

    def _boot_app(self, load_example=True, lang="EN"):
        from ta_analyzer.ui_qt.app import create_app

        self._tmp_dir = tempfile.TemporaryDirectory()
        self._prefs_file = os.path.join(self._tmp_dir.name, "prefs.json")
        self._env_patch = mock.patch.dict(
            os.environ,
            {"QT_QPA_PLATFORM": "offscreen", prefs_mod.PREFS_ENV_VAR: self._prefs_file},
            clear=False,
        )
        self._env_patch.start()
        self.qapp, self.win = create_app(
            argv=["ta-data-viewer"],
            lang=lang,
            load_paths=[SYNTHETIC_CSV] if load_example else None,
        )
        self.win.resize(1280, 820)
        self.win.show()
        self._pump()
        if load_example:
            self.win._mark_workspace_clean()
        return self.win

    def _pump(self):
        QtWidgets.QApplication.processEvents()

    def tearDown(self):
        if hasattr(self, "win") and self.win is not None:
            try:
                self.win.new_project(confirm=False)
                self.win.close()
                self._pump()
            except Exception:
                pass
        if hasattr(self, "_env_patch") and self._env_patch is not None:
            self._env_patch.stop()
        if hasattr(self, "_tmp_dir") and self._tmp_dir is not None:
            self._tmp_dir.cleanup()


def _schedule_unsaved_dialog_click(win, role):
    """Schedule clicking the unsaved-changes QMessageBox button with the given role."""
    state = {"clicked": False, "attempts": 0}

    def _try_click():
        box = getattr(win, "_last_dirty_dialog", None)
        if box is None or not box.isVisible():
            modal = QtWidgets.QApplication.activeModalWidget()
            if isinstance(modal, QtWidgets.QMessageBox):
                box = modal
        if box is not None and box.isVisible():
            for btn in box.buttons():
                if box.buttonRole(btn) == role:
                    state["clicked"] = True
                    btn.click()
                    return
        state["attempts"] += 1
        if state["attempts"] < 40:
            QtCore.QTimer.singleShot(5, _try_click)

    QtCore.QTimer.singleShot(0, _try_click)
    return state


@unittest.skipUnless(_QT_AVAILABLE, _QT_SKIP_REASON)
class OffscreenStage1Topic1Tests(_OffscreenAppMixin, unittest.TestCase):
    """Topic 1: Box auto-release, Drag persistence, Esc, double-click & wheel zoom."""

    def setUp(self):
        self._boot_app(load_example=True)

    def test_heatmap_box_zoom_auto_release_and_tiny_click_guard(self):
        heat = self.win.heat_panel
        heat_box_btn = self.win.findChild(QtWidgets.QAbstractButton, "heat_box_btn")
        self.assertIsNotNone(heat_box_btn)
        base_limits = heat._base_limits
        vb_rect = heat.view_box.sceneBoundingRect()
        p0 = vb_rect.center()

        # Exact 4 px drag must NOT zoom, and MUST disarm Box mode.
        heat._set_navigation_mode("box")
        self.assertEqual(heat._navigation_mode, "box")
        self.assertTrue(heat_box_btn.isChecked())
        p4 = QtCore.QPointF(p0.x() + 4.0, p0.y() + 4.0)
        heat._on_pressed(p0)
        heat._on_dragged(p4)
        heat._on_released(p4)
        self._pump()
        self.assertFalse(heat.can_reset_zoom())
        self.assertIsNone(heat._navigation_mode)
        self.assertFalse(heat_box_btn.isChecked())

        # Exact 5 px drag (> 4 px) zooms and auto-releases Box mode.
        heat._set_navigation_mode("box")
        p5 = QtCore.QPointF(p0.x() + 5.0, p0.y() + 5.0)
        heat._on_pressed(p0)
        heat._on_dragged(p5)
        heat._on_released(p5)
        self._pump()
        self.assertTrue(heat.can_reset_zoom())
        self.assertIsNone(heat._navigation_mode)
        self.assertFalse(heat_box_btn.isChecked())
        heat.reset_zoom()
        self._pump()

        # Axis-band click in Box mode disarms Box without zooming.
        heat._set_navigation_mode("box")
        axis_pt = QtCore.QPointF(vb_rect.left() - 12.0, vb_rect.center().y())
        heat._on_pressed(axis_pt)
        heat._on_released(axis_pt)
        self._pump()
        self.assertFalse(heat.can_reset_zoom())
        self.assertIsNone(heat._navigation_mode)
        self.assertFalse(heat_box_btn.isChecked())

        # Valid drag > 4 px zooms and STILL auto-releases Box mode.
        heat._set_navigation_mode("box")
        p1 = QtCore.QPointF(vb_rect.left() + vb_rect.width() * 0.25,
                            vb_rect.top() + vb_rect.height() * 0.25)
        p2 = QtCore.QPointF(vb_rect.left() + vb_rect.width() * 0.70,
                            vb_rect.top() + vb_rect.height() * 0.70)
        heat._on_pressed(p1)
        heat._on_dragged(p2)
        heat._on_released(p2)
        self._pump()
        self.assertTrue(heat.can_reset_zoom())
        self.assertIsNone(heat._navigation_mode)
        self.assertFalse(heat_box_btn.isChecked())
        self.assertNotEqual(tuple(tuple(a) for a in heat.view_box.viewRange()), base_limits)

    def test_heatmap_drag_mode_persists_until_toggled_or_esc(self):
        heat = self.win.heat_panel
        heat_drag_btn = self.win.findChild(QtWidgets.QAbstractButton, "heat_drag_btn")
        self.assertIsNotNone(heat_drag_btn)

        # Zoom in first so pan has room to move.
        vb_rect = heat.view_box.sceneBoundingRect()
        heat._zoom_to(((460.0, 620.0), (0.0, 50.0)))
        heat._set_navigation_mode("drag")
        self.assertTrue(heat_drag_btn.isChecked())
        center = vb_rect.center()
        heat._start_navigation(center)
        heat._navigate(QtCore.QPointF(center.x() + 20.0, center.y() - 10.0), finished=True)
        self._pump()
        # Drag stays persistent after finishing one pan!
        self.assertEqual(heat._navigation_mode, "drag")
        self.assertTrue(heat_drag_btn.isChecked())

        # Esc cancels drag FIRST without resetting zoom.
        from ta_analyzer.ui_qt import menus_shortcuts

        ev_esc = QtGui.QKeyEvent(
            QtCore.QEvent.KeyPress, QtCore.Qt.Key_Escape, QtCore.Qt.NoModifier)
        self.assertTrue(menus_shortcuts.handle_key_press(self.win, ev_esc, watched=heat.plot))
        self.assertIsNone(heat._navigation_mode)
        self.assertFalse(heat_drag_btn.isChecked())
        self.assertTrue(heat.can_reset_zoom())

        # Second Esc resets heatmap zoom.
        ev_esc2 = QtGui.QKeyEvent(
            QtCore.QEvent.KeyPress, QtCore.Qt.Key_Escape, QtCore.Qt.NoModifier)
        self.assertTrue(menus_shortcuts.handle_key_press(self.win, ev_esc2, watched=heat.plot))
        self.assertFalse(heat.can_reset_zoom())

    def test_heatmap_blank_click_and_double_click_preserve_crosshair(self):
        heat = self.win.heat_panel
        self.win.select_nearest(540.0, 10.0)
        self._pump()
        orig_wl = self.win.data.wl_idx
        orig_t = self.win.data.t_idx
        vb_rect = heat.view_box.sceneBoundingRect()
        blank = QtCore.QPointF(vb_rect.left() + vb_rect.width() * 0.85,
                               vb_rect.top() + vb_rect.height() * 0.80)
        self.assertIsNone(heat._hover_zone(blank))

        # Blank-space single click must NOT shift crosshair.
        heat.plot.clicked.emit(blank)
        self._pump()
        self.assertEqual((self.win.data.wl_idx, self.win.data.t_idx), (orig_wl, orig_t))

        # Zoom in and double-click blank space -> reset zoom WITHOUT shifting crosshair.
        heat._zoom_to(((470.0, 610.0), (0.0, 40.0)))
        self.assertTrue(heat.can_reset_zoom())
        heat._on_axis_double_click(blank)
        self._pump()
        self.assertFalse(heat.can_reset_zoom())
        self.assertEqual((self.win.data.wl_idx, self.win.data.t_idx), (orig_wl, orig_t))

        # Press + release + double-click 5 px from the vertical guide on a zoomed HeatPanel
        # must reset zoom AND preserve (wl_idx, t_idx).
        heat._zoom_to(((470.0, 610.0), (0.0, 40.0)))
        self._pump()
        self.assertTrue(heat.can_reset_zoom())
        vline_scene = heat.view_box.mapViewToScene(
            QtCore.QPointF(float(heat.vline_wl.value()), 0.0))
        near_guide_scene = QtCore.QPointF(
            vline_scene.x() + 5.0,
            vb_rect.top() + vb_rect.height() * 0.15,
        )
        vp_pos = QtCore.QPointF(heat.plot.mapFromScene(near_guide_scene))
        global_pos = QtCore.QPointF(heat.plot.viewport().mapToGlobal(vp_pos.toPoint()))
        press_ev = QtGui.QMouseEvent(
            QtCore.QEvent.MouseButtonPress, vp_pos, global_pos,
            QtCore.Qt.LeftButton, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
        rel_ev = QtGui.QMouseEvent(
            QtCore.QEvent.MouseButtonRelease, vp_pos, global_pos,
            QtCore.Qt.LeftButton, QtCore.Qt.NoButton, QtCore.Qt.NoModifier)
        dbl_ev = QtGui.QMouseEvent(
            QtCore.QEvent.MouseButtonDblClick, vp_pos, global_pos,
            QtCore.Qt.LeftButton, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
        rel_ev2 = QtGui.QMouseEvent(
            QtCore.QEvent.MouseButtonRelease, vp_pos, global_pos,
            QtCore.Qt.LeftButton, QtCore.Qt.NoButton, QtCore.Qt.NoModifier)
        QtCore.QCoreApplication.sendEvent(heat.plot.viewport(), press_ev)
        QtCore.QCoreApplication.sendEvent(heat.plot.viewport(), rel_ev)
        QtCore.QCoreApplication.sendEvent(heat.plot.viewport(), dbl_ev)
        QtCore.QCoreApplication.sendEvent(heat.plot.viewport(), rel_ev2)
        self._pump()
        self.assertFalse(heat.can_reset_zoom())
        self.assertEqual((self.win.data.wl_idx, self.win.data.t_idx), (orig_wl, orig_t))

    def test_profile_box_zoom_auto_release_and_double_click_reset_preserves_pick(self):
        for which, panel, attr in (
            ("tr", self.win.tr_panel, "tr_box_zoom"),
            ("bl", self.win.bl_panel, "bl_box_zoom"),
        ):
            box_btn = self.win.findChild(QtWidgets.QAbstractButton, f"{which}_box_btn")
            self.assertIsNotNone(box_btn)

            # Exact 4 px drag in Box mode disarms box without zooming.
            box_btn.click()
            self._pump()
            self.assertTrue(getattr(self.win, attr))
            vb_rect = panel.view_box.sceneBoundingRect()
            p0 = vb_rect.center()
            p4 = QtCore.QPointF(p0.x() + 4.0, p0.y() + 4.0)
            panel._on_pressed(p0)
            panel._on_dragged(p4)
            panel._on_released(p4)
            self._pump()
            self.assertFalse(panel.is_box_zoom())
            self.assertFalse(getattr(self.win, attr))
            self.assertFalse(box_btn.isChecked())
            self.assertFalse(self.win.can_reset_profile_zoom(which))

            # Exact 5 px drag zooms & auto-releases box mode.
            box_btn.click()
            self._pump()
            p5 = QtCore.QPointF(p0.x() + 5.0, p0.y() + 5.0)
            panel._on_pressed(p0)
            panel._on_dragged(p5)
            panel._on_released(p5)
            self._pump()
            self.assertFalse(panel.is_box_zoom())
            self.assertFalse(box_btn.isChecked())
            self.assertTrue(self.win.can_reset_profile_zoom(which))
            self.win.reset_profile_zoom(which)
            self._pump()

            # Axis-band click in Box mode disarms box without zooming or picking.
            before_axis = (self.win.data.wl_idx, self.win.data.t_idx,
                           self.win.data.tr_wl_idx, self.win.data.tr_t_idx)
            box_btn.click()
            self._pump()
            axis_pt = QtCore.QPointF(vb_rect.left() - 12.0, vb_rect.center().y())
            panel._on_pressed(axis_pt)
            panel._on_released(axis_pt)
            self._pump()
            self.assertFalse(panel.is_box_zoom())
            self.assertFalse(getattr(self.win, attr))
            self.assertFalse(box_btn.isChecked())
            self.assertEqual(
                (self.win.data.wl_idx, self.win.data.t_idx,
                 self.win.data.tr_wl_idx, self.win.data.tr_t_idx),
                before_axis,
            )
            self.win.reset_profile_zoom(which)
            self._pump()

            # Real drag box zooms & auto-releases box mode.
            box_btn.click()
            self._pump()
            p1 = QtCore.QPointF(vb_rect.left() + vb_rect.width() * 0.25,
                                vb_rect.top() + vb_rect.height() * 0.25)
            p2 = QtCore.QPointF(vb_rect.left() + vb_rect.width() * 0.70,
                                vb_rect.top() + vb_rect.height() * 0.70)
            panel._begin_box(p1)
            panel._update_box(p2)
            panel._finish_box(p2)
            self._pump()
            self.assertFalse(panel.is_box_zoom())
            self.assertFalse(box_btn.isChecked())
            self.assertTrue(self.win.can_reset_profile_zoom(which))

            # Record current selection, simulate first press shifting index, then double-click reset.
            before = (self.win.data.wl_idx, self.win.data.t_idx,
                      self.win.data.tr_wl_idx, self.win.data.tr_t_idx)
            panel.plot._press_seq += 1
            panel.before_pick.emit(panel.plot._press_seq)
            # Emulate first press accidentally changing selection index before double-click arrives.
            if which == "tr":
                self.win.data.t_idx = (before[1] + 5) % len(self.win.data.dataset.times)
                self.win.data.tr_t_idx = self.win.data.t_idx
            else:
                self.win.data.wl_idx = (before[0] + 5) % len(self.win.data.dataset.wavelengths)
                self.win.data.tr_wl_idx = self.win.data.wl_idx
            panel._on_axis_double_click(
                QtCore.QPointF(vb_rect.left() + vb_rect.width() * 0.25, vb_rect.center().y())
            )
            self._pump()

            self.assertFalse(self.win.can_reset_profile_zoom(which))
            after = (self.win.data.wl_idx, self.win.data.t_idx,
                     self.win.data.tr_wl_idx, self.win.data.tr_t_idx)
            self.assertEqual(after, before)
            if which == "tr":
                self.assertTrue(self.win.ranges.auto_lock_tr)
                self.assertFalse(self.win.ranges.lock_all_tr)
            else:
                self.assertTrue(self.win.ranges.auto_lock_bl)
                self.assertFalse(self.win.ranges.lock_all_bl)

    def test_reset_focused_profile_preserves_manual_heat_zoom(self):
        heat = self.win.heat_panel
        tr = self.win.tr_panel
        manual_heat = ((470.0, 610.0), (0.0, 40.0))

        # 1. Y-only zoom on TR + manual Heat zoom -> Esc on focused TR resets TR, preserves Heat zoom.
        heat._zoom_to(manual_heat)
        self.win.ranges.auto_lock_tr = False
        self.win.ranges.tr_ylim = (-1.0, 1.0)
        self.win.redraw_tr()
        tr.plot.setFocus()
        self._pump()
        ev_esc = QtGui.QKeyEvent(
            QtCore.QEvent.KeyPress, QtCore.Qt.Key_Escape, QtCore.Qt.NoModifier)
        QtCore.QCoreApplication.sendEvent(tr.plot, ev_esc)
        self._pump()
        self.assertTrue(ev_esc.isAccepted())
        self.assertFalse(self.win.can_reset_profile_zoom("tr"))
        self.assertTrue(heat.can_reset_zoom())
        self.assertEqual(heat._zoom_limits, manual_heat)

        # 2. X+Y zoom on TR, then manual Heat zoom -> TR double-click resets TR, preserves Heat zoom.
        self.win._apply_box_zoom("tr", 1.0, 25.0, -2.0, 2.0)
        heat._zoom_to(manual_heat)
        self._pump()
        tr_rect = tr.view_box.sceneBoundingRect()
        tr._on_axis_double_click(tr_rect.center())
        self._pump()
        self.assertFalse(self.win.can_reset_profile_zoom("tr"))
        self.assertTrue(heat.can_reset_zoom())
        self.assertEqual(heat._zoom_limits, manual_heat)
        xr, yr = heat.view_box.viewRange()
        self.assertAlmostEqual(xr[0], manual_heat[0][0], places=6)
        self.assertAlmostEqual(xr[1], manual_heat[0][1], places=6)
        self.assertAlmostEqual(yr[0], manual_heat[1][0], places=6)
        self.assertAlmostEqual(yr[1], manual_heat[1][1], places=6)

        # 3. X+Y zoom on TR, then manual Heat zoom -> Esc on focused TR resets TR, preserves Heat zoom.
        self.win._apply_box_zoom("tr", 1.0, 25.0, -2.0, 2.0)
        heat._zoom_to(manual_heat)
        tr.plot.setFocus()
        self._pump()
        ev_esc2 = QtGui.QKeyEvent(
            QtCore.QEvent.KeyPress, QtCore.Qt.Key_Escape, QtCore.Qt.NoModifier)
        QtCore.QCoreApplication.sendEvent(tr.plot, ev_esc2)
        self._pump()
        self.assertTrue(ev_esc2.isAccepted())
        self.assertFalse(self.win.can_reset_profile_zoom("tr"))
        self.assertTrue(heat.can_reset_zoom())
        self.assertEqual(heat._zoom_limits, manual_heat)

    def test_wheel_zoom_heatmap_and_profiles_anchor_and_modifiers(self):
        heat = self.win.heat_panel
        vb_rect = heat.view_box.sceneBoundingRect()
        anchor_scene = QtCore.QPointF(vb_rect.left() + vb_rect.width() * 0.35,
                                      vb_rect.top() + vb_rect.height() * 0.65)
        anchor_view = heat.view_box.mapSceneToView(anchor_scene)
        xr0, yr0 = heat.view_box.viewRange()
        alpha_x0 = (anchor_view.x() - xr0[0]) / (xr0[1] - xr0[0])
        alpha_y0 = (anchor_view.y() - yr0[0]) / (yr0[1] - yr0[0])

        # Normal wheel inside plot zooms both axes keeping anchor fraction fixed.
        heat._on_wheel_zoom(anchor_scene, steps=2.0, modifiers=QtCore.Qt.NoModifier)
        self._pump()
        xr1, yr1 = heat.view_box.viewRange()
        self.assertLess(xr1[1] - xr1[0], xr0[1] - xr0[0])
        self.assertLess(yr1[1] - yr1[0], yr0[1] - yr0[0])
        self.assertAlmostEqual((anchor_view.x() - xr1[0]) / (xr1[1] - xr1[0]), alpha_x0, places=5)
        self.assertAlmostEqual((anchor_view.y() - yr1[0]) / (yr1[1] - yr1[0]), alpha_y0, places=5)

        # Shift+Wheel scales X only; Y remains untouched.
        heat._on_wheel_zoom(anchor_scene, steps=1.0, modifiers=QtCore.Qt.ShiftModifier)
        xr2, yr2 = heat.view_box.viewRange()
        self.assertLess(xr2[1] - xr2[0], xr1[1] - xr1[0])
        self.assertAlmostEqual(yr2[0], yr1[0], places=6)
        self.assertAlmostEqual(yr2[1], yr1[1], places=6)

        # Ctrl+Wheel scales Y only; X remains untouched.
        heat._on_wheel_zoom(anchor_scene, steps=1.0, modifiers=QtCore.Qt.ControlModifier)
        xr3, yr3 = heat.view_box.viewRange()
        self.assertAlmostEqual(xr3[0], xr2[0], places=6)
        self.assertAlmostEqual(xr3[1], xr2[1], places=6)
        self.assertLess(yr3[1] - yr3[0], yr2[1] - yr2[0])

        # Wheel on TR profile disarms Y Cur and keeps log-time lower bound > 0.
        self.win.view.tr_scale = "log"
        self.win.redraw_tr()
        self._pump()
        tr = self.win.tr_panel
        tr_rect = tr.view_box.sceneBoundingRect()
        tr._on_wheel_zoom(tr_rect.center(), steps=2.0, modifiers=QtCore.Qt.NoModifier)
        self._pump()
        self.assertIsNotNone(self.win.ranges.tr_xlim)
        self.assertGreater(self.win.ranges.tr_xlim[0], 0.0)
        self.assertFalse(self.win.ranges.auto_lock_tr)


@unittest.skipUnless(_QT_AVAILABLE, _QT_SKIP_REASON)
class OffscreenStage1Topic2Tests(_OffscreenAppMixin, unittest.TestCase):
    """Topic 2: Keyboard scanning, Delete, Dirty guard, MRU Recent, .tas Drop, Shortcuts."""

    def setUp(self):
        self._boot_app(load_example=True)

    def test_arrow_scanning_stepping_clamping_and_text_focus_guard(self):
        from ta_analyzer.ui_qt import menus_shortcuts

        ds = self.win.data.dataset
        self.win.data.t_idx = 2
        self.win.data.wl_idx = 3
        self.win._update_selection_views()

        # Left/Right control wavelength axis; Shift steps by 5.
        ev_right = QtGui.QKeyEvent(
            QtCore.QEvent.KeyPress, QtCore.Qt.Key_Right, QtCore.Qt.NoModifier)
        self.assertTrue(menus_shortcuts.handle_key_press(self.win, ev_right, watched=self.win.heat_panel.plot))
        self.assertEqual(self.win.data.wl_idx, 4)
        self.assertEqual(self.win.data.t_idx, 2)

        ev_shift_right = QtGui.QKeyEvent(
            QtCore.QEvent.KeyPress, QtCore.Qt.Key_Right, QtCore.Qt.ShiftModifier)
        self.assertTrue(menus_shortcuts.handle_key_press(self.win, ev_shift_right, watched=self.win.heat_panel.plot))
        self.assertEqual(self.win.data.wl_idx, min(9, len(ds.wavelengths) - 1))

        # Clamp wavelength at lower bound with Shift+Left.
        self.win.data.wl_idx = 1
        ev_shift_left = QtGui.QKeyEvent(
            QtCore.QEvent.KeyPress, QtCore.Qt.Key_Left, QtCore.Qt.ShiftModifier)
        menus_shortcuts.handle_key_press(self.win, ev_shift_left, watched=self.win.heat_panel.plot)
        self.assertEqual(self.win.data.wl_idx, 0)

        # Up/Down control time axis; Shift steps by 5 and clamps at lower bound.
        ev_up = QtGui.QKeyEvent(
            QtCore.QEvent.KeyPress, QtCore.Qt.Key_Up, QtCore.Qt.NoModifier)
        self.assertTrue(menus_shortcuts.handle_key_press(self.win, ev_up, watched=self.win.heat_panel.plot))
        self.assertEqual(self.win.data.t_idx, 3)

        ev_shift_up = QtGui.QKeyEvent(
            QtCore.QEvent.KeyPress, QtCore.Qt.Key_Up, QtCore.Qt.ShiftModifier)
        self.assertTrue(menus_shortcuts.handle_key_press(self.win, ev_shift_up, watched=self.win.heat_panel.plot))
        self.assertEqual(self.win.data.t_idx, min(8, len(ds.times) - 1))

        self.win.data.t_idx = 1
        ev_shift_down = QtGui.QKeyEvent(
            QtCore.QEvent.KeyPress, QtCore.Qt.Key_Down, QtCore.Qt.ShiftModifier)
        menus_shortcuts.handle_key_press(self.win, ev_shift_down, watched=self.win.heat_panel.plot)
        self.assertEqual(self.win.data.t_idx, 0)

        # Repeat scan sets _key_scanning and release flushes cleanly.
        ev_up_rep = QtGui.QKeyEvent(
            QtCore.QEvent.KeyPress, QtCore.Qt.Key_Up, QtCore.Qt.NoModifier, autorep=True)
        menus_shortcuts.handle_key_press(self.win, ev_up_rep, watched=self.win.heat_panel.plot)
        self.assertTrue(self.win._key_scanning)
        ev_up_rel = QtGui.QKeyEvent(
            QtCore.QEvent.KeyRelease, QtCore.Qt.Key_Up, QtCore.Qt.NoModifier, autorep=False)
        self.assertTrue(menus_shortcuts.handle_key_release(self.win, ev_up_rel, watched=self.win.heat_panel.plot))
        self.assertFalse(self.win._key_scanning)

        # Focused text input blocks arrow key scanning.
        wl_edit = self.win.tr_panel.sel_entry
        wl_edit.setFocus()
        self._pump()
        with mock.patch.object(QtWidgets.QApplication, "focusWidget", return_value=wl_edit):
            self.assertTrue(menus_shortcuts.is_text_input_focused())
            wl_before = self.win.data.wl_idx
            t_before = self.win.data.t_idx
            ev_right2 = QtGui.QKeyEvent(
                QtCore.QEvent.KeyPress, QtCore.Qt.Key_Right, QtCore.Qt.NoModifier)
            self.assertFalse(menus_shortcuts.handle_key_press(self.win, ev_right2, watched=wl_edit))
            self.assertEqual(self.win.data.wl_idx, wl_before)
            self.assertEqual(self.win.data.t_idx, t_before)

    def test_consecutive_key_events_and_independent_tr_stepping(self):
        heat = self.win.heat_panel
        self.win.data.t_idx = 0
        self.win.data.wl_idx = 0
        self.win._update_selection_views()
        self.win.tr_panel.sel_entry.clearFocus()

        with mock.patch.object(QtWidgets.QApplication, "focusWidget", return_value=heat.plot):
            with mock.patch.object(
                self.win, "_finish_interaction", wraps=self.win._finish_interaction
            ) as spy_finish:
                for _ in range(5):
                    ev = QtGui.QKeyEvent(
                        QtCore.QEvent.KeyPress, QtCore.Qt.Key_Up,
                        QtCore.Qt.NoModifier, autorep=False)
                    self.assertTrue(QtCore.QCoreApplication.sendEvent(heat.plot, ev))
                self.assertEqual(self.win.data.t_idx, 5)

                for _ in range(5):
                    ev_rep = QtGui.QKeyEvent(
                        QtCore.QEvent.KeyPress, QtCore.Qt.Key_Up,
                        QtCore.Qt.NoModifier, autorep=True)
                    self.assertTrue(QtCore.QCoreApplication.sendEvent(heat.plot, ev_rep))
                self.assertEqual(self.win.data.t_idx, 10)
                self.assertTrue(self.win._key_scanning)

                ev_rel = QtGui.QKeyEvent(
                    QtCore.QEvent.KeyRelease, QtCore.Qt.Key_Up,
                    QtCore.Qt.NoModifier, autorep=False)
                self.assertTrue(QtCore.QCoreApplication.sendEvent(heat.plot, ev_rel))
                self.assertFalse(self.win._key_scanning)
                self.assertEqual(spy_finish.call_count, 1)

        # Independently bind TR to files[0] while current dataset is files[1].
        self.win.open_project(BGSUB_RECIPE, show_notes=False)
        self._pump()
        files = self.win.data.files
        self.assertEqual(len(files), 2)
        self.win.set_current(1)
        self.win.data.tr_dataset = files[0]
        self.win.data.tr_wl_idx = 2
        self.win.data.wl_idx = 4
        self.win._update_selection_views()

        # Left/Right on independently bound TR steps only TR wavelength.
        with mock.patch.object(
            QtWidgets.QApplication, "focusWidget", return_value=self.win.tr_panel.plot
        ):
            ev_right = QtGui.QKeyEvent(
                QtCore.QEvent.KeyPress, QtCore.Qt.Key_Right, QtCore.Qt.NoModifier)
            self.assertTrue(QtCore.QCoreApplication.sendEvent(self.win.tr_panel.plot, ev_right))
        self.assertEqual(self.win.data.tr_wl_idx, 3)
        self.assertEqual(self.win.data.wl_idx, 4)
        self.assertIs(self.win.data.tr_dataset, files[0])

        # Left/Right outside TR steps main wavelength and jointly re-pins TR.
        with mock.patch.object(
            QtWidgets.QApplication, "focusWidget", return_value=heat.plot
        ):
            ev_right2 = QtGui.QKeyEvent(
                QtCore.QEvent.KeyPress, QtCore.Qt.Key_Right, QtCore.Qt.NoModifier)
            self.assertTrue(QtCore.QCoreApplication.sendEvent(heat.plot, ev_right2))
        self.assertEqual(self.win.data.wl_idx, 5)
        self.assertIs(self.win.data.tr_dataset, files[1])
        self.assertEqual(self.win.data.tr_wl_idx, self.win.data.wl_idx)

    def test_dirty_state_undo_clear_save_open_and_close_guard(self):
        self.assertFalse(self.win.is_workspace_dirty())
        self.assertNotIn("*", self.win.windowTitle())

        # Browsing CSV selection leaves workspace clean.
        self.win.data.t_idx = min(5, len(self.win.data.dataset.times) - 1)
        self.win._update_selection_views()
        self.assertFalse(self.win.is_workspace_dirty())

        # Retaining a curve marks workspace dirty and adds '*'.
        self.win.retain_kinetics()
        self._pump()
        self.assertTrue(self.win.is_workspace_dirty())
        self.assertTrue(self.win.windowTitle().endswith(" *"))

        # Undoing back to clean clears dirty flag & '*'.
        self.win.undo_workspace()
        self._pump()
        self.assertFalse(self.win.is_workspace_dirty())
        self.assertFalse(self.win.windowTitle().endswith(" *"))

        # Fit record add/remove updates dirty state and window title '*'.
        self.win._add_kinetics_fits([{"id": "fit-1", "overlay": False, "source": {}}])
        self._pump()
        self.assertTrue(self.win.is_workspace_dirty())
        self.assertTrue(self.win.windowTitle().endswith(" *"))
        self.win._remove_kinetics_fit("fit-1")
        self._pump()
        self.assertFalse(self.win.is_workspace_dirty())
        self.assertFalse(self.win.windowTitle().endswith(" *"))

        # Dirty state blocks closeEvent when user clicks Cancel, and aborts close when Save is cancelled.
        self.win.retain_spectrum()
        self.assertTrue(self.win.is_workspace_dirty())
        st_cancel = _schedule_unsaved_dialog_click(self.win, QtWidgets.QMessageBox.RejectRole)
        ev = QtGui.QCloseEvent()
        self.win.closeEvent(ev)
        self.assertTrue(st_cancel["clicked"])
        self.assertFalse(ev.isAccepted())

        st_save_fail = _schedule_unsaved_dialog_click(self.win, QtWidgets.QMessageBox.AcceptRole)
        with mock.patch.object(self.win, "save_project", return_value=None):
            ev2 = QtGui.QCloseEvent()
            self.win.closeEvent(ev2)
            self.assertTrue(st_save_fail["clicked"])
            self.assertFalse(ev2.isAccepted())

        st_discard = _schedule_unsaved_dialog_click(self.win, QtWidgets.QMessageBox.DestructiveRole)
        ev3 = QtGui.QCloseEvent()
        self.win.closeEvent(ev3)
        self.assertTrue(st_discard["clicked"])
        self.assertTrue(ev3.isAccepted())

        # Save .tas & reopen .tas -> clean workspace!
        tas_path = os.path.join(self._tmp_dir.name, "session.tas")
        saved = self.win.save_project(tas_path)
        self.assertEqual(os.path.abspath(saved), os.path.abspath(tas_path))
        self.assertFalse(self.win.is_workspace_dirty())
        opened = self.win.open_project(tas_path, show_notes=False)
        self.assertIsNotNone(opened)
        self.assertFalse(self.win.is_workspace_dirty())

        # Retain a spectrum, then reopen the SAME .tas path with show_notes=True choosing Save:
        # newly saved JSON must be read back with the retained spectrum intact and clean state.
        self.win.data.t_idx = min(2, len(self.win.data.dataset.times) - 1)
        self.win.retain_spectrum()
        self.assertEqual(len(self.win.retained.spectra), 2)
        self.assertTrue(self.win.is_workspace_dirty())
        st_reopen_save = _schedule_unsaved_dialog_click(self.win, QtWidgets.QMessageBox.AcceptRole)
        reopened_same = self.win.open_project(tas_path, show_notes=True)
        self.assertTrue(st_reopen_save["clicked"])
        self.assertIsNotNone(reopened_same)
        self.assertEqual(len(self.win.retained.spectra), 2)
        self.assertFalse(self.win.is_workspace_dirty())

        # Opening a saved 2-dataset project and switching dataset marks workspace dirty + '*'.
        self.win.open_project(BGSUB_RECIPE, show_notes=False)
        self._pump()
        self.assertFalse(self.win.is_workspace_dirty())
        self.win.set_current(0)
        self._pump()
        self.assertTrue(self.win.is_workspace_dirty())
        self.assertTrue(self.win.windowTitle().endswith(" *"))

        # With TR independently bound in a saved project, a real Qt Right event marks dirty + '*'.
        self.win.open_project(BGSUB_RECIPE, show_notes=False)
        self._pump()
        self.win.data.tr_dataset = self.win.data.files[0]
        self.win.data.tr_wl_idx = 2
        self.win._mark_workspace_clean()
        self.assertFalse(self.win.is_workspace_dirty())
        self.assertFalse(self.win.windowTitle().endswith(" *"))
        self.win.tr_panel.plot.setFocus()
        self._pump()
        ev_right = QtGui.QKeyEvent(
            QtCore.QEvent.KeyPress, QtCore.Qt.Key_Right, QtCore.Qt.NoModifier)
        QtCore.QCoreApplication.sendEvent(self.win.tr_panel.plot, ev_right)
        self._pump()
        self.assertTrue(ev_right.isAccepted())
        self.assertTrue(self.win.is_workspace_dirty())
        self.assertTrue(self.win.windowTitle().endswith(" *"))

    def test_tas_drag_and_drop_single_and_multiple(self):
        mime = QtCore.QMimeData()
        mime.setUrls([
            QtCore.QUrl.fromLocalFile(BGSUB_RECIPE),
            QtCore.QUrl.fromLocalFile(os.path.join(self._tmp_dir.name, "second.tas")),
        ])
        pos = QtCore.QPointF(self.win.rect().center())
        drag_ev = QtGui.QDragEnterEvent(
            pos.toPoint(), QtCore.Qt.CopyAction, mime,
            QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
        self.win.dragEnterEvent(drag_ev)
        self.assertTrue(drag_ev.isAccepted())

        drop_ev = QtGui.QDropEvent(
            pos, QtCore.Qt.CopyAction, mime,
            QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
        with mock.patch.object(self.win, "open_project", return_value={"ok": True}) as mock_open:
            with mock.patch.object(self.win, "show_toast") as mock_toast:
                self.win.dropEvent(drop_ev)
        self.assertTrue(drop_ev.isAccepted())
        mock_open.assert_called_once()
        self.assertEqual(
            os.path.normcase(os.path.abspath(mock_open.call_args.args[0])),
            os.path.normcase(os.path.abspath(BGSUB_RECIPE)),
        )
        mock_toast.assert_called_once()

    def test_recent_menu_populate_missing_cleanup_and_clear(self):
        recent_menu = self.win._recent_menu
        self.assertIsNotNone(recent_menu)
        # load_paths from setUp recorded SYNTHETIC_CSV.
        self.win.open_project(BGSUB_RECIPE, show_notes=False)
        self._pump()

        texts = [act.text() for act in recent_menu.actions() if act.text()]
        self.assertTrue(any("synthetic-ta.csv" in t for t in texts))
        self.assertTrue(any("background-subtraction.tas" in t for t in texts))

        # Missing file cleanup removes entry & warns user.
        missing_path = os.path.join(self._tmp_dir.name, "deleted.csv")
        prefs_mod.add_recent_path(prefs_mod.RECENT_FILES_KEY, missing_path)
        self.win._rebuild_recent_menu()
        from ta_analyzer.ui_qt import menus_shortcuts

        with mock.patch.object(QtWidgets.QMessageBox, "warning") as mock_warn:
            res = menus_shortcuts.open_recent_path(self.win, "file", missing_path)
        self.assertIsNone(res)
        mock_warn.assert_called_once()
        self.assertNotIn(
            os.path.abspath(missing_path),
            prefs_mod.get_recent_list(prefs_mod.RECENT_FILES_KEY),
        )

        # Clear Recent List disables the clear action & empties lists.
        self.win._actions["action_file_clear_recent"].trigger()
        self._pump()
        self.assertFalse(self.win._actions["action_file_clear_recent"].isEnabled())
        self.assertEqual(prefs_mod.get_recent_list(prefs_mod.RECENT_FILES_KEY), [])
        self.assertEqual(prefs_mod.get_recent_list(prefs_mod.RECENT_PROJECTS_KEY), [])

    def test_focus_aware_delete_curves_and_datasets_with_undo(self):
        from ta_analyzer.ui_qt import menus_shortcuts

        # Retain 2 kinetics curves and mark both + Current selected.
        self.win.data.wl_idx = 5
        self.win._update_selection_views()
        self.win.retain_kinetics()
        self.win.data.wl_idx = 12
        self.win._update_selection_views()
        self.win.retain_kinetics()
        self.assertEqual(len(self.win.retained.curves), 2)

        labels = [str(lbl) for _x, _y, lbl in self.win.retained.curves]
        self.win.retained.tr_selected = {CURRENT_CURVE_KEY, labels[0], labels[1]}
        self.win.redraw_tr()
        self._pump()

        self.assertTrue(menus_shortcuts.handle_delete(self.win, watched=self.win.tr_panel.plot))
        self._pump()
        self.assertEqual(len(self.win.retained.curves), 0)

        # Undo restores both deleted curves cleanly.
        self.win.undo_workspace()
        self._pump()
        self.assertEqual(len(self.win.retained.curves), 2)

        # Delete on file_list removes dataset when focused in controls_panel (and runs once).
        file_list = self.win.controls_panel.file_list
        file_list.setCurrentRow(0)
        file_list.setFocus()
        self._pump()
        ev_del = QtGui.QKeyEvent(
            QtCore.QEvent.KeyPress, QtCore.Qt.Key_Delete, QtCore.Qt.NoModifier)
        with mock.patch.object(QtWidgets.QApplication, "focusWidget", return_value=file_list):
            with mock.patch.object(
                QtWidgets.QMessageBox, "question", return_value=QtWidgets.QMessageBox.Yes
            ):
                with mock.patch.object(
                    self.win, "delete_selected_dataset", wraps=self.win.delete_selected_dataset
                ) as spy_del:
                    self.assertTrue(QtCore.QCoreApplication.sendEvent(file_list, ev_del))
                    self.assertEqual(spy_del.call_count, 1)
        self.assertIsNone(self.win.data.dataset)
        self.win.undo_workspace()
        self.assertIsNotNone(self.win.data.dataset)

    def test_shortcuts_uniqueness_and_override_behavior(self):
        # Verify zero ambiguous shortcuts across all actions in QtApp.
        seen_shortcuts = {}
        for name, act in self.win._actions.items():
            for seq in act.shortcuts():
                key = seq.toString(QtGui.QKeySequence.PortableText)
                if not key:
                    continue
                self.assertNotIn(
                    key, seen_shortcuts,
                    f"Duplicate shortcut {key} on {name} and {seen_shortcuts.get(key)}",
                )
                seen_shortcuts[key] = name

        self.assertEqual(seen_shortcuts.get("Ctrl+O"), "action_file_open")
        self.assertEqual(seen_shortcuts.get("Ctrl+Shift+O"), "action_file_open_pipeline")
        self.assertEqual(seen_shortcuts.get("Ctrl+Shift+S"), "action_file_save_pipeline")
        self.assertEqual(seen_shortcuts.get("Ctrl+Alt+S"), "action_file_save_pipeline_as")
        self.assertEqual(seen_shortcuts.get("Ctrl+Z"), "action_pipeline_undo")
        self.assertEqual(seen_shortcuts.get("Ctrl+Y"), "action_pipeline_redo")
        self.assertEqual(seen_shortcuts.get("Ctrl+Shift+Z"), "action_pipeline_redo")
        self.assertEqual(seen_shortcuts.get("Ctrl+X"), "action_retain_retain_kinetics")
        self.assertEqual(seen_shortcuts.get("Ctrl+S"), "action_retain_retain_spectrum")

        # ShortcutOverride yields Ctrl+Z / Ctrl+Y when a text input is focused.
        wl_edit = self.win.tr_panel.sel_entry
        flt = self.win._shortcut_filter
        override_ev = QtGui.QKeyEvent(
            QtCore.QEvent.ShortcutOverride, QtCore.Qt.Key_Z, QtCore.Qt.ControlModifier)
        with mock.patch.object(QtWidgets.QApplication, "focusWidget", return_value=wl_edit):
            accepted = flt.eventFilter(wl_edit, override_ev)
        self.assertTrue(accepted)
        self.assertTrue(override_ev.isAccepted())


@unittest.skipUnless(_QT_AVAILABLE, _QT_SKIP_REASON)
class OffscreenStage1Topic4Tests(_OffscreenAppMixin, unittest.TestCase):
    """Topic 4: Single-popup ColorbarRangeDialog, right-click menu, presets & i18n."""

    def setUp(self):
        self._boot_app(load_example=True)

    def test_colorbar_dialog_validation_chips_negatives_and_undo(self):
        from ta_analyzer.ui_qt.dialogs.colorbar_range import ColorbarRangeDialog

        z_disp = self.win.heat_panel.image_values()
        dlg_prec = ColorbarRangeDialog(self.win, z_disp, 1.0000001, 1.0000002, lang="EN")
        self.addCleanup(dlg_prec.close)
        dlg_prec._accept()
        self.assertEqual(dlg_prec.result(), QtWidgets.QDialog.Accepted)
        self.assertEqual(dlg_prec.result_range(), (1.0000001, 1.0000002, False))

        dlg = ColorbarRangeDialog(self.win, z_disp, -5.0, 10.0, lang="EN")
        self.addCleanup(dlg.close)

        # Negative and scientific notation parse cleanly.
        dlg.min_edit.setText("-1.5e1")
        dlg.max_edit.setText("2.5e1")
        dlg._accept()
        self.assertEqual(dlg.result(), QtWidgets.QDialog.Accepted)
        lo, hi, is_auto = dlg.result_range()
        self.assertAlmostEqual(lo, -15.0)
        self.assertAlmostEqual(hi, 25.0)
        self.assertFalse(is_auto)

        # Invalid text or Min >= Max stays open and shows inline error.
        dlg2 = ColorbarRangeDialog(self.win, z_disp, -5.0, 10.0, lang="EN")
        self.addCleanup(dlg2.close)
        dlg2.min_edit.setText("10.0")
        dlg2.max_edit.setText("5.0")
        dlg2._accept()
        self.assertNotEqual(dlg2.result(), QtWidgets.QDialog.Accepted)
        self.assertTrue(bool(dlg2.error_label.text()))

        dlg2.min_edit.setText("abc")
        dlg2._accept()
        self.assertTrue(bool(dlg2.error_label.text()))

        # Chips fill ±Max, 2%–98%, Auto accurately.
        dlg2.min_edit.setText("-2.0")
        dlg2.max_edit.setText("8.0")
        dlg2.sym_btn.click()
        vals = dlg2.values()
        self.assertAlmostEqual(vals[0], -8.0)
        self.assertAlmostEqual(vals[1], 8.0)

        dlg2.robust_btn.click()
        rob_lo, rob_hi = dlg2.values()
        self.assertLess(rob_lo, rob_hi)
        self.assertFalse(dlg2.is_auto())

        dlg2.auto_btn.click()
        self.assertTrue(dlg2.is_auto())

        # Quick preset methods update levels & support undo.
        sym = self.win.set_colorbar_symmetric()
        self.assertAlmostEqual(sym[0], -sym[1])
        self.assertEqual(self.win.ranges.vmin, sym[0])

        rob_sym = self.win.set_colorbar_symmetric_robust()
        self.assertAlmostEqual(rob_sym[0], -rob_sym[1])

        rob = self.win.set_colorbar_robust()
        self.assertLess(rob[0], rob[1])

        self.win.reset_colorbar_auto()
        self.assertIsNone(self.win.ranges.vmin)
        self.assertIsNone(self.win.ranges.vmax)

        # Undo restores previous manual robust levels.
        self.win.undo_workspace()
        self._pump()
        self.assertAlmostEqual(self.win.ranges.vmin, rob[0])
        self.assertAlmostEqual(self.win.ranges.vmax, rob[1])

    def test_colorbar_right_click_dispatch_and_cmap_switch_en_zh(self):
        heat = self.win.heat_panel
        cb_pos = heat.plot.mapFromScene(heat.colorbar.sceneBoundingRect().center())
        vb_pos = heat.plot.mapFromScene(heat.view_box.sceneBoundingRect().center())

        got_cb = []
        got_plot = []
        heat.colorbar_context_menu_requested.connect(got_cb.append)
        heat.context_menu_requested.connect(got_plot.append)

        with mock.patch.object(QtWidgets.QMenu, "exec", return_value=None):
            with mock.patch.object(QtWidgets.QMenu, "exec_", return_value=None):
                heat._emit_context_menu(cb_pos)
                self.assertEqual(len(got_cb), 1)
                self.assertEqual(len(got_plot), 0)

                heat._emit_context_menu(vb_pos)
                self.assertEqual(len(got_plot), 1)

        # Build colorbar menu in EN & ZH and test colormap submenu action.
        menu_en = self.win._build_colorbar_menu()
        en_texts = [a.text() for a in menu_en.actions() if a.text()]
        self.assertIn(ui_text("EN", "cbar_sym_max"), en_texts)
        self.assertIn(ui_text("EN", "cbar_colormap"), en_texts)
        cmap_menu = menu_en.findChild(QtWidgets.QMenu, "colorbar_cmap_menu")
        self.assertIsNotNone(cmap_menu)
        viridis_act = next(a for a in cmap_menu.actions() if a.text() == "viridis")
        viridis_act.trigger()
        self.assertEqual(self.win.view.cmap_name, "viridis")

        self.win.lang = "ZH"
        self.win._retranslate()
        menu_zh = self.win._build_colorbar_menu()
        zh_texts = [a.text() for a in menu_zh.actions() if a.text()]
        self.assertIn(ui_text("ZH", "cbar_sym_max"), zh_texts)
        self.assertIn(ui_text("ZH", "cbar_edit_range"), zh_texts)
        self.assertIn(ui_text("ZH", "cbar_center_zero"), zh_texts)

    def test_color_center_zero_dialog_panel_menu_undo_and_persistence(self):
        from ta_analyzer.ui_qt import project_io
        from ta_analyzer.ui_qt.dialogs.colorbar_range import ColorbarRangeDialog
        from ta_analyzer.ui_qt.plotting import cell_lut_indices as qt_cell_lut_indices

        # Default color_center_zero is True on startup and after new_project.
        self.assertTrue(self.win.ranges.color_center_zero)
        heat = self.win.heat_panel
        zero_btn = self.win.findChild(QtWidgets.QAbstractButton, "heat_zero_center_btn")
        self.assertIsNotNone(zero_btn)
        self.assertTrue(zero_btn.isChecked())

        # ColorbarRangeDialog inline button + non-blocking one-sided hint.
        z_disp = heat.image_values()
        dlg = ColorbarRangeDialog(self.win, z_disp, -20.0, 5.0, lang="EN", center_zero=True)
        self.addCleanup(dlg.close)
        self.assertTrue(dlg.is_center_zero())
        self.assertFalse(dlg.center_zero_hint.text())

        # One-sided range shows non-blocking hint while still accepting OK.
        dlg.min_edit.setText("1.0")
        dlg.max_edit.setText("5.0")
        self.assertTrue(bool(dlg.center_zero_hint.text()))
        dlg.center_zero_btn.click()
        self.assertFalse(dlg.is_center_zero())
        self.assertFalse(dlg.center_zero_hint.text())
        dlg.center_zero_btn.click()
        self.assertTrue(dlg.is_center_zero())
        self.assertTrue(bool(dlg.center_zero_hint.text()))
        dlg._accept()
        self.assertEqual(dlg.result(), QtWidgets.QDialog.Accepted)
        self.assertEqual(dlg.result_range(), (1.0, 5.0, False))
        self.assertTrue(dlg.is_center_zero())

        # Apply through _edit_color_range + undo (Ctrl+Z).
        def _accept_uncheck(dlg_inst):
            dlg_inst.min_edit.setText("-20.0")
            dlg_inst.max_edit.setText("5.0")
            if dlg_inst.center_zero_btn.isChecked():
                dlg_inst.center_zero_btn.click()
            dlg_inst._accept()
            return QtWidgets.QDialog.Accepted

        with mock.patch.object(ColorbarRangeDialog, "exec", new=_accept_uncheck):
            res = self.win._edit_color_range()
        self.assertEqual(res, (-20.0, 5.0))
        self.assertFalse(self.win.ranges.color_center_zero)
        self.assertFalse(zero_btn.isChecked())
        self.win.undo_workspace()
        self._pump()
        self.assertTrue(self.win.ranges.color_center_zero)
        self.assertTrue(zero_btn.isChecked())

        # Scratch CSV session stays clean when toggling color_center_zero.
        self.win.new_project(confirm=False)
        self.assertTrue(self.win.ranges.color_center_zero)
        asymm_csv = os.path.join(self._tmp_dir.name, "asymm.csv")
        # 3 wavelengths x 3 times; center cell (wl=550, t=2.0) is 0.0 OD, min=-0.02 OD (-20 mOD), max=+0.005 OD (+5 mOD).
        with open(asymm_csv, "w", encoding="utf-8") as handle:
            handle.write("nan,1.0,2.0,3.0\n")
            handle.write("500.0,-0.02,0.001,0.005\n")
            handle.write("550.0,-0.01,0.0,0.002\n")
            handle.write("600.0,-0.005,0.003,0.004\n")
        self.win.load_paths([asymm_csv], show_errors=False)
        self.win.view.heatmap_time_scale = "linear"
        self.win.redraw_heatmap()
        self.win.set_color_levels(-20.0, 5.0)
        self._pump()

        self.assertFalse(self.win.is_workspace_dirty())
        # Verify actual rendered RGBA pixel at z == 0 (center cell) matches TwoSlope midpoint LUT color.
        img_centered = heat.image_item.image.copy()
        py, px = img_centered.shape[0] // 2, img_centered.shape[1] // 2
        expected_mid_idx = int(qt_cell_lut_indices(np.array([0.0]), (-20.0, 5.0), vcenter=0.0)[0])
        expected_lin_idx = int(qt_cell_lut_indices(np.array([0.0]), (-20.0, 5.0), vcenter=None)[0])
        self.assertNotEqual(expected_mid_idx, expected_lin_idx)
        np.testing.assert_array_equal(img_centered[py, px], heat.lut_array()[expected_mid_idx])
        self.assertEqual(heat.colorbar_levels(), (-20.0, 5.0))

        # Toggle via HeatPanel inline button -> updates pixels, colorbar menu action, keeps scratch clean.
        zero_btn.click()
        self._pump()
        self.assertFalse(self.win.ranges.color_center_zero)
        self.assertFalse(self.win.is_workspace_dirty())
        img_linear = heat.image_item.image.copy()
        np.testing.assert_array_equal(img_linear[py, px], heat.lut_array()[expected_lin_idx])
        self.assertFalse(np.array_equal(img_centered[py, px], img_linear[py, px]))

        menu = self.win._build_colorbar_menu()
        act_center = menu.findChild(QtGui.QAction, "action_colorbar_center_zero")
        self.assertIsNotNone(act_center)
        self.assertFalse(act_center.isChecked())

        # Toggle back ON and then OFF via right-click menu action; verify both directions!
        act_center.trigger()
        self._pump()
        self.assertTrue(self.win.ranges.color_center_zero)
        self.assertTrue(zero_btn.isChecked())

        menu_on = self.win._build_colorbar_menu()
        act_center_on = menu_on.findChild(QtGui.QAction, "action_colorbar_center_zero")
        self.assertIsNotNone(act_center_on)
        self.assertTrue(act_center_on.isChecked())
        act_center_on.trigger()
        self._pump()
        self.assertFalse(self.win.ranges.color_center_zero)
        self.assertFalse(zero_btn.isChecked())

        # Re-enable and verify extreme asymmetric colorbar (-1, 10000) preserves full LUT & 0 at bar midpoint.
        self.win.set_color_center_zero(True)
        self.win.set_color_levels(-1.0, 10000.0)
        self._pump()
        bar_qimg = heat.colorbar.bar.pixmap().toImage().convertToFormat(
            QtGui.QImage.Format.Format_RGBA8888)
        self.assertEqual(bar_qimg.height(), 256)
        lut = heat.lut_array()
        c_low = bar_qimg.pixelColor(0, 0)
        c_mid = bar_qimg.pixelColor(0, 128)
        c_hi = bar_qimg.pixelColor(0, 255)
        self.assertEqual((c_low.red(), c_low.green(), c_low.blue()),
                         tuple(int(v) for v in lut[0, :3]))
        self.assertEqual((c_mid.red(), c_mid.green(), c_mid.blue()),
                         tuple(int(v) for v in lut[128, :3]))
        self.assertEqual((c_hi.red(), c_hi.green(), c_hi.blue()),
                         tuple(int(v) for v in lut[255, :3]))
        self.assertEqual(tuple(float(v) for v in heat.colorbar.axis.range), (0.0, 1.0))

        # Accepting dialog with ONLY zero-centering toggled preserves automatic (None, None) limits.
        self.win.clear_color_range()
        self.assertIsNone(self.win.ranges.vmin)
        self.assertIsNone(self.win.ranges.vmax)

        def _accept_toggle_only(dlg_inst):
            dlg_inst.center_zero_btn.click()
            dlg_inst._accept()
            return QtWidgets.QDialog.Accepted

        with mock.patch.object(ColorbarRangeDialog, "exec", new=_accept_toggle_only):
            self.win._edit_color_range()
        self.assertIsNone(self.win.ranges.vmin)
        self.assertIsNone(self.win.ranges.vmax)
        self.assertFalse(self.win.ranges.color_center_zero)
        self.win.set_color_center_zero(True)

        self.win.set_language("ZH")
        self.assertEqual(zero_btn.text(), ui_text("ZH", "heat_zero_center_btn"))
        self.win.set_language("EN")
        self.assertEqual(zero_btn.text(), ui_text("EN", "heat_zero_center_btn"))

        # Preserved when switching datasets.
        self.win.set_color_center_zero(False)
        self.win.load_paths([SYNTHETIC_CSV], show_errors=False)
        self.assertFalse(self.win.ranges.color_center_zero)
        self.win.set_current(0)
        self.assertFalse(self.win.ranges.color_center_zero)

        # Saved .tas project round-trip, dirty marking, and undo/redo.
        tas_false = os.path.join(self._tmp_dir.name, "center_false.tas")
        self.win.save_project(tas_false)
        self.assertFalse(self.win.is_workspace_dirty())

        # Toggling in a saved .tas project marks dirty ('*') and supports undo/redo.
        self.win.set_color_center_zero(True)
        self.assertTrue(self.win.is_workspace_dirty())
        self.assertTrue(self.win.windowTitle().endswith(" *"))
        self.win.undo_workspace()
        self.assertFalse(self.win.ranges.color_center_zero)
        self.assertFalse(self.win.is_workspace_dirty())
        self.win.redo_workspace()
        self.assertTrue(self.win.ranges.color_center_zero)
        self.assertTrue(self.win.is_workspace_dirty())

        tas_true = os.path.join(self._tmp_dir.name, "center_true.tas")
        self.win.save_project(tas_true)

        # Reopen False and True projects cleanly.
        self.win.open_project(tas_false, show_notes=False)
        self.assertFalse(self.win.ranges.color_center_zero)
        self.assertFalse(zero_btn.isChecked())
        self.win.open_project(tas_true, show_notes=False)
        self.assertTrue(self.win.ranges.color_center_zero)
        self.assertTrue(zero_btn.isChecked())

        # new_project resets color_center_zero to True.
        self.win.set_color_center_zero(False)
        self.win.new_project(confirm=False)
        self.assertTrue(self.win.ranges.color_center_zero)
        self.assertTrue(zero_btn.isChecked())


class ExportFigsTwoSlopeTests(unittest.TestCase):
    """Matplotlib headless export TwoSlopeNorm and one-sided fallback tests."""

    def test_export_render_heat_two_slope_and_one_sided_fallback(self):
        try:
            from matplotlib.colors import TwoSlopeNorm
            from ta_analyzer.core.data import Dataset
            from ta_analyzer.ui_qt.export_figs import ExportState, render_heat
        except Exception as exc:
            self.skipTest(f"Matplotlib export unavailable: {exc}")

        with tempfile.TemporaryDirectory() as tmp:
            asymm_csv = os.path.join(tmp, "exp_asymm.csv")
            with open(asymm_csv, "w", encoding="utf-8") as handle:
                handle.write("nan,1.0,2.0\n")
                handle.write("500.0,-0.02,0.005\n")
                handle.write("600.0,0.0,0.002\n")
            ds_asymm = Dataset(asymm_csv)

            st_centered = ExportState(
                dataset=ds_asymm, wl_idx=0, t_idx=0,
                vmin=-20.0, vmax=5.0, color_center_zero=True,
            )
            fig1 = render_heat(st_centered)
            norm1 = fig1.axes[0].collections[0].norm
            self.assertIsInstance(norm1, TwoSlopeNorm)
            self.assertEqual(float(norm1.vmin), -20.0)
            self.assertEqual(float(norm1.vcenter), 0.0)
            self.assertEqual(float(norm1.vmax), 5.0)

            st_linear = ExportState(
                dataset=ds_asymm, wl_idx=0, t_idx=0,
                vmin=-20.0, vmax=5.0, color_center_zero=False,
            )
            fig2 = render_heat(st_linear)
            norm2 = fig2.axes[0].collections[0].norm
            self.assertNotIsInstance(norm2, TwoSlopeNorm)

            pos_csv = os.path.join(tmp, "exp_pos.csv")
            with open(pos_csv, "w", encoding="utf-8") as handle:
                handle.write("nan,1.0,2.0\n")
                handle.write("500.0,0.001,0.005\n")
                handle.write("600.0,0.002,0.010\n")
            ds_pos = Dataset(pos_csv)
            st_pos = ExportState(
                dataset=ds_pos, wl_idx=0, t_idx=0,
                vmin=None, vmax=None, color_center_zero=True,
            )
            fig3 = render_heat(st_pos)
            norm3 = fig3.axes[0].collections[0].norm
            self.assertNotIsInstance(norm3, TwoSlopeNorm)

            # One-sided constant dataset (+0.25 mOD -> +0.00025 OD) matches Qt linear range (0.225, 0.275).
            const_csv = os.path.join(tmp, "exp_const.csv")
            with open(const_csv, "w", encoding="utf-8") as handle:
                handle.write("nan,1.0,2.0\n")
                handle.write("500.0,0.00025,0.00025\n")
                handle.write("600.0,0.00025,0.00025\n")
            ds_const = Dataset(const_csv)
            st_const = ExportState(
                dataset=ds_const, wl_idx=0, t_idx=0,
                vmin=None, vmax=None, color_center_zero=True,
            )
            fig4 = render_heat(st_const)
            norm4 = fig4.axes[0].collections[0].norm
            self.assertNotIsInstance(norm4, TwoSlopeNorm)
            self.assertAlmostEqual(float(norm4.vmin), 0.225, places=6)
            self.assertAlmostEqual(float(norm4.vmax), 0.275, places=6)


if __name__ == "__main__":
    unittest.main()
