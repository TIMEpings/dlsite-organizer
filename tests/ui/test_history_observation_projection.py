"""History rows project durable operation facts beside matching live observations."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event, get_ident
from unittest.mock import patch

from tests.ui.qt_helpers import wait_for_paths

from dlsite_organizer.domain.rename_execution import TransactionStatus
from dlsite_organizer.persistence.database import Database
from dlsite_organizer.persistence.rename_journal import TransactionJournal
from dlsite_organizer.services.rename_history import (
    CurrentPathObservation,
    CurrentPathState,
    RenameHistoryService,
)
from dlsite_organizer.ui.pages.rename_history_page import RenameHistoryPage


def _completed(journal: TransactionJournal, root: Path, names: tuple[str, ...]):
    pairs = tuple((root / f"{name}-source", root / f"{name}-target") for name in names)
    transaction = journal.create_transaction(root, pairs)
    for sequence in range(1, len(pairs) + 1):
        journal.mark_operation_success(transaction.transaction_id, sequence, transaction.created_at)
    journal.mark_transaction_completed(transaction.transaction_id, transaction.created_at)
    return transaction


def _projected_text(page: RenameHistoryPage, row: int, column: int) -> str:
    model = page.operations_table.model()
    assert model is not None
    return str(model.index(row, column).data())


def test_operation_rows_show_observations_without_standalone_section(qapp, tmp_path: Path):
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    root = tmp_path / "library"
    root.mkdir()
    (root / "one-source").mkdir()
    transaction = _completed(journal, root, ("one",))
    page = RenameHistoryPage(RenameHistoryService(journal))
    try:
        page.open_transaction(transaction.transaction_id)
        wait_for_paths(page)

        source = _projected_text(page, 0, 3)
        target = _projected_text(page, 0, 4)
        assert "one-source" in source
        assert "当前：存在 · 目录" in source
        assert "one-target" in target
        assert "当前：不存在" in target
        assert not hasattr(page, "observations_table")
        assert not hasattr(page, "observation_section")
        assert "当前：存在 · 目录" in page.source_path_value.accessibleDescription()
        assert "当前：不存在" in page.target_path_value.accessibleDescription()
        assert page.observe_button.accessibleDescription()
    finally:
        page.close()
        database.dispose()


def test_observations_follow_operation_sequence_and_selection(qapp, tmp_path: Path):
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    root = tmp_path / "library"
    root.mkdir()
    first = _completed(journal, root, ("first", "second"))
    second = _completed(journal, root, ("other",))

    def observe(path: Path) -> CurrentPathObservation:
        state = {
            "first-source": CurrentPathState.FILE,
            "first-target": CurrentPathState.ABSENT,
            "second-source": CurrentPathState.ERROR,
            "second-target": CurrentPathState.DIRECTORY,
            "other-source": CurrentPathState.ABSENT,
            "other-target": CurrentPathState.FILE,
        }[path.name]
        error = "fixture access error" if state is CurrentPathState.ERROR else None
        return CurrentPathObservation(path, state, error)

    page = RenameHistoryPage(RenameHistoryService(journal, path_observer=observe))
    try:
        page.open_transaction(first.transaction_id)
        wait_for_paths(page)
        assert "当前：存在 · 文件" in _projected_text(page, 0, 3)
        assert "当前：不存在" in _projected_text(page, 0, 4)
        assert "当前：无法确认" in _projected_text(page, 1, 3)
        assert "当前：存在 · 目录" in _projected_text(page, 1, 4)

        page.operations_table.selectRow(1)
        qapp.processEvents()
        assert page.source_path_value.full_path.endswith("second-source")
        assert "当前：无法确认" in page.source_path_value.accessibleDescription()
        assert "fixture access error" in page.source_observation_diagnostic.text()
        assert "当前：存在 · 目录" in page.target_path_value.accessibleDescription()

        page.open_transaction(second.transaction_id)
        wait_for_paths(page)
        qapp.processEvents()
        assert page.source_path_value.full_path.endswith("other-source")
        assert "当前：不存在" in page.source_path_value.accessibleDescription()
        assert "当前：存在 · 文件" in page.target_path_value.accessibleDescription()
        assert "操作序号：1" in page.technical_operation_label.text()
    finally:
        page.close()
        database.dispose()


def test_reobserve_updates_row_and_selected_detail_without_selection_loss(qapp, tmp_path: Path):
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    root = tmp_path / "library"
    root.mkdir()
    transaction = _completed(journal, root, ("first", "second"))
    states = {"first-source": CurrentPathState.DIRECTORY, "second-source": CurrentPathState.FILE}

    def observe(path: Path) -> CurrentPathObservation:
        state = states.get(path.name, CurrentPathState.ABSENT)
        return CurrentPathObservation(path, state)

    page = RenameHistoryPage(RenameHistoryService(journal, path_observer=observe))
    try:
        observed_at = datetime(2026, 11, 1, 5, 30, tzinfo=UTC)
        with patch("dlsite_organizer.ui.pages.rename_history_page.datetime") as clock:
            clock.now.return_value = observed_at
            page.open_transaction(transaction.transaction_id)
            wait_for_paths(page)
        page.operations_table.selectRow(1)
        qapp.processEvents()
        selected_transaction = page._selected_id
        selected_sequence = page._operations[1].sequence
        before = journal.get_transaction(transaction.transaction_id)
        assert observed_at.astimezone().isoformat(timespec="microseconds") in (
            page.observation_updated_label.accessibleDescription()
        )

        states["second-source"] = CurrentPathState.ERROR
        refreshed_at = observed_at + timedelta(seconds=1)
        with patch("dlsite_organizer.ui.pages.rename_history_page.datetime") as clock:
            clock.now.return_value = refreshed_at
            page.refresh_observations()
            wait_for_paths(page)
        qapp.processEvents()

        assert page._selected_id == selected_transaction
        current_row = page.operations_table.currentIndex().row()
        assert page._operations[current_row].sequence == selected_sequence
        assert "当前：无法确认" in _projected_text(page, 1, 3)
        assert "当前：无法确认" in page.source_path_value.accessibleDescription()
        assert refreshed_at.astimezone().isoformat(timespec="microseconds") in (
            page.observation_updated_label.accessibleDescription()
        )
        assert journal.get_transaction(transaction.transaction_id) == before
    finally:
        page.close()
        database.dispose()


def test_missing_observation_is_unknown_and_operation_selection_survives_history_refresh(
    qapp,
    tmp_path: Path,
    monkeypatch,
):
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    root = tmp_path / "library"
    root.mkdir()
    transaction = _completed(journal, root, ("first", "second"))
    service = RenameHistoryService(journal)
    monkeypatch.setattr(service, "observe_paths", lambda _transaction, **_: ())
    page = RenameHistoryPage(service)
    try:
        page.open_transaction(transaction.transaction_id)
        wait_for_paths(page)
        assert "当前：无法确认" in _projected_text(page, 0, 3)
        assert "当前：无法确认" in _projected_text(page, 0, 4)

        page.operations_table.setCurrentIndex(page.operations_model.index(1, 0))
        qapp.processEvents()
        page.refresh_after_mutation()
        wait_for_paths(page)
        qapp.processEvents()

        assert page._selected_id == transaction.transaction_id
        assert "操作序号：2" in page.technical_operation_label.text()
        assert page.source_path_value.full_path.endswith("second-source")
        assert "当前：无法确认" in page.source_path_value.accessibleDescription()
    finally:
        page.close()
        database.dispose()


def test_missing_target_does_not_rewrite_historical_success(qapp, tmp_path: Path):
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    root = tmp_path / "library"
    root.mkdir()
    transaction = _completed(journal, root, ("missing",))
    page = RenameHistoryPage(RenameHistoryService(journal))
    try:
        page.open_transaction(transaction.transaction_id)
        wait_for_paths(page)

        assert page._selected_transaction is not None
        assert page._selected_transaction.status is TransactionStatus.COMPLETED
        assert _projected_text(page, 0, 1) == "成功"
        assert "当前：不存在" in _projected_text(page, 0, 4)
    finally:
        page.close()
        database.dispose()


def test_switch_batch_during_blocked_path_read_keeps_new_selection(qapp, tmp_path):
    db = Database(tmp_path / "history.sqlite3")
    db.initialize()
    journal = TransactionJournal(db)
    first = _completed(journal, tmp_path, ("slow", "skipped"))
    second = _completed(journal, tmp_path, ("fast",))
    started, release, returned = Event(), Event(), Event()
    ui_thread = get_ident()
    visited = []

    def observe(path):
        visited.append((path.name, get_ident()))
        if path.name == "slow-source":
            started.set()
            release.wait(3)
            returned.set()
            return CurrentPathObservation(path, CurrentPathState.FILE)
        return CurrentPathObservation(path, CurrentPathState.DIRECTORY)

    page = RenameHistoryPage(RenameHistoryService(journal, path_observer=observe))
    try:
        page.open_transaction(first.transaction_id)
        assert started.wait(2)
        assert not returned.is_set()
        assert page.checking_paths()
        assert "检查" in _projected_text(page, 0, 3)
        assert _projected_text(page, 0, 1) == "成功"
        assert not page.observe_button.isEnabled()

        page.open_transaction(second.transaction_id)
        assert page.source_path_value.full_path.endswith("fast-source")
        release.set()
        assert returned.wait(2)
        wait_for_paths(page)
        assert page.observe_button.isEnabled()
        assert page._selected_id == second.transaction_id
        assert "存在 · 目录" in _projected_text(page, 0, 3)
        assert {name for name, _ in visited} == {"slow-source", "fast-source", "fast-target"}
        assert all(thread != ui_thread for _, thread in visited)
    finally:
        release.set()
        page.close()
        db.dispose()


def test_failed_page_read_retries_the_same_page(qapp, tmp_path, monkeypatch):
    db = Database(tmp_path / "history.sqlite3")
    db.initialize()
    journal = TransactionJournal(db)
    for name in ("first", "second", "third"):
        _completed(journal, tmp_path, (name,))
    service = RenameHistoryService(journal)
    page = RenameHistoryPage(service)
    monkeypatch.setattr(page, "PAGE_SIZE", 1)
    try:
        expected = [item.transaction_id for item in service.list_recent(limit=3)]
        page.refresh_history()
        with patch.object(service, "list_recent", side_effect=OSError("busy")):
            page.older_button.click()
        assert not page.query_status_label.isHidden()
        assert page._selected_id == expected[0]
        assert not page.newer_button.isEnabled()
        page.older_button.click()
        assert page._selected_id == expected[1]
        assert page.query_status_label.isHidden()
        wait_for_paths(page)
    finally:
        page.close()
        db.dispose()
