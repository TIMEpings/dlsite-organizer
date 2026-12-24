"""Copying the exact name and selecting pieces of it through the lookup page."""

from collections.abc import Iterator

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QScrollArea
from tests.services.test_lookup import FakeProvider
from tests.ui.qt_helpers import wait_until

from dlsite_organizer.domain.work import Work
from dlsite_organizer.services.cover import CoverService
from dlsite_organizer.services.lookup import LookupFreshness, LookupResult, LookupService
from dlsite_organizer.services.naming import NamingService
from dlsite_organizer.ui.pages.lookup_page import LookupPage
from dlsite_organizer.ui.theme import light_stylesheet


@pytest.fixture
def copy_page(qapp: QApplication) -> Iterator[LookupPage]:
    page = LookupPage(LookupService(FakeProvider(), NamingService()), CoverService())
    try:
        yield page
    finally:
        page.close()


@pytest.fixture
def quick_click(copy_page: LookupPage) -> LookupPage:
    # Keep the real Qt event sequence but shorten the double-click window for
    # cases where the clipboard must stay unchanged after the window expires.
    timer = copy_page.name_output._single_click_timer
    assert timer.interval() == QApplication.doubleClickInterval()
    timer.setInterval(40)
    return copy_page


def _wait_past_click(page: LookupPage) -> None:
    timer = page.name_output._single_click_timer
    assert not timer.isActive()
    QTest.qWait(timer.interval() + 20)


def _show_name(page: LookupPage, name: str, code: str = "RJ00000001") -> None:
    page._show_result(LookupResult(work=Work(workno=code, title="标题"), formatted_name=name))
    page.show()
    QApplication.processEvents()


def test_copy_acknowledgement_does_not_replace_freshness(qapp, copy_page):
    page = copy_page
    page._show_result(
        LookupResult(
            work=Work(workno="RJ01609020", title="标题"),
            formatted_name="[RJ01609020] 标题",
            freshness=LookupFreshness.CACHE_STALE_FALLBACK,
        )
    )

    page.show()
    page.name_output.setFocus()
    page._copy_feedback_timer.setInterval(20)
    page.copy_name()
    icon = page.name_output.copy_button
    assert icon.accessibleName() == "已复制"
    assert page.freshness_label.text() == "旧缓存"
    assert page.copy_feedback.text() == "已复制"
    assert QApplication.clipboard().text() == "[RJ01609020] 标题"
    wait_until(qapp, lambda: page.copy_feedback.text() == "")
    page.name_output.clearFocus()
    assert icon.isVisible() and icon.accessibleName() == "复制完整名称"
    assert page.freshness_label.text() == "旧缓存"


def test_formatted_name_enter_activates_complete_copy(copy_page):
    expected = "[RJ00000001] [complete] 名称/完整"
    _show_name(copy_page, expected)
    copy_page.name_output.setFocus()
    QTest.keyClick(copy_page.name_output, Qt.Key.Key_Return)
    assert QApplication.clipboard().text() == expected
    assert copy_page.copy_feedback.text() == "已复制"


@pytest.mark.parametrize(("width", "height"), [(960, 640), (1160, 800), (1540, 900)])
def test_formatted_name_is_focusable_copy_target_and_wraps(
    qapp: QApplication, copy_page: LookupPage, width: int, height: int
) -> None:
    formatted_name = "[RJ01609020][测试社团]" + "静かな夜の物語与中文故事" * 90
    page = copy_page
    page.setStyleSheet(light_stylesheet())
    page.resize(width, height)
    page._show_result(
        LookupResult(
            work=Work(workno="RJ01609020", title="静かな夜の物語", maker_name="测试社团"),
            formatted_name=formatted_name,
        )
    )
    page.show()
    qapp.processEvents()

    heading = next(
        label
        for label in page.name_section.findChildren(QLabel)
        if label.text() == "文件夹名称"
    )
    heading_right = heading.mapTo(page.name_section, heading.rect().topRight()).x()
    content_width = page.name_section.width()

    assert heading_right < content_width
    assert page.name_output.toPlainText() == formatted_name
    assert not page.name_output.horizontalScrollBar().maximum()
    assert not page.name_output.verticalScrollBar().maximum()
    assert page.name_output.document().size().height() > page.name_output.fontMetrics().height()
    assert page.name_output.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByKeyboard
    assert page.name_output.focusPolicy() != Qt.FocusPolicy.NoFocus
    page.name_output.setFocus()
    qapp.processEvents()
    icon = page.name_output.copy_button
    assert icon.isVisible()
    assert icon.geometry().right() < page.name_output.width()
    assert page.name_output.viewport().geometry().right() < icon.geometry().left()
    QTest.keyClick(page.name_output, Qt.Key.Key_Space)
    assert QApplication.clipboard().text() == formatted_name
    assert page.copy_feedback.text() == "已复制"
    assert page.freshness_label.text() == "实时"

    scroll = page.findChild(QScrollArea)
    assert scroll is not None
    assert scroll.horizontalScrollBar().maximum() == 0


def test_formatted_name_single_click_copies_exact_authoritative_value_once(qapp, copy_page):
    page = copy_page
    expected = "[RJ00000001]  复制\u00a0原文 " + "完整格式化名称/" * 12
    _show_name(page, expected)
    timer = page.name_output._single_click_timer
    assert timer.interval() == QApplication.doubleClickInterval()
    copies: list[str] = []
    clipboard = QApplication.clipboard()
    connection = clipboard.dataChanged.connect(lambda: copies.append(clipboard.text()))
    try:
        QTest.mouseClick(page.name_output.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(20, 8))
        assert timer.isActive() and not copies
        wait_until(qapp, lambda: bool(copies), timeout_seconds=timer.interval() / 1000 + 2)
        assert not timer.isActive()
        assert copies == [expected]
        assert clipboard.text() == expected
        assert page.copy_feedback.text() == "已复制"
    finally:
        clipboard.dataChanged.disconnect(connection)


def test_formatted_name_drag_and_double_click_selection_do_not_copy_whole_value(quick_click):
    page = quick_click
    expected = "[RJ00000001] selection should survive"
    _show_name(page, expected)
    clipboard = QApplication.clipboard()
    clipboard.setText("sentinel")
    y = page.name_output.viewport().height() // 2
    start = QPoint(4, y)
    end = QPoint(100, y)
    QTest.mousePress(page.name_output.viewport(), Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(page.name_output.viewport(), end, delay=50)
    QTest.mouseRelease(page.name_output.viewport(), Qt.MouseButton.LeftButton, pos=end)
    _wait_past_click(page)
    assert clipboard.text() == "sentinel"
    assert page.name_output.textCursor().hasSelection()

    page.name_output.setTextCursor(page.name_output.cursorForPosition(start))
    target = QPoint(10, y)
    QTest.mouseClick(page.name_output.viewport(), Qt.MouseButton.LeftButton, pos=target)
    assert page.name_output._single_click_timer.isActive()
    QTest.mouseDClick(page.name_output.viewport(), Qt.MouseButton.LeftButton, pos=target)
    _wait_past_click(page)
    assert clipboard.text() == "sentinel"
    assert page.name_output.textCursor().hasSelection()
    assert page.name_output.textCursor().selectedText() != expected
    QTest.keyClick(page.name_output, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    assert clipboard.text() == page.name_output.textCursor().selectedText()

    clipboard.setText("right click sentinel")
    QTest.mouseClick(
        page.name_output.viewport(),
        Qt.MouseButton.RightButton,
        pos=QPoint(20, page.name_output.viewport().height() // 2),
    )
    assert clipboard.text() == "right click sentinel"


def test_keyboard_selection_overrides_pending_whole_name_copy(quick_click: LookupPage) -> None:
    page = quick_click
    _show_name(page, "selected text")
    field = page.name_output
    QTest.mouseClick(field.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(4, 8))
    assert field._single_click_timer.isActive()
    QTest.keyClick(field, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
    selected = field.textCursor().selectedText()
    assert len(selected) == 1
    QTest.keyClick(field, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    _wait_past_click(page)
    assert QApplication.clipboard().text() == selected
    assert page.copy_feedback.text() == ""


def test_formatted_name_does_not_copy_while_empty_or_after_query_failure(quick_click):
    page = quick_click
    QApplication.clipboard().setText("sentinel")
    page.show()
    QTest.mouseClick(page.name_output.viewport(), Qt.MouseButton.LeftButton)
    _wait_past_click(page)
    assert QApplication.clipboard().text() == "sentinel"

    _show_name(page, "fresh name")
    page._clear_result()
    QTest.mouseClick(page.name_output.viewport(), Qt.MouseButton.LeftButton)
    _wait_past_click(page)
    assert QApplication.clipboard().text() == "sentinel"


def test_pending_single_click_never_copies_a_replaced_result(quick_click):
    page = quick_click
    _show_name(page, "first result")
    QApplication.clipboard().setText("sentinel")
    QTest.mouseClick(page.name_output.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(20, 8))
    assert page.name_output._single_click_timer.isActive()
    _show_name(page, "second result", "RJ00000002")
    _wait_past_click(page)
    assert QApplication.clipboard().text() == "sentinel"
    assert page.copy_feedback.text() == ""


def test_formatted_name_button_copies_immediately_without_taking_focus(qapp, copy_page):
    page = copy_page
    expected = "[RJ00000001] contextual copy"
    _show_name(page, expected)
    icon = page.name_output.copy_button
    assert icon.isVisible()
    assert icon.focusPolicy() == Qt.FocusPolicy.NoFocus
    page.name_output.setFocus()
    qapp.processEvents()
    QTest.mouseClick(icon, Qt.MouseButton.LeftButton)
    assert qapp.focusWidget() is page.name_output
    assert QApplication.clipboard().text() == expected
    assert icon.accessibleName() == "已复制"
    assert page.freshness_label.text() == "实时"


def test_result_replacement_clears_copy_acknowledgement(qapp, copy_page):
    page = copy_page
    _show_name(page, "first name")
    page.name_output.setFocus()
    page.copy_name()
    assert page.name_output.copy_button.accessibleName() == "已复制"

    _show_name(page, "second name", "RJ00000002")
    assert page.name_output.copy_button.accessibleName() == "复制完整名称"
    assert page.copy_feedback.text() == ""
    QApplication.clipboard().setText("sentinel")
    assert not page._copy_feedback_timer.isActive()
    qapp.processEvents()
    assert QApplication.clipboard().text() == "sentinel"
    assert page.name_output.copy_button.accessibleName() == "复制完整名称"
    assert page.freshness_label.text() == "实时"
