# -*- coding: utf-8 -*-
"""PySide6 UI 层（B1 壳层；v3.2.4 起包级懒导入）。

- 默认 GUI 入口：python v2/main.py（见 ta_analyzer.__main__._run_gui_qt）。
- v3.2.4 启动优化：本 __init__ 不再 import .app（否则仅导入轻量子模块
  ui_qt.splash 也会拉起 PySide6/pyqtgraph/numpy 全链路）；QtApp/create_app
  通过 PEP 562 的 __getattr__ 懒加载，from ta_analyzer.ui_qt import create_app
  等既有写法保持可用。
"""
__all__ = ["QtApp", "create_app"]


def __getattr__(name):
    if name in __all__:
        from . import app as app_module
        return getattr(app_module, name)
    raise AttributeError("module %r has no attribute %r" % (__name__, name))


def __dir__():
    return sorted(set(globals()) | set(__all__))
