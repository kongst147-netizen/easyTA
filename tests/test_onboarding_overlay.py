"""Contracts, Qt-free controller tests, and offscreen tests for the interface tour."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from ta_analyzer.io import prefs
from ta_analyzer.ui_qt import menus_shortcuts, view_controller
from ta_analyzer.ui_qt.dialogs import onboarding_layout
from ta_analyzer.ui_qt.panels.legend_geometry import rect_contains, rect_intersects
from ta_analyzer.ui_qt.strings import STRINGS, ui_text
from tests.test_app_decoupling import _imported_modules, _parse_ast, _undefined_module_globals

try:
    from PySide6 import QtCore, QtTest, QtWidgets
except (ImportError, OSError) as exc:
    _QT_SKIP_REASON = f"PySide6 unavailable in this environment: {exc}"
else:
    _QT_SKIP_REASON = ""


class OnboardingContractTests(unittest.TestCase):
    def test_layout_imports_and_translation_keys(self):
        _, tree = _parse_ast(onboarding_layout.__file__)
        for name, _ in _imported_modules(tree):
            self.assertNotIn("app", name.split("."))
            self.assertNotIn("PySide6", name)
        self.assertEqual(_undefined_module_globals(tree), [])
        self.assertEqual(STRINGS["EN"].keys(), STRINGS["ZH"].keys())
        self.assertEqual(
            [(step.id, step.anchor) for step in onboarding_layout.TOUR_STEPS],
            [("controls", "controls_panel"), ("heat", "heat_panel"),
             ("tr", "tr_panel"), ("bl", "bl_panel"),
             ("menubar", "menuBar"), ("statusbar", "statusBar")],
        )
        tour_keys = [key for key in STRINGS["EN"] if key.startswith("onboarding_")]
        for lang in ("EN", "ZH"):
            for key in (*tour_keys, "quick_help_tour_btn", "quick_help_tour_tip"):
                self.assertTrue(STRINGS[lang][key].strip(), key)
            for step in onboarding_layout.TOUR_STEPS:
                for field in ("title", "body", "chips"):
                    self.assertIn(step.text_key(field), STRINGS[lang])

    def test_prefs_default_validation_and_persistence(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "prefs.json"
            with mock.patch.dict(os.environ, {"TA_PREFS_FILE": str(path), "QT_QPA_PLATFORM": "offscreen"}):
                self.assertFalse(prefs.load_user_prefs()["onboarding_seen"])
                path.write_text('{"onboarding_seen": "true"}', encoding="utf-8")
                self.assertFalse(prefs.load_user_prefs()["onboarding_seen"])
                self.assertFalse(prefs.sanitize_prefs({"onboarding_seen": 1})["onboarding_seen"])
                self.assertEqual(prefs.write_prefs(onboarding_seen=True), str(path))
                self.assertIs(prefs.read_prefs()["onboarding_seen"], True)
                prefs.write_prefs(lang="ZH", onboarding_seen="false")
                self.assertIs(prefs.load_user_prefs()["onboarding_seen"], True)
                self.assertEqual(prefs.load_user_prefs()["lang"], "ZH")
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}, clear=True):
                self.assertTrue(prefs.is_prefs_isolated())
                self.assertIsNone(prefs.write_prefs(onboarding_seen=True))
                self.assertFalse(prefs.load_user_prefs()["onboarding_seen"])

    def test_six_placements_at_supported_sizes(self):
        for width, height in ((1040, 743), (1280, 820), (1700, 960)):
            window = (0, 0, width, height)
            col = width // 2 - 12
            row = (height - 96) // 2
            x2, y2 = width // 2 + 4, 60 + row
            anchors = ((x2, y2, col, row), (8, 56, col, row),
                       (x2, 56, col, row), (8, y2, col, row),
                       (0, 0, width, 48), (0, height - 32, width, 32))
            for step, anchor in zip(onboarding_layout.TOUR_STEPS, anchors):
                with self.subTest(size=(width, height), step=step.id):
                    card, leader = onboarding_layout.compute_step_layout(
                        window, anchor, (408, 370), step.preferred_side)
                    self.assertTrue(rect_contains(window, card))
                    self.assertFalse(rect_intersects(anchor, card))
                    self.assertEqual(len(leader), 2)

    def test_placement_tries_other_sides_and_clamps(self):
        window = (20, 30, 800, 600)
        anchor = (36, 50, 300, 240)
        card, leader = onboarding_layout.compute_step_layout(window, anchor, (300, 200), "left")
        self.assertEqual(card[0], anchor[0] + anchor[2] + 14)
        self.assertEqual(leader[0][0], anchor[0] + anchor[2])
        self.assertEqual(leader[-1][0], card[0])
        card, _ = onboarding_layout.compute_step_layout(window, anchor, (900, 700), "left")
        self.assertTrue(rect_contains(window, card))

    def test_sample_search_order(self):
        with tempfile.TemporaryDirectory() as temp:
            roots = [Path(temp) / name for name in ("source", "exe", "bundle", "cwd")]
            candidates = [root / "examples" / "synthetic-ta.csv" for root in roots]
            for path in candidates:
                path.parent.mkdir(parents=True)
                path.touch()
            module_path = roots[0] / "src/ta_analyzer/ui_qt/dialogs/onboarding_layout.py"
            with (mock.patch.object(onboarding_layout, "__file__", str(module_path)),
                  mock.patch.object(sys, "executable", str(roots[1] / "viewer.exe")),
                  mock.patch.object(sys, "_MEIPASS", str(roots[2]), create=True),
                  mock.patch.object(Path, "cwd", return_value=roots[3])):
                for path in candidates:
                    self.assertEqual(onboarding_layout.find_sample_csv_path(), path)
                    path.unlink()
                self.assertIsNone(onboarding_layout.find_sample_csv_path())


class OnboardingControllerTests(unittest.TestCase):
    def test_startup_guards(self):
        app = SimpleNamespace(_onboarding_seen=False, _onboarding_auto_checked=False)
        cases = (
            ({}, True),
            ({"QT_QPA_PLATFORM": "offscreen"}, False),
            ({"QT_QPA_PLATFORM": "offscreen", "TA_QT_FORCE_ONBOARDING": "1"}, True),
            ({"QT_QPA_PLATFORM": "offscreen", "TA_QT_FORCE_ONBOARDING": "true"}, False),
            ({"TA_QT_SKIP_ONBOARDING": " YES ", "TA_QT_FORCE_ONBOARDING": "1"}, False),
            ({"TA_QT_SKIP_ONBOARDING": "0"}, True),
            *[({key: "1", "TA_QT_FORCE_ONBOARDING": "1"}, False) for key in (
                "TA_QT_AUTO_CLOSE_MS", "TA_QT_EXPORT_SMOKE", "TA_QT_ORIGIN_SMOKE",
                "TA_QT_DIFFERENCE_SMOKE")],
        )
        for env, expected in cases:
            with self.subTest(env=env), mock.patch.dict(os.environ, env, clear=True):
                self.assertIs(view_controller.should_auto_show_onboarding(app), expected)
        with mock.patch.dict(os.environ, {}, clear=True):
            app._onboarding_seen = True
            self.assertFalse(view_controller.should_auto_show_onboarding(app))
            app._onboarding_seen = False
            app._onboarding_auto_checked = True
            self.assertFalse(view_controller.should_auto_show_onboarding(app))

    def test_schedule_once_and_skip_callback_when_already_seen(self):
        app = SimpleNamespace(_onboarding_seen=False, _onboarding_auto_checked=False,
                              isVisible=lambda: True, isMinimized=lambda: False)
        timer = mock.Mock()
        qt_module = SimpleNamespace(QtCore=SimpleNamespace(QTimer=timer))
        with (mock.patch.dict(os.environ, {}, clear=True),
              mock.patch.dict(sys.modules, {"PySide6": qt_module}),
              mock.patch.object(view_controller, "show_onboarding_overlay") as show):
            view_controller.maybe_schedule_onboarding(app)
            view_controller.maybe_schedule_onboarding(app)
            timer.singleShot.assert_called_once_with(80, app, mock.ANY)
            callback = timer.singleShot.call_args.args[-1]
            callback()
            show.assert_called_once_with(app)
            show.reset_mock()
            app._onboarding_seen = True
            callback()
            show.assert_not_called()

    def test_show_hide_and_sample_with_fake_overlay(self):
        overlay = mock.Mock()
        overlay.isVisible.return_value = False
        overlay.show.side_effect = lambda: setattr(overlay.isVisible, "return_value", True)
        overlay.hide.side_effect = lambda: setattr(overlay.isVisible, "return_value", False)
        legend = mock.Mock()
        hidden_legend = mock.Mock()
        hidden_legend.isVisible.return_value = False
        app = SimpleNamespace(
            lang="EN", theme_mode="light", data=SimpleNamespace(dataset=None),
            _onboarding_overlay=None, _onboarding_seen=False, _onboarding_hidden_legends=[],
            tr_panel=SimpleNamespace(legend_window=legend),
            bl_panel=SimpleNamespace(legend_window=hidden_legend),
            isVisible=lambda: True, isMinimized=lambda: False, rect=lambda: (0, 0, 1040, 743),
            load_paths=mock.Mock(), _mark_workspace_clean=mock.Mock(),
        )
        app.load_paths.side_effect = lambda *_args, **_kwargs: setattr(app.data, "dataset", object())
        module = SimpleNamespace(OnboardingOverlay=mock.Mock(return_value=overlay))
        path = Path("synthetic-ta.csv")
        with (mock.patch.dict(sys.modules, {
                  "ta_analyzer.ui_qt.dialogs.onboarding_overlay": module}),
              mock.patch.object(view_controller, "find_sample_csv_path", return_value=path),
              mock.patch.object(prefs, "write_prefs") as write):
            self.assertIs(view_controller.show_onboarding_overlay(app), overlay)
            write.assert_called_once_with(onboarding_seen=True)
            self.assertTrue(app._onboarding_seen)
            overlay.set_step.assert_called_once_with(0)
            overlay.set_sample_available.assert_called_with(True)
            legend.hide.assert_called_once()
            hidden_legend.hide.assert_not_called()
            view_controller.load_onboarding_sample(app)
            app.load_paths.assert_called_once_with([path], show_errors=False)
            app._mark_workspace_clean.assert_called_once()
            overlay.set_sample_available.assert_called_with(False)
            view_controller.hide_onboarding_overlay(app)
            legend.show.assert_called_once()
            hidden_legend.show.assert_not_called()
            self.assertEqual(app._onboarding_hidden_legends, [])
            legend.isVisible.return_value = False
            view_controller.show_onboarding_overlay(app)
            write.assert_called_once_with(onboarding_seen=True)
            overlay.set_step.assert_called_with(0)


@unittest.skipIf(_QT_SKIP_REASON, _QT_SKIP_REASON)
class OnboardingOffscreenTests(unittest.TestCase):
    def setUp(self):
        from ta_analyzer.ui_qt.app import create_app

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = mock.patch.dict(os.environ, {
            "QT_QPA_PLATFORM": "offscreen",
            "TA_QT_NO_SPLASH": "1",
            "TA_QT_SKIP_ONBOARDING": "",
            "TA_QT_FORCE_ONBOARDING": "",
            "TA_QT_AUTO_CLOSE_MS": "",
            "TA_QT_EXPORT_SMOKE": "",
            "TA_QT_ORIGIN_SMOKE": "",
            "TA_QT_DIFFERENCE_SMOKE": "",
            "TA_PREFS_FILE": str(Path(temp.name) / "prefs.json"),
        })
        env.start()
        self.addCleanup(env.stop)
        self.create_app = create_app

    def _open_window(self):
        qapp, window = self.create_app(argv=["ta-data-viewer"], lang="EN")
        self.addCleanup(self._close_window, window)
        window.resize(1040, 743)
        window.show()
        qapp.processEvents()
        return qapp, window

    @staticmethod
    def _close_window(window):
        if window.isVisible():
            window.new_project(confirm=False)
            window.close()
        QtWidgets.QApplication.processEvents()

    def test_offscreen_opt_in_and_seen_across_launches(self):
        _, window = self._open_window()
        QtTest.QTest.qWait(100)
        self.assertIsNone(window._onboarding_overlay)
        self.assertFalse(prefs.load_user_prefs()["onboarding_seen"])
        window.close()
        with mock.patch.dict(os.environ, {"TA_QT_FORCE_ONBOARDING": "1"}):
            _, window = self._open_window()
            QtTest.QTest.qWait(160)
            overlay = window._onboarding_overlay
            self.assertIsNotNone(overlay)
            self.assertTrue(overlay.isVisible())
            self.assertEqual(overlay.step_index, 0)
            self.assertTrue(prefs.load_user_prefs()["onboarding_seen"])
            QtTest.QTest.keyClick(overlay, QtCore.Qt.Key_Escape)
            window.hide()
            window.show()
            QtTest.QTest.qWait(100)
            self.assertFalse(overlay.isVisible())
            window.close()
            self.assertIsNone(window._onboarding_overlay)
            _, reopened = self._open_window()
            QtTest.QTest.qWait(100)
            self.assertIsNone(reopened._onboarding_overlay)

    def test_real_anchors_and_card_at_three_sizes_in_both_languages(self):
        qapp, window = self._open_window()
        overlay = view_controller.show_onboarding_overlay(window)
        language_button = overlay.findChild(QtWidgets.QPushButton, "onboarding_language_btn")
        self.assertIsNotNone(language_button)
        self.assertTrue(language_button.isVisible())
        self.assertEqual(language_button.text(), "中")
        for lang, theme_mode in (("EN", "light"), ("ZH", "dark")):
            if lang != window.lang:
                current_step = overlay.step_index
                QtTest.QTest.mouseClick(language_button, QtCore.Qt.LeftButton)
                self.assertTrue(overlay.isVisible())
                self.assertEqual(overlay.step_index, current_step)
                self.assertEqual(window.lang, lang)
                self.assertEqual(prefs.load_user_prefs()["lang"], lang)
                self.assertEqual(language_button.text(), "EN")
            window.set_theme(theme_mode, persist=False)
            self.assertEqual(window.windowTitle(), "easyTA")
            for size in ((1040, 743), (1280, 820), (1700, 960)):
                window.resize(*size)
                qapp.processEvents()
                for index, step in enumerate(onboarding_layout.TOUR_STEPS):
                    with self.subTest(lang=lang, size=size, step=step.id):
                        overlay.set_step(index)
                        qapp.processEvents()
                        anchor = getattr(window, step.anchor)
                        anchor = anchor() if callable(anchor) else anchor
                        expected = QtCore.QRect(anchor.mapTo(window, QtCore.QPoint()), anchor.size())
                        self.assertEqual(overlay.geometry(), window.rect())
                        self.assertEqual(overlay._spotlight, expected)
                        self.assertTrue(overlay.rect().contains(overlay._card.geometry()))
                        self.assertTrue(overlay._card.rect().contains(language_button.geometry()))
                        self.assertFalse(expected.intersects(overlay._card.geometry()))
                        self.assertEqual(overlay._title.text(), ui_text(lang, step.text_key("title")))
                        self.assertEqual(sum(dot.isChecked() for dot in overlay._dots), 1)
                        self.assertTrue(overlay._dots[index].isChecked())
        QtTest.QTest.mouseClick(language_button, QtCore.Qt.LeftButton)
        self.assertEqual(window.lang, "EN")
        self.assertEqual(prefs.load_user_prefs()["lang"], "EN")
        self.assertEqual(overlay.step_index, len(onboarding_layout.TOUR_STEPS) - 1)
        self.assertEqual(overlay._title.text(), ui_text("EN", "onboarding_statusbar_title"))
        self.assertEqual(window.controls_panel.layout().count(), 4)

    def test_quick_help_sample_navigation_and_input_isolation(self):
        qapp, window = self._open_window()
        window.help_button.click()
        popup = window._quick_help_popup
        self.assertTrue(popup.isVisible())
        self.assertEqual(popup.tour_button.objectName(), "quick_help_tour_btn")
        self.assertEqual(popup.tour_button.text(), "Interface Tour")
        popup.tour_button.click()
        overlay = window._onboarding_overlay
        self.assertFalse(popup.isVisible())
        self.assertEqual(overlay._badge.text(), "Step 1 / 6")
        self.assertFalse(overlay._prev.isEnabled())
        self.assertTrue(overlay._sample.isVisible())
        overlay._sample.click()
        self.assertEqual(window.data.dataset.name, "synthetic-ta.csv")
        self.assertFalse(window.is_workspace_dirty())
        self.assertFalse(overlay._sample.isVisible())
        self.assertTrue(overlay.isVisible())
        for point in (QtCore.QPoint(2, window.height() // 2), overlay._spotlight.center()):
            self.assertIs(window.childAt(point), overlay)
            QtTest.QTest.mouseClick(overlay, QtCore.Qt.LeftButton, pos=point)
            self.assertTrue(overlay.isVisible())
        with (mock.patch.object(menus_shortcuts, "handle_delete") as delete,
              mock.patch.object(menus_shortcuts, "handle_escape") as escape,
              mock.patch.object(menus_shortcuts, "step_crosshair") as scan):
            QtTest.QTest.keyClick(overlay, QtCore.Qt.Key_Right)
            self.assertEqual(overlay.step_index, 1)
            QtTest.QTest.keyClick(overlay, QtCore.Qt.Key_Up)
            self.assertEqual(overlay.step_index, 0)
            QtTest.QTest.keyClick(window.controls_panel.file_list, QtCore.Qt.Key_Delete)
            QtTest.QTest.keyClick(window.controls_panel.file_list, QtCore.Qt.Key_Escape)
            delete.assert_not_called()
            escape.assert_not_called()
            scan.assert_not_called()
        self.assertFalse(overlay.isVisible())
        window.help_button.click()
        popup.tour_button.click()
        overlay._dots[-1].click()
        self.assertEqual(overlay.step_index, 5)
        self.assertTrue(overlay._shortcuts.isVisible())
        self.assertEqual(overlay._next.text(), "Start Using")
        overlay._shortcuts.click()
        self.assertTrue(popup.isVisible())
        self.assertFalse(overlay.isVisible())
        popup.tour_button.click()
        self.assertEqual(overlay.step_index, 0)
        QtTest.QTest.keyClick(overlay, QtCore.Qt.Key_F1)
        self.assertTrue(popup.isVisible())
        popup.tour_button.click()
        overlay._dots[-1].click()
        QtTest.QTest.keyClick(overlay, QtCore.Qt.Key_Return)
        self.assertFalse(overlay.isVisible())
        self.assertFalse(popup.isVisible())
        window.set_language("ZH", persist=False)
        window.help_button.click()
        self.assertEqual(popup.tour_button.text(), "界面导览")
        qapp.processEvents()

    def test_spotlight_preserves_target_pixels_and_darkens_surroundings(self):
        qapp, window = self._open_window()
        before = window.grab().toImage()
        overlay = view_controller.show_onboarding_overlay(window)
        qapp.processEvents()
        after = window.grab().toImage()
        inside = overlay._spotlight.center()
        outside = window.heat_panel.mapTo(window, QtCore.QPoint(30, 100))
        self.assertEqual(after.pixelColor(inside), before.pixelColor(inside))
        self.assertLess(after.pixelColor(outside).value(), before.pixelColor(outside).value())

    def test_floating_legends_stay_hidden_during_redraw_and_restore(self):
        qapp, window = self._open_window()
        overlay = view_controller.show_onboarding_overlay(window)
        overlay._sample.click()
        overlay._skip.click()
        window.retain_kinetics()
        window.retain_spectrum()
        window._mark_workspace_clean()
        qapp.processEvents()
        legends = [panel.legend_window for panel in (window.tr_panel, window.bl_panel)]
        self.assertTrue(all(legend.isVisible() for legend in legends))
        view_controller.show_onboarding_overlay(window)
        self.assertEqual(window._onboarding_hidden_legends, legends)
        window.redraw_all()
        window.resize(1280, 820)
        window._sync_floating_legends(defer=True)
        qapp.processEvents()
        self.assertFalse(any(legend.isVisible() for legend in legends))
        overlay._close.click()
        self.assertTrue(all(legend.isVisible() for legend in legends))
        self.assertEqual(window._onboarding_hidden_legends, [])


if __name__ == "__main__":
    unittest.main()
