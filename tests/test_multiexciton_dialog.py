"""Offline end-to-end checks for the multiexciton dialog."""
import json
import os
import time
import unittest
from unittest.mock import patch

import numpy as np

from ta_analyzer.core.data import Dataset, write_dataset_csv
from test_difference_dialog import _OffscreenAppMixin, _QT_AVAILABLE, _QT_SKIP_REASON
from test_multiexciton import inputs, SIGMA


@unittest.skipUnless(_QT_AVAILABLE, _QT_SKIP_REASON)
class MultiexcitonDialogTests(_OffscreenAppMixin, unittest.TestCase):
    def boot(self, cascade=False):
        from ta_analyzer.ui_qt.dialogs.power_series import open_power
        win = self._boot_app(lang="ZH", load_example=False)
        paths = []
        for p, _, (wl, t, y) in inputs(cascade):
            path = os.path.join(self._tmp_dir.name, f"sample_{p:g}uW.csv")
            ds = Dataset.derived(t, wl, y, "sim")
            write_dataset_csv(path, ds)
            paths.append(path)
        self.assertFalse(win.load_paths(paths, show_errors=False))
        d = self.dialog = open_power(win)
        for key, value in dict(band_lo=500, band_hi=504, window_lo=1000, window_hi=1000,
                               wavelength_nm=510, pump_um=200, hz=1000, sigma=SIGMA).items():
            d.fields[key].setText(str(value))
        self.assertTrue(d.refresh())
        self.mx = d.open_multiexciton()
        self._pump()
        return self.mx

    def wait(self, d):
        until = time.monotonic()+25
        while d.cancel_event is not None and time.monotonic() < until:
            self._pump()
            time.sleep(.01)
        self.assertIsNone(d.cancel_event)

    def test_shared_export_undo_and_replay(self):
        from ta_analyzer.ui_qt.dialogs.power_series import open_power
        from ta_analyzer.ui_qt.dialogs.multiexciton import MultiexcitonDialog
        d = self.boot()
        d.preview()
        self.assertEqual(len(d.plots[0].listDataItems()), 2)
        self.assertFalse(d.pages.isTabEnabled(1))
        d.fields["mode"].setCurrentIndex(1)
        d.fields["branch"].setCurrentIndex(1)
        for key, val in dict(tail_lo=1100, tail_hi=1600, window_lo=1, window_hi=500, qy=.5).items():
            d.fields[key].setText(str(val))
        d.fit_button.click()
        self.wait(d)
        self.assertIsNotNone(d.result, d.status.text())
        self.assertAlmostEqual(d.result["summary"]["tau_xx"], 25., places=4)
        self.assertAlmostEqual(d.result["summary"]["auger"]["tau_ps"], 50., places=3)
        self.assertEqual(d.table.rowCount(), 4)
        self.assertTrue(d.pages.isTabEnabled(1))
        d.select_row(1, 0)
        self.assertEqual(d.inspect.currentIndex(), 1)
        self.assertTrue(all(p.listDataItems() for p in d.plots))
        path = os.path.join(self._tmp_dir.name, "paired.csv")
        with patch("PySide6.QtWidgets.QFileDialog.getSaveFileName", return_value=(path, "")):
            self.assertTrue(d.export())
        with open(path, encoding="utf-8-sig") as stream:
            record = json.loads(stream.readline()[2:])
            self.assertEqual(len(record["inputs"]), 5)
            self.assertEqual(record["settings"]["reference"], 1.)
            self.assertIn("scaled_reference_OD", stream.readline())
        self.assertTrue(d.save())
        d.fields["factor"].setText("1.1")
        self.assertIsNone(d.result)
        self.assertFalse(d.save())
        d.close()
        self.dialog.close()
        self._pump()
        self.win.undo_workspace()
        self.assertEqual(self.win.state.power_series, [])
        self.win.redo_workspace()
        path = os.path.join(self._tmp_dir.name, "mx.tas")
        self.win.save_project(path)
        self.win.new_project(confirm=False)
        self.win.open_project(path, show_notes=False)
        self.win.set_language("EN", persist=False)
        parent = self.dialog = open_power(self.win)
        parent.restore(1)
        loaded = parent.findChild(MultiexcitonDialog)
        self.assertIsNotNone(loaded, parent.status.text())
        self.wait(loaded)
        self.assertIsNotNone(loaded.result, loaded.status.text())
        self.assertAlmostEqual(loaded.result["summary"]["auger"]["tau_ps"], 50., places=3)
        loaded.close()

    def test_cascade_and_stop(self):
        d = self.boot(True)
        d.fields["mode"].setCurrentIndex(2)
        d.fields["window_lo"].setText("0")
        d.fields["window_hi"].setText("1600")
        d.fields["spectral"].setChecked(True)
        d.start()
        d.start()
        self.wait(d)
        self.assertIsNone(d.result)
        self.assertTrue(d.controls.isEnabled())
        self.assertTrue(d.start(synchronous=True), d.status.text())
        np.testing.assert_allclose(d.result["summary"]["taus"], [1200., 94., 18.], rtol=.001)
        self.assertIsNone(d.result["summary"]["auger"])
        self.assertTrue(d.wavelength.isVisible())
        d.wavelength.setCurrentIndex(2)
        d.scale.setCurrentIndex(1)
        self.assertEqual(len(d.plots[3].listDataItems()), 3)
        d.fields["seeds"].setText("2000,100")
        self.assertFalse(d.start(synchronous=True))
        self.assertIsNone(d.result)
        d.close()
