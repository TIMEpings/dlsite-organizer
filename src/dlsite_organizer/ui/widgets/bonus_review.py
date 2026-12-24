"""One related work, the current decision and its optional evidence."""

from __future__ import annotations

from html import escape

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QBoxLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from dlsite_organizer.domain.manual_review import CandidateReviewOutcome, ManualReviewProvenance
from dlsite_organizer.domain.relation import Confidence
from dlsite_organizer.services.bonus_search import BonusPair
from dlsite_organizer.ui.theme import ButtonRole, set_button_role
from dlsite_organizer.ui.theme.tokens import LIGHT_COLORS, Spacing
from dlsite_organizer.ui.widgets.disclosure import DisclosureButton


def _status(pair: BonusPair) -> tuple[str, str]:
    relation = pair.match.relation
    direct = (
        relation.confidence is Confidence.CONFIRMED
        and relation.detection_source != ManualReviewProvenance.MANUAL_USER_REVIEW
    )
    source = " · DLsite 标注" if direct else ""
    if pair.rejected:
        return "已排除" + source, "excluded"
    if pair.confirmed:
        return "人工确认" + source, "matched"
    if pair.automatically_linked:
        return "自动关联 · 高置信", "matched"
    if pair.pending:
        if relation.confidence is Confidence.HIGH:
            return "待确认 · 标题一致", "pending"
        return "待确认" + source, "pending"
    return "DLsite 标注", "matched"


def _choices(pair: BonusPair) -> tuple[tuple[str, CandidateReviewOutcome], ...]:
    if pair.automatically_linked or pair.confirmed or pair.rejected:
        return (("更改判断", CandidateReviewOutcome.UNSURE),)
    if pair.pending:
        return (
            ("确认匹配", CandidateReviewOutcome.RELATED),
            ("排除", CandidateReviewOutcome.NOT_RELATED),
        )
    return ()


class BonusReviewRow(QFrame):
    open_work = Signal(str)
    decision = Signal(object, object)

    def __init__(self, pair: BonusPair, *, incoming: bool, editable: bool) -> None:
        super().__init__()
        self.setObjectName("bonusReviewRow")
        self.pair = pair
        match = pair.match
        relation = match.relation
        code = relation.source_workno if incoming else relation.target_workno
        name = "本体" if incoming else "特典"
        title = "" if incoming or match.title == code else f"　{escape(match.title)}"
        self.heading = QLabel()
        self.heading.setWordWrap(True)
        self.heading.setTextFormat(Qt.TextFormat.RichText)
        self.heading.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.heading.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.LinksAccessibleByMouse
            | Qt.TextInteractionFlag.LinksAccessibleByKeyboard
        )
        self.heading.setText(
            f'{name}　<a href="{escape(code)}" style="color:{LIGHT_COLORS.accent}">'
            f'<b>{escape(code)}</b></a>{title}'
        )
        self.heading.linkActivated.connect(self.open_work)

        state, tone = _status(pair)
        self.status = QLabel(state)
        self.status.setObjectName("bonusDecision")
        self.status.setProperty("tone", tone)

        evidence = [item.description for item in relation.evidence]
        if match.automatically_linked and pair.review is not None:
            evidence.append("曾自动关联")
        if match.observed_at is not None:
            evidence.append(f"采集于 {match.observed_at.date()}")
        self.details = QLabel()
        self.details.setTextFormat(Qt.TextFormat.PlainText)
        self.details.setText(" · ".join(evidence))
        self.details.setObjectName("lookupSecondaryText")
        self.details.setWordWrap(True)
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.disclosure = DisclosureButton("判断依据", self.details)
        self.disclosure.setAccessibleName(f"{code} 的判断依据")
        self.disclosure.setVisible(bool(evidence))

        caption = QHBoxLayout()
        caption.addWidget(self.status)
        caption.addWidget(self.disclosure)
        caption.addStretch(1)
        summary = QVBoxLayout()
        summary.setSpacing(0)
        summary.addWidget(self.heading)
        summary.addLayout(caption)
        self._body = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._body.setSpacing(Spacing.SM)
        self._body.addLayout(summary, 1)

        self.decision_buttons: list[QPushButton] = []
        choices = _choices(pair) if editable else ()
        if choices:
            bar = QWidget()
            buttons = QHBoxLayout(bar)
            buttons.setContentsMargins(0, 0, 0, 0)
            buttons.setSpacing(Spacing.SM)
            for label, outcome in choices:
                button = QPushButton(label)
                button.setAccessibleName(f"{label} {name} {code}")
                role = (
                    ButtonRole.SECONDARY
                    if outcome is CandidateReviewOutcome.RELATED else ButtonRole.QUIET
                )
                set_button_role(button, role)
                button.clicked.connect(
                    lambda checked=False, value=outcome: self.decision.emit(self.pair, value)
                )
                buttons.addWidget(button)
                self.decision_buttons.append(button)
            buttons.addStretch(1)
            self._body.addWidget(bar)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(Spacing.MD, Spacing.SM, Spacing.MD, Spacing.SM)
        layout.setSpacing(Spacing.XS)
        layout.addLayout(self._body)
        layout.addWidget(self.details)

    def resizeEvent(self, event: QResizeEvent) -> None:
        direction = QBoxLayout.Direction
        self._body.setDirection(
            direction.TopToBottom if event.size().width() < 520 else direction.LeftToRight
        )
        super().resizeEvent(event)
