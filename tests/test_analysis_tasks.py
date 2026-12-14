"""Exercise the analysis pages using a small isolated Qt host."""
import os
import tempfile
import time
import unittest
from unittest.mock import patch

import numpy as np

import test_analysis_copy as fixtures
from test_spin_models import channels
from ta_analyzer.core.ops.difference import prepare_pair


class TaskTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        env = patch.dict(os.environ, TA_PREFS_FILE=os.path.join(home.name, "prefs.json"))
        env.start()
        self.addCleanup(env.stop)
        fixtures.ClipboardDialogTests.setUpClass()
        case = self.case = fixtures.ClipboardDialogTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.qt = case.qt

    def pair(self):
        from ta_analyzer.ui_qt.dialogs.difference import ScaledDifferenceDialog
        a, b = channels(taus=(22.,))
        host = self.case.host
        host.data.dataset = a
        host._current_selection_values = lambda: (502., 2.)
        d = ScaledDifferenceDialog(host, host, prepare_pair(a, b), a, b)
        self.addCleanup(d.close)
        d.show()
        self.assertFalse(d.tasks.isTabEnabled(2))
        d.tools.mode.setCurrentIndex(1)
        d.update_difference()
        self.qt.processEvents()
        return d

    def drag(self, plot, a, b):
        from PySide6 import QtCore, QtTest
        self.qt.processEvents()
        box = plot.getViewBox()
        y = np.mean(box.viewRange()[1])
        def point(x):
            return plot.mapFromScene(box.mapViewToScene(QtCore.QPointF(x, y)))
        target = plot.viewport()
        left = QtCore.Qt.LeftButton
        QtTest.QTest.mousePress(target, left, pos=point(a))
        QtTest.QTest.mouseMove(target, point(b))
        QtTest.QTest.mouseRelease(target, left, pos=point(b))

    def test_power_selection_and_exports(self):
        from PySide6 import QtGui
        d = self.case.power_dialog(True)
        d.show()
        self.qt.processEvents()
        self.assertFalse(d.tabs.isVisible())
        self.assertTrue(d.table.isColumnHidden(4))
        d.table_toggle.click()
        self.assertTrue(d.results.table.isVisible())
        d.table_toggle.click()
        self.drag(d.results.plots[1], 502., 504.)
        self.assertEqual(float(d.fields["band_lo"].text()), 502.)
        self.assertTrue(d.refresh())
        actions = d.results.plots[0].analysis_actions
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "trace.png")
            self.assertTrue(actions.image(path))
            self.assertEqual(QtGui.QImage(path).size(), d.results.plots[0].size()*2)
        with patch("ta_analyzer.ui_qt.origin_controller.export_origin_payload", return_value=True) as export:
            self.assertTrue(actions.origin())
            payload = export.call_args.args[2]
            self.assertEqual(payload[-1][:4], ["x", "y", "x", "y"])
            self.assertEqual(payload[2][0], "delay_ps")

    def test_cross_section_and_cascade(self):
        d = self.case.power_dialog(True)
        d.show()
        d.tasks.setCurrentIndex(1)
        self.assertFalse(d.fields["norm"].isVisible())
        self.assertEqual(d.fields["model"].currentData(), "poisson")
        self.assertTrue(d.run_fit(), d.status.text())
        for plot in d.results.diagnostics:
            self.assertTrue(plot.listDataItems())
            self.assertTrue(plot.analysis_actions.copy())
        self.assertTrue(d.beams.store("test", d.beams.snapshot()))
        self.assertNotIn("sigma", d.beams.configs["test"])
        d.tasks.setCurrentIndex(2)
        child = d.mx_page
        self.assertTrue(child.isVisible())
        self.assertEqual(child.sigma, d.fit["params"][1])
        child.fields["mode"].setCurrentIndex(2)
        self.assertTrue(child.start(synchronous=True))
        for plot in child.plots:
            self.assertTrue(plot.analysis_actions.copy())
        child.reject()
        self.assertEqual(d.tasks.currentIndex(), 1)
        d.tasks.setCurrentIndex(0)
        self.assertTrue(d.fields["norm"].isVisible())
        d.fields["band_lo"].setText("501")
        self.assertIsNone(d.mx_page)
        self.assertIsNone(d.fit)

    def test_fit_and_change_band(self):
        d = self.pair()
        v = d.overview
        self.assertEqual(d.tools.output.currentData(), "polarization")
        self.assertTrue(v.auto.isChecked())
        self.assertAlmostEqual(v.cutoff.value(), v.trace["sigma_sum"]*3000, places=5)
        self.drag(v.plots[3], 500., 504.)
        self.assertEqual(d.tools.current_band(), (500., 504.))
        v.start()
        until = time.monotonic()+5
        while v.worker is not None and time.monotonic() < until:
            self.qt.processEvents()
            time.sleep(.01)
        self.assertAlmostEqual(v.fit["taus"][0], 22., places=3)
        self.assertIn("residual_P", self.case.copy(d, "overview")[0])
        self.assertIn("SE1_ps", self.case.copy(d, "lifetimes")[0])
        self.assertTrue(v.plots[4].isVisible())
        v.pick(3, 506., False)
        self.assertIsNone(v.fit)
        self.assertIsNone(d.tools.analysis)
        self.assertFalse(v.plots[4].isVisible())
        d.tools.threshold.setValue(.01)
        d.update_difference()
        self.assertFalse(v.auto.isChecked())
        self.assertEqual(v.cutoff.value(), .01)

    def test_spectral_page(self):
        d = self.pair()
        d.tasks.setCurrentIndex(1)
        self.assertTrue(d.tools.profile_menu.isVisible())
        d.tasks.setCurrentIndex(2)
        page = d.spectral_page
        self.assertTrue(page.fit_now(), page.footer_status.text())
        self.assertEqual(page.pages.currentIndex(), 3)
        self.assertTrue(page.spectral.charts[0].analysis_actions.copy())
        self.assertIn("τ1_ps", self.case.sink.call_args.args[0])
        self.assertTrue(page.series["independent"])
        d.tasks.setCurrentIndex(0)
        d.tasks.setCurrentIndex(2)
        self.assertIs(page, d.spectral_page)
        page.apply()
        self.assertEqual(d.tasks.currentIndex(), 0)
        self.assertTrue(d.overview.isVisible())
        self.assertIsNotNone(d.tools.matching_analysis(d._applied_scales))
        d.overview.pick(3, 506., False)
        self.assertIsNone(d.spectral_page)
