"""Work lookup, campaign details and decisions against a disposable local history."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStyle,
    QToolButton,
)
from tests.services.test_lookup import FakeProvider
from tests.ui.qt_helpers import render_button_state, wait_until

from dlsite_organizer.domain.bonus import BonusCampaign, BonusEvidence
from dlsite_organizer.domain.manual_review import CandidateReviewOutcome
from dlsite_organizer.domain.relation import Confidence
from dlsite_organizer.domain.work import Work
from dlsite_organizer.persistence.database import Database
from dlsite_organizer.persistence.manual_reviews import ManualReviewRepository
from dlsite_organizer.persistence.metadata_store import MetadataStore
from dlsite_organizer.providers.dlsite.client import DlsiteProvider
from dlsite_organizer.services import bonus_search
from dlsite_organizer.services.cover import CoverService
from dlsite_organizer.services.lookup import LookupResult, LookupService
from dlsite_organizer.services.manual_reviews import ManualReviewService
from dlsite_organizer.services.naming import NamingService
from dlsite_organizer.ui.pages.lookup_page import LookupPage
from dlsite_organizer.ui.theme import light_stylesheet
from dlsite_organizer.ui.widgets.bonus_campaign import CampaignRow
from dlsite_organizer.ui.widgets.bonus_review import BonusReviewRow
from dlsite_organizer.ui.widgets.wrapped_text import WrappedLink

MAIN, BONUS = "RJ01741384", "RJ01741449"
TITLE = "期間限定4大特典" + "長い日本語の特典タイトル" * 18
DESCRIPTION = "長い特典の説明\n" * 200


@dataclass
class BonusView:
    page: LookupPage
    app: QApplication
    calls: list[list[str]]
    database: Database
    lookup: LookupService
    now: datetime

    def wait(self) -> None:
        wait_until(self.app, lambda: not self.page.is_busy(), timeout_seconds=5)

    def row(self, code: str) -> BonusReviewRow:
        return next(
            row for row in self.page.bonus_review_widget.findChildren(BonusReviewRow)
            if row.isVisible() and code in row.heading.toPlainText()
        )

    def button(self, text: str) -> QPushButton:
        return next(
            button for button in self.page.bonus_review_widget.findChildren(QPushButton)
            if button.isVisible() and button.text() == text
        )

    def open_related(self, code: str) -> None:
        QTest.keyClick(self.row(code).heading, Qt.Key.Key_Return)
        self.wait()


@pytest.fixture
def view(qapp, monkeypatch, tmp_path) -> Iterator[BonusView]:
    monkeypatch.setattr(bonus_search, "BONUS_REQUEST_INTERVAL", 0.0)
    calls: list[list[str]] = []
    products = {
        MAIN: {
            "work_name": "Main", "maker_id": "RG42470", "regist_date": "2026-11-06",
            "bonuses": [
                {"title": TITLE, "end_date": "2026-11-19", "description": DESCRIPTION},
                {"title": "過去の特典", "end_date": "2026-11-12", "description": "<b>短い説明</b>"},
                {"title": "期限未定", "description": "説明あり"},
                {"title": "説明なし"},
            ],
        },
        BONUS: {
            "work_name": TITLE, "maker_id": "RG42470", "regist_date": "2026-11-06",
            "price": 0, "is_sale": False, "is_free": True, "is_oly": True,
        },
    }

    def response(request: httpx.Request) -> httpx.Response:
        if not request.url.path.endswith("/ajax"):
            calls.append([request.url.path])
            return httpx.Response(404)
        codes = request.url.params["product_id"].split(",")
        calls.append(codes)
        return httpx.Response(200, json={
            code: products[code] for code in codes if code in products
        })

    provider = DlsiteProvider(client_factory=lambda: httpx.Client(
        transport=httpx.MockTransport(response)
    ))
    database = Database(tmp_path / "metadata.sqlite3")
    database.initialize()
    lookup = LookupService(
        provider, NamingService(), metadata_store=MetadataStore(database),
        clock=lambda: view.now,
        manual_review_service=ManualReviewService(ManualReviewRepository(database)),
    )
    page = LookupPage(lookup, CoverService())
    view = BonusView(page, qapp, calls, database, lookup, datetime(2026, 11, 13, tzinfo=UTC))
    try:
        page.setStyleSheet(light_stylesheet())
        page.show()
        page.code_input.setText(MAIN)
        page.start_lookup()
        view.wait()
        assert calls == [[MAIN], ["/maniax/api/=/product.json"]]
        calls.clear()
        yield view
    finally:
        view.wait()
        page.close()
        database.dispose()


@pytest.fixture
def matched(view: BonusView) -> BonusView:
    page = view.page
    page.bonus_advanced.setChecked(True)
    page.bonus_candidate_input.setText(BONUS)
    page.bonus_verify_button.click()
    view.wait()
    assert "自动关联" in view.row(BONUS).status.text()
    page.bonus_advanced.setChecked(False)
    view.calls.clear()
    return view


def test_lookup_page_verifies_known_bonus_after_regular_lookup(qapp: QApplication) -> None:
    main = "RJ01690645"
    bonus = "RJ01690654"
    calls: list[str] = []

    def response(request: httpx.Request) -> httpx.Response:
        if not request.url.path.endswith("/ajax"):
            return httpx.Response(404)
        code = request.url.params["product_id"]
        calls.append(code)
        product = {
            "work_name": "Campaign bonus" if code == bonus else "Main",
            "regist_date": "2026-08-24",
            "maker_id": "RG01061132",
            "is_sale": code == main,
            "is_free": code == bonus,
            "is_oly": code == bonus,
            "price": 0,
            "bonuses": [{"title": "Campaign bonus", "end_date": "2026-09-06"}]
            if code == main else [],
        }
        return httpx.Response(200, json={code: product})

    provider = DlsiteProvider(client_factory=lambda: httpx.Client(
        transport=httpx.MockTransport(response)
    ))
    page = LookupPage(LookupService(provider, NamingService()), CoverService())
    page.show()
    qapp.processEvents()
    page.code_input.setText(main)
    assert page.bonus_panel.isHidden()
    page.start_lookup()
    assert page.is_busy()
    wait_until(qapp, lambda: not page.is_busy())
    page.bonus_advanced.setChecked(True)
    page.bonus_candidate_input.setText(bonus.lower())
    page.bonus_verify_button.click()
    assert page.is_busy()
    assert page.bonus_search_button.text() == "取消搜索"
    wait_until(qapp, lambda: not page.is_busy())
    assert not page.is_busy()
    assert page.bonus_search_button.text() != "取消搜索"
    assert page.bonus_search_button.isEnabled()
    assert calls == [main, bonus]
    (row,) = page.bonus_review_widget.findChildren(BonusReviewRow)
    assert bonus in row.heading.toPlainText()
    assert row.status.text() == "待确认 · 标题一致"
    assert not row.decision_buttons
    assert row.details.isHidden()
    row.disclosure.click()
    assert "标题完全一致" in row.details.text() and not row.details.isHidden()
    assert any("2026-09-06" in label.text() for label in page.bonus_campaign.findChildren(QLabel))
    assert not page.identity_frame.isHidden()
    page.close()


def test_bonus_interval_excludes_the_main_work_and_formats_legacy_numbers(qapp):
    page = LookupPage(LookupService(FakeProvider(), NamingService()), CoverService())
    work = Work(workno="RJ999999", title="Main")
    try:
        page._show_result(LookupResult(work=work, formatted_name=work.title))
        page.bonus_start.setText("-1")
        page.bonus_end.setText("+1")
        assert "RJ999998" in page.bonus_range_label.text()
        assert "RJ01000000" in page.bonus_range_label.text()
        assert "2 个编号" in page.bonus_range_label.text()
        assert "跳过本体" in page.bonus_range_label.text()
        page.bonus_end.setText("0")
        assert "RJ999998" in page.bonus_range_label.text()
        assert "RJ999999" not in page.bonus_range_label.text()
        assert "1 个编号" in page.bonus_range_label.text()
    finally:
        page.close()


def test_campaign_details_and_expiration_keep_the_focused_link(view: BonusView, qapp):
    page = view.page
    rows = page.bonus_campaign.findChildren(CampaignRow)
    assert [(row.status.text(), row.title.toPlainText()) for row in rows] == [
        ("活动进行中", TITLE), ("已结束", "過去の特典"), ("状态未知", "期限未定"),
        ("状态未知", "説明なし"),
    ]
    assert "截止 2026-11-19" in [label.text() for label in rows[0].findChildren(QLabel)]
    assert not any("截止" in label.text() for label in rows[2].findChildren(QLabel))
    assert page._lookup_content_layout is not None
    assert (
        page._lookup_content_layout.indexOf(page.bonus_panel)
        > page._lookup_content_layout.indexOf(page.translations)
    )
    assert not page.bonus_campaign.findChildren(QToolButton)
    assert not page.bonus_campaign.findChildren(QPushButton)
    assert all(not label.toolTip() for label in page.bonus_campaign.findChildren(QLabel))
    links = page.bonus_campaign.findChildren(WrappedLink, "lookupCampaignTitle")
    assert len(links) == 3
    links[0].setFocus()
    view.now += timedelta(days=7)
    page._bonus_activity_timer.timeout.emit()
    assert rows[0].status.text() == "已结束"
    assert links[0].hasFocus() and links[0].isVisible()
    view.now -= timedelta(days=7)
    page._bonus_activity_timer.timeout.emit()
    assert rows[0].status.text() == "活动进行中" and links[0].hasFocus()
    for link, key, description in zip(
        links,
        (Qt.Key.Key_Space, Qt.Key.Key_Return, None),
        (DESCRIPTION.strip(), "<b>短い説明</b>", "説明あり"),
        strict=True,
    ):
        assert link.anchorAt(QPoint(10, link.fontMetrics().height() // 2)) == "action"
        assert link.focusPolicy() == Qt.FocusPolicy.StrongFocus
        if key is not None:
            link.setFocus()
            assert link.hasFocus()
            QTest.keyClick(link, key)
        else:
            QTest.mouseClick(link.viewport(), Qt.MouseButton.LeftButton,
                             pos=QPoint(10, link.viewport().height() // 2))
        dialog = page.findChild(QDialog)
        assert dialog is not None and dialog.isVisible()
        details = dialog.findChild(QPlainTextEdit)
        assert details is not None and details.toPlainText() == description
        if key == Qt.Key.Key_Space:
            assert details.verticalScrollBar().maximum() > 0
            details.verticalScrollBar().setValue(details.verticalScrollBar().maximum())
            assert details.verticalScrollBar().value() > 0
        dialog.reject()
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not page.bonus_campaign.isHidden()


def test_wrapped_title_preserves_punctuation_spacing_and_a_long_code(qapp):
    title = "限定 <A&B>  " + "FolderName" * 16
    now = datetime(2026, 11, 13, tzinfo=UTC)
    campaign = BonusCampaign(
        BonusEvidence(
            title=title, description="Original", workno=BONUS, end_at=now + timedelta(days=1),
        ),
        now, "fixture",
    )
    row = CampaignRow(campaign, MAIN)
    row.set_status("活动进行中")
    row.setStyleSheet(light_stylesheet())
    row.resize(405, 240)
    row.show()
    try:
        qapp.processEvents()
        row.title.selectAll()
        row.title.copy()
        assert qapp.clipboard().text() == title
        assert row.title.horizontalScrollBar().maximum() == 0
        assert row.title.verticalScrollBar().maximum() == 0
        assert row.title.height() > row.title.fontMetrics().height()
        link = next(label for label in row.findChildren(QLabel) if BONUS in label.text())
        assert link.y() > row.title.y() and link.geometry().right() < row.width() <= 405
    finally:
        row.close()


def test_range_entry_and_slider_estimate_coverage_without_requests(view: BonusView):
    page = view.page
    assert page.bonus_end.text() == "+100"
    assert not page.bonus_panel.findChildren(QSpinBox)
    assert "494" not in page.bonus_coverage_label.text()
    assert "30.8%" in page.bonus_coverage_label.text()
    page.bonus_range.setValue(page.bonus_range.value() + 3)
    assert page.bonus_end.text() == "+100"  # Near the recommended stop.
    QTest.keyClick(page.bonus_range, Qt.Key.Key_Right)
    assert page.bonus_end.text() == "+101"
    page.bonus_end.setText("+5001")
    page.bonus_end.editingFinished.emit()
    assert page._selected_bonus_offsets() == (1, 5001)
    assert "5,001 个编号" in page.bonus_range_label.text()
    assert "RJ01741385" in page.bonus_range_label.text()
    assert "RJ01746385" in page.bonus_range_label.text()
    page.bonus_end.setText("+100")
    page.bonus_end.editingFinished.emit()
    page.bonus_advanced.setChecked(True)
    assert page.bonus_start.isVisible() and page.bonus_range.isEnabled()
    page.bonus_start.setText("-50")
    page.bonus_end.setText("+100")
    page.bonus_end.editingFinished.emit()
    assert "分次搜索" in page.bonus_budget_hint.text()
    assert "仅估算本体之后" in page.bonus_coverage_label.text()
    page.bonus_end.setText("-1")
    page.bonus_end.editingFinished.emit()
    assert "暂无该区间" in page.bonus_coverage_label.text()
    page.bonus_end.setText("+")
    page.bonus_end.editingFinished.emit()
    assert "有效" in page.bonus_range_label.text()
    page.bonus_end.setText("-51")
    page.bonus_end.editingFinished.emit()
    assert "起点须小于或等于终点" in page.bonus_range_label.text()
    page.bonus_end.setText("+40001")
    page.bonus_end.editingFinished.emit()
    assert "91.3%" in page.bonus_coverage_label.text()
    assert page._selected_bonus_offsets() == (-50, 40001)
    assert page.bonus_range.value() == page.bonus_range.maximum()
    page.bonus_range.triggerAction(page.bonus_range.SliderAction.SliderPageStepSub)
    assert page.bonus_start.text() == "-50"
    assert 0 < page._selected_bonus_offsets()[1] < 20_000
    page.bonus_start.setText("+1")
    page.bonus_end.setText("+200000")
    page.bonus_end.editingFinished.emit()
    assert "99.8%" in page.bonus_coverage_label.text()
    assert "172,074" in page.bonus_coverage_label.toolTip()
    assert page._selected_bonus_offsets() == (1, 200000)
    page.bonus_start.setText("-18545")
    page.bonus_end.setText("+200000")
    page.bonus_end.editingFinished.emit()
    assert "全部已知历史样本" in page.bonus_coverage_label.text()
    page.bonus_start.setText("+1")
    assert view.calls == []


def test_range_expansion_discloses_evidence_and_checks_new_numbers_first(view: BonusView, qapp):
    page, calls = view.page, view.calls
    page.start_lookup()
    view.wait()
    assert calls == []
    assert not page.bonus_campaign.isHidden()

    page.bonus_search_button.click()
    view.wait()
    assert len(calls) == 20
    assert any(BONUS in batch for batch in calls)
    assert "已核验 1 / 100 个编号" in page.bonus_output.text()
    assert "待核验 99 个" in page.bonus_output.text()

    active_row = view.row(BONUS)
    assert active_row.details.isHidden()
    assert "标题完全一致" not in active_row.heading.toPlainText()
    active_row.disclosure.setFocus()
    QTest.keyClick(active_row.disclosure, Qt.Key.Key_Space)
    assert active_row.details.isVisible() and "标题完全一致" in active_row.details.text()
    active_row.disclosure.click()
    assert active_row.details.isHidden()
    assert not page.bonus_advanced.isChecked()
    page.bonus_details_button.click()
    assert page.bonus_scan_details.isVisible()
    assert "未返回 99" in page.bonus_scan_details.text()
    assert not page.bonus_candidate_input.isVisible()
    page.bonus_details_button.click()
    assert not page.bonus_scan_details.isVisible()
    assert "自动关联 · 高置信" in view.row(BONUS).status.text()
    assert page.bonus_search_button.text() == "继续搜索剩余范围"
    assert {button.text() for button in page.bonus_review_widget.findChildren(QPushButton)
            if button.isVisible()} == {"更改判断"}
    page.resize(480, 520)
    qapp.processEvents()
    scroll = page.findChild(QScrollArea, "lookupScrollArea")
    assert scroll is not None and scroll.verticalScrollBar().maximum() > 0
    assert scroll.horizontalScrollBar().maximum() == 0
    page.bonus_start.setText("-50")
    assert "已有 1 个编号核验过" in page.bonus_range_progress.text()
    assert page.bonus_search_button.text() == "搜索所选范围"
    page.bonus_start.setText("+1")
    assert len(calls) == 20
    calls.clear()
    page.bonus_end.setText("+40000")
    page.bonus_end.editingFinished.emit()
    page.bonus_search_button.click()
    view.wait()
    assert len(calls) == 20
    assert calls[0] == list(bonus_search.bonus_range_worknos(MAIN, (101, 105)))
    assert "91.3%" in page.bonus_coverage_label.text()
    assert "已核验 1 / 40,000 个编号" in page.bonus_output.text()
    assert page.bonus_end.text() == "+40000"
    calls.clear()
    page.bonus_end.setText("+200000")
    page.bonus_end.editingFinished.emit()
    page.bonus_search_button.click()
    view.wait()
    assert page._selected_bonus_offsets() == (1, 200000)
    assert len(calls) == 20
    assert calls[0] == list(bonus_search.bonus_range_worknos(MAIN, (201, 205)))


def test_expired_results_preserve_decisions_and_navigation_both_ways(matched: BonusView, qapp):
    view = matched
    page, calls = view.page, view.calls
    page.resize(480, 520)
    page.bonus_advanced.setChecked(True)
    scroll = page.findChild(QScrollArea, "lookupScrollArea")
    assert scroll is not None
    calls.clear()
    page.bonus_candidate_input.setText("RJ01002233")
    # Refresh expired metadata and keep using the saved association.
    view.now = datetime(2026, 11, 15, tzinfo=UTC)
    page.start_lookup()
    view.wait()
    assert calls == [[MAIN], ["/maniax/api/=/product.json"]]
    calls.clear()
    assert page.bonus_search_button.text() == "查找更多特典"
    assert not any(button.text() == "查看待确认候选" for button in page.findChildren(QPushButton))
    scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().maximum() // 2)
    saved_scroll = scroll.verticalScrollBar().value()
    view.open_related(BONUS)
    assert not page.bonus_advanced.isChecked() and not page.bonus_candidate_input.text()
    assert "自动关联 · 高置信" in view.row(MAIN).status.text()
    assert calls == [[BONUS], ["/maniax/api/=/product.json"]]
    calls.clear()
    page.back_button.click()
    qapp.processEvents()
    assert page.code_input.text() == MAIN
    assert "自动关联 · 高置信" in view.row(BONUS).status.text()
    assert page.bonus_advanced.isChecked()
    assert page.bonus_candidate_input.text() == "RJ01002233"
    assert saved_scroll > 0
    wait_until(qapp, lambda: scroll.verticalScrollBar().value() == saved_scroll)
    page.forward_button.click()
    qapp.processEvents()
    assert page.code_input.text() == BONUS
    assert calls == []
    view.open_related(MAIN)
    assert "自动关联 · 高置信" in view.row(BONUS).status.text()
    view.open_related(BONUS)
    view.button("更改判断").click()
    qapp.processEvents()
    assert "待确认" in view.row(MAIN).status.text()
    view.button("排除").click()
    qapp.processEvents()
    assert "已排除" in view.row(MAIN).status.text()
    view.button("更改判断").click()
    qapp.processEvents()
    assert "待确认" in view.row(MAIN).status.text()
    view.button("确认匹配").click()
    qapp.processEvents()
    assert "人工确认" in view.row(MAIN).status.text()
    view.open_related(MAIN)
    assert calls == []
    assert "人工确认" in view.row(BONUS).status.text()
    assert page.bonus_search_button.text() == "查找更多特典"
    view.button("更改判断").click()
    qapp.processEvents()
    assert "待确认" in view.row(BONUS).status.text()
    assert page.bonus_search_button.text() == "继续查找更多特典"
    view.open_related(BONUS)
    assert "待确认" in view.row(MAIN).status.text()
    assert calls == []
    view.open_related(MAIN)
    assert calls == []


def test_cancelling_resume_and_reviewing_a_pair_preserve_progress(matched: BonusView, qapp):
    view = matched
    page, calls = view.page, view.calls
    view.button("更改判断").click()
    qapp.processEvents()
    assert "待确认" in view.row(BONUS).status.text()
    calls.clear()
    page.bonus_search_button.click()
    view.wait()
    assert len(calls) == 20
    assert "已核验 1 / 100 个编号" in page.bonus_output.text()
    assert "待核验 99 个" in page.bonus_output.text()
    assert page.bonus_search_button.text() == "继续搜索剩余范围"

    page.bonus_search_button.click()
    assert page.bonus_search_button.text() == "取消搜索"
    assert not page.bonus_range.isEnabled()
    page.bonus_search_button.click()
    assert not page.bonus_search_button.isEnabled()
    view.wait()
    assert "搜索已取消" in page.bonus_output.text()
    assert "已核验 1 / 100 个编号" in page.bonus_output.text()
    assert page.bonus_search_button.isEnabled() and page.bonus_range.isEnabled()
    assert page.bonus_search_button.text() == "继续搜索剩余范围"

    for button in (
        page.bonus_search_button, page.bonus_verify_button,
        view.button("确认匹配"), view.button("排除"),
    ):
        normal = render_button_state(button, QStyle.StateFlag.State_None)
        hover = render_button_state(button, QStyle.StateFlag.State_MouseOver)
        assert hover != normal
        assert render_button_state(button, QStyle.StateFlag.State_Sunken) != hover
        assert render_button_state(button, QStyle.StateFlag.State_HasFocus) != normal
        assert render_button_state(button, QStyle.StateFlag.State_None, enabled=False) != normal

    # A local decision does not discard the user's scan or start another request.
    calls.clear()
    assert page._bonus_result is not None
    scan = page._bonus_result.scan
    assert scan is not None and page.bonus_details_button.isVisible()
    page.activateWindow()
    qapp.processEvents()
    confirm = view.button("确认匹配")
    confirm.setFocus()
    assert confirm.hasFocus()
    QTest.keyClick(confirm, Qt.Key.Key_Space)
    assert view.row(BONUS).heading.hasFocus()
    qapp.processEvents()
    assert page.focusWidget() is view.row(BONUS).heading
    assert page._bonus_result.scan == scan
    assert "人工确认" in view.row(BONUS).status.text()
    assert "已核验 1 / 100 个编号" in page.bonus_output.text()
    assert page.bonus_search_button.text() == "继续搜索剩余范围"
    assert page.bonus_details_button.isVisible()
    view.button("更改判断").click()
    qapp.processEvents()
    assert "待确认" in view.row(BONUS).status.text()
    assert page._bonus_result.scan == scan and calls == []


def test_direct_listing_and_local_review_are_both_visible(matched: BonusView, qapp):
    view = matched
    page, calls = view.page, view.calls
    # Prime the metadata cache as well as the saved match: a range response
    # only lists the work, while opening it resolves its full details.
    calls.clear()
    link = view.row(BONUS).heading
    pos = QPoint(link.fontMetrics().horizontalAdvance("特典　RJ"), link.fontMetrics().height() // 2)
    assert link.anchorAt(pos) == "action"
    QTest.mouseClick(link.viewport(), Qt.MouseButton.LeftButton, pos=pos)
    view.wait()
    assert calls == [[BONUS], ["/maniax/api/=/product.json"]]
    page.back_button.click()
    qapp.processEvents()
    view.button("更改判断").click()
    qapp.processEvents()

    # A later direct observation must coexist with any local judgment.
    calls.clear()
    service = view.lookup.bonus_search()
    (pair,) = service.pairs_for_work(MAIN)
    official = pair.match.model_copy(update={"relation": pair.match.relation.model_copy(update={
        "confidence": Confidence.CONFIRMED, "detection_source": "product_info_ajax",
    })})
    MetadataStore(view.database).save_limited_bonus_matches((official,))
    service.review_match(official, CandidateReviewOutcome.RELATED)
    page.start_lookup()
    view.wait()
    assert "人工确认 · DLsite 标注" in view.row(BONUS).status.text()
    view.button("更改判断").click()
    qapp.processEvents()
    assert "待确认 · DLsite 标注" in view.row(BONUS).status.text()
    view.button("排除").click()
    qapp.processEvents()
    assert "已排除 · DLsite 标注" in view.row(BONUS).status.text()
    view.open_related(BONUS)
    assert "已排除 · DLsite 标注" in view.row(MAIN).status.text()
    assert calls == []
