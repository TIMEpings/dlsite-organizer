"""Small vector illustrations for the three empty workspaces."""

from __future__ import annotations

from typing import Literal

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPaintEvent, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from dlsite_organizer.ui.theme.tokens import LIGHT_COLORS, Artwork

Scene = Literal["folder", "lookup", "history"]


class Illustration(QWidget):
    """Render at the display's native resolution, shrinking in short windows."""

    def __init__(self, scene: Scene, *, width: int = 190) -> None:
        super().__init__()
        self._scene = scene
        self._size = QSize(width, round(width * 0.7))
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        self.setMaximumSize(self._size)

    def sizeHint(self) -> QSize:
        return self._size

    def fit_page(self, height: int) -> None:
        # Wrapped captions make QScrollArea use the layout's heightForWidth.
        # Reserve room for actions (including Undo) before sizing the artwork.
        self.setMaximumHeight(min(self._size.height(), max(64, height - 296)))

    def paintEvent(self, event: QPaintEvent) -> None:
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.translate(self.width() / 2, self.height() / 2)
            scale = min(self.width() / 200, self.height() / 140)
            painter.scale(scale, scale)
            painter.translate(-100, -70)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(LIGHT_COLORS.preview))
            painter.drawEllipse(QRectF(32, 4, 134, 130))
            painter.setBrush(QColor(Artwork.PALE_BLUE))
            painter.drawEllipse(QRectF(38, 113, 128, 12))
            _spark(painter, 35, 35, 8, Artwork.GOLD)
            _spark(painter, 169, 68, 6, Artwork.TEAL)
            _spark(painter, 153, 20, 5, Artwork.BLUE)
            painter.setBrush(QColor(Artwork.TEAL))
            painter.drawEllipse(QPointF(22, 75), 2.8, 2.8)
            painter.setBrush(QColor(Artwork.GOLD))
            painter.drawEllipse(QPointF(175, 40), 3.2, 3.2)
            if self._scene == "folder":
                _folder(painter)
            else:
                _record(painter, clock=self._scene == "history")


def _spark(painter: QPainter, x: int, y: int, size: int, color: str) -> None:
    shape = QPainterPath(QPointF(x, y - size))
    shape.quadTo(x + 1, y - 1, x + size, y)
    shape.quadTo(x + 1, y + 1, x, y + size)
    shape.quadTo(x - 1, y + 1, x - size, y)
    shape.quadTo(x - 1, y - 1, x, y - size)
    painter.fillPath(shape, QColor(color))


def _sheet(painter: QPainter, angle: float, color: str) -> None:
    painter.save()
    painter.translate(98, 68)
    painter.rotate(angle)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    painter.drawRoundedRect(QRectF(-36, -44, 72, 90), 9, 9)
    painter.setBrush(QColor(Artwork.LIGHT_BLUE))
    for y, width in ((-28, 26), (-16, 49), (-5, 42), (6, 46), (17, 27)):
        painter.drawRoundedRect(QRectF(-24, y, width, 5), 2.5, 2.5)
    painter.restore()


def _folder(painter: QPainter) -> None:
    back = QPainterPath(QPointF(44, 44))
    back.quadTo(44, 35, 53, 35)
    back.lineTo(77, 35)
    back.lineTo(89, 46)
    back.lineTo(145, 46)
    back.quadTo(154, 46, 154, 55)
    back.lineTo(150, 107)
    back.quadTo(150, 118, 139, 118)
    back.lineTo(60, 118)
    back.quadTo(49, 118, 49, 107)
    painter.fillPath(back, QColor(LIGHT_COLORS.accent_pressed))
    _sheet(painter, -11, Artwork.TEAL)
    _sheet(painter, 9, LIGHT_COLORS.surface)
    front = QPainterPath(QPointF(49, 59))
    front.lineTo(89, 59)
    front.cubicTo(96, 59, 98, 66, 105, 66)
    front.lineTo(148, 66)
    front.quadTo(158, 66, 156, 76)
    front.lineTo(150, 109)
    front.quadTo(148, 119, 138, 119)
    front.lineTo(58, 119)
    front.quadTo(48, 119, 47, 109)
    front.lineTo(40, 70)
    front.quadTo(38, 59, 49, 59)
    gradient = QLinearGradient(60, 56, 98, 124)
    gradient.setColorAt(0, QColor(Artwork.BLUE))
    gradient.setColorAt(1, QColor(LIGHT_COLORS.accent))
    painter.fillPath(front, gradient)
    painter.setBrush(QColor(LIGHT_COLORS.selection))
    painter.drawRoundedRect(QRectF(57, 76, 30, 6), 3, 3)
    painter.setBrush(QColor(Artwork.LIGHT_GOLD))
    painter.setPen(QPen(QColor("white"), 3))
    painter.drawEllipse(QPointF(141, 101), 21, 21)
    painter.setPen(QPen(QColor(LIGHT_COLORS.stale), 3.2, Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    painter.drawLine(141, 92, 141, 109)
    painter.drawLine(134, 102, 141, 109)
    painter.drawLine(141, 109, 148, 102)


def _record(painter: QPainter, *, clock: bool) -> None:
    _sheet(painter, -12, Artwork.TEAL)
    painter.setPen(QPen(QColor(Artwork.PALE_BLUE), 2))
    painter.setBrush(QColor(Artwork.PALE_BLUE))
    painter.drawRoundedRect(QRectF(61, 23, 74, 92), 10, 10)
    _sheet(painter, 0, LIGHT_COLORS.surface)
    painter.setPen(QPen(QColor("white"), 4))
    painter.setBrush(QColor(LIGHT_COLORS.accent))
    painter.drawEllipse(QPointF(130, 88), 28, 28)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(LIGHT_COLORS.selection))
    painter.drawEllipse(QPointF(130, 88), 20, 20)
    if clock:
        painter.setPen(QPen(QColor(LIGHT_COLORS.accent), 4, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap))
        painter.drawLine(130, 76, 130, 88)
        painter.drawLine(130, 88, 139, 93)
    else:
        painter.setPen(QPen(QColor(LIGHT_COLORS.accent), 10, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap))
        painter.drawLine(148, 106, 162, 120)
        _spark(painter, 130, 88, 13, Artwork.GOLD)
