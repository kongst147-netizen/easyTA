# -*- coding: utf-8 -*-
"""右下控制面板：顶行操作区 + DATASETS 列表 + COLOR MAP 选择与预览。

v3.2.0 现代外观（v3.2.0-ui-plan.md §3.3 #5）：卡片留白 20/18/20/20、spacing 12，
列表行距/滚动更紧凑，COLOR MAP 行 + 圆角渐变条（QPainter 画 LUT，主题无关）。

v3.2.3（用户需求）：去掉 WORKSPACE / Data controls / DATASETS 三个标题，
原「标题 + Open CSV」与「DATASETS + 计数 + 删除」两行合并为一行：
Open CSV 主按钮在左，计数 chip 与删除按钮在右；省出的纵向空间全部让给文件列表。

v3.3.0（ui-plan-v3.3.0.md §1.2/§1.4，U2 + U4）：卡内网格与四卡统一
（margins 14/10/14/12、spacing 10）；文件列表改自绘 delegate（行高 44，
主名 / 派生 badge / 维度三栏；item.text() 仍是冒烟 #16 冻结的
"文件名   维度" 文案，层级走 item data role）；列表为空时显示虚线圆角
拖放区（file_empty_state），有数据时隐藏。

objectName 契约（b1-plan.md §3.4 / b2-plan.md §2.3，**不得改动**）：panel_controls /
open_csv_button / file_list / file_count_label / cmap_combo / cmap_preview /
cmap_label / delete_dataset_button（v3.2.2）。v3.3.0 新增 objectName：
file_empty_state（空态 overlay，允许新增）；v3.4.1 新增 difference_button
（右下角相减入口，允许新增）。

v3.4.8（用户需求）：
* 相减入口由 "−" 图标按钮改为**文字按钮** "Difference..."（objectName、
  信号、tooltip 不变）；
* 文件列表改为**多选**（ExtendedSelection）：Ctrl/Shift 多选，删除按钮一次
  删掉所有选中行，计数 chip 在有多个选中时显示 "n / total"；
* **折叠行**：原文件 + 连续的数据步（背景扣除 / chirp 校正链，见
  ui_qt/pipeline.py::folded_step_map）在列表里合成一行，行首 "▸/▾"
  按钮展开/折叠中间结果；中间结果默认隐藏，展开后缩进显示（链尾 chirp 在上，
  随后 backsub，原文件最后）。

这里只发信号，不直接改状态：`open_requested` / `file_selected(int, int)` /
`cmap_changed(str)` / `delete_requested(list)` 由 app.py 统一处理
（数据集切换、色图重绘、批量删除）。
"""
from PySide6 import QtCore, QtGui, QtWidgets

from .. import icons
from ..i18n import t
from ..plotting import make_lut
from ..strings import ui_text
from ..theme import (CMAP_CHOICES, DEFAULT_CMAP, FONT_FAMILIES, PALETTES,
                     normalize_theme)
from .filelist_delegate import (FileListDelegate, ROLE_DEPTH, ROLE_DIMS,
                                ROLE_FOLDED, ROLE_GROUP, ROLE_INDEX,
                                ROLE_NAME, ROLE_OP)

PANEL_MIN_SIZE = (420, 260)
OPEN_BUTTON_TEXT = "＋  Open file"    # v3.3.7：按用户要求由 Open CSV 改名（固定英文）
DIFFERENCE_BUTTON_TEXT = "Difference..."   # v3.4.8：相减入口由图标改为文字
EXPAND_TEXT = "▾"                  # v3.4.8：折叠行展开 / 收起（放在折叠按钮上）
COLLAPSE_TEXT = "▸"
EMPTY_STATE_NAME = "file_empty_state"


def ui_tokens(window=None):
    """当前 UI 主题的 token（与 QSS 同源；delegate / 空态自绘使用）。

    UI 元素（卡片底、文字、选中/hover）跟 UI 主题走，不跟 Plot Style：
    Nature 三套 Plot Style 的 spec["text"] 固定深色，dark 主题下会不可读。
    主题模式取窗口的 theme_mode（app.set_theme 先写 theme_mode 再
    apply_colors，所以这里可靠）；单独构造面板的测试场景回退 light。
    """
    mode = normalize_theme(getattr(window, "theme_mode", None))
    palette = PALETTES[mode]
    return {
        "mode": mode,
        "text": palette["TEXT"],
        "muted": palette["MUTED"],
        "muted_2": palette["MUTED_2"],
        "accent": palette["ACCENT"],
        "chip_bg": palette["CHIP_BG"],
        "chip_border": palette["CHIP_BORDER"],
        "chip_active_bg": palette["CHIP_ACTIVE_BG"],
        "hover_bg": palette["HOVER_BG"],
        "divider": palette["DIVIDER"],
        "list_bg": palette["INSET_BG"],
        "mono_family": palette["MONO_FAMILY"],
    }


class CmapPreview(QtWidgets.QFrame):
    """色带预览：把当前色图 LUT 横向铺满（B2 接线）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lut = make_lut(DEFAULT_CMAP)
        self.setFixedHeight(10)

    def set_cmap(self, name):
        self._lut = make_lut(name)
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QtGui.QPainter(self)
        try:
            painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
            width = max(1, self.width())
            height = max(1, self.height())
            lut = self._lut
            gradient = QtGui.QLinearGradient(0.0, 0.0, float(width), 0.0)
            count = int(len(lut))
            if count == 1:
                gradient.setColorAt(0.0, QtGui.QColor(
                    int(lut[0][0]), int(lut[0][1]), int(lut[0][2]), 255))
            else:
                for index in range(count):
                    color = lut[index]
                    gradient.setColorAt(
                        float(index) / float(count - 1),
                        QtGui.QColor(int(color[0]), int(color[1]),
                                     int(color[2]), 255))
            # 圆角渐变条：路径裁剪保证四角与圆角卡片协调（高 10px，半径 5）。
            radius = min(5.0, height / 2.0)
            clip = QtGui.QPainterPath()
            clip.addRoundedRect(QtCore.QRectF(0.0, 0.0, float(width),
                                              float(height)),
                                radius, radius)
            painter.setClipPath(clip)
            painter.fillRect(0, 0, width, height, gradient)
        finally:
            painter.end()


class FileEmptyState(QtWidgets.QWidget):
    """文件列表空态：虚线圆角拖放框 + 两行居中提示（v3.3.0 U4）。

    作为 file_list.viewport() 的子控件叠在空白列表之上（不进入任何 layout）；
    WA_TransparentForMouseEvents 保证不拦截列表点击与窗口拖放。
    """

    def __init__(self, parent=None, lang="EN", colors=None):
        super().__init__(parent)
        self.setObjectName(EMPTY_STATE_NAME)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(QtCore.Qt.WA_NoSystemBackground, True)
        self.setFocusPolicy(QtCore.Qt.NoFocus)
        self._lang = str(lang or "EN")
        self._colors = dict(colors or {})
        self._font_cache = {}
        self.hide()

    # ------------------------------------------------------------------ #
    # 外部同步（apply_colors / set_language）
    # ------------------------------------------------------------------ #
    def set_colors(self, colors):
        self._colors = dict(colors or {})
        self._font_cache.clear()
        self.update()

    def set_language(self, lang):
        self._lang = str(lang or "EN")
        self.update()

    def _font(self, key, point_size, weight=None):
        cached = self._font_cache.get(key)
        if cached is not None:
            return cached
        font = QtGui.QFont()
        font.setFamilies(list(FONT_FAMILIES))
        font.setPointSizeF(float(point_size))
        if weight is not None:
            font.setWeight(weight)
        self._font_cache[key] = font
        return font

    # ------------------------------------------------------------------ #
    # 自绘：虚线拖放框 + 两行提示
    # ------------------------------------------------------------------ #
    def paintEvent(self, event):
        colors = self._colors
        if not colors:
            return
        painter = QtGui.QPainter(self)
        try:
            painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
            painter.setRenderHint(QtGui.QPainter.TextAntialiasing, True)
            frame = QtCore.QRectF(self.rect()).adjusted(8.0, 8.0, -8.0, -8.0)
            if frame.width() <= 4.0 or frame.height() <= 4.0:
                return
            border = QtGui.QPen(QtGui.QColor(colors["chip_border"]))
            border.setStyle(QtCore.Qt.CustomDashLine)
            border.setDashPattern([5.0, 4.0])
            border.setWidthF(1.2)
            painter.setPen(border)
            painter.setBrush(QtCore.Qt.NoBrush)
            painter.drawRoundedRect(frame, 10.0, 10.0)

            title_font = self._font("title", 10.0, weight=QtGui.QFont.DemiBold)
            hint_font = self._font("hint", 9.0)
            title_metrics = QtGui.QFontMetrics(title_font)
            hint_metrics = QtGui.QFontMetrics(hint_font)
            gap = 6.0
            block_height = (float(title_metrics.height()) + gap
                            + float(hint_metrics.height()))
            top = frame.center().y() - block_height / 2.0
            inner_width = max(0.0, frame.width() - 24.0)
            title_rect = QtCore.QRectF(frame.left() + 12.0, top, inner_width,
                                       float(title_metrics.height()))
            hint_rect = QtCore.QRectF(frame.left() + 12.0,
                                      top + title_metrics.height() + gap,
                                      inner_width,
                                      float(hint_metrics.height()))
            painter.setFont(title_font)
            painter.setPen(QtGui.QColor(colors["text"]))
            painter.drawText(title_rect, QtCore.Qt.AlignCenter,
                             ui_text(self._lang, "drop_title"))
            painter.setFont(hint_font)
            painter.setPen(QtGui.QColor(colors["muted_2"]))
            painter.drawText(hint_rect, QtCore.Qt.AlignCenter,
                             ui_text(self._lang, "drop_hint"))
        finally:
            painter.end()


class ControlsPanel(QtWidgets.QFrame):
    """File-list and color-map card (B2 wiring)."""

    OBJECT_NAME = "panel_controls"

    open_requested = QtCore.Signal()
    # 行 -> 数据集下标：多选/折叠后列表行号不再等于 data.files 下标。
    file_selected = QtCore.Signal(int)
    cmap_changed = QtCore.Signal(str)
    delete_requested = QtCore.Signal()
    difference_requested = QtCore.Signal()
    chirp_requested = QtCore.Signal()
    context_menu_requested = QtCore.Signal(object, object, object)
    hover_hint_changed = QtCore.Signal(str)

    def __init__(self, parent=None, lang="EN"):
        super().__init__(parent)
        self._lang = lang
        self._syncing = False
        self._spec = None
        self._last_hover_hint = ""
        # v3.4.8：列表行模型 —— 每个可见行对应一个数据集下标（data.files
        # 的位置）；折叠组只显示链尾那一行，展开后追加缩进的中间结果行。
        self._rows = []          # [{"index", "group", "member", "depth"}]
        # v3.6.0：列表结构签名；只换当前数据集时不再重建（保住 Ctrl/Shift 多选）。
        self._signature = None
        self._groups = {}        # 折叠组 id -> [数据集下标]（按列表顺序）
        self._expanded = set()   # 已展开的折叠组 id
        self._tokens = ui_tokens(self.window())
        self.setObjectName(self.OBJECT_NAME)
        self.setMinimumSize(*PANEL_MIN_SIZE)
        layout = QtWidgets.QVBoxLayout(self)
        # v3.3.0（plan §1.2）：四卡统一卡内网格——四边 14/10/14/12、块间距 8
        # （与 heat/tr/bl 三张图卡同值；Lead 集成时由 10 收口到 8）。
        # layout 行数必须保持 4（顶行 / file_list / cmap_row / cmap_preview，
        # 冒烟 #59 直接断言 count()==4）。
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        # 1. 顶行（v3.2.3）：＋ Open CSV + 数据集计数 + 删除按钮合并为一行。
        #    按用户需求删除 WORKSPACE / Data controls / DATASETS 标题，
        #    两行合并后省出的空间全部让给文件列表。
        top_row = QtWidgets.QWidget(self)
        top_layout = QtWidgets.QHBoxLayout(top_row)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(8)

        self.open_csv_button = QtWidgets.QPushButton(
            ui_text(self._lang, "ctrl_open_file"), top_row)
        self.open_csv_button.setObjectName("open_csv_button")
        # v3.2.0：主按钮强调（QSS QPushButton[primary="true"]）；文本/信号不变。
        self.open_csv_button.setProperty("primary", True)
        self.open_csv_button.setMinimumHeight(32)
        self.open_csv_button.setCursor(QtCore.Qt.PointingHandCursor)
        self.open_csv_button.clicked.connect(
            lambda _checked=False: self.open_requested.emit())
        top_layout.addWidget(self.open_csv_button, 0, QtCore.Qt.AlignVCenter)

        self.chirp_button = QtWidgets.QPushButton(
            ui_text(self._lang, "ctrl_chirp"), top_row)
        self.chirp_button.setObjectName("chirp_button")
        self.chirp_button.setMinimumHeight(32)
        self.chirp_button.setToolTip(ui_text(self._lang, "ctrl_chirp_tip"))
        self.chirp_button.setCursor(QtCore.Qt.PointingHandCursor)
        self.chirp_button.setEnabled(False)
        self.chirp_button.clicked.connect(
            lambda _checked=False: self.chirp_requested.emit())
        top_layout.addWidget(self.chirp_button, 0, QtCore.Qt.AlignVCenter)
        top_layout.addStretch(1)

        self.file_count_label = QtWidgets.QLabel("", top_row)
        self.file_count_label.setObjectName("file_count_label")
        top_layout.addWidget(self.file_count_label, 0, QtCore.Qt.AlignVCenter)
        # v3.4.1（用户需求）：右下角新增"相减"入口——选择两个文件，弹出双热图 +
        # 比例 + 差值预览对话框（A × a − B × b）。
        # v3.4.8（用户需求）：由 "−" 图标改为文字按钮（与顶行其他控件同高）。
        self.difference_button = QtWidgets.QPushButton(
            ui_text(self._lang, "ctrl_difference"), top_row)
        self.difference_button.setObjectName("difference_button")
        self.difference_button.setMinimumHeight(30)
        self.difference_button.setToolTip(
            ui_text(self._lang, "ctrl_difference_tip"))
        self.difference_button.setCursor(QtCore.Qt.PointingHandCursor)
        self.difference_button.clicked.connect(
            lambda _checked=False: self.difference_requested.emit())
        top_layout.addWidget(self.difference_button, 0,
                             QtCore.Qt.AlignVCenter)
        # v3.2.2：删除当前选中的数据集（图标按钮；不可用时置灰）
        self.delete_button = QtWidgets.QPushButton(top_row)
        self.delete_button.setObjectName("delete_dataset_button")
        self.delete_button.setProperty("role", "icon")
        self.delete_button.setFixedSize(26, 26)
        self.delete_button.setIconSize(QtCore.QSize(17, 17))
        self.delete_button.setToolTip(ui_text(self._lang, "ctrl_delete_one"))
        self.delete_button.setCursor(QtCore.Qt.PointingHandCursor)
        self.delete_button.setEnabled(False)
        self.delete_button.clicked.connect(
            lambda _checked=False: self.delete_requested.emit())
        self.delete_button.setIcon(icons.delete_icon(self._tokens["muted"],
                                                     self._tokens["accent"]))
        top_layout.addWidget(self.delete_button, 0, QtCore.Qt.AlignVCenter)
        layout.addWidget(top_row)

        # 2. 数据集列表（v1 Listbox：完整文件名 + 维度）
        #    v3.3.0：delegate 自绘主名 / 派生 badge / 维度；item.text() 不动。
        self.file_list = QtWidgets.QListWidget(self)
        self.file_list.setObjectName("file_list")
        # v3.4.8：多选（Ctrl/Shift 连选）——删除按钮一次删掉全部选中行；
        # 点击/键盘移动仍会发出 file_selected，当前数据集语义不变。
        self.file_list.setSelectionMode(
            QtWidgets.QAbstractItemView.ExtendedSelection)
        # v3.2.0 观感：紧凑行距 + 像素级平滑滚动（结构与信号不变）。
        self.file_list.setSpacing(2)
        self.file_list.setVerticalScrollMode(
            QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.file_list.setUniformItemSizes(False)
        self.file_list.setWordWrap(False)
        # v3.3.0：长名由 delegate 省略 + tooltip，不再横向滚动（U4）。
        self.file_list.setHorizontalScrollBarPolicy(
            QtCore.Qt.ScrollBarAlwaysOff)
        self._delegate = FileListDelegate(self.file_list, self._tokens, self)
        self.file_list.setItemDelegate(self._delegate)
        self.file_list.setMouseTracking(True)
        self.file_list.viewport().setMouseTracking(True)
        self.file_list.installEventFilter(self)
        self.file_list.viewport().installEventFilter(self)
        self.file_list.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.file_list.customContextMenuRequested.connect(
            self._on_file_list_context_menu)
        self.file_list.itemSelectionChanged.connect(self._on_selection_changed)
        layout.addWidget(self.file_list, 1)

        # v3.3.0：空态 overlay 是 viewport 的子控件，不进入 layout（#59 行数=4）。
        self._empty_state = FileEmptyState(self.file_list.viewport(),
                                           self._lang, self._tokens)

        # 3. COLOR MAP 小节标题 + 下拉框 + 色带预览
        cmap_row = QtWidgets.QHBoxLayout()
        cmap_row.setContentsMargins(0, 0, 0, 0)
        cmap_row.setSpacing(8)
        self.cmap_label = QtWidgets.QLabel(
            ui_text(self._lang, "ctrl_cmap_label"), self)
        self.cmap_label.setObjectName("cmap_label")
        self.cmap_combo = QtWidgets.QComboBox(self)
        self.cmap_combo.setObjectName("cmap_combo")
        self.cmap_combo.addItems(CMAP_CHOICES)
        self.cmap_combo.setCurrentText(DEFAULT_CMAP)
        self.cmap_combo.currentTextChanged.connect(self._on_cmap_changed)
        self.cmap_combo.setMinimumHeight(28)
        cmap_row.addWidget(self.cmap_label)
        cmap_row.addWidget(self.cmap_combo, 1)
        layout.addLayout(cmap_row)
        self.cmap_preview = CmapPreview(self)
        self.cmap_preview.setObjectName("cmap_preview")
        layout.addWidget(self.cmap_preview)

        self.set_file_count(0)
        self._sync_empty_state()

    # ------------------------------------------------------------------ #
    # 数据集列表
    # ------------------------------------------------------------------ #
    def set_files(self, files, current_index=None, groups=None):
        """重建数据集列表：每行「文件名   维度」（v1 _update_file_list 文案）。

        v3.3.0：item.text() 逐字保持 "%s   %d×%d"（冒烟 #16 契约）；层级信息
        （名称 / 维度 / 派生算子）放 item data role，交给 FileListDelegate 绘制。

        v3.4.8：groups 是 app 传入的折叠分组（[(头数据集下标, [整组下标])...]）；
        组内中间结果默认隐藏，只显示链尾一行，行首 "▸/▾" 可展开/折叠。
        """
        self._all_files = list(files)
        count = len(self._all_files)
        # 结构签名：文件对象 / 折叠分组不变时只同步当前行，不重建列表
        # （重建会清空选择 —— 这正是 Ctrl/Shift 多选"刚选上就只剩一行"的原因）。
        normalized_groups = []
        for head, members in (groups or ()):
            normalized_groups.append((int(head),
                                      tuple(int(value) for value in members or ())))
        signature = (tuple(id(item) for item in self._all_files),
                     tuple(normalized_groups))
        if (signature == self._signature and self.file_list.count()
                and count):
            self.set_file_count(count)
            self.cmap_combo.setEnabled(bool(files))
            self.chirp_button.setEnabled(bool(files))
            self._sync_empty_state()
            if current_index is not None:
                row = self.row_for_index(int(current_index))
                if row >= 0 and self.file_list.currentRow() != row:
                    self._syncing = True
                    try:
                        self.file_list.setCurrentRow(row)
                    finally:
                        self._syncing = False
            self._update_delete_state()
            return
        self._signature = signature
        self._groups = {}
        for head, members in (groups or ()):
            # 成员顺序即显示顺序，第一个是 app 指定的组头。
            ordered = []
            for value in members or ():
                value = int(value)
                if value not in ordered:
                    ordered.append(value)
            head = int(head)
            if len(ordered) < 2 or not (0 <= head < count):
                continue
            if any(not (0 <= member < count) for member in ordered):
                continue
            if head not in ordered:
                ordered.insert(0, head)
            else:
                ordered = [head] + [m for m in ordered if m != head]
            self._groups[head] = ordered
        # 展开状态按组头数据集对象保持（列表重建不折叠用户已展开的组）。
        expanded_ids = {id(self._all_files[key]) for key in self._expanded
                        if 0 <= key < len(self._all_files)}
        self._expanded = {key for key in self._groups
                          if id(self._all_files[key]) in expanded_ids}
        self._rebuild_rows(current_index)
        self.set_file_count(len(files))
        self.cmap_combo.setEnabled(bool(files))
        self.chirp_button.setEnabled(bool(files))
        self._sync_empty_state()

    def _rebuild_rows(self, current_index=None):
        """按折叠状态重建可见行。

        折叠组只占一行：**链尾（最后的处理结果，如 chirp 校正后的数据）在上**，
        展开后其余中间结果（如 backsub 结果）缩进跟在下面，顺序与处理顺序
        相反（用户要求"优先显示 chirp 随后显示 backsub"）。
        """
        # v3.6.0：重建前记住多选的数据集对象，重建后恢复（Ctrl/Shift 多选不再丢）。
        previous_selection = [self._all_files[index]
                              for index in self.selected_indices()
                              if 0 <= index < len(self._all_files)]
        self._syncing = True
        try:
            self._delegate.reset_hover()
            self.file_list.clear()
            self._rows = []
            group_of = {}
            for head, members in self._groups.items():
                for member in members:
                    group_of[int(member)] = int(head)
            emitted = set()
            for index, dataset in enumerate(self._all_files):
                head = group_of.get(index)
                if head is None:
                    self._add_row(index, dataset, None, False, 0)
                    continue
                if index in emitted:
                    continue
                # 组内顺序由 app 决定（组头在前），这里原样铺开。
                order = list(self._groups[head])
                for position, member in enumerate(order):
                    emitted.add(member)
                    self._add_row(member, self._all_files[member], head,
                                  position == 0, 0 if position == 0 else 1)
            self._place_rows(current_index)
            self._restore_selection(previous_selection)
        finally:
            self._syncing = False
        self._update_delete_state()

    def _restore_selection(self, datasets):
        """把重建前选中的数据集对象重新选中（当前行保持选中，其余追加）。"""
        if not datasets:
            return
        index_of = {id(dataset): position
                    for position, dataset in enumerate(self._all_files)}
        current_row = self.file_list.currentRow()
        for dataset in datasets:
            index = index_of.get(id(dataset))
            if index is None:
                continue
            row = self.row_for_index(index)
            if row < 0 or row == current_row:
                continue
            item = self.file_list.item(row)
            if item is not None:
                item.setSelected(True)

    def _add_row(self, index, dataset, group, head, depth):
        times = getattr(dataset, "times", [])
        wavelengths = getattr(dataset, "wavelengths", [])
        name = str(getattr(dataset, "name", ""))
        text = "%s   %d×%d" % (name, len(times), len(wavelengths))
        item = QtWidgets.QListWidgetItem(text)
        item.setData(ROLE_NAME, name)
        item.setData(ROLE_DIMS, "%d×%d" % (len(times), len(wavelengths)))
        derived = bool(getattr(dataset, "is_derived", False))
        op = getattr(dataset, "op", None) if derived else None
        item.setData(ROLE_OP, str(op) if op else "")
        item.setToolTip(name)         # 长名省略后 tooltip 显示全名
        item.setData(ROLE_INDEX, int(index))
        if group is not None:
            item.setData(ROLE_GROUP, int(group))
            item.setData(ROLE_DEPTH, int(depth))
            item.setData(ROLE_FOLDED, True)
        self.file_list.addItem(item)
        self._rows.append({"index": int(index), "group": group,
                           "head": bool(head), "depth": int(depth)})

    def _place_rows(self, current_index=None):
        """去掉隐藏的折叠成员行，按 current_index 选中，并摆放行首折叠按钮。"""
        for row in range(self.file_list.count() - 1, -1, -1):
            item = self.file_list.item(row)
            head = item.data(ROLE_GROUP)
            if head is not None and int(head) not in self._expanded \
                    and int(item.data(ROLE_DEPTH) or 0) > 0:
                self.file_list.takeItem(row)
                del self._rows[row]
        self._sync_fold_buttons()
        if current_index is None:
            self._update_delete_state()
            self._sync_empty_state()
            return
        row = self.row_for_index(int(current_index))
        if row < 0:
            # 当前数据集被折叠进了某个组（只显示链尾行）：选中组头行，
            # 但当前数据集本身不变（app 侧仍指向它）。
            for head, members in self._groups.items():
                if int(current_index) in members:
                    row = self.row_for_index(int(head))
                    break
        if row >= 0:
            self.file_list.setCurrentRow(row)
            self.file_list.scrollToItem(self.file_list.item(row))
        self._update_delete_state()
        self._sync_empty_state()

    def row_for_index(self, index):
        """数据集下标 -> 可见行号（不在列表里时 -1）。"""
        index = int(index)
        for row, info in enumerate(self._rows):
            if info["index"] == index:
                return row
        return -1

    def index_for_row(self, row):
        """可见行号 -> 数据集下标（非法行返回 None）。"""
        row = int(row)
        if 0 <= row < len(self._rows):
            return int(self._rows[row]["index"])
        return None

    def selected_indices(self):
        """当前选中的数据集下标（升序去重；含折叠组的展开/收起上下文行）。"""
        found = []
        for item in self.file_list.selectedItems():
            index = item.data(ROLE_INDEX)
            if index is None:
                continue
            index = int(index)
            if index not in found:
                found.append(index)
        return sorted(found)

    def visible_selected_indices(self):
        """Return selected dataset indices in top-to-bottom visible row order (deduped)."""
        found = []
        for row in range(self.file_list.count()):
            item = self.file_list.item(row)
            if item is None or not item.isSelected():
                continue
            index = item.data(ROLE_INDEX)
            if index is None:
                continue
            index = int(index)
            if index not in found:
                found.append(index)
        return found

    def is_group_expanded(self, index):
        """Return True if the collapsible group containing ``index`` is expanded."""
        head = self.group_head(index)
        return head is not None and head in self._expanded

    def _on_file_list_context_menu(self, pos):
        global_pos = self.file_list.viewport().mapToGlobal(pos)
        item = self.file_list.itemAt(pos)
        if (self.file_list.count() == 0 or item is None
                or item.data(ROLE_INDEX) is None):
            self.context_menu_requested.emit(global_pos, None, [])
            return
        target_index = int(item.data(ROLE_INDEX))
        if not item.isSelected():
            self.file_list.setCurrentItem(
                item, QtCore.QItemSelectionModel.ClearAndSelect)
        self.context_menu_requested.emit(
            global_pos, target_index, self.visible_selected_indices())

    def current_index(self):
        """当前行对应的数据集下标（无当前行返回 None）。"""
        return self.index_for_row(self.file_list.currentRow())

    def group_members(self, index):
        """数据集下标所在折叠组的全部下标；不在任何组里返回 [index]。"""
        index = int(index)
        for members in self._groups.values():
            if index in members:
                return list(members)
        return [index]

    def group_head(self, index):
        """数据集下标所在折叠组的组头下标（列表里显示的那一行）；无组返回 None。"""
        index = int(index)
        for head, members in self._groups.items():
            if index in members:
                return int(head)
        return None

    def expand_group(self, index):
        """展开 index 所在的折叠组（已经是展开态则不动作）；无组返回 False。"""
        head = self.group_head(index)
        if head is None:
            return False
        if head in self._expanded:
            return True
        return self.toggle_group(head)

    def toggle_group(self, index):
        """展开 / 收起 index 所在的折叠组（"▸/▾" 按钮的点击处理）。"""
        index = int(index)
        key = None
        for head, members in self._groups.items():
            if index in members:
                key = head
                break
        if key is None:
            return False
        if key in self._expanded:
            self._expanded.discard(key)
        else:
            self._expanded.add(key)
        self._rebuild_rows(self.current_index())
        return True

    EXPAND_COLUMN_WIDTH = 26      # 折叠按钮列宽（与行首图标同量级）
    ROW_PAD = 8                   # 行内左内边距（与 delegate 一致）

    def _sync_fold_buttons(self):
        """给折叠组行在列表左侧腾出图标列并摆上 "▸/▾" 按钮。

        按钮是列表 viewport 的子控件（不放进 itemWidget：itemWidget 会顶掉
        delegate 自绘的整行）。按钮自己吞掉鼠标事件，所以点它只会展开/收起，
        不会切换当前数据集。
        """
        buttons = getattr(self, "_fold_buttons", None)
        if buttons is None:
            buttons = self._fold_buttons = {}
            for holder in (self.file_list, self.file_list.viewport()):
                holder.installEventFilter(self)
        wanted = []
        for row in range(self.file_list.count()):
            item = self.file_list.item(row)
            head = item.data(ROLE_GROUP)
            # 只有组头行（展开/收起开关）放按钮，缩进的中间行不放。
            if head is None or int(item.data(ROLE_DEPTH) or 0) != 0:
                continue
            rect = self.file_list.visualItemRect(item)
            if rect.isEmpty():
                continue        # 列表尚未布局（窗口未显示）：等 Show/Resize 再摆
            wanted.append((row, int(head), int(item.data(ROLE_INDEX))))
        live = set()
        for row, head, index in wanted:
            rect = self.file_list.visualItemRect(self.file_list.item(row))
            live.add(row)
            button = buttons.get(row)
            if button is None:
                button = QtWidgets.QToolButton(self.file_list.viewport())
                button.setObjectName("file_fold_button")
                button.setCursor(QtCore.Qt.PointingHandCursor)
                button.setFixedSize(16, 16)
                button.setAutoRaise(True)
                button.clicked.connect(
                    lambda _checked=False, index=index:
                    self.toggle_group(index))
                button.show()
                buttons[row] = button
            expanded = head in self._expanded
            button.setText(EXPAND_TEXT if expanded else COLLAPSE_TEXT)
            button.setStyleSheet(
                "QToolButton { border: none; background: transparent;"
                " color: %s; font-size: 10pt; padding: 0px; }"
                "QToolButton:hover { color: %s; }"
                % (self._tokens.get("muted", "#6B7280"),
                   self._tokens.get("accent", "#2563EB")))
            button.setToolTip(
                ui_text(self._lang, "ctrl_fold_collapse") if expanded
                else ui_text(self._lang, "ctrl_fold_expand"))
            button.move(
                rect.left() + self.ROW_PAD
                + int((self.EXPAND_COLUMN_WIDTH - button.width()) / 2),
                rect.top() + max(0, int((rect.height() - button.height()) / 2)))
            button.raise_()
        for row in list(buttons):
            if row not in live:
                widget = buttons.pop(row)
                widget.setParent(None)
                widget.deleteLater()
        delegate = getattr(self, "_delegate", None)
        if delegate is not None:
            delegate.set_fold_column(self.EXPAND_COLUMN_WIDTH
                                     if wanted else 0)

    def set_current_index(self, index):
        if index is None:
            return
        current = self.current_index()
        if current is not None and int(current) == int(index):
            self._update_delete_state()
            return
        self._syncing = True
        try:
            row = self.row_for_index(int(index))
            if row >= 0:
                self.file_list.setCurrentRow(row)
        finally:
            self._syncing = False
        self._update_delete_state()

    def _on_selection_changed(self):
        if self._syncing:
            return
        index = self.current_index()
        if index is not None:
            self.file_selected.emit(int(index))
        self._update_delete_state()
        self.set_file_count(len(getattr(self, "_all_files", []) or []))

    def _on_cmap_changed(self, name):
        self.cmap_preview.set_cmap(name)
        if not self._syncing:
            self.cmap_changed.emit(str(name))

    def set_cmap(self, name):
        """程序化同步当前色图（不触发 cmap_changed）。"""
        self._syncing = True
        try:
            self.cmap_combo.setCurrentText(name)
            self.cmap_preview.set_cmap(name)
        finally:
            self._syncing = False

    def _update_delete_state(self):
        """删除按钮只在列表非空且有选中行时可用（多选同样可用）。"""
        enabled = (self.file_list.count() > 0
                   and self.file_list.currentRow() >= 0)
        self.delete_button.setEnabled(bool(enabled))
        selected = len(self.file_list.selectedItems())
        if selected > 1:
            self.delete_button.setToolTip(
                ui_text(self._lang, "ctrl_delete_many").format(n=selected))
        else:
            self.delete_button.setToolTip(
                ui_text(self._lang, "ctrl_delete_one"))

    # ------------------------------------------------------------------ #
    # 空态 overlay
    # ------------------------------------------------------------------ #
    def _emit_hover_hint(self, hint):
        hint = str(hint or "")
        if hint != self._last_hover_hint:
            self._last_hover_hint = hint
            self.hover_hint_changed.emit(hint)

    def clear_hover_hint_cache(self):
        """Reset cached hover hint so the next hover re-emits cleanly."""
        self._last_hover_hint = ""

    def _sync_empty_state(self):
        """列表为空时显示虚线拖放区；有数据时隐藏（不占 layout 项）。"""
        viewport = self.file_list.viewport()
        self._empty_state.setGeometry(viewport.rect())
        empty = self.file_list.count() == 0
        self._empty_state.setVisible(empty)
        if empty:
            self._empty_state.raise_()
            self._emit_hover_hint("")

    def eventFilter(self, obj, event):
        etype = event.type()
        vp = self.file_list.viewport()
        # 列表尺寸/可见性变化时让空态 overlay 跟着视口走。
        if obj is vp and etype in (QtCore.QEvent.Resize, QtCore.QEvent.Show):
            self._empty_state.setGeometry(vp.rect())
        # v3.4.8：滚动/缩放后折叠按钮跟着行位置走。
        if self.file_list.count() and obj in (self.file_list, vp) \
                and etype in (QtCore.QEvent.Resize,
                              QtCore.QEvent.Show,
                              QtCore.QEvent.Scroll,
                              QtCore.QEvent.Wheel):
            self._sync_fold_buttons()
        if obj in (self.file_list, vp):
            if etype in (QtCore.QEvent.MouseMove, QtCore.QEvent.HoverMove):
                pos = (
                    event.position().toPoint()
                    if hasattr(event, "position")
                    else event.pos()
                )
                if obj is self.file_list:
                    pos = vp.mapFrom(self.file_list, pos)
                index = self.file_list.indexAt(pos)
                if index.isValid() and self.file_list.count() > 0:
                    self._emit_hover_hint("hint_dataset_list")
                else:
                    self._emit_hover_hint("")
            elif etype in (QtCore.QEvent.Leave, QtCore.QEvent.HoverLeave):
                self._emit_hover_hint("")
        return super().eventFilter(obj, event)

    # ------------------------------------------------------------------ #
    # 主题 / 语言
    # ------------------------------------------------------------------ #
    def apply_colors(self, spec):
        """主题切换：刷新删除按钮图标 + delegate/空态的主题 token 并重绘。"""
        self._spec = spec or {}
        self._tokens = ui_tokens(self.window())
        muted = self._spec.get("muted") or self._tokens["muted"]
        accent = self._spec.get("accent") or self._tokens["accent"]
        self.delete_button.setIcon(icons.delete_icon(muted, accent))
        self._delegate.set_colors(self._tokens)
        self._empty_state.set_colors(self._tokens)
        # 折叠按钮的箭头颜色跟主题 token 走（按钮是 viewport 子控件，不继承 QSS）。
        self._sync_fold_buttons()
        self.file_list.viewport().update()

    def set_file_count(self, count):
        """Update the dataset counter label using the i18n files_* strings.

        v3.4.8：多选时显示选中的数据集个数（"3 / 10"），便于确认删除范围。
        """
        if count:
            text = t(self._lang, "files_count").format(n=count)
        else:
            text = t(self._lang, "files_none")
        selected = len([item for item in self.file_list.selectedItems()
                        if item.data(ROLE_INDEX) is not None])
        if count and selected > 1:
            text = "%d / %d" % (selected, count)
        self.file_count_label.setText(text)

    def set_language(self, lang):
        """Retranslate the dynamic parts of the card (buttons / counter / empty state)."""
        self._lang = lang
        self.open_csv_button.setText(ui_text(lang, "ctrl_open_file"))
        self.chirp_button.setText(ui_text(lang, "ctrl_chirp"))
        self.chirp_button.setToolTip(ui_text(lang, "ctrl_chirp_tip"))
        self.difference_button.setText(ui_text(lang, "ctrl_difference"))
        self.difference_button.setToolTip(ui_text(lang, "ctrl_difference_tip"))
        self.cmap_label.setText(ui_text(lang, "ctrl_cmap_label"))
        self._update_delete_state()
        self._sync_fold_buttons()
        self.set_file_count(len(getattr(self, "_all_files", []) or []))
        self._delegate.set_language(lang)
        self._empty_state.set_language(lang)
