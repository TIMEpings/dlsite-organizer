"""Resolution-aware work covers and an image-free placeholder."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPaintEvent, QPen, QPixmap
from PySide6.QtWidgets import QLabel

from dlsite_organizer.ui.theme.tokens import LIGHT_COLORS


class WorkCover(QLabel):
    def __init__(self) -> None:
        super().__init__()
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setAccessibleName("作品封面")

    def placeholder(self, width: int, *, loading: bool) -> None:
        self.clear()
        self.setText("正在读取封面…" if loading else "暂无封面")
        self.setFixedSize(width, max(96, round(width * 0.62)))

    def show_image(self, original: QPixmap, width: int) -> None:
        # Scale the original only once, in physical pixels. The layout always
        # receives logical dimensions, even when moving across monitors.
        ratio = self.devicePixelRatioF()
        target = QSize(round(width * ratio), round(320 * ratio))
        image = original.scaled(
            target, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
        )
        image.setDevicePixelRatio(ratio)
        self.setFixedSize(image.deviceIndependentSize().toSize())
        self.setPixmap(image)

    def paintEvent(self, event: QPaintEvent) -> None:
        if not self.text():
            with QPainter(self) as painter:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                clip = QPainterPath()
                clip.addRoundedRect(QRectF(self.rect()), 8, 8)
                painter.setClipPath(clip)
                painter.drawPixmap(0, 0, self.pixmap())
            return

        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(LIGHT_COLORS.surface_secondary))
            painter.drawRoundedRect(self.rect(), 8, 8)
            painter.translate(self.width() / 2, self.height() / 2 - 13)
            pen = QPen(QColor(LIGHT_COLORS.text_muted), 2)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(-17, -13, 34, 26), 4, 4)
            painter.drawEllipse(QPointF(-7, -5), 2.5, 2.5)
            ridge = QPainterPath(QPointF(-17, 8))
            ridge.lineTo(-7, 1)
            ridge.lineTo(-2, 5)
            ridge.lineTo(7, -3)
            ridge.lineTo(17, 6)
            painter.drawPath(ridge)
            painter.setPen(QColor(LIGHT_COLORS.text_secondary))
            painter.drawText(
                QRectF(-self.width() / 2, 18, self.width(), 26),
                Qt.AlignmentFlag.AlignCenter,
                self.text(),
            )
