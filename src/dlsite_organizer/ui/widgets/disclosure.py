"""A keyboard-accessible disclosure for optional lookup details."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QToolButton, QWidget


class DisclosureButton(QToolButton):
    def __init__(self, title: str, details: QWidget) -> None:
        super().__init__()
        self.setText(title)
        self.setObjectName("lookupDisclosure")
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setArrowType(Qt.ArrowType.RightArrow)
        details.hide()
        self.toggled.connect(details.setVisible)
        self.toggled.connect(self._show_state)

    def _show_state(self, opened: bool) -> None:
        self.setArrowType(Qt.ArrowType.DownArrow if opened else Qt.ArrowType.RightArrow)
