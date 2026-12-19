import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtGui, QtWidgets

from ta_analyzer.core.data import Dataset
from ta_analyzer.ui_qt import multi_dataset
from ta_analyzer.ui_qt.app import create_app
from ta_analyzer.ui_qt.state import CURRENT_CURVE_KEY


SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "synthetic-ta.csv"


class MultiDatasetTests(unittest.TestCase):
    def setUp(self):
        self.qt, w = create_app(lang="ZH", theme_mode="light")
        self.w = w
        self.addCleanup(self.close_windows)
        w.load_paths([str(SAMPLE)], show_errors=False)
        ds = w.data.dataset
        self.second = Dataset.derived(ds.times + .03, ds.wavelengths + .4,
                                      -ds.data * 3, "low-T.csv")
        w.data.files.append(self.second)
        w._sync_file_list()
        w.show()
        self.qt.processEvents()
        w._on_heat_picked(4, 7)
        w.redraw_all()

    def close_windows(self):
        self.w.new_project(confirm=False)
        self.w.close()
        self.w.deleteLater()
        self.qt.processEvents()

    def test_switch_preserves_limits_and_average_for_both_profiles(self):
        w = self.w
        for k in ("color", "zoom", "tr", "bl", "avg"):
            w._actions["action_view_switch_" + k].setChecked(True)
        w.heat_panel._zoom_to(((510., 555.), (-.12, .83)))
        w.start_avg_band("bl")
        w.bl_panel._avg_region.setRegion((509., 539.))
        def limits():
            return (w.heat_panel.levels(), *w.heat_panel.physical_limits(),
                    w.tr_panel.current_ylim(), w.bl_panel.current_ylim())
        before = limits()
        w.set_current(1)
        self.qt.processEvents()
        np.testing.assert_allclose(limits(), before)
        self.assertEqual(w._avg_band_state["range"], (509., 539.))
        self.assertIs(w._avg_band_state["dataset"], self.second)
        self.assertIsNotNone(w.tr_panel.avg_preview_data())
        w.start_avg_band("tr")
        w.tr_panel._avg_region.setRegion((1., 5.))
        w.set_current(0, keep_tr=True)
        self.assertEqual(w._avg_band_state["range"], (1., 5.))
        self.assertIsNotNone(w.bl_panel.avg_preview_data())
        w.set_language("EN", persist=False)
        self.assertEqual(w._actions["action_view_switch_zoom"].text(), "Heatmap zoom")

    def test_overlay_menu_normalization_and_single_undo(self):
        w = self.w
        menu = w._build_dataset_list_menu(0, [0, 1])
        menu.findChild(QtGui.QAction, "action_ds_overlay_tr_normalized").trigger()
        self.assertEqual(len(w.retained.curves), 2)
        self.assertTrue(w._norm_active("tr"))
        for i, (x, y, key) in enumerate(w.retained.curves):
            np.testing.assert_allclose(y, w.data.files[i].data[4])
            self.assertIn(str(w.data.files[i].wavelengths[4]).rstrip("0").rstrip("."), key)
            self.assertAlmostEqual(np.max(np.abs(w._retained_tr_for_plot()[i][1])), 1.)
            self.assertEqual(w.tr_panel._retained_items[i].opts["pen"].color().name(),
                             w.retained.recipes["tr"][key]["color"])
        w.undo_workspace()
        self.assertFalse(w.retained.curves)
        self.assertFalse(w._norm_active("tr"))
        w.redo_workspace()
        self.assertEqual(len(w.retained.curves), 2)
        self.assertTrue(w._norm_active("tr"))
        with patch.object(w, "_ask_range", return_value=(.5, 5.)):
            menu.findChild(QtGui.QAction, "action_ds_overlay_avg_bl").trigger()
        self.assertEqual(len(w.retained.spectra), 2)
        mask = (self.second.times >= .5) & (self.second.times <= 5.)
        np.testing.assert_allclose(w.retained.spectra[1][1], self.second.data[:, mask].mean(1))
        self.assertTrue(w.retained.spectra[1][2].startswith("low-T"))
        count = multi_dataset.overlay(w, w.data.files, "tr", 500.)
        self.assertEqual(count, 1)
        self.assertIn("low-T", w._toast_text)

    def test_focus_by_legend_identity_and_restore(self):
        w = self.w
        for which in ("bl", "tr"):
            multi_dataset.overlay(w, w.data.files, which, 530 if which == "tr" else 1.)
            panel = getattr(w, which + "_panel")
            first, second = panel._retained_items
            pen = first.opts["pen"]
            legend = panel.legend_widget
            row = legend._rows[first.name()][0]
            row.hover_changed.emit(True)
            self.assertGreater(first.opts["pen"].widthF(), pen.widthF())
            self.assertLess(second.opacity(), 1)
            self.assertLess(panel._current_curve.opacity(), 1)
            row.hover_changed.emit(False)
            self.assertEqual(first.opts["pen"], pen)
            self.assertEqual(second.opacity(), 1.)
            legend._rows[CURRENT_CURVE_KEY][0].hover_changed.emit(True)
            self.assertLess(first.opacity(), 1.)
            legend.hide()
            self.qt.processEvents()
            self.assertEqual(first.opacity(), 1.)

    def test_marker_focus_and_export_colors(self):
        from ta_analyzer.ui_qt.export_figs import ExportState, render_tr

        w = self.w
        w.view.tr_plot_style = "marker"
        multi_dataset.overlay(w, w.data.files, "tr", 530.)
        panel = w.tr_panel
        item = panel._retained_items[0]
        size = item.opts["symbolSize"]
        row = panel.legend_widget._rows[item.name()][0]
        row.hover_changed.emit(True)
        self.assertGreater(item.opts["symbolSize"], size)
        state = ExportState.from_app_state(w.state)
        fig = render_tr(state)
        traces = {line.get_label(): line for line in fig.axes[0].lines}
        for _, _, name in w.retained.curves:
            self.assertEqual(traces[name].get_color(), w.retained.recipes["tr"][name]["color"])
        row.hover_changed.emit(False)
        self.assertEqual(item.opts["symbolSize"], size)

    def test_context_compare_and_average_skip_uncovered_intervals(self):
        from ta_analyzer.ui_qt.dialogs.compare_maps import CompareMapsDialog

        w = self.w
        w._actions["action_view_switch_avg"].setChecked(True)
        w.start_avg_band("bl")
        w.bl_panel._avg_region.setRegion((500., 520.))
        w.set_current(1, keep_tr=True)
        self.assertFalse(w.is_avg_band_active())
        self.assertIsNone(w.tr_panel.avg_preview_data())
        menu = w._build_dataset_list_menu(1, [0, 1])
        menu.findChild(QtGui.QAction, "action_ds_compare_maps").trigger()
        self.qt.processEvents()
        dialog = w.findChild(CompareMapsDialog)
        self.assertIsNotNone(dialog)
        self.assertEqual(dialog.layout_choice.currentText(), "1 × 2")
        dialog.navigation.setCurrentIndex(1)
        self.assertTrue(all(p._navigation_mode == "box" for p in dialog.panels))
        dialog.finish_box()
        self.assertTrue(all(p._navigation_mode is None for p in dialog.panels))
        dialog.close()
        with patch.object(w, "_ask_range", return_value=(500., 520.)):
            menu.findChild(QtGui.QAction, "action_ds_overlay_avg_tr").trigger()
        self.assertEqual(len(w.retained.curves), 1)
        self.assertIn("low-T", w._toast_text)
        first = w.data.files[0]
        np.testing.assert_allclose(w.retained.curves[0][1], first.data[:3].mean(0))
        menu.findChild(QtGui.QAction, "action_ds_overlay_bl").trigger()
        self.assertEqual(len(w.retained.spectra), 2)
        np.testing.assert_allclose(w.retained.spectra[1][1], self.second.data[:, 7])

    def test_switch_preserves_avg_band_by_default_and_reopen_remembers_last_range(self):
        w = self.w
        # Active averaging interval lock is enabled by default for batch work.
        self.assertTrue(w._actions["action_view_switch_avg"].isChecked())
        w.start_avg_band("bl")
        w.bl_panel._avg_region.setRegion((509., 539.))
        self.qt.processEvents()

        # Switching datasets preserves both active state and exact interval.
        w.set_current(1)
        self.qt.processEvents()
        self.assertTrue(w.is_avg_band_active("bl"))
        self.assertEqual(w._avg_band_state["range"], (509., 539.))
        self.assertIs(w._avg_band_state["dataset"], self.second)

        # Canceling and re-opening on another dataset restores the last interval.
        w.cancel_avg_band()
        w.set_current(0)
        self.qt.processEvents()
        w.start_avg_band("bl")
        self.qt.processEvents()
        self.assertEqual(w._avg_band_state["range"], (509., 539.))

        # Opting out cancels the band on switch, while still remembering the last range.
        w._actions["action_view_switch_avg"].setChecked(False)
        w.set_current(1)
        self.qt.processEvents()
        self.assertFalse(w.is_avg_band_active())
        w.start_avg_band("bl")
        self.qt.processEvents()
        self.assertEqual(w._avg_band_state["range"], (509., 539.))

        # Resetting project clears remembered intervals.
        w.new_project(confirm=False)
        self.assertEqual(w._last_avg_range, {})

    def test_switch_preserves_heatmap_color_range_by_default_and_per_quantity(self):
        w = self.w
        self.assertTrue(w._actions["action_view_switch_color"].isChecked())
        w.set_color_levels(-12.0, 8.0)
        self.qt.processEvents()

        # Switching to another absorbance dataset preserves manual colorbar levels.
        w.set_current(1)
        self.qt.processEvents()
        self.assertEqual((w.ranges.vmin, w.ranges.vmax), (-12.0, 8.0))
        self.assertEqual(w.heat_panel.levels(), (-12.0, 8.0))

        # Switching to a dimensionless polarization dataset does not leak mOD limits,
        # and each quantity remembers its own range.
        pol_ds = Dataset.derived(
            self.second.times,
            self.second.wavelengths,
            np.linspace(-0.3, 0.3, self.second.data.size).reshape(self.second.data.shape),
            "pol.csv",
        )
        pol_ds.ratio_label = "P"
        w.data.files.append(pol_ds)
        w._sync_file_list()

        w.set_current(2)
        self.qt.processEvents()
        self.assertIsNone(w.ranges.vmin)
        self.assertIsNone(w.ranges.vmax)
        w.set_color_levels(-0.5, 0.5)
        self.qt.processEvents()

        # Switching units while viewing P still rescales remembered absorbance range.
        from ta_analyzer.io import prefs as prefs_mod
        with patch.object(prefs_mod, "write_prefs"):
            w._on_unit_action("OD")
            self.assertEqual(w._last_color_range[""], (-0.012, 0.008))
            w._on_unit_action("mOD")
            self.assertEqual(w._last_color_range[""], (-12.0, 8.0))

        # Switching back restores each quantity's remembered colorbar range.
        w.set_current(0)
        self.qt.processEvents()
        self.assertEqual((w.ranges.vmin, w.ranges.vmax), (-12.0, 8.0))
        self.assertEqual(w.heat_panel.levels(), (-12.0, 8.0))

        w.set_current(2)
        self.qt.processEvents()
        self.assertEqual((w.ranges.vmin, w.ranges.vmax), (-0.5, 0.5))
        self.assertEqual(w.heat_panel.levels(), (-0.5, 0.5))

        # Unchecking lock resets vmin/vmax to auto on switch.
        w._actions["action_view_switch_color"].setChecked(False)
        w.set_current(0)
        self.qt.processEvents()
        self.assertIsNone(w.ranges.vmin)
        self.assertIsNone(w.ranges.vmax)

        # Resetting project clears remembered color ranges.
        w.new_project(confirm=False)
        self.assertEqual(w._last_color_range, {})

    def test_compare_six_panels_link_both_directions(self):
        w = self.w
        before = w.heat_panel.levels(), w.heat_panel.physical_limits()
        dialog = multi_dataset.compare_maps(w, [0, 1] * 3)
        self.qt.processEvents()
        self.assertEqual(dialog.layout_choice.currentText(), "2 × 3")
        a, b = dialog.panels[:2]
        b.picked.emit(4, 7)
        self.assertEqual(a.crosshair_data()[:2], (w.data.dataset.wavelengths[4], 1.))
        self.assertAlmostEqual(b.crosshair_data()[1], 1.03)
        a.picked.emit(0, 7)
        self.assertEqual(b.crosshair_visible(), (False, False))
        dialog.set_colors(-1., 2., True)
        for scale in ("linear", "linlog", "log"):
            b.scale_changed.emit(scale)
            a._zoom_to(((510, 580), (.3, .6)))
            for p in dialog.panels:
                np.testing.assert_allclose(p.physical_limits(), a.physical_limits())
                self.assertEqual(p.levels(), (-1., 2.))
            b.reset_zoom()
            self.assertFalse(a.can_reset_zoom())
        dialog.close()
        self.assertEqual(before, (w.heat_panel.levels(), w.heat_panel.physical_limits()))

    def test_reopen_keeps_extractions_and_colors(self):
        w = self.w
        w.load_paths([str(SAMPLE)], show_errors=False)
        multi_dataset.overlay(w, [w.data.dataset], "tr", 520.)
        key = w.retained.curves[0][2]
        recipe = w.retained.recipes["tr"][key].copy()
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "overlays.tas")
            w.save_project(path)
            w.new_project(confirm=False)
            w.open_project(path, show_notes=False)
        self.assertEqual(w.retained.recipes["tr"][key], recipe)
        self.assertEqual(w.tr_panel._retained_items[0].opts["pen"].color().name(), recipe["color"])
