# -*- coding: utf-8 -*-
"""Non-modal floating Quick Reference popup card for shortcuts and mouse gestures."""
import time

from PySide6 import QtCore, QtGui, QtWidgets

from ..strings import ui_text
from ..theme import PALETTES, normalize_theme


_GROUP_SPECS = (
    (
        "quick_help_g1_title",
        (
            ("quick_help_g1_k1", "quick_help_g1_d1"),
            ("quick_help_g1_k2", "quick_help_g1_d2"),
            ("quick_help_g1_k3", "quick_help_g1_d3"),
            ("quick_help_g1_k4", "quick_help_g1_d4"),
        ),
    ),
    (
        "quick_help_g2_title",
        (
            ("quick_help_g2_k1", "quick_help_g2_d1"),
            ("quick_help_g2_k2", "quick_help_g2_d2"),
            ("quick_help_g2_k3", "quick_help_g2_d3"),
            ("quick_help_g2_k4", "quick_help_g2_d4"),
            ("quick_help_g2_k5", "quick_help_g2_d5"),
        ),
    ),
    (
        "quick_help_g3_title",
        (
            ("quick_help_g3_k1", "quick_help_g3_d1"),
            ("quick_help_g3_k2", "quick_help_g3_d2"),
            ("quick_help_g3_k3", "quick_help_g3_d3"),
            ("quick_help_g3_k4", "quick_help_g3_d4"),
            ("quick_help_g3_k5", "quick_help_g3_d5"),
        ),
    ),
    (
        "quick_help_g4_title",
        (
            ("quick_help_g4_k1", "quick_help_g4_d1"),
            ("quick_help_g4_k2", "quick_help_g4_d2"),
            ("quick_help_g4_k3", "quick_help_g4_d3"),
            ("quick_help_g4_k4", "quick_help_g4_d4"),
        ),
    ),
)


class QuickHelpPopup(QtWidgets.QFrame):
    """Floating 2x2 quick-reference card anchored to the top-right ? button."""

    OBJECT_NAME = "quick_help_popup"
    tour_requested = QtCore.Signal()

    def __init__(self, parent=None, *, lang="EN", theme_mode="light"):
        super().__init__(parent, QtCore.Qt.Popup | QtCore.Qt.FramelessWindowHint)
        self.setObjectName(self.OBJECT_NAME)
        self.setAttribute(QtCore.Qt.WA_StyledBackground, True)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self._lang = str(lang or "EN")
        self._theme_mode = normalize_theme(theme_mode)
        self._anchor_widget = None
        self._programmatic_hide = False
        self._dismissed_by_anchor_press_at = None
        self._group_titles = []
        self._entry_labels = []
        self._group_cards = []
        self._columns = 2
        self._build_ui()
        self.set_language(self._lang)
        self.set_theme(self._theme_mode)

    def _build_ui(self):
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 14)
        root.setSpacing(10)

        header = QtWidgets.QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        self.title_label = QtWidgets.QLabel("", self)
        self.title_label.setObjectName("quick_help_title")
        header.addWidget(self.title_label)
        self.tour_button = QtWidgets.QToolButton(self)
        self.tour_button.setObjectName("quick_help_tour_btn")
        self.tour_button.setCursor(QtCore.Qt.PointingHandCursor)
        self.tour_button.clicked.connect(self._request_tour)
        header.addWidget(self.tour_button)
        header.addStretch(1)

        self.close_hint_label = QtWidgets.QLabel("", self)
        self.close_hint_label.setObjectName("quick_help_close_hint")
        header.addWidget(self.close_hint_label)

        self.close_button = QtWidgets.QToolButton(self)
        self.close_button.setObjectName("quick_help_close_btn")
        self.close_button.setText("×")
        self.close_button.setAutoRaise(True)
        self.close_button.setCursor(QtCore.Qt.PointingHandCursor)
        self.close_button.clicked.connect(self.hide_programmatic)
        header.addWidget(self.close_button)
        root.addLayout(header)

        self._divider = QtWidgets.QFrame(self)
        self._divider.setObjectName("quick_help_divider")
        self._divider.setFrameShape(QtWidgets.QFrame.NoFrame)
        self._divider.setFixedHeight(1)
        root.addWidget(self._divider)

        self._scroll = QtWidgets.QScrollArea(self)
        self._scroll.setObjectName("quick_help_scroll")
        self._scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)

        self._body = QtWidgets.QWidget(self._scroll)
        self._body.setObjectName("quick_help_body")
        grid = QtWidgets.QGridLayout(self._body)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)
        self._grid = grid
        for idx, (title_key, rows) in enumerate(_GROUP_SPECS):
            card = QtWidgets.QFrame(self._body)
            card.setObjectName("quick_help_group_%d" % (idx + 1))
            card.setProperty("role", "quick_help_group")
            card.setFrameShape(QtWidgets.QFrame.NoFrame)
            card_layout = QtWidgets.QVBoxLayout(card)
            card_layout.setContentsMargins(12, 10, 12, 10)
            card_layout.setSpacing(7)

            hdr = QtWidgets.QLabel("", card)
            hdr.setProperty("role", "quick_help_group_title")
            card_layout.addWidget(hdr)
            self._group_titles.append((title_key, hdr))

            rows_grid = QtWidgets.QGridLayout()
            rows_grid.setContentsMargins(0, 0, 0, 0)
            rows_grid.setHorizontalSpacing(8)
            rows_grid.setVerticalSpacing(5)
            rows_grid.setColumnStretch(1, 1)
            for r_idx, (key_k, desc_k) in enumerate(rows):
                badge = QtWidgets.QLabel("", card)
                badge.setProperty("role", "quick_help_key")
                badge.setAlignment(QtCore.Qt.AlignCenter)
                badge.setSizePolicy(
                    QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Fixed
                )
                desc = QtWidgets.QLabel("", card)
                desc.setProperty("role", "quick_help_desc")
                desc.setWordWrap(True)
                rows_grid.addWidget(badge, r_idx, 0, QtCore.Qt.AlignVCenter)
                rows_grid.addWidget(desc, r_idx, 1, QtCore.Qt.AlignVCenter)
                self._entry_labels.append((key_k, badge, desc_k, desc))
            card_layout.addLayout(rows_grid)
            card_layout.addStretch(1)

            self._group_cards.append(card)
            grid.addWidget(card, idx // 2, idx % 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        self._scroll.setWidget(self._body)
        root.addWidget(self._scroll, 1)

    def _apply_columns(self, cols):
        cols = 1 if int(cols) <= 1 else 2
        if cols == self._columns:
            return
        self._columns = cols
        while self._grid.count():
            self._grid.takeAt(0)
        for idx, card in enumerate(self._group_cards):
            if cols == 1:
                self._grid.addWidget(card, idx, 0)
            else:
                self._grid.addWidget(card, idx // 2, idx % 2)
        self._grid.setColumnStretch(0, 1)
        self._grid.setColumnStretch(1, 1 if cols == 2 else 0)

    def set_language(self, lang):
        """Retranslate all group headers, badges, and descriptions."""
        self._lang = str(lang or "EN")
        self.title_label.setText(ui_text(self._lang, "quick_help_title"))
        self.tour_button.setText(ui_text(self._lang, "quick_help_tour_btn"))
        self.tour_button.setToolTip(ui_text(self._lang, "quick_help_tour_tip"))
        self.close_hint_label.setText(ui_text(self._lang, "quick_help_close_hint"))
        close_tip = ui_text(self._lang, "quick_help_close_tip")
        self.close_button.setToolTip(close_tip)
        self.close_button.setAccessibleName(close_tip)
        for title_key, lbl in self._group_titles:
            lbl.setText(ui_text(self._lang, title_key))
        for key_k, badge, desc_k, desc in self._entry_labels:
            badge.setText(ui_text(self._lang, key_k))
            desc.setText(ui_text(self._lang, desc_k))
        if self.layout() is not None:
            self.layout().activate()
        self.adjustSize()
        if self.isVisible() and self._anchor_widget is not None:
            self._reposition(self._anchor_widget)

    def set_theme(self, theme_mode):
        """Apply theme colors directly from theme.PALETTES."""
        self._theme_mode = normalize_theme(theme_mode)
        p = PALETTES[self._theme_mode]
        self.setStyleSheet(
            """
            QFrame#quick_help_popup {
                background: %(CARD_BG)s;
                border: 1px solid %(CARD_BORDER)s;
                border-radius: 12px;
            }
            QLabel#quick_help_title {
                color: %(TEXT)s;
                font-size: 11.5pt;
                font-weight: 600;
                background: transparent;
            }
            QLabel#quick_help_close_hint {
                background: %(CHIP_BG)s;
                color: %(MUTED)s;
                border: 1px solid %(CHIP_BORDER)s;
                border-radius: 6px;
                padding: 2px 7px;
                font-family: %(MONO_FAMILY)s;
                font-size: 8.5pt;
            }
            QToolButton#quick_help_tour_btn {
                background: %(CHIP_BG)s;
                color: %(ACCENT)s;
                border: 1px solid %(CHIP_BORDER)s;
                border-radius: 8px;
                padding: 3px 8px;
                font-size: 9pt;
            }
            QToolButton#quick_help_tour_btn:hover {
                background: %(CHIP_ACTIVE_BG)s;
                border-color: %(ACCENT)s;
            }
            QToolButton#quick_help_close_btn {
                background: transparent;
                color: %(MUTED)s;
                border: 1px solid transparent;
                border-radius: 6px;
                padding: 1px 6px;
                font-size: 11pt;
                font-weight: 600;
            }
            QToolButton#quick_help_close_btn:hover {
                background: %(HEADER_HOVER)s;
                color: %(TEXT)s;
                border-color: %(CHIP_BORDER)s;
            }
            QFrame#quick_help_divider {
                background: %(DIVIDER)s;
                border: none;
            }
            QScrollArea#quick_help_scroll, QWidget#quick_help_body {
                background: transparent;
                border: none;
            }
            QFrame[role="quick_help_group"] {
                background: %(INSET_BG)s;
                border: 1px solid %(CARD_BORDER)s;
                border-radius: 10px;
            }
            QLabel[role="quick_help_group_title"] {
                color: %(ACCENT)s;
                font-size: 9.5pt;
                font-weight: 600;
                background: transparent;
            }
            QLabel[role="quick_help_key"] {
                background: %(CHIP_BG)s;
                color: %(TEXT)s;
                border: 1px solid %(CHIP_BORDER)s;
                border-radius: 5px;
                padding: 2px 7px;
                font-family: %(MONO_FAMILY)s;
                font-size: 8.5pt;
                font-weight: 600;
            }
            QLabel[role="quick_help_desc"] {
                color: %(MUTED)s;
                font-size: 9pt;
                background: transparent;
            }
            """
            % p
        )

    def _available_screen_geometry(self, anchor_widget):
        anchor_br = anchor_widget.mapToGlobal(
            QtCore.QPoint(anchor_widget.width(), anchor_widget.height())
        )
        screen = None
        try:
            screen = anchor_widget.screen()
        except Exception:               # noqa: BLE001
            screen = None
        if screen is None:
            screen = (
                QtGui.QGuiApplication.screenAt(anchor_br)
                or QtGui.QGuiApplication.primaryScreen()
            )
        if screen is not None:
            avail = screen.availableGeometry()
            if avail.isValid() and avail.width() > 0 and avail.height() > 0:
                return avail
        return None

    def _reposition(self, anchor_widget):
        avail = self._available_screen_geometry(anchor_widget)
        margin = 8
        if avail is not None:
            max_w = max(240, int(avail.width()) - 2 * margin)
            max_h = max(200, int(avail.height()) - 2 * margin)
        else:
            max_w = 780
            max_h = 680
        target_w = min(780, max_w)
        self._apply_columns(1 if target_w < 580 else 2)
        self.setMinimumWidth(min(240, target_w))
        self.setMaximumWidth(target_w)
        self.setMaximumHeight(max_h)

        # Compute natural body height at the chosen target width so content fits
        # without clipping when there is room, and scrolls cleanly on small screens.
        root_margins = self.layout().contentsMargins() if self.layout() is not None else QtCore.QMargins(16, 12, 16, 14)
        inner_w = max(180, target_w - root_margins.left() - root_margins.right())
        self._body.setFixedWidth(inner_w)
        if self._body.layout() is not None:
            self._body.layout().activate()
        self._body.adjustSize()
        body_h = self._body.sizeHint().height()
        if self._body.hasHeightForWidth():
            body_h = max(body_h, self._body.heightForWidth(inner_w))
        header_h = max(
            self.title_label.sizeHint().height(),
            self.tour_button.sizeHint().height(),
            self.close_button.sizeHint().height(),
            self.close_hint_label.sizeHint().height(),
        )
        chrome_h = (
            root_margins.top()
            + root_margins.bottom()
            + header_h
            + self._divider.height()
            + 2 * (self.layout().spacing() if self.layout() is not None else 10)
            + 4
        )
        desired_h = chrome_h + body_h
        need_vscroll = desired_h > max_h
        if need_vscroll:
            sb_w = self._scroll.verticalScrollBar().sizeHint().width() or 14
            self._body.setFixedWidth(max(160, inner_w - sb_w - 2))
            if self._body.layout() is not None:
                self._body.layout().activate()
            self._body.adjustSize()
        w = max(1, min(target_w, max_w))
        h = max(1, min(desired_h, max_h))
        self.resize(w, h)

        anchor_br = anchor_widget.mapToGlobal(
            QtCore.QPoint(anchor_widget.width(), anchor_widget.height())
        )
        x = anchor_br.x() - w
        y = anchor_br.y() + 6
        if avail is not None:
            min_x = avail.left() + margin
            max_x = avail.left() + avail.width() - w - margin
            min_y = avail.top() + margin
            max_y = avail.top() + avail.height() - h - margin
            x = min_x if max_x < min_x else max(min_x, min(x, max_x))
            y = min_y if max_y < min_y else max(min_y, min(y, max_y))
        else:
            x = max(0, x)
            y = max(0, y)
        self.move(x, y)

    def show_anchored(self, anchor_widget):
        """Show popup below-left of ``anchor_widget`` clamped to screen bounds."""
        self._anchor_widget = anchor_widget
        self._dismissed_by_anchor_press_at = None
        self._reposition(anchor_widget)
        self.show()
        self.raise_()
        self.setFocus(QtCore.Qt.PopupFocusReason)

    def hide_programmatic(self):
        """Hide popup programmatically without setting anchor-click suppression."""
        self._programmatic_hide = True
        self._dismissed_by_anchor_press_at = None
        try:
            self.hide()
        finally:
            self._programmatic_hide = False

    def _request_tour(self):
        self.hide_programmatic()
        self.tour_requested.emit()

    def clear_anchor_dismissal(self):
        """Clear any pending anchor-click dismissal timestamp."""
        self._dismissed_by_anchor_press_at = None

    def consume_anchor_dismissal(self):
        """Return True once if popup was just dismissed by clicking the anchor button."""
        ts = self._dismissed_by_anchor_press_at
        self._dismissed_by_anchor_press_at = None
        if ts is None:
            return False
        return (time.monotonic() - float(ts)) < 0.35

    def _is_point_in_anchor(self, global_pos):
        anchor = self._anchor_widget
        if anchor is None or not anchor.isVisible():
            return False
        local = anchor.mapFromGlobal(global_pos)
        return anchor.rect().contains(local)

    def mousePressEvent(self, event):
        if not self.rect().contains(event.position().toPoint()):
            gpos = event.globalPosition().toPoint()
            if self._is_point_in_anchor(gpos):
                self._dismissed_by_anchor_press_at = time.monotonic()
        super().mousePressEvent(event)

    def hideEvent(self, event):
        if (not self._programmatic_hide
                and self._dismissed_by_anchor_press_at is None
                and (QtWidgets.QApplication.mouseButtons() & QtCore.Qt.LeftButton)):
            if self._is_point_in_anchor(QtGui.QCursor.pos()):
                self._dismissed_by_anchor_press_at = time.monotonic()
        super().hideEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (QtCore.Qt.Key_Escape, QtCore.Qt.Key_F1):
            event.accept()
            self.hide_programmatic()
            return
        super().keyPressEvent(event)
