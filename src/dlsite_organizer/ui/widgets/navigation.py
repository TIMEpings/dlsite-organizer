"""Navigation list painting that keeps focus distinct from active selection."""

from __future__ import annotations

from PySide6.QtCore import QItemSelectionModel, QRect, QSize, Qt
from PySide6.QtGui import QColor, QFocusEvent, QFont, QFontMetrics, QIcon, QPainter, QPen
from PySide6.QtWidgets import QListWidget, QStyle, QStyledItemDelegate, QStyleOptionViewItem

from dlsite_organizer.ui.theme.tokens import LIGHT_COLORS, Geometry, Shape


class NavigationList(QListWidget):
    """Tab moves the focus ring. Only selecting or activating an item opens a page."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("navigationList")
        self.setSpacing(2)
        self.setIconSize(QSize(18, 18))
        self.setItemDelegate(NavigationItemDelegate(self))

    def focusInEvent(self, event: QFocusEvent) -> None:
        if self.currentRow() < 0 and event.reason() == Qt.FocusReason.BacktabFocusReason:
            self.setCurrentRow(self.count() - 1, QItemSelectionModel.SelectionFlag.NoUpdate)
        super().focusInEvent(event)

    def selectionCommand(self, index, event=None):
        command = super().selectionCommand(index, event)
        flags = QItemSelectionModel.SelectionFlag
        if command & (flags.Toggle | flags.Deselect):
            return flags.ClearAndSelect
        return command


class NavigationItemDelegate(QStyledItemDelegate):
    """Use a palette-colored focus ring instead of the platform's inner frame."""

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:
        if option.widget and option.widget.property("iconsOnly"):
            return QSize(Geometry.NAVIGATION_ITEM_HEIGHT, Geometry.NAVIGATION_ITEM_HEIGHT)
        return super().sizeHint(option, index)

    def initStyleOption(self, option: QStyleOptionViewItem, index) -> None:
        super().initStyleOption(option, index)
        if option.widget and option.widget.property("iconsOnly"):
            # Keep the item's original text for screen readers and type-ahead.
            option.text = ""
            option.icon = QIcon()
            option.features &= ~(
                QStyleOptionViewItem.ViewItemFeature.HasDisplay
                | QStyleOptionViewItem.ViewItemFeature.HasDecoration
            )
        if option.state & QStyle.StateFlag.State_Selected:
            font = QFont(option.font)
            font.setWeight(QFont.Weight.DemiBold)
            option.font = font
            option.fontMetrics = QFontMetrics(font)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        content = QStyleOptionViewItem(option)
        content.state &= ~QStyle.StateFlag.State_HasFocus
        super().paint(painter, content, index)
        if option.widget and option.widget.property("iconsOnly"):
            icon = index.data(Qt.ItemDataRole.DecorationRole)
            selected = option.state & QStyle.StateFlag.State_Selected
            mode = QIcon.Mode.Selected if selected else QIcon.Mode.Normal
            target = QRect(0, 0, 18, 18)
            target.moveCenter(option.rect.center())
            icon.paint(painter, target, Qt.AlignmentFlag.AlignCenter, mode)
        if not option.state & QStyle.StateFlag.State_HasFocus:
            return

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(LIGHT_COLORS.focus), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        focus_rect = option.rect.adjusted(1, 1, -2, -2)
        painter.drawRoundedRect(
            focus_rect,
            Shape.CONTROL_RADIUS,
            Shape.CONTROL_RADIUS,
        )
        painter.restore()
