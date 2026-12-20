# -*- coding: utf-8 -*-
"""Contract, unit, and offscreen Qt tests for Stage 0 ui_qt.app decoupling."""
import ast
import builtins
import inspect
import json
import os
import struct
import sys
import tempfile
import types
import unittest
from unittest import mock
import zipfile
import xml.etree.ElementTree as ET
import zlib

import numpy as np

from ta_analyzer.core import data as core_data
from ta_analyzer.core import journal as journal_core
from ta_analyzer.core import kernel as core_kernel
from ta_analyzer.ui_qt import (
    export_actions,
    fit_controller,
    normalization as normalization_mod,
    origin_controller,
    pipeline as pipeline_helpers,
    pipeline_controller,
    plot_actions,
    project_io,
    retained_ops,
    smoke_hooks,
    undo as undo_mod,
    view_controller,
)
from ta_analyzer.ui_qt.state import AppState

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI_QT_DIR = os.path.join(ROOT_DIR, "src", "ta_analyzer", "ui_qt")
APP_PATH = os.path.join(UI_QT_DIR, "app.py")
SYNTHETIC_CSV = os.path.join(ROOT_DIR, "examples", "synthetic-ta.csv")
BGSUB_RECIPE = os.path.join(ROOT_DIR, "examples", "background-subtraction.tas")

_QT_AVAILABLE = False
_QT_SKIP_REASON = "PySide6.QtWidgets is unavailable"
try:
    from PySide6 import QtWidgets as _QtWidgets  # noqa: F401

    _QT_AVAILABLE = True
except Exception as _exc:  # pragma: no cover - depends on host Qt DLLs
    _QT_SKIP_REASON = f"PySide6 unavailable in this environment: {_exc}"


def _make_minimal_png():
    """Build a valid 1x1 RGBA PNG byte payload without Pillow/matplotlib."""
    def _chunk(tag, data):
        body = tag + data
        return (
            struct.pack(">I", len(data))
            + body
            + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0)
    idat = zlib.compress(b"\x00\x00\x00\x00\xff")
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", idat)
        + _chunk(b"IEND", b"")
    )


def _parse_ast(path):
    with open(path, "r", encoding="utf-8") as handle:
        source = handle.read()
    return source, ast.parse(source, filename=path)


def _imported_modules(tree):
    modules = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules.append((alias.name, node.lineno))
        elif isinstance(node, ast.ImportFrom):
            mod = "." * node.level + (node.module or "")
            modules.append((mod, node.lineno))
            for alias in node.names:
                modules.append((f"{mod}.{alias.name}", node.lineno))
    return modules


def _undefined_module_globals(tree):
    """Detect module-level Load names in `tree` that are never defined/imported."""
    defined = set(dir(builtins)) | {
        "__name__", "__file__", "__doc__", "__package__", "__spec__",
        "__builtins__", "__cached__", "__loader__",
    }
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined.add(node.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                defined.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                defined.add(alias.asname or alias.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                for sub in ast.walk(target):
                    if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store):
                        defined.add(sub.id)
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name):
                defined.add(node.target.id)
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            for sub in ast.walk(node.target):
                if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store):
                    defined.add(sub.id)
        elif isinstance(node, ast.Try):
            for sub in ast.walk(node):
                if isinstance(sub, ast.ExceptHandler) and sub.name:
                    defined.add(sub.name)
                elif isinstance(sub, ast.Assign):
                    for target in sub.targets:
                        if isinstance(target, ast.Name):
                            defined.add(target.id)

    def _collect_locals(fn_node):
        local_names = set()
        for arg in (
            list(fn_node.args.posonlyargs)
            + list(fn_node.args.args)
            + list(fn_node.args.kwonlyargs)
        ):
            local_names.add(arg.arg)
        if fn_node.args.vararg:
            local_names.add(fn_node.args.vararg.arg)
        if fn_node.args.kwarg:
            local_names.add(fn_node.args.kwarg.arg)

        # Walk statements in this function without descending into nested defs/classes
        stack = list(fn_node.body)
        while stack:
            stmt = stack.pop()
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                local_names.add(stmt.name)
                continue
            if isinstance(stmt, ast.Import):
                for alias in stmt.names:
                    local_names.add(alias.asname or alias.name.split(".")[0])
                continue
            if isinstance(stmt, ast.ImportFrom):
                for alias in stmt.names:
                    local_names.add(alias.asname or alias.name)
                continue
            if isinstance(stmt, ast.ExceptHandler) and stmt.name:
                local_names.add(stmt.name)
            if isinstance(stmt, ast.Name) and isinstance(stmt.ctx, ast.Store):
                local_names.add(stmt.id)
            for child in ast.iter_child_nodes(stmt):
                if isinstance(child, (ast.comprehension,)):
                    for t in ast.walk(child.target):
                        if isinstance(t, ast.Name) and isinstance(t.ctx, ast.Store):
                            local_names.add(t.id)
                elif isinstance(child, ast.NamedExpr):
                    local_names.add(child.target.id)
                stack.append(child)
        return local_names

    def _check_scope(node, enclosing):
        missing = []
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            # Defaults and decorators are evaluated in enclosing scope
            for dec in node.decorator_list:
                missing.extend(_check_expr(dec, enclosing))
            for d in list(node.args.defaults) + [d for d in node.args.kw_defaults if d is not None]:
                missing.extend(_check_expr(d, enclosing))
            scope = enclosing | _collect_locals(node)
            for stmt in node.body:
                missing.extend(_check_scope(stmt, scope))
            return missing
        if isinstance(node, ast.ClassDef):
            for dec in node.decorator_list:
                missing.extend(_check_expr(dec, enclosing))
            for base in node.bases:
                missing.extend(_check_expr(base, enclosing))
            class_defs = set()
            for stmt in node.body:
                if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    class_defs.add(stmt.name)
                elif isinstance(stmt, ast.Assign):
                    for target in stmt.targets:
                        if isinstance(target, ast.Name):
                            class_defs.add(target.id)
            class_scope = enclosing | class_defs
            for stmt in node.body:
                # Method decorators/defaults see class scope, whereas method bodies
                # resolve against enclosing module scope plus locals.
                if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for dec in stmt.decorator_list:
                        missing.extend(_check_expr(dec, class_scope))
                    for d in list(stmt.args.defaults) + [
                        d for d in stmt.args.kw_defaults if d is not None
                    ]:
                        missing.extend(_check_expr(d, class_scope))
                    fn_scope = enclosing | _collect_locals(stmt)
                    for body_stmt in stmt.body:
                        missing.extend(_check_scope(body_stmt, fn_scope))
                else:
                    missing.extend(_check_scope(stmt, class_scope))
            return missing
        if isinstance(node, ast.Lambda):
            lam_locals = {a.arg for a in (
                list(node.args.posonlyargs) + list(node.args.args) + list(node.args.kwonlyargs)
            )}
            if node.args.vararg:
                lam_locals.add(node.args.vararg.arg)
            if node.args.kwarg:
                lam_locals.add(node.args.kwarg.arg)
            return _check_expr(node.body, enclosing | lam_locals)
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            comp_scope = set(enclosing)
            for gen in node.generators:
                missing.extend(_check_expr(gen.iter, comp_scope))
                for t in ast.walk(gen.target):
                    if isinstance(t, ast.Name) and isinstance(t.ctx, ast.Store):
                        comp_scope.add(t.id)
                for cond in gen.ifs:
                    missing.extend(_check_expr(cond, comp_scope))
            if isinstance(node, ast.DictComp):
                missing.extend(_check_expr(node.key, comp_scope))
                missing.extend(_check_expr(node.value, comp_scope))
            else:
                missing.extend(_check_expr(node.elt, comp_scope))
            return missing
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            if node.id not in enclosing:
                return [(node.id, getattr(node, "lineno", 0))]
            return []
        for child in ast.iter_child_nodes(node):
            missing.extend(_check_scope(child, enclosing))
        return missing

    def _check_expr(expr, scope):
        return _check_scope(expr, scope)

    unresolved = []
    for stmt in tree.body:
        unresolved.extend(_check_scope(stmt, defined))
    return unresolved


class AppDecouplingContractTests(unittest.TestCase):
    def test_app_py_contracts_and_delegates(self):
        app_source, tree = _parse_ast(APP_PATH)
        self.assertLessEqual(
            len(app_source.splitlines()),
            2200,
            f"app.py exceeded 2200-line shell budget ({len(app_source.splitlines())} lines)",
        )
        top_defs = {
            node.name: node
            for node in tree.body
            if isinstance(node, (ast.ClassDef, ast.FunctionDef))
        }
        self.assertIn("QtApp", top_defs)
        self.assertIn("create_app", top_defs)
        self.assertIn("_RangeDialog", top_defs)

        assign_names = set()
        for node in tree.body:
            if isinstance(node, ast.Assign):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        assign_names.add(t.id)
        self.assertIn("OriginNotReadyError", assign_names)

        # Verify static imports of all decoupled modules for PyInstaller collection
        static_imports = set()
        for node in tree.body:
            if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module is None:
                for alias in node.names:
                    static_imports.add(alias.name)
        for mod_name in (
            "export_actions",
            "fit_controller",
            "menus_shortcuts",
            "origin_controller",
            "pipeline_controller",
            "plot_actions",
            "project_io",
            "retained_ops",
            "smoke_hooks",
            "undo",
            "view_controller",
        ):
            self.assertIn(mod_name, static_imports)

        qt_app = top_defs["QtApp"]
        class_consts = set()
        methods = {}
        for item in qt_app.body:
            if isinstance(item, ast.Assign):
                for t in item.targets:
                    if isinstance(t, ast.Name):
                        class_consts.add(t.id)
            elif isinstance(item, ast.FunctionDef):
                methods[item.name] = item

        for const_name in (
            "UNDO_LIMIT",
            "CSV_FILTER",
            "IMAGE_FILTER",
            "PNG_FILTER",
            "PPTX_FILTER",
            "PROJECT_SAVE_FILTER",
            "PROJECT_OPEN_FILTER",
            "_ORIGIN_TRANSIENT_HRESULTS",
            "_ORIGIN_RETRY_DELAYS",
            "_ORIGIN_MAX_ATTEMPTS",
            "_ORIGIN_READY_TIMEOUT",
            "_ORIGIN_READY_INTERVAL",
            "_ORIGIN_HELPER_TIMEOUT",
            "_ORIGIN_HELPER_ENV",
            "_ORIGIN_REQUEST_ENV",
            "_ORIGIN_RESULT_ENV",
            "_ORIGIN_LOG_ENV",
        ):
            self.assertIn(const_name, class_consts)

        # Verify __init__ calls smoke_hooks.attach(self)
        init_src = ast.unparse(methods["__init__"])
        self.assertIn("smoke_hooks.attach(self)", init_src)

        expected_methods = {
            # smoke_hooks (11)
            "_export_smoke_target": (["self"], [], False),
            "_export_smoke_once": (["self", "target"], [], False),
            "_run_export_smoke": (["self"], [], False),
            "_maybe_schedule_export_smoke": (["self"], [], False),
            "_run_difference_smoke": (["self"], [], False),
            "_maybe_schedule_difference_smoke": (["self"], [], False),
            "_origin_smoke_keys": (["self"], [], False),
            "_finish_origin_smoke": (["self", "code"], [], False),
            "_write_origin_smoke_payload": (["self", "out_path", "payload"], [], False),
            "_run_origin_smoke": (["self"], [], False),
            "_maybe_schedule_origin_smoke": (["self"], [], False),
            # undo (7)
            "_reset_undo_history": (["self"], [], False),
            "_sync_undo_actions": (["self"], [], False),
            "_workspace_snapshot": (["self", "label"], [], False),
            "_restore_workspace": (["self", "snapshot"], [], False),
            "_push_undo": (["self", "label"], [], False),
            "undo_workspace": (["self", "_checked"], [], False),
            "redo_workspace": (["self", "_checked"], [], False),
            # export_actions (23)
            "_default_dataset_stem": (["self"], [], False),
            "_ask_save_path": (["self", "title", "default_name", "filters", "default_suffix"], [], False),
            "_ask_open_path": (["self", "title", "filters"], [], False),
            "_operation_log_text": (["self", "output_path"], [], False),
            "_write_operation_log": (["self", "output_path"], [], False),
            "_toast_saved": (["self", "message", "path", "duration"], [], False),
            "_write_recorded_curve": (["path", "dataset", "recipe"], [], True),
            "export_recorded_curve": (["self", "entry"], [], False),
            "export_spectrum": (["self", "path"], [], False),
            "export_kinetics": (["self", "path"], [], False),
            "export_full_dataset": (["self", "path"], [], False),
            "_export_state": (["self"], [], False),
            "_export_figures": (["self"], [], False),
            "_figure_from_map": (["figures", "plot_key"], [], True),
            "_figure_png_bytes": (["figure", "dpi"], [], True),
            "_plot_png_bytes": (["self", "plot_key"], [], False),
            "_collect_plot_pngs": (["self"], [], False),
            "_render_plot_view": (["self", "plot_key"], [], False),
            "_save_plot_image": (["self", "plot_key", "png_only", "path"], ["current_view"], False),
            "_copy_plot_image": (["self", "plot_key"], [], False),
            "save_heatmap_image": (["self", "path"], [], False),
            "export_plots_to_new_ppt": (["self", "path"], [], False),
            "export_plots_to_existing_ppt": (["self", "path"], [], False),
            # menus_shortcuts (5)
            "_new_menu": (["self", "key", "visible"], [], False),
            "_add_action": (
                ["self", "menu", "menu_key", "slug", "label", "handler",
                 "checkable", "group", "checked", "shortcut"],
                [],
                False,
            ),
            "_add_cascade": (["self", "menu", "menu_key", "slug", "label"], [], False),
            "_add_radio_options": (
                ["self", "submenu", "menu_key", "slug_prefix", "options",
                 "checked_index", "handlers"],
                [],
                False,
            ),
            "_build_menu": (["self"], [], False),
            # project_io (12)
            "_window_title_default": (["self"], [], False),
            "_set_window_title_for_project": (["self", "path"], [], False),
            "_project_payload": (["self", "target_path"], [], False),
            "_set_project_settings": (["self", "settings"], [], False),
            "_restore_project_views": (["self", "settings"], [], False),
            "_write_project": (["self", "path"], [], False),
            "new_project": (["self", "confirm"], [], False),
            "save_project": (["self", "path"], [], False),
            "save_project_as": (["self", "path"], [], False),
            "open_project": (["self", "path", "show_notes"], [], False),
            "_open_project_payload": (["self", "payload", "path", "show_notes"], [], False),
            "_resolve_source_path": (["entry", "base_dir"], [], True),
            # retained_ops (41)
            "add_batch_curves": (["self", "products"], [], False),
            "_dedupe_retained_labels": (["items"], [], True),
            "_dataset_source_tip": (["dataset"], [], True),
            "_dataset_tag": (["dataset"], [], True),
            "_unique_retained_label": (["self", "which", "base", "dataset"], [], False),
            "_current_curve_recipe": (["self", "which"], [], False),
            "_curve_recipe_with_factor": (["self", "recipe"], [], False),
            "_rebuild_retained_curves": (["self"], [], False),
            "retain_kinetics": (["self", "_checked"], [], False),
            "retain_spectrum": (["self", "_checked"], [], False),
            "remove_current_kinetics": (["self"], [], False),
            "remove_current_spectrum": (["self"], [], False),
            "remove_last_retained_kinetics": (["self"], [], False),
            "_remove_retained_kinetics_at": (["self", "index", "undo_label", "operation"], [], False),
            "remove_last_retained_spectrum": (["self"], [], False),
            "_remove_retained_spectrum_at": (["self", "index", "undo_label", "operation"], [], False),
            "show_all_curves": (["self", "_checked"], [], False),
            "clear_retained_kinetics": (["self", "_checked"], [], False),
            "clear_retained_spectra": (["self", "_checked"], [], False),
            "_remove_selected_retained_curves": (["self", "which"], [], False),
            "average_kinetics": (["self"], [], False),
            "average_kinetics_range": (["self", "lo", "hi"], [], False),
            "average_spectrum": (["self"], [], False),
            "average_spectrum_range": (["self", "lo", "hi"], [], False),
            "_current_curve_hidden": (["self", "which"], [], False),
            "_legend_export_label": (["self", "which", "key"], [], False),
            "_on_legend_hidden": (["self", "which", "label", "hidden"], [], False),
            "_on_legend_selected": (["self", "which", "label", "selected"], [], False),
            "_record_curve_pick": (["self", "which", "label", "source"], [], False),
            "_show_current_kinetics_menu": (["self", "key", "global_pos"], [], False),
            "_show_retained_curve_menu": (["self", "which", "label", "global_pos"], [], False),
            "_copy_retained_kinetics": (["self", "label"], [], False),
            "_export_kinetics_by_label": (["self", "label"], [], False),
            "_copy_retained_spectrum": (["self", "label"], [], False),
            "_export_spectrum_by_label": (["self", "key"], [], False),
            "toggle_avg_band": (["self", "which"], [], False),
            "start_avg_band": (["self", "which", "focus_input"], [], False),
            "cancel_avg_band": (["self"], [], False),
            "retain_avg_band": (["self"], [], False),
            "is_avg_band_active": (["self", "which"], [], False),
            "_on_avg_band_changed": (["self", "which", "lo", "hi"], [], False),
            # fit_controller (32)
            "_visible_kinetics_fit_curves": (["self"], [], False),
            "_fit_processing_steps": (["self", "node"], [], False),
            "_kinetics_fit_candidates": (["self", "curve_key"], [], False),
            "_kinetics_fit_overlay": (["self", "record", "curves"], [], False),
            "_active_kinetics_fit_overlays": (["self"], [], False),
            "_render_kinetics_fit_overlays": (["self", "colors"], [], False),
            "_kinetics_fit_history": (["self"], [], False),
            "_sync_kinetics_fit_history": (["self"], [], False),
            "_kinetics_fit_enabled": (["self"], [], False),
            "_sync_kinetics_fit_actions": (["self"], [], False),
            "open_kinetics_fit_dialog": (["self", "_checked"], ["curve_key", "candidate"], False),
            "_forget_kinetics_fit_dialog": (["self", "dialog"], [], False),
            "_close_kinetics_fit_dialog": (["self"], [], False),
            "_add_kinetics_fits": (["self", "records"], [], False),
            "_remove_kinetics_fit": (["self", "key"], [], False),
            "_toggle_kinetics_fit_overlay": (["self", "record"], [], False),
            "_read_kinetics_fit_records": (["records"], [], True),
            "_global_kinetics_fit_enabled": (["self"], [], False),
            "_global_kinetics_fit_source": (["self"], [], False),
            "open_global_kinetics_fit_dialog": (["self", "_checked"], [], False),
            "_forget_global_kinetics_fit_dialog": (["self", "dialog"], [], False),
            "_close_global_kinetics_fit_dialog": (["self"], [], False),
            "_sync_global_kinetics_fit": (["self"], [], False),
            "_add_global_kinetics_fits": (["self", "records"], [], False),
            "_remove_global_kinetics_fit": (["self", "key"], [], False),
            "_read_global_kinetics_fit_records": (["records", "global_fit_inputs", "node_map"], [], True),
            "_peak_tracking_enabled": (["self"], [], False),
            "_peak_tracking_source": (["self"], [], False),
            "open_peak_tracking_dialog": (["self", "_checked"], [], False),
            "_forget_peak_tracking_dialog": (["self", "dialog"], [], False),
            "_close_peak_tracking_dialog": (["self"], [], False),
            "_sync_peak_tracking_dialog": (["self"], [], False),
            # origin_controller (27 static/instance methods + classmethod _origin_is_transient)
            "_origin_unique_labels": (["labels"], [], True),
            "_origin_write_columns": (["self", "op", "title", "columns", "labels", "units", "axes"], [], False),
            "_origin_same_axis": (["curves"], [], True),
            "_origin_curve_columns": (["self", "curves", "axis_name"], [], False),
            "_prepare_origin_export": (["self", "plot_key"], [], False),
            "_origin_log_path": (["self"], [], False),
            "_origin_log": (["self", "text"], [], False),
            "_origin_error_details": (["exc"], [], True),
            "_origin_probe_ready": (["self", "op"], [], False),
            "_origin_wait_until_ready": (["self", "op", "timeout", "interval"], [], False),
            "_origin_run_with_retry": (["self", "action", "label"], [], False),
            "_origin_ensure_application": (["self", "op"], [], False),
            "_origin_write_with_launch": (["self", "op", "payload"], [], False),
            "_origin_export_sync": (["self", "plot_key", "payload"], [], False),
            "_origin_release": (["self", "label"], [], False),
            "_origin_helper_source_dir": ([], [], True),
            "_origin_helper_command": (["self"], [], False),
            "_origin_helper_environment": (["self", "request_path", "result_path"], [], False),
            "_origin_helper_exit_text": (["code"], [], True),
            "_origin_default_result": (["log_path"], [], True),
            "_origin_run_helper": (["self", "request", "timeout"], [], False),
            "_origin_export_isolated_sync": (["self", "plot_key", "payload", "selftest"], [], False),
            "_origin_helper_selftest_sync": (["self"], [], False),
            "_origin_export_finished": (["self", "result"], [], False),
            "_origin_payload_column_count": (["payload"], [], True),
            "export_origin_payload": (["self", "plot_key", "payload"], ["log_label"], False),
            "_export_data_to_origin": (["self", "plot_key"], [], False),
        }

        for name, (exp_args, exp_kwonly, exp_static) in expected_methods.items():
            with self.subTest(method=name):
                self.assertIn(name, methods)
                fn = methods[name]
                self.assertEqual([a.arg for a in fn.args.args], exp_args)
                self.assertEqual([a.arg for a in fn.args.kwonlyargs], exp_kwonly)
                decs = [ast.unparse(d) for d in fn.decorator_list]
                self.assertEqual("staticmethod" in decs, exp_static)

        self.assertIn("_origin_is_transient", methods)
        transient_fn = methods["_origin_is_transient"]
        self.assertEqual([a.arg for a in transient_fn.args.args], ["cls", "exc"])
        self.assertIn("classmethod", [ast.unparse(d) for d in transient_fn.decorator_list])

        # Verify keyword-only default on _save_plot_image(..., *, current_view=False)
        save_fn = methods["_save_plot_image"]
        self.assertEqual(ast.unparse(save_fn.args.kw_defaults[0]), "False")

        # Verify no undefined globals in app.py
        unresolved = _undefined_module_globals(tree)
        self.assertEqual(unresolved, [], f"Undefined globals in app.py: {unresolved}")

    def test_dag_and_lazy_qt_boundaries(self):
        for name in (
            "smoke_hooks.py",
            "undo.py",
            "export_actions.py",
            "project_io.py",
            "menus_shortcuts.py",
            "retained_ops.py",
            "fit_controller.py",
            "origin_controller.py",
            "pipeline_controller.py",
            "view_controller.py",
            "plot_actions.py",
        ):
            mod_path = os.path.join(UI_QT_DIR, name)
            with self.subTest(module=name):
                source, tree = _parse_ast(mod_path)
                imports = _imported_modules(tree)
                for imp_name, lineno in imports:
                    self.assertNotIn("app", imp_name.split("."), f"{name}:{lineno} imports {imp_name}")
                    if name == "undo.py":
                        self.assertNotIn("PySide6", imp_name, f"undo.py:{lineno} imports {imp_name}")
                # No top-level PySide6 import in any extracted controller
                for node in tree.body:
                    if isinstance(node, (ast.Import, ast.ImportFrom)):
                        text = ast.unparse(node)
                        self.assertNotIn("PySide6", text, f"Top-level Qt import in {name}: {text}")
                unresolved = _undefined_module_globals(tree)
                self.assertEqual(unresolved, [], f"Undefined globals in {name}: {unresolved}")
                if name == "project_io.py":
                    self.assertIn("source_file_record(\n                csv_path, use_cache=False)", source)

    def test_public_helper_signatures_match_contract(self):
        self.assertEqual(undo_mod.UNDO_LIMIT, 30)
        sig_save = inspect.signature(export_actions.save_plot_image)
        self.assertIn("current_view", sig_save.parameters)
        self.assertEqual(
            sig_save.parameters["current_view"].kind,
            inspect.Parameter.KEYWORD_ONLY,
        )
        self.assertIs(sig_save.parameters["current_view"].default, False)


class _FakeAction:
    def __init__(self):
        self.enabled = None

    def setEnabled(self, value):
        self.enabled = bool(value)


class _FakeControlsPanel:
    def __init__(self):
        self.cmap = None

    def set_cmap(self, cmap):
        self.cmap = cmap


class _FakeApp:
    """Lightweight Qt-free stand-in supporting all sibling `app.<method>` calls."""

    UNDO_LIMIT = undo_mod.UNDO_LIMIT
    CSV_FILTER = export_actions.CSV_FILTER
    IMAGE_FILTER = export_actions.IMAGE_FILTER
    PNG_FILTER = export_actions.PNG_FILTER
    PPTX_FILTER = export_actions.PPTX_FILTER
    PROJECT_SAVE_FILTER = project_io.PROJECT_SAVE_FILTER
    PROJECT_OPEN_FILTER = project_io.PROJECT_OPEN_FILTER
    _ORIGIN_HELPER_TIMEOUT = origin_controller.ORIGIN_HELPER_TIMEOUT
    _ORIGIN_HELPER_ENV = origin_controller.ORIGIN_HELPER_ENV
    _ORIGIN_REQUEST_ENV = origin_controller.ORIGIN_REQUEST_ENV
    _ORIGIN_RESULT_ENV = origin_controller.ORIGIN_RESULT_ENV
    _ORIGIN_LOG_ENV = origin_controller.ORIGIN_LOG_ENV

    def __init__(self):
        self.state = AppState()
        self.data = self.state.data
        self.view = self.state.view
        self.ranges = self.state.ranges
        self.retained = self.state.retained
        self.pipeline_state = self.state.pipeline
        self.lang = "EN"
        self.theme_mode = "light"
        self.plot_style = "Original Modern"
        self.chirp_kinetics_mode = "common"
        self.kinetics_norm = normalization_mod.empty_state()
        self.spectrum_norm = normalization_mod.empty_state()
        self._undo_stack = []
        self._redo_stack = []
        self._restoring_undo = False
        self._undo_action = _FakeAction()
        self._redo_action = _FakeAction()
        self._export_smoke_result = None
        self.controls_panel = _FakeControlsPanel()
        self.window_title = project_io.window_title_default()
        self.toasts = []
        self.origin_logs = []
        self.redraw_calls = 0

    @property
    def pipeline(self):
        return self.state.pipeline.steps

    @pipeline.setter
    def pipeline(self, steps):
        self.state.pipeline.steps = list(steps or [])

    @property
    def _node_ids(self):
        return self.state.pipeline.node_ids

    @_node_ids.setter
    def _node_ids(self, value):
        self.state.pipeline.node_ids = set(value or ())

    @property
    def _node_seq(self):
        return self.state.pipeline.node_seq

    @_node_seq.setter
    def _node_seq(self, value):
        self.state.pipeline.node_seq = dict(value or {"s": 0, "n": 0, "v": 0})

    @property
    def project_path(self):
        return self.state.pipeline.project_path

    @project_path.setter
    def project_path(self, value):
        self.state.pipeline.project_path = value

    def setWindowTitle(self, title):
        self.window_title = str(title)

    def show_toast(self, message, duration=2500):
        self.toasts.append((message, duration))

    def _journal(self, category, op, summary, params=None, targets=None,
                 status="ok", detail=""):
        self.state.journal.append({
            "seq": len(self.state.journal) + 1,
            "category": category,
            "op": op,
            "summary": summary,
            "params": core_kernel.json_safe(params or {}),
            "targets": list(targets or []),
            "status": status,
            "detail": detail,
        })

    def _file_targets(self, paths):
        return [{"kind": "file", "ref": os.path.abspath(str(p)),
                 "name": os.path.basename(str(p))} for p in paths if p]

    def _new_node_id(self, prefix):
        return pipeline_helpers.new_node_id(prefix, self._node_seq, self._node_ids)

    def _ensure_node_id(self, dataset):
        return pipeline_helpers.ensure_node_id(dataset, self._node_seq, self._node_ids)

    def _seed_node_ids(self, ids):
        pipeline_helpers.seed_node_ids(ids, self._node_seq, self._node_ids)

    def _reset_pipeline_state(self):
        self.pipeline, self._node_ids, self._node_seq = pipeline_helpers.reset_state()
        self.kinetics_norm = normalization_mod.empty_state()
        self.spectrum_norm = normalization_mod.empty_state()

    def load_paths(self, paths, show_errors=True):
        for p in paths:
            ds = core_data.Dataset(p)
            self._ensure_node_id(ds)
            self.data.files.append(ds)
        if self.data.files:
            self.set_current(len(self.data.files) - 1)

    def set_current(self, index):
        self.data.dataset = self.data.files[index]
        self.data.wl_idx = 0
        self.data.t_idx = 0
        self.data.tr_dataset = self.data.dataset
        self.data.tr_wl_idx = 0
        self.data.tr_t_idx = 0

    def _tr_view_dataset(self):
        return self.data.tr_dataset or self.data.dataset

    def _tr_wl_index(self):
        return self.data.tr_wl_idx if self.data.tr_wl_idx is not None else self.data.wl_idx

    def _current_tr_times(self):
        ds = self._tr_view_dataset()
        return np.asarray(ds.times, dtype=float)

    def _current_crosshair_time(self):
        return float(np.asarray(self.data.dataset.times, dtype=float)[int(self.data.t_idx or 0)])

    def _norm_active(self, which):
        state = self.kinetics_norm if which == "tr" else self.spectrum_norm
        return normalization_mod.is_active(state)

    def _current_curve_recipe(self, which):
        if which == "tr":
            ds = self._tr_view_dataset()
            idx = int(self._tr_wl_index() or 0)
            return {
                "profile": "tr",
                "target": self._ensure_node_id(ds),
                "index": idx,
                "mode": self.chirp_kinetics_mode,
                "unit_scale": self.view.unit_scale,
                "wavelength_nm": float(ds.wavelengths[idx]),
            }
        ds = self.data.dataset
        idx = int(self.data.t_idx or 0)
        return {
            "profile": "bl",
            "target": self._ensure_node_id(ds),
            "index": idx,
            "mode": self.view.heatmap_mode,
            "unit_scale": self.view.unit_scale,
            "time_ps": float(ds.times[idx]),
        }

    def _curve_recipe_with_factor(self, recipe):
        return recipe

    def _record_data_selection(self, which, source, curve_label=None):
        return None

    def _kinetics_selection(self):
        return None

    def _dedupe_retained_labels(self, items):
        seen, out = set(), []
        for x, y, label in items or ():
            base = str(label)
            cand, idx = base, 2
            while cand in seen:
                cand = f"{base} ({idx})"
                idx += 1
            seen.add(cand)
            out.append((x, y, cand))
        return out

    def _rebuild_retained_curves(self):
        nodes = {item.node_id: item for item in self.data.files}
        unavailable = []
        for which, curves in (("tr", self.retained.curves), ("bl", self.retained.spectra)):
            recipes = self.retained.recipes[which]
            for i, (_x, _y, label) in enumerate(curves):
                recipe = recipes.get(label)
                if recipe is None:
                    continue
                try:
                    x, y = pipeline_helpers.rebuild_curve(nodes[recipe["target"]], recipe)
                except (IndexError, KeyError, TypeError, ValueError):
                    unavailable.append(label)
                else:
                    curves[i] = (x.copy(), y.copy(), label)
        return unavailable

    def _sync_file_list(self): pass
    def _sync_heatmap_actions(self): pass
    def _sync_toolbars(self): pass
    def _sync_sel_entries(self): pass
    def _sync_plot_style_actions(self): pass
    def _sync_global_kinetics_fit(self): pass
    def _refresh_pipeline_panel(self): pass
    def _refresh_pipeline_history(self): pass
    def _update_status(self): pass
    def _close_kinetics_fit_dialog(self): pass
    def _close_global_kinetics_fit_dialog(self): pass
    def _read_kinetics_fit_records(self, raw): return list(raw or [])
    def _read_global_kinetics_fit_records(self, raw): return list(raw or [])
    def _restore_recorded_view_state(self, s, k): pass
    def set_theme(self, theme, persist=False): self.theme_mode = theme
    def set_language(self, lang): self.lang = lang
    def redraw_all(self): self.redraw_calls += 1
    def _origin_log(self, text): self.origin_logs.append(text)

    # Delegate methods bound directly to the decoupled controllers
    def _reset_undo_history(self): return undo_mod.reset_undo_history(self)
    def _sync_undo_actions(self): return undo_mod.sync_undo_actions(self)
    def _workspace_snapshot(self, label=""): return undo_mod.workspace_snapshot(self, label=label)
    def _restore_workspace(self, snapshot): return undo_mod.restore_workspace(self, snapshot)
    def _push_undo(self, label): return undo_mod.push_undo(self, label)
    def undo_workspace(self, _checked=False): return undo_mod.undo_workspace(self, _checked=_checked)
    def redo_workspace(self, _checked=False): return undo_mod.redo_workspace(self, _checked=_checked)

    def _export_smoke_target(self): return smoke_hooks.export_smoke_target()
    def _export_smoke_once(self, target=None): return smoke_hooks.export_smoke_once(self, target=target)
    def _run_export_smoke(self): return smoke_hooks.run_export_smoke(self)
    def _maybe_schedule_export_smoke(self): return smoke_hooks.maybe_schedule_export_smoke(self)
    def _run_difference_smoke(self): return smoke_hooks.run_difference_smoke(self)
    def _maybe_schedule_difference_smoke(self): return smoke_hooks.maybe_schedule_difference_smoke(self)
    def _origin_smoke_keys(self): return smoke_hooks.origin_smoke_keys()
    def _finish_origin_smoke(self, code): return smoke_hooks.finish_origin_smoke(code)
    def _write_origin_smoke_payload(self, out_path, payload): return smoke_hooks.write_origin_smoke_payload(self, out_path, payload)
    def _run_origin_smoke(self): return smoke_hooks.run_origin_smoke(self)
    def _maybe_schedule_origin_smoke(self): return smoke_hooks.maybe_schedule_origin_smoke(self)

    def _default_dataset_stem(self): return export_actions.default_dataset_stem(self)
    def _operation_log_text(self, output_path=None): return export_actions.operation_log_text(self, output_path=output_path)
    def _write_operation_log(self, output_path): return export_actions.write_operation_log(self, output_path)
    def _toast_saved(self, message, path=None, duration=2500): return export_actions.toast_saved(self, message, path=path, duration=duration)
    @staticmethod
    def _write_recorded_curve(path, dataset, recipe): return export_actions.write_recorded_curve(path, dataset, recipe)
    def export_spectrum(self, path=None): return export_actions.export_spectrum(self, path=path)
    def export_kinetics(self, path=None): return export_actions.export_kinetics(self, path=path)
    def export_full_dataset(self, path=None): return export_actions.export_full_dataset(self, path=path)
    @staticmethod
    def _figure_from_map(figures, plot_key): return export_actions.figure_from_map(figures, plot_key)
    def _collect_plot_pngs(self): return export_actions.collect_plot_pngs(self)
    def export_plots_to_new_ppt(self, path=None): return export_actions.export_plots_to_new_ppt(self, path=path)
    def export_plots_to_existing_ppt(self, path=None): return export_actions.export_plots_to_existing_ppt(self, path=path)

    def _window_title_default(self): return project_io.window_title_default()
    def _set_window_title_for_project(self, path): return project_io.set_window_title_for_project(self, path)
    def _project_payload(self, target_path=None): return project_io.project_payload(self, target_path=target_path)
    def _set_project_settings(self, settings): return project_io.set_project_settings(self, settings)
    def _restore_project_views(self, settings): return project_io.restore_project_views(self, settings)
    def _write_project(self, path): return project_io.write_project(self, path)
    def new_project(self, confirm=True): return project_io.new_project(self, confirm=confirm)
    def save_project(self, path=None): return project_io.save_project(self, path=path)
    def save_project_as(self, path=None): return project_io.save_project_as(self, path=path)
    def open_project(self, path=None, show_notes=True): return project_io.open_project(self, path=path, show_notes=show_notes)
    def _open_project_payload(self, payload, path, show_notes=True): return project_io.open_project_payload(self, payload, path, show_notes=show_notes)
    @staticmethod
    def _resolve_source_path(entry, base_dir): return project_io.resolve_source_path(entry, base_dir)

    def _fit_processing_steps(self, node): return fit_controller.fit_processing_steps(self, node)
    @staticmethod
    def _dataset_source_tip(dataset): return retained_ops.dataset_source_tip(dataset)
    @staticmethod
    def _origin_unique_labels(labels): return origin_controller.origin_unique_labels(labels)
    @staticmethod
    def _origin_same_axis(curves): return origin_controller.origin_same_axis(curves)
    def _origin_curve_columns(self, curves, axis_name): return origin_controller.origin_curve_columns(self, curves, axis_name)
    def _origin_log_path(self): return origin_controller.origin_log_path()
    @staticmethod
    def _origin_helper_source_dir(): return origin_controller.origin_helper_source_dir()


class DecoupledControllersUnitTests(unittest.TestCase):
    def setUp(self):
        self.app = _FakeApp()
        self.app.load_paths([SYNTHETIC_CSV])

    def test_undo_push_cap_isolation_redo_and_reset(self):
        app = self.app
        app.UNDO_LIMIT = 3
        ds = app.data.dataset
        x = np.asarray(ds.times, dtype=float).copy()
        y_orig = np.asarray(ds.data[0], dtype=float).copy()
        app.retained.curves.append((x.copy(), y_orig.copy(), "500.0 nm"))
        app.retained.tr_origins["500.0 nm"] = ds.path

        # Push 4 undo steps with cap=3 -> oldest dropped
        for i in range(4):
            app._push_undo(f"step-{i}")
            app.retained.curves[0][1][0] = float(i + 1)

        self.assertEqual(len(app._undo_stack), 3)
        self.assertEqual(app._undo_stack[0]["label"], "step-1")
        self.assertTrue(app._undo_action.enabled)
        self.assertFalse(app._redo_action.enabled)

        # Mutate numpy array in-place; snapshot must stay isolated
        app.retained.curves[0][1][:] = 999.0
        snap = app.undo_workspace()
        self.assertIsNotNone(snap)
        self.assertEqual(snap["label"], "step-3")
        self.assertAlmostEqual(float(app.retained.curves[0][1][0]), 3.0)
        self.assertTrue(app._redo_action.enabled)

        # _restoring_undo guard suppresses push_undo
        app._restoring_undo = True
        try:
            app._push_undo("ignored")
        finally:
            app._restoring_undo = False
        self.assertEqual(len(app._undo_stack), 2)

        # Redo restores mutated state
        redo_snap = app.redo_workspace()
        self.assertIsNotNone(redo_snap)
        self.assertAlmostEqual(float(app.retained.curves[0][1][0]), 999.0)

        # Lowering UNDO_LIMIT from 3 to 1 performs single eviction per push (preserving 3 entries)
        app.UNDO_LIMIT = 3
        for i in range(3):
            app._push_undo(f"keep-{i}")
        self.assertEqual(len(app._undo_stack), 3)
        app.UNDO_LIMIT = 1
        app._push_undo("keep-3")
        self.assertEqual(len(app._undo_stack), 3)
        self.assertEqual([s["label"] for s in app._undo_stack], ["keep-1", "keep-2", "keep-3"])

        # Reset clears both stacks
        app._reset_undo_history()
        self.assertEqual(app._undo_stack, [])
        self.assertEqual(app._redo_stack, [])
        self.assertFalse(app._undo_action.enabled)
        self.assertFalse(app._redo_action.enabled)

    def test_smoke_hooks_env_helpers_and_attach(self):
        keys_to_clear = (
            "TA_QT_EXPORT_SMOKE",
            "TA_QT_EXPORT_SMOKE_CSV",
            "TA_QT_ORIGIN_SMOKE",
            "TA_QT_DIFFERENCE_SMOKE",
        )
        saved_env = {k: os.environ.pop(k, None) for k in keys_to_clear}
        try:
            self.assertIsNone(smoke_hooks.export_smoke_target())
            self.assertEqual(smoke_hooks.origin_smoke_keys(), [])

            with tempfile.TemporaryDirectory() as tmpdir:
                os.environ["TA_QT_EXPORT_SMOKE"] = tmpdir
                self.assertEqual(
                    smoke_hooks.export_smoke_target(),
                    os.path.join(tmpdir, "export_smoke_heatmap.png"),
                )
                png_target = os.path.join(tmpdir, "custom.png")
                os.environ["TA_QT_EXPORT_SMOKE"] = png_target
                self.assertEqual(smoke_hooks.export_smoke_target(), png_target)

                for val in ("auto", "all", "1"):
                    os.environ["TA_QT_ORIGIN_SMOKE"] = val
                    self.assertEqual(
                        smoke_hooks.origin_smoke_keys(),
                        ["spectrum", "kinetics", "heatmap"],
                    )
                os.environ["TA_QT_ORIGIN_SMOKE"] = "spectrum"
                self.assertEqual(smoke_hooks.origin_smoke_keys(), ["spectrum"])

                out_json = os.path.join(tmpdir, "sub", "origin_smoke.json")
                smoke_hooks.write_origin_smoke_payload(
                    self.app, out_json, {"ok": True, "mode": "selftest"}
                )
                with open(out_json, "r", encoding="utf-8") as handle:
                    self.assertEqual(json.load(handle)["mode"], "selftest")

                # export_smoke_once with stubbed _save_plot_image and CSV env fallback
                app_empty = _FakeApp()
                os.environ["TA_QT_EXPORT_SMOKE_CSV"] = SYNTHETIC_CSV
                saved_calls = []
                app_empty._save_plot_image = lambda key, png_only=True, path=None: (
                    saved_calls.append((key, png_only, path)) or path
                )
                out_png = smoke_hooks.export_smoke_once(
                    app_empty, os.path.join(tmpdir, "out", "smoke.png")
                )
                self.assertTrue(out_png.endswith("smoke.png"))
                self.assertTrue(app_empty._export_smoke_result)
                self.assertEqual(len(saved_calls), 1)

            # attach calls the 3 _maybe_schedule_*_smoke methods; unset env is a no-op
            for k in keys_to_clear:
                os.environ.pop(k, None)
            called = []
            probe = types.SimpleNamespace(
                _maybe_schedule_export_smoke=lambda: called.append("export"),
                _maybe_schedule_origin_smoke=lambda: called.append("origin"),
                _maybe_schedule_difference_smoke=lambda: called.append("diff"),
            )
            smoke_hooks.attach(probe)
            self.assertEqual(called, ["export", "origin", "diff"])
            smoke_hooks.maybe_schedule_export_smoke(self.app)
            smoke_hooks.maybe_schedule_origin_smoke(self.app)
            smoke_hooks.maybe_schedule_difference_smoke(self.app)
        finally:
            for k, v in saved_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_export_actions_csv_logs_figure_map_and_pptx(self):
        app = self.app
        with tempfile.TemporaryDirectory() as tmpdir:
            spec_csv = app.export_spectrum(os.path.join(tmpdir, "spec.csv"))
            kin_csv = app.export_kinetics(os.path.join(tmpdir, "kin.csv"))
            full_csv = app.export_full_dataset(os.path.join(tmpdir, "full.csv"))

            self.assertTrue(os.path.isfile(spec_csv))
            self.assertTrue(os.path.isfile(kin_csv))
            self.assertTrue(os.path.isfile(full_csv))
            self.assertTrue(os.path.isfile(os.path.join(tmpdir, "full_log.txt")))

            log_txt = app._operation_log_text(full_csv)
            self.assertEqual(log_txt.splitlines()[0], "easyTA - processing log")
            self.assertIn("synthetic-ta.csv", log_txt)
            self.assertIn("OPERATION JOURNAL", log_txt)
            with mock.patch.object(app, "lang", "ZH"):
                self.assertEqual(app._operation_log_text(full_csv).splitlines()[0],
                                 "easyTA — 处理日志")

            # Round-trip full dataset CSV via core.data.parse_csv
            times, wl, mat = core_data.parse_csv(full_csv)
            self.assertTrue(np.allclose(times, app.data.dataset.times, rtol=1e-6, atol=1e-10))
            self.assertTrue(np.allclose(wl, app.data.dataset.wavelengths, rtol=1e-6, atol=1e-10))
            self.assertTrue(np.allclose(mat, app.data.dataset.data, rtol=1e-6, atol=1e-10))

            # toast_saved writes companion log and boosts duration
            app.toasts.clear()
            toast_target = os.path.join(tmpdir, "toast_item.csv")
            with open(toast_target, "w", encoding="utf-8") as h:
                h.write("x\n")
            log_path = app._toast_saved("Saved!", path=toast_target, duration=1000)
            self.assertTrue(os.path.isfile(log_path))
            self.assertEqual(app.toasts[-1][1], 4000)

            # figure_from_map lookup
            figs = {"heat": "H", "tr": "T", "bl": "B"}
            self.assertEqual(export_actions.figure_from_map(figs, "heatmap"), "H")
            self.assertEqual(export_actions.figure_from_map(figs, "kinetics"), "T")
            self.assertEqual(export_actions.figure_from_map(figs, "spectrum"), "B")
            self.assertIsNone(export_actions.figure_from_map(figs, "missing"))

            # PPTX new + append with stubbed _collect_plot_pngs
            png = _make_minimal_png()
            app._collect_plot_pngs = lambda: [png, png, png]
            ppt_path = os.path.join(tmpdir, "plots.pptx")
            created = app.export_plots_to_new_ppt(ppt_path)
            self.assertEqual(created, ppt_path)
            with zipfile.ZipFile(ppt_path, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("[Content_Types].xml", names)
                self.assertIn("ppt/slides/slide1.xml", names)
                self.assertIn("ppt/media/image1.png", names)
                self.assertIn("ppt/media/image3.png", names)
                self.assertIn(b"<Application>easyTA</Application>", zf.read("docProps/app.xml"))
                ct_xml = zf.read("[Content_Types].xml").decode("utf-8")
                self.assertNotIn("ns0:", ct_xml)
                self.assertIn('<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">', ct_xml)
                master_xml = zf.read("ppt/slideMasters/slideMaster1.xml").decode("utf-8")
                master_root = ET.fromstring(master_xml)
                layout_id = int(
                    master_root.find(
                        ".//{http://schemas.openxmlformats.org/presentationml/2006/main}sldLayoutId"
                    ).attrib["id"]
                )
                self.assertGreaterEqual(layout_id, 2147483648)
                theme_xml = zf.read("ppt/theme/theme1.xml").decode("utf-8")
                for marker in ("<a:ea ", "<a:cs ", "<a:fillStyleLst>", "<a:lnStyleLst>",
                               "<a:effectStyleLst>", "<a:bgFillStyleLst>"):
                    self.assertIn(marker, theme_xml)
                core_xml = zf.read("docProps/core.xml").decode("utf-8")
                self.assertRegex(core_xml, r"Z</dcterms:created>")

            appended = app.export_plots_to_existing_ppt(ppt_path)
            self.assertEqual(appended, ppt_path)
            with zipfile.ZipFile(ppt_path, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("ppt/slides/slide2.xml", names)
                self.assertIn("ppt/media/image6.png", names)
                self.assertNotIn("ns0:", zf.read("[Content_Types].xml").decode("utf-8"))

            # save_plot_image must fail via error handler (not proceed at 300 DPI) when export_figs import fails
            failed_png = os.path.join(tmpdir, "should_not_exist.png")
            critical_calls = []
            fake_qtwidgets = types.SimpleNamespace(
                QMessageBox=types.SimpleNamespace(
                    critical=lambda parent, title, text: critical_calls.append((parent, title, text))
                )
            )
            fake_pyside6 = types.SimpleNamespace(QtWidgets=fake_qtwidgets)
            app._export_figures = lambda: {"heat": object()}
            app._figure_png_bytes = lambda fig, dpi=180: png
            with mock.patch.dict(
                sys.modules,
                {
                    "ta_analyzer.ui_qt.export_figs": None,
                    "PySide6": fake_pyside6,
                    "PySide6.QtWidgets": fake_qtwidgets,
                },
            ):
                res = export_actions.save_plot_image(app, "heatmap", png_only=False, path=failed_png)
            self.assertIsNone(res)
            self.assertFalse(os.path.exists(failed_png))
            self.assertEqual(len(critical_calls), 1)

    def test_project_io_resolve_replay_roundtrip_views_and_new(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            base = os.path.join(tmpdir, "proj")
            sub = os.path.join(base, "data")
            os.makedirs(sub)
            abs_file = os.path.join(tmpdir, "abs.csv")
            rel_file = os.path.join(sub, "rel.csv")
            with open(abs_file, "w", encoding="utf-8") as h:
                h.write("nan,0\n500,1\n")
            with open(rel_file, "w", encoding="utf-8") as h:
                h.write("nan,0\n500,2\n")

            self.assertEqual(
                project_io.resolve_source_path(
                    {"path": abs_file, "rel_path": os.path.join("data", "rel.csv")},
                    base,
                ),
                os.path.abspath(abs_file),
            )
            self.assertEqual(
                project_io.resolve_source_path(
                    {"path": os.path.join(tmpdir, "missing.csv"),
                     "rel_path": os.path.join("data", "rel.csv")},
                    base,
                ),
                os.path.abspath(rel_file),
            )
            self.assertEqual(
                project_io.resolve_source_path(
                    {"path": os.path.join(tmpdir, "missing_only.csv"),
                     "rel_path": "nope.csv"},
                    base,
                ),
                os.path.abspath(os.path.join(tmpdir, "missing_only.csv")),
            )

        # Replay examples/background-subtraction.tas and verify 550 nm baseline 0.130 -> 0.000 mOD
        app = _FakeApp()
        result = app.open_project(BGSUB_RECIPE, show_notes=False)
        self.assertIsNone(result["replay_error"])
        self.assertEqual(result["missing"], [])
        self.assertEqual(len(app.data.files), 2)
        out_ds = app.data.dataset
        wl_idx = int(np.argmin(np.abs(out_ds.wavelengths - 550.0)))
        neg_mask = out_ds.times < 0
        self.assertAlmostEqual(
            float(np.mean(out_ds.data[wl_idx, neg_mask])) * 1000.0,
            0.000,
            places=6,
        )

        # Save + open round-trip
        with tempfile.TemporaryDirectory() as tmpdir:
            tas_path = os.path.join(tmpdir, "saved.tas")
            app.ranges.tr_ylim = (-5.0, 10.0)
            app.ranges.auto_lock_tr = False
            saved = app.save_project(tas_path)
            self.assertEqual(saved, tas_path)
            self.assertTrue(os.path.isfile(tas_path))
            self.assertIn("saved.tas", app.window_title)

            app2 = _FakeApp()
            reopened = app2.open_project(tas_path, show_notes=False)
            self.assertIsNone(reopened["replay_error"])
            self.assertEqual(len(app2.data.files), 2)
            self.assertEqual(app2.ranges.tr_ylim, (-5.0, 10.0))
            self.assertFalse(app2.ranges.auto_lock_tr)

        # restore_project_views rejects non-finite / inverted limits and clears auto-lock
        app.ranges.auto_lock_tr = True
        app.ranges.auto_lock_bl = True
        app._restore_project_views({
            "vmin": float("nan"),
            "vmax": float("inf"),
            "tr_xlim": [10.0, 1.0],
            "tr_ylim": [-1.0, 2.0],
            "bl_xlim": [float("nan"), 600.0],
            "bl_ylim": [-2.0, 3.0],
        })
        self.assertIsNone(app.ranges.vmin)
        self.assertIsNone(app.ranges.vmax)
        self.assertIsNone(app.ranges.tr_xlim)
        self.assertEqual(app.ranges.tr_ylim, (-1.0, 2.0))
        self.assertIsNone(app.ranges.bl_xlim)
        self.assertEqual(app.ranges.bl_ylim, (-2.0, 3.0))
        self.assertFalse(app.ranges.auto_lock_tr)
        self.assertFalse(app.ranges.auto_lock_bl)

        # set_project_settings validates unit_scale against fixed UNIT_OD / UNIT_MOD constants
        app.UNIT_MOD = 2000.0
        app.view.unit_scale = 1.0
        app._set_project_settings({"unit_scale": 1000.0})
        self.assertEqual(app.view.unit_scale, 1000.0)

        # new_project(confirm=False) resets everything cleanly
        app.new_project(confirm=False)
        self.assertEqual(app.data.files, [])
        self.assertIsNone(app.data.dataset)
        self.assertIsNone(app.project_path)
        self.assertEqual(app.window_title, "easyTA")
        app.lang = "ZH"
        self.assertEqual(project_io.update_window_title(app), "easyTA")
        self.assertEqual(app.pipeline, [])
        self.assertEqual(app.state.journal[-1]["op"], "new_project")

    def test_fit_controller_records_and_peak_tracking_source(self):
        from ta_analyzer.core.global_kinetics import input_matrix_sha256
        from ta_analyzer.core.peak_tracking import build_peak_kinetics_candidate, track_peak_evolution

        # Single-curve kinetics fit record reader (accepts valid v1, rejects invalid/duplicates)
        times = np.geomspace(0.2, 50.0, 40)
        comp = 0.5 * np.exp(-times / 5.0)
        vals = comp + 0.01
        kres = {
            "converged": True,
            "predicted": vals.tolist(),
            "residuals": np.zeros_like(vals).tolist(),
            "mask": np.ones(times.shape, dtype=bool).tolist(),
            "components": [comp.tolist()],
            "parameters": [
                {"name": "tau1", "value": 5.0, "stderr": 0.1},
                {"name": "A1", "value": 0.5, "stderr": 0.01},
                {"name": "C", "value": 0.01, "stderr": 0.001},
            ],
        }
        valid_k = {
            "version": 1,
            "id": "k1",
            "source": {"legend_key": "__current__", "extraction": {}, "node": "s1"},
            "input": {"times": times.tolist(), "values": vals.tolist()},
            "settings": {"components": 1},
            "result": kres,
        }
        bad_shape = {**valid_k, "id": "k-bad", "input": {"times": [1.0, 2.0], "values": [1.0]}}
        dup_k = {**valid_k}
        parsed_k = fit_controller.read_kinetics_fit_records([valid_k, bad_shape, dup_k, {"version": 99}])
        self.assertEqual([r["id"] for r in parsed_k], ["k1"])

        # Global kinetics fit record reader (v1 + v2 node_map + v2 pool + SHA-256 verification)
        g_times = np.geomspace(0.2, 40.0, 25)
        g_wl = np.array([500.0, 520.0, 540.0, 560.0])
        dads = np.array([[1.0, 0.8, 0.4, -0.2]])
        g_mat = np.outer(dads[0], np.exp(-g_times / 6.0))
        g_mask = np.ones(g_mat.shape, dtype=bool)
        g_settings = {
            "components": 1,
            "background": False,
            "irf": False,
            "range_ps": [float(g_times[0]), float(g_times[-1])],
            "range_nm": [500.0, 560.0],
        }
        gres = {
            "converged": True,
            "n_points": int(g_mat.size),
            "n_free": 1,
            "warnings": [],
            "rmse": 0.0,
            "aic": -100.0,
            "bic": -95.0,
            "dads": dads,
            "background_spectrum": None,
            "parameters": [{"name": "tau1", "value": 6.0, "stderr": 0.05}],
            "predicted": g_mat.copy(),
            "residuals": np.zeros_like(g_mat),
            "mask": g_mask,
        }
        ds = core_data.Dataset.derived(g_times, g_wl, g_mat, "synth.csv", node_id="s1")
        sha = input_matrix_sha256(g_times, g_wl, g_mat)
        compact_result = {k: v for k, v in gres.items() if k not in ("predicted", "residuals", "mask")}

        v1_rec = {
            "version": 1,
            "id": "g-v1",
            "source": {"node": "s1"},
            "input": {"times": g_times, "wavelengths": g_wl, "values": g_mat},
            "settings": g_settings,
            "result": gres,
        }
        v2_node_rec = {
            "version": 2,
            "id": "g-v2-node",
            "source": {"node": "s1"},
            "input_ref": {"kind": "node", "node": "s1", "sha256": sha},
            "settings": g_settings,
            "result": compact_result,
        }
        v2_pool_rec = {
            "version": 2,
            "id": "g-v2-pool",
            "source": {"node": "missing"},
            "input_id": "pool-1",
            "settings": g_settings,
            "result": compact_result,
        }
        v2_tampered = {
            **v2_pool_rec,
            "id": "g-v2-bad-sha",
            "input_id": "pool-bad",
        }
        pool = {
            "pool-1": {"times": g_times, "wavelengths": g_wl, "values": g_mat, "sha256": sha},
            "pool-bad": {"times": g_times, "wavelengths": g_wl, "values": g_mat, "sha256": "0" * 64},
        }

        def _pure_numpy_reconstruct(t_arr, wl_arr, v_arr, _cfg, res_dict):
            tau1 = float(res_dict["parameters"][0]["value"])
            pred = np.outer(np.asarray(res_dict["dads"], dtype=float)[0], np.exp(-np.asarray(t_arr, dtype=float) / tau1))
            mask = np.ones((np.asarray(wl_arr).size, np.asarray(t_arr).size), dtype=bool)
            return {**res_dict, "predicted": pred, "residuals": np.asarray(v_arr, dtype=float) - pred, "mask": mask}

        with mock.patch.object(fit_controller, "reconstruct_global_fit", side_effect=_pure_numpy_reconstruct):
            parsed_g = fit_controller.read_global_kinetics_fit_records(
                [v1_rec, v2_node_rec, v2_pool_rec, v2_tampered],
                global_fit_inputs=pool,
                node_map={"s1": ds},
            )
        self.assertEqual([r["id"] for r in parsed_g], ["g-v1", "g-v2-node", "g-v2-pool"])
        for rec in parsed_g:
            self.assertTrue(np.allclose(rec["result"]["predicted"], gres["predicted"], rtol=1e-10, atol=1e-12))

        # Peak tracking source & candidate flow
        empty_app = _FakeApp()
        self.assertFalse(fit_controller.peak_tracking_enabled(empty_app))
        self.assertIsNone(fit_controller.peak_tracking_source(empty_app))

        app = self.app
        self.assertTrue(fit_controller.peak_tracking_enabled(app))
        src = fit_controller.peak_tracking_source(app)
        self.assertEqual(src["unit_scale"], app.view.unit_scale)
        self.assertEqual(src["wl_mode"], app.view.wl_mode)
        self.assertEqual(src["source"]["node"], app.data.dataset.node_id)
        track_res = track_peak_evolution(src["times"], src["wavelengths"], src["values"])
        cand = build_peak_kinetics_candidate(
            track_res,
            observable="peak_wl_nm",
            dataset_name=src["source"]["dataset"],
            node_id=src["source"]["node"],
            processing=src["source"]["processing"],
            source_origin=src["source"]["origin"],
        )
        self.assertEqual(cand["source"]["kind"], "peak_tracking")

    def test_origin_controller_helpers_environment_and_columns(self):
        self.assertEqual(origin_controller.origin_helper_exit_text(None), "unknown")
        self.assertEqual(origin_controller.origin_helper_exit_text(0), "0")
        self.assertEqual(origin_controller.origin_helper_exit_text(1), "1")
        self.assertEqual(origin_controller.origin_helper_exit_text(-1073741819), "0xC0000005")
        self.assertEqual(origin_controller.origin_helper_exit_text(0xC0000005), "0xC0000005")

        self.assertEqual(origin_controller.origin_payload_column_count(None), 0)
        self.assertEqual(origin_controller.origin_payload_column_count(("T", [[1], [2], [3]], [], [], [])), 3)
        self.assertEqual(origin_controller.origin_payload_column_count({"columns": [[1], [2]]}), 2)
        self.assertEqual(
            origin_controller.origin_payload_column_count({"sheets": [{"columns": [[1], [2]]}, {"columns": [[3]]}]}),
            3,
        )

        src_dir = origin_controller.origin_helper_source_dir()
        self.assertTrue(os.path.isfile(os.path.join(src_dir, "ta_analyzer", "__init__.py")))

        with mock.patch.dict(
            os.environ,
            {"TA_QT_EXPORT_SMOKE": "1", "TA_ORIGIN_HELPER": "old"},
            clear=False,
        ):
            env = origin_controller.origin_helper_environment(self.app, "/tmp/req.pkl", "/tmp/res.json")
        self.assertNotIn("TA_QT_EXPORT_SMOKE", env)
        self.assertEqual(env["MPLBACKEND"], "Agg")
        self.assertEqual(env[origin_controller.ORIGIN_HELPER_ENV], "1")
        self.assertEqual(env[origin_controller.ORIGIN_REQUEST_ENV], "/tmp/req.pkl")
        self.assertEqual(env[origin_controller.ORIGIN_RESULT_ENV], "/tmp/res.json")
        self.assertIn(origin_controller.ORIGIN_LOG_ENV, env)
        self.assertTrue(env["PYTHONPATH"].startswith(src_dir))

        # Shared axis vs distinct axis column building
        t_shared = np.array([1.0, 2.0, 3.0])
        cols, names, units, axes = origin_controller.origin_curve_columns(
            self.app,
            [
                (t_shared, np.array([0.1, 0.2, 0.3]), "500 nm", "mOD"),
                (t_shared, np.array([0.4, 0.5, 0.6]), "500 nm", "mOD"),
            ],
            "Time",
        )
        self.assertEqual(len(cols), 3)
        self.assertEqual(names, ["Time", "500 nm", "500 nm (2)"])
        self.assertEqual(units, ["ps", "mOD", "mOD"])
        self.assertEqual(axes, ["x", "y", "y"])

        cols2, names2, units2, axes2 = origin_controller.origin_curve_columns(
            self.app,
            [
                (np.array([1.0, 2.0]), np.array([0.1, 0.2]), "500 nm", "mOD"),
                (np.array([1.0, 2.0, 3.0]), np.array([0.3, 0.4, 0.5]), "550 nm", "mOD"),
            ],
            "Time",
        )
        self.assertEqual(len(cols2), 4)
        self.assertEqual(names2, ["Time (500 nm)", "500 nm", "Time (550 nm)", "550 nm"])
        self.assertEqual(units2, ["ps", "mOD", "ps", "mOD"])
        self.assertEqual(axes2, ["x", "y", "x", "y"])


@unittest.skipUnless(_QT_AVAILABLE, _QT_SKIP_REASON)
class OffscreenQtAppIntegrationTests(unittest.TestCase):
    def setUp(self):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        os.environ["TA_QT_NO_SPLASH"] = "1"
        from ta_analyzer.ui_qt.app import create_app

        self.qt_app, self.window = create_app(theme_mode="light", lang="EN")
        self.tmpdir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)

    def tearDown(self):
        try:
            self.window.new_project(confirm=False)
            self.window.close()
            self.window.deleteLater()
            self.qt_app.processEvents()
        finally:
            self.tmpdir.cleanup()

    def test_qt_app_undo_project_and_exports_roundtrip(self):
        win = self.window
        win.load_paths([SYNTHETIC_CSV], show_errors=False)
        self.assertIsNotNone(win.data.dataset)

        win.retain_kinetics()
        self.assertEqual(len(win.retained.curves), 1)
        win.undo_workspace()
        self.assertEqual(len(win.retained.curves), 0)
        win.redo_workspace()
        self.assertEqual(len(win.retained.curves), 1)

        reopened = win.open_project(BGSUB_RECIPE, show_notes=False)
        self.assertIsNone(reopened["replay_error"])
        out_ds = win.data.dataset
        wl_idx = int(np.argmin(np.abs(out_ds.wavelengths - 550.0)))
        neg_mask = out_ds.times < 0
        self.assertAlmostEqual(
            float(np.mean(out_ds.data[wl_idx, neg_mask])) * 1000.0,
            0.000,
            places=6,
        )

        tas_out = os.path.join(self.tmpdir.name, "roundtrip.tas")
        self.assertEqual(win.save_project(tas_out), tas_out)
        self.assertTrue(os.path.isfile(tas_out))
        reloaded = win.open_project(tas_out, show_notes=False)
        self.assertIsNone(reloaded["replay_error"])

        spec_csv = os.path.join(self.tmpdir.name, "spec.csv")
        kin_csv = os.path.join(self.tmpdir.name, "kin.csv")
        full_csv = os.path.join(self.tmpdir.name, "full.csv")
        heat_png = os.path.join(self.tmpdir.name, "heat.png")
        ppt_path = os.path.join(self.tmpdir.name, "plots.pptx")

        self.assertEqual(win.export_spectrum(spec_csv), spec_csv)
        self.assertEqual(win.export_kinetics(kin_csv), kin_csv)
        self.assertEqual(win.export_full_dataset(full_csv), full_csv)
        self.assertEqual(win.save_heatmap_image(heat_png), heat_png)
        self.assertEqual(win.export_plots_to_new_ppt(ppt_path), ppt_path)
        self.assertEqual(win.export_plots_to_existing_ppt(ppt_path), ppt_path)

        for p in (spec_csv, kin_csv, full_csv, heat_png, ppt_path):
            self.assertTrue(os.path.isfile(p) and os.path.getsize(p) > 0)
        with zipfile.ZipFile(ppt_path, "r") as zf:
            self.assertIn("ppt/slides/slide2.xml", set(zf.namelist()))


if __name__ == "__main__":
    unittest.main()
