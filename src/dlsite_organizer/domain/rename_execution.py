"""Domain records for filesystem rename execution and undo.

These types deliberately do not know about Qt, SQLite, or the filesystem.  A
rename plan is a proposed business decision; the records in this module
describe what an execution service actually attempted and what the journal
knows about it.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path

# Device, file index and (where available) creation time in nanoseconds.
DirectoryIdentity = tuple[int, int, int | None]
UNDO_BLOCKED_BY_BATCH = "同批其他项目有冲突，未撤销。"


class TransactionStatus(StrEnum):
    """Lifecycle state of one filesystem operation journal."""

    PENDING = "pending"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    UNDONE = "undone"
    UNDO_PARTIAL = "undo_partial"
    RECOVERY_REQUIRED = "recovery_required"


class ExecutionStatus(StrEnum):
    """Fact about the forward execution of one planned rename."""

    PENDING = "pending"
    SUCCESS = "success"
    FAILED = "failed"
    NOT_EXECUTED = "not_executed"
    PRECONDITION_FAILED = "precondition_failed"
    REJECTED = "rejected"
    RECOVERY_REQUIRED = "recovery_required"


class UndoStatus(StrEnum):
    """Fact about undoing one successful forward rename."""

    PENDING = "pending"
    SUCCESS = "success"
    FAILED = "failed"
    CONFLICT = "conflict"


class UndoTransactionState(StrEnum):
    """Durable lifecycle of the latest undo attempt, separate from forward facts."""

    IN_PROGRESS = "in_progress"
    RECOVERY_REQUIRED = "recovery_required"
    SUCCESS = "success"
    PARTIAL = "partial"

    @property
    def unresolved(self) -> bool:
        return self in {self.IN_PROGRESS, self.RECOVERY_REQUIRED}


@dataclass(frozen=True, slots=True)
class RenameOperation:
    """A journaled source-to-target operation and its undo state."""

    transaction_id: str
    sequence: int
    source_path: Path
    target_path: Path
    status: ExecutionStatus = ExecutionStatus.PENDING
    error: str | None = None
    executed_at: datetime | None = None
    undo_status: UndoStatus = UndoStatus.PENDING
    undo_error: str | None = None
    undone_at: datetime | None = None
    operation_id: int | None = None
    source_identity: DirectoryIdentity | None = None

    @property
    def display_undo_status(self) -> UndoStatus:
        """A blocked batch records a conflict on every row, including untouched peers."""
        if self.undo_status is UndoStatus.CONFLICT and self.undo_error == UNDO_BLOCKED_BY_BATCH:
            return UndoStatus.PENDING
        return self.undo_status


def _needs_undo(operation: RenameOperation) -> bool:
    return (
        operation.status is ExecutionStatus.SUCCESS
        and operation.undo_status is not UndoStatus.SUCCESS
    )


def pending_undo_count(operations: Iterable[RenameOperation]) -> int:
    """Successful renames which have not yet been reversed."""
    return sum(map(_needs_undo, operations))


def pending_undo_operations(operations: Iterable[RenameOperation]) -> tuple[RenameOperation, ...]:
    """The confirmation and the executor must agree on membership and reverse order."""
    return tuple(sorted(filter(_needs_undo, operations), key=lambda op: op.sequence, reverse=True))


@dataclass(frozen=True, slots=True)
class RenameTransaction:
    """A durable journal snapshot for one confirmed execution batch."""

    transaction_id: str
    root: Path
    created_at: datetime
    completed_at: datetime | None
    status: TransactionStatus
    operations: tuple[RenameOperation, ...]
    recovery_stage: str | None = None
    recovery_error: str | None = None
    recovery_sequence: int | None = None
    undo_state: UndoTransactionState | None = None
    undo_started_at: datetime | None = None
    undo_completed_at: datetime | None = None

    @property
    def display_status(self) -> TransactionStatus:
        if self.undo_state is not None and self.undo_state.unresolved:
            return TransactionStatus.RECOVERY_REQUIRED
        return self.status

    @property
    def unresolved(self) -> bool:
        return self.display_status in {
            TransactionStatus.PENDING, TransactionStatus.RECOVERY_REQUIRED,
        }

    @property
    def undoable_count(self) -> int:
        if self.display_status not in {
            TransactionStatus.COMPLETED, TransactionStatus.PARTIAL, TransactionStatus.UNDO_PARTIAL,
        }:
            return 0
        return pending_undo_count(self.operations)

    @property
    def reapply_operations(self) -> tuple[RenameOperation, ...]:
        """Replay only the successful part of a fully reversed batch."""
        if (
            self.display_status is not TransactionStatus.UNDONE
            or pending_undo_count(self.operations)
        ):
            return ()
        return tuple(
            op for op in self.operations
            if op.status is ExecutionStatus.SUCCESS and op.undo_status is UndoStatus.SUCCESS
        )


@dataclass(frozen=True, slots=True)
class UndoSummary:
    """The next name to restore and batch size, without loading every operation."""

    transaction_id: str
    root: Path
    created_at: datetime
    pending_count: int
    next_name: str


@dataclass(frozen=True, slots=True)
class RenameTransactionSummary:
    """A stable name pair and counts for the history picker, even after undo."""

    transaction_id: str
    root: Path
    created_at: datetime
    status: TransactionStatus
    undo_state: UndoTransactionState | None = None
    operation_count: int = 0
    first_source_name: str = ""
    first_target_name: str = ""

    @property
    def display_status(self) -> TransactionStatus:
        if self.undo_state is not None and self.undo_state.unresolved:
            return TransactionStatus.RECOVERY_REQUIRED
        return self.status


@dataclass(frozen=True, slots=True)
class RenameExecutionResult:
    """Result returned by the forward execution service."""

    status: TransactionStatus
    transaction: RenameTransaction | None
    operations: tuple[RenameOperation, ...] = ()
    error: str | None = None

    @property
    def success_count(self) -> int:
        return sum(operation.status is ExecutionStatus.SUCCESS for operation in self.operations)

    @property
    def failed_count(self) -> int:
        return sum(operation.status is ExecutionStatus.FAILED for operation in self.operations)

    @property
    def not_executed_count(self) -> int:
        return sum(
            operation.status
            in {
                ExecutionStatus.NOT_EXECUTED,
                ExecutionStatus.PRECONDITION_FAILED,
                ExecutionStatus.REJECTED,
            }
            for operation in self.operations
        )

    @property
    def transaction_id(self) -> str | None:
        return self.transaction.transaction_id if self.transaction is not None else None


@dataclass(frozen=True, slots=True)
class UndoResult:
    """Result returned by the journal-driven undo service."""

    status: TransactionStatus
    transaction: RenameTransaction | None
    operations: tuple[RenameOperation, ...] = ()
    error: str | None = None

    @property
    def success_count(self) -> int:
        return sum(operation.undo_status is UndoStatus.SUCCESS for operation in self.operations)

    @property
    def failed_count(self) -> int:
        return sum(
            operation.undo_status in {UndoStatus.FAILED, UndoStatus.CONFLICT}
            for operation in self.operations
        )

    @property
    def pending_count(self) -> int:
        return pending_undo_count(self.operations)

    @property
    def transaction_id(self) -> str | None:
        return self.transaction.transaction_id if self.transaction is not None else None


ExecutionResult = RenameExecutionResult
