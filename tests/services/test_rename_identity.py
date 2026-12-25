"""Historical operations must refer to the directory that was originally renamed."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from dlsite_organizer.domain.organizer import RenamePlan, RenamePlanStatus
from dlsite_organizer.domain.rename_execution import TransactionStatus, UndoStatus
from dlsite_organizer.persistence.database import Database
from dlsite_organizer.persistence.rename_journal import TransactionJournal
from dlsite_organizer.services.rename_executor import LocalRenameFilesystem, RenameExecutor
from dlsite_organizer.services.rename_paths import directory_identity
from dlsite_organizer.services.undo_service import UndoService


@pytest.fixture
def database(tmp_path: Path) -> Iterator[Database]:
    db = Database(tmp_path / "history.sqlite3")
    db.initialize()
    try:
        yield db
    finally:
        db.dispose()


def test_identity_round_trip_preserves_large_file_indices_and_legacy_rows(
    database: Database, tmp_path: Path,
) -> None:
    large = (2**64 - 1, 2**128 - 1, 1_234_567_890_123_456_789)
    no_birth_time = (1, 2**63, None)
    batch = TransactionJournal(database).create_transaction(
        tmp_path,
        (
            (tmp_path / "A", tmp_path / "A2", large),
            (tmp_path / "B", tmp_path / "B2", no_birth_time),
            (tmp_path / "C", tmp_path / "C2"),
        ),
    )
    database.dispose()
    database.initialize()
    restored = TransactionJournal(database).get_transaction(batch.transaction_id)
    assert [op.source_identity for op in restored.operations] == [large, no_birth_time, None]


class RecordingFilesystem:
    def __init__(self) -> None:
        self.calls: list[tuple[Path, Path]] = []

    def rename(self, source: Path, target: Path) -> None:
        self.calls.append((source, target))
        LocalRenameFilesystem().rename(source, target)


@pytest.mark.parametrize("reapply", [False, True], ids=["undo", "reapply"])
def test_substituted_directory_after_restart_blocks_entire_batch_until_restored(
    database: Database, tmp_path: Path, reapply: bool,
) -> None:
    root = tmp_path / "library"
    root.mkdir()
    for name in ("A", "B"):
        (root / name).mkdir()
    identities = {path: directory_identity(path, "source") for path in root.iterdir()}
    # The executor sorts plans before journaling. Each ID must follow its own source.
    plans = [
        RenamePlan(
            source_path=root / name, current_name=name, work_code=None, work=None,
            proposed_name=name + "2", target_path=root / (name + "2"),
            status=RenamePlanStatus.READY,
        )
        for name in ("B", "A")
    ]
    fs = RecordingFilesystem()
    journal = TransactionJournal(database)
    execution = RenameExecutor(journal, filesystem=fs).execute(root, plans, confirmed=True)
    assert execution.status is TransactionStatus.COMPLETED
    assert execution.transaction_id
    if reapply:
        result = UndoService(journal, filesystem=fs).undo(execution.transaction_id, confirmed=True)
        assert result.status is TransactionStatus.UNDONE

    database.dispose()
    database.initialize()
    journal = TransactionJournal(database)
    batch = journal.get_transaction(execution.transaction_id)
    assert {op.source_path: op.source_identity for op in batch.operations} == identities
    current = root / ("B" if reapply else "A2")
    displaced = tmp_path / "displaced"
    current.rename(displaced)
    current.mkdir()
    (current / "unrelated").touch()
    fs.calls.clear()
    if reapply:
        rejected = RenameExecutor(journal, filesystem=fs).reapply(batch, confirmed=True)
        assert rejected.status is TransactionStatus.FAILED
        assert rejected.transaction is None
        assert len(journal.list_transactions(limit=2)) == 1
    else:
        conflict = UndoService(journal, filesystem=fs).undo(batch.transaction_id, confirmed=True)
        assert conflict.status is TransactionStatus.FAILED
        assert all(op.undo_status is UndoStatus.CONFLICT for op in conflict.operations)
    assert not fs.calls
    assert (current / "unrelated").is_file()
    assert {p.name for p in root.iterdir()} == ({"A", "B"} if reapply else {"A2", "B2"})

    current.rename(tmp_path / "replacement")
    displaced.rename(current)
    (current / "edited").touch()
    if reapply:
        replay = RenameExecutor(journal, filesystem=fs).reapply(batch, confirmed=True)
        assert replay.status is TransactionStatus.COMPLETED
        assert (root / "B2" / "edited").is_file()
    else:
        retry = UndoService(journal, filesystem=fs).undo(batch.transaction_id, confirmed=True)
        assert retry.status is TransactionStatus.UNDONE
        assert (root / "A" / "edited").is_file()
