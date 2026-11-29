"""Window-local spotlight tour for the Qt viewer."""
from PySide6 import QtCore, QtGui, QtWidgets

from ..strings import ui_text
from ..theme import PALETTES, normalize_theme
from .onboarding_layout import TOUR_STEPS, compute_step_layout


class OnboardingOverlay(QtWidgets.QWidget):
    dismissed = QtCore.Signal()
    sample_requested = QtCore.Signal()
    shortcuts_requested = QtCore.Signal()
    language_requested = QtCore.Signal()

    def __init__(self, parent, *, lang, theme_mode):
        super().__init__(parent)
        self.setObjectName("onboarding_overlay")
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.step_index = 0
        self._lang = lang
        self._sample_available = False
        self._anchors = []
        self._spotlight = QtCore.QRect()
        self._leader = ()
        self._layout_timer = QtCore.QTimer(self, singleShot=True, interval=0)
        self._layout_timer.timeout.connect(self.reposition)
        for step in TOUR_STEPS:
            anchor = getattr(parent, step.anchor)
            anchor = anchor() if callable(anchor) else anchor
            self._anchors.append(anchor)
            anchor.installEventFilter(self)
        self._build_card()
        self.set_theme(theme_mode)
        self.set_step(0)

    def _button(self, name, callback, text=""):
        button = QtWidgets.QPushButton(text, self._card)
        button.setObjectName("onboarding_" + name)
        button.setCursor(QtCore.Qt.PointingHandCursor)
        button.setFocusPolicy(QtCore.Qt.NoFocus)
        button.clicked.connect(callback)
        return button

    def _build_card(self):
        self._card = QtWidgets.QFrame(self)
        self._card.setObjectName("onboarding_card")
        self._card_layout = root = QtWidgets.QVBoxLayout(self._card)
        root.setContentsMargins(16, 12, 16, 14)
        root.setSpacing(8)

        header = QtWidgets.QHBoxLayout()
        header.setSpacing(7)
        self._badge = QtWidgets.QLabel(self._card, objectName="onboarding_badge")
        header.addWidget(self._badge)
        header.addStretch()
        self._dots = []
        for index in range(len(TOUR_STEPS)):
            dot = self._button(f"dot_{index + 1}", lambda checked=False, i=index: self.set_step(i))
            dot.setProperty("tourDot", True)
            dot.setCheckable(True)
            dot.setFixedSize(12, 12)
            header.addWidget(dot)
            self._dots.append(dot)
        header.addStretch()
        self._language = self._button("language_btn", self.language_requested.emit)
        header.addWidget(self._language)
        self._close = self._button("close_btn", self.dismissed.emit, "×")
        header.addWidget(self._close)
        root.addLayout(header)

        self._title = QtWidgets.QLabel(self._card, objectName="onboarding_title", wordWrap=True)
        self._body = QtWidgets.QLabel(self._card, objectName="onboarding_body", wordWrap=True)
        root.addWidget(self._title)
        root.addWidget(self._body)

        self._chip_rows = []
        self._chips = []
        self._chip_layout_key = None
        for _ in range(6):
            row = QtWidgets.QWidget(self._card)
            layout = QtWidgets.QHBoxLayout(row)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(5)
            layout.addStretch()
            root.addWidget(row)
            self._chip_rows.append(row)
            chip = QtWidgets.QLabel(self._card)
            chip.setProperty("tourChip", True)
            self._chips.append(chip)

        self._sample = self._button("sample_btn", self.sample_requested.emit)
        self._shortcuts = self._button("shortcuts_btn", self.shortcuts_requested.emit)
        root.addWidget(self._sample, alignment=QtCore.Qt.AlignLeft)
        root.addWidget(self._shortcuts, alignment=QtCore.Qt.AlignLeft)

        actions = QtWidgets.QHBoxLayout()
        self._skip = self._button("skip_btn", self.dismissed.emit)
        self._prev = self._button("prev_btn", lambda: self.set_step(self.step_index - 1))
        self._next = self._button("next_btn", self._advance)
        actions.addWidget(self._skip)
        actions.addStretch()
        actions.addWidget(self._prev)
        actions.addWidget(self._next)
        root.addLayout(actions)

    def _text(self, key):
        return ui_text(self._lang, key)

    def _step_badge(self, index):
        return self._text("onboarding_badge").format(step=index + 1, total=len(TOUR_STEPS))

    def _advance(self):
        if self.step_index == len(TOUR_STEPS) - 1:
            self.dismissed.emit()
        else:
            self.set_step(self.step_index + 1)

    def set_step(self, index):
        self.step_index = max(0, min(index, len(TOUR_STEPS) - 1))
        step = TOUR_STEPS[self.step_index]
        last = self.step_index == len(TOUR_STEPS) - 1
        self._badge.setText(self._step_badge(self.step_index))
        self._title.setText(self._text(step.text_key("title")))
        self._body.setText(self._text(step.text_key("body")))
        self._chip_texts = tuple(self._text(step.text_key("chips")).splitlines())
        for index, dot in enumerate(self._dots):
            dot.setChecked(index == self.step_index)
            tip = self._step_badge(index) + " · " + self._text(TOUR_STEPS[index].text_key("title"))
            dot.setToolTip(tip)
            dot.setAccessibleName(tip)
        for button in (self._sample, self._shortcuts, self._skip, self._prev):
            button.setText(self._text(button.objectName()))
        self._language.setText(self._text("onboarding_language_btn"))
        language_tip = self._text("onboarding_language_tip")
        self._language.setToolTip(language_tip)
        self._language.setAccessibleName(language_tip)
        self._next.setText(self._text("onboarding_finish_btn" if last else "onboarding_next_btn"))
        tip = self._text("onboarding_close_btn")
        self._close.setToolTip(tip)
        self._close.setAccessibleName(tip)
        self._prev.setEnabled(self.step_index > 0)
        self._sample.setVisible(self._sample_available and self.step_index == 0)
        self._shortcuts.setVisible(last)
        self.reposition()

    def set_language(self, lang):
        self._lang = lang
        self.set_step(self.step_index)

    def set_sample_available(self, available):
        self._sample_available = available
        self._sample.setVisible(available and self.step_index == 0)

    def set_theme(self, theme_mode):
        mode = normalize_theme(theme_mode)
        palette = PALETTES[mode]
        self._shade = QtGui.QColor(palette["MENUBAR_BG"])
        self._shade.setAlpha(160 if mode == "light" else 184)
        self._accent = QtGui.QColor(palette["ACCENT"])
        self._card.setStyleSheet("""
            QFrame#onboarding_card {
                background: %(CARD_BG)s; border: 1px solid %(CARD_BORDER)s; border-radius: 12px;
            }
            QLabel { color: %(TEXT)s; background: transparent; }
            QLabel#onboarding_title { font-size: 13pt; font-weight: 600; }
            QLabel#onboarding_body { color: %(MUTED)s; }
            QLabel#onboarding_badge, QLabel[tourChip="true"] {
                background: %(CHIP_BG)s; border: 1px solid %(CHIP_BORDER)s;
                border-radius: 8px; padding: 2px 7px; font-size: 9pt;
            }
            QLabel#onboarding_badge { color: %(ACCENT)s; font-weight: 600; }
            QPushButton {
                background: %(CHIP_BG)s; color: %(TEXT)s; border: 1px solid %(CHIP_BORDER)s;
                border-radius: 6px; padding: 4px 10px;
            }
            QPushButton:hover { background: %(HEADER_HOVER)s; border-color: %(ACCENT)s; }
            QPushButton:disabled { color: %(MUTED)s; }
            QPushButton#onboarding_skip_btn, QPushButton#onboarding_close_btn {
                background: transparent; border-color: transparent;
            }
            QPushButton#onboarding_next_btn {
                background: %(ACCENT)s; color: %(ACCENT_FG)s; font-weight: 600;
            }
            QPushButton#onboarding_next_btn:hover { background: %(ACCENT_HOVER)s; }
            QPushButton[tourDot="true"] { padding: 0; min-height: 0; border-radius: 6px; }
            QPushButton[tourDot="true"]:checked { background: %(ACCENT)s; }
        """ % palette)
        self._chip_layout_key = None
        self._layout_timer.start()

    def _wrap_chips(self, width):
        key = (width, self._chip_texts)
        if key == self._chip_layout_key:
            return
        self._chip_layout_key = key
        for row in self._chip_rows:
            layout = row.layout()
            while layout.count() > 1:
                layout.takeAt(0)
            row.hide()
        row_index = used = 0
        for index, chip in enumerate(self._chips):
            if index >= len(self._chip_texts):
                chip.hide()
                continue
            chip.setText(self._chip_texts[index])
            chip.setWordWrap(False)
            natural_width = chip.sizeHint().width()
            chip_width = min(natural_width, width)
            chip.setWordWrap(chip_width < natural_width)
            chip.setFixedWidth(chip_width)
            spacing = self._chip_rows[row_index].layout().spacing() if used else 0
            if used + spacing + chip_width > width and used:
                row_index += 1
                used = spacing = 0
            row = self._chip_rows[row_index]
            row.layout().insertWidget(row.layout().count() - 1, chip)
            row.show()
            chip.show()
            used += spacing + chip_width

    def reposition(self):
        parent = self.parentWidget()
        anchor = self._anchors[self.step_index]
        pos = anchor.mapTo(parent, QtCore.QPoint())
        self._spotlight = QtCore.QRect(pos, anchor.size()).intersected(parent.rect())
        width = min(408, max(1, parent.width() - 24))
        margins = self._card_layout.contentsMargins()
        self._wrap_chips(max(1, width - margins.left() - margins.right()))
        self._card.setFixedWidth(width)
        height = self._card_layout.totalHeightForWidth(width)
        if height < 0:
            height = self._card_layout.sizeHint().height()
        layout = compute_step_layout(
            parent.rect().getRect(), self._spotlight.getRect(), (width, height),
            TOUR_STEPS[self.step_index].preferred_side,
        )
        self._card.setGeometry(*layout.card_rect)
        self._leader = layout.leader_points
        self.update()

    def eventFilter(self, watched, event):
        if self.isVisible() and event.type() in (
                QtCore.QEvent.Move, QtCore.QEvent.Resize, QtCore.QEvent.LayoutRequest):
            self._layout_timer.start()
        return super().eventFilter(watched, event)

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        shade = QtGui.QPainterPath()
        shade.addRect(QtCore.QRectF(self.rect()))
        hole = QtGui.QPainterPath()
        hole.addRoundedRect(QtCore.QRectF(self._spotlight), 10, 10)
        painter.fillPath(shade.subtracted(hole), self._shade)
        for alpha, width in ((40, 8), (90, 4), (225, 1.5)):
            color = QtGui.QColor(self._accent)
            color.setAlpha(alpha)
            painter.strokePath(hole, QtGui.QPen(color, width))
        if self._leader:
            painter.setPen(QtGui.QPen(self._accent, 1.5))
            painter.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in self._leader]))

    def handle_key_press(self, event):
        key = event.key()
        event.accept()
        if key == QtCore.Qt.Key_Escape:
            self.dismissed.emit()
        elif key == QtCore.Qt.Key_F1:
            self.shortcuts_requested.emit()
        elif key in (QtCore.Qt.Key_Left, QtCore.Qt.Key_Up):
            self.set_step(self.step_index - 1)
        elif key in (QtCore.Qt.Key_Right, QtCore.Qt.Key_Down, QtCore.Qt.Key_Return,
                     QtCore.Qt.Key_Enter, QtCore.Qt.Key_Space):
            self._advance()

    def event(self, event):
        if event.type() == QtCore.QEvent.ShortcutOverride or (
                event.type() == QtCore.QEvent.KeyPress
                and event.key() in (QtCore.Qt.Key_Tab, QtCore.Qt.Key_Backtab)):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        self.handle_key_press(event)

    def keyReleaseEvent(self, event):
        event.accept()

    def mousePressEvent(self, event):
        event.accept()

    mouseReleaseEvent = mouseDoubleClickEvent = mouseMoveEvent = wheelEvent = mousePressEvent
    dragEnterEvent = dragMoveEvent = dropEvent = mousePressEvent
