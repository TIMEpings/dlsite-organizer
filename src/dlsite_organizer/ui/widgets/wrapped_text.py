"""Selectable text for paths and other strings without natural word breaks."""

from math import ceil

from PySide6.QtCore import QSizeF, Qt, Signal, Slot
from PySide6.QtGui import QColor, QFont, QKeyEvent, QTextCharFormat, QTextOption
from PySide6.QtWidgets import QFrame, QSizePolicy, QTextBrowser

from dlsite_organizer.ui.theme.tokens import LIGHT_COLORS


class WrappedText(QTextBrowser):
    """Reflow the original plain text without inserting breaks into the clipboard."""

    def __init__(self, style: str, text: str = "") -> None:
        super().__init__()
        self.setObjectName(style)
        self.setProperty("wrapText", True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setReadOnly(True)
        self.setAcceptRichText(False)
        self.setOpenLinks(False)
        self.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        self.setTabChangesFocus(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAnywhere)
        self.document().setDocumentMargin(0)
        self.document().documentLayout().documentSizeChanged.connect(self._fit)
        self.setPlainText(text)
        self._fit(self.document().size())

    @Slot(QSizeF)
    def _fit(self, size: QSizeF) -> None:
        margins = self.contentsMargins()
        body = max(self.fontMetrics().height(), ceil(size.height())) + 2
        self.setFixedHeight(body + margins.top() + margins.bottom())


class WrappedLink(WrappedText):
    """A single in-app action in a selectable line of text."""

    activated = Signal(str)

    def __init__(
        self, style: str, label: str, value: str, *, before: str = "", after: str = ""
    ) -> None:
        super().__init__(style)
        self._value = value
        self.setTextInteractionFlags(
            self.textInteractionFlags() | Qt.TextInteractionFlag.LinksAccessibleByMouse
        )
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        link = QTextCharFormat()
        link.setAnchor(True)
        link.setAnchorHref("action")
        link.setForeground(QColor(LIGHT_COLORS.accent))
        link.setFontUnderline(True)
        link.setFontWeight(QFont.Weight.DemiBold)
        cursor = self.textCursor()
        cursor.insertText(before)
        cursor.insertText(label, link)
        cursor.insertText(after, QTextCharFormat())
        self.anchorClicked.connect(self._activate)

    def _activate(self) -> None:
        self.activated.emit(self._value)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Enter, Qt.Key.Key_Return, Qt.Key.Key_Space):
            if not event.isAutoRepeat():
                self._activate()
            event.accept()
            return
        super().keyPressEvent(event)
