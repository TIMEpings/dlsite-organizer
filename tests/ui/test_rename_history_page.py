from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication, QHeaderView, QSplitter, QStyleOptionViewItem, QWidget
from tests.ui.qt_helpers import wait_for_paths

from dlsite_organizer.domain.rename_execution import RenameTransaction, TransactionStatus
from dlsite_organizer.persistence.database import Database
from dlsite_organizer.persistence.rename_journal import TransactionJournal
from dlsite_organizer.services.rename_history import RenameHistoryService
from dlsite_organizer.ui.formatting import local_wall_time
from dlsite_organizer.ui.pages.rename_history_page import (
    RenameHistoryPage,
    _format_datetime,
)
from dlsite_organizer.ui.theme import apply_light_theme, light_stylesheet


def _cell_text(page: RenameHistoryPage, table_name: str, row: int, column: int) -> str:
    table = getattr(page, table_name)
    model = table.model() if hasattr(table, "model") else None
    if model is not None:
        return str(model.index(row, column).data())
    item = table.item(row, column)
    assert item is not None
    return item.text()


@pytest.mark.parametrize("recovery_error", [None, "progress journal failed"])
def test_unfinished_undo_shows_recovery_without_rewriting_forward_history(
    qapp: QApplication,
    tmp_path: Path,
    recovery_error: str | None,
) -> None:
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    root = tmp_path / "library"
    root.mkdir()
    target = root / "renamed"
    target.mkdir()
    source = root / "original"
    transaction = journal.create_transaction(root, ((source, target),))
    journal.mark_operation_success(transaction.transaction_id, 1, transaction.created_at)
    journal.mark_transaction_completed(transaction.transaction_id, transaction.created_at)
    journal.begin_undo(transaction.transaction_id, datetime.now(UTC))
    target.rename(source)  # Filesystem mutation happened, but progress is indeterminate.
    if recovery_error:
        journal.mark_undo_recovery_required(
            transaction.transaction_id,
            1,
            recovery_error,
            datetime.now(UTC),
        )
    before = journal.get_transaction(transaction.transaction_id)
    page = RenameHistoryPage(RenameHistoryService(journal))
    try:
        page.refresh_history()
        wait_for_paths(page)
        item = page.transaction_list.item(0)
        assert item is not None
        assert "需要检查" in item.text()
        assert page.detail_heading.text() == "需要检查"
        assert "重命名状态：已完成" in page.recovery_label.text()
        assert "恢复阶段：撤销" in page.recovery_label.text()
        assert "已暂停重命名和撤销" in page.recovery_banner.title_label.text()
        assert not hasattr(page, "observation_section")
        assert _cell_text(page, "operations_table", 0, 1) == "成功"
        assert _cell_text(page, "operations_table", 0, 2) == "未撤销"
        assert "当前：存在 · 目录" in _cell_text(page, "operations_table", 0, 3)
        assert "当前：不存在" in _cell_text(page, "operations_table", 0, 4)
        assert journal.get_transaction(transaction.transaction_id) == before
        assert before.status is TransactionStatus.COMPLETED
        assert source.is_dir()
        assert not target.exists()
    finally:
        page.close()
        database.dispose()


def _visible_transaction_ids(page: RenameHistoryPage) -> list[object]:
    transaction_ids = []
    for index in range(page.transaction_list.count()):
        item = page.transaction_list.item(index)
        assert item is not None
        transaction_ids.append(item.data(page.transaction_list.ID_ROLE))
    return transaction_ids


def _create_completed_transactions(journal: TransactionJournal, root: Path, count: int) -> None:
    for index in range(count):
        transaction = journal.create_transaction(
            root,
            ((root / f"source-{index}", root / f"target-{index}"),),
        )
        journal.mark_operation_success(transaction.transaction_id, 1, transaction.created_at)
        journal.mark_transaction_completed(transaction.transaction_id, transaction.created_at)


def test_successful_history_can_be_opened_without_mutating_files_or_journal(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    root = tmp_path / "library"
    root.mkdir()
    source = root / "source"
    source.mkdir()
    target = root / "target"
    transaction = journal.create_transaction(root, ((source, target),))
    journal.mark_operation_success(transaction.transaction_id, 1, transaction.created_at)
    journal.mark_transaction_completed(transaction.transaction_id, transaction.created_at)
    before = journal.get_transaction(transaction.transaction_id)
    before_entries = sorted(path.name for path in root.iterdir())

    page = RenameHistoryPage(RenameHistoryService(journal))
    page.refresh_history()
    wait_for_paths(page)

    assert page.transaction_list.count() == 1
    item = page.transaction_list.item(0)
    assert item is not None
    assert transaction.transaction_id not in item.text()
    assert "已完成" in item.text()
    list_timestamp = item.text().splitlines()[0]
    assert list_timestamp == local_wall_time(before.created_at)
    assert source.name in item.text().splitlines()
    assert item.toolTip() == f"{source.name} → {target.name}\n{root}"
    assert "(UTC" not in list_timestamp
    assert transaction.transaction_id not in page.detail_heading.text()
    assert page.transaction_id_value.text() == transaction.transaction_id
    assert page.detail_heading.text() == "已完成"
    assert page.journal_facts_label.text() == "1 项成功"
    assert page.created_at_label.text() == local_wall_time(before.created_at)
    assert page.created_at_label.toolTip() == _format_datetime(before.created_at)
    assert page.root_path_value.full_path == str(root)
    assert page.operations_model.rowCount() == 1
    assert _cell_text(page, "operations_table", 0, 1) == "成功"
    assert _cell_text(page, "operations_table", 0, 3).splitlines()[0] == source.name
    assert _cell_text(page, "operations_table", 0, 4).splitlines()[0] == target.name
    assert page.source_path_value.full_path == str(source)
    assert page.target_path_value.full_path == str(target)
    assert not hasattr(page, "observations_table")
    assert "当前：存在 · 目录" in _cell_text(page, "operations_table", 0, 3)
    assert "当前：不存在" in _cell_text(page, "operations_table", 0, 4)
    assert journal.get_transaction(transaction.transaction_id) == before
    assert sorted(path.name for path in root.iterdir()) == before_entries
    assert source.is_dir()
    assert not target.exists()
    page.close()
    database.dispose()


def test_current_path_observation_never_rewrites_a_successful_journal_fact(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    root = tmp_path / "library"
    root.mkdir()
    source = root / "original"
    target = root / "renamed"
    source.mkdir()
    transaction = journal.create_transaction(root, ((source, target),))
    source.rename(target)
    journal.mark_operation_success(transaction.transaction_id, 1, transaction.created_at)
    journal.mark_transaction_completed(transaction.transaction_id, transaction.created_at)
    before = journal.get_transaction(transaction.transaction_id)

    page = RenameHistoryPage(RenameHistoryService(journal))
    page.refresh_history()
    wait_for_paths(page)
    assert page.detail_heading.text() == "已完成"
    assert _cell_text(page, "operations_table", 0, 1) == "成功"
    assert "当前：存在 · 目录" in _cell_text(page, "operations_table", 0, 4)

    target.rename(root / "moved-externally")
    page.refresh_observations()
    wait_for_paths(page)

    assert "当前：不存在" in _cell_text(page, "operations_table", 0, 4)
    assert page.observation_summary.isHidden()
    assert page.detail_heading.text() == "已完成"
    assert _cell_text(page, "operations_table", 0, 1) == "成功"
    assert journal.get_transaction(transaction.transaction_id) == before
    page.close()
    database.dispose()


def test_undone_history_keeps_forward_success_and_current_paths_separate(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    root = tmp_path / "library"
    root.mkdir()
    source = root / "original"
    target = root / "renamed"
    source.mkdir()
    transaction = journal.create_transaction(root, ((source, target),))
    source.rename(target)
    journal.mark_operation_success(transaction.transaction_id, 1, transaction.created_at)
    journal.mark_transaction_completed(transaction.transaction_id, transaction.created_at)
    journal.begin_undo(transaction.transaction_id, datetime.now(UTC))
    target.rename(source)
    journal.mark_undo_success(transaction.transaction_id, 1, datetime.now(UTC))
    journal.mark_transaction_undone(transaction.transaction_id, datetime.now(UTC))
    before = journal.get_transaction(transaction.transaction_id)

    page = RenameHistoryPage(RenameHistoryService(journal))
    page.refresh_history()
    wait_for_paths(page)

    assert before.status is TransactionStatus.UNDONE
    assert before.operations[0].status.value == "success"
    assert before.operations[0].undo_status.value == "success"
    assert page.detail_heading.text() == "已撤销"
    assert "重命名 1 项成功" in page.journal_facts_label.text()
    assert "撤销 1 项成功" in page.journal_facts_label.text()
    assert not page.operations_table.isColumnHidden(2)
    assert _cell_text(page, "operations_table", 0, 2) == "已撤销"
    assert "当前：存在 · 目录" in _cell_text(page, "operations_table", 0, 3)
    assert "当前：不存在" in _cell_text(page, "operations_table", 0, 4)
    assert journal.get_transaction(transaction.transaction_id) == before
    page.close()
    database.dispose()


def test_journal_refresh_preserves_the_selected_transaction_when_a_new_one_arrives(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    root = tmp_path / "library"
    root.mkdir()
    _create_completed_transactions(journal, root, 3)
    page = RenameHistoryPage(RenameHistoryService(journal))
    page.refresh_history()
    page.transaction_list.setCurrentRow(1)
    selected = page._selected_transaction
    assert selected is not None
    selected_id = selected.transaction_id

    _create_completed_transactions(journal, root, 1)
    page.refresh_after_mutation()

    current_item = page.transaction_list.currentItem()
    assert current_item is not None
    assert current_item.data(page.transaction_list.ID_ROLE) == selected_id
    assert page._selected_transaction is not None
    assert page._selected_transaction.transaction_id == selected_id
    first_item = page.transaction_list.item(0)
    assert first_item is not None
    assert first_item.data(page.transaction_list.ID_ROLE) != selected_id
    page.close()
    database.dispose()


def test_empty_history_has_one_intentional_empty_state(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    page = RenameHistoryPage(RenameHistoryService(TransactionJournal(database)))

    page.refresh_history()

    assert page.transaction_list.count() == 0
    assert page.master.isHidden()
    assert "还没有" in page.empty_title.text()
    assert not page.organize_button.isHidden()
    assert page.refresh_button.isEnabled()
    assert page.history_detail.isHidden()
    assert page.transaction_id_value.text() == ""
    assert page.operations_model.rowCount() == 0
    page.close()
    database.dispose()


def test_transaction_detail_heading_has_no_duplicate_status_and_summary_is_tight(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    root = tmp_path / "library"
    root.mkdir()
    transaction = journal.create_transaction(
        root,
        ((root / "source", root / "target"),),
    )
    journal.mark_transaction_completed(transaction.transaction_id, transaction.created_at)

    page = RenameHistoryPage(RenameHistoryService(journal))
    page.resize(960, 760)
    page.show()
    page.refresh_history()
    qapp.processEvents()

    assert page.detail_heading.text() == "已完成"
    assert page.query_status_label.isHidden()
    assert page.journal_facts_label.text().count("已完成") == 0
    assert page.recovery_label.isHidden()
    assert not page.detail_scroll.horizontalScrollBar().isVisible()
    assert page.journal_facts_label.geometry().top() < page.operations_heading.geometry().top()

    page.close()
    database.dispose()


@pytest.mark.usefixtures("geometry_font_environment")
def test_transaction_master_width_is_resizable_and_detail_uses_remaining_space(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    apply_light_theme(qapp)
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    root = tmp_path / "library"
    root.mkdir()
    _create_completed_transactions(journal, root, 3)
    batch = journal.create_transaction(
        root, ((root / "RJ123456", root / "first"), (root / "RJ123457", root / "second"))
    )
    for op in batch.operations:
        journal.mark_operation_success(batch.transaction_id, op.sequence, batch.created_at)
    journal.mark_transaction_completed(batch.transaction_id, batch.created_at)

    page = RenameHistoryPage(RenameHistoryService(journal))
    page.setStyleSheet(light_stylesheet())
    page.resize(900, 760)
    page.show()
    page.refresh_history()
    qapp.processEvents()

    splitter = page.findChild(QSplitter, "renameHistorySplitter")
    master = page.findChild(QWidget, "renameHistoryMaster")
    assert splitter is not None
    assert master is not None
    assert splitter.handleWidth() > 0
    assert master.width() < page.detail_scroll.width()

    # The batch title carries the count. Its location is secondary to the name.
    batches = page.transaction_list
    first_item = batches.find_batch(batch.transaction_id)
    assert first_item is not None
    option = QStyleOptionViewItem()
    option.rect = batches.visualItemRect(first_item)
    option.font = batches.font()
    image = QImage(batches.viewport().size(), QImage.Format.Format_ARGB32)
    with (
        QPainter(image) as painter,
        patch.object(painter, "drawText", wraps=painter.drawText) as draw,
    ):
        batches.itemDelegate().paint(painter, option, batches.indexFromItem(first_item))
    labels = [call.args[-1] for call in draw.call_args_list]
    assert first_item.data(batches.TIME_ROLE) in labels
    assert f"RJ123456 等 {first_item.data(batches.COUNT_ROLE)} 项" in labels
    assert root.name in labels

    assert page.older_button.isHidden()
    assert page.newer_button.isHidden()
    assert page.refresh_button.isVisibleTo(page)

    initial_master_width = master.width()
    initial_detail_width = page.detail_scroll.width()
    page.resize(1100, 760)
    qapp.processEvents()

    assert master.width() == initial_master_width
    assert page.detail_scroll.width() == initial_detail_width + 200
    assert splitter.sizes()[0] == master.width()
    assert splitter.sizes()[1] == page.detail_scroll.width()

    splitter.setSizes([initial_master_width + 40, initial_detail_width + 160])
    qapp.processEvents()
    assert initial_master_width < master.width() < page.detail_scroll.width()

    page.close()
    database.dispose()


def test_long_paths_and_errors_remain_inspectable_without_expanding_rows(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    root = tmp_path / "library"
    root.mkdir()
    long_segment = "deep-folder-segment-" * 18
    source = Path("C:/ready") / long_segment / "RJ01664608" / "final-source-folder"
    target = Path("C:/organized") / long_segment / "RJ01664608" / "final-target-folder"
    short_source = root / "short-source"
    short_target = root / "short-target"
    transaction = journal.create_transaction(
        root,
        ((source, target), (short_source, short_target)),
    )
    long_error = "Windows reported a sharing violation: " + ("details/" * 240)
    journal.record_execution_failure(
        transaction.transaction_id,
        1,
        long_error,
        TransactionStatus.FAILED,
        transaction.created_at,
    )
    before = journal.get_transaction(transaction.transaction_id)

    page = RenameHistoryPage(RenameHistoryService(journal))
    page.resize(1000, 760)
    page.refresh_history()
    qapp.processEvents()

    table = page.operations_table
    assert table.model().rowCount() == 2
    assert table.wordWrap() is False
    assert table.rowHeight(0) == 54
    assert table.rowHeight(1) == table.rowHeight(0)
    assert table.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    source_index = table.model().index(0, 3)
    target_index = table.model().index(0, 4)
    assert source_index.data().splitlines()[0] == before.operations[0].source_path.name
    assert target_index.data().splitlines()[0] == before.operations[0].target_path.name
    assert source_index.data(Qt.ItemDataRole.ToolTipRole) == str(before.operations[0].source_path)
    assert target_index.data(Qt.ItemDataRole.ToolTipRole) == str(before.operations[0].target_path)
    assert page.source_path_value.full_path == str(before.operations[0].source_path)
    assert page.target_path_value.full_path == str(before.operations[0].target_path)
    assert page.execution_error_value.toPlainText() == long_error

    page.copy_source_path_button.click()
    assert qapp.clipboard().text() == str(before.operations[0].source_path)

    table.setCurrentIndex(table.model().index(1, 0))
    assert "操作序号：2" in page.technical_operation_label.text()
    assert page.source_path_value.full_path == str(before.operations[1].source_path)
    assert page.target_path_value.full_path == str(before.operations[1].target_path)
    assert page.execution_error_value.toPlainText() == before.operations[1].error
    assert journal.get_transaction(transaction.transaction_id) == before

    page.close()
    database.dispose()


def test_many_operation_rows_scroll_and_select_in_deterministic_order(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    root = tmp_path / "library"
    root.mkdir()
    operation_count = 80
    transaction = journal.create_transaction(
        root,
        tuple(
            (root / f"source-{index:03}", root / f"target-{index:03}")
            for index in range(operation_count)
        ),
    )
    journal.mark_transaction_completed(transaction.transaction_id, transaction.created_at)

    page = RenameHistoryPage(RenameHistoryService(journal))
    page.resize(1100, 800)
    page.show()
    page.refresh_history()
    qapp.processEvents()

    table = page.operations_table
    assert table.model().rowCount() == operation_count
    assert [_cell_text(page, "operations_table", row, 0) for row in range(3)] == [
        "1",
        "2",
        "3",
    ]
    assert table.verticalScrollBar().maximum() > 0
    table.verticalScrollBar().setValue(table.verticalScrollBar().maximum())
    table.setCurrentIndex(table.model().index(operation_count - 1, 0))
    qapp.processEvents()
    assert _cell_text(page, "operations_table", operation_count - 1, 0) == "80"
    assert "操作序号：80" in page.technical_operation_label.text()
    assert page.source_path_value.full_path.endswith("source-079")
    assert page.target_path_value.full_path.endswith("target-079")

    page.resize(820, 700)
    qapp.processEvents()
    splitter = page.findChild(QSplitter, "renameHistorySplitter")
    assert splitter is not None
    assert all(size > 0 for size in splitter.sizes())
    assert splitter.sizes()[1] > splitter.sizes()[0]

    page.close()
    database.dispose()


def test_operation_selection_readability_and_column_sizing(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    root = tmp_path / "library"
    root.mkdir()
    transaction = journal.create_transaction(
        root,
        ((root / "source-one", root / "target-one"), (root / "source-two", root / "target-two")),
    )

    page = RenameHistoryPage(RenameHistoryService(journal))
    page.resize(1100, 800)
    page.show()
    page.refresh_history()
    qapp.processEvents()
    table = page.operations_table
    table.setCurrentIndex(table.model().index(0, 1))
    qapp.processEvents()

    assert table.selectionBehavior() == table.SelectionBehavior.SelectRows
    assert table.selectionMode() == table.SelectionMode.SingleSelection
    assert [index.row() for index in table.selectionModel().selectedRows()] == [0]

    header = table.horizontalHeader()
    assert header.sectionResizeMode(0) == QHeaderView.ResizeMode.Fixed
    assert header.sectionResizeMode(1) == QHeaderView.ResizeMode.Fixed
    assert header.sectionResizeMode(2) == QHeaderView.ResizeMode.Fixed
    assert header.sectionResizeMode(3) == QHeaderView.ResizeMode.Stretch
    assert header.sectionResizeMode(4) == QHeaderView.ResizeMode.Stretch
    assert table.columnWidth(0) < table.columnWidth(1)
    assert table.columnWidth(1) <= 120
    assert table.columnWidth(2) <= 120

    assert table.isColumnHidden(2)
    assert table.columnWidth(3) > table.columnWidth(1)

    assert page._selected_transaction is not None
    assert page._selected_transaction.transaction_id == transaction.transaction_id
    page.close()
    database.dispose()


def test_technical_details_are_collapsible_and_follow_the_selected_transaction(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    root = tmp_path / "library"
    root.mkdir()
    _create_completed_transactions(journal, root, 2)
    transactions = journal.list_transactions(limit=2)
    newest_id, older_id = (item.transaction_id for item in transactions)

    page = RenameHistoryPage(RenameHistoryService(journal))
    page.refresh_history()

    assert not page.technical_toggle.isChecked()
    assert page.technical_section.isHidden()
    first_item = page.transaction_list.item(0)
    assert first_item is not None
    assert newest_id not in first_item.text()
    page.technical_toggle.click()
    assert not page.technical_section.isHidden()
    assert page.transaction_id_value.text() == newest_id
    assert "原始事务状态：completed" in page.technical_facts_label.text()

    page.transaction_list.setCurrentRow(1)
    assert page.transaction_id_value.text() == older_id
    assert newest_id not in page.technical_facts_label.text()
    assert not page.technical_section.isHidden()
    page.technical_toggle.click()
    assert page.technical_section.isHidden()
    page.close()
    database.dispose()


@pytest.mark.parametrize("operation_count", [10, 100, 1000])
def test_large_transactions_keep_bounded_scrollable_table_views(
    qapp: QApplication,
    tmp_path: Path,
    operation_count: int,
) -> None:
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    root = tmp_path / "library"
    root.mkdir()
    transaction = journal.create_transaction(
        root,
        tuple(
            (root / f"source-{index:04}", root / f"target-{index:04}")
            for index in range(operation_count)
        ),
    )
    journal.mark_transaction_completed(transaction.transaction_id, transaction.created_at)

    page = RenameHistoryPage(RenameHistoryService(journal))
    page.resize(1160, 800)
    page.show()
    widget_count_before = len(page.findChildren(QWidget))
    page.refresh_history()
    qapp.processEvents()

    assert page.operations_model.rowCount() == operation_count
    assert page.operations_table.verticalScrollBar().maximum() > 0
    assert not hasattr(page, "observations_table")
    assert len(page.findChildren(QWidget)) == widget_count_before
    page.close()
    database.dispose()


@pytest.mark.parametrize(
    ("local_offset", "expected_wall_time", "expected"),
    [
        (
            timedelta(hours=8),
            "2026-09-15 20:35:19",
            "2026-09-15 20:35:19 (UTC+08:00)",
        ),
        (
            timedelta(hours=-4),
            "2026-09-15 08:35:19",
            "2026-09-15 08:35:19 (UTC-04:00)",
        ),
        (
            timedelta(hours=5, minutes=30),
            "2026-09-15 18:05:19",
            "2026-09-15 18:05:19 (UTC+05:30)",
        ),
    ],
)
def test_timestamp_formatter_uses_numeric_local_offset_and_keeps_legacy_utc_wall_time(
    local_offset: timedelta,
    expected_wall_time: str,
    expected: str,
) -> None:
    legacy_sqlite_value = datetime(2026, 9, 15, 12, 35, 19)

    result = _format_datetime(legacy_sqlite_value, timezone(local_offset))
    aware_result = _format_datetime(
        legacy_sqlite_value.replace(tzinfo=UTC),
        timezone(local_offset),
    )
    list_result = local_wall_time(legacy_sqlite_value, timezone(local_offset))
    aware_list_result = local_wall_time(
        legacy_sqlite_value.replace(tzinfo=UTC),
        timezone(local_offset),
    )

    assert result == expected
    assert aware_result == expected
    assert list_result == expected_wall_time
    assert aware_list_result == expected_wall_time
    assert "中国标准时间" not in result
    assert "+0800" not in result


def test_unresolved_detail_shows_recovery_facts_and_separate_observations(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    root = tmp_path / "library"
    root.mkdir()
    source_one = root / "source-one"
    target_one = root / "target-one"
    source_two = root / "source-two"
    target_two = root / "target-two"
    source_one.mkdir()
    # A target can exist now without proving it is the originally renamed entry.
    target_one.mkdir()
    target_two.write_text("replacement", encoding="utf-8")
    transaction = journal.create_transaction(
        root,
        ((source_one, target_one), (source_two, target_two)),
    )
    journal.mark_operation_success(transaction.transaction_id, 1, transaction.created_at)
    journal.record_execution_failure(
        transaction.transaction_id,
        2,
        "recorded operation failure",
        TransactionStatus.RECOVERY_REQUIRED,
        transaction.created_at,
    )
    journal.mark_recovery_required(
        transaction.transaction_id,
        2,
        "journal update was interrupted",
        transaction.created_at,
    )
    before = journal.get_transaction(transaction.transaction_id)
    before_entries = sorted((path.name, path.is_dir(), path.is_file()) for path in root.iterdir())

    page = RenameHistoryPage(RenameHistoryService(journal))
    page.refresh_history()
    wait_for_paths(page)

    assert page.transaction_id_value.text() == transaction.transaction_id
    assert page.detail_heading.text() == "需要检查"
    recovery_text = page.recovery_label.text()
    assert "恢复阶段：重命名执行" in recovery_text
    assert "操作序号：2" in recovery_text
    assert "journal update was interrupted" in recovery_text
    assert "已暂停重命名和撤销" in page.recovery_banner.title_label.text()

    assert page.operations_model.rowCount() == 2
    assert _cell_text(page, "operations_table", 0, 1) == "成功"
    assert _cell_text(page, "operations_table", 1, 1) == "失败"
    page.operations_table.setCurrentIndex(page.operations_model.index(1, 0))
    assert page.execution_error_value.toPlainText() == "recorded operation failure"

    assert not hasattr(page, "observation_section")
    assert "当前：存在 · 目录" in _cell_text(page, "operations_table", 0, 3)
    assert "当前：存在 · 目录" in _cell_text(page, "operations_table", 0, 4)
    assert "当前：不存在" in _cell_text(page, "operations_table", 1, 3)
    assert "当前：存在 · 文件" in _cell_text(page, "operations_table", 1, 4)
    assert "不验证目录身份" in page.observe_button.accessibleDescription()
    assert "原目录" not in _cell_text(page, "operations_table", 0, 4)

    assert journal.get_transaction(transaction.transaction_id) == before
    after_entries = sorted((path.name, path.is_dir(), path.is_file()) for path in root.iterdir())
    assert after_entries == before_entries
    page.close()
    database.dispose()


def test_filesystem_observation_failure_does_not_hide_transaction_facts(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    root = tmp_path / "library"
    root.mkdir()
    transaction = journal.create_transaction(root, ((root / "source", root / "target"),))
    journal.mark_recovery_required(
        transaction.transaction_id,
        1,
        "recovery record",
        transaction.created_at,
    )

    def failed_observer(path: Path):
        raise PermissionError(f"denied: {path.name} {'x' * 1000}")

    page = RenameHistoryPage(
        RenameHistoryService(journal, path_observer=failed_observer),
    )
    page.refresh_history()
    wait_for_paths(page)

    assert page.transaction_id_value.text() == transaction.transaction_id
    assert "recovery record" in page.recovery_label.text()
    source_observation = _cell_text(page, "operations_table", 0, 3)
    assert "当前：无法确认" in source_observation
    assert page.source_observation_diagnostic.text().startswith("denied: source")
    assert page.source_observation_diagnostic.text().endswith("…")
    assert len(page.source_observation_diagnostic.text()) < 340
    assert "无法检查" in page.observation_status_banner.title_label.text()
    page.close()
    database.dispose()


@pytest.mark.parametrize(
    (
        "transaction_count",
        "expected_first_page_count",
        "expected_older_page_count",
        "has_third_page",
    ),
    [
        (0, 0, 0, False),
        (1, 1, 0, False),
        (2, 2, 0, False),
        (3, 3, 0, False),
        (4, 3, 1, False),
        (6, 3, 3, False),
        (7, 3, 3, True),
    ],
)
def test_pagination_handles_exact_and_partial_last_pages(
    qapp: QApplication,
    tmp_path: Path,
    transaction_count: int,
    expected_first_page_count: int,
    expected_older_page_count: int,
    has_third_page: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    root = tmp_path / "library"
    root.mkdir()
    _create_completed_transactions(journal, root, transaction_count)

    page = RenameHistoryPage(RenameHistoryService(journal))
    # Exercise each boundary with small real pages. Direct-open covers the full 50 rows.
    monkeypatch.setattr(page, "PAGE_SIZE", 3)
    page.refresh_history()

    assert page.transaction_list.count() == expected_first_page_count
    assert page.transaction_list.count() <= page.PAGE_SIZE
    assert page.older_button.isEnabled() is (transaction_count > page.PAGE_SIZE)
    first_page = journal.list_transactions(limit=page.PAGE_SIZE)
    assert _visible_transaction_ids(page) == [
        transaction.transaction_id for transaction in first_page
    ]
    if transaction_count:
        assert page._selected_transaction is not None
        assert page._selected_transaction.transaction_id == first_page[0].transaction_id
    else:
        assert page._selected_transaction is None
        assert not page.newer_button.isEnabled()

    if transaction_count > page.PAGE_SIZE:
        page.older_button.click()
        assert page.page_label.text().startswith("第 2 页")
        assert page.transaction_list.count() == expected_older_page_count
        assert page.transaction_list.count() <= page.PAGE_SIZE
        older_page = journal.list_transactions(limit=page.PAGE_SIZE, offset=page.PAGE_SIZE)
        assert _visible_transaction_ids(page) == [
            transaction.transaction_id for transaction in older_page
        ]
        assert page.older_button.isEnabled() is has_third_page

        if has_third_page:
            page.older_button.click()
            assert page.page_label.text().startswith("第 3 页")
            assert page.transaction_list.count() == 1
            assert not page.older_button.isEnabled()
            page.newer_button.click()
            assert page.page_label.text().startswith("第 2 页")

        page.newer_button.click()
        assert page.page_label.text().startswith("第 1 页")

        page.older_button.click()
        assert page.page_label.text().startswith("第 2 页")
        assert page._selected_transaction is not None
        preserved_selection = page._selected_transaction.transaction_id
        _create_completed_transactions(journal, root, 1)
        page.refresh_after_mutation()
        assert page.page_label.text().startswith("第 2 页")
        assert page._selected_transaction is not None
        assert page._selected_transaction.transaction_id == preserved_selection
        assert page.transaction_list.count() == min(
            page.PAGE_SIZE, transaction_count + 1 - page.PAGE_SIZE
        )

    page.close()
    database.dispose()


def test_failed_direct_open_clears_the_previously_selected_transaction(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    root = tmp_path / "library"
    root.mkdir()
    journal.create_transaction(root, ((root / "source", root / "target"),))

    class MissingTransactionHistoryService(RenameHistoryService):
        def get_transaction(self, transaction_id: str) -> RenameTransaction:
            if transaction_id == "disappeared-transaction":
                raise RuntimeError("transaction no longer exists")
            return super().get_transaction(transaction_id)

    page = RenameHistoryPage(MissingTransactionHistoryService(journal))
    page.refresh_history()

    page.open_transaction("disappeared-transaction")

    assert page.history_detail.isHidden()
    assert not page.empty_state.isHidden()
    assert not page.detail_heading.text()
    assert page.transaction_id_value.text() == "disappeared-transaction"
    assert "transaction no longer exists" in page.empty_description.text()
    assert page.journal_facts_label.text() == ""
    assert page.operations_model.rowCount() == 0
    assert page._selected_transaction is None
    page.close()
    database.dispose()


def test_direct_open_outside_first_page_does_not_add_an_extra_page_row(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    root = tmp_path / "library"
    root.mkdir()
    unresolved = journal.create_transaction(
        root,
        ((root / "unresolved-source", root / "unresolved-target"),),
    )
    journal.mark_operation_success(unresolved.transaction_id, 1, unresolved.created_at)
    journal.mark_transaction_completed(unresolved.transaction_id, unresolved.created_at)
    _create_completed_transactions(journal, root, 50)
    journal.mark_recovery_required(
        unresolved.transaction_id,
        1,
        "needs inspection",
        unresolved.created_at,
    )

    page = RenameHistoryPage(RenameHistoryService(journal))
    page.refresh_history()
    assert page.transaction_list.count() == 50
    assert page._selected_transaction is not None
    assert page._selected_transaction.transaction_id != unresolved.transaction_id

    page.open_transaction(unresolved.transaction_id)

    assert page.transaction_list.count() == 50
    assert page.transaction_list.currentRow() == -1
    assert page.detail_heading.text() == "需要检查"
    assert page._selected_transaction is not None
    assert page._selected_transaction.transaction_id == unresolved.transaction_id
    page.close()
    database.dispose()
