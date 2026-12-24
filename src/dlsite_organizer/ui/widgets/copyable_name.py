"""Copy a folder name immediately from the button, or select part of the text."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPen,
    QResizeEvent,
    QTextOption,
)
from PySide6.QtWidgets import QApplication, QToolButton, QWidget

from dlsite_organizer.ui.theme.tokens import LIGHT_COLORS
from dlsite_organizer.ui.widgets.wrapped_text import WrappedText


class _CopyButton(QToolButton):
    """The icon has its own hit target outside the selectable text."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("lookupCopyButton")
        self.setFixedSize(34, 34)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.set_acknowledged(False)

    def set_acknowledged(self, acknowledged: bool) -> None:
        self._acknowledged = acknowledged
        label = "已复制" if acknowledged else "复制完整名称"
        self.setAccessibleName(label)
        self.setToolTip(label)
        self.update()

    def paintEvent(self, event) -> None:
        del event
        active = self.underMouse() or self.isDown()
        color = LIGHT_COLORS.accent if active else LIGHT_COLORS.text_muted
        painter = QPainter(self)
        painter.translate(6, 6)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(LIGHT_COLORS.success if self._acknowledged else color))
        pen.setWidthF(2.0 if self._acknowledged else 1.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if self._acknowledged:
            painter.drawLine(5, 11, 9, 15)
            painter.drawLine(9, 15, 17, 7)
        else:
            painter.drawRoundedRect(QRectF(4.5, 3.5, 9, 12), 1.2, 1.2)
            painter.drawRoundedRect(QRectF(8.5, 7.5, 9, 12), 1.2, 1.2)
        painter.end()


class CopyableName(WrappedText):
    """Request the original name. A text click waits for a possible double-click."""

    copy_requested = Signal()

    def __init__(self) -> None:
        super().__init__("lookupFormattedName")
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("格式化名称")
        self.setAccessibleDescription("按回车或空格复制完整格式化名称")
        self.setToolTip("单击复制完整名称，拖动选择文字")
        self._press_position: QPoint | None = None
        self._single_click_timer = QTimer(self)
        self._single_click_timer.setSingleShot(True)
        self._single_click_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._single_click_timer.setInterval(QApplication.doubleClickInterval())
        self._single_click_timer.timeout.connect(self.copy_requested)
        self.selectionChanged.connect(self._single_click_timer.stop)
        self.copy_button = _CopyButton(self)
        self.setViewportMargins(0, 0, self.copy_button.width() + 6, 0)
        self.copy_button.clicked.connect(self.copy_requested)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.copy_button.move(
            self.width() - self.copy_button.width() - 3,
            (self.height() - self.copy_button.height()) // 2,
        )

    def set_name(self, name: str) -> None:
        self._single_click_timer.stop()
        self._press_position = None
        self.copy_button.set_acknowledged(False)
        self.setPlainText(name)

    def set_copy_acknowledged(self, acknowledged: bool) -> None:
        if acknowledged:
            self._single_click_timer.stop()
        self.copy_button.set_acknowledged(acknowledged)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._single_click_timer.stop()
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_position = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._press_position is not None:
            delta = event.position().toPoint() - self._press_position
            if delta.manhattanLength() >= QApplication.startDragDistance():
                self._press_position = None
        super().mouseMoveEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        self._single_click_timer.stop()
        self._press_position = None
        super().mouseDoubleClickEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        super().mouseReleaseEvent(event)
        if (event.button() == Qt.MouseButton.LeftButton and self._press_position is not None
                and not self.textCursor().hasSelection() and not self.document().isEmpty()):
            self._single_click_timer.start()
        self._press_position = None

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            if not event.isAutoRepeat():
                self.copy_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)
