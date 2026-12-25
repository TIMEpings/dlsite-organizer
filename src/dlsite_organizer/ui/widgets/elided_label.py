"""Single-line labels shared by the preview and compact status messages."""

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QLabel, QSizePolicy

from dlsite_organizer.ui.tooltips import wrap_long_tooltips


class ElidedLabel(QLabel):
    """One line of secondary context, with full text accessible on hover and to AT."""

    def __init__(self, text: str = "") -> None:
        super().__init__(text)
        wrap_long_tooltips(self)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self._extra_tooltip = ""
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(0)
        self.setAccessibleDescription(text)

    def setText(self, text: str) -> None:
        super().setText(text)
        self._extra_tooltip = ""
        self._update_tooltip()
        self.setAccessibleDescription(text)

    def _update_tooltip(self) -> None:
        self.setToolTip(self._extra_tooltip or (
            self.text() if self.fontMetrics().horizontalAdvance(self.text())
            > self.contentsRect().width() else ""))

    def set_extra_tooltip(self, text: str) -> None:
        """Preserve genuinely additional diagnostics when available width changes."""
        self._extra_tooltip = text
        self._update_tooltip()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_tooltip()

    def minimumSizeHint(self) -> QSize:
        return QSize(0, self.fontMetrics().height() + 4)

    def sizeHint(self) -> QSize:
        return QSize(self.fontMetrics().horizontalAdvance(self.text()),
                     self.minimumSizeHint().height())

    def paintEvent(self, event) -> None:
        del event
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.drawText(self.contentsRect(), Qt.AlignmentFlag.AlignLeft
                         | Qt.AlignmentFlag.AlignVCenter,
                         self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight,
                                                       self.contentsRect().width()))
