"""Offscreen power series, menu routing, replay and export."""
import csv
import json
import os
import unittest
from unittest.mock import patch

import numpy as np

from ta_analyzer.core.data import Dataset, write_dataset_csv
from test_difference_dialog import _OffscreenAppMixin, _QT_AVAILABLE, _QT_SKIP_REASON


@unittest.skipUnless(_QT_AVAILABLE, _QT_SKIP_REASON)
class PowerDialogTests(_OffscreenAppMixin, unittest.TestCase):
    def setUp(self):
        self._boot_app(lang="ZH", load_example=False)
        self.paths = []
        t = np.array([-5., -2., -1., 0., .5, 1., 2., 5., 10., 20., 50., 100., 300., 700., 1000., 1500.])
        wl = np.arange(485., 548., 1.)
        for i, p in enumerate([50, 1, 5, 10, 20, 100, 200, 5]):
            # Center of a 200 µm radius, 510 nm, 1 kHz beam.
            mu = 2e-14 * 2*p*1e-9/(np.pi*.02**2) * 510e-9/(6.62607015e-34*299792458.)
            y = -.006*(1-np.exp(-mu))*np.exp(-.5*((wl-510)/6)**2)
            profile = (t >= 0)*(1+.05*p*np.exp(-np.maximum(t, 0.)/25))
            ds = Dataset.derived(t, wl, y[:, None]*profile, "sample")
            path = os.path.join(self._tmp_dir.name, f"CdSe_{p}uW_{i}.csv")
            write_dataset_csv(path, ds)
            self.paths.append(path)

    def open(self, lang="ZH"):
        from ta_analyzer.ui_qt.dialogs.power_series import open_power
        self.win.set_language(lang, persist=False)
        self.dialog = open_power(self.win)
        self._pump()
        return self.dialog

    def configure(self, d):
        for key, value in dict(band_lo=510, band_hi=510, window_lo=1000, window_hi=1000,
                               wavelength_nm=510, pump_um=200, hz=1000).items():
            d.fields[key].setText(str(value))
        d.fields["model"].setCurrentIndex(3)
        self.assertTrue(d.run_fit(), d.status.text())
        self.assertAlmostEqual(d.fit["params"][1]/2e-14, 1., places=5)
        self.assertEqual(d.record["rows"][1]["n"], 2)
        self.assertIsNone(d.record["rows"][0]["sd"])
        self.assertEqual(d.results.table.rowCount(), 8)
        self.assertTrue(all(p.listDataItems() for p in d.results.plots))

    def test_import_fit_project_export(self):
        d = self.open()
        with patch("PySide6.QtWidgets.QFileDialog.getOpenFileNames", return_value=(self.paths, "")):
            d.add_files()
        self.configure(d)
        path = os.path.join(self._tmp_dir.name, "series.csv")
        with patch("PySide6.QtWidgets.QFileDialog.getSaveFileName", return_value=(path, "")):
            self.assertTrue(d.export())
        with open(path, encoding="utf-8-sig") as stream:
            meta = json.loads(stream.readline()[2:])
            self.assertEqual(meta["fit"]["model"], "poisson")
            rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows), 8)
            self.assertTrue(float(rows[0]["mean_N"]) > 0)
            self.assertAlmostEqual(float(rows[1]["residual"]), 0., places=8)
        self.assertTrue(d.save())
        d.close()
        self._pump()
        self.win.undo_workspace()
        self.assertEqual(self.win.state.power_series, [])
        self.win.redo_workspace()
        self.assertEqual(len(self.win.state.power_series), 1)
        path = os.path.join(self._tmp_dir.name, "saved.tas")
        self.win.save_project(path)
        self.win.new_project(confirm=False)
        self.assertEqual(self.win.state.power_series, [])
        self.win.open_project(path, show_notes=False)
        d = self.open("EN")
        d.history.setCurrentIndex(1)
        d.restore(1)
        self.assertIsNotNone(d.fit, d.status.text())
        np.testing.assert_allclose(d.fit["params"], meta["fit"]["params"], rtol=1e-8)
        d.delete_record()
        self.assertFalse(self.win.state.power_series)

    def test_menu_and_plot_selection(self):
        from PySide6 import QtCore, QtTest
        from ta_analyzer.ui_qt.dialogs.power_series import PowerDialog
        from ta_analyzer.ui_qt.plotting import linlog_forward
        self.win.load_paths(self.paths, show_errors=False)
        self.win._actions["action_analysis_power_series"].trigger()
        self._pump()
        d = self.dialog = self.win.findChild(PowerDialog)
        self.assertIsNotNone(d)
        self.configure(d)
        plot = d.results.plots[0]
        view = plot.getViewBox()
        point = view.mapViewToScene(QtCore.QPointF(float(linlog_forward([20.])[0]), -1.))
        QtTest.QTest.mouseClick(plot.viewport(), QtCore.Qt.LeftButton,
                               QtCore.Qt.NoModifier, plot.mapFromScene(point))
        self._pump()
        self.assertIsNone(d.fit)
        self.assertEqual(float(d.fields["window_hi"].text()), 20.)
        d.pick("window", 50., True)
        self.assertTrue(d.refresh())
        self.assertEqual(d.record["rows"][0]["actual_ps"], [20., 50.])
        d.fields["time_scale"].setCurrentIndex(1)
        d.refresh()
        np.testing.assert_allclose(plot.listDataItems()[0].xData, self.win.data.files[0].times)
        d.close()
        self._pump()
        menu = self.win._build_dataset_list_menu(0, [0, 2])
        next(a for a in menu.actions() if a.objectName() == "action_ds_power_series").trigger()
        self._pump()
        self.dialog = next(w for w in self.win.findChildren(PowerDialog) if w.isVisible())
        self.assertEqual(len(self.dialog.entries), 2)

    def test_controls_sort_mask_and_invalidate(self):
        from PySide6.QtCore import Qt
        self.win.load_paths(self.paths, show_errors=False)
        d = self.open()
        self.configure(d)
        fit = d.fit
        d.fields["log"].setChecked(True)
        d.refresh()
        self.assertIs(d.fit, fit)
        d.table.item(0, 0).setCheckState(Qt.Unchecked)
        d.refresh()
        self.assertIs(d.fit, fit)
        self.assertTrue(d.record["rows"][0]["used"])
        d.table.item(0, 1).setCheckState(Qt.Unchecked)
        self.assertIsNone(d.fit)
        d.refresh()
        self.assertFalse(d.record["rows"][0]["used"])
        d.table.item(0, 3).setText("0.5 mW")
        d.refresh()
        self.assertEqual(d.entries[-1]["power_uW"], 500)
        d.table.item(0, 3).setText("abc")
        d.refresh()
        self.assertIsNone(d.entries[-1]["power_uW"])
        self.assertTrue(d.run_fit())
        d.fields["pump_um"].clear()
        self.assertFalse(d.run_fit())
        d.fields["model"].setCurrentIndex(2)
        self.assertTrue(d.run_fit(), d.status.text())
        self.assertNotIn("mean_N", d.record["rows"][0])
        self.assertEqual(d.fit["labels"][1], "P0_uW")
        d.fields["pump_um"].setText("0")
        self.assertIsNone(d.fit)
        self.assertFalse(d.refresh())
        self.assertFalse(d.save())
        d.fields["pump_um"].setText("200")
        d.fields["window_hi"].setText("2000")
        self.assertFalse(d.run_fit())
        self.assertIsNone(d.record)
