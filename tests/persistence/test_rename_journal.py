from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import event

from dlsite_organizer.domain.rename_execution import TransactionStatus, pending_undo_count
from dlsite_organizer.persistence.database import (
    Database,
    RenameOperationRecord,
    RenameTransactionRecord,
)
from dlsite_organizer.persistence.rename_journal import TransactionJournal


def test_list_transactions_is_bounded_ordered_and_preserves_legacy_nulls(tmp_path: Path) -> None:
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    root = tmp_path / "library"
    root.mkdir()
    now = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)

    completed = journal.create_transaction(
        root,
        ((root / "a", root / "a-new"), (root / "b", root / "b-new")),
    )
    journal.mark_operation_success(completed.transaction_id, 1, now)
    journal.mark_operation_success(completed.transaction_id, 2, now)
    journal.mark_transaction_completed(completed.transaction_id, now)

    partial = journal.create_transaction(root, ((root / "c", root / "c-new"),))
    journal.record_execution_failure(
        partial.transaction_id,
        1,
        "target changed before execution",
        TransactionStatus.PARTIAL,
        now,
    )

    unresolved = journal.create_transaction(
        root,
        ((root / "d", root / "d-new"), (root / "e", root / "e-new")),
    )
    journal.mark_operation_success(unresolved.transaction_id, 1, now)
    journal.mark_recovery_required(
        unresolved.transaction_id,
        2,
        "journal update interrupted",
        now,
    )

    # Equal timestamps exercise the stable ID tie-breaker, independently of insert order.
    with database.session() as session:
        for transaction_id in (
            completed.transaction_id,
            partial.transaction_id,
            unresolved.transaction_id,
        ):
            record = session.get(RenameTransactionRecord, transaction_id)
            assert record is not None
            record.created_at = now
        session.commit()

    first_page = journal.list_transactions(limit=2)
    second_page = journal.list_transactions(limit=2, offset=2)
    expected_order = sorted(
        (completed.transaction_id, partial.transaction_id, unresolved.transaction_id),
        reverse=True,
    )
    actual_order = [transaction.transaction_id for transaction in first_page + second_page]
    assert actual_order == expected_order
    assert len(first_page) == 2
    assert len(second_page) == 1

    transactions_by_id = {item.transaction_id: item for item in first_page + second_page}
    completed_summary = transactions_by_id[completed.transaction_id]
    assert completed_summary.status is TransactionStatus.COMPLETED
    assert completed_summary.root == root
    assert completed_summary.operation_count == 2
    assert completed_summary.first_source_name == "a"
    assert completed_summary.first_target_name == "a-new"
    assert transactions_by_id[partial.transaction_id].operation_count == 1
    assert transactions_by_id[unresolved.transaction_id].operation_count == 2

    # List rows are headers only; optional legacy fields and operations load on selection.
    completed_record = journal.get_transaction(completed.transaction_id)
    assert completed_record.created_at == now
    assert completed_record.created_at.tzinfo is UTC
    assert [operation.sequence for operation in completed_record.operations] == [1, 2]
    assert completed_record.operations[0].executed_at == now
    assert completed_record.recovery_stage is None
    assert completed_record.recovery_error is None
    assert completed_record.recovery_sequence is None
    assert completed_record.operations[0].error is None
    assert completed_record.operations[0].undo_error is None

    assert transactions_by_id[partial.transaction_id].status is TransactionStatus.PARTIAL
    unresolved_record = journal.get_transaction(unresolved.transaction_id)
    assert unresolved_record.status is TransactionStatus.RECOVERY_REQUIRED
    assert unresolved_record.recovery_stage == "forward"
    assert unresolved_record.recovery_sequence == 2
    assert unresolved_record.recovery_error == "journal update interrupted"
    assert [operation.sequence for operation in unresolved_record.operations] == [1, 2]
    database.dispose()


@pytest.mark.parametrize(
    ("limit", "offset"),
    [(0, 0), (101, 0), (1, -1)],
)
def test_list_transactions_rejects_unbounded_or_invalid_pages(
    tmp_path: Path,
    limit: int,
    offset: int,
) -> None:
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()

    with pytest.raises(ValueError):
        TransactionJournal(database).list_transactions(limit=limit, offset=offset)

    database.dispose()


def test_latest_undoable_uses_history_order_and_only_loads_matching_batch(tmp_path: Path):
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    now = datetime(2026, 1, 2, tzinfo=UTC)
    with database.session() as session:
        engine = session.get_bind()
        # The first two entries have the same time. Keep NULL for the older
        # schema. The remaining, newer entries have no safe pending undo.
        batches = [
            ("a", 0, "completed", None, [("success", "pending")]),
            ("b", 0, "undo_partial", "partial", [("success", "success"), ("success", "conflict")]),
            ("c", 1, "completed", "in_progress", [("success", "pending")]),
            ("d", 2, "partial", "recovery_required", [("success", "pending")]),
            ("e", 3, "partial", None, [("failed", "pending")]),
            ("f", 4, "undo_partial", "partial", [("success", "success")]),
        ]
        for key, age, status, undo, operations in batches:
            session.add(RenameTransactionRecord(
                id=key, root=str(tmp_path), created_at=now + timedelta(seconds=age),
                status=status, undo_state=undo,
            ))
            for sequence, (forward, reverse) in enumerate(operations, 1):
                session.add(RenameOperationRecord(
                    transaction_id=key, sequence=sequence, status=forward, undo_status=reverse,
                    source_path=str(tmp_path / f"old-{sequence}"),
                    target_path=str(tmp_path / f"new-{sequence}"),
                ))
        session.commit()

    reads = []

    def query(_connection, _cursor, statement, *_args):
        if statement.lstrip().upper().startswith("SELECT"):
            reads.append(statement)

    try:
        event.listen(engine, "before_cursor_execute", query)
        history = journal.list_transactions(limit=10)
        assert len(history) == len(batches)
        assert all(row.first_source_name == "old-1" for row in history)
        assert all(row.first_target_name == "new-1" for row in history)
        assert len(reads) == 1
        reads.clear()
        transaction = journal.latest_undoable()
        assert transaction is not None and transaction.transaction_id == "b"
        assert [op.sequence for op in transaction.operations] == [1, 2]
        assert pending_undo_count(transaction.operations) == 1
        assert len(reads) <= 2
        reads.clear()
        summary = journal.latest_undoable_summary()
        assert summary is not None and summary.transaction_id == "b"
        assert summary.root == tmp_path and summary.created_at == now
        assert summary.pending_count == 1
        assert summary.next_name == "new-2"
        assert len(reads) == 1

        journal.mark_undo_success("b", 2, now)
        legacy = journal.latest_undoable()
        assert legacy is not None and legacy.transaction_id == "a"
        journal.mark_undo_success("a", 1, now)
        assert journal.latest_undoable() is None
        assert journal.latest_undoable_summary() is None
    finally:
        event.remove(engine, "before_cursor_execute", query)
        database.dispose()
