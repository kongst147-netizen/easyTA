# -*- coding: utf-8 -*-
"""Unit, contract, and offscreen Qt tests for Main UI UX Plan Step 1."""
import os
import types
import unittest
from unittest import mock

import numpy as np

from ta_analyzer.core import data as core_data
from ta_analyzer.ui_qt import retained_ops, strings, theme, view_controller
from ta_analyzer.ui_qt.state import CURRENT_CURVE_KEY, AppState
from tests.test_app_decoupling import APP_PATH, SYNTHETIC_CSV

# Set this during discovery, before any test starts the shared QApplication.
if os.name == "nt" and os.path.isdir(r"C:\Windows\Fonts"):
    os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

_QT_AVAILABLE = False
_QT_SKIP_REASON = "PySide6.QtWidgets is unavailable"
try:
    from PySide6 import QtCore, QtGui, QtWidgets

    _QT_AVAILABLE = True
except Exception as _exc:  # pragma: no cover - depends on host Qt DLLs
    _QT_SKIP_REASON = f"PySide6 unavailable in this environment: {_exc}"


class _FakeControlPanel:
    def __init__(self, which):
        self.which = which
        self.can_reset_zoom = None
        self.retain_enabled = None
        self.sync_scale_enabled = None
        self.tool_states = {}
        self.view_states = []

    def set_view_state(self, state):
        self.view_states.append(state)

    def set_tool_state(self, key, active):
        self.tool_states[key] = bool(active)

    def set_can_reset_zoom(self, enabled):
        self.can_reset_zoom = bool(enabled)

    def set_retain_enabled(self, enabled):
        self.retain_enabled = bool(enabled)

    def set_sync_scale_enabled(self, enabled):
        self.sync_scale_enabled = bool(enabled)


class _FakeHeatPanel:
    def __init__(self):
        self.placeholder = False
        self.center_zero = True

    def set_placeholder(self):
        self.placeholder = True

    def set_color_center_zero(self, enabled):
        self.center_zero = bool(enabled)


class _FakeControlsPanel:
    def set_cmap(self, _name):
        pass


class _FakeStep1App:
    """Minimal Qt-free app harness for testing Step 1 controller logic."""

    def __init__(self):
        self.state = AppState()
        self.data = self.state.data
        self.view = self.state.view
        self.ranges = self.state.ranges
        self.retained = self.state.retained
        self.lang = "EN"
        self.tr_panel = _FakeControlPanel("tr")
        self.bl_panel = _FakeControlPanel("bl")
        self.heat_panel = _FakeHeatPanel()
        self.controls_panel = _FakeControlsPanel()
        self.tr_panel.set_placeholder = lambda: None
        self.tr_panel.set_current_source = lambda _ds: None
        self.tr_panel.render_fit_overlays = lambda *_args: None
        self.tr_panel._marker = types.SimpleNamespace(setVisible=lambda _v: None)
        self.bl_panel.set_placeholder = lambda: None
        self.bl_panel._marker = types.SimpleNamespace(setVisible=lambda _v: None)
        self._global_kinetics_fit_action = types.SimpleNamespace(
            setEnabled=lambda _v: None
        )
        self.redraw_tr_calls = 0
        self.redraw_bl_calls = 0
        self.undo_labels = []
        self.title_updates = 0

    def _norm_active(self, _which):
        return False

    def _tr_view_dataset(self):
        return self.data.tr_dataset or self.data.dataset

    def _tr_wl_index(self):
        return self.data.tr_wl_idx

    def _current_tr_label(self):
        return "550.0 nm"

    def _current_bl_label(self):
        return "1.00 ps"

    def _plot_spec(self):
        return {}

    def is_avg_band_active(self, _which=None):
        return False

    def cancel_avg_band(self):
        pass

    def _push_undo(self, label):
        self.undo_labels.append(label)

    def _update_window_title(self):
        self.title_updates += 1

    def _sync_kinetics_fit_actions(self):
        pass

    def _sync_kinetics_fit_history(self):
        pass

    def _sync_global_kinetics_fit(self):
        pass

    def _sync_peak_tracking_dialog(self):
        pass

    def _global_kinetics_fit_enabled(self):
        return False

    def _sync_unit_actions(self):
        pass

    def _sync_wl_actions(self):
        pass

    def _sync_heatmap_actions(self):
        pass

    def _update_status(self):
        pass

    def redraw_tr(self):
        self.redraw_tr_calls += 1
        self._sync_toolbars()

    def redraw_bl(self):
        self.redraw_bl_calls += 1
        self._sync_toolbars()

    def _sync_toolbars(self):
        view_controller.sync_toolbars(self)


class Step1StringsThemeAndControllerUnitTests(unittest.TestCase):
    def test_strings_en_zh_parity_and_step1_keys(self):
        en = strings.STRINGS["EN"]
        zh = strings.STRINGS["ZH"]
        self.assertEqual(set(en.keys()), set(zh.keys()))
        for lang_code, table in (("EN", en), ("ZH", zh)):
            for key, val in table.items():
                self.assertTrue(str(val).strip(), f"Empty string for {lang_code}.{key}")

        expected_en = {
            "spectrum_sync_btn": "Sync → Color",
            "profile_avg_btn": "Avg",
            "profile_retain_btn": "+ Retain",
            "auto_range_auto": "Auto ▾",
            "auto_range_all": "All ▾",
            "auto_range_manual": "Manual ▾",
        }
        expected_zh = {
            "spectrum_sync_btn": "同步至色标",
            "profile_avg_btn": "均值",
            "profile_retain_btn": "＋保留",
            "auto_range_auto": "自动 ▾",
            "auto_range_all": "全曲线 ▾",
            "auto_range_manual": "手动 ▾",
        }
        for key, val in expected_en.items():
            self.assertEqual(en[key], val)
        for key, val in expected_zh.items():
            self.assertEqual(zh[key], val)

        for key in (
            "profile_retain_tip_tr",
            "profile_retain_tip_bl",
            "auto_range_tip",
            "auto_range_menu_y_cur",
            "auto_range_menu_y_all",
            "auto_range_menu_x_cur",
            "auto_range_menu_x_all",
            "auto_range_menu_reset",
        ):
            self.assertIn(key, en)
            self.assertIn(key, zh)
        self.assertIn("Ctrl+X", en["profile_retain_tip_tr"])
        self.assertIn("Ctrl+X", zh["profile_retain_tip_tr"])
        self.assertIn("Ctrl+S", en["profile_retain_tip_bl"])
        self.assertIn("Ctrl+S", zh["profile_retain_tip_bl"])

    def test_qss_selectors_and_app_wiring_contract(self):
        tpl = theme.QSS_TEMPLATE.template
        for selector in (
            "QToolButton#tr_auto_range_btn",
            "QToolButton#bl_auto_range_btn",
            "QPushButton#tr_avg_btn",
            "QPushButton#bl_avg_btn",
            "QToolButton#tr_retain_button",
            "QToolButton#bl_retain_button",
            "QFrame#tr_badge",
            "QFrame#bl_badge",
        ):
            self.assertIn(selector, tpl)

        with open(APP_PATH, "r", encoding="utf-8") as handle:
            app_src = handle.read()
        self.assertLessEqual(len(app_src.splitlines()), 2200)
        self.assertIn("self.tr_panel.retain_requested.connect(self.retain_kinetics)", app_src)
        self.assertIn("self.bl_panel.retain_requested.connect(self.retain_spectrum)", app_src)

    def test_cur_and_legend_bidirectional_sync_and_toolbar_flags(self):
        app = _FakeStep1App()
        # Empty dataset -> redraw_all disables retain & reset zoom
        view_controller.redraw_all(app)
        self.assertFalse(app.tr_panel.can_reset_zoom)
        self.assertFalse(app.bl_panel.can_reset_zoom)
        self.assertFalse(app.tr_panel.retain_enabled)
        self.assertFalse(app.bl_panel.retain_enabled)

        # Load synthetic dataset -> sync_toolbars enables retain
        app.data.dataset = core_data.Dataset(SYNTHETIC_CSV)
        app.data.wl_idx = 0
        app.data.t_idx = 0
        view_controller.sync_toolbars(app)
        self.assertTrue(app.tr_panel.retain_enabled)
        self.assertTrue(app.bl_panel.retain_enabled)
        self.assertFalse(app.tr_panel.can_reset_zoom)
        self.assertFalse(app.bl_panel.can_reset_zoom)

        app.ranges.tr_xlim = (1.0, 10.0)
        view_controller.sync_toolbars(app)
        self.assertTrue(app.tr_panel.can_reset_zoom)
        self.assertFalse(app.bl_panel.can_reset_zoom)

        # Cur toggle -> updates CURRENT_CURVE_KEY in tr_hidden / bl_hidden
        view_controller.on_show_tr_changed(app, False)
        self.assertFalse(app.view.show_current_tr)
        self.assertIn(CURRENT_CURVE_KEY, app.retained.tr_hidden)
        view_controller.on_show_tr_changed(app, True)
        self.assertTrue(app.view.show_current_tr)
        self.assertNotIn(CURRENT_CURVE_KEY, app.retained.tr_hidden)

        view_controller.on_show_bl_changed(app, False)
        self.assertFalse(app.view.show_current_bl)
        self.assertIn(CURRENT_CURVE_KEY, app.retained.bl_hidden)
        view_controller.on_show_bl_changed(app, True)
        self.assertTrue(app.view.show_current_bl)
        self.assertNotIn(CURRENT_CURVE_KEY, app.retained.bl_hidden)

        # remove_current_* -> updates both show_current_* and hidden set
        retained_ops.remove_current_kinetics(app)
        self.assertFalse(app.view.show_current_tr)
        self.assertIn(CURRENT_CURVE_KEY, app.retained.tr_hidden)
        retained_ops.remove_current_spectrum(app)
        self.assertFalse(app.view.show_current_bl)
        self.assertIn(CURRENT_CURVE_KEY, app.retained.bl_hidden)

        # Legend checkbox -> updates show_current_* symmetrically
        retained_ops.on_legend_hidden(app, "tr", CURRENT_CURVE_KEY, False)
        self.assertTrue(app.view.show_current_tr)
        self.assertNotIn(CURRENT_CURVE_KEY, app.retained.tr_hidden)
        retained_ops.on_legend_hidden(app, "tr", CURRENT_CURVE_KEY, True)
        self.assertFalse(app.view.show_current_tr)
        self.assertIn(CURRENT_CURVE_KEY, app.retained.tr_hidden)

        retained_ops.on_legend_hidden(app, "bl", CURRENT_CURVE_KEY, False)
        self.assertTrue(app.view.show_current_bl)
        self.assertNotIn(CURRENT_CURVE_KEY, app.retained.bl_hidden)
        retained_ops.on_legend_hidden(app, "bl", CURRENT_CURVE_KEY, True)
        self.assertFalse(app.view.show_current_bl)
        self.assertIn(CURRENT_CURVE_KEY, app.retained.bl_hidden)


@unittest.skipUnless(_QT_AVAILABLE, _QT_SKIP_REASON)
class OffscreenMainUIStep1Tests(unittest.TestCase):
    def setUp(self):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        os.environ["TA_QT_NO_SPLASH"] = "1"
        from ta_analyzer.ui_qt.app import create_app

        self.qt_app, self.win = create_app(theme_mode="light", lang="EN")
        self.win.resize(1040, 743)
        self.win.show()
        self.qt_app.processEvents()

    def tearDown(self):
        try:
            self.win.new_project(confirm=False)
            self.win.close()
            self.win.deleteLater()
            self.qt_app.processEvents()
        except Exception:
            pass

    def _pump(self):
        self.qt_app.processEvents()
        self.qt_app.processEvents()

    @staticmethod
    def _widget_text_fits(widget):
        fm = widget.fontMetrics()
        if isinstance(widget, QtWidgets.QComboBox):
            txt = widget.currentText()
            return widget.width() >= fm.horizontalAdvance(txt) + 12
        if isinstance(widget, QtWidgets.QCheckBox):
            txt = widget.text()
            return widget.width() >= fm.horizontalAdvance(txt) + 14
        if isinstance(widget, QtWidgets.QLineEdit):
            txt = widget.text()
            return widget.width() >= fm.horizontalAdvance(txt) + 8
        if isinstance(widget, (QtWidgets.QPushButton, QtWidgets.QToolButton)):
            txt = widget.text().replace("&", "")
            has_icon = not widget.icon().isNull()
            if not txt:
                return widget.width() >= (widget.iconSize().width() + 4 if has_icon else 1)
            icon_w = widget.iconSize().width() + 2 if has_icon else 0
            return widget.width() >= fm.horizontalAdvance(txt) + icon_w + 6
        if isinstance(widget, QtWidgets.QLabel):
            return widget.width() >= fm.horizontalAdvance(widget.text())
        return True

    def test_minimum_window_1040x743_badge_layout_no_overlap_or_clipping(self):
        win = self.win
        win.load_paths([SYNTHETIC_CSV], show_errors=False)
        win.resize(1040, 743)
        self._pump()

        # Test a long 4-digit wavelength and negative time value too
        win.tr_panel.set_selection_text(1190.13)
        win.bl_panel.set_selection_text(-12.345)
        self._pump()

        for theme_mode in ("light", "dark"):
            win.set_theme(theme_mode, persist=False)
            for lang in ("EN", "ZH"):
                win.set_language(lang, persist=False)
                for mode in ("auto", "all", "manual"):
                    if mode == "auto":
                        win.ranges.auto_lock_tr = True
                        win.ranges.lock_all_tr = False
                        win.ranges.auto_lock_bl = True
                        win.ranges.lock_all_bl = False
                    elif mode == "all":
                        win.ranges.auto_lock_tr = False
                        win.ranges.lock_all_tr = True
                        win.ranges.auto_lock_bl = False
                        win.ranges.lock_all_bl = True
                    else:
                        win.ranges.auto_lock_tr = False
                        win.ranges.lock_all_tr = False
                        win.ranges.auto_x_tr = False
                        win.ranges.lock_all_x_tr = False
                        win.ranges.auto_lock_bl = False
                        win.ranges.lock_all_bl = False
                        win.ranges.auto_x_bl = False
                        win.ranges.lock_all_x_bl = False
                    win._sync_toolbars()
                    win.resize(1040, 743)
                    self._pump()

                    for panel in (win.tr_panel, win.bl_panel):
                        badge = panel.badge
                        max_h = 72 if getattr(panel, "_badge_wrapped", False) else 34
                        self.assertLessEqual(badge.height(), max_h)
                        brect = badge.rect()
                        visible_kids = [
                            w for w in badge.findChildren(QtWidgets.QWidget)
                            if w.parentWidget() is badge and w.isVisible()
                        ]
                        self.assertTrue(visible_kids)
                        for idx, w in enumerate(visible_kids):
                            geo = w.geometry()
                            self.assertTrue(
                                brect.contains(geo),
                                f"{panel.objectName()} {theme_mode}/{lang}/{mode}: "
                                f"{w.objectName()} {geo.getRect()} outside {brect.getRect()}",
                            )
                            for other in visible_kids[idx + 1:]:
                                self.assertFalse(
                                    geo.intersects(other.geometry()),
                                    f"{panel.objectName()} {theme_mode}/{lang}/{mode}: "
                                    f"{w.objectName()} overlaps {other.objectName()}",
                                )
                            self.assertTrue(
                                self._widget_text_fits(w),
                                f"{panel.objectName()} {theme_mode}/{lang}/{mode}: "
                                f"{w.objectName()} text clipped (w={w.width()})",
                            )
                        inner = panel._range_group_inner
                        inner_kids = [
                            w for w in inner.findChildren(QtWidgets.QWidget)
                            if w.parentWidget() is inner and w.isVisible()
                        ]
                        for idx, w in enumerate(inner_kids):
                            self.assertTrue(
                                inner.rect().contains(w.geometry()),
                                f"{panel.objectName()} inner {w.objectName()} clipped",
                            )
                            self.assertTrue(
                                self._widget_text_fits(w),
                                f"{panel.objectName()} inner {w.objectName()} text clipped",
                            )
                            for other in inner_kids[idx + 1:]:
                                self.assertFalse(
                                    w.geometry().intersects(other.geometry()),
                                    f"{panel.objectName()} inner {w.objectName()} overlaps {other.objectName()}",
                                )

    def test_auto_range_dropdown_menu_reset_and_legacy_buttons(self):
        win = self.win
        tr = win.tr_panel
        bl = win.bl_panel

        # Empty state: retain disabled, reset zoom disabled
        self.assertFalse(tr.retain_button.isEnabled())
        self.assertFalse(bl.retain_button.isEnabled())
        empty_menu = tr.build_auto_range_menu()
        self.assertIs(tr._last_auto_range_menu, empty_menu)
        self.assertFalse(empty_menu.actions()[-1].isEnabled())

        win.load_paths([SYNTHETIC_CSV], show_errors=False)
        self._pump()
        self.assertTrue(tr.retain_button.isEnabled())
        self.assertTrue(bl.retain_button.isEnabled())

        # State transitions for Auto / All / Manual
        self.assertEqual(tr.auto_range_button.text(), "Auto ▾")
        self.assertTrue(tr.auto_range_button.isChecked())

        # Clicking auto_range_button with mocked menu exec does not corrupt checked state
        with mock.patch.object(QtWidgets.QMenu, "exec_", return_value=None):
            tr.auto_range_button.click()
        self._pump()
        self.assertTrue(tr.auto_range_button.isChecked())

        # Hidden legacy buttons remain functional
        for suffix in ("lock_btn", "auto_btn", "x_cur_btn", "x_all_btn"):
            btn = win.findChild(QtWidgets.QAbstractButton, f"tr_{suffix}")
            self.assertIsNotNone(btn)
            self.assertFalse(btn.isVisible())
            self.assertIs(btn.parentWidget(), tr._range_group_inner)

        win.findChild(QtWidgets.QAbstractButton, "tr_auto_btn").click()
        self._pump()
        self.assertTrue(win.ranges.lock_all_tr)
        self.assertEqual(tr.auto_range_button.text(), "All ▾")
        self.assertTrue(tr.auto_range_button.isChecked())

        win.set_language("ZH", persist=False)
        self._pump()
        self.assertEqual(tr.auto_range_button.text(), "全曲线 ▾")
        win.set_language("EN", persist=False)
        self._pump()

        # Turn off all locks -> Manual ▾, unchecked, Reset Zoom enabled
        win.ranges.auto_lock_tr = False
        win.ranges.lock_all_tr = False
        win.ranges.auto_x_tr = False
        win.ranges.lock_all_x_tr = False
        win.ranges.tr_xlim = (1.0, 20.0)
        win._sync_toolbars()
        self.assertEqual(tr.auto_range_button.text(), "Manual ▾")
        self.assertFalse(tr.auto_range_button.isChecked())

        # Trigger Reset Zoom via menu after a prior pick: must NOT revert pick
        win.data.t_idx = 1
        win._capture_pre_press_selection("tr", tr.plot._press_seq)
        win.data.t_idx = 3
        menu = tr.build_auto_range_menu()
        reset_act = menu.actions()[-1]
        self.assertTrue(reset_act.isEnabled())
        seq_before = tr.plot._press_seq
        reset_act.trigger()
        self._pump()
        self.assertGreater(tr.plot._press_seq, seq_before)
        self.assertIsNone(win.ranges.tr_xlim)
        self.assertEqual(win.data.t_idx, 3)

    def test_avg_button_retain_button_and_sync_color_label(self):
        win = self.win
        for which, panel in (("tr", win.tr_panel), ("bl", win.bl_panel)):
            avg_btn = win.findChild(QtWidgets.QAbstractButton, f"{which}_avg_btn")
            self.assertIsNotNone(avg_btn)
            self.assertIs(avg_btn.parentWidget().parentWidget(), panel.range_group)
            self.assertFalse(avg_btn.icon().isNull())
            self.assertEqual(avg_btn.text(), "Avg")
            self.assertEqual(panel.retain_button.text(), "+ Retain")

        self.assertEqual(win.bl_panel.sync_scale_button.text(), "Sync → Color")
        win.set_language("ZH", persist=False)
        self._pump()
        self.assertEqual(win.tr_panel._tool_buttons["avg"].text(), "均值")
        self.assertEqual(win.tr_panel.retain_button.text(), "＋保留")
        self.assertEqual(win.bl_panel.sync_scale_button.text(), "同步至色标")

        win.load_paths([SYNTHETIC_CSV], show_errors=False)
        self._pump()
        win.tr_panel.retain_button.click()
        win.bl_panel.retain_button.click()
        self._pump()
        self.assertEqual(len(win.retained.curves), 1)
        self.assertEqual(len(win.retained.spectra), 1)

    def test_sel_entry_labels_commit_blur_revert_and_escape(self):
        win = self.win
        win.load_paths([SYNTHETIC_CSV], show_errors=False)
        self._pump()

        self.assertEqual(win.tr_panel.sel_label.text(), "λ:")
        self.assertEqual(win.bl_panel.sel_label.text(), "t:")

        # ReturnPressed emits once even if editingFinished also fires immediately
        emitted = []
        win.tr_panel.selection_entered.connect(emitted.append)
        synced_before = win.tr_panel._synced_sel_text
        target_wl = float(win.data.dataset.wavelengths[-1])
        win.tr_panel.sel_entry.setText(f"{target_wl:.2f}")
        win.tr_panel.sel_entry.returnPressed.emit()
        win.tr_panel.sel_entry.editingFinished.emit()
        self._pump()
        self.assertEqual(len(emitted), 1)
        self.assertAlmostEqual(emitted[0], target_wl, places=2)
        self.assertNotEqual(win.tr_panel._synced_sel_text, synced_before)

        # Invalid blur reverts to _synced_sel_text without emitting
        valid_text = win.tr_panel._synced_sel_text
        for bad in ("abc", "", "nan", "inf"):
            win.tr_panel.sel_entry.setText(bad)
            win.tr_panel.sel_entry.editingFinished.emit()
            self._pump()
            self.assertEqual(win.tr_panel.sel_entry.text(), valid_text)
        self.assertEqual(len(emitted), 1)

        # Valid blur commits once
        other_wl = float(win.data.dataset.wavelengths[0])
        win.tr_panel.sel_entry.setText(f"{other_wl:.2f}")
        win.tr_panel.sel_entry.editingFinished.emit()
        self._pump()
        self.assertEqual(len(emitted), 2)

        # Esc on focused sel_entry reverts text, focuses plot, does NOT emit or reset zoom
        win.ranges.tr_xlim = (1.0, 20.0)
        win._sync_toolbars()
        before_esc_text = win.tr_panel._synced_sel_text
        win.tr_panel.sel_entry.setFocus()
        self._pump()
        win.tr_panel.sel_entry.setText("9999.99")
        esc_ev = QtGui.QKeyEvent(
            QtCore.QEvent.KeyPress, QtCore.Qt.Key_Escape, QtCore.Qt.NoModifier
        )
        handled = QtCore.QCoreApplication.sendEvent(win.tr_panel.sel_entry, esc_ev)
        self._pump()
        self.assertTrue(handled)
        self.assertEqual(win.tr_panel.sel_entry.text(), before_esc_text)
        self.assertEqual(len(emitted), 2)
        self.assertEqual(win.ranges.tr_xlim, (1.0, 20.0))

    def test_cur_and_legend_checkbox_bidirectional_sync_offscreen(self):
        win = self.win
        win.load_paths([SYNTHETIC_CSV], show_errors=False)
        self._pump()

        # Uncheck Cur on TR -> updates tr_hidden & legend row
        win.tr_panel.show_check.setChecked(False)
        self._pump()
        self.assertIn(CURRENT_CURVE_KEY, win.retained.tr_hidden)
        self.assertFalse(win.tr_panel._current_curve.isVisible())

        # Re-enable via legend hidden signal -> checks show_check
        win.tr_panel.legend_hidden_changed.emit(CURRENT_CURVE_KEY, False)
        self._pump()
        self.assertTrue(win.view.show_current_tr)
        self.assertTrue(win.tr_panel.show_check.isChecked())
        self.assertTrue(win.tr_panel._current_curve.isVisible())

        # Same bidirectional sync on BL
        win.bl_panel.legend_hidden_changed.emit(CURRENT_CURVE_KEY, True)
        self._pump()
        self.assertFalse(win.view.show_current_bl)
        self.assertFalse(win.bl_panel.show_check.isChecked())
        self.assertFalse(win.bl_panel._current_curve.isVisible())

        win.bl_panel.show_check.setChecked(True)
        self._pump()
        self.assertNotIn(CURRENT_CURVE_KEY, win.retained.bl_hidden)
        self.assertTrue(win.bl_panel._current_curve.isVisible())


if __name__ == "__main__":
    unittest.main()
