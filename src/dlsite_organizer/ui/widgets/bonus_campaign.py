"""Campaign information and an optional, plain-text description."""

from __future__ import annotations

from datetime import datetime
from html import escape

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QBoxLayout,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from dlsite_organizer.domain.bonus import BonusCampaign
from dlsite_organizer.ui.formatting import local_wall_time
from dlsite_organizer.ui.theme.tokens import LIGHT_COLORS, Spacing
from dlsite_organizer.ui.widgets.wrapped_text import WrappedLink, WrappedText


class CampaignRow(QWidget):
    open_work = Signal(str)

    def __init__(self, campaign: BonusCampaign, main_workno: str) -> None:
        super().__init__()
        self.campaign = campaign
        entry = campaign.entry
        self._title = entry.title or entry.label or "期限特典"
        self._observed = f"采集于 {local_wall_time(campaign.observed_at)}"
        self.status = QLabel()
        self.status.setObjectName("bonusDecision")
        self.status.setAccessibleDescription(self._observed)
        self.title: WrappedText
        if entry.description:
            self.title = WrappedLink("lookupCampaignTitle", self._title, "details")
            self.title.setAccessibleName(f"查看活动说明　{self._title}")
            self.title.activated.connect(self._open_description)
        else:
            self.title = WrappedText("bonusTitle", self._title)
        heading = QHBoxLayout()
        heading.setSpacing(Spacing.SM)
        heading.addWidget(self.status, 0, Qt.AlignmentFlag.AlignTop)
        heading.addWidget(self.title, 1)
        self._line = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self._line.setContentsMargins(0, 0, 0, 0)
        self._line.setSpacing(Spacing.SM)
        self._line.addLayout(heading, 1)
        self._info = QHBoxLayout()
        self._info.setSpacing(Spacing.SM)
        # The review list already shows the title match. Only explicit codes
        # supplied in the campaign itself belong in this row.
        code = campaign.workno
        if code and code != main_workno:
            link = QLabel()
            link.setTextFormat(Qt.TextFormat.RichText)
            link.setTextInteractionFlags(
                Qt.TextInteractionFlag.LinksAccessibleByMouse
                | Qt.TextInteractionFlag.LinksAccessibleByKeyboard
            )
            link.setText(f'<a href="{escape(code)}" style="color:{LIGHT_COLORS.accent}">'
                         f'{escape(code)}</a>')
            link.linkActivated.connect(self.open_work)
            self._info.addWidget(link, 0, Qt.AlignmentFlag.AlignTop)

        end = entry.end_at
        if end is not None:
            if isinstance(end, datetime):
                value = end.isoformat(sep=" ", timespec="seconds" if end.second else "minutes")
                if end.tzinfo is None:
                    value += " JST"
            else:
                value = end.isoformat()
            deadline = QLabel(f"截止 {value}")
            deadline.setObjectName("lookupSecondaryText")
            deadline.setWordWrap(True)
            self._info.addWidget(deadline, 0, Qt.AlignmentFlag.AlignTop)
        if self._info.count():
            self._info.addStretch(1)
            self._line.addLayout(self._info)

    def resizeEvent(self, event: QResizeEvent) -> None:
        direction = QBoxLayout.Direction
        fixed = self.status.sizeHint().width() + self._info.sizeHint().width()
        space = event.size().width() - fixed
        self._line.setDirection(
            direction.TopToBottom if space < 220 else direction.LeftToRight
        )
        super().resizeEvent(event)

    def set_status(self, status: str) -> None:
        if self.status.text() == status:
            return
        self.status.setText(status)
        self.status.setProperty("tone", "matched" if status == "活动进行中" else "")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def _open_description(self) -> None:
        dialog = QDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle(self._title)
        layout = QVBoxLayout(dialog)
        details = QPlainTextEdit(dialog)
        details.setAccessibleName("活动完整说明")
        details.setReadOnly(True)
        details.setPlainText(self.campaign.entry.description or "")
        layout.addWidget(details)
        footer = QHBoxLayout()
        observed = QLabel(self._observed)
        observed.setObjectName("lookupSecondaryText")
        footer.addWidget(observed, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, dialog)
        buttons.rejected.connect(dialog.reject)
        footer.addWidget(buttons)
        layout.addLayout(footer)
        dialog.resize(480, 300)
        dialog.open()
