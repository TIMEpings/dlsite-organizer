"""Click or use the keyboard to copy a formatted name without losing text selection."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Slot
from PySide6.QtGui import QColor, QKeyEvent, QMouseEvent, QPainter, QPen, QResizeEvent
from PySide6.QtWidgets import QApplication, QLabel, QWidget

from dlsite_organizer.ui.theme.tokens import LIGHT_COLORS


class _CopyAffordance(QLabel):
    """Small noninteractive vector copy/check glyph inside the name region."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__("⧉", parent)
        self._acknowledged = False
        self.setObjectName("lookupCopyAffordance")
        self.setFixedSize(22, 22)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def set_acknowledged(self, acknowledged: bool) -> None:
        self._acknowledged = acknowledged
        self.setText("✓" if acknowledged else "⧉")
        self.update()

    def paintEvent(self, event) -> None:
        del event
        color = QColor(LIGHT_COLORS.success if self._acknowledged else LIGHT_COLORS.text_muted)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(color)
        pen.setWidthF(1.5 if not self._acknowledged else 2.0)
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


class CopyableNameLabel(QLabel):
    """Selectable formatted name with delayed single-click copy activation."""

    def __init__(
        self,
        copy_requested: Callable[[str], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._copy_requested = copy_requested
        self._press_position: QPoint | None = None
        self._press_name = ""
        self._dragged = False
        self._double_click = False
        self._captured_name = ""
        self._single_click_timer = QTimer(self)
        self._single_click_timer.setSingleShot(True)
        self._single_click_timer.setInterval(QApplication.doubleClickInterval())
        self._single_click_timer.timeout.connect(self._copy_captured_name)
        self.setMouseTracking(True)
        self.copy_affordance = _CopyAffordance(self)
        self.setToolTip("单击复制完整名称，拖动选择文字")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.copy_affordance.move(
            self.width() - self.copy_affordance.width() - 6,
            (self.height() - self.copy_affordance.height()) // 2,
        )

    def set_copy_acknowledged(self, acknowledged: bool) -> None:
        if acknowledged:
            self.cancel_pending_copy()
        self.copy_affordance.set_acknowledged(acknowledged)

    def cancel_pending_copy(self) -> None:
        self._single_click_timer.stop()
        self._press_name = ""
        self._captured_name = ""

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._single_click_timer.stop()
            self._press_position = event.position().toPoint()
            self._press_name = self.text()
            self._dragged = False
            self._double_click = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if (
            self._press_position is not None
            and event.buttons() & Qt.MouseButton.LeftButton
            and (event.position().toPoint() - self._press_position).manhattanLength()
            >= QApplication.startDragDistance()
        ):
            self._dragged = True
            self._single_click_timer.stop()
        super().mouseMoveEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        self._single_click_timer.stop()
        self._double_click = True
        self._dragged = False
        super().mouseDoubleClickEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        super().mouseReleaseEvent(event)
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if not self._double_click and not self._dragged:
            self._captured_name = self._press_name
            if self._captured_name:
                # A click on the icon is unambiguous. Only a click in the
                # selectable text needs to wait for a possible double click.
                bounds = self.copy_affordance.geometry()
                if (self._press_position is not None and bounds.contains(self._press_position)
                        and bounds.contains(event.position().toPoint())):
                    self._copy_captured_name()
                else:
                    self._single_click_timer.start()
        self._press_position = None
        self._press_name = ""

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            name = self.text()
            if name:
                self._copy_requested(name)
            event.accept()
            return
        super().keyPressEvent(event)

    @Slot()
    def _copy_captured_name(self) -> None:
        name, self._captured_name = self._captured_name, ""
        if name:
            self._copy_requested(name)
