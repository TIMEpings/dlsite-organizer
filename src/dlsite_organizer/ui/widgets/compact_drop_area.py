"""Compact root-input surface that accepts local directory drops."""

from __future__ import annotations

from PySide6.QtWidgets import QSizePolicy

from dlsite_organizer.ui.theme.tokens import LIGHT_COLORS, Shape
from dlsite_organizer.ui.widgets.drop_zone import DirectoryDropZone


class CompactDirectoryDropArea(DirectoryDropZone):
    """A low-profile directory drop target with a temporary valid-drop highlight."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("organizerInputPanel")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setProperty("dropActive", False)
        colors = LIGHT_COLORS
        self.setStyleSheet(
            f"""
            QFrame#organizerInputPanel {{
              background: {colors.surface};
              border: 1px solid {colors.border};
              border-radius: {Shape.SOFT_RADIUS}px;
            }}
            QFrame#organizerInputPanel[dropActive="true"] {{
              background: {colors.navigation_background};
              border: 1px solid {colors.focus};
            }}
            """
        )

    def _set_highlight(self, active: bool) -> None:
        super()._set_highlight(active)
        if self.property("dropActive") == active:
            return
        self.setProperty("dropActive", active)
        self.style().unpolish(self)
        self.style().polish(self)
