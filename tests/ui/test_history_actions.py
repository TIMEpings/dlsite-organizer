"""History commands run against the displayed batch, including cross-page selections."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox
from tests.services.test_lookup import FakeProvider
from tests.services.test_undo_service import FailOnceFilesystem
from tests.ui.qt_helpers import wait_for_paths, wait_until
from tests.ui.test_mode_undo_sync import FakeOrganizerLookup

from dlsite_organizer.app.runtime import RuntimeSignals
from dlsite_organizer.domain.rename_execution import (
    RenameTransaction,
    TransactionStatus,
    UndoStatus,
)
from dlsite_organizer.persistence.database import Database
from dlsite_organizer.persistence.rename_journal import TransactionJournal
from dlsite_organizer.services.cover import CoverService
from dlsite_organizer.services.lookup import LookupService
from dlsite_organizer.services.naming import NamingService
from dlsite_organizer.services.organizer import OrganizerService
from dlsite_organizer.services.rename_executor import RenameExecutor
from dlsite_organizer.services.rename_history import RenameHistoryService
from dlsite_organizer.services.undo_service import UndoService
from dlsite_organizer.ui.main_window import MainWindow
from dlsite_organizer.ui.pages import rename_history_page


@pytest.fixture
def history_window(
    qapp: QApplication, tmp_path: Path,
) -> Iterator[tuple[MainWindow, TransactionJournal]]:
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    signals = RuntimeSignals()
    notify = signals.notify_mutation_history_changed
    window = MainWindow(
        LookupService(FakeProvider(), NamingService()),
        CoverService(),
        organizer_service=OrganizerService(FakeOrganizerLookup()),
        rename_executor=RenameExecutor(journal, mutation_history_changed=notify),
        undo_service=UndoService(journal, mutation_history_changed=notify),
        rename_history_service=RenameHistoryService(journal),
        runtime_signals=signals,
    )
    window.show()
    try:
        yield window, journal
    finally:
        wait_until(qapp, lambda: not window.is_busy())
        wait_for_paths(window.rename_history_page)
        window.close()
        database.dispose()


def _rename(window: MainWindow, root: Path, *codes: str) -> RenameTransaction:
    organizer = window.organizer_page
    executor = organizer._execution_service
    assert executor is not None
    paths = tuple(root / f"old {code}" for code in codes)
    for path in paths:
        path.mkdir()
    plans = organizer._organizer_service.preview_paths(root, paths).plans
    result = executor.execute(root, plans, confirmed=True)
    assert result.status is TransactionStatus.COMPLETED and result.transaction is not None
    return result.transaction


def _run_action(qapp: QApplication, window: MainWindow) -> None:
    button = window.rename_history_page.action_button
    assert button.isVisible() and button.isEnabled()
    button.click()
    assert window.is_busy() and not button.isEnabled()
    wait_until(qapp, lambda: not window.is_busy())
    wait_for_paths(window.rename_history_page)


def test_undo_selected_older_batch_then_reapply_as_new_batch(
    history_window: tuple[MainWindow, TransactionJournal],
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    window, journal = history_window
    older = _rename(window, tmp_path, "RJ000001", "RJ000002")
    newer = _rename(window, tmp_path, "RJ000003")
    organizer = window.organizer_page
    other_root = tmp_path / "other"
    (other_root / "old RJ000004").mkdir(parents=True)
    other_preview = organizer._organizer_service.preview(other_root)
    organizer.set_preview(other_preview)
    page = window.rename_history_page
    monkeypatch.setattr(page, "PAGE_SIZE", 1)
    dialogs: list[str] = []
    cancel, accept = QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Yes
    answers = iter((cancel, accept, cancel, accept))

    def respond(dialog: QMessageBox) -> QMessageBox.StandardButton:
        dialogs.append(dialog.detailedText())
        return next(answers)

    monkeypatch.setattr(QMessageBox, "exec", respond)

    window.show_transaction_history(older.transaction_id)
    assert page.transaction_list.currentRow() == -1
    assert page.action_button.text().startswith("撤销本批")
    page.operations_table.selectRow(1)
    page.action_button.click()
    assert all(
        f"{op.target_path.name} → {op.source_path.name}" in dialogs[0] for op in older.operations
    )
    assert newer.operations[0].target_path.name not in dialogs[0]
    assert not window.is_busy()
    assert journal.get_transaction(older.transaction_id) == older
    assert all(op.target_path.is_dir() for op in older.operations)

    _run_action(qapp, window)
    assert all(op.source_path.is_dir() and not op.target_path.exists() for op in older.operations)
    assert page.transaction_id_value.text() == older.transaction_id
    assert page.operations_table.currentIndex().row() == 1
    assert journal.get_transaction(newer.transaction_id) == newer
    assert newer.operations[0].target_path.is_dir()
    assert page.action_button.text().startswith("重新应用")
    assert organizer.state.preview_current and organizer.preview is other_preview

    page.action_button.click()
    assert all(
        f"{op.source_path.name} → {op.target_path.name}" in dialogs[2] for op in older.operations
    )
    assert not window.is_busy()
    assert len(journal.list_transactions(limit=3)) == 2
    assert all(op.source_path.is_dir() for op in older.operations)

    _run_action(qapp, window)
    latest, untouched, original = journal.list_transactions(limit=4)
    assert latest.status is TransactionStatus.COMPLETED
    assert latest.transaction_id not in {older.transaction_id, newer.transaction_id}
    assert untouched.transaction_id == newer.transaction_id
    assert original.transaction_id == older.transaction_id
    assert original.status is TransactionStatus.UNDONE
    assert all(op.target_path.is_dir() and not op.source_path.exists() for op in older.operations)
    assert page.transaction_id_value.text() == latest.transaction_id
    assert page.action_button.text().startswith("撤销本批")
    assert organizer.state.preview_current and organizer.preview is other_preview


def test_changing_batch_while_confirming_does_not_undo_either_batch(
    history_window: tuple[MainWindow, TransactionJournal],
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    window, journal = history_window
    first = _rename(window, tmp_path, "RJ000001")
    second = _rename(window, tmp_path, "RJ000002")
    window.show_transaction_history(first.transaction_id)

    def switch_selection(*_args: object) -> bool:
        window.show_transaction_history(second.transaction_id)
        return True

    monkeypatch.setattr(rename_history_page, "confirm_undo", switch_selection)
    window.rename_history_page.action_button.click()
    assert window.rename_history_page.transaction_id_value.text() == second.transaction_id
    assert not window.is_busy()
    assert journal.get_transaction(first.transaction_id) == first
    assert journal.get_transaction(second.transaction_id) == second


def test_history_undo_conflict_can_be_retried_after_freeing_original_name(
    history_window: tuple[MainWindow, TransactionJournal],
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    window, journal = history_window
    batch = _rename(window, tmp_path, "RJ000001", "RJ000002")
    blocked = batch.operations[1]
    blocked.source_path.mkdir()
    monkeypatch.setattr(rename_history_page, "confirm_undo", lambda *_: True)
    window.show_transaction_history(batch.transaction_id)
    page = window.rename_history_page

    _run_action(qapp, window)
    assert all(op.target_path.is_dir() for op in batch.operations)
    conflicted = journal.get_transaction(batch.transaction_id)
    assert conflicted.operations[1].undo_status is UndoStatus.CONFLICT
    assert page.detail_heading.text() == "撤销受阻"
    assert "1 项冲突 · 1 项未撤销" in page.journal_facts_label.text()
    assert page.operations_model.index(0, 2).data() == "未撤销"
    assert page.operations_model.index(1, 2).data() == "冲突"
    assert page.transaction_id_value.text() == batch.transaction_id
    assert page.operations_table.currentIndex().row() == 1
    assert page.query_status_label.isVisible() and "整批未执行" in page.query_status_label.text()
    assert "占用" in page.undo_error_value.toPlainText()

    blocked.source_path.rmdir()
    _run_action(qapp, window)
    assert journal.get_transaction(batch.transaction_id).status is TransactionStatus.UNDONE
    assert all(op.source_path.is_dir() for op in batch.operations)
    assert not page.undo_error_value.toPlainText()
    assert page.query_status_label.isHidden()


def test_continue_partial_undo_updates_existing_organizer_preview(
    history_window: tuple[MainWindow, TransactionJournal],
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    window, journal = history_window
    batch = _rename(window, tmp_path, "RJ000001", "RJ000002")
    filesystem = FailOnceFilesystem(batch.operations[0].target_path.name)
    partial = UndoService(journal, filesystem=filesystem).undo(batch.transaction_id, confirmed=True)
    assert partial.status is TransactionStatus.UNDO_PARTIAL and partial.success_count == 1
    organizer = window.organizer_page
    organizer.set_preview(organizer._organizer_service.preview(tmp_path))
    monkeypatch.setattr(rename_history_page, "confirm_undo", lambda *_: True)
    window.show_transaction_history(batch.transaction_id)
    assert window.rename_history_page.action_button.text() == "继续撤销（1 项）"

    _run_action(qapp, window)
    assert journal.get_transaction(batch.transaction_id).status is TransactionStatus.UNDONE
    assert organizer.state.preview_current
    assert set(organizer.state.review_scope.values()) == {op.source_path for op in batch.operations}

    monkeypatch.setattr(rename_history_page, "confirm_reapply", lambda *_: True)
    _run_action(qapp, window)
    assert organizer.state.preview_current
    assert set(organizer.state.review_scope.values()) == {op.target_path for op in batch.operations}


def test_unresolved_history_batch_has_no_action(
    history_window: tuple[MainWindow, TransactionJournal], tmp_path: Path,
) -> None:
    window, journal = history_window
    batch = _rename(window, tmp_path, "RJ000001")
    window.show_transaction_history(batch.transaction_id)
    assert window.rename_history_page.action_button.isVisible()

    journal.mark_recovery_required(batch.transaction_id, 1, "interrupted", batch.created_at)
    window.rename_history_page.refresh_history()
    assert window.rename_history_page.action_button.isHidden()
