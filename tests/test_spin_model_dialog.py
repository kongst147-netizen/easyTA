"""Window, fit worker, QA views, CSV and project integration."""
import json
import os
import time
import unittest
from unittest.mock import patch

import numpy as np

from ta_analyzer.core.data import write_dataset_csv
from test_difference_dialog import _OffscreenAppMixin, _QT_AVAILABLE, _QT_SKIP_REASON
from test_spin_models import channels


@unittest.skipUnless(_QT_AVAILABLE, _QT_SKIP_REASON)
class SpinModelDialogTests(_OffscreenAppMixin, unittest.TestCase):
    def setUp(self):
        self._boot_app(lang="ZH", load_example=False)
        paths = []
        for ds in channels(fwhm=.22, shift=.2):
            path = os.path.join(self._tmp_dir.name, ds.name + ".csv")
            write_dataset_csv(path, ds)
            paths.append(path)
        self.win.load_paths(paths, show_errors=False)
        d = self.dialog = self.win.open_scaled_difference(datasets=self.win.data.files[:2])
        d.tools.mode.setCurrentIndex(1)
        d.tools.output.setCurrentIndex(3)
        s = self.analysis = d.open_analysis()
        s.scope.setCurrentIndex(1)
        s.components.setCurrentIndex(1)
        s.irf.setChecked(True)
        s.irf_width.setValue(.22)
        s.window_lo.setValue(-.1)
        s.floor.setValue(.05)
        s.shift.setValue(.2)

    def wait(self):
        until = time.monotonic() + 35
        while self.analysis._cancel and time.monotonic() < until:
            self._pump()
            time.sleep(.015)
        self.assertIsNone(self.analysis._cancel)

    def test_alignment_spectral_export_project(self):
        s = self.analysis
        self.assertTrue(s.auto_align())
        self.assertLess(abs(s.shift.value() - .2), .012)
        self.assertEqual(self.dialog._pair["t0_b_ps"], 0)
        s.shift.setValue(.2)
        self.assertIsNone(s.registration)
        s.seeds.setText("1, 15")
        s.footer_buttons[s.key("fit")].click()
        self.wait()
        self.assertIsNotNone(s.series, s.footer_status.text())
        self.assertEqual(s.spectral.table.rowCount(), 4)
        np.testing.assert_allclose(s.fit["taus"], [1.5, 18.], rtol=.001)
        s.pages.setCurrentIndex(2)
        self._pump()
        s.spectral.map_picked(2, 15)
        self.assertEqual(s.inspect.currentIndex(), 2)
        self.assertEqual(s.spectral.map.image_values().shape[1], 4)
        s.spectral.inspect(1, 0)
        self.assertEqual(s.pages.currentIndex(), 0)
        path = os.path.join(self._tmp_dir.name, "global.csv")
        with patch("PySide6.QtWidgets.QFileDialog.getSaveFileName", return_value=(path, "")):
            s.export()
        with open(path, encoding="utf-8-sig") as stream:
            item = json.loads(stream.readline()[2:])
            self.assertEqual(item["options"]["fwhm"], .22)
            self.assertEqual(item["scope"], "shared")
            self.assertIn("wavelength_nm", stream.readline())
        s.apply()
        self.dialog.add_to_project()
        self.dialog.close()
        path = os.path.join(self._tmp_dir.name, "fit.tas")
        self.win.save_project(path)
        self.win.new_project(confirm=False)
        self.win.open_project(path, show_notes=False)
        step = next(st for st in self.win.pipeline if st["op"] == "scaled_difference")
        info = step["params"]["trace_analysis"]
        self.assertEqual(info["scope"], "shared")
        self.assertEqual(len(info["rows"]), 4)
        np.testing.assert_allclose(info["rows"][0]["fit"]["taus"], [1.5, 18.], rtol=.001)

    def test_cancel_retry_and_invalidation(self):
        s = self.analysis
        s.scope.setCurrentIndex(2)
        s.start_fit()
        s.start_fit()
        self.wait()
        self.assertIsNone(s.series)
        self.assertTrue(s.controls.isEnabled())
        s.seeds.setText("invalid")
        self.assertFalse(s.fit_now())
        s.seeds.clear()
        self.assertTrue(s.fit_now())
        self.assertTrue(s.series["independent"])
        s.irf_width.setValue(.3)
        self.assertIsNone(s.series)
        self.assertIsNone(s.fit)
        self.assertFalse(s.pages.isTabVisible(2))
        s.cancel()
