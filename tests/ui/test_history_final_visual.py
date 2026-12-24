"""Check the live history surface at the supported compact and standard sizes."""

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from tests.ui.qt_helpers import wait_for_paths

from dlsite_organizer.persistence.database import Database
from dlsite_organizer.persistence.rename_journal import TransactionJournal
from dlsite_organizer.services.rename_history import RenameHistoryService
from dlsite_organizer.ui.pages.rename_history_page import RenameHistoryPage


@pytest.mark.parametrize(("width", "height"), [(776, 600), (976, 760)])
def test_visible_history_fits_and_refresh_preserves_selection(qapp, tmp_path: Path, width, height):
    db = Database(tmp_path / "journal.sqlite3")
    db.initialize()
    journal = TransactionJournal(db)
    root = tmp_path / ("长目录" * 20)
    root.mkdir()
    transaction = journal.create_transaction(
        root, tuple((root / f"source-{i}", root / f"target-{i}") for i in range(8))
    )
    for operation in transaction.operations:
        journal.mark_operation_success(
            transaction.transaction_id, operation.sequence, transaction.created_at
        )
    journal.mark_transaction_completed(transaction.transaction_id, transaction.created_at)
    page = RenameHistoryPage(RenameHistoryService(journal))
    try:
        page.resize(width, height)
        page.refresh_history()
        page.show()
        page.activateWindow()
        wait_for_paths(page)
        table = page.operations_table
        table.selectRow(2)
        table.setFocus()
        qapp.processEvents()
        assert page.width() == width
        assert page.detail_scroll.horizontalScrollBar().maximum() == 0
        assert table.horizontalScrollBar().maximum() == 0
        assert table.columnWidth(3) > 90
        assert table.columnWidth(4) > 90
        assert page.source_path_value.toolTip() == str(root / "source-2")
        assert page.detail_scroll.verticalScrollBar().maximum() == 0

        assert "不存在" in table.model().index(2, 4).data()
        (root / "target-2").mkdir()
        QTest.keyClick(table, Qt.Key.Key_F5)
        wait_for_paths(page)
        assert table.currentIndex().row() == 2
        assert "存在 · 目录" in table.model().index(2, 4).data()
        assert table.model().index(2, 1).data() == "成功"
    finally:
        page.close()
        db.dispose()
