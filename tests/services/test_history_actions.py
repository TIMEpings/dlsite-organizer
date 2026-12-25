"""Safety and membership of history commands, including databases without directory IDs."""

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from dlsite_organizer.domain.rename_execution import TransactionStatus
from dlsite_organizer.services.rename_executor import RenameExecutor
from dlsite_organizer.services.undo_service import UndoService
from tests.services.test_undo_service import FailOnceFilesystem, journal, plan


def test_reapply_uses_only_reversed_successes_and_checks_destination(tmp_path: Path) -> None:
    log = journal(tmp_path)
    root = tmp_path / "library"
    root.mkdir()
    for name in "ABC":
        (root / name).mkdir()
    executor = RenameExecutor(log, filesystem=FailOnceFilesystem("B"))
    forward = executor.execute(
        root, [plan(root, name, name + "2") for name in "ABC"], confirmed=True,
    )
    assert forward.status is TransactionStatus.PARTIAL and forward.transaction
    assert forward.transaction.undoable_count == 1
    assert not executor.reapply(forward.transaction, confirmed=True).transaction
    undo = UndoService(log)
    undone = undo.undo(forward.transaction_id, confirmed=True).transaction
    assert undone and undone.status is TransactionStatus.UNDONE
    assert [op.source_path.name for op in undone.reapply_operations] == ["A"]
    assert not executor.reapply(undone).transaction
    (root / "A2").mkdir()
    assert not executor.reapply(undone, confirmed=True).transaction
    assert {path.name for path in root.iterdir()} == {"A", "B", "C", "A2"}
    assert len(log.list_transactions(limit=5)) == 1
    (root / "A2").rmdir()
    replay = executor.reapply(undone, confirmed=True)
    assert replay.status is TransactionStatus.COMPLETED and replay.success_count == 1
    assert {path.name for path in root.iterdir()} == {"A2", "B", "C"}
    assert replay.transaction_id != undone.transaction_id
    assert log.get_transaction(undone.transaction_id) == undone
    assert undo.undo(replay.transaction_id, confirmed=True).status is TransactionStatus.UNDONE
    assert {path.name for path in root.iterdir()} == {"A", "B", "C"}


@pytest.mark.parametrize("replay", [False, True], ids=["undo", "reapply"])
def test_legacy_record_rejects_path_reused_by_newer_active_renames(
    tmp_path: Path, replay: bool,
) -> None:
    log = journal(tmp_path)
    root = tmp_path / "library"
    root.mkdir()
    old, new = root / "A", root / "B"
    new.mkdir()
    batch_id = log.create_transaction(root, [(old, new)]).transaction_id
    log.mark_operation_success(batch_id, 1, datetime.now(UTC))
    log.mark_transaction_completed(batch_id, datetime.now(UTC))
    undo = UndoService(log)
    executor = RenameExecutor(log)
    if replay:
        assert undo.undo(batch_id, confirmed=True).status is TransactionStatus.UNDONE
    batch = log.get_transaction(batch_id)
    assert batch.operations[0].source_identity is None
    current = old if replay else new
    first = executor.execute(root, [plan(root, current.name, "C")], confirmed=True)
    (root / "D").mkdir()
    (root / "D" / "unrelated").touch()
    second = executor.execute(root, [plan(root, "D", current.name)], confirmed=True)
    assert first.transaction_id and second.transaction_id

    def apply_selected():
        if replay:
            return executor.reapply(batch, confirmed=True)
        return undo.undo(batch_id, expected=batch, confirmed=True)

    refused = apply_selected()
    assert refused.status is TransactionStatus.FAILED and "后续批次" in (refused.error or "")
    assert (current / "unrelated").is_file()
    assert log.get_transaction(batch_id) == batch
    for other in (second, first):
        assert undo.undo(other.transaction_id, confirmed=True).status is TransactionStatus.UNDONE
    final = apply_selected()
    assert final.status is (TransactionStatus.COMPLETED if replay else TransactionStatus.UNDONE)
    assert (new if replay else old).is_dir()
    assert (root / "D" / "unrelated").is_file()


def test_confirmed_snapshot_must_still_match_and_unresolved_intent_blocks_replay(
    tmp_path: Path,
) -> None:
    log = journal(tmp_path)
    root = tmp_path / "library"
    root.mkdir()
    (root / "A").mkdir()
    executor = RenameExecutor(log)
    undo = UndoService(log)
    batch = executor.execute(root, [plan(root, "A", "B")], confirmed=True).transaction
    assert batch
    (root / "A").mkdir()
    assert undo.undo(batch.transaction_id, confirmed=True).status is TransactionStatus.FAILED
    (root / "A").rmdir()
    refused = undo.undo(batch.transaction_id, expected=batch, confirmed=True)
    assert refused.status is TransactionStatus.FAILED and "已变化" in (refused.error or "")
    assert (root / "B").is_dir()
    undone = undo.undo(batch.transaction_id, confirmed=True).transaction
    assert undone
    altered = replace(undone, operations=(replace(undone.operations[0], target_path=root / "X"),))
    assert not executor.reapply(altered, confirmed=True).transaction
    log.create_transaction(root, [(root / "C", root / "D")])
    blocked = executor.reapply(undone, confirmed=True)
    assert not blocked.transaction and "核对" in (blocked.error or "")
    assert list(root.iterdir()) == [root / "A"]
    assert len(log.list_transactions(limit=10)) == 2
