# -*- coding: utf-8 -*-
"""Contract, Qt-free unit, and offscreen Qt tests for Main UI UX Plan Step 4."""
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

from ta_analyzer.io import prefs as prefs_mod
from ta_analyzer.ui_qt import strings, theme, view_controller
from ta_analyzer.ui_qt.i18n import L
from tests.test_app_decoupling import (
    APP_PATH,
    BGSUB_RECIPE,
    SYNTHETIC_CSV,
    UI_QT_DIR,
    _parse_ast,
    _undefined_module_globals,
)

_QT_AVAILABLE = False
_QT_SKIP_REASON = "PySide6.QtWidgets is unavailable"
try:
    from PySide6 import QtCore, QtGui, QtWidgets

    _QT_AVAILABLE = True
except Exception as _exc:  # pragma: no cover - depends on host Qt DLLs
    _QT_SKIP_REASON = f"PySide6 unavailable in this environment: {_exc}"


_STEP4_HINT_KEYS = (
    "hint_heat_crosshair",
    "hint_heat_plot",
    "hint_heat_colorbar",
    "hint_axis_band",
    "hint_linlog_marker",
    "hint_profile_plot",
    "hint_profile_avg",
    "hint_legend_row",
    "hint_dataset_list",
)

_STEP4_HELP_KEYS = (
    "help_button_tooltip",
    "help_action_label",
    "quick_help_title",
    "quick_help_close_hint",
    "quick_help_close_tip",
    "quick_help_g1_title",
    "quick_help_g1_k1",
    "quick_help_g1_d1",
    "quick_help_g1_k2",
    "quick_help_g1_d2",
    "quick_help_g1_k3",
    "quick_help_g1_d3",
    "quick_help_g1_k4",
    "quick_help_g1_d4",
    "quick_help_g2_title",
    "quick_help_g2_k1",
    "quick_help_g2_d1",
    "quick_help_g2_k2",
    "quick_help_g2_d2",
    "quick_help_g2_k3",
    "quick_help_g2_d3",
    "quick_help_g2_k4",
    "quick_help_g2_d4",
    "quick_help_g2_k5",
    "quick_help_g2_d5",
    "quick_help_g3_title",
    "quick_help_g3_k1",
    "quick_help_g3_d1",
    "quick_help_g3_k2",
    "quick_help_g3_d2",
    "quick_help_g3_k3",
    "quick_help_g3_d3",
    "quick_help_g3_k4",
    "quick_help_g3_d4",
    "quick_help_g3_k5",
    "quick_help_g3_d5",
    "quick_help_g4_title",
    "quick_help_g4_k1",
    "quick_help_g4_d1",
    "quick_help_g4_k2",
    "quick_help_g4_d2",
    "quick_help_g4_k3",
    "quick_help_g4_d3",
    "quick_help_g4_k4",
    "quick_help_g4_d4",
)


class Step4ContractTests(unittest.TestCase):
    def test_strings_en_zh_parity_non_empty_and_step4_keys(self):
        en = strings.STRINGS["EN"]
        zh = strings.STRINGS["ZH"]
        self.assertEqual(set(en.keys()), set(zh.keys()))
        for lang_code, table in (("EN", en), ("ZH", zh)):
            for key, val in table.items():
                self.assertTrue(
                    str(val).strip(), f"Empty string for {lang_code}.{key}"
                )
        for key in _STEP4_HINT_KEYS + _STEP4_HELP_KEYS:
            self.assertIn(key, en)
            self.assertIn(key, zh)

    def test_app_py_line_budget(self):
        with open(APP_PATH, "r", encoding="utf-8") as handle:
            lines = handle.read().splitlines()
        self.assertLessEqual(len(lines), 2200)

    def test_theme_stylesheet_clean_and_help_button_selectors(self):
        tpl = theme.QSS_TEMPLATE.template
        for selector in (
            "QWidget#menubar_corner_bar",
            "QToolButton#help_button",
            "QToolButton#lang_button",
        ):
            self.assertIn(selector, tpl)
        for mode in ("light", "dark"):
            try:
                qss = theme.build_stylesheet(mode)
            except Exception as exc:
                # Without QApplication, qss_icon_url may or may not need QGuiApplication;
                # ensure no unresolved $TOKEN error occurred.
                self.fail(f"build_stylesheet({mode!r}) failed: {exc}")
            self.assertNotIn("$", qss)

    def test_step4_ast_signals_wiring_and_undefined_globals(self):
        rel_files = (
            "app.py",
            "view_controller.py",
            "menus_shortcuts.py",
            os.path.join("panels", "heat.py"),
            os.path.join("panels", "profile.py"),
            os.path.join("panels", "legend.py"),
            os.path.join("panels", "controls.py"),
            os.path.join("dialogs", "quick_help.py"),
        )
        sources = {}
        for rel in rel_files:
            path = os.path.join(UI_QT_DIR, rel)
            src, tree = _parse_ast(path)
            sources[rel] = src
            unresolved = _undefined_module_globals(tree)
            self.assertEqual(unresolved, [], f"Undefined globals in {rel}: {unresolved}")

        # Hotspot panels define hover_hint_changed signal & deduplicate via _last_hover_hint
        for panel_rel in (
            os.path.join("panels", "heat.py"),
            os.path.join("panels", "profile.py"),
            os.path.join("panels", "legend.py"),
            os.path.join("panels", "controls.py"),
        ):
            self.assertIn("hover_hint_changed = QtCore.Signal(str)", sources[panel_rel])
            self.assertIn("self._last_hover_hint", sources[panel_rel])

        # app.py connects all 6 hover_hint_changed sources and clears on set_current
        app_src = sources["app.py"]
        for conn in (
            "self.heat_panel.hover_hint_changed.connect(self.set_hover_hint)",
            "self.tr_panel.hover_hint_changed.connect(self.set_hover_hint)",
            "self.tr_panel.legend_widget.hover_hint_changed.connect(self.set_hover_hint)",
            "self.bl_panel.hover_hint_changed.connect(self.set_hover_hint)",
            "self.bl_panel.legend_widget.hover_hint_changed.connect(self.set_hover_hint)",
            "self.controls_panel.hover_hint_changed.connect(self.set_hover_hint)",
        ):
            self.assertIn(conn, app_src)

        # menus_shortcuts registers F1 solely via action_help_quick_ref (not help_button.setShortcut)
        ms_src = sources["menus_shortcuts.py"]
        self.assertIn('action_help_quick_ref', ms_src)
        self.assertIn('QKeySequence("F1")', ms_src)
        self.assertNotIn("help_button.setShortcut", ms_src)
        self.assertIn('setObjectName("help_button")', ms_src)
        self.assertIn('setObjectName("menubar_corner_bar")', ms_src)

        # quick_help.py reads colors from PALETTES and handles Esc / F1
        qh_src = sources[os.path.join("dialogs", "quick_help.py")]
        self.assertIn("PALETTES[self._theme_mode]", qh_src)
        self.assertIn("Key_Escape", qh_src)
        self.assertIn("Key_F1", qh_src)


class Step4ControllerQtFreeTests(unittest.TestCase):
    """Qt-free unit tests for status_right hover hints and QuickHelp controller logic."""

    def test_set_hover_hint_and_status_right_isolation(self):
        class _FakeLabel:
            def __init__(self, initial=""):
                self._text = initial
                self.set_calls = []

            def text(self):
                return self._text

            def setText(self, value):
                self._text = str(value)
                self.set_calls.append(self._text)

        ds = types.SimpleNamespace(name="sample.csv", wavelengths=[500.0, 600.0], times=[0.0, 1.0, 2.0])
        host = types.SimpleNamespace(
            lang="EN",
            data=types.SimpleNamespace(dataset=None),
            _hover_hint_text="",
            status_label=_FakeLabel("λ = 550.0 nm   •   t = 1.000 ps   •   mOD = +1.000"),
            status_right=_FakeLabel(""),
        )

        # No dataset -> always open_hint, never hover hint
        view_controller.set_hover_hint(host, "hint_heat_plot")
        self.assertEqual(host.status_right.text(), L["EN"]["open_hint"])
        self.assertEqual(host.status_label.set_calls, [])

        # With dataset -> resolves EN & ZH keys, ignores status_label, deduplicates identical text
        host.data.dataset = ds
        view_controller.set_hover_hint(host, "hint_heat_crosshair")
        self.assertEqual(host.status_right.text(), strings.ui_text("EN", "hint_heat_crosshair"))
        self.assertEqual(host.status_label.set_calls, [])
        prev_calls = len(host.status_right.set_calls)
        view_controller.set_hover_hint(host, "hint_heat_crosshair")
        self.assertEqual(len(host.status_right.set_calls), prev_calls)

        # Custom raw string fallback
        view_controller.set_hover_hint(host, "Custom hint")
        self.assertEqual(host.status_right.text(), "Custom hint")

        # Empty string restores exact status_data
        expected_en = L["EN"]["status_data"].format(name="sample.csv", n_wl=2, n_t=3)
        view_controller.set_hover_hint(host, "")
        self.assertEqual(host.status_right.text(), expected_en)
        self.assertEqual(host.status_label.set_calls, [])

        # ZH resolution
        host.lang = "ZH"
        view_controller.set_hover_hint(host, "hint_dataset_list")
        self.assertEqual(host.status_right.text(), strings.ui_text("ZH", "hint_dataset_list"))
        view_controller.set_hover_hint(host, None)
        expected_zh = L["ZH"]["status_data"].format(name="sample.csv", n_wl=2, n_t=3)
        self.assertEqual(host.status_right.text(), expected_zh)
        self.assertEqual(host.status_label.set_calls, [])

    def test_view_controller_retranslate_theme_redraw_and_toggle_quick_help(self):
        created_popups = []

        class _FakePopup:
            def __init__(self, parent=None, *, lang="EN", theme_mode="light"):
                self.parent = parent
                self.lang = lang
                self.theme_mode = theme_mode
                self.visible = False
                self.anchor_dismissed = False
                self.shown_anchors = []
                created_popups.append(self)

            def isVisible(self):
                return self.visible

            def consume_anchor_dismissal(self):
                val = self.anchor_dismissed
                self.anchor_dismissed = False
                return val

            def clear_anchor_dismissal(self):
                self.anchor_dismissed = False

            def hide_programmatic(self):
                self.visible = False

            def set_language(self, lang):
                self.lang = lang

            def set_theme(self, mode):
                self.theme_mode = mode

            def show_anchored(self, anchor):
                self.visible = True
                self.shown_anchors.append(anchor)

        fake_qh_mod = types.SimpleNamespace(QuickHelpPopup=_FakePopup)
        fake_dialogs_pkg = types.SimpleNamespace(quick_help=fake_qh_mod)

        class _FakeWidget:
            def __init__(self):
                self.text = ""
                self.tooltip = ""
                self.accessible = ""

            def setText(self, v): self.text = v
            def setToolTip(self, v): self.tooltip = v
            def setAccessibleName(self, v): self.accessible = v

        app = types.SimpleNamespace(
            lang="EN",
            theme_mode="light",
            state=types.SimpleNamespace(theme="light", lang="EN"),
            LANG_BUTTON_TEXT={"EN": "中", "ZH": "EN"},
            data=types.SimpleNamespace(dataset=None),
            ranges=types.SimpleNamespace(color_center_zero=True),
            _hover_hint_text="stale hint",
            _quick_help_popup=None,
            help_button=_FakeWidget(),
            lang_button=_FakeWidget(),
            _menus={},
            _actions={},
            _recent_menu=None,
            _theme_actions={},
            _kinetics_fit_dialog=None,
            _global_kinetics_fit_dialog=None,
            _peak_tracking_dialog=None,
            heat_panel=types.SimpleNamespace(
                retranslate=mock.Mock(), set_placeholder=mock.Mock(),
                set_color_center_zero=mock.Mock(), apply_plot_colors=mock.Mock(),
            ),
            tr_panel=types.SimpleNamespace(
                retranslate=mock.Mock(), set_placeholder=mock.Mock(),
                set_current_source=mock.Mock(), render_fit_overlays=mock.Mock(),
                set_can_reset_zoom=mock.Mock(), set_retain_enabled=mock.Mock(),
                apply_plot_colors=mock.Mock(),
                _marker=types.SimpleNamespace(setVisible=mock.Mock()),
            ),
            bl_panel=types.SimpleNamespace(
                retranslate=mock.Mock(), set_placeholder=mock.Mock(),
                set_sync_scale_enabled=mock.Mock(),
                set_can_reset_zoom=mock.Mock(), set_retain_enabled=mock.Mock(),
                apply_plot_colors=mock.Mock(),
                _marker=types.SimpleNamespace(setVisible=mock.Mock()),
            ),
            controls_panel=types.SimpleNamespace(
                set_language=mock.Mock(), apply_colors=mock.Mock(),
            ),
            _update_window_title=mock.Mock(),
            _sync_language_actions=mock.Mock(),
            _update_status=mock.Mock(),
            _sync_toolbars=mock.Mock(),
            _resync_avg_band=mock.Mock(),
            is_avg_band_active=lambda: False,
            _plot_spec=lambda: {},
            _norm_active=lambda _w: False,
            _sync_kinetics_fit_actions=mock.Mock(),
            _sync_kinetics_fit_history=mock.Mock(),
            _sync_global_kinetics_fit=mock.Mock(),
            _sync_peak_tracking_dialog=mock.Mock(),
        )

        with mock.patch.dict(
            sys.modules,
            {
                "ta_analyzer.ui_qt.dialogs": fake_dialogs_pkg,
                "ta_analyzer.ui_qt.dialogs.quick_help": fake_qh_mod,
            },
        ):
            popup = view_controller.toggle_quick_help(app)
            self.assertIs(popup, created_popups[0])
            self.assertTrue(popup.isVisible())
            self.assertEqual(popup.shown_anchors, [app.help_button])

            # Toggle while visible hides it
            view_controller.toggle_quick_help(app)
            self.assertFalse(popup.isVisible())

            # Toggle again re-opens immediately
            view_controller.toggle_quick_help(app)
            self.assertTrue(popup.isVisible())

            # Anchor dismissal suppresses bounce once for anchor click only
            popup.visible = False
            popup.anchor_dismissed = True
            view_controller.toggle_quick_help(app, from_anchor_click=True)
            self.assertFalse(popup.isVisible())

            # F1 / keyboard toggle right after anchor dismissal is NOT swallowed
            popup.visible = False
            popup.anchor_dismissed = True
            view_controller.toggle_quick_help(app, from_anchor_click=False)
            self.assertTrue(popup.isVisible())
            self.assertFalse(popup.anchor_dismissed)

            # Retranslate clears hover hint & emitter caches, updates help_button & popup language
            app.controls_panel.clear_hover_hint_cache = mock.Mock()
            app.lang = "ZH"
            with mock.patch("ta_analyzer.ui_qt.menus_shortcuts.rebuild_recent_menu"):
                view_controller.retranslate(app)
            self.assertEqual(app._hover_hint_text, "")
            app.controls_panel.clear_hover_hint_cache.assert_called_once()
            self.assertEqual(app.help_button.tooltip, strings.ui_text("ZH", "help_button_tooltip"))
            self.assertEqual(popup.lang, "ZH")

            # redraw_all with dataset=None clears hover hint & emitter caches
            app.controls_panel.clear_hover_hint_cache.reset_mock()
            app._hover_hint_text = "leftover"
            view_controller.redraw_all(app)
            self.assertEqual(app._hover_hint_text, "")
            app.controls_panel.clear_hover_hint_cache.assert_called_once()


@unittest.skipUnless(_QT_AVAILABLE, _QT_SKIP_REASON)
class Step4OffscreenTests(unittest.TestCase):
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
            argv=["ta-data-viewer"], lang="EN", load_paths=None
        )
        self.win.resize(1040, 743)
        self.win.show()
        self._pump()

    def tearDown(self):
        try:
            popup = getattr(self.win, "_quick_help_popup", None)
            if popup is not None:
                popup.hide_programmatic()
                popup.close()
            self.win.new_project(confirm=False)
            self.win.close()
            self._pump()
        except Exception:
            pass
        self._env_patch.stop()
        self._tmp_dir.cleanup()

    def _pump(self):
        QtWidgets.QApplication.processEvents()
        QtWidgets.QApplication.processEvents()

    def _expected_status_data(self):
        ds = self.win.data.dataset
        return L[self.win.lang]["status_data"].format(
            name=ds.name,
            n_wl=len(ds.wavelengths),
            n_t=len(ds.times),
        )

    def _assert_status_right(self, expected_full, *, baseline_left_w=None):
        win = self.win
        self.assertEqual(win._status_right_full_text, expected_full)
        displayed = win.status_right.text()
        self.assertTrue(bool(displayed))
        if displayed != expected_full:
            self.assertTrue(displayed.endswith("…"))
            self.assertTrue(expected_full.startswith(displayed[:-1]))
            self.assertEqual(win.status_right.toolTip(), expected_full)
        else:
            self.assertEqual(win.status_right.toolTip(), "")
        fm = win.status_right.fontMetrics()
        if win.status_right.width() > 0:
            self.assertLessEqual(
                fm.horizontalAdvance(displayed),
                win.status_right.width(),
            )
        if baseline_left_w is not None:
            self.assertEqual(win.status_label.width(), baseline_left_w)

    def test_hover_with_no_dataset_keeps_open_hint(self):
        win = self.win
        self.assertIsNone(win.data.dataset)
        self._assert_status_right(L["EN"]["open_hint"])

        win.set_hover_hint("hint_heat_plot")
        self._assert_status_right(L["EN"]["open_hint"])

        heat_rect = win.heat_panel.view_box.sceneBoundingRect()
        win.heat_panel._on_hovered(heat_rect.center())
        self._assert_status_right(L["EN"]["open_hint"])

        win.set_language("ZH", persist=False)
        self._pump()
        self._assert_status_right(L["ZH"]["open_hint"])

    def test_all_hotspots_en_zh_restore_and_status_label_preserved(self):
        win = self.win
        win.load_paths([SYNTHETIC_CSV], show_errors=False)
        self._pump()

        expected_left = win.status_label.text()
        self.assertTrue(bool(expected_left))
        self._assert_status_right(self._expected_status_data())

        heat = win.heat_panel
        tr = win.tr_panel
        bl = win.bl_panel

        for lang in ("EN", "ZH"):
            win.set_language(lang, persist=False)
            self._pump()
            baseline_left_w = win.status_label.width()
            self._assert_status_right(
                self._expected_status_data(), baseline_left_w=baseline_left_w
            )
            expected_left = win.status_label.text()

            # 1. HeatPanel crosshair, plot blank, colorbar, axis band, linlog marker
            pos_map = heat.crosshair_scene_positions()
            self.assertIsNotNone(pos_map)

            heat._on_hovered(pos_map["center"])
            self._assert_status_right(
                strings.ui_text(lang, "hint_heat_crosshair"),
                baseline_left_w=baseline_left_w,
            )
            self.assertEqual(win.status_label.text(), expected_left)

            heat._on_hovered(pos_map["blank"])
            self._assert_status_right(
                strings.ui_text(lang, "hint_heat_plot"),
                baseline_left_w=baseline_left_w,
            )
            self.assertEqual(win.status_label.text(), expected_left)

            # Navigation mode suppresses plot/crosshair hover hints immediately
            heat._set_navigation_mode("drag")
            self._assert_status_right(
                self._expected_status_data(), baseline_left_w=baseline_left_w
            )
            heat._on_hovered(pos_map["blank"])
            self._assert_status_right(
                self._expected_status_data(), baseline_left_w=baseline_left_w
            )
            heat._set_navigation_mode(None)

            cb_center = heat.colorbar.sceneBoundingRect().center()
            heat._on_hovered(cb_center)
            self._assert_status_right(
                strings.ui_text(lang, "hint_heat_colorbar"),
                baseline_left_w=baseline_left_w,
            )
            self.assertEqual(win.status_label.text(), expected_left)

            heat_vb = heat.view_box.sceneBoundingRect()
            heat_x_axis_pt = QtCore.QPointF(heat_vb.center().x(), heat_vb.bottom() + 12.0)
            heat._on_hovered(heat_x_axis_pt)
            self._assert_status_right(
                strings.ui_text(lang, "hint_axis_band"),
                baseline_left_w=baseline_left_w,
            )

            win._on_heatmap_scale_action("linlog")
            self._pump()
            marker_pos = heat.linlog_marker_scene_pos()
            self.assertIsNotNone(marker_pos)
            heat._on_hovered(marker_pos)
            self._assert_status_right(
                strings.ui_text(lang, "hint_linlog_marker"),
                baseline_left_w=baseline_left_w,
            )
            heat._on_pointer_left()
            self._assert_status_right(
                self._expected_status_data(), baseline_left_w=baseline_left_w
            )
            win._on_heatmap_scale_action("log")
            self._pump()

            # 2. ProfilePanels (TR & BL): normal plot, box-zoom suppression, avg band, axis band, linlog marker
            for which, panel in (("tr", tr), ("bl", bl)):
                vb = panel.view_box.sceneBoundingRect()
                panel._on_hovered(vb.center())
                self._assert_status_right(
                    strings.ui_text(lang, "hint_profile_plot"),
                    baseline_left_w=baseline_left_w,
                )
                self.assertEqual(win.status_label.text(), expected_left)

                # Armed box zoom suppresses plot-interior picking hint
                panel.set_box_zoom(True)
                self._assert_status_right(
                    self._expected_status_data(), baseline_left_w=baseline_left_w
                )
                panel._on_hovered(vb.center())
                self._assert_status_right(
                    self._expected_status_data(), baseline_left_w=baseline_left_w
                )
                panel.set_box_zoom(False)

                y_axis_pt = QtCore.QPointF(vb.left() - 12.0, vb.center().y())
                panel._on_hovered(y_axis_pt)
                self._assert_status_right(
                    strings.ui_text(lang, "hint_axis_band"),
                    baseline_left_w=baseline_left_w,
                )

                win.start_avg_band(which)
                self._pump()
                panel._on_hovered(vb.center())
                self._assert_status_right(
                    strings.ui_text(lang, "hint_profile_avg"),
                    baseline_left_w=baseline_left_w,
                )
                win.cancel_avg_band()
                self._pump()

                panel._on_pointer_left()
                self._assert_status_right(
                    self._expected_status_data(), baseline_left_w=baseline_left_w
                )

            win._on_tr_scale_changed("linlog")
            self._pump()
            tr_marker_pos = tr.linlog_marker_scene_pos()
            self.assertIsNotNone(tr_marker_pos)
            tr._on_hovered(tr_marker_pos)
            self._assert_status_right(
                strings.ui_text(lang, "hint_linlog_marker"),
                baseline_left_w=baseline_left_w,
            )
            tr._on_pointer_left()
            self._assert_status_right(
                self._expected_status_data(), baseline_left_w=baseline_left_w
            )
            win._on_tr_scale_changed("linear")
            self._pump()

            # 3. LegendWidget row enter/leave/clear
            win.retain_kinetics()
            self._pump()
            row_tuple = next(iter(tr.legend_widget._rows.values()))
            row_widget = row_tuple[0]
            enter_ev = QtGui.QEnterEvent(
                QtCore.QPointF(4, 4), QtCore.QPointF(4, 4), QtCore.QPointF(4, 4)
            )
            QtCore.QCoreApplication.sendEvent(row_widget, enter_ev)
            self._assert_status_right(
                strings.ui_text(lang, "hint_legend_row"),
                baseline_left_w=baseline_left_w,
            )
            self.assertEqual(win.status_label.text(), expected_left)
            leave_ev = QtCore.QEvent(QtCore.QEvent.Leave)
            QtCore.QCoreApplication.sendEvent(row_widget, leave_ev)
            self._assert_status_right(
                self._expected_status_data(), baseline_left_w=baseline_left_w
            )

            # clear() while hovered clears hint
            QtCore.QCoreApplication.sendEvent(row_widget, enter_ev)
            self._assert_status_right(
                strings.ui_text(lang, "hint_legend_row"),
                baseline_left_w=baseline_left_w,
            )
            tr.legend_widget.clear()
            self._assert_status_right(
                self._expected_status_data(), baseline_left_w=baseline_left_w
            )
            win.clear_retained_kinetics()
            self._pump()

            # 4. ControlsPanel file_list item hover vs empty space vs leave
            fl = win.controls_panel.file_list
            vp = fl.viewport()
            item_rect = fl.visualItemRect(fl.item(0))
            item_center = QtCore.QPointF(item_rect.center())
            mv_ev = QtGui.QMouseEvent(
                QtCore.QEvent.MouseMove,
                item_center,
                QtCore.QPointF(vp.mapToGlobal(item_center.toPoint())),
                QtCore.Qt.NoButton,
                QtCore.Qt.NoButton,
                QtCore.Qt.NoModifier,
            )
            QtCore.QCoreApplication.sendEvent(vp, mv_ev)
            self._assert_status_right(
                strings.ui_text(lang, "hint_dataset_list"),
                baseline_left_w=baseline_left_w,
            )
            self.assertEqual(win.status_label.text(), expected_left)

            below_pt = QtCore.QPointF(item_rect.center().x(), vp.height() - 4)
            mv_empty = QtGui.QMouseEvent(
                QtCore.QEvent.MouseMove,
                below_pt,
                QtCore.QPointF(vp.mapToGlobal(below_pt.toPoint())),
                QtCore.Qt.NoButton,
                QtCore.Qt.NoButton,
                QtCore.Qt.NoModifier,
            )
            QtCore.QCoreApplication.sendEvent(vp, mv_empty)
            self._assert_status_right(
                self._expected_status_data(), baseline_left_w=baseline_left_w
            )

            QtCore.QCoreApplication.sendEvent(vp, mv_ev)
            self._assert_status_right(
                strings.ui_text(lang, "hint_dataset_list"),
                baseline_left_w=baseline_left_w,
            )
            QtCore.QCoreApplication.sendEvent(vp, QtCore.QEvent(QtCore.QEvent.Leave))
            self._assert_status_right(
                self._expected_status_data(), baseline_left_w=baseline_left_w
            )

    def test_language_and_dataset_switch_clear_hover_hint(self):
        win = self.win
        win.open_project(BGSUB_RECIPE, show_notes=False)
        self._pump()
        self.assertGreaterEqual(len(win.data.files), 2)

        fl = win.controls_panel.file_list
        vp = fl.viewport()

        def _move_on_row(row_idx):
            rect = fl.visualItemRect(fl.item(row_idx))
            pt = QtCore.QPointF(rect.center())
            ev = QtGui.QMouseEvent(
                QtCore.QEvent.MouseMove,
                pt,
                QtCore.QPointF(vp.mapToGlobal(pt.toPoint())),
                QtCore.Qt.NoButton,
                QtCore.Qt.NoButton,
                QtCore.Qt.NoModifier,
            )
            QtCore.QCoreApplication.sendEvent(vp, ev)

        # Hover row 0 -> EN hint shown
        _move_on_row(0)
        self._assert_status_right(strings.ui_text("EN", "hint_dataset_list"))

        # Language switch clears hover hint & emitter cache; moving within the SAME row re-emits ZH hint
        win.set_language("ZH", persist=False)
        self._pump()
        self.assertEqual(win._hover_hint_text, "")
        self._assert_status_right(self._expected_status_data())
        _move_on_row(0)
        self._assert_status_right(strings.ui_text("ZH", "hint_dataset_list"))

        # Dataset switch clears hover hint & emitter cache; moving within the SAME row re-emits ZH hint
        target_idx = 0 if win.data.dataset is not win.data.files[0] else 1
        win.set_current(target_idx)
        self._pump()
        self.assertEqual(win._hover_hint_text, "")
        self._assert_status_right(self._expected_status_data())
        _move_on_row(0)
        self._assert_status_right(strings.ui_text("ZH", "hint_dataset_list"))

        # Undo workspace change clears hover hint & emitter cache cleanly
        win._push_undo("test_switch")
        other_idx = 1 if target_idx == 0 else 0
        win.set_current(other_idx)
        self._pump()
        _move_on_row(0)
        self._assert_status_right(strings.ui_text("ZH", "hint_dataset_list"))
        win.undo_workspace()
        self._pump()
        self.assertEqual(win._hover_hint_text, "")
        self._assert_status_right(self._expected_status_data())
        _move_on_row(0)
        self._assert_status_right(strings.ui_text("ZH", "hint_dataset_list"))

    def test_help_button_f1_shortcut_and_quick_help_popup(self):
        win = self.win
        self.assertEqual(win.controls_panel.layout().count(), 4)
        self.assertIsNotNone(getattr(win, "help_button", None))
        self.assertIsNotNone(getattr(win, "lang_button", None))
        self.assertEqual(win.help_button.objectName(), "help_button")
        self.assertEqual(win.help_button.text(), "?")
        self.assertEqual(win.lang_button.objectName(), "lang_button")
        self.assertIs(win.help_button.parentWidget(), win.lang_button.parentWidget())
        self.assertEqual(
            win.help_button.parentWidget().objectName(), "menubar_corner_bar"
        )

        # F1 registered uniquely on action_help_quick_ref
        f1_actions = [
            name
            for name, act in win._actions.items()
            if any(
                seq.toString(QtGui.QKeySequence.PortableText) == "F1"
                for seq in act.shortcuts()
            )
        ]
        self.assertEqual(f1_actions, ["action_help_quick_ref"])

        # lang_button still switches EN <-> ZH cleanly
        self.assertEqual(win.lang, "EN")
        win.lang_button.click()
        self._pump()
        self.assertEqual(win.lang, "ZH")
        self.assertEqual(
            win.help_button.toolTip(), strings.ui_text("ZH", "help_button_tooltip")
        )
        win.lang_button.click()
        self._pump()
        self.assertEqual(win.lang, "EN")

        # Programmatic toggle opens, closes, and immediately re-opens
        popup = win.toggle_quick_help()
        self._pump()
        self.assertIsNotNone(popup)
        self.assertEqual(popup.objectName(), "quick_help_popup")
        self.assertTrue(popup.isVisible())
        self.assertLessEqual(popup.width(), 1040)
        self.assertLessEqual(popup.height(), 743)
        self.assertEqual(
            popup.title_label.text(), strings.ui_text("EN", "quick_help_title")
        )

        win.toggle_quick_help()
        self._pump()
        self.assertFalse(popup.isVisible())

        win.toggle_quick_help()
        self._pump()
        self.assertTrue(popup.isVisible())

        # Esc and F1 inside popup close it
        esc_ev = QtGui.QKeyEvent(
            QtCore.QEvent.KeyPress, QtCore.Qt.Key_Escape, QtCore.Qt.NoModifier
        )
        QtCore.QCoreApplication.sendEvent(popup, esc_ev)
        self._pump()
        self.assertTrue(esc_ev.isAccepted())
        self.assertFalse(popup.isVisible())

        win._actions["action_help_quick_ref"].trigger()
        self._pump()
        self.assertTrue(popup.isVisible())

        f1_ev = QtGui.QKeyEvent(
            QtCore.QEvent.KeyPress, QtCore.Qt.Key_F1, QtCore.Qt.NoModifier
        )
        QtCore.QCoreApplication.sendEvent(popup, f1_ev)
        self._pump()
        self.assertTrue(f1_ev.isAccepted())
        self.assertFalse(popup.isVisible())

        # Language & theme adaptation while open
        win.toggle_quick_help()
        self._pump()
        self.assertTrue(popup.isVisible())
        win.set_language("ZH", persist=False)
        win.set_theme("dark", persist=False)
        self._pump()
        self.assertEqual(
            popup.title_label.text(), strings.ui_text("ZH", "quick_help_title")
        )
        self.assertIn(theme.PALETTES["dark"]["CARD_BG"], popup.styleSheet())

        # Simulate Qt.Popup dismissal via click on anchor button -> anchor click does not bounce reopen
        anchor_global = win.help_button.mapToGlobal(win.help_button.rect().center())
        outside_local = popup.mapFromGlobal(anchor_global)
        press_ev = QtGui.QMouseEvent(
            QtCore.QEvent.MouseButtonPress,
            QtCore.QPointF(outside_local),
            QtCore.QPointF(anchor_global),
            QtCore.Qt.LeftButton,
            QtCore.Qt.LeftButton,
            QtCore.Qt.NoModifier,
        )
        popup.mousePressEvent(press_ev)
        popup.hide()
        win.help_button.click()
        self._pump()
        self.assertFalse(popup.isVisible())

        # Clicking anchor to dismiss followed immediately by F1 must NOT swallow F1
        win.help_button.click()
        self._pump()
        self.assertTrue(popup.isVisible())
        popup.mousePressEvent(press_ev)
        popup.hide()
        win._actions["action_help_quick_ref"].trigger()
        self._pump()
        self.assertTrue(popup.isVisible())

        # Constrained 640x480 logical screen: card reflows and stays fully within screen bounds
        small_avail = QtCore.QRect(0, 0, 640, 480)
        with mock.patch.object(
            popup, "_available_screen_geometry", return_value=small_avail
        ):
            popup.show_anchored(win.help_button)
            self._pump()
        self.assertTrue(popup.isVisible())
        geom = popup.geometry()
        self.assertGreaterEqual(geom.left(), small_avail.left())
        self.assertGreaterEqual(geom.top(), small_avail.top())
        self.assertLessEqual(geom.left() + geom.width(), small_avail.left() + small_avail.width())
        self.assertLessEqual(geom.top() + geom.height(), small_avail.top() + small_avail.height())
        popup.hide_programmatic()


if __name__ == "__main__":
    unittest.main()
