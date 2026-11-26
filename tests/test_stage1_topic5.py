# -*- coding: utf-8 -*-
"""Regression tests for Topic 5: fit overlays, fit figure/Origin export, prefs, and i18n."""
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

import numpy as np

from ta_analyzer.core.data import Dataset
from ta_analyzer.core.global_kinetics import fit_global_kinetics
from ta_analyzer.core.kinetics import fit_kinetics
from ta_analyzer.io import prefs as prefs_mod
from ta_analyzer.ui_qt import export_actions, origin_export, strings

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SYNTHETIC_CSV = os.path.join(ROOT_DIR, "examples", "synthetic-ta.csv")
BGSUB_RECIPE = os.path.join(ROOT_DIR, "examples", "background-subtraction.tas")

_MPL_AVAILABLE = False
_MPL_SKIP_REASON = "Matplotlib export unavailable"
export_figs = None
try:
    from ta_analyzer.ui_qt import export_figs as _export_figs

    export_figs = _export_figs
    _MPL_AVAILABLE = True
except Exception as _exc:  # pragma: no cover - depends on host matplotlib DLLs
    _MPL_SKIP_REASON = f"Matplotlib export unavailable: {_exc}"

_QT_AVAILABLE = False
_QT_SKIP_REASON = "PySide6.QtWidgets is unavailable"
try:
    from PySide6 import QtCore, QtWidgets  # noqa: F401

    _QT_AVAILABLE = True
except Exception as _exc:  # pragma: no cover
    _QT_SKIP_REASON = f"PySide6 unavailable: {_exc}"


def _sample_kinetics_record():
    times = np.geomspace(0.2, 100.0, 60)
    times = np.concatenate(([-2.0, -0.5, 0.0], times))
    signal = 0.6 * np.exp(-np.maximum(times, 0.0) / 5.0) - 0.25 * np.exp(
        -np.maximum(times, 0.0) / 30.0
    )
    signal[times < 0] = 0.0
    res = fit_kinetics(times, signal, {"components": 2, "background": True})
    return {
        "version": 1,
        "id": "fit-1",
        "source": {
            "label": "550.0 nm",
            "signal_unit": "mOD",
            "unit_scale": 1000.0,
            "normalization_factor": 1.0,
        },
        "input": {"times": times, "values": signal},
        "settings": {"components": 2, "background": True, "irf": False},
        "result": res,
        "overlay": True,
    }


def _sample_global_record():
    times = np.geomspace(0.2, 100.0, 40)
    wavelengths = np.array([480.0, 520.0, 560.0, 600.0])
    dads = np.array([[0.8, 0.3, -0.2, -0.5], [0.2, 0.7, 0.5, -0.3]])
    bg = np.array([0.02, 0.01, -0.01, -0.02])
    values = dads.T @ np.exp(-times / np.array([[3.0], [25.0]])) + bg[:, None]
    res = fit_global_kinetics(times, wavelengths, values, {"components": 2, "background": True})
    return {
        "version": 1,
        "id": "gfit-1",
        "source": {"label": "synthetic-ta.csv", "signal_unit": "mOD"},
        "input": {"times": times, "wavelengths": wavelengths, "values": values},
        "settings": {
            "components": 2,
            "background": True,
            "irf": False,
            "range_ps": [0.2, 100.0],
            "range_nm": [480.0, 600.0],
        },
        "result": res,
    }


class StringsAndBackendTests(unittest.TestCase):
    def test_strings_en_zh_parity_and_drop_hint(self):
        en = strings.STRINGS["EN"]
        zh = strings.STRINGS["ZH"]
        self.assertEqual(set(en.keys()), set(zh.keys()))
        for lang_code, table in (("EN", en), ("ZH", zh)):
            for key, val in table.items():
                self.assertTrue(str(val).strip(), f"Empty string for {lang_code}.{key}")
        self.assertEqual(zh["drop_hint"], "CSV · UFS · TAS   ·   或点击打开文件")

    @unittest.skipUnless(_MPL_AVAILABLE, _MPL_SKIP_REASON)
    def test_tr_fit_overlay_export_linear_and_log_consistency(self):
        ds = Dataset(SYNTHETIC_CSV)
        ov_t = np.array([50.0, -5.0, 0.0, 1.0, 10.0])
        ov_y = np.array([9999.0, 0.5, 0.4, 0.3, 0.1])  # unsorted + huge outlier

        for scale in ("linear", "log"):
            with self.subTest(tr_scale=scale):
                base_state = export_figs.ExportState(
                    dataset=ds, wl_idx=1, t_idx=1, tr_scale=scale, lang="EN"
                )
                ov_state = export_figs.ExportState.from_app_state(
                    types.SimpleNamespace(
                        data=types.SimpleNamespace(dataset=ds, wl_idx=1, t_idx=1),
                        view=types.SimpleNamespace(tr_scale=scale, unit_scale=1000.0),
                        ranges=types.SimpleNamespace(),
                        retained=types.SimpleNamespace(),
                        lang="EN",
                        theme="light",
                    ),
                    tr_fit_overlays=[(ov_t, ov_y, "550 nm")],
                )
                self.assertEqual(len(ov_state.tr_fit_overlays), 1)
                fig_base = export_figs.render_tr(base_state)
                fig_ov = export_figs.render_tr(ov_state)
                ax_base = fig_base.axes[0]
                ax_ov = fig_ov.axes[0]
                # Fit overlay must not expand plot limits or enter legend
                self.assertEqual(ax_ov.get_xlim(), ax_base.get_xlim())
                self.assertEqual(ax_ov.get_ylim(), ax_base.get_ylim())
                leg_base = [t.get_text() for t in ax_base.get_legend().get_texts()]
                leg_ov = [t.get_text() for t in ax_ov.get_legend().get_texts()]
                self.assertEqual(leg_ov, leg_base)
                self.assertGreater(len(ax_ov.lines), len(ax_base.lines))
                if scale == "log":
                    ov_line = ax_ov.lines[-1]
                    xdata = np.asarray(ov_line.get_xdata(), dtype=float)
                    self.assertTrue(np.all(xdata > 0))
                png_base = export_figs.figure_png_bytes(fig_base)
                png_ov = export_figs.figure_png_bytes(fig_ov)
                self.assertNotEqual(png_base, png_ov)

                # render_bl & render_all must also succeed cleanly with tr_fit_overlays
                fig_bl = export_figs.render_bl(ov_state)
                self.assertEqual(len(fig_bl.axes), 1)
                figs_all = export_figs.render_all(ov_state)
                self.assertEqual(set(figs_all.keys()), {"heat", "tr", "bl"})

    @unittest.skipUnless(_MPL_AVAILABLE, _MPL_SKIP_REASON)
    def test_composite_fit_figures_render_en_zh_and_log(self):
        krec = _sample_kinetics_record()
        grec = _sample_global_record()

        for lang in ("EN", "ZH"):
            for log_time in (False, True):
                fig = export_figs.render_kinetics_fit(
                    krec, plot_theme="Nature Classic", theme="light",
                    lang=lang, log_time=log_time
                )
                self.assertEqual(len(fig.axes), 2)
                png = export_figs.figure_png_bytes(fig, dpi=150)
                self.assertTrue(png.startswith(b"\x89PNG"))

            gfig = export_figs.render_global_kinetics_fit(
                grec, wavelength_index=None, plot_theme="Original Modern",
                theme="dark", lang=lang
            )
            self.assertEqual(len(gfig.axes), 3)
            gfig2 = export_figs.render_global_kinetics_fit(
                grec, wavelength_index=0, lang=lang
            )
            self.assertNotEqual(
                export_figs.figure_png_bytes(gfig, dpi=120),
                export_figs.figure_png_bytes(gfig2, dpi=120),
            )

        # Excluded wavelength NaN gaps in DADS & background must stay NaN (not bridged across)
        grec_gap = {
            "source": dict(grec["source"]),
            "input": dict(grec["input"]),
            "settings": dict(grec["settings"]),
            "result": dict(grec["result"]),
        }
        dads_gap = np.array(grec["result"]["dads"], dtype=float, copy=True)
        dads_gap[:, 1] = np.nan
        bg_gap = np.array(grec["result"]["background_spectrum"], dtype=float, copy=True)
        bg_gap[1] = np.nan
        grec_gap["result"]["dads"] = dads_gap
        grec_gap["result"]["background_spectrum"] = bg_gap
        gap_fig = export_figs.render_global_kinetics_fit(grec_gap, lang="EN")
        ax_dads = gap_fig.axes[0]
        # Line 0 is the 0-reference axhline; subsequent lines are DADS + background
        data_lines = ax_dads.lines[1:]
        self.assertGreaterEqual(len(data_lines), 3)
        for line in data_lines:
            ydata = np.asarray(line.get_ydata(), dtype=float)
            self.assertEqual(ydata.size, 4)
            self.assertTrue(np.isnan(ydata[1]))

    def test_origin_fit_payload_builders_and_multisheet_export(self):
        krec = _sample_kinetics_record()
        grec = _sample_global_record()

        k_payload = origin_export.build_kinetics_fit_payload(krec)
        self.assertIsInstance(k_payload, dict)
        self.assertEqual(len(k_payload["sheets"]), 1)
        self.assertGreaterEqual(len(k_payload["sheets"][0]["columns"]), 4)

        g_payload = origin_export.build_global_kinetics_fit_payload(grec, wavelength_index=2)
        self.assertEqual(len(g_payload["sheets"]), 2)
        self.assertIn("560.0 nm", g_payload["sheets"][1]["name"])

        # Mock originpro inside origin_export.export and test multi-sheet + graceful plot failure
        created_sheets = []
        plot_calls = []

        class _FakeLayer:
            def add_plot(self, ws, coly=1, colx=0):
                plot_calls.append((ws.title, colx, coly))

            def rescale(self):
                pass

        class _FakeWS:
            def __init__(self, title):
                self.title = title
                self.cols = {}

            def from_list(self, idx, vals):
                self.cols[idx] = list(vals)

            def set_labels(self, labels, kind):
                pass

            def cols_axis(self, spec):
                pass

            def header_rows(self, spec):
                pass

        fake_op = types.SimpleNamespace(
            oext=False,
            set_show=lambda _v: None,
            org_ver=lambda: "2024",
            new_sheet=lambda _kind, title: (created_sheets.append(_FakeWS(title)) or created_sheets[-1]),
            new_graph=lambda **_kw: [_FakeLayer()],
        )

        with tempfile.TemporaryDirectory() as tmp:
            log_path = os.path.join(tmp, "origin.log")
            with mock.patch.dict(sys.modules, {"originpro": fake_op}):
                res = origin_export.export(g_payload, "global_kinetics_fit", log_path=log_path)
            self.assertTrue(res["ok"])
            self.assertEqual(res["sheets"], 2)
            self.assertEqual(len(created_sheets), 2)
            self.assertGreater(len(plot_calls), 0)

            # Graph creation error should degrade into warnings without failing export
            fake_op.new_graph = mock.Mock(side_effect=RuntimeError("plot failure"))
            with mock.patch.dict(sys.modules, {"originpro": fake_op}):
                res_warn = origin_export.export(k_payload, "kinetics_fit", log_path=log_path)
            self.assertTrue(res_warn["ok"])
            self.assertTrue(any("Origin graph creation skipped" in w for w in res_warn["warnings"]))


class PrefsSecurityAndValidationTests(unittest.TestCase):
    def test_prefs_blocks_sensitive_keys_sanitizes_invalid_and_preserves_recipes(self):
        with tempfile.TemporaryDirectory() as tmp:
            prefs_file = os.path.join(tmp, "prefs.json")
            with mock.patch.dict(
                os.environ,
                {"QT_QPA_PLATFORM": "offscreen", prefs_mod.PREFS_ENV_VAR: prefs_file},
                clear=False,
            ):
                prefs_mod.write_prefs(
                    theme="dark",
                    lang="ZH",
                    unit_scale=1.0,
                    wl_mode="eV",
                    default_cmap="viridis",
                    plot_style="Nature Classic",
                    show_legends=False,
                    api_key="sk-secret",
                    openai_token="tok-123",
                    user_password="pw",
                    unknown_extra_key="should-drop",
                    batch_recipes=[SYNTHETIC_CSV, {"api_key": "nested-leak"}, 123],
                    window_geometry={"x": 100, "y": 80, "width": 1200, "height": 800, "maximized": True},
                )
                raw = prefs_mod.read_prefs()
                self.assertEqual(raw["prefs_version"], prefs_mod.PREFS_VERSION)
                self.assertNotIn("api_key", raw)
                self.assertNotIn("openai_token", raw)
                self.assertNotIn("user_password", raw)
                self.assertNotIn("unknown_extra_key", raw)
                self.assertEqual(raw["batch_recipes"], [os.path.abspath(SYNTHETIC_CSV)])

                loaded = prefs_mod.load_user_prefs()
                self.assertEqual(loaded["theme"], "dark")
                self.assertEqual(loaded["lang"], "ZH")
                self.assertEqual(loaded["unit_scale"], 1.0)
                self.assertEqual(loaded["wl_mode"], "eV")
                self.assertEqual(loaded["default_cmap"], "viridis")
                self.assertEqual(loaded["plot_style"], "Nature Classic")
                self.assertFalse(loaded["show_legends"])
                self.assertEqual(loaded["window_geometry"]["maximized"], True)

                # Invalid corrupted values (including Inf, huge ints, bad cmap, unknown keys) fall back cleanly
                with open(prefs_file, "w", encoding="utf-8") as h:
                    h.write('{"theme": "neon", "lang": "FR", "unit_scale": ' + ("9" * 400) + ', '
                            '"wl_mode": "hz", "default_cmap": "not_a_real_cmap", '
                            '"plot_style": "Bad", "show_legends": "yes", "last_open_dir": "/missing/nope", '
                            '"window_geometry": {"x": 1e500, "y": 0, "width": 1200, "height": 800}, '
                            '"unknown_key": 1, "batch_recipes": [{"api_key": "leak"}], '
                            '"api_secret": "leak"}')
                cleaned_raw = prefs_mod.read_prefs()
                self.assertNotIn("api_secret", cleaned_raw)
                self.assertNotIn("unknown_key", cleaned_raw)
                self.assertEqual(cleaned_raw.get("batch_recipes"), [])
                sanitized = prefs_mod.load_user_prefs()
                self.assertEqual(sanitized["theme"], "light")
                self.assertEqual(sanitized["lang"], "EN")
                self.assertEqual(sanitized["unit_scale"], 1000.0)
                self.assertEqual(sanitized["wl_mode"], "nm")
                self.assertEqual(sanitized["default_cmap"], "RdBu_r")
                self.assertEqual(sanitized["plot_style"], "Original Modern")
                self.assertTrue(sanitized["show_legends"])
                self.assertEqual(sanitized["last_open_dir"], "")
                self.assertIsNone(sanitized["window_geometry"])
                self.assertIsNone(prefs_mod.sanitize_window_geometry(
                    {"x": float("inf"), "y": 0, "width": 1200, "height": 800}
                ))

                # PermissionError during temp-file creation fails fast without hanging
                with mock.patch("ta_analyzer.io.prefs.os.open", side_effect=PermissionError("denied")) as mock_open:
                    self.assertIsNone(prefs_mod.write_prefs(theme="light"))
                    self.assertEqual(mock_open.call_count, 1)


@unittest.skipUnless(_QT_AVAILABLE, _QT_SKIP_REASON)
class OffscreenQtTopic5Tests(unittest.TestCase):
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

    def test_startup_prefs_tas_isolation_and_geometry_persistence(self):
        from ta_analyzer.ui_qt.app import create_app

        prefs_mod.write_prefs(
            theme="dark",
            lang="ZH",
            unit_scale=1.0,
            wl_mode="eV",
            default_cmap="viridis",
            plot_style="Nature Classic",
            show_legends=False,
            window_geometry={"x": 20, "y": 20, "width": 1100, "height": 780, "maximized": False},
        )
        qapp, win = create_app(argv=["ta-data-viewer"])
        try:
            self.assertEqual(win.theme_mode, "dark")
            self.assertEqual(win.lang, "ZH")
            self.assertEqual(win.view.unit_scale, 1.0)
            self.assertEqual(win.view.wl_mode, "eV")
            self.assertEqual(win.view.cmap_name, "viridis")
            self.assertEqual(win.plot_style, "Nature Classic")
            self.assertFalse(win._legend_visible)
            self.assertTrue(win._frame_centered)
            self.assertEqual(win.width(), 1100)
            self.assertEqual(win.height(), 780)
            self.assertTrue(win._actions["action_settings_language_zh"].isChecked())
            self.assertTrue(win._actions["action_settings_signal_unit_od"].isChecked())
            self.assertTrue(win._actions["action_settings_wavelength_unit_ev"].isChecked())
            self.assertFalse(win._actions["action_settings_show_legend"].isChecked())
            self.assertEqual(win._menus["file"].title(), "文件")
            self.assertEqual(win.controls_panel.open_csv_button.text(), "＋  打开文件")

            # Opening a .tas project must NOT overwrite user prefs
            win.open_project(BGSUB_RECIPE, show_notes=False)
            stored = prefs_mod.read_prefs()
            self.assertEqual(stored["theme"], "dark")
            self.assertEqual(stored["lang"], "ZH")
            self.assertEqual(stored["plot_style"], "Nature Classic")

            # Closing saves window_geometry cleanly
            win.new_project(confirm=False)
            win.close()
            qapp.processEvents()
            saved_geom = prefs_mod.read_prefs().get("window_geometry")
            self.assertIsInstance(saved_geom, dict)
            self.assertIn("width", saved_geom)
        finally:
            win.deleteLater()
            qapp.processEvents()

        # Schema-valid but off-screen geometry falls back gracefully during screen-intersection check
        prefs_mod.write_prefs(
            window_geometry={"x": 20000, "y": 20000, "width": 1200, "height": 800, "maximized": False}
        )
        self.assertEqual(prefs_mod.read_prefs()["window_geometry"]["x"], 20000)
        qapp2, win2 = create_app(argv=["ta-data-viewer"], lang="EN", theme_mode="light")
        try:
            self.assertFalse(win2._frame_centered)
        finally:
            win2.new_project(confirm=False)
            win2.close()
            win2.deleteLater()
            qapp2.processEvents()

    def test_fit_dialogs_exports_origin_and_dynamic_retranslate(self):
        from ta_analyzer.ui_qt.app import create_app
        from ta_analyzer.ui_qt.dialogs.kinetics_fit import KineticsFitDialog
        from ta_analyzer.ui_qt.dialogs.global_kinetics_fit import GlobalKineticsFitDialog

        qapp, win = create_app(argv=["ta-data-viewer"], lang="EN", theme_mode="light", load_paths=[SYNTHETIC_CSV])
        try:
            krec = _sample_kinetics_record()
            grec = _sample_global_record()

            # Single fit dialog (starts empty -> buttons disabled -> set record -> buttons enabled)
            kdlg = KineticsFitDialog(win, [], lang="EN", records=[])
            self.assertFalse(kdlg.copy_plot_button.isEnabled())
            self.assertFalse(kdlg.save_figure_button.isEnabled())
            self.assertFalse(kdlg.origin_button.isEnabled())
            kdlg._record = krec
            kdlg.set_records([krec])
            self.assertTrue(kdlg.copy_plot_button.isEnabled())
            self.assertTrue(kdlg.save_figure_button.isEnabled())
            self.assertTrue(kdlg.origin_button.isEnabled())

            kdlg._copy_plot()
            self.assertFalse(QtWidgets.QApplication.clipboard().image().isNull())

            out_fig = os.path.join(self._tmp.name, "sub_export", "kfit.png")
            os.makedirs(os.path.dirname(out_fig), exist_ok=True)
            with mock.patch.object(
                QtWidgets.QFileDialog, "getSaveFileName",
                return_value=(out_fig, "PNG images (*.png)"),
            ):
                kdlg._save_figure()
            self.assertTrue(os.path.isfile(out_fig))
            self.assertEqual(prefs_mod.get_pref_dir("last_export_dir"), os.path.dirname(out_fig))

            # Origin button dispatches via isolated export_origin_payload without importing originpro in parent
            with mock.patch.object(win, "export_origin_payload", return_value=True) as mock_origin:
                kdlg._send_to_origin()
                self.assertEqual(mock_origin.call_count, 1)
                self.assertEqual(mock_origin.call_args[0][0], "kinetics_fit")
                self.assertIsInstance(mock_origin.call_args[0][1], dict)
            self.assertNotIn("originpro", sys.modules)

            # Live language switch via main window updates open dialog
            win._kinetics_fit_dialog = kdlg
            gdlg = GlobalKineticsFitDialog(win, None, lang="EN", records=[grec])
            win._global_kinetics_fit_dialog = gdlg
            gdlg._pick_wavelength(0, 2)
            expected_row = int(gdlg._heat_order[0])
            self.assertEqual(gdlg._selected_wl_row, expected_row)

            win.set_language("ZH")
            self.assertEqual(kdlg.copy_plot_button.text(), "复制图表")
            self.assertEqual(gdlg.save_figure_button.text(), "保存图片…")
            self.assertEqual(gdlg._selected_wl_row, expected_row)

            g_fig = os.path.join(self._tmp.name, "sub_export", "gfit.svg")
            with mock.patch.object(
                QtWidgets.QFileDialog, "getSaveFileName",
                return_value=(g_fig, "SVG (*.svg)"),
            ):
                gdlg._save_figure()
            self.assertTrue(os.path.isfile(g_fig))

            with mock.patch.object(win, "export_origin_payload", return_value=True) as mock_gorigin:
                gdlg._send_to_origin()
                self.assertEqual(mock_gorigin.call_args[0][0], "global_kinetics_fit")
                self.assertEqual(len(mock_gorigin.call_args[0][1]["sheets"]), 2)

            # Journal entry handles dict payload column counts safely
            with mock.patch("importlib.util.find_spec", return_value=object()), mock.patch.object(
                win, "_origin_export_isolated_sync", return_value={"ok": True, "title": "Fit", "columns": 5, "elapsed_ms": 1.0}
            ):
                ok = win.export_origin_payload("kinetics_fit", origin_export.build_kinetics_fit_payload(krec))
                self.assertTrue(ok)
                for _ in range(30):
                    qapp.processEvents()
                    if not win._origin_export_busy:
                        break
            self.assertGreater(win.state.journal[-1]["params"]["curves"], 0)
            kdlg.close()
            gdlg.close()
            win._kinetics_fit_dialog = None
            win._global_kinetics_fit_dialog = None
        finally:
            win.new_project(confirm=False)
            win.close()
            win.deleteLater()
            qapp.processEvents()

    def test_zh_dialogs_context_menus_and_chirp_canonical_params(self):
        from ta_analyzer.ui_qt.app import create_app, _RangeDialog
        from ta_analyzer.ui_qt.dialogs.background import BackgroundDialog
        from ta_analyzer.ui_qt.dialogs.t0 import TimeZeroDialog
        from ta_analyzer.ui_qt.dialogs.smooth import SmoothDialog
        from ta_analyzer.ui_qt.dialogs.chirp import ChirpDialog
        from ta_analyzer.ui_qt.dialogs.manual_fit import ManualFitDialog
        from ta_analyzer.ui_qt.dialogs.batch import BatchDialog
        from ta_analyzer.ui_qt.dialogs.colorbar_range import ColorbarRangeDialog
        from ta_analyzer.ui_qt.dialogs.difference import DifferenceSelectDialog

        qapp, win = create_app(argv=["ta-data-viewer"], lang="ZH", theme_mode="light", load_paths=[SYNTHETIC_CSV])
        try:
            # Panel labels preserve current OD unit_scale (ΔA) / eV wl_mode cleanly after retranslate
            win._on_unit_action("OD")
            win._on_wl_mode_action("eV")
            win.set_language("EN")
            win.set_language("ZH")
            self.assertEqual(win.view.unit_scale, 1.0)
            self.assertIn("ΔA", win.tr_panel.axis_label("left"))
            self.assertIn("eV", win.bl_panel.axis_label("bottom"))

            # Context menus & range dialog in ZH
            k_menu = win._build_plot_menu("kinetics")
            texts = [a.text() for a in k_menu.actions() if not a.isSeparator()]
            self.assertIn("复制到剪贴板", texts)
            self.assertIn("平滑数据…", texts)

            rdlg = _RangeDialog(win, "测试", 0.0, 1.0, lang="ZH")
            self.assertEqual(rdlg.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok).text(), "确定")
            rdlg.close()

            cdlg = ColorbarRangeDialog(win, np.array([[-1.0, 1.0]]), -1.0, 1.0, lang="ZH")
            self.assertEqual(cdlg.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Cancel).text(), "取消")
            cdlg.close()

            # Core processing dialogs instantiate in ZH cleanly and Chirp keeps canonical params
            for cls in (BackgroundDialog, TimeZeroDialog, SmoothDialog, ManualFitDialog):
                d = cls(win, win)
                d.close()

            chirp = ChirpDialog(win, win)
            chirp.set_fit(1.0, 0.0, 0.0)
            chirp.set_kinetics_mode("high_order")
            chirp.set_heatmap_mode("Per-wavelength")
            params = chirp.build_params()
            self.assertEqual(params["output_mode"], "high_order")
            self.assertEqual(params["heatmap_mode"], "individual")
            chirp.close()

            batch = BatchDialog(win, win, paths=[SYNTHETIC_CSV], source_ids=["s1"])
            self.assertEqual(batch.windowTitle(), "将流水线批量应用到新文件")
            batch.close()

            diff_sel = DifferenceSelectDialog(win, win, [win.data.dataset, win.data.dataset])
            self.assertEqual(diff_sel.windowTitle(), "选择相减的两个数据集")
            diff_sel.close()

            from ta_analyzer.core.ops.difference import prepare_pair
            from ta_analyzer.ui_qt.dialogs.difference import ScaledDifferenceDialog

            pair = prepare_pair(win.data.dataset, win.data.dataset)
            diff_dlg = ScaledDifferenceDialog(win, win, pair, win.data.dataset, win.data.dataset)
            self.assertTrue(diff_dlg._spectrum_title.text().startswith("光谱 · "))
            self.assertTrue(diff_dlg._kinetics_title.text().startswith("动力学 · "))
            diff_dlg.close()
        finally:
            win.new_project(confirm=False)
            win.close()
            win.deleteLater()
            qapp.processEvents()


if __name__ == "__main__":
    unittest.main()
