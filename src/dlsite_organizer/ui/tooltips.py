"""Wrap long paths on hover without changing the underlying widget or model text."""

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QFontMetrics, QGuiApplication, QHelpEvent, QTextLayout, QTextOption
from PySide6.QtWidgets import QStyledItemDelegate, QToolTip, QWidget


def _wrap(text: str, event: QHelpEvent, widget: QWidget) -> str:
    # A tooltip wraps ordinary words but can grow wider than the screen for
    # a single uninterrupted filename. Measure only the hovered text.
    screen = QGuiApplication.screenAt(event.globalPos()) or widget.screen()
    width = min(640, max(1, screen.availableGeometry().width() - 64))
    font = QToolTip.font()
    metrics = QFontMetrics(font)
    lines: list[str] = []
    for paragraph in text.split("\n"):
        if metrics.horizontalAdvance(paragraph) <= width:
            lines.append(paragraph)
            continue
        layout = QTextLayout(paragraph, font)
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(option)
        # Qt line offsets count UTF-16 code units, including surrogate pairs.
        data = paragraph.encode("utf-16-le")
        layout.beginLayout()
        while (line := layout.createLine()).isValid():
            line.setLineWidth(width)
            start = line.textStart() * 2
            lines.append(data[start:start + line.textLength() * 2].decode("utf-16-le"))
        layout.endLayout()
    return "\n".join(lines)


class _LongToolTip(QObject):
    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.ToolTip and (text := watched.toolTip()):
            wrapped = _wrap(text, event, watched)
            if wrapped != text:
                QToolTip.showText(event.globalPos(), wrapped, watched)
                return True
        return False


def wrap_long_tooltips(widget: QWidget) -> None:
    widget.installEventFilter(_LongToolTip(widget))


class ItemToolTipDelegate(QStyledItemDelegate):
    """Keep a table or list tooltip tied to the hovered cell."""

    def tooltip_text(self, option, index) -> str | None:
        return index.data(Qt.ItemDataRole.ToolTipRole)

    def helpEvent(self, event, view, option, index) -> bool:
        if event.type() != QEvent.Type.ToolTip:
            return super().helpEvent(event, view, option, index)
        text = self.tooltip_text(option, index)
        if text:
            QToolTip.showText(
                event.globalPos(), _wrap(text, event, view), view.viewport(), option.rect
            )
        else:
            QToolTip.hideText()
        return True
