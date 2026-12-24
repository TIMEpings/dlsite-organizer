"""Language editions, credit and history navigation via real keyboard and mouse input."""

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QScrollArea,
)
from tests.services.test_lookup import FakeProvider
from tests.ui.qt_helpers import sample_cover, wait_until

from dlsite_organizer.domain.bonus import BonusMatch
from dlsite_organizer.domain.relation import (
    Confidence,
    EvidenceType,
    RelationEvidence,
    RelationType,
    TranslationRole,
    WorkRelation,
)
from dlsite_organizer.domain.work import TranslationAttribution, Work
from dlsite_organizer.persistence.database import Database
from dlsite_organizer.persistence.metadata_store import MetadataStore
from dlsite_organizer.providers.dlsite.client import DlsiteProvider
from dlsite_organizer.services.cover import CoverService
from dlsite_organizer.services.historical_relations import (
    HistoricalRelation,
    HistoricalRelations,
)
from dlsite_organizer.services.lookup import LookupResult, LookupService
from dlsite_organizer.services.naming import NamingService
from dlsite_organizer.services.translation_discovery import (
    LanguageListing,
    TranslationDetailStatus,
    TranslationListings,
    TranslatorListing,
)
from dlsite_organizer.services.translation_relations import (
    TranslationAnalysis,
    TranslationAnalysisStatus,
)
from dlsite_organizer.ui.pages.lookup_page import LookupPage
from dlsite_organizer.ui.theme import light_stylesheet


def historical_relation(target: str) -> HistoricalRelation:
    when = datetime(2026, 8, 30, 9, 0, tzinfo=UTC)
    return HistoricalRelation(
        subject_workno="RJ01636949",
        relation_type=RelationType.TRANSLATION_OF,
        target_workno=target,
        confidence=Confidence.CONFIRMED,
        first_seen=when,
        last_seen=when,
        observation_count=1,
        evidence=(),
    )


def test_lookup_page_renders_application_relation_result(qapp: QApplication) -> None:
    page = LookupPage(LookupService(FakeProvider(), NamingService()), CoverService())
    relation = WorkRelation(
        source_workno="RJ01636949",
        target_workno="RJ01609020",
        relation_type=RelationType.TRANSLATION_OF,
        confidence=Confidence.CONFIRMED,
        evidence=[
            RelationEvidence(
                evidence_type=EvidenceType.EXPLICIT_TRANSLATION_REFERENCE,
                description="fixture",
            )
        ],
        detection_source="fixture",
    )
    result = LookupResult(
        work=Work(workno="RJ01636949", title="翻译作品"),
        formatted_name="[RJ01636949] 翻译作品",
        translation=TranslationAnalysis(
            role=TranslationRole.TRANSLATION_PARENT,
            relations=(relation,),
            language="CHI_HANS",
            status=TranslationAnalysisStatus.CONFIRMED,
        ),
    )

    page._show_result(result)

    assert "简体中文" in page.translations.details.toPlainText()
    assert "原作 · RJ01609020" in page.translations.details.toPlainText()
    assert 'href="RJ01609020"' in page.translations.details.toHtml()
    assert page.translations.evidence.isHidden()
    assert "fixture" in page.translations.evidence.toPlainText()
    assert "暂无历史" not in page.translations.evidence.toPlainText()
    assert not page.translations.isHidden()
    page.close()


def test_translation_links_navigate_original_parent_and_child(
    qapp: QApplication, tmp_path: Path,
) -> None:
    fixture = Path(__file__).parents[1] / "fixtures" / "dlsite" / "translation_RJ01619571.json"
    products = json.loads(fixture.read_text(encoding="utf-8"))
    calls: list[tuple[str, ...]] = []
    original, child = "RJ01619571", "RJ01628429"
    images = {original: sample_cover(24, 16), child: sample_cover(32, 24)}
    cover_requests = []
    for code in images:
        products[code]["work_image"] = f"https://example.test/{code}.png"

    class Covers(CoverService):
        def fetch_for_work(self, workno: str, url: str) -> bytes:
            cover_requests.append(workno)
            content = images[workno]
            self.remember_cached_cover(workno, content)
            return content

    def respond(request: httpx.Request) -> httpx.Response:
        if not request.url.path.endswith("/ajax"):
            return httpx.Response(404)
        codes = tuple(request.url.params["product_id"].split(","))
        calls.append(codes)
        return httpx.Response(200, json={
            code: products[code] for code in codes if code in products
        })

    provider = DlsiteProvider(client_factory=lambda: httpx.Client(
        transport=httpx.MockTransport(respond)
    ))
    database = Database(tmp_path / "metadata.sqlite3")
    database.initialize()
    store = MetadataStore(database)
    store.save_limited_bonus_matches((BonusMatch(
        relation=WorkRelation(
            source_workno=original, target_workno="RJ01619572",
            relation_type=RelationType.LIMITED_BONUS,
            confidence=Confidence.CONFIRMED, evidence=[], detection_source="fixture",
        ),
        title="Saved bonus", observed_at=datetime.now(UTC),
    ),))
    page = LookupPage(LookupService(provider, NamingService(), metadata_store=store), Covers())
    page.resize(620, 480)
    page.show()

    def wait_for_lookup() -> None:
        assert page.is_busy()
        wait_until(qapp, lambda: not page.is_busy(), timeout_seconds=3)

    page.code_input.setText("RJ01619571")
    page.start_lookup()
    wait_for_lookup()
    assert 'href="RJ01628429"' in page.translations.details.toHtml()
    assert 'href="RJ01628430"' in page.translations.details.toHtml()
    assert "むしぞる中尉" in page.translations.details.toPlainText()
    assert "暂无历史" not in page.translations.evidence.toPlainText()
    assert calls == [("RJ01619571",), ("RJ01628427", "RJ01628429"), ("RJ01628430", "RJ01706442")]
    assert page._cover_content == images[original]

    card = page.translations
    card.disclosure.click()
    assert card.evidence.isVisible()
    qapp.processEvents()
    bar = page._scroll_area.verticalScrollBar()

    def follow_link(code: str) -> int:
        details = card.details
        cursor = details.document().find(code)
        assert cursor.charFormat().anchorHref() == code
        cursor.setPosition(cursor.selectionStart() + 2)
        point = details.cursorRect(cursor).center()
        assert details.anchorAt(point) == code
        area = page._scroll_area
        content = area.widget()
        assert content is not None
        relative = details.viewport().mapTo(content, point)
        area.ensureVisible(relative.x(), relative.y())
        viewport = area.viewport()
        assert viewport.rect().contains(details.viewport().mapTo(viewport, point))
        position = bar.value()
        QTest.mouseClick(details.viewport(), Qt.MouseButton.LeftButton, pos=point)
        return position

    position = follow_link("RJ01628429")
    assert position > 0
    wait_for_lookup()
    assert page.workno_value.text() == "RJ01628429"
    assert 'href="RJ01619571"' in page.translations.details.toHtml()
    assert page._cover_content == images[child]
    assert not card.disclosure.isChecked()
    visited_calls = calls.copy()
    page.back_button.click()
    assert page.code_input.text() == "RJ01619571"
    assert "むしぞる中尉" in page.translations.details.toPlainText()
    assert page._cover_content == images[original]
    assert card.disclosure.isChecked() and card.evidence.isVisible()
    wait_until(qapp, lambda: bar.value() == position)
    page.forward_button.click()
    assert page.code_input.text() == "RJ01628429"
    assert page._cover_content == images[child]
    assert calls == visited_calls
    page.start_lookup()
    wait_for_lookup()
    assert page._cover_content == images[child]
    assert cover_requests == [original, child]
    follow_link("RJ01628430")
    wait_for_lookup()
    assert page.workno_value.text() == "RJ01628430"
    assert 'href="RJ01628429"' in page.translations.details.toHtml()
    assert 'href="RJ01706442"' in page.translations.details.toHtml()
    assert page.bonus_panel.isHidden()
    scroll = page.findChild(QScrollArea, "lookupScrollArea")
    assert scroll is not None and scroll.horizontalScrollBar().maximum() == 0
    page.close()
    database.dispose()


def test_translation_keyboard_navigation_keeps_long_credits_and_active_links_visible(
    qapp: QApplication,
) -> None:
    page = LookupPage(LookupService(FakeProvider(), NamingService()), CoverService())
    page.setStyleSheet(light_stylesheet())
    page.resize(480, 400)
    page.show()
    current, original, language, extra = "RJ01234569", "RJ01234567", "RJ01234568", "RJ01234570"
    credit = '<a href="RJ87654321">Test</a>' + "QZ" * 140
    page._show_result(LookupResult(
        work=Work(workno=current, title="作品"), formatted_name=current,
        translation_attribution=TranslationAttribution(maker_name=credit),
    ))
    page._translation_listings = TranslationListings(
        original=original,
        versions=(LanguageListing(
            language, "ENG",
            (TranslatorListing(current, credit, TranslationDetailStatus.AVAILABLE),),
            True,
        ),),
        ungrouped=(TranslatorListing(extra, detail_status=TranslationDetailStatus.FAILED),),
        evidence=(credit,),
    )
    page._show_relations()
    card = page.translations
    card.disclosure.click()
    assert QTest.qWaitForWindowExposed(page)
    qapp.processEvents()
    text = card.details.toPlainText()
    assert credit in text and credit in card.attribution.toPlainText()
    assert text.index("未归组的译者") < text.index(extra)
    assert card.evidence.toPlainText() == credit
    assert not page._scroll_area.horizontalScrollBar().maximum()
    for field in (card.details, card.attribution, card.evidence):
        assert not field.horizontalScrollBar().maximum()
        assert not field.verticalScrollBar().maximum()
    requested: list[str] = []
    card.work_requested.disconnect(page.open_work)
    card.work_requested.connect(requested.append)
    card.details.setFocus()
    viewport = page._scroll_area.viewport()
    for code in (original, language, extra):
        QTest.keyClick(card.details, Qt.Key.Key_Tab)
        qapp.processEvents()
        assert card.details.textCursor().selectedText() == code
        point = card.details.viewport().mapTo(viewport, card.details.cursorRect().center())
        assert viewport.rect().contains(point)
    QTest.keyClick(card.details, Qt.Key.Key_Return)
    assert requested == [extra]
    page.close()


def test_lookup_page_renders_current_and_historical_confirmed_relations(
    qapp: QApplication,
) -> None:
    page = LookupPage(LookupService(FakeProvider(), NamingService()), CoverService())
    current = WorkRelation(
        source_workno="RJ01636949",
        target_workno="RJ01609020",
        relation_type=RelationType.TRANSLATION_OF,
        confidence=Confidence.CONFIRMED,
        evidence=[],
        detection_source="fixture",
    )

    page._show_result(
        LookupResult(
            work=Work(workno="RJ01636949", title="源作品"),
            formatted_name="[RJ01636949] 源作品",
            translation=TranslationAnalysis(
                role=TranslationRole.TRANSLATION_PARENT,
                relations=(current,),
                status=TranslationAnalysisStatus.CONFIRMED,
            ),
            historical_relations=HistoricalRelations(
                outgoing=(historical_relation("RJ01636950"),)
            ),
        )
    )

    assert "原作 · RJ01609020" in page.translations.details.toPlainText()
    assert "RJ01636950" in page.translations.evidence.toPlainText()
    labels = page.translations.details.toPlainText() + page.translations.evidence.toPlainText()
    labels += "\n".join(label.text() for label in page.findChildren(QLabel))
    assert all(term not in labels for term in ("候选", "人工", "Candidate", "Review"))
    page.close()
