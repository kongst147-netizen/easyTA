# -*- coding: utf-8 -*-
"""Regression tests for floating legend visibility, recovery, and drag clamping."""
import ast
import os
import tempfile
import types
import unittest
from unittest import mock

from ta_analyzer.io import prefs as prefs_mod
from ta_analyzer.ui_qt import project_io
from ta_analyzer.ui_qt.panels import legend_geometry

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI_QT_DIR = os.path.join(ROOT_DIR, "src", "ta_analyzer", "ui_qt")
APP_PATH = os.path.join(UI_QT_DIR, "app.py")
PROFILE_PATH = os.path.join(UI_QT_DIR, "panels", "profile.py")
LEGEND_GEOM_PATH = os.path.join(UI_QT_DIR, "panels", "legend_geometry.py")
PROJECT_IO_PATH = os.path.join(UI_QT_DIR, "project_io.py")
SYNTHETIC_CSV = os.path.join(ROOT_DIR, "examples", "synthetic-ta.csv")

_QT_AVAILABLE = False
_QT_SKIP_REASON = "PySide6.QtWidgets is unavailable"
try:
    from PySide6 import QtCore, QtGui, QtWidgets  # noqa: F401

    _QT_AVAILABLE = True
except Exception as _exc:  # pragma: no cover - depends on host Qt DLLs
    _QT_SKIP_REASON = f"PySide6 unavailable in this environment: {_exc}"


def _load_qtapp_methods(*names):
    """Extract Qt-free QtApp methods via AST for headless contract execution."""
    with open(APP_PATH, "r", encoding="utf-8") as handle:
        src = handle.read()
    tree = ast.parse(src, filename=APP_PATH)
    qt_app = next(
        node for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "QtApp"
    )
    selected = [
        node for node in qt_app.body
        if isinstance(node, ast.FunctionDef) and node.name in set(names)
    ]
    mod = ast.Module(body=selected, type_ignores=[])
    ast.fix_missing_locations(mod)
    ns = {"prefs_mod": prefs_mod}
    exec(compile(mod, APP_PATH, "exec"), ns)
    return {name: ns[name] for name in names}


class _FakeAction:
    def __init__(self, checked=True):
        self._checked = bool(checked)
        self.blocked_calls = []

    def isChecked(self):
        return self._checked

    def setChecked(self, value):
        self._checked = bool(value)

    def blockSignals(self, flag):
        self.blocked_calls.append(bool(flag))


class _FakePanel:
    def __init__(self, has_window=True):
        self.legend_window = object() if has_window else None
        self._legend_visible = True
        self._legend_window_closed = False
        self.placed_calls = 0
        self.shown_calls = 0

    def reset_legend_dismissed(self):
        self._legend_window_closed = False

    def set_legend_visible(self, visible, *, reset_closed=True):
        self._legend_visible = bool(visible)
        if self._legend_visible and reset_closed:
            self._legend_window_closed = False
        self.placed_calls += 1

    def show_floating_legend(self):
        if not self._legend_visible:
            return
        self._legend_window_closed = False
        self.shown_calls += 1


class FloatingLegendGeometryAndStateTests(unittest.TestCase):
    def test_no_top_level_pyside6_in_geometry_and_project_io(self):
        for path in (LEGEND_GEOM_PATH, PROJECT_IO_PATH):
            with self.subTest(path=os.path.basename(path)):
                with open(path, "r", encoding="utf-8") as handle:
                    tree = ast.parse(handle.read(), filename=path)
                for node in tree.body:
                    if isinstance(node, (ast.Import, ast.ImportFrom)):
                        self.assertNotIn("PySide6", ast.unparse(node))

    def test_reachability_and_clamping_logic(self):
        screen = (0, 0, 1920, 1040)
        screens = [screen]

        self.assertTrue(
            legend_geometry.is_floating_rect_reachable((100, 100, 160, 120), screens)
        )
        # Minimized Windows sentinel (-32000, -32000) and disconnected coordinates
        self.assertFalse(
            legend_geometry.is_floating_rect_reachable((-32000, -32000, 160, 120), screens)
        )
        self.assertFalse(
            legend_geometry.is_floating_rect_reachable((2500, 200, 160, 120), screens)
        )
        # Pushed almost completely past right edge so drag header has < 48px visible
        self.assertFalse(
            legend_geometry.is_floating_rect_reachable((1900, 100, 160, 120), screens)
        )
        # Empty screen list fails open
        self.assertTrue(
            legend_geometry.is_floating_rect_reachable((-32000, -32000, 160, 120), [])
        )

        # Tall legend taller than screen height pins top header stably without oscillation
        pos1 = legend_geometry.clamp_floating_pos((500, 300), (180, 1300), screen)
        self.assertEqual(pos1, (500, -legend_geometry.FLOATING_MARGIN))
        pos2 = legend_geometry.clamp_floating_pos(pos1, (180, 1300), screen)
        self.assertEqual(pos2, pos1)

    def test_drag_clamping_across_monitors_and_screen_edges(self):
        primary = (0, 0, 1920, 1040)
        secondary = (1920, 0, 1920, 1040)
        screens = [primary, secondary]

        # Moving smoothly onto secondary monitor stays unclamped
        pos_cross = legend_geometry.clamp_drag_pos(
            (1940, 120), (160, 120), (2000, 140), screens
        )
        self.assertEqual(pos_cross, (1940, 120))

        # Dragging past the far right of secondary monitor clamps onto secondary
        pos_oob = legend_geometry.clamp_drag_pos(
            (5000, -500), (160, 120), (3830, 10), screens
        )
        self.assertTrue(
            legend_geometry.is_floating_rect_reachable(
                (pos_oob[0], pos_oob[1], 160, 120), screens
            )
        )
        self.assertGreaterEqual(pos_oob[0], 1920 - legend_geometry.FLOATING_MARGIN)

    def test_choose_and_resolve_floating_legend_pos_recovery(self):
        avail = (0, 0, 1920, 1040)
        screens = [avail]
        main_rect = (100, 80, 1200, 800)

        # Initial placement avoids occupied sibling rect
        first = legend_geometry.choose_floating_legend_pos(
            main_rect, (160, 120), avail, occupied_rect=None
        )
        second = legend_geometry.choose_floating_legend_pos(
            main_rect, (160, 120), avail,
            occupied_rect=(first[0], first[1], 160, 120),
        )
        self.assertFalse(
            legend_geometry.rect_intersects(
                (first[0], first[1], 160, 120),
                (second[0], second[1], 160, 120),
            )
        )

        # placed=False computes anchor near main_rect
        nx, ny, moved, placed = legend_geometry.resolve_floating_legend_pos(
            (0, 0, 160, 120), (160, 120), False, main_rect, avail, screens
        )
        self.assertTrue(moved)
        self.assertTrue(placed)
        self.assertTrue(
            legend_geometry.is_floating_rect_reachable((nx, ny, 160, 120), screens)
        )

        # placed=True with valid on-screen position keeps user's dragged position
        ux, uy, moved2, placed2 = legend_geometry.resolve_floating_legend_pos(
            (400, 300, 160, 120), (160, 120), True, main_rect, avail, screens
        )
        self.assertEqual((ux, uy, moved2, placed2), (400, 300, False, True))

        # placed=True with off-screen / minimized coords re-anchors near main_rect
        rx, ry, moved3, placed3 = legend_geometry.resolve_floating_legend_pos(
            (-32000, -32000, 160, 120), (160, 120), True, main_rect, avail, screens
        )
        self.assertTrue(moved3)
        self.assertTrue(placed3)
        self.assertEqual((rx, ry), first)

        # Card grows taller past taskbar bottom -> clamps vertically without losing X
        gx, gy, moved4, placed4 = legend_geometry.resolve_floating_legend_pos(
            (400, 920, 160, 260), (160, 260), True, main_rect, avail, screens
        )
        self.assertTrue(moved4)
        self.assertTrue(placed4)
        self.assertEqual(gx, 400)
        self.assertLessEqual(gy + 260 - legend_geometry.FLOATING_MARGIN, avail[3])

    def test_qtapp_settings_toggle_and_show_legend_window_contract(self):
        funcs = _load_qtapp_methods("set_legends_visible", "show_legend_window")

        class _Host:
            def __init__(self):
                self._legend_visible = True
                self._actions = {"action_settings_show_legend": _FakeAction(True)}
                self.tr_panel = _FakePanel()
                self.bl_panel = _FakePanel()

        host = _Host()
        host.set_legends_visible = types.MethodType(funcs["set_legends_visible"], host)
        host.show_legend_window = types.MethodType(funcs["show_legend_window"], host)

        # Simulate user closing both floating windows independently
        host.tr_panel._legend_window_closed = True
        host.bl_panel._legend_window_closed = True

        # Context menu "Show Legend Window" on TR reopens only TR, keeping BL closed
        with mock.patch.object(prefs_mod, "write_prefs"):
            host.show_legend_window("tr")
        self.assertFalse(host.tr_panel._legend_window_closed)
        self.assertTrue(host.bl_panel._legend_window_closed)
        self.assertEqual(host.tr_panel.shown_calls, 1)
        self.assertEqual(host.bl_panel.shown_calls, 0)

        # Re-close TR, then toggle Settings -> Show Legends OFF then ON: resets both
        host.tr_panel._legend_window_closed = True
        host.set_legends_visible(False, persist=False)
        self.assertFalse(host._legend_visible)
        self.assertFalse(host._actions["action_settings_show_legend"].isChecked())
        host.set_legends_visible(True, persist=False)
        self.assertTrue(host._legend_visible)
        self.assertTrue(host._actions["action_settings_show_legend"].isChecked())
        self.assertFalse(host.tr_panel._legend_window_closed)
        self.assertFalse(host.bl_panel._legend_window_closed)

    def test_project_io_resets_dismissed_flag_on_new_project(self):
        from ta_analyzer.ui_qt.state import AppState

        class _FakeControls:
            def set_cmap(self, _cmap):
                pass

        class _MinimalApp:
            def __init__(self):
                self.state = AppState()
                self.data = self.state.data
                self.view = self.state.view
                self.ranges = self.state.ranges
                self.retained = self.state.retained
                self.lang = "EN"
                self.project_path = None
                self.pipeline = []
                self.controls_panel = _FakeControls()
                self.tr_panel = _FakePanel()
                self.bl_panel = _FakePanel()
                self.tr_panel._legend_window_closed = True
                self.bl_panel._legend_window_closed = True

            def cancel_avg_band(self):
                pass

            def _close_kinetics_fit_dialog(self):
                pass

            def _close_global_kinetics_fit_dialog(self):
                pass

            def _reset_pipeline_state(self):
                self.pipeline = []

            def _reset_undo_history(self):
                pass

            def _sync_file_list(self):
                pass

            def redraw_all(self):
                pass

            def setWindowTitle(self, _title):
                pass

            def _journal(self, *_args, **_kwargs):
                pass

            def _refresh_pipeline_history(self):
                pass

        app = _MinimalApp()
        project_io.new_project(app, confirm=False)
        self.assertFalse(app.tr_panel._legend_window_closed)
        self.assertFalse(app.bl_panel._legend_window_closed)


@unittest.skipUnless(_QT_AVAILABLE, _QT_SKIP_REASON)
class OffscreenQtFloatingLegendTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._prefs_file = os.path.join(self._tmp.name, "prefs.json")
        self._env = mock.patch.dict(
            os.environ,
            {
                "QT_QPA_PLATFORM": "offscreen",
                "TA_QT_NO_SPLASH": "1",
                prefs_mod.PREFS_ENV_VAR: self._prefs_file,
            },
            clear=False,
        )
        self._env.start()

    def tearDown(self):
        try:
            self._env.stop()
        finally:
            self._tmp.cleanup()

    def _create_shown_app(self, load_paths=None):
        from ta_analyzer.ui_qt.app import create_app

        qapp, win = create_app(
            argv=["ta-data-viewer"],
            lang="EN",
            theme_mode="light",
            load_paths=load_paths,
        )
        win.show()
        qapp.processEvents()
        return qapp, win

    def _retain_both(self, win, qapp):
        win.retain_kinetics()
        win.retain_spectrum()
        qapp.processEvents()

    def test_close_then_settings_toggle_restores_floating_legends(self):
        qapp, win = self._create_shown_app([SYNTHETIC_CSV])
        try:
            self._retain_both(win, qapp)
            self.assertTrue(win.tr_panel.legend_window.isVisible())
            self.assertTrue(win.bl_panel.legend_window.isVisible())

            # Close via close button signal & direct window close
            win.tr_panel.legend_widget.close_requested.emit()
            win.bl_panel.legend_window.close()
            qapp.processEvents()
            self.assertTrue(win.tr_panel._legend_window_closed)
            self.assertTrue(win.bl_panel._legend_window_closed)
            self.assertFalse(win.tr_panel.legend_window.isVisible())
            self.assertFalse(win.bl_panel.legend_window.isVisible())

            # Toggle Settings -> Show Legends OFF then ON via QAction
            act = win._actions["action_settings_show_legend"]
            act.trigger()
            qapp.processEvents()
            self.assertFalse(win._legend_visible)

            act.trigger()
            qapp.processEvents()
            self.assertTrue(win._legend_visible)
            self.assertFalse(win.tr_panel._legend_window_closed)
            self.assertFalse(win.bl_panel._legend_window_closed)
            self.assertTrue(win.tr_panel.legend_window.isVisible())
            self.assertTrue(win.bl_panel.legend_window.isVisible())
        finally:
            win.new_project(confirm=False)
            win.close()
            win.deleteLater()
            qapp.processEvents()

    def test_offscreen_position_recovers_on_settings_or_context_show(self):
        qapp, win = self._create_shown_app([SYNTHETIC_CSV])
        try:
            self._retain_both(win, qapp)
            tr_win = win.tr_panel.legend_window
            bl_win = win.bl_panel.legend_window
            tr_win.move(20000, 20000)
            bl_win.move(-32000, -32000)
            qapp.processEvents()

            win.set_legends_visible(True)
            qapp.processEvents()

            screens = [s.availableGeometry().getRect()
                       for s in (QtGui.QGuiApplication.screens() or [])]
            self.assertTrue(
                legend_geometry.is_floating_rect_reachable(
                    tr_win.frameGeometry().getRect(), screens
                )
            )
            self.assertTrue(
                legend_geometry.is_floating_rect_reachable(
                    bl_win.frameGeometry().getRect(), screens
                )
            )
            self.assertTrue(tr_win.isVisible())
            self.assertTrue(bl_win.isVisible())
        finally:
            win.new_project(confirm=False)
            win.close()
            win.deleteLater()
            qapp.processEvents()

    def test_retain_before_show_then_show_places_and_owns_legend(self):
        from ta_analyzer.ui_qt.app import create_app

        qapp, win = create_app(
            argv=["ta-data-viewer"],
            lang="EN",
            theme_mode="light",
            load_paths=[SYNTHETIC_CSV],
        )
        try:
            win.retain_kinetics()
            qapp.processEvents()
            # Main window not shown yet -> legend stays hidden & unplaced
            self.assertFalse(win.tr_panel.legend_window.isVisible())
            self.assertFalse(win.tr_panel._legend_window_placed)

            win.show()
            qapp.processEvents()
            self.assertTrue(win.tr_panel.legend_window.isVisible())
            self.assertTrue(win.tr_panel._legend_window_placed)
            if win.windowHandle() is not None and win.tr_panel.legend_window.windowHandle() is not None:
                self.assertIs(
                    win.tr_panel.legend_window.windowHandle().transientParent(),
                    win.windowHandle(),
                )
        finally:
            win.new_project(confirm=False)
            win.close()
            win.deleteLater()
            qapp.processEvents()

    def test_minimize_restore_show_single_and_new_project(self):
        qapp, win = self._create_shown_app([SYNTHETIC_CSV])
        try:
            self._retain_both(win, qapp)

            # Minimize hides floating windows, restore brings them back
            win.showMinimized()
            qapp.processEvents()
            self.assertFalse(win.tr_panel.legend_window.isVisible())

            win.showNormal()
            qapp.processEvents()
            self.assertTrue(win.tr_panel.legend_window.isVisible())

            # Closing both and invoking show_legend_window('tr') only restores TR
            win.tr_panel.legend_window.close()
            win.bl_panel.legend_window.close()
            qapp.processEvents()
            win.show_legend_window("tr")
            qapp.processEvents()
            self.assertTrue(win.tr_panel.legend_window.isVisible())
            self.assertFalse(win.bl_panel.legend_window.isVisible())

            # new_project resets dismissed flags cleanly
            win.new_project(confirm=False)
            qapp.processEvents()
            self.assertFalse(win.tr_panel._legend_window_closed)
            self.assertFalse(win.bl_panel._legend_window_closed)
        finally:
            win.new_project(confirm=False)
            win.close()
            win.deleteLater()
            qapp.processEvents()


if __name__ == "__main__":
    unittest.main()
