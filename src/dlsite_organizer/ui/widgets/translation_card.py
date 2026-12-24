"""Language editions, translator credits and optional local observations."""

from html import escape

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QTextOption
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from dlsite_organizer.domain.relation import RelationType, TranslationRole
from dlsite_organizer.domain.work_code import WorkCode, WorkCodeError
from dlsite_organizer.services.lookup import LookupResult
from dlsite_organizer.services.naming import language_name
from dlsite_organizer.services.translation_discovery import (
    TranslationDetailStatus,
    TranslationListings,
    TranslatorListing,
)
from dlsite_organizer.services.translation_relations import TranslationAnalysisStatus
from dlsite_organizer.ui.relation_labels import REVIEW_LABELS
from dlsite_organizer.ui.theme import ButtonRole, set_button_role
from dlsite_organizer.ui.theme.tokens import LIGHT_COLORS, Spacing
from dlsite_organizer.ui.widgets.disclosure import DisclosureButton
from dlsite_organizer.ui.widgets.wrapped_text import WrappedText

_RELATION_LABELS = {
    RelationType.TRANSLATION_OF: "原作",
    RelationType.HAS_LANGUAGE_EDITION: "语言版本",
    RelationType.HAS_TRANSLATION_CHILD: "译者作品",
    RelationType.CHILD_OF_TRANSLATION: "所属语言版本",
    RelationType.TRANSLATION: "翻译",
    RelationType.ORIGINAL: "原作",
    RelationType.PARENT: "上级作品",
    RelationType.CHILD: "子作品",
    RelationType.BONUS: "特典",
    RelationType.LIMITED_BONUS: "期限特典",
    RelationType.BUNDLE: "套装",
    RelationType.RELATED: "相关作品",
    RelationType.SUSPECTED: "可能相关",
}


class _EditionLinks(WrappedText):
    """Tab moves between links inside one document, without changing widget focus."""

    def __init__(self, scroll: QScrollArea) -> None:
        super().__init__("translationEditions")
        self._scroll = scroll
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("语言版本与译者作品")

    def focusNextPrevChild(self, forward: bool) -> bool:
        changed = super().focusNextPrevChild(forward)
        content = self._scroll.widget()
        if (changed and self.hasFocus() and self.textCursor().charFormat().isAnchor()
                and content is not None):
            point = self.viewport().mapTo(content, self.cursorRect().center())
            self._scroll.ensureVisible(point.x(), point.y(), 20, 40)
        return changed


class TranslationCard(QFrame):
    """Keep source identifiers and detailed observations out of the main edition list."""

    work_requested = Signal(str)
    stop_requested = Signal()

    def __init__(self, scroll: QScrollArea) -> None:
        super().__init__()
        self.setObjectName("relationCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(Spacing.LG, Spacing.MD, Spacing.LG, Spacing.MD)
        layout.setSpacing(Spacing.SM)
        self.heading = QLabel()
        self.heading.setObjectName("sectionLabel")
        layout.addWidget(self.heading)
        self.attribution = WrappedText("translationAttribution")
        self.attribution.setAccessibleName("当前译者")
        layout.addWidget(self.attribution)
        self.details = _EditionLinks(scroll)
        self.details.anchorClicked.connect(self._open_work)
        layout.addWidget(self.details)
        self.loading = QWidget()
        loading_row = QHBoxLayout(self.loading)
        loading_row.setContentsMargins(0, 0, 0, 0)
        self.status = QLabel()
        self.status.setObjectName("lookupSecondaryText")
        self.status.setWordWrap(True)
        loading_row.addWidget(self.status, 1)
        self.cancel = QPushButton("停止补查")
        set_button_role(self.cancel, ButtonRole.QUIET)
        self.cancel.clicked.connect(self.stop_requested)
        loading_row.addWidget(self.cancel)
        layout.addWidget(self.loading)
        self.evidence = WrappedText("translationEvidence")
        self.evidence.setAccessibleName("关联依据与历史")
        self.disclosure = DisclosureButton("查看依据与历史", self.evidence)
        layout.addWidget(self.disclosure, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.evidence)
        self.clear()

    def _open_work(self, url: QUrl) -> None:
        try:
            code = WorkCode.parse(url.toString())
        except WorkCodeError:
            return
        self.work_requested.emit(str(code))

    def clear(self) -> None:
        self.hide()
        self.disclosure.setChecked(False)
        self.loading.hide()
        self.cancel.setEnabled(True)
        self.status.setText("正在查找语言版本与译者…")
        self.attribution.clear()
        self.details.clear()
        self.evidence.clear()

    def finish_loading(self) -> None:
        self.loading.hide()
        if self.details.isHidden() and self.attribution.isHidden() and self.disclosure.isHidden():
            self.hide()

    def stopping(self) -> None:
        self.cancel.setEnabled(False)
        self.status.setText("正在停止补查…")

    def show_result(
        self, result: LookupResult, listings: TranslationListings | None, *, loading: bool,
    ) -> None:
        author = result.translation_attribution
        credit = ""
        if author is not None:
            credit = author.maker_name or author.maker_id or ""
            if author.maker_name and author.maker_id:
                credit += f" ({author.maker_id})"
        self.attribution.setPlainText(f"当前译者 · {credit}" if credit else "")
        self.attribution.setVisible(bool(credit))
        editions = _edition_list(result, listings)
        self.details.setHtml(editions)
        self.details.setVisible(bool(editions))
        evidence = _evidence(result, listings)
        self.evidence.setPlainText(evidence)
        self.disclosure.setVisible(bool(evidence))
        self.evidence.setVisible(bool(evidence) and self.disclosure.isChecked())
        self.loading.setVisible(loading)
        self.heading.setText("翻译与语言版本" if editions or credit or loading else "关联记录")
        self.setVisible(bool(editions or credit or evidence or loading))


def _edition_list(result: LookupResult, listings: TranslationListings | None) -> str:
    """Only work numbers become links. All provider text is literal."""
    lines: list[str] = []

    def link(code: str) -> str:
        text = escape(code)
        if code == result.work.workno:
            return f'<b>{text}</b> <span style="color:{LIGHT_COLORS.success}">当前</span>'
        return f'<a href="{text}" style="color:{LIGHT_COLORS.accent}">{text}</a>'

    def group(label: str, code: str | None = None) -> None:
        margin = 11 if lines else 0
        number = " · " + link(code) if code else ""
        lines.append(f'<p style="margin:{margin}px 0 0"><b>{escape(label)}</b>{number}</p>')

    def detail(content: str) -> None:
        lines.append(f'<p style="margin:4px 0 0 18px">{content}</p>')

    def translator(row: TranslatorListing) -> None:
        status = {
            TranslationDetailStatus.UNAVAILABLE: "暂无详情",
            TranslationDetailStatus.NOT_RELEASED: "尚未发售",
            TranslationDetailStatus.FAILED: "查询失败",
        }.get(row.detail_status)
        info = " · ".join(filter(None, (row.name, status))) or "未署名"
        detail(f"{link(row.workno)} · {escape(info)}")

    analysis = result.translation
    if listings is None:
        if analysis.role is TranslationRole.ORIGINAL:
            group("原作", result.work.workno)
        if analysis.language and analysis.language != result.work.language:
            group(language_name(analysis.language))
        editions = {entry.workno: entry.language for entry in analysis.editions or ()}
        for edge in analysis.relations:
            language = editions.get(edge.target_workno)
            label = language_name(language) if language else _RELATION_LABELS[edge.relation_type]
            group(label, edge.target_workno)
    else:
        if listings.original:
            group("原作", listings.original)
        elif listings.versions or listings.ungrouped:
            group("原作编号未知")
        for version in listings.versions:
            language = language_name(version.language) if version.language else "语言未知"
            group(language, version.workno)
            for row in version.translators:
                translator(row)
            if not version.children_loaded:
                detail("译者列表暂不可用")
            elif not version.translators:
                detail("暂无译者作品")
        if listings.ungrouped:
            group("未归组的译者")
            for row in listings.ungrouped:
                translator(row)
        if listings.original == result.work.workno and not listings.versions:
            detail("暂无其他语言版本" if listings.original_checked else "语言版本暂不可用")
    if analysis.status in {TranslationAnalysisStatus.INVALID, TranslationAnalysisStatus.INCOMPLETE}:
        detail("部分关联资料暂不可用")
    return "".join(lines)


def _evidence(result: LookupResult, listings: TranslationListings | None) -> str:
    evidence = list(listings.evidence) if listings else [
        f"{edge.source_workno} → {edge.target_workno} · "
        f"{item.attributes.get('field', edge.detection_source)} · {result.source}"
        for edge in result.translation.relations for item in edge.evidence
    ]
    history = result.historical_relations
    for edge in (*history.outgoing, *history.incoming):
        sources = "、".join(dict.fromkeys(
            f"{item.provider_source} / {item.field}" for item in edge.evidence
        ))
        dates = str(edge.first_seen.date())
        if edge.last_seen.date() != edge.first_seen.date():
            dates += f" 至 {edge.last_seen.date()}"
        evidence.append(
            f"{edge.subject_workno} → {edge.target_workno} · {_RELATION_LABELS[edge.relation_type]}"
            f" · {dates} · 记录 {edge.observation_count} 次" + (f" · {sources}" if sources else "")
        )
    for review in result.manual_reviews:
        pair = (
            f"{review.subject_workno} → {review.target_workno}" if review.subject_workno
            else f"{review.workno_a} / {review.workno_b}"
        )
        outcome = {"related": "相关", "not_related": "无关", "unsure": "待定"}[review.outcome.value]
        evidence.append(
            f"{pair} · 标记为{outcome} · {review.reviewed_at:%Y-%m-%d %H:%M}"
            + (f" · {REVIEW_LABELS[review.relation_type.value]}" if review.relation_type else "")
            + (f" · {review.notes}" if review.notes else "")
        )
    return "\n".join(dict.fromkeys(evidence))
