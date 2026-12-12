"""Clipboard regressions with local arrays and a mocked clipboard sink."""
import os
import unittest
from unittest.mock import patch

import numpy as np

from ta_analyzer.core import analysis_tables as tables
from ta_analyzer.core.data import Dataset
from ta_analyzer.core.ops.difference import prepare_pair


class TableTests(unittest.TestCase):
    def test_rectangular_and_missing(self):
        table = (["sample", "signal"], [["=a\tb\nc", np.nan], ["b", 2.13e-14]])
        self.assertEqual(tables.tsv(table), "sample\tsignal\n'=a b c\t\nb\t2.13e-14\n")
        self.assertEqual(tables.tsv(table, {1}), "sample\tsignal\nb\t2.13e-14\n")
        self.assertEqual(tables.tsv(table, set()), "")
        self.assertEqual(tables.tsv(None), "")

    def test_unequal_sampling_and_hidden(self):
        rows = [dict(power_uW=p, name="a", node=p, visible=p != 3) for p in (1, 2, 3)]
        record = dict(rows=rows, settings=dict(norm="power"))
        traces = {i: dict(times=np.arange(i)-1., trace=np.full(i, -.001*i)) for i in (1, 2, 3)}
        text = tables.tsv(tables.power_curves(record, traces, "normalized"))
        self.assertEqual(text.splitlines()[1:], ["-1\t-1\t-1\t-1", "\t\t0\t-1"])

    def test_replicates_and_area(self):
        row = dict(power_uW=5, n=2, used=True, mean=-.003, sd=.0002)
        record = dict(rows=[row, row, dict(row, used=False, power_uW=6)],
                      settings=dict(method="area"))
        header, data = tables.tsv(tables.power_table(record, True)).splitlines()
        self.assertIn("mean_mOD_nm", header)
        self.assertEqual(data.split("\t")[:4], ["5", "2", "-3", "0.2"])


class ClipboardDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6 import QtWidgets
        cls.qt = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        from PySide6 import QtWidgets
        from ta_analyzer.ui_qt.plotting import plot_style_spec
        from ta_analyzer.ui_qt.state import AppState
        host = self.host = QtWidgets.QWidget()
        host.lang = "ZH"
        host.theme_mode = "light"
        host.state = AppState()
        host.view, host.data, host.ranges = host.state.view, host.state.data, host.state.ranges
        host._plot_spec = lambda: plot_style_spec(None)
        host._current_selection_values = lambda: (502., 1000.)
        host._current_crosshair_time = lambda: 1000.
        host._ensure_node_id = lambda ds: ds.name
        host._polish_dialog = lambda d: None
        self.addCleanup(host.close)
        sink = patch("ta_analyzer.ui_qt.plot_actions.set_clipboard")
        self.sink = sink.start()
        self.addCleanup(sink.stop)

    def copy(self, dialog, key):
        self.sink.reset_mock()
        dialog.copy_button.choices[key].trigger()
        self.sink.assert_called_once()
        rows = [s.split("\t") for s in self.sink.call_args.args[0].splitlines()]
        self.assertGreater(len(rows), 1)
        self.assertEqual(len(set(map(len, rows))), 1)
        return rows

    def datasets(self, cascade=False):
        from test_multiexciton import inputs
        ds = [Dataset.derived(t, wl, y, f"p_{p:g}uW.csv")
              for p, _, (wl, t, y) in inputs(cascade)]
        self.host.data.dataset = ds[0]
        return ds

    def power_dialog(self, cascade=False):
        from ta_analyzer.ui_qt.dialogs.power_series import PowerDialog
        d = PowerDialog(self.host, self.datasets(cascade))
        self.addCleanup(d.close)
        for key, value in dict(band_lo=500, band_hi=504, window_lo=1000, window_hi=1000,
                               wavelength_nm=510, pump_um=200, hz=1000, sigma=1e-14).items():
            d.fields[key].setText(str(value))
        self.assertTrue(d.refresh(), d.status.text())
        return d

    def test_power_menu_and_shortcut(self):
        from PySide6 import QtCore, QtTest
        d = self.power_dialog()
        self.assertTrue(d.run_fit(), d.status.text())
        for key in ("files", "groups", "spectrum", "kinetics", "normalized", "fit", "parameters"):
            self.copy(d, key)
        kinetics = self.copy(d, "kinetics")
        self.assertEqual(kinetics[-1][0], "1600")
        self.assertEqual(len(kinetics[0]), 10)
        d.results.setCurrentIndex(1)
        d.show()
        table = d.results.table
        table.selectRow(2)
        table.setFocus()
        self.qt.processEvents()
        self.sink.reset_mock()
        QtTest.QTest.keyClick(table, QtCore.Qt.Key_C, QtCore.Qt.ControlModifier)
        self.sink.assert_called_once()
        lines = self.sink.call_args.args[0].splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[1].split("\t")[0], "6")
        d.fields["band_lo"].setText("505")
        self.assertFalse(d.copy_button.copy("files"))

    def test_multiexciton_selection_and_parameters(self):
        d = self.power_dialog().open_multiexciton()
        self.addCleanup(d.close)
        d.fields["mode"].setCurrentIndex(1)
        d.fields["branch"].setCurrentIndex(1)
        for key, val in dict(tail_lo=1100, tail_hi=1600, window_lo=1, window_hi=500, qy=.5).items():
            d.fields[key].setText(str(val))
        self.assertTrue(d.start(synchronous=True), d.status.text())
        d.inspect.setCurrentIndex(1)
        self.assertEqual(self.copy(d, "current")[1][0], "6")
        self.assertEqual(len(self.copy(d, "rows")), 5)
        self.assertEqual(float(self.copy(d, "all")[-1][1]), 1600.)
        params = self.copy(d, "parameters")
        self.assertAlmostEqual(float(params[2][2]), 50., places=5)
        self.assertFalse(d.copy_button.copy("spectra"))
        d.fields["factor"].setText("1.1")
        self.assertFalse(d.copy_button.copy("current"))

    def test_cascade_spectra(self):
        d = self.power_dialog(True).open_multiexciton()
        self.addCleanup(d.close)
        d.fields["mode"].setCurrentIndex(2)
        d.fields["spectral"].setChecked(True)
        self.assertTrue(d.start(synchronous=True), d.status.text())
        d.wavelength.setCurrentIndex(2)
        self.assertEqual(self.copy(d, "current")[1][2], "504")
        self.assertEqual(self.copy(d, "populations")[0][-1], "P_XXX")
        self.assertAlmostEqual(float(self.copy(d, "spectra")[1][2]), -3., places=6)
        self.assertNotIn("estimated_tau_Auger", str(self.copy(d, "parameters")))

    def test_compare(self):
        from ta_analyzer.ui_qt.dialogs.compare_maps import CompareMapsDialog
        d = CompareMapsDialog(self.host, self.datasets()[:2])
        self.addCleanup(d.close)
        for key in ("cursor", "kinetics", "spectrum", "0", "1"):
            self.copy(d, key)
        d.move_cursor(100., 0.)
        self.assertEqual(self.copy(d, "cursor")[1][1:], ["", "", ""])
        self.assertFalse(d.copy_button.copy("kinetics"))

    def test_offscreen_clipboard_roundtrip(self):
        if self.qt.platformName() != "offscreen":
            self.skipTest("Never write to the desktop clipboard in a test")
        from PySide6 import QtWidgets
        from ta_analyzer.ui_qt.dialogs.copy_data import CopyDataButton
        # Use Qt's in-memory clipboard directly, fenced to the offscreen platform.
        button = CopyDataButton(self.host, "EN", lambda key: (
            ["delay_ps", "数据_mOD"], [[-.05, .125], [1., np.nan]]),
            [("test", "测试", "Test")])
        clip = QtWidgets.QApplication.clipboard()
        with patch("ta_analyzer.ui_qt.plot_actions.set_clipboard", side_effect=clip.setText):
            button.choices["test"].trigger()
            expected = "delay_ps\t数据_mOD\n-0.05\t0.125\n1\t\n"
            self.assertEqual(clip.text(), expected)
            self.assertFalse(button.copy("test", set()))
            self.assertEqual(clip.text(), expected)

    def test_difference_and_polarization(self):
        from ta_analyzer.ui_qt.dialogs.difference import ScaledDifferenceDialog
        from ta_analyzer.ui_qt.dialogs.spin_analysis import SpinAnalysisDialog
        wl = np.array([500., 502., 504.])
        time = np.arange(-5., 101.)
        signal = np.exp(-np.maximum(time, 0)/20.)*.4
        ds = [Dataset.derived(time, wl, np.tile(.001*(1+sign*signal), (3, 1)), name)
              for sign, name in [(1, "a"), (-1, "b")]]
        self.host.data.dataset = ds[0]
        d = ScaledDifferenceDialog(self.host, self.host, prepare_pair(*ds), *ds)
        self.addCleanup(d.close)
        self.assertAlmostEqual(float(self.copy(d, "kinetics")[6][-1]), .8)
        self.assertEqual(len(self.copy(d, "spectrum")), 4)
        d.tools.mode.setCurrentIndex(d.tools.mode.findData("circular"))
        d.tools.output.setCurrentIndex(d.tools.output.findData("polarization"))
        self.assertAlmostEqual(float(self.copy(d, "matrix")[1][6]), .4)
        self.assertEqual(len(self.copy(d, "kinetics")[0]), 2)
        a = SpinAnalysisDialog(d)
        self.addCleanup(a.close)
        self.assertAlmostEqual(float(self.copy(a, "current")[6][1]), 1.4)
        a.scope.setCurrentIndex(1)
        self.assertTrue(a.fit_now(), a.footer_status.text())
        self.assertEqual(self.copy(a, "all")[0][0], "wavelength_nm")
        self.assertAlmostEqual(float(self.copy(a, "parameters")[1][4]), 20., places=3)
        self.assertEqual(len(self.copy(a, "residuals")), 4)
