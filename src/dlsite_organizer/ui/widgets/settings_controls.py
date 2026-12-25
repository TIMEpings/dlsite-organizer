"""Settings controls that preserve native keyboard, radio and popup behavior."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPaintEvent, QPen, QWheelEvent
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QComboBox,
    QRadioButton,
    QSizePolicy,
    QSpinBox,
    QStyle,
    QStyleOptionSpinBox,
)

from dlsite_organizer.app.settings import StartupMode
from dlsite_organizer.ui.theme.tokens import LIGHT_COLORS, Artwork


class SettingsComboBox(QComboBox):
    """Keep Qt's popup and input behavior while painting its field indicator."""

    def wheelEvent(self, event: QWheelEvent) -> None:
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        area = self.rect().adjusted(self.width() - 28, 1, -1, -1)
        if self.underMouse() and self.isEnabled():
            painter = QPainter(self)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(LIGHT_COLORS.surface_secondary))
            painter.drawRoundedRect(area, 5, 5)
            painter.end()
        color = (
            LIGHT_COLORS.text_muted
            if not self.isEnabled()
            else LIGHT_COLORS.accent
            if self.hasFocus()
            else LIGHT_COLORS.text_secondary
        )
        painter = QPainter(self)
        _paint_chevron(painter, area.center().x(), area.center().y(), color)
        painter.end()


class SettingsSpinBox(QSpinBox):
    """Retain native spinbox stepping with lightweight, bound-aware indicators."""

    def wheelEvent(self, event: QWheelEvent) -> None:
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        option = QStyleOptionSpinBox()
        self.initStyleOption(option)
        step_enabled = self.stepEnabled()
        for control, up, enabled_flag in (
            (QStyle.SubControl.SC_SpinBoxUp, True, QAbstractSpinBox.StepEnabledFlag.StepUpEnabled),
            (
                QStyle.SubControl.SC_SpinBoxDown,
                False,
                QAbstractSpinBox.StepEnabledFlag.StepDownEnabled,
            ),
        ):
            area = self.style().subControlRect(
                QStyle.ComplexControl.CC_SpinBox, option, control, self
            )
            color = (
                LIGHT_COLORS.text_muted
                if not self.isEnabled() or not step_enabled & enabled_flag
                else LIGHT_COLORS.accent
                if self.hasFocus()
                else LIGHT_COLORS.text_secondary
            )
            _paint_chevron(painter, area.center().x(), area.center().y(), color, up=up)
        painter.end()


def _paint_chevron(painter: QPainter, x: int, y: int, color: str, *, up: bool = False) -> None:
    direction = -1 if up else 1
    path = QPainterPath()
    path.moveTo(x - 3.5, y - direction * 1.5)
    path.lineTo(x, y + direction * 2)
    path.lineTo(x + 3.5, y - direction * 1.5)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(
        QPen(
            QColor(color),
            1.5,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
    )
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(path)
    painter.restore()


class StartupModeOption(QRadioButton):
    """Choose a startup mode directly by its miniature window."""

    def __init__(self, mode: StartupMode) -> None:
        compact = mode is StartupMode.LIGHTWEIGHT
        super().__init__("轻量模式" if compact else "完整模式")
        self.mode = mode
        self.setAccessibleDescription(
            "拖入作品文件夹，立即重命名" if compact else "预览并勾选要重命名的文件夹"
        )
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def sizeHint(self) -> QSize:
        return QSize(260, 180)

    def minimumSizeHint(self) -> QSize:
        return QSize(206, 180)

    def hitButton(self, pos: QPoint) -> bool:
        return self.rect().contains(pos)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        checked = self.isChecked()
        hovered = self.underMouse() or self.isDown()
        accent = LIGHT_COLORS.accent
        border = (
            accent
            if checked or self.hasFocus()
            else (LIGHT_COLORS.focus if hovered else LIGHT_COLORS.border)
        )
        background = (
            LIGHT_COLORS.selection
            if checked
            else (LIGHT_COLORS.sidebar_hover if hovered else LIGHT_COLORS.surface)
        )
        painter.setBrush(QColor(background))
        painter.setPen(QPen(QColor(border), 2 if self.hasFocus() else 1.25))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 10, 10)

        painter.save()
        painter.translate(self.width() / 2 - 76, 13)
        _window_preview(painter, self.mode)
        painter.restore()

        circle = QPointF(self.width() - 22, 22)
        painter.setPen(QPen(QColor(accent if checked else LIGHT_COLORS.border_strong), 1.5))
        painter.setBrush(QColor(LIGHT_COLORS.surface))
        painter.drawEllipse(circle, 8, 8)
        if checked:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(accent))
            painter.drawEllipse(circle, 4.5, 4.5)

        font = QFont(self.font())
        font.setPointSizeF(11.5)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(accent if checked else LIGHT_COLORS.text_primary))
        painter.drawText(0, 109, self.width(), 27, Qt.AlignmentFlag.AlignCenter, self.text())
        font.setWeight(QFont.Weight.Normal)
        font.setPointSizeF(9.5)
        painter.setFont(font)
        painter.setPen(QColor(LIGHT_COLORS.text_secondary))
        painter.drawText(
            0, 136, self.width(), 24, Qt.AlignmentFlag.AlignCenter, self.accessibleDescription()
        )
        painter.end()


def _window_preview(painter: QPainter, mode: StartupMode) -> None:
    """Draw at logical scale so the mode picker remains crisp at high DPI."""

    def block(x: float, y: float, w: float, h: float, fill: str, radius: float = 2) -> None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(fill))
        painter.drawRoundedRect(QRectF(x, y, w, h), radius, radius)

    compact = mode is StartupMode.LIGHTWEIGHT
    x, width = (24, 104) if compact else (5, 142)
    ink, pale, light = LIGHT_COLORS.accent, Artwork.PALE_BLUE, LIGHT_COLORS.background
    block(x + 2, 10, width, 83, LIGHT_COLORS.border, 7)
    block(x, 6, width, 83, Artwork.LIGHT_BLUE, 7)
    block(x + 1, 7, width - 2, 81, LIGHT_COLORS.surface, 6)
    block(x + 7, 12, 5, 5, Artwork.GOLD, 2.5)
    block(x + 15, 13, 24, 3, pale)
    block(x + width - 20, 13, 12, 3, pale)
    if compact:
        block(32, 23, 88, 48, LIGHT_COLORS.navigation_background, 4)
        painter.setPen(QPen(QColor(Artwork.LIGHT_BLUE), 1, Qt.PenStyle.DashLine))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(QRectF(32, 23, 88, 48), 4, 4)
        block(62, 34, 13, 7, Artwork.GOLD)
        block(62, 37, 28, 17, Artwork.GOLD, 3)
        block(62, 40, 28, 15, Artwork.LIGHT_GOLD, 3)
        block(57, 60, 38, 3, Artwork.LIGHT_BLUE)
        block(34, 77, 20, 4, pale)
        block(99, 77, 19, 4, pale)
    else:
        block(11, 23, 28, 59, light, 3)
        block(14, 28, 22, 7, Artwork.TEAL)
        block(17, 40, 16, 3, pale)
        block(17, 48, 13, 3, pale)
        block(17, 75, 16, 3, pale)
        block(45, 23, 97, 9, light)
        for i, length in enumerate((24, 35, 29)):
            y = 38 + 11 * i
            block(46, y, 5, 5, ink if i != 1 else pale)
            block(58, y + 1, length - 4, 3, Artwork.LIGHT_BLUE)
            block(97, y + 1, length + 5, 3, pale)
        block(110, 73, 31, 9, ink, 3)
