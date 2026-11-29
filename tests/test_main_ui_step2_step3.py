# -*- coding: utf-8 -*-
"""Unit, contract, and offscreen Qt tests for Main UI UX Plan Step 2 and Step 3."""
import ast
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

import numpy as np

from ta_analyzer.core.data import Dataset
from ta_analyzer.io import prefs as prefs_mod
from ta_analyzer.ui_qt import icons, pipeline_controller, plot_actions, strings
from tests.test_app_decoupling import APP_PATH, SYNTHETIC_CSV, UI_QT_DIR

_QT_AVAILABLE = False
_QT_SKIP_REASON = "PySide6.QtWidgets is unavailable"
try:
    from PySide6 import QtCore, QtGui, QtWidgets

    _QT_AVAILABLE = True
except Exception as _exc:  # pragma: no cover - depends on host Qt DLLs
    _QT_SKIP_REASON = f"PySide6 unavailable in this environment: {_exc}"


def _make_dataset(name, seed=0):
    rng = np.random.default_rng(seed)
    times = np.array([-1.0, 0.0, 0.5, 2.0, 10.0, 50.0], dtype=float)
    wavelengths = np.array([450.0, 500.0, 550.0, 600.0, 650.0], dtype=float)
    data = 0.01 * rng.standard_normal((wavelengths.size, times.size))
    data[2, 2:] += 0.04 * np.exp(-np.maximum(times[2:], 0.0) / 10.0)
    return Dataset.derived(times, wavelengths, data, name)


class Step2And3ContractTests(unittest.TestCase):
    def test_strings_en_zh_parity_no_empty_and_step2_step3_keys(self):
        en = strings.STRINGS["EN"]
        zh = strings.STRINGS["ZH"]
        self.assertEqual(set(en.keys()), set(zh.keys()))
        for lang_code, table in (("EN", en), ("ZH", zh)):
            for key, val in table.items():
                self.assertTrue(
                    str(val).strip(), f"Empty string for {lang_code}.{key}"
                )

        self.assertIn("middle mouse", en["heat_drag_tooltip"].lower())
        self.assertIn("中键", zh["heat_drag_tooltip"])
        self.assertIn("ctrl", en["ctrl_difference_tip"].lower())
        self.assertIn("ctrl", zh["ctrl_difference_tip"].lower())

        for key in (
            "ctx_ds_background",
            "ctx_ds_chirp",
            "ctx_ds_t0",
            "ctx_ds_smooth",
            "ctx_ds_difference",
            "ctx_ds_expand_group",
            "ctx_ds_collapse_group",
            "ctx_ds_history",
            "ctx_ds_export_csv",
            "ctx_ds_delete_one",
            "ctx_ds_delete_many",
        ):
            self.assertIn(key, en)
            self.assertIn(key, zh)

    def test_app_py_line_budget(self):
        with open(APP_PATH, "r", encoding="utf-8") as handle:
            lines = handle.read().splitlines()
        self.assertLessEqual(len(lines), 2200)

    def test_step2_ast_and_source_contracts(self):
        with open(os.path.join(UI_QT_DIR, "icons.py"), "r", encoding="utf-8") as h:
            icons_src = h.read()
        icons_tree = ast.parse(icons_src)
        icon_fns = {
            n.name: n for n in icons_tree.body if isinstance(n, ast.FunctionDef)
        }
        self.assertIn("_draw_hand_pan", icon_fns)
        self.assertIn('elif kind == "drag":', icons_src)
        self.assertNotIn('kind == "drag"', ast.unparse(icon_fns["_draw_axis_range"]))

        with open(
            os.path.join(UI_QT_DIR, "panels", "profile.py"), "r", encoding="utf-8"
        ) as h:
            profile_src = h.read()
        self.assertIn("pan_pressed = QtCore.Signal(object)", profile_src)
        self.assertIn("pan_dragged = QtCore.Signal(object)", profile_src)
        self.assertIn("pan_released = QtCore.Signal(object)", profile_src)
        self.assertIn("self._mid_pressed = False", profile_src)

        with open(
            os.path.join(UI_QT_DIR, "panels", "heat.py"), "r", encoding="utf-8"
        ) as h:
            heat_src = h.read()
        self.assertIn("self._mid_pan_start = None", heat_src)
        self.assertIn("self.plot.pan_pressed.connect(self._on_mid_pan_pressed)", heat_src)
        self.assertIn("self.plot.pan_dragged.connect(self._on_mid_pan_dragged)", heat_src)
        self.assertIn("self.plot.pan_released.connect(self._on_mid_pan_released)", heat_src)
        self.assertIn("def _pan_from(", heat_src)
        self.assertIn("HEAT_LINE_GRAB_PX = 6", heat_src)

    def test_step3_controller_menu_and_dual_difference_qt_free(self):
        class _FakeAction:
            def __init__(self, text, handler=None):
                self._text = text
                self._handler = handler
                self._object_name = ""
                self._enabled = True

            def setObjectName(self, name):
                self._object_name = name

            def objectName(self):
                return self._object_name

            def text(self):
                return self._text

            def setEnabled(self, val):
                self._enabled = bool(val)

            def isEnabled(self):
                return self._enabled

            def trigger(self):
                if self._handler is not None:
                    self._handler()

        class _FakeMenu:
            def __init__(self, parent=None):
                self._parent = parent
                self._object_name = ""
                self._actions = []
                self.exec_pos = None
                self.deleted = False

            def setObjectName(self, name):
                self._object_name = name

            def objectName(self):
                return self._object_name

            def addAction(self, text, handler=None):
                act = _FakeAction(text, handler)
                self._actions.append(act)
                return act

            def addSeparator(self):
                sep = _FakeAction("")
                sep._is_sep = True
                self._actions.append(sep)
                return sep

            def actions(self):
                return list(self._actions)

            def exec_(self, pos):
                self.exec_pos = pos

            def setParent(self, parent):
                self._parent = parent

            def deleteLater(self):
                self.deleted = True

        fake_qtwidgets = types.SimpleNamespace(
            QMenu=_FakeMenu,
            QDialog=types.SimpleNamespace(Accepted=1, Rejected=0),
            QMessageBox=types.SimpleNamespace(information=mock.Mock()),
        )
        fake_pyside = types.SimpleNamespace(QtWidgets=fake_qtwidgets)

        ds0 = _make_dataset("a.csv", seed=1)
        ds1 = _make_dataset("b.csv", seed=2)
        ds2 = _make_dataset("c.csv", seed=3)

        class _StubPanel:
            def __init__(self, visible_sel, group_map=None, expanded=None):
                self._visible_sel = list(visible_sel)
                self._group_map = dict(group_map or {})
                self._expanded = set(expanded or ())
                self.toggled = []

            def visible_selected_indices(self):
                return list(self._visible_sel)

            def group_head(self, index):
                return self._group_map.get(index)

            def is_group_expanded(self, index):
                head = self.group_head(index)
                return head is not None and head in self._expanded

            def toggle_group(self, index):
                self.toggled.append(index)

        app = types.SimpleNamespace(
            lang="EN",
            data=types.SimpleNamespace(files=[], dataset=None),
            controls_panel=_StubPanel([]),
            open_files=mock.Mock(),
            set_current=mock.Mock(),
            open_background_dialog=mock.Mock(),
            open_chirp_dialog=mock.Mock(),
            open_t0_dialog=mock.Mock(),
            open_smooth_dialog=mock.Mock(),
            open_scaled_difference=mock.Mock(),
            show_pipeline_panel=mock.Mock(),
            export_full_dataset=mock.Mock(),
            delete_selected_dataset=mock.Mock(),
            _last_dataset_menu=None,
        )
        app._build_dataset_list_menu = (
            lambda target_index=None, selected_indices=None: (
                pipeline_controller.build_dataset_list_menu(
                    app, target_index=target_index, selected_indices=selected_indices
                )
            )
        )

        with mock.patch.dict(
            sys.modules, {"PySide6": fake_pyside, "PySide6.QtWidgets": fake_qtwidgets}
        ):
            # Empty list menu -> only Open file; show_dataset_list_context_menu cleans up menu
            built_menus = []
            orig_build = app._build_dataset_list_menu

            def _capture_build(target_index=None, selected_indices=None):
                m = orig_build(target_index=target_index, selected_indices=selected_indices)
                built_menus.append(m)
                return m

            app._build_dataset_list_menu = _capture_build
            ret = pipeline_controller.show_dataset_list_context_menu(
                app, ("gp",), None, []
            )
            self.assertIsNone(ret)
            self.assertEqual(len(built_menus), 1)
            empty_menu = built_menus[0]
            self.assertEqual(empty_menu.objectName(), "dataset_list_menu")
            self.assertEqual(
                [a.objectName() for a in empty_menu.actions()], ["action_ds_open"]
            )
            self.assertEqual(empty_menu.exec_pos, ("gp",))
            self.assertIsNone(empty_menu._parent)
            self.assertTrue(empty_menu.deleted)

            # Non-empty list with group head & dual selection
            app.data.files = [ds0, ds1, ds2]
            app.data.dataset = ds0
            app.controls_panel = _StubPanel(
                [2, 0], group_map={1: 1, 0: 1}, expanded=set()
            )
            menu = pipeline_controller.build_dataset_list_menu(
                app, target_index=1, selected_indices=[2, 0]
            )
            by_name = {a.objectName(): a for a in menu.actions() if a.objectName()}
            self.assertIn("action_ds_toggle_group", by_name)
            self.assertEqual(
                by_name["action_ds_toggle_group"].text(),
                strings.ui_text("EN", "ctx_ds_expand_group"),
            )
            by_name["action_ds_toggle_group"].trigger()
            self.assertEqual(app.controls_panel.toggled, [1])

            # Triggering background activates target 1 first
            def _set_cur(idx, keep_tr=True):
                app.data.dataset = app.data.files[idx]

            app.set_current.side_effect = _set_cur
            by_name["action_ds_background"].trigger()
            app.set_current.assert_called_with(1, keep_tr=True)
            app.open_background_dialog.assert_called_once_with()

            # Triggering difference passes the 2 visible selected datasets in order [ds2, ds0]
            by_name["action_ds_difference"].trigger()
            app.open_scaled_difference.assert_called_once_with(datasets=[ds2, ds0])

            # Delete shows count for 2 selected items
            self.assertEqual(
                by_name["action_ds_delete"].text(),
                strings.ui_text("EN", "ctx_ds_delete_many").format(n=2),
            )
            by_name["action_ds_delete"].trigger()
            app.delete_selected_dataset.assert_called_once_with()

            # Test plot_actions.open_scaled_difference Qt-free
            select_calls = []

            class _FakeSelectDlg:
                def __init__(self, parent, app_arg, opened, default_a=0, default_b=None):
                    select_calls.append((opened, default_a, default_b))

                def exec(self):
                    return 0

            fake_diff_mod = types.SimpleNamespace(
                DifferenceSelectDialog=_FakeSelectDlg,
                open_difference=mock.Mock(return_value="OPENED_DIFF"),
            )
            fake_dialogs_pkg = types.SimpleNamespace(difference=fake_diff_mod)
            with mock.patch.dict(
                sys.modules,
                {
                    "ta_analyzer.ui_qt.dialogs": fake_dialogs_pkg,
                    "ta_analyzer.ui_qt.dialogs.difference": fake_diff_mod,
                },
            ):
                # 2 visible selected -> direct open_difference without dialog
                app.controls_panel = _StubPanel([2, 0])
                res_direct = plot_actions.open_scaled_difference(app)
                self.assertEqual(res_direct, "OPENED_DIFF")
                fake_diff_mod.open_difference.assert_called_once_with(app, ds2, ds0)
                self.assertEqual(select_calls, [])

                # 1 visible selected -> opens DifferenceSelectDialog with default_a=1, default_b=0
                app.controls_panel = _StubPanel([1])
                res_one = plot_actions.open_scaled_difference(app)
                self.assertIsNone(res_one)
                self.assertEqual(len(select_calls), 1)
                self.assertEqual(select_calls[0][1:], (1, 0))


@unittest.skipUnless(_QT_AVAILABLE, _QT_SKIP_REASON)
class Step2OffscreenTests(unittest.TestCase):
    def setUp(self):
        self._tmp_dir = tempfile.TemporaryDirectory()
        self._prefs_file = os.path.join(self._tmp_dir.name, "prefs.json")
        self._env_patch = mock.patch.dict(
            os.environ,
            {
                "QT_QPA_PLATFORM": "offscreen",
                "TA_QT_NO_SPLASH": "1",
                prefs_mod.PREFS_ENV_VAR: self._prefs_file,
            },
            clear=False,
        )
        self._env_patch.start()
        from ta_analyzer.ui_qt.app import create_app

        self.qapp, self.win = create_app(
            argv=["ta-data-viewer"], lang="EN", load_paths=[SYNTHETIC_CSV]
        )
        self.win.resize(1280, 820)
        self.win.show()
        self._pump()
        self.win._mark_workspace_clean()

    def tearDown(self):
        try:
            self.win.new_project(confirm=False)
            self.win.close()
            self._pump()
        except Exception:
            pass
        self._env_patch.stop()
        self._tmp_dir.cleanup()

    def _pump(self):
        QtWidgets.QApplication.processEvents()

    @staticmethod
    def _icon_rgba_bytes(pixmap):
        img = pixmap.toImage().convertToFormat(QtGui.QImage.Format_ARGB32)
        ptr = img.constBits()
        return img, bytes(ptr[: img.sizeInBytes()])

    def test_hand_pan_icon_two_state_transparent_and_distinct_from_arrows(self):
        icon = icons.axis_range_icon("drag", "#64748B", "#2563EB")
        self.assertFalse(icon.isNull())

        pm_off = icon.pixmap(20, 20, QtGui.QIcon.Normal, QtGui.QIcon.Off)
        pm_on = icon.pixmap(20, 20, QtGui.QIcon.Normal, QtGui.QIcon.On)
        img_off, raw_off = self._icon_rgba_bytes(pm_off)
        img_on, raw_on = self._icon_rgba_bytes(pm_on)

        # Transparent corners, non-empty foreground pixels, distinct Off/On colors.
        self.assertEqual(img_off.pixelColor(0, 0).alpha(), 0)
        self.assertEqual(img_on.pixelColor(0, 0).alpha(), 0)
        off_alpha = sum(
            1
            for y in range(20)
            for x in range(20)
            if img_off.pixelColor(x, y).alpha() > 0
        )
        on_alpha = sum(
            1
            for y in range(20)
            for x in range(20)
            if img_on.pixelColor(x, y).alpha() > 0
        )
        self.assertGreater(off_alpha, 20)
        self.assertEqual(off_alpha, on_alpha)
        self.assertNotEqual(raw_off, raw_on)

        # Direct _draw_hand_pan matches Off state and differs from cross arrows.
        direct_img = QtGui.QImage(20, 20, QtGui.QImage.Format_ARGB32)
        direct_img.fill(0)
        p = QtGui.QPainter(direct_img)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        try:
            icons._draw_hand_pan(p, 20, "#64748B")
        finally:
            p.end()
        ptr = direct_img.constBits()
        self.assertEqual(bytes(ptr[: direct_img.sizeInBytes()]), raw_off)

        arrow_img = QtGui.QImage(20, 20, QtGui.QImage.Format_ARGB32)
        arrow_img.fill(0)
        p2 = QtGui.QPainter(arrow_img)
        p2.setRenderHint(QtGui.QPainter.Antialiasing, True)
        try:
            icons._draw_axis_range(p2, 20, "#64748B", "x_all")
        finally:
            p2.end()
        ptr2 = arrow_img.constBits()
        self.assertNotEqual(raw_off, bytes(ptr2[: arrow_img.sizeInBytes()]))

    def test_middle_button_pan_clamped_preserves_mode_crosshair_and_cursor(self):
        heat = self.win.heat_panel
        heat_drag_btn = self.win.findChild(QtWidgets.QAbstractButton, "heat_drag_btn")
        self.assertIsNotNone(heat_drag_btn)
        self.assertFalse(heat_drag_btn.isChecked())
        self.assertIsNone(heat._navigation_mode)

        self.win.select_nearest(550.0, 5.0)
        self._pump()
        orig_wl = self.win.data.wl_idx
        orig_t = self.win.data.t_idx
        orig_seq = heat.plot._press_seq

        # Zoom in so pan has room to move.
        x_full, y_full = heat._data_limits
        x_mid = 0.5 * (x_full[0] + x_full[1])
        y_mid = 0.5 * (y_full[0] + y_full[1])
        x_half = 0.25 * (x_full[1] - x_full[0])
        y_half = 0.25 * (y_full[1] - y_full[0])
        zoomed = ((x_mid - x_half, x_mid + x_half), (y_mid - y_half, y_mid + y_half))
        heat._zoom_to(zoomed)
        self._pump()

        x_span_before = zoomed[0][1] - zoomed[0][0]
        y_span_before = zoomed[1][1] - zoomed[1][0]

        vb_rect = heat.view_box.sceneBoundingRect()
        p_start_scene = vb_rect.center()
        p_mid_scene = QtCore.QPointF(p_start_scene.x() + 28.0, p_start_scene.y() - 18.0)

        p_start_view = QtCore.QPointF(heat.plot.mapFromScene(p_start_scene))
        p_mid_view = QtCore.QPointF(heat.plot.mapFromScene(p_mid_scene))

        ev_press = QtGui.QMouseEvent(
            QtCore.QEvent.MouseButtonPress,
            p_start_view,
            p_start_view,
            QtCore.Qt.MiddleButton,
            QtCore.Qt.MiddleButton,
            QtCore.Qt.NoModifier,
        )
        ev_move = QtGui.QMouseEvent(
            QtCore.QEvent.MouseMove,
            p_mid_view,
            p_mid_view,
            QtCore.Qt.NoButton,
            QtCore.Qt.MiddleButton,
            QtCore.Qt.NoModifier,
        )
        ev_release = QtGui.QMouseEvent(
            QtCore.QEvent.MouseButtonRelease,
            p_mid_view,
            p_mid_view,
            QtCore.Qt.MiddleButton,
            QtCore.Qt.NoButton,
            QtCore.Qt.NoModifier,
        )

        heat.plot.mousePressEvent(ev_press)
        self.assertTrue(heat.plot._mid_pressed)
        self.assertFalse(heat.plot._pressed)
        self.assertEqual(heat.plot._press_seq, orig_seq)
        self.assertEqual(heat.plot.cursor().shape(), QtCore.Qt.ClosedHandCursor)

        heat.plot.mouseMoveEvent(ev_move)
        self._pump()
        self.assertEqual(heat.plot.cursor().shape(), QtCore.Qt.ClosedHandCursor)
        range_after_pan = tuple(tuple(a) for a in heat.view_box.viewRange())
        self.assertNotEqual(range_after_pan, zoomed)
        self.assertAlmostEqual(
            range_after_pan[0][1] - range_after_pan[0][0], x_span_before, places=6
        )
        self.assertAlmostEqual(
            range_after_pan[1][1] - range_after_pan[1][0], y_span_before, places=6
        )

        # Extreme drag past boundary clamps cleanly within _data_limits while preserving span.
        p_extreme_scene = QtCore.QPointF(p_start_scene.x() + 5000.0, p_start_scene.y() - 5000.0)
        p_extreme_view = QtCore.QPointF(heat.plot.mapFromScene(p_extreme_scene))
        ev_extreme = QtGui.QMouseEvent(
            QtCore.QEvent.MouseMove,
            p_extreme_view,
            p_extreme_view,
            QtCore.Qt.NoButton,
            QtCore.Qt.MiddleButton,
            QtCore.Qt.NoModifier,
        )
        heat.plot.mouseMoveEvent(ev_extreme)
        self._pump()
        clamped = tuple(tuple(a) for a in heat.view_box.viewRange())
        self.assertGreaterEqual(clamped[0][0], x_full[0] - 1e-6)
        self.assertLessEqual(clamped[0][1], x_full[1] + 1e-6)
        self.assertGreaterEqual(clamped[1][0], y_full[0] - 1e-6)
        self.assertLessEqual(clamped[1][1], y_full[1] + 1e-6)
        self.assertAlmostEqual(clamped[0][1] - clamped[0][0], x_span_before, places=6)
        self.assertAlmostEqual(clamped[1][1] - clamped[1][0], y_span_before, places=6)

        heat.plot.mouseReleaseEvent(ev_release)
        self._pump()
        self.assertFalse(heat.plot._mid_pressed)
        self.assertIsNone(heat._mid_pan_start)
        self.assertNotEqual(heat.plot.cursor().shape(), QtCore.Qt.ClosedHandCursor)

        # Mode, drag button state, and crosshair remain untouched.
        self.assertFalse(heat_drag_btn.isChecked())
        self.assertIsNone(heat._navigation_mode)
        self.assertEqual((self.win.data.wl_idx, self.win.data.t_idx), (orig_wl, orig_t))

        # Blank-area left click still does NOT move crosshair.
        blank_scene = QtCore.QPointF(
            vb_rect.left() + vb_rect.width() * 0.85,
            vb_rect.top() + vb_rect.height() * 0.85,
        )
        if heat._hover_zone(blank_scene) is None:
            blank_view = QtCore.QPointF(heat.plot.mapFromScene(blank_scene))
            l_press = QtGui.QMouseEvent(
                QtCore.QEvent.MouseButtonPress,
                blank_view,
                blank_view,
                QtCore.Qt.LeftButton,
                QtCore.Qt.LeftButton,
                QtCore.Qt.NoModifier,
            )
            l_rel = QtGui.QMouseEvent(
                QtCore.QEvent.MouseButtonRelease,
                blank_view,
                blank_view,
                QtCore.Qt.LeftButton,
                QtCore.Qt.NoButton,
                QtCore.Qt.NoModifier,
            )
            heat.plot.mousePressEvent(l_press)
            heat.plot.mouseReleaseEvent(l_rel)
            self._pump()
            self.assertEqual((self.win.data.wl_idx, self.win.data.t_idx), (orig_wl, orig_t))

    def test_middle_pan_lost_capture_and_left_middle_overlap_no_double_pan(self):
        heat = self.win.heat_panel
        x_full, y_full = heat._data_limits
        x_mid = 0.5 * (x_full[0] + x_full[1])
        y_mid = 0.5 * (y_full[0] + y_full[1])
        x_half = 0.25 * (x_full[1] - x_full[0])
        y_half = 0.25 * (y_full[1] - y_full[0])
        zoomed = ((x_mid - x_half, x_mid + x_half), (y_mid - y_half, y_mid + y_half))
        heat._zoom_to(zoomed)
        self._pump()

        vb_rect = heat.view_box.sceneBoundingRect()
        p0_scene = vb_rect.center()
        p1_scene = QtCore.QPointF(p0_scene.x() + 24.0, p0_scene.y() - 12.0)
        p0_view = QtCore.QPointF(heat.plot.mapFromScene(p0_scene))
        p1_view = QtCore.QPointF(heat.plot.mapFromScene(p1_scene))

        # 1) Middle press -> UngrabMouse / WindowDeactivate -> no-button move must NOT pan.
        ev_mp = QtGui.QMouseEvent(
            QtCore.QEvent.MouseButtonPress, p0_view, p0_view,
            QtCore.Qt.MiddleButton, QtCore.Qt.MiddleButton, QtCore.Qt.NoModifier,
        )
        heat.plot.mousePressEvent(ev_mp)
        self.assertTrue(heat.plot._mid_pressed)
        self.assertIsNotNone(heat._mid_pan_start)

        QtCore.QCoreApplication.sendEvent(
            heat.plot.viewport(), QtCore.QEvent(QtCore.QEvent.UngrabMouse)
        )
        self.assertFalse(heat.plot._mid_pressed)
        self.assertIsNone(heat._mid_pan_start)
        self.assertNotEqual(heat.plot.cursor().shape(), QtCore.Qt.ClosedHandCursor)

        # Also test no-button move directly canceling a stuck _mid_pressed without UngrabMouse.
        heat.plot.mousePressEvent(ev_mp)
        self.assertTrue(heat.plot._mid_pressed)
        ev_move_nobtn = QtGui.QMouseEvent(
            QtCore.QEvent.MouseMove, p1_view, p1_view,
            QtCore.Qt.NoButton, QtCore.Qt.NoButton, QtCore.Qt.NoModifier,
        )
        heat.plot.mouseMoveEvent(ev_move_nobtn)
        self._pump()
        self.assertFalse(heat.plot._mid_pressed)
        self.assertIsNone(heat._mid_pan_start)
        self.assertEqual(tuple(tuple(a) for a in heat.view_box.viewRange()), zoomed)

        # 2) Drag mode: left press -> middle press -> move -> middle release -> left release
        # must apply displacement ONCE, not twice.
        heat._set_navigation_mode("drag")
        heat._zoom_to(zoomed)
        self._pump()

        expected_dx = (
            heat.view_box.mapSceneToView(p0_scene).x()
            - heat.view_box.mapSceneToView(p1_scene).x()
        )
        ev_lp = QtGui.QMouseEvent(
            QtCore.QEvent.MouseButtonPress, p0_view, p0_view,
            QtCore.Qt.LeftButton, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier,
        )
        ev_mp_both = QtGui.QMouseEvent(
            QtCore.QEvent.MouseButtonPress, p0_view, p0_view,
            QtCore.Qt.MiddleButton,
            QtCore.Qt.LeftButton | QtCore.Qt.MiddleButton,
            QtCore.Qt.NoModifier,
        )
        ev_mv_both = QtGui.QMouseEvent(
            QtCore.QEvent.MouseMove, p1_view, p1_view,
            QtCore.Qt.NoButton,
            QtCore.Qt.LeftButton | QtCore.Qt.MiddleButton,
            QtCore.Qt.NoModifier,
        )
        ev_mr = QtGui.QMouseEvent(
            QtCore.QEvent.MouseButtonRelease, p1_view, p1_view,
            QtCore.Qt.MiddleButton, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier,
        )
        ev_lr = QtGui.QMouseEvent(
            QtCore.QEvent.MouseButtonRelease, p1_view, p1_view,
            QtCore.Qt.LeftButton, QtCore.Qt.NoButton, QtCore.Qt.NoModifier,
        )

        heat.plot.mousePressEvent(ev_lp)
        heat.plot.mousePressEvent(ev_mp_both)
        heat.plot.mouseMoveEvent(ev_mv_both)
        self._pump()
        range_after_move = tuple(tuple(a) for a in heat.view_box.viewRange())

        heat.plot.mouseReleaseEvent(ev_mr)
        heat.plot.mouseReleaseEvent(ev_lr)
        self._pump()
        range_after_release = tuple(tuple(a) for a in heat.view_box.viewRange())

        self.assertAlmostEqual(
            range_after_move[0][0] - zoomed[0][0], expected_dx, places=4
        )
        self.assertAlmostEqual(
            range_after_release[0][0], range_after_move[0][0], places=5
        )
        self.assertAlmostEqual(
            range_after_release[1][0], range_after_move[1][0], places=5
        )
        heat._set_navigation_mode(None)

        # 3) Left double-click during active middle pan must NOT reset zoom.
        heat._zoom_to(zoomed)
        self._pump()
        heat.plot.mousePressEvent(ev_mp)
        self.assertTrue(heat.plot._mid_pressed)
        ev_ldbl = QtGui.QMouseEvent(
            QtCore.QEvent.MouseButtonDblClick, p0_view, p0_view,
            QtCore.Qt.LeftButton,
            QtCore.Qt.LeftButton | QtCore.Qt.MiddleButton,
            QtCore.Qt.NoModifier,
        )
        heat.plot.mouseDoubleClickEvent(ev_ldbl)
        self._pump()
        self.assertEqual(tuple(tuple(a) for a in heat.view_box.viewRange()), zoomed)
        self.assertTrue(heat.plot._mid_pressed)
        ev_mrel = QtGui.QMouseEvent(
            QtCore.QEvent.MouseButtonRelease, p0_view, p0_view,
            QtCore.Qt.MiddleButton, QtCore.Qt.NoButton, QtCore.Qt.NoModifier,
        )
        heat.plot.mouseReleaseEvent(ev_mrel)
        self._pump()

        # 4) Left press -> UngrabMouse -> no-button move -> new middle press succeeds.
        heat._zoom_to(zoomed)
        self._pump()
        heat.plot.mousePressEvent(ev_lp)
        self.assertTrue(heat.plot._pressed)
        QtCore.QCoreApplication.sendEvent(
            heat.plot.viewport(), QtCore.QEvent(QtCore.QEvent.UngrabMouse)
        )
        self.assertFalse(heat.plot._pressed)
        heat.plot.mouseMoveEvent(ev_move_nobtn)
        heat.plot.mousePressEvent(ev_mp)
        self.assertTrue(heat.plot._mid_pressed)
        ev_mmv = QtGui.QMouseEvent(
            QtCore.QEvent.MouseMove, p1_view, p1_view,
            QtCore.Qt.NoButton, QtCore.Qt.MiddleButton, QtCore.Qt.NoModifier,
        )
        heat.plot.mouseMoveEvent(ev_mmv)
        self._pump()
        self.assertNotEqual(tuple(tuple(a) for a in heat.view_box.viewRange()), zoomed)
        heat.plot.mouseReleaseEvent(ev_mrel)
        self._pump()
        self.assertFalse(heat.plot._mid_pressed)

        # 5) Dragging heatmap crosshair then losing capture via no-button move flushes current curve.
        heat._set_navigation_mode(None)
        heat.reset_zoom()
        self.win.select_nearest(510.0, 5.0)
        self._pump()
        pos_map = heat.crosshair_scene_positions()
        vline_view = QtCore.QPointF(heat.plot.mapFromScene(pos_map["vertical"]))
        target_wl_scene = heat.view_box.mapViewToScene(
            QtCore.QPointF(550.0, float(heat.crosshair_positions()[1]))
        )
        target_wl_view = QtCore.QPointF(heat.plot.mapFromScene(target_wl_scene))
        heat.plot.mousePressEvent(QtGui.QMouseEvent(
            QtCore.QEvent.MouseButtonPress, vline_view, vline_view,
            QtCore.Qt.LeftButton, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier,
        ))
        self.assertTrue(heat.is_dragging())
        heat._last_drag = 0.0
        self.win._last_drag_curve_time = 1e18  # force curve redraw throttling during drag
        heat.plot.mouseMoveEvent(QtGui.QMouseEvent(
            QtCore.QEvent.MouseMove, target_wl_view, target_wl_view,
            QtCore.Qt.NoButton, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier,
        ))
        dragged_wl_idx = self.win.data.wl_idx
        heat.plot.mouseMoveEvent(QtGui.QMouseEvent(
            QtCore.QEvent.MouseMove, target_wl_view, target_wl_view,
            QtCore.Qt.NoButton, QtCore.Qt.NoButton, QtCore.Qt.NoModifier,
        ))
        self._pump()
        self.assertFalse(heat.plot._pressed)
        self.assertFalse(heat.is_dragging())
        expected_tr_label = "%.2f nm" % float(
            self.win.data.dataset.wavelengths[dragged_wl_idx]
        )
        self.assertEqual(self.win.tr_panel._current_curve.opts.get("name"), expected_tr_label)

        # 6) Switching dataset or entering placeholder mid-pan resets widget, panel, and cursor.
        heat.plot.mousePressEvent(ev_mp)
        self.assertTrue(heat.plot._mid_pressed)
        self.assertEqual(heat.plot.cursor().shape(), QtCore.Qt.ClosedHandCursor)
        ds_alt = _make_dataset("alt.csv", seed=9)
        self.win._ensure_node_id(ds_alt)
        self.win.data.files.append(ds_alt)
        self.win.set_current(len(self.win.data.files) - 1)
        self._pump()
        self.assertFalse(heat.plot._mid_pressed)
        self.assertIsNone(heat._mid_pan_start)
        self.assertNotEqual(heat.plot.cursor().shape(), QtCore.Qt.ClosedHandCursor)

        heat.plot.mousePressEvent(ev_mp)
        self.assertTrue(heat.plot._mid_pressed)
        heat.set_placeholder()
        self._pump()
        self.assertFalse(heat.plot._mid_pressed)
        self.assertIsNone(heat._mid_pan_start)
        self.assertEqual(heat.plot.cursor().shape(), QtCore.Qt.ArrowCursor)


@unittest.skipUnless(_QT_AVAILABLE, _QT_SKIP_REASON)
class Step3OffscreenTests(unittest.TestCase):
    def setUp(self):
        self._tmp_dir = tempfile.TemporaryDirectory()
        self._prefs_file = os.path.join(self._tmp_dir.name, "prefs.json")
        self._env_patch = mock.patch.dict(
            os.environ,
            {
                "QT_QPA_PLATFORM": "offscreen",
                "TA_QT_NO_SPLASH": "1",
                prefs_mod.PREFS_ENV_VAR: self._prefs_file,
            },
            clear=False,
        )
        self._env_patch.start()
        from ta_analyzer.ui_qt.app import create_app

        self.qapp, self.win = create_app(argv=["ta-data-viewer"], lang="EN")
        self.win.resize(1280, 820)
        self.win.show()
        self._pump()

    def tearDown(self):
        try:
            self.win.new_project(confirm=False)
            self.win.close()
            self._pump()
        except Exception:
            pass
        self._env_patch.stop()
        self._tmp_dir.cleanup()

    def _pump(self):
        QtWidgets.QApplication.processEvents()

    def _load_three_datasets(self):
        ds0 = _make_dataset("alpha.csv", seed=1)
        ds1 = _make_dataset("beta.csv", seed=2)
        ds2 = _make_dataset("gamma.csv", seed=3)
        self.win._ensure_node_id(ds0)
        self.win._ensure_node_id(ds1)
        self.win._ensure_node_id(ds2)
        self.win.data.files = [ds0, ds1, ds2]
        self.win.set_current(0)
        self._pump()
        return ds0, ds1, ds2

    @staticmethod
    def _action_by_name(menu, object_name):
        return next(
            (a for a in menu.actions() if a.objectName() == object_name), None
        )

    def _trigger_context_menu_and_build(self, pos):
        """Invoke controls_panel right-click handler, capture emitted args, and build menu for inspection."""
        panel = self.win.controls_panel
        captured = []

        def _capture(gp, target_idx, sel_indices):
            captured.append((gp, target_idx, list(sel_indices or ())))

        panel.context_menu_requested.connect(_capture)
        try:
            with mock.patch.object(QtWidgets.QMenu, "exec_", return_value=None):
                panel._on_file_list_context_menu(pos)
        finally:
            panel.context_menu_requested.disconnect(_capture)
        self._pump()
        self.assertEqual(len(captured), 1)
        _gp, target_idx, sel_indices = captured[0]
        menu = self.win._build_dataset_list_menu(
            target_index=target_idx, selected_indices=sel_indices
        )
        self.addCleanup(lambda m=menu: (m.setParent(None), m.deleteLater()))
        return menu, target_idx, sel_indices

    def test_controls_layout_contract_unchanged(self):
        panel = self.win.controls_panel
        self.assertEqual(panel.layout().count(), 4)
        top_row = panel.layout().itemAt(0).widget()
        buttons = top_row.findChildren(QtWidgets.QAbstractButton)
        names = [b.objectName() for b in buttons]
        self.assertEqual(
            names,
            [
                "open_csv_button",
                "chirp_button",
                "difference_button",
                "delete_dataset_button",
            ],
        )

    def test_context_menu_is_released_after_close(self):
        self._load_three_datasets()
        panel = self.win.controls_panel
        fl = panel.file_list
        fl.clearSelection()
        fl.item(0).setSelected(True)
        fl.item(2).setSelected(True)
        self._pump()
        pos = fl.visualItemRect(fl.item(0)).center()
        destroyed_count = [0]
        orig_build = self.win._build_dataset_list_menu

        def _track_build(target_index=None, selected_indices=None):
            menu = orig_build(
                target_index=target_index, selected_indices=selected_indices
            )
            menu.destroyed.connect(lambda *_a: destroyed_count.__setitem__(0, destroyed_count[0] + 1))
            return menu

        with mock.patch.object(self.win, "_build_dataset_list_menu", side_effect=_track_build), \
                mock.patch.object(QtWidgets.QMenu, "exec_", return_value=None):
            for _ in range(5):
                panel._on_file_list_context_menu(pos)
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        self._pump()
        leaked = self.win.findChildren(QtWidgets.QMenu, "dataset_list_menu")
        self.assertEqual(len(leaked), 0)
        self.assertEqual(destroyed_count[0], 5)

    def test_empty_and_blank_area_context_menu_only_has_open_file(self):
        panel = self.win.controls_panel
        # Empty list right-click
        menu, target_idx, sel_indices = self._trigger_context_menu_and_build(
            QtCore.QPoint(10, 10)
        )
        self.assertIsNone(target_idx)
        self.assertEqual(sel_indices, [])
        self.assertEqual(menu.objectName(), "dataset_list_menu")
        actions = [a for a in menu.actions() if not a.isSeparator()]
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0].objectName(), "action_ds_open")
        self.assertEqual(actions[0].text(), strings.ui_text("EN", "act_file_open"))

        # Non-empty list, click blank space well below rows
        self._load_three_datasets()
        blank_pos = QtCore.QPoint(10, panel.file_list.viewport().height() - 4)
        self.assertIsNone(panel.file_list.itemAt(blank_pos))
        menu_blank, target_blank, sel_blank = self._trigger_context_menu_and_build(
            blank_pos
        )
        self.assertIsNone(target_blank)
        self.assertEqual(sel_blank, [])
        actions_blank = [a for a in menu_blank.actions() if not a.isSeparator()]
        self.assertEqual([a.objectName() for a in actions_blank], ["action_ds_open"])

    def test_right_click_selection_rules_and_group_toggle(self):
        ds0, ds1, ds2 = self._load_three_datasets()
        panel = self.win.controls_panel
        fl = panel.file_list

        # Select row 0 and row 1
        fl.setCurrentRow(0)
        fl.item(1).setSelected(True)
        self._pump()
        self.assertEqual(panel.visible_selected_indices(), [0, 1])

        # Right-click unselected row 2 -> switches selection to single row 2
        rect2 = fl.visualItemRect(fl.item(2))
        _menu2, target2, sel2 = self._trigger_context_menu_and_build(rect2.center())
        self.assertEqual(target2, 2)
        self.assertEqual(sel2, [2])
        self.assertEqual(panel.visible_selected_indices(), [2])
        self.assertIs(self.win.data.dataset, ds2)

        # Multi-select rows 0 and 2, right-click row 0 (already selected) -> preserves multi-select
        fl.item(0).setSelected(True)
        fl.item(2).setSelected(True)
        self._pump()
        rect0 = fl.visualItemRect(fl.item(0))
        menu_multi, target0, sel0 = self._trigger_context_menu_and_build(rect0.center())
        self.assertEqual(target0, 0)
        self.assertEqual(sel0, [0, 2])
        self.assertEqual(panel.visible_selected_indices(), [0, 2])
        self.assertIsNone(self._action_by_name(menu_multi, "action_ds_toggle_group"))

        # Make ds0 a source node ("s1") and ds1 a background_subtract step ("n1") so a collapsible group forms
        ds0.is_derived = False
        ds0.node_id = "s1"
        ds1.is_derived = True
        ds1.op = "background_subtract"
        ds1.parent_id = "s1"
        ds1.node_id = "n1"
        self.win.pipeline = [
            {
                "id": "n1",
                "op": "background_subtract",
                "inputs": ["s1"],
                "params": {"n": 1},
            }
        ]
        self.win._sync_file_list()
        self._pump()

        # Visible rows: row 0 is group head ds1 (index 1), row 1 is ds2 (index 2)
        self.assertEqual(fl.count(), 2)
        head_row_rect = fl.visualItemRect(fl.item(0))
        menu_collapsed, target_head, _ = self._trigger_context_menu_and_build(
            head_row_rect.center()
        )
        self.assertEqual(target_head, 1)
        fold_act = self._action_by_name(menu_collapsed, "action_ds_toggle_group")
        self.assertIsNotNone(fold_act)
        self.assertEqual(
            fold_act.text(), strings.ui_text("EN", "ctx_ds_expand_group")
        )
        fold_act.trigger()
        self._pump()
        self.assertTrue(panel.is_group_expanded(1))
        self.assertEqual(fl.count(), 3)

        # Right-click again when expanded -> shows Collapse
        menu_expanded, _, _ = self._trigger_context_menu_and_build(
            fl.visualItemRect(fl.item(0)).center()
        )
        fold_act2 = self._action_by_name(menu_expanded, "action_ds_toggle_group")
        self.assertEqual(
            fold_act2.text(), strings.ui_text("EN", "ctx_ds_collapse_group")
        )
        fold_act2.trigger()
        self._pump()
        self.assertFalse(panel.is_group_expanded(1))
        self.assertEqual(fl.count(), 2)

        # Non-group row (ds2 at row 1) does NOT show fold toggle action
        menu_nongroup, _, _ = self._trigger_context_menu_and_build(
            fl.visualItemRect(fl.item(1)).center()
        )
        self.assertIsNone(
            self._action_by_name(menu_nongroup, "action_ds_toggle_group")
        )

    def test_dual_selection_direct_difference_and_preselected_fallback(self):
        from ta_analyzer.ui_qt.dialogs import difference as difference_dialog

        ds0, ds1, ds2 = self._load_three_datasets()
        panel = self.win.controls_panel
        fl = panel.file_list

        # Ctrl-select rows 2 and 0 -> visible order is top-to-bottom (row 0 = ds0, row 2 = ds2)
        fl.clearSelection()
        fl.item(0).setSelected(True)
        fl.item(2).setSelected(True)
        self._pump()
        self.assertEqual(panel.visible_selected_indices(), [0, 2])

        with mock.patch.object(
            difference_dialog, "open_difference", return_value="DIFF_OK"
        ) as m_open, mock.patch.object(
            difference_dialog.DifferenceSelectDialog, "exec"
        ) as m_dlg:
            res = self.win.open_scaled_difference()
            self.assertEqual(res, "DIFF_OK")
            m_dlg.assert_not_called()
            m_open.assert_called_once()
            self.assertIs(m_open.call_args.args[1], ds0)
            self.assertIs(m_open.call_args.args[2], ds2)

        # Context menu Scaled Difference on same 2-selection also opens directly
        menu_ctx, _, _ = self._trigger_context_menu_and_build(
            fl.visualItemRect(fl.item(2)).center()
        )
        diff_act = self._action_by_name(menu_ctx, "action_ds_difference")
        with mock.patch.object(
            difference_dialog, "open_difference", return_value="DIFF_CTX"
        ) as m_open2, mock.patch.object(
            difference_dialog.DifferenceSelectDialog, "exec"
        ) as m_dlg2:
            diff_act.trigger()
            m_dlg2.assert_not_called()
            m_open2.assert_called_once()
            self.assertIs(m_open2.call_args.args[1], ds0)
            self.assertIs(m_open2.call_args.args[2], ds2)

        # Single selection (row 1 = ds1) opens DifferenceSelectDialog with Data A = 1, Data B = 0
        fl.clearSelection()
        fl.setCurrentRow(1)
        self._pump()
        captured = {}

        def _fake_exec(dlg_self):
            captured["a"] = dlg_self.combo_a.currentIndex()
            captured["b"] = dlg_self.combo_b.currentIndex()
            return QtWidgets.QDialog.Rejected

        with mock.patch.object(difference_dialog.DifferenceSelectDialog, "exec", new=_fake_exec):
            self.assertIsNone(self.win.open_scaled_difference())
        self.assertEqual(captured, {"a": 1, "b": 0})

        # 3-selection opens DifferenceSelectDialog using current active dataset as Data A
        fl.item(0).setSelected(True)
        fl.item(1).setSelected(True)
        fl.item(2).setSelected(True)
        self.win.set_current(2)
        self._pump()
        captured3 = {}

        def _fake_exec3(dlg_self):
            captured3["a"] = dlg_self.combo_a.currentIndex()
            captured3["b"] = dlg_self.combo_b.currentIndex()
            return QtWidgets.QDialog.Rejected

        with mock.patch.object(difference_dialog.DifferenceSelectDialog, "exec", new=_fake_exec3):
            self.assertIsNone(self.win.open_scaled_difference())
        self.assertEqual(captured3, {"a": 2, "b": 0})

    def test_context_menu_actions_activate_target_and_delegate(self):
        ds0, ds1, ds2 = self._load_three_datasets()
        self.assertIs(self.win.data.dataset, ds0)
        panel = self.win.controls_panel
        fl = panel.file_list

        # Right-click row 2 (ds2) while ds0 is active -> activates ds2, then triggers actions
        rect2 = fl.visualItemRect(fl.item(2))
        menu, _, _ = self._trigger_context_menu_and_build(rect2.center())
        self.assertIs(self.win.data.dataset, ds2)

        # Reset active dataset to ds0 without changing menu target_idx=2 to verify _activate_target()
        self.win.data.dataset = ds0
        for action_name, method_name, expected_args in (
            ("action_ds_background", "open_background_dialog", ()),
            ("action_ds_chirp", "open_chirp_dialog", ()),
            ("action_ds_t0", "open_t0_dialog", ()),
            ("action_ds_smooth", "open_smooth_dialog", ()),
            ("action_ds_export_csv", "export_full_dataset", ()),
        ):
            self.win.data.dataset = ds0
            act = self._action_by_name(menu, action_name)
            self.assertIsNotNone(act, action_name)
            with mock.patch.object(self.win, method_name) as m_fn:
                act.trigger()
                m_fn.assert_called_once_with(*expected_args)
                self.assertIs(self.win.data.dataset, ds2)

        act_hist = self._action_by_name(menu, "action_ds_history")
        with mock.patch.object(self.win, "show_pipeline_panel") as m_hist:
            act_hist.trigger()
            m_hist.assert_called_once_with("history")

        act_del = self._action_by_name(menu, "action_ds_delete")
        with mock.patch.object(self.win, "delete_selected_dataset") as m_del:
            act_del.trigger()
            m_del.assert_called_once_with()

        # Verify ZH menu labels
        self.win.set_language("ZH")
        self._pump()
        menu_zh, _, _ = self._trigger_context_menu_and_build(rect2.center())
        self.assertEqual(
            self._action_by_name(menu_zh, "action_ds_background").text(),
            strings.ui_text("ZH", "ctx_ds_background"),
        )
        self.assertEqual(
            self._action_by_name(menu_zh, "action_ds_delete").text(),
            strings.ui_text("ZH", "ctx_ds_delete_one"),
        )


if __name__ == "__main__":
    unittest.main()
