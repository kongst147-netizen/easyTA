"""Copy analysis data without touching CSV files or the user's plot settings."""
from PySide6 import QtCore, QtGui, QtWidgets

from ...core.analysis_tables import tsv
from .. import plot_actions


class CopyDataButton(QtWidgets.QPushButton):
    def __init__(self, parent, lang, provider, items, *, table=None, table_key=None):
        self.zh = lang == "ZH"
        self.caption = "复制数据" if self.zh else "Copy data"
        super().__init__(self.caption, parent)
        self.setObjectName("copy_analysis_data")
        self.setAutoDefault(False)
        self.setMinimumHeight(30)
        self.provider = provider
        menu = QtWidgets.QMenu(self)
        self.choices = {}
        for key, zh, en in items:
            action = menu.addAction(zh if self.zh else en)
            action.setObjectName("copy_"+key)
            action.triggered.connect(lambda checked=False, k=key: self.copy(k))
            self.choices[key] = action
        self.setMenu(menu)
        self.reset_timer = QtCore.QTimer(self, singleShot=True, interval=1800)
        self.reset_timer.timeout.connect(lambda: self.setText(self.caption))
        if table is not None:
            table.setToolTip("Ctrl+C 复制选中行，含列名" if self.zh else "Ctrl+C copies selected rows with headers")
            self.shortcut = QtGui.QShortcut(QtGui.QKeySequence.StandardKey.Copy, table)
            self.shortcut.setContext(QtCore.Qt.WidgetShortcut)
            self.shortcut.activated.connect(lambda: self.copy(
                table_key, {i.row() for i in table.selectionModel().selectedRows()}))

    def copy(self, key, selected=None):
        if not self.isEnabled() or not self.choices[key].isEnabled():
            return False
        text = tsv(self.provider(key), selected)
        if text:
            plot_actions.set_clipboard(text)
            self.setText("已复制" if self.zh else "Copied")
        else:
            self.setText("暂无数据" if self.zh else "No data")
        self.reset_timer.start()
        return bool(text)
