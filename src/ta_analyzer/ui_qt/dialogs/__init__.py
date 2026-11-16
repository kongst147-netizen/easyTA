# -*- coding: utf-8 -*-
"""B3 五个 Qt 处理对话框 + 基类/共用 helper（b3-plan.md §2.4）。

模块分工：

* background.py —— 前 n 条光谱平均后扣背景（background_subtract）；
* smooth.py     —— 时间/波长轴 adjacent 平均或 FFT 低通（smooth）；
* t0.py         —— 把任一时间点设为新零点（t0_shift）；
* chirp.py      —— 半峰/噪声跳变检测 + t0(x) 拟合 + common/high-order 校正；
* manual_fit.py —— 手动点选 + 鲁棒拟合 + 应用到 chirp 状态或直接校正数据。

统一结构（DialogBase）：Header（标题 + 副标题）/ Body / Footer（左侧状态文字 +
右侧按钮），对应 v1 ui/widgets.py 的 BaseDialog；预览一律用
ui_qt/preview.FigurePreview（matplotlib Agg 渲染到 QWidget）。

**app 端契约**（b3-plan §2.2，由 pipeline-dev 在 ui_qt/app.py 实现；对话框不
直接改 files/流水线记录）：

* 读：app.state.data.{dataset, files, wl_idx, t_idx}、
  app.state.view.{cmap_name, unit_scale, wl_mode, heatmap_mode}、
  app.state.ranges.{vmin, vmax}、app.lang、app.theme_mode；
* 应用：result = run_pipeline_op(op, [source], params) →
  app._apply_op_result(result) → app._record_op(op, [source], params, dataset)；
  对话框只负责组装 params（数值口径与 v1 逐项一致）；
* helper：app._apply_op_result / _record_op / show_toast / _signal_ylabel /
  _get_cmap / _style_preview_axes / _current_tr_times / _current_tr_values /
  _current_bl_values / _wl_axis_label。helper 缺失时本模块的轻量兜底只用于
  开发期 FakeApp；门禁会显式断言真实 QtApp 上这些 helper 存在。

open_* 返回 QDialog 实例（非阻塞 show()），没有数据集时弹提示并返回 None。
"""
import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from ...core.ops import run_pipeline_op as _run_pipeline_op  # noqa: F401  (re-export 便于单测 patch)
from ..i18n import L
from .. import preview as preview_mod
from ..preview import FigurePreview  # noqa: F401  (对话框统一从这里取)


# --------------------------------------------------------------------------- #
# app 状态 / 文案 / helper 的薄封装
# --------------------------------------------------------------------------- #
def data_state(app):
    """app.state.data（B2 AppState 分组；FakeApp 只需同名字段）。"""
    state = getattr(app, "state", None)
    return getattr(state, "data", None) or getattr(app, "data")


def view_state(app):
    state = getattr(app, "state", None)
    return getattr(state, "view", None) or getattr(app, "view")


def range_state(app):
    state = getattr(app, "state", None)
    return getattr(state, "ranges", None) or getattr(app, "ranges")


def current_dataset(app):
    """当前数据集；没有时 None。"""
    return getattr(data_state(app), "dataset", None)


def strings(app):
    """当前语言的文案表（v1 app.L[app.lang]；缺 L 时用 ui_qt.i18n）。"""
    table = getattr(app, "L", None)
    lang = getattr(app, "lang", None)
    if table:
        return table.get(lang) or table.get("EN") or {}
    return L.get(lang) or L.get("EN") or {}


def parent_window(app):
    """对话框 parent：QtApp 是 QWidget；FakeApp 返回 None（离屏也可构造）。"""
    return app if isinstance(app, QtWidgets.QWidget) else None


def signal_ylabel(app):
    """信号单位标签 mOD/ΔA（优先 app helper，兜底 v1 口径）。"""
    helper = getattr(app, "_signal_ylabel", None)
    if callable(helper):
        return helper()
    from ..plotting import signal_label
    return signal_label(view_state(app).unit_scale)


def get_cmap(app):
    """matplotlib colormap（bad 透明），优先 app._get_cmap。"""
    helper = getattr(app, "_get_cmap", None)
    if callable(helper):
        return helper()
    import matplotlib
    cmap = matplotlib.colormaps.get_cmap(view_state(app).cmap_name).copy()
    cmap.set_bad("none")
    return cmap


def theme_name(app):
    """当前主题名（B2 AppState.theme / app.theme_mode）。"""
    state = getattr(app, "state", None)
    return getattr(app, "theme_mode", None) or getattr(state, "theme", "light")


def style_preview_axes(app, ax, title=None):
    """预览轴样式：优先 app._style_preview_axes，兜底 preview.style_axes。"""
    helper = getattr(app, "_style_preview_axes", None)
    if callable(helper):
        return helper(ax, title)
    return preview_mod.style_axes(
        ax, preview_mod.preview_theme_spec(theme_name(app)), title)


def show_toast(app, text):
    """状态栏轻提示（优先 app.show_toast）。"""
    helper = getattr(app, "show_toast", None)
    if callable(helper):
        return helper(text)
    status_bar = getattr(app, "statusBar", None)
    if callable(status_bar):
        status_bar().showMessage(str(text), 2500)
    return None


def show_info(parent, title, text):
    QtWidgets.QMessageBox.information(parent, title, text)


def show_error(parent, title, text):
    QtWidgets.QMessageBox.critical(parent, title, text)


def apply_pipeline_step(app, op, source, params):
    """对话框统一的"应用"路径（b3-plan §2.4，顺序与 v1 完全一致）。

    run_pipeline_op → app._apply_op_result(result) → app._record_op(op,
    [source], params, dataset)，返回新 dataset。数值口径由 params 决定，
    对话框不直接改 files。
    """
    push_undo = getattr(app, "_push_undo", None)
    if callable(push_undo):
        try:
            from ...core.kernel import PIPELINE_OP_LABELS
            label = "Apply %s" % PIPELINE_OP_LABELS.get(op, op)
        except Exception:       # noqa: BLE001 - 文案映射失败不影响主流程
            label = "Apply %s" % op
        push_undo(label)
    result = _run_pipeline_op(op, [source], params)
    dataset = app._apply_op_result(result)
    app._record_op(op, [source], params, dataset)
    return dataset


# --------------------------------------------------------------------------- #
# 对话框基类
# --------------------------------------------------------------------------- #
class DialogBase(QtWidgets.QDialog):
    """三段式对话框：Header（标题 + 副标题）/ Body / Footer（状态 + 按钮）。

    对应 v1 ui/widgets.py::BaseDialog；B3 不做模态 grab（非阻塞 show），
    关闭统一走 :meth:cancel。子类在 self.body_layout 里铺内容，用
    :meth:add_footer_buttons 加按钮（primary=True 为默认按钮/回车触发）。
    """

    DEFAULT_SIZE = (780, 560)

    def __init__(self, parent, title, subtitle=None, resizable=True,
                 minsize=None):
        super().__init__(parent)
        self._dialog_title = str(title)
        self.setWindowTitle(self._dialog_title)
        self.setWindowModality(QtCore.Qt.NonModal)
        self.setModal(False)
        self.setSizeGripEnabled(bool(resizable))
        self._default_button = None
        self.footer_buttons = {}
        self.footer_status = None
        self._status_layout = None
        self._button_layout = None
        self._centered = False

        # v3.2.0：统一弹窗视觉（plan §3.2/§3.3 #6）——24/20/24/18 留白、
        # 12px 块间距；标题字号/字重交给 QSS QLabel#dialog_title（16pt/600），
        # 不再用 setFont 覆盖。文本与 objectName 不变。
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 18)
        root.setSpacing(12)

        self.title_label = QtWidgets.QLabel(self._dialog_title, self)
        self.title_label.setObjectName("dialog_title")
        root.addWidget(self.title_label)

        self.subtitle_label = None
        if subtitle:
            self.subtitle_label = QtWidgets.QLabel(str(subtitle), self)
            self.subtitle_label.setObjectName("dialog_subtitle")
            self.subtitle_label.setWordWrap(True)
            root.addWidget(self.subtitle_label)

        # 发丝分隔线：QSS QFrame#dialog_separator 负责 DIVIDER 颜色（1px）。
        separator = QtWidgets.QFrame(self)
        separator.setObjectName("dialog_separator")
        separator.setFrameShape(QtWidgets.QFrame.NoFrame)
        separator.setFrameShadow(QtWidgets.QFrame.Plain)
        separator.setFixedHeight(1)
        root.addWidget(separator)

        self.body = QtWidgets.QWidget(self)
        self.body.setObjectName("dialog_body")
        self.body_layout = QtWidgets.QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(0, 6, 0, 6)
        self.body_layout.setSpacing(10)
        root.addWidget(self.body, 1)

        self._footer = QtWidgets.QWidget(self)
        self._footer.setObjectName("dialog_footer")
        footer_layout = QtWidgets.QHBoxLayout(self._footer)
        footer_layout.setContentsMargins(0, 6, 0, 0)
        footer_layout.setSpacing(8)
        self._status_layout = QtWidgets.QVBoxLayout()
        self._status_layout.setContentsMargins(0, 0, 0, 0)
        footer_layout.addLayout(self._status_layout, 1)
        self._button_layout = QtWidgets.QHBoxLayout()
        self._button_layout.setContentsMargins(0, 0, 0, 0)
        self._button_layout.setSpacing(8)
        footer_layout.addLayout(self._button_layout, 0)
        root.addWidget(self._footer)

        if minsize:
            self.setMinimumSize(int(minsize[0]), int(minsize[1]))
        else:
            self.setMinimumSize(*self.DEFAULT_SIZE)
        self.resize(*self.DEFAULT_SIZE)

    # ------------------------------------------------------------------ #
    # footer
    # ------------------------------------------------------------------ #
    def add_footer_buttons(self, buttons, status_text=None):
        """buttons: [(text, command, primary), ...]，从左到右书写、右对齐。

        status_text 显示在 footer 左侧（检测结果 / 进度 / 校验提示固定位置）。
        """
        while self._button_layout.count():
            item = self._button_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.footer_buttons = {}
        for text, command, primary in buttons:
            button = QtWidgets.QPushButton(str(text), self._footer)
            button.setObjectName("dialog_button_%d" % len(self.footer_buttons))
            # v3.2.0：footer 按钮统一手型光标/30px 高度；主按钮打 primary
            # 属性走 QSS 实心强调色（对象名、文本、点击回调与默认按钮语义不变）。
            button.setCursor(QtCore.Qt.PointingHandCursor)
            button.setMinimumHeight(30)
            if primary:
                button.setProperty("primary", True)
                button.setDefault(True)
                self._default_button = button
            button.clicked.connect(
                (lambda _checked=False, callback=command: callback()))
            try:
                style = button.style()
                style.unpolish(button)
                style.polish(button)
            except Exception:       # noqa: BLE001 - 视觉 polish 不得阻断对话框
                pass
            self._button_layout.addWidget(button)
            self.footer_buttons[str(text)] = button
        self.footer_status = QtWidgets.QLabel(
            "" if status_text is None else str(status_text), self._footer)
        self.footer_status.setObjectName("dialog_status")
        self.footer_status.setWordWrap(True)
        self._status_layout.addWidget(self.footer_status)

    def set_status(self, text):
        if self.footer_status is not None:
            self.footer_status.setText(str(text))
        return text

    def set_subtitle(self, text):
        if self.subtitle_label is not None:
            self.subtitle_label.setText(str(text))

    def set_title(self, text):
        """同时更新窗口标题与页内标题（v1 BaseDialog.set_title）。"""
        self._dialog_title = str(text)
        self.setWindowTitle(self._dialog_title)
        self.title_label.setText(self._dialog_title)

    # ------------------------------------------------------------------ #
    # 显示 / 关闭
    # ------------------------------------------------------------------ #
    def show(self):
        super().show()
        if not self._centered:
            self._centered = True
            self._center_on_parent()
        return self

    def _center_on_parent(self):
        parent = self.parentWidget()
        if parent is None:
            return
        try:
            host = parent.window()
            geometry = host.frameGeometry()
            frame = self.frameGeometry()
            frame.moveCenter(geometry.center())
            self.move(frame.topLeft())
        except Exception:       # noqa: BLE001 - 无父窗口/离屏时无需居中
            return

    def _cleanup(self):
        """关闭前的内部清理钩子；子类覆盖（清 app 引用、停定时器等）。"""

    def _release(self):
        """隐藏并交给事件循环销毁（NB4/P3：反复 open/cancel 不累积 QDialog/Figure）。"""
        self.hide()
        self.deleteLater()

    def cancel(self):
        """Esc / Cancel / 关闭按钮的统一出口：清理 + hide + deleteLater。"""
        self._cleanup()
        self._release()

    def keyPressEvent(self, event):
        if event.key() == QtCore.Qt.Key_Escape:
            self.cancel()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event):
        """close()/右上角 X 也走同一销毁路径（先清理再 deleteLater）。"""
        self._cleanup()
        event.accept()
        self.deleteLater()


def __getattr__(name):
    """PEP 562 懒加载：open_batch 由 pipeline-dev 写在 dialogs/batch.py。

    这样 import 本包不会拉起 batch 依赖；app.py 直接 from .dialogs import
    batch 也不受影响，而在本包上取 open_batch 时返回 batch 里的真实函数。
    """
    if name == "open_batch":
        from .batch import open_batch
        return open_batch
    raise AttributeError("module %r has no attribute %r" % (__name__, name))


# --------------------------------------------------------------------------- #
# 五个对话框（函数体在各子模块；这里集中 re-export，app.py 只需 import 一处）
# --------------------------------------------------------------------------- #
from .background import BackgroundDialog, open_background  # noqa: E402
from .smooth import SmoothDialog, open_smooth  # noqa: E402
from .t0 import TimeZeroDialog, open_t0  # noqa: E402
from .chirp import ChirpDialog, open_chirp  # noqa: E402
from .manual_fit import ManualFitDialog, open_manual_fit  # noqa: E402

__all__ = [
    "DialogBase",
    "FigurePreview",
    "BackgroundDialog", "SmoothDialog", "TimeZeroDialog", "ChirpDialog",
    "ManualFitDialog",
    "open_background", "open_smooth", "open_t0", "open_chirp",
    "open_manual_fit", "open_batch",
    "apply_pipeline_step", "current_dataset", "strings",
    "signal_ylabel", "get_cmap", "style_preview_axes", "show_toast",
]
