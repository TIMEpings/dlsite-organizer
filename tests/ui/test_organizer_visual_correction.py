"""Organizer layout, table interaction and keyboard regression tests."""

from dataclasses import replace

import pytest
from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QMessageBox, QStyle, QStyleOptionViewItem
from tests.ui.organizer_fixtures import FakeLookupService, synthetic_preview
from tests.ui.qt_helpers import wait_for_scan_idle

from dlsite_organizer.domain.organizer import RenamePlanStatus
from dlsite_organizer.persistence.database import Database
from dlsite_organizer.persistence.rename_journal import TransactionJournal
from dlsite_organizer.services.organizer import OrganizerService
from dlsite_organizer.services.rename_executor import RenameExecutor
from dlsite_organizer.ui.delegates.organizer_delegates import (
    OrganizerCheckDelegate,
    OrganizerStatusDelegate,
)
from dlsite_organizer.ui.pages.organizer_page import OrganizerPage
from dlsite_organizer.ui.state.organizer_state import BusyOperation
from dlsite_organizer.ui.widgets.organizer_review import OrganizerPathDisplay


def settle(app):
    # Layout, viewport, scrollbar visibility and its final one-shot are separate
    # posted events. Drain those bounded phases without requiring a manual resize.
    for _ in range(6):
        app.processEvents()


def assert_fills_viewport(page):
    assert abs(sum(page.table.columnWidth(i) for i in range(5))
               - page.table.viewport().width()) <= 2


@pytest.mark.parametrize("count", [7, 1000, 5000])
def test_first_hidden_preview_fills_without_page_resize(qapp, tmp_path, count):
    page = OrganizerPage(OrganizerService(FakeLookupService()))
    page.resize(1160, 800)
    page.show()
    try:
        settle(qapp)
        assert page.table.isHidden()
        original_size = page.size()
        preview = synthetic_preview(tmp_path, count)
        page.set_preview(preview)
        settle(qapp)
        assert page.size() == original_size
        assert_fills_viewport(page)
        for size in [(980, 650), (1400, 900), (1160, 800)]:
            page.resize(*size)
            settle(qapp)
            assert_fills_viewport(page)
        page.detail_toggle.setChecked(False)
        settle(qapp)
        assert_fills_viewport(page)
        page.preview_model.append_preview(synthetic_preview(tmp_path, count + 2))
        settle(qapp)
        assert_fills_viewport(page)
        page.set_preview(preview)
        settle(qapp)
        assert_fills_viewport(page)
    finally:
        page.close()


@pytest.mark.usefixtures("geometry_font_environment")
def test_preview_gives_more_space_to_longer_names_without_horizontal_scrolling(qapp, tmp_path):
    from dlsite_organizer.ui.theme import apply_light_theme

    apply_light_theme(qapp)
    page = OrganizerPage(OrganizerService(FakeLookupService()))
    page.resize(976, 760)
    page.show()
    preview = synthetic_preview(tmp_path, 1)
    short = "RJ01234567"
    long = "[RJ01234567][雨音レコード]海辺の図書室・夏の便り"
    try:
        for old, new in ((short, long), (long, short), (long * 3, long * 4)):
            plan = replace(preview.plans[0], current_name=old, proposed_name=new)
            page.set_preview(replace(preview, plans=(plan,)))
            settle(qapp)
            assert_fills_viewport(page)
            assert page.table.horizontalScrollBar().maximum() == 0
            for index, name in enumerate((old, new), start=3):
                width = page.table.columnWidth(index)
                metrics = page.table.fontMetrics()
                assert width > metrics.horizontalAdvance(short)
                if short in (old, new):
                    assert width >= metrics.horizontalAdvance(name) + 16
    finally:
        page.close()


def test_compact_table_reserves_only_the_width_needed_by_visible_statuses(qapp, tmp_path):
    page = OrganizerPage(OrganizerService(FakeLookupService()))
    preview = synthetic_preview(tmp_path, 50)
    page.resize(704, 524)
    page.set_preview(preview)
    page.show()
    try:
        settle(qapp)
        status_width = page.table.columnWidth(1)
        name_width = page.table.columnWidth(4)
        # A longer label beyond the initial viewport must still be readable.
        ambiguous = replace(preview.plans[-1], status=RenamePlanStatus.AMBIGUOUS_CODE)
        page.set_preview(replace(preview, plans=(*preview.plans[:-1], ambiguous)))
        settle(qapp)
        longest = page.preview_model.status_label(49)
        assert page.table.columnWidth(1) >= page.table.fontMetrics().horizontalAdvance(longest) + 36
        assert page.table.columnWidth(1) > status_width
        assert page.table.columnWidth(4) < name_width
        assert_fills_viewport(page)
        assert page.table.horizontalScrollBar().maximum() == 0
    finally:
        page.close()


def test_fresh_first_worker_scan_without_resize_and_second_scan(qapp, tmp_path):
    for code in ("RJ000001", "RJ000002", "RJ000003"):
        (tmp_path / f"old {code}").mkdir()
    page = OrganizerPage(OrganizerService(FakeLookupService()))
    page.resize(1160, 800)
    page.show()
    try:
        settle(qapp)
        original_size = page.size()
        page.set_root_path(tmp_path)
        page.scan_button.click()
        wait_for_scan_idle(qapp, page)
        settle(qapp)
        assert page.size() == original_size
        assert_fills_viewport(page)
        first_widths = [page.table.columnWidth(i) for i in range(5)]
        page.scan_button.click()
        wait_for_scan_idle(qapp, page)
        settle(qapp)
        assert first_widths == [page.table.columnWidth(i) for i in range(5)]
    finally:
        wait_for_scan_idle(qapp, page)
        page.close()


@pytest.mark.parametrize("blocked", [None, "stale", "busy", "non-ready"])
def test_checkboxes_stay_centered_and_reflect_editability(qapp, tmp_path, blocked):
    page = OrganizerPage(OrganizerService(FakeLookupService()))
    preview = synthetic_preview(tmp_path, 2)
    page.set_preview(preview)
    page.preview_model.setData(
        page.preview_model.index(0, 0), Qt.CheckState.Unchecked, Qt.ItemDataRole.CheckStateRole,
    )
    assert not page.state.checked(0) and page.state.checked(1)
    if blocked == "stale":
        page.invalidate_preview()
    elif blocked == "busy":
        page.state.busy = BusyOperation.SCAN
        page._set_loading(True)
    elif blocked == "non-ready":
        plans = tuple(replace(plan, status=RenamePlanStatus.CONFLICT) for plan in preview.plans)
        page.set_preview(replace(preview, plans=plans))
    page.resize(1160, 800)
    page.show()
    try:
        settle(qapp)
        delegate = page.table.itemDelegateForColumn(0)
        assert isinstance(delegate, OrganizerCheckDelegate)
        for row in range(2):
            index = page.preview_model.index(row, 0)
            option = QStyleOptionViewItem()
            option.initFrom(page.table)
            option.rect = page.table.visualRect(index)
            rect = delegate.indicator_rect(option)
            assert rect.center() == option.rect.center()
            assert option.rect.contains(rect.adjusted(-3, -3, 3, 3))
            checked, editable = delegate.check_projection(index, option)
            assert checked == page.state.checked(row) == (row == 1 and blocked != "non-ready")
            assert editable == (blocked is None)
        assert not page.table.viewport().grab().isNull()
    finally:
        page.state.finish_operation()
        page.close()


def test_check_click_space_enter_and_highlight_are_independent(qapp, tmp_path):
    page = OrganizerPage(OrganizerService(FakeLookupService()))
    page.set_preview(synthetic_preview(tmp_path, 2))
    page.resize(1160, 800)
    page.show()
    try:
        settle(qapp)
        index = page.preview_model.index(0, 0)
        page.table.setCurrentIndex(index)
        page.table.setFocus()
        QTest.keyClick(page.table, Qt.Key.Key_Space)
        assert not page.state.checked(0) and page.state.checked(1)
        assert page.state.highlighted_keys == frozenset({page.state.row_keys[0]})
        assert page.remove_button.isEnabled() and "1" in page.remove_button.text()
        assert page.execute_button.text() == "执行重命名（1 项）"
        revision = page.state.preview_revision
        QTest.keyClick(page.table, Qt.Key.Key_Return)
        assert page.state.preview_revision == revision and not page.is_busy()
        # Selection changes never turn a check on; current can be unselected.
        page.table.selectionModel().clearSelection()
        page.table.selectionModel().setCurrentIndex(
            index, QItemSelectionModel.SelectionFlag.NoUpdate
        )
        assert not page.state.highlighted_keys and page.state.checked(1)
        option = QStyleOptionViewItem()
        option.initFrom(page.table)
        option.rect = page.table.visualRect(index)
        option.state |= QStyle.StateFlag.State_HasFocus
        QTest.mouseClick(page.table.viewport(), Qt.MouseButton.LeftButton,
                         pos=OrganizerCheckDelegate.indicator_rect(option).center())
        assert page.state.checked(0)
        settle(qapp)
        assert_fills_viewport(page)
    finally:
        page.close()


def test_issue_navigation_keeps_names_and_checks_and_shows_the_reason(qapp, tmp_path):
    page = OrganizerPage(OrganizerService(FakeLookupService()))
    preview = synthetic_preview(tmp_path, 1000)
    plans = list(preview.plans)
    plans[61] = replace(plans[61], warnings=("保留了原有括号",))
    plans[986] = replace(plans[986], status=RenamePlanStatus.CONFLICT, error="目标已存在")
    page.resize(760, 600)
    page.set_preview(replace(preview, plans=tuple(plans)))
    page.show()
    page.activateWindow()
    try:
        settle(qapp)
        assert page.issue_button.isVisible() and not page.detail_toggle.isChecked()
        page.search.input.setText("old-")
        checked = page.selected_ready_plans()
        QTest.mouseClick(page.issue_button, Qt.MouseButton.LeftButton)
        settle(qapp)
        assert page.table.currentIndex().row() == 61
        assert page.table.viewport().rect().contains(page.table.visualRect(
            page.preview_model.index(61, 1)
        ))
        assert page.detail_diagnostics.isVisible()
        assert page.detail_diagnostics.toPlainText() == "保留了原有括号"
        assert page.search.counter.text() == "62 / 1000"
        QTest.keyClick(page.issue_button, Qt.Key.Key_F8)
        settle(qapp)
        assert page.table.currentIndex().row() == 986
        assert page.detail_diagnostics.toPlainText() == "目标已存在"
        assert page.table.viewport().rect().contains(page.table.visualRect(
            page.preview_model.index(986, 1)
        ))
        QTest.keyClick(page.issue_button, Qt.Key.Key_F8)
        assert page.table.currentIndex().row() == 61
        QTest.keyClick(page.issue_button, Qt.Key.Key_F8, Qt.KeyboardModifier.ShiftModifier)
        assert page.table.currentIndex().row() == 986
        assert [index.row() for index in page.table.selectionModel().selectedRows()] == [986]
        QTest.keyClick(page.issue_button, Qt.Key.Key_F3)
        assert page.table.currentIndex().row() == 987
        assert not page.detail_diagnostics.isVisible()
        assert page.selected_ready_plans() == checked
        assert page.state.plans == tuple(plans)

        page.set_preview(preview)
        assert not page.issue_button.isVisible()
        page.table.selectRow(415)
        QTest.keyClick(page.table, Qt.Key.Key_F8)
        assert page.table.currentIndex().row() == 415

        page.set_preview(replace(preview, plans=(plans[986],)))
        assert not page.bulk_menu_button.isEnabled()
        assert page.issue_button.isEnabled()
        QTest.mouseClick(page.issue_button, Qt.MouseButton.LeftButton)
        assert page.table.currentIndex().row() == 0
        assert page.detail_diagnostics.toPlainText() == "目标已存在"
    finally:
        page.close()


def test_status_tooltips_and_details_follow_selection_across_warnings(qapp, tmp_path):
    page = OrganizerPage(OrganizerService(FakeLookupService()))
    preview = synthetic_preview(tmp_path, 2 * len(RenamePlanStatus))
    normal = {RenamePlanStatus.READY, RenamePlanStatus.UNCHANGED}
    plans = tuple(
        replace(
            preview.plans[index * 2 + int(warn)],
            status=status,
            warnings=("独立警告",) if warn else (),
            error=None if status in normal else "真实阻止原因",
        )
        for index, status in enumerate(RenamePlanStatus)
        for warn in (False, True)
    )
    page.set_preview(replace(preview, plans=plans))
    try:
        for row, plan in enumerate(plans):
            mark, _ = OrganizerStatusDelegate._mark(plan)
            assert mark == (plan.status.value if plan.status in normal else "blocked")
            assert OrganizerStatusDelegate.additional_warning_marker(plan) == (
                plan.status is RenamePlanStatus.READY and bool(plan.warnings)
            )
            index = page.preview_model.index(row, 1)
            tip = index.data(Qt.ItemDataRole.ToolTipRole)
            if not plan.warnings and plan.status in normal:
                assert tip is None
            else:
                assert tip and ("独立警告" if plan.status in normal else "真实阻止原因") in tip
                assert all(filler not in tip for filler in ("悬停查看", "点击查看"))
            page.table.setCurrentIndex(index)
            assert ("独立警告" in page.detail_diagnostics.toPlainText()) == bool(plan.warnings)
            assert page.state.plans[row] is plan
    finally:
        page.close()


def test_context_paths_keep_full_selection_and_copy_without_global_widget_changes(qapp, tmp_path):
    page = OrganizerPage(OrganizerService(FakeLookupService()))
    root = tmp_path / ("作品库" * 40)
    preview = synthetic_preview(root, 2)
    page.set_preview(preview)
    page.table.setCurrentIndex(page.preview_model.index(0, 0))
    page.set_root_path(tmp_path / "next-scan")
    page.resize(1160, 900)
    page.show()
    page.activateWindow()
    settle(qapp)
    page.detail_toggle.setChecked(True)
    previous_clipboard = qapp.clipboard().text()
    try:
        assert page.state.committed_preview_root == root
        assert not hasattr(page, "preview_root_name")
        assert page.preview_root_display.text() == str(root)
        assert page.root_input.text() != page.preview_root_display.text()
        for display in (
            page.preview_root_display, page.detail_source_path, page.detail_target_path,
        ):
            assert isinstance(display, OrganizerPathDisplay)
            assert display.path_input.isReadOnly() and not display.path_input.hasFrame()
            display.path_input.setFocus()
            settle(qapp)
            display.path_input.selectAll()
            QTest.keyClick(display.path_input, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
            assert qapp.clipboard().text() == display.text()
            if display.copy_button is not None:
                display.copy_button.click()
                assert qapp.clipboard().text() == display.text()
        assert page.detail_diagnostics.isHidden()
        assert page.detail_diagnostics.document().documentMargin() == 0
    finally:
        qapp.clipboard().setText(previous_clipboard)
        page.close()


def test_compact_layout_preserves_table_actions_and_summary_data(qapp, tmp_path):
    page = OrganizerPage(OrganizerService(FakeLookupService()))
    preview = synthetic_preview(tmp_path, 8)
    page.resize(1160, 900)
    page.set_preview(preview)
    page.show()
    try:
        settle(qapp)
        assert not page._compact_layout and page.detail_toggle.isChecked()
        page.detail_toggle.setChecked(False)
        page.detail_toggle.setChecked(True)
        page.resize(760, 640)
        settle(qapp)
        assert page._compact_layout and not page.detail_toggle.isChecked()
        assert page.table.viewport().height() >= 180
        assert not page.table.geometry().intersects(page.footer.geometry())
        assert not page.action_hint_label.wordWrap()
        assert page.execute_button.isVisible()
        assert page.remove_button.property("visualRole") == "quiet"
        assert page.undo_button.property("visualRole") == "quiet"
        assert_fills_viewport(page)
        summary = page.summary_label
        summary.set_counts(1000, 500, 400, 100, 100, 3)
        assert [kind for kind, _, _ in summary.visible_items()][:4] == [
            "", "ready", "blocked", "warning",
        ]
        assert summary.toolTip() == summary.text()
        assert "无需重命名 100" in summary.accessibleDescription()
        assert "扫描跳过 3" in summary.accessibleDescription()
        # Users can still expand details in compact mode without a periodic timer collapsing it.
        page.detail_toggle.setChecked(True)
        settle(qapp)
        assert page.detail_toggle.isChecked()
        assert not page._column_layout_timer.isActive()
    finally:
        page.close()


def test_enter_never_activates_enabled_execute_button(qapp, tmp_path, monkeypatch):
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    page = OrganizerPage(OrganizerService(FakeLookupService()),
                         execution_service=RenameExecutor(TransactionJournal(database)))
    confirmations = []
    monkeypatch.setattr(QMessageBox, "exec", lambda *args: (
        confirmations.append(args) or QMessageBox.StandardButton.No
    ))
    page.set_preview(synthetic_preview(tmp_path, 2))
    page.resize(1160, 800)
    page.show()
    try:
        settle(qapp)
        assert page.execute_button.isEnabled()
        clicked = QSignalSpy(page.execute_button.clicked)
        page.table.setCurrentIndex(page.preview_model.index(0, 0))
        page.table.setFocus()
        QTest.keyClick(page.table, Qt.Key.Key_Return)
        QTest.keyClick(page.table, Qt.Key.Key_Enter)
        assert clicked.count() == 0 and not confirmations
        assert not page.is_busy() and page.state.checked_ready_count == 2
    finally:
        page.close()
        database.dispose()
