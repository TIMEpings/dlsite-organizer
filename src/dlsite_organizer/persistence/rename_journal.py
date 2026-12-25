"""SQLite-backed durable journal for filesystem rename transactions."""

from __future__ import annotations

import json
import logging
import ntpath
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session, aliased

from dlsite_organizer.domain.rename_execution import (
    DirectoryIdentity,
    ExecutionStatus,
    RenameOperation,
    RenameTransaction,
    RenameTransactionSummary,
    TransactionStatus,
    UndoStatus,
    UndoSummary,
    UndoTransactionState,
)
from dlsite_organizer.persistence.database import (
    Database,
    RenameOperationRecord,
    RenameTransactionRecord,
)

logger = logging.getLogger(__name__)

_UNRESOLVED_UNDO_STATES = tuple(state.value for state in UndoTransactionState if state.unresolved)

type RenameIntent = tuple[Path, Path] | tuple[Path, Path, DirectoryIdentity]


class JournalError(RuntimeError):
    """A journal read or write could not be completed safely."""


class JournalUnavailableError(JournalError):
    """The application has no usable initialized journal."""


class RenameJournal(Protocol):
    """Narrow journal seam used by execution and undo services."""

    @property
    def available(self) -> bool:
        ...

    def create_transaction(
        self, root: Path, operations: Sequence[RenameIntent]
    ) -> RenameTransaction:
        ...

    def get_transaction(self, transaction_id: str) -> RenameTransaction:
        ...

    def newer_rename(self, transaction_id: str, paths: Sequence[Path]) -> Path | None:
        """Find a current path reused by a later, still active rename."""
        ...

    def list_transactions(
        self, *, limit: int, offset: int = 0
    ) -> tuple[RenameTransactionSummary, ...]:
        """Return a bounded page ordered newest first, with a stable tie-breaker."""
        ...

    def latest_undoable_summary(self) -> UndoSummary | None:
        ...

    def latest_undoable(self) -> RenameTransaction | None:
        ...

    def find_unresolved_transaction(self) -> RenameTransaction | None:
        ...

    def mark_operation_success(self, transaction_id: str, sequence: int, when: datetime) -> None:
        ...

    def record_execution_failure(
        self,
        transaction_id: str,
        sequence: int,
        error: str,
        status: TransactionStatus,
        when: datetime,
    ) -> None:
        ...

    def mark_transaction_completed(self, transaction_id: str, when: datetime) -> None:
        ...

    def mark_recovery_required(
        self, transaction_id: str, sequence: int | None, error: str, when: datetime
    ) -> None:
        ...

    def mark_undo_recovery_required(
        self, transaction_id: str, sequence: int | None, error: str, when: datetime
    ) -> None:
        ...

    def mark_undo_conflicts(self, transaction_id: str, errors: Mapping[int, str]) -> None:
        ...

    def begin_undo(self, transaction_id: str, when: datetime) -> None:
        ...

    def mark_undo_success(self, transaction_id: str, sequence: int, when: datetime) -> None:
        ...

    def record_undo_failure(
        self, transaction_id: str, sequence: int, error: str, when: datetime
    ) -> None:
        ...

    def mark_transaction_undone(self, transaction_id: str, when: datetime) -> None:
        ...


class UnavailableRenameJournal:
    """No-op journal used when SQLite initialization failed."""

    available = False

    def _raise(self) -> None:
        raise JournalUnavailableError('事务日志不可用，已禁止文件系统重命名。')

    def create_transaction(
        self, root: Path, operations: Sequence[RenameIntent]
    ) -> RenameTransaction:
        del root, operations
        self._raise()
        raise AssertionError('unreachable')

    def get_transaction(self, transaction_id: str) -> RenameTransaction:
        del transaction_id
        self._raise()
        raise AssertionError('unreachable')

    def newer_rename(self, transaction_id: str, paths: Sequence[Path]) -> Path | None:
        self._raise()
        raise AssertionError('unreachable')

    def list_transactions(
        self, *, limit: int, offset: int = 0
    ) -> tuple[RenameTransactionSummary, ...]:
        del limit, offset
        self._raise()
        raise AssertionError('unreachable')

    def latest_undoable_summary(self) -> UndoSummary | None:
        self._raise()
        raise AssertionError('unreachable')

    def latest_undoable(self) -> RenameTransaction | None:
        self._raise()
        raise AssertionError('unreachable')

    def find_unresolved_transaction(self) -> RenameTransaction | None:
        self._raise()
        raise AssertionError('unreachable')

    def mark_operation_success(self, transaction_id: str, sequence: int, when: datetime) -> None:
        del transaction_id, sequence, when
        self._raise()

    def record_execution_failure(
        self,
        transaction_id: str,
        sequence: int,
        error: str,
        status: TransactionStatus,
        when: datetime,
    ) -> None:
        del transaction_id, sequence, error, status, when
        self._raise()

    def mark_transaction_completed(self, transaction_id: str, when: datetime) -> None:
        del transaction_id, when
        self._raise()

    def mark_recovery_required(
        self, transaction_id: str, sequence: int | None, error: str, when: datetime
    ) -> None:
        del transaction_id, sequence, error, when
        self._raise()

    def mark_undo_recovery_required(
        self, transaction_id: str, sequence: int | None, error: str, when: datetime
    ) -> None:
        del transaction_id, sequence, error, when
        self._raise()

    def mark_undo_conflicts(self, transaction_id: str, errors: Mapping[int, str]) -> None:
        del transaction_id, errors
        self._raise()

    def begin_undo(self, transaction_id: str, when: datetime) -> None:
        del transaction_id, when
        self._raise()

    def mark_undo_success(self, transaction_id: str, sequence: int, when: datetime) -> None:
        del transaction_id, sequence, when
        self._raise()

    def record_undo_failure(
        self, transaction_id: str, sequence: int, error: str, when: datetime
    ) -> None:
        del transaction_id, sequence, error, when
        self._raise()

    def mark_transaction_undone(self, transaction_id: str, when: datetime) -> None:
        del transaction_id, when
        self._raise()


class TransactionJournal:
    """Repository that commits journal intent and each operation update."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def find_unresolved_transaction(self) -> RenameTransaction | None:
        self._ensure_available()
        try:
            with self._database.session() as session:
                record = session.scalar(
                    select(RenameTransactionRecord)
                    .where(_unresolved_condition())
                    .order_by(RenameTransactionRecord.created_at.asc(), RenameTransactionRecord.id)
                    .limit(1)
                )
                if record is None:
                    return None
                return _read_transaction(session, record)
        except Exception as exc:
            raise JournalError('journal health check failed') from exc

    @property
    def available(self) -> bool:
        return self._database.initialized

    def create_transaction(
        self, root: Path, operations: Sequence[RenameIntent]
    ) -> RenameTransaction:
        self._ensure_available()
        transaction_id = uuid.uuid4().hex
        now = datetime.now(UTC)
        normalized_root = _absolute_path(root)
        try:
            with self._database.session() as session:
                # Serialize the health check and transaction intent.  Two
                # independent Explorer launches must not both observe an
                # empty journal and then commit overlapping PENDING rows.
                session.execute(text('BEGIN IMMEDIATE'))
                unresolved_id = session.scalar(
                    select(RenameTransactionRecord.id)
                    .where(_unresolved_condition())
                    .limit(1)
                )
                if unresolved_id is not None:
                    raise JournalError(
                        '已有未解决的重命名事务，已阻止新的文件系统修改。'
                    )
                session.add(
                    RenameTransactionRecord(
                        id=transaction_id,
                        root=str(normalized_root),
                        created_at=now,
                        completed_at=None,
                        status=TransactionStatus.PENDING.value,
                    )
                )
                for sequence, intent in enumerate(operations, start=1):
                    source, target = intent[:2]
                    session.add(
                        RenameOperationRecord(
                            transaction_id=transaction_id,
                            sequence=sequence,
                            source_path=str(_absolute_path(source)),
                            target_path=str(_absolute_path(target)),
                            source_identity=json.dumps(intent[2]) if len(intent) == 3 else None,
                            status=ExecutionStatus.PENDING.value,
                            error=None,
                            executed_at=None,
                            undo_status=UndoStatus.PENDING.value,
                            undo_error=None,
                            undone_at=None,
                        )
                    )
                session.commit()
        except JournalError:
            raise
        except Exception as exc:
            logger.exception('Could not create rename transaction journal %s', transaction_id)
            raise JournalError('无法建立重命名事务日志，未执行任何文件操作。') from exc
        return self.get_transaction(transaction_id)

    def get_transaction(self, transaction_id: str) -> RenameTransaction:
        self._ensure_available()
        try:
            with self._database.session() as session:
                record = session.get(RenameTransactionRecord, transaction_id)
                if record is None:
                    raise JournalError(f'找不到重命名事务日志：{transaction_id}')
                return _read_transaction(session, record)
        except JournalError:
            raise
        except Exception as exc:
            logger.exception('Could not read rename transaction journal %s', transaction_id)
            raise JournalError('无法读取重命名事务日志。') from exc

    def newer_rename(self, transaction_id: str, paths: Sequence[Path]) -> Path | None:
        """Check path reuse in insertion order, even with clock changes or legacy rows."""
        self._ensure_available()
        keys = {ntpath.normcase(str(path)) for path in paths}
        op = RenameOperationRecord
        latest = (
            select(func.max(op.id)).where(op.transaction_id == transaction_id).scalar_subquery()
        )
        query = (
            select(op.source_path, op.target_path)
            .where(
                op.id > latest,
                op.status == ExecutionStatus.SUCCESS.value,
                op.undo_status != UndoStatus.SUCCESS.value,
            )
            .execution_options(yield_per=256)
        )
        with self._database.session() as session:
            for source, target in session.execute(query):
                for path in (source, target):
                    if ntpath.normcase(path) in keys:
                        return Path(path)
        return None

    def list_transactions(
        self, *, limit: int, offset: int = 0
    ) -> tuple[RenameTransactionSummary, ...]:
        """Read a bounded page of transaction headers in deterministic order."""
        self._ensure_available()
        if not 1 <= limit <= 100:
            raise ValueError('transaction page size must be between 1 and 100')
        if offset < 0:
            raise ValueError('transaction page offset must not be negative')
        try:
            with self._database.session() as session:
                # Page the headers first, so older batches never have to load
                # their paths or count their operations for this page.
                record = RenameTransactionRecord
                page = (
                    select(record)
                    .order_by(record.created_at.desc(), record.id.desc())
                    .limit(limit)
                    .offset(offset)
                    .subquery()
                )
                header = aliased(record, page)
                op = RenameOperationRecord
                # Use the (transaction_id, sequence) index to sample just one
                # pair per batch. Keep empty and older journals in the list.
                belongs = op.transaction_id == header.id
                count = select(func.count()).where(belongs).correlate(header)
                first = (
                    select(op.id).where(belongs).order_by(op.sequence).limit(1).correlate(header)
                )
                rows = session.execute(
                    select(header, count.scalar_subquery(), op.source_path, op.target_path)
                    .outerjoin(op, op.id == first.scalar_subquery())
                    .order_by(header.created_at.desc(), header.id.desc())
                )
                return tuple(
                    _to_transaction_summary(record, int(total), source, target)
                    for record, total, source, target in rows
                )
        except ValueError:
            raise
        except Exception as exc:
            logger.exception('Could not list rename transaction journal history')
            raise JournalError('无法读取重命名历史。') from exc

    def latest_undoable_summary(self) -> UndoSummary | None:
        """Read only the values needed by the two windows' undo controls."""
        self._ensure_available()
        try:
            with self._database.session() as session:
                batch = _latest_undoable().subquery()
                pending = _pending_operations(batch.c.id)
                count = select(func.count()).where(*pending)
                next_path = (
                    select(RenameOperationRecord.target_path)
                    .where(*pending)
                    .order_by(RenameOperationRecord.sequence.desc())
                    .limit(1)
                )
                result = session.execute(
                    select(
                        batch.c.id, batch.c.root, batch.c.created_at,
                        count.scalar_subquery(), next_path.scalar_subquery(),
                    )
                ).first()
                if result is None:
                    return None
                key, root, created_at, total, path = result
                return UndoSummary(
                    key, Path(root), _as_utc(created_at), int(total), Path(path).name
                )
        except Exception as exc:
            raise JournalError('无法读取最近可撤销的重命名记录。') from exc

    def latest_undoable(self) -> RenameTransaction | None:
        self._ensure_available()
        try:
            with self._database.session() as session:
                record = session.scalar(_latest_undoable())
                return _read_transaction(session, record) if record is not None else None
        except Exception as exc:
            logger.exception('Could not find latest undoable rename transaction')
            raise JournalError('无法读取最近一次可撤销的重命名事务。') from exc

    def mark_operation_success(self, transaction_id: str, sequence: int, when: datetime) -> None:
        self._write_operation(
            transaction_id,
            sequence,
            {'status': ExecutionStatus.SUCCESS.value, 'executed_at': when},
        )

    def record_execution_failure(
        self,
        transaction_id: str,
        sequence: int,
        error: str,
        status: TransactionStatus,
        when: datetime,
    ) -> None:
        self._ensure_available()
        try:
            with self._database.session() as session:
                operation = _operation_or_raise(session, transaction_id, sequence)
                operation.status = ExecutionStatus.FAILED.value
                operation.error = error
                operation.executed_at = when
                later = session.scalars(
                    select(RenameOperationRecord).where(
                        RenameOperationRecord.transaction_id == transaction_id,
                        RenameOperationRecord.sequence > sequence,
                    )
                ).all()
                for pending in later:
                    pending.status = ExecutionStatus.NOT_EXECUTED.value
                    pending.error = '前一项重命名失败，后续操作未执行。'
                transaction = session.get(RenameTransactionRecord, transaction_id)
                if transaction is None:
                    raise JournalError(f'找不到重命名事务日志：{transaction_id}')
                transaction.status = status.value
                transaction.completed_at = when
                session.commit()
        except JournalError:
            raise
        except Exception as exc:
            logger.exception(
                'Could not persist failed rename operation %s/%s',
                transaction_id,
                sequence,
            )
            raise JournalError('重命名失败状态无法写入事务日志。') from exc

    def mark_transaction_completed(self, transaction_id: str, when: datetime) -> None:
        self._write_transaction(
            transaction_id,
            {'status': TransactionStatus.COMPLETED.value, 'completed_at': when},
        )

    def mark_recovery_required(
        self, transaction_id: str, sequence: int | None, error: str, when: datetime
    ) -> None:
        self._ensure_available()
        try:
            with self._database.session() as session:
                transaction = session.get(RenameTransactionRecord, transaction_id)
                if transaction is None:
                    raise JournalError(f'找不到重命名事务日志：{transaction_id}')
                transaction.status = TransactionStatus.RECOVERY_REQUIRED.value
                transaction.recovery_stage = 'forward'
                transaction.recovery_error = error
                transaction.recovery_sequence = sequence
                if sequence is not None:
                    _operation_or_raise(session, transaction_id, sequence)
                session.commit()
        except JournalError:
            raise
        except Exception as exc:
            logger.exception(
                'Could not mark transaction %s as recovery-required',
                transaction_id,
            )
            raise JournalError('事务日志无法标记为需要恢复。') from exc

    def begin_undo(self, transaction_id: str, when: datetime) -> None:
        """Atomically reserve mutation ownership before any reverse filesystem operation."""
        self._ensure_available()
        try:
            with self._database.session() as session:
                transaction = _lock_undo_candidate(session, transaction_id)
                if session.scalar(
                    select(RenameOperationRecord.id).where(*_pending_operations(transaction_id))
                    .limit(1)
                ) is None:
                    raise JournalError("该批次没有可撤销的项目。")
                transaction.undo_state = UndoTransactionState.IN_PROGRESS.value
                transaction.undo_started_at = when
                transaction.undo_completed_at = None
                transaction.recovery_stage = 'undo'
                transaction.recovery_error = None
                transaction.recovery_sequence = None
                session.commit()
        except JournalError:
            raise
        except Exception as exc:
            raise JournalError('无法写入撤销意图，未执行任何撤销文件操作。') from exc

    def mark_undo_conflicts(self, transaction_id: str, errors: Mapping[int, str]) -> None:
        """Persist one failed preflight, leaving previously restored rows untouched."""
        self._ensure_available()
        try:
            with self._database.session() as session:
                _lock_undo_candidate(session, transaction_id)
                pending = session.scalars(
                    select(RenameOperationRecord).where(*_pending_operations(transaction_id))
                ).all()
                if not pending or {op.sequence for op in pending} != errors.keys():
                    raise JournalError("待撤销项目已变化，未保存冲突记录。")
                for operation in pending:
                    operation.undo_status = UndoStatus.CONFLICT.value
                    operation.undo_error = errors[operation.sequence]
                session.commit()
        except JournalError:
            raise
        except Exception as exc:
            raise JournalError("无法保存撤销冲突记录。") from exc

    def mark_undo_recovery_required(
        self, transaction_id: str, sequence: int | None, error: str, when: datetime
    ) -> None:
        self._ensure_available()
        try:
            with self._database.session() as session:
                transaction = session.get(RenameTransactionRecord, transaction_id)
                if transaction is None:
                    raise JournalError(f'找不到重命名事务日志：{transaction_id}')
                transaction.undo_state = UndoTransactionState.RECOVERY_REQUIRED.value
                transaction.recovery_stage = 'undo'
                transaction.recovery_error = error
                transaction.recovery_sequence = sequence
                if sequence is not None:
                    _operation_or_raise(session, transaction_id, sequence)
                session.commit()
        except JournalError:
            raise
        except Exception as exc:
            logger.exception(
                'Could not mark undo recovery for transaction %s',
                transaction_id,
            )
            raise JournalError('事务日志无法标记为需要恢复。') from exc

    def mark_undo_success(self, transaction_id: str, sequence: int, when: datetime) -> None:
        self._write_operation(
            transaction_id,
            sequence,
            {
                'undo_status': UndoStatus.SUCCESS.value,
                'undone_at': when,
                'undo_error': None,
            },
        )

    def record_undo_failure(
        self, transaction_id: str, sequence: int, error: str, when: datetime
    ) -> None:
        self._ensure_available()
        try:
            with self._database.session() as session:
                operation = _operation_or_raise(session, transaction_id, sequence)
                operation.undo_status = UndoStatus.FAILED.value
                operation.undo_error = error
                transaction = session.get(RenameTransactionRecord, transaction_id)
                if transaction is None:
                    raise JournalError(f'找不到重命名事务日志：{transaction_id}')
                transaction.status = TransactionStatus.UNDO_PARTIAL.value
                transaction.undo_state = UndoTransactionState.PARTIAL.value
                transaction.undo_completed_at = when
                transaction.recovery_stage = None
                transaction.recovery_error = None
                transaction.recovery_sequence = None
                session.commit()
        except JournalError:
            raise
        except Exception as exc:
            logger.exception(
                'Could not persist failed undo operation %s/%s',
                transaction_id,
                sequence,
            )
            raise JournalError('撤销失败状态无法写入事务日志。') from exc

    def mark_transaction_undone(self, transaction_id: str, when: datetime) -> None:
        self._write_transaction(
            transaction_id,
            {
                'status': TransactionStatus.UNDONE.value,
                'undo_state': UndoTransactionState.SUCCESS.value,
                'undo_completed_at': when,
                'recovery_stage': None,
                'recovery_error': None,
                'recovery_sequence': None,
            },
        )

    def _write_operation(
        self, transaction_id: str, sequence: int, values: dict[str, object]
    ) -> None:
        self._ensure_available()
        try:
            with self._database.session() as session:
                operation = _operation_or_raise(session, transaction_id, sequence)
                for key, value in values.items():
                    setattr(operation, key, value)
                session.commit()
        except JournalError:
            raise
        except Exception as exc:
            logger.exception(
                'Could not update rename operation %s/%s',
                transaction_id,
                sequence,
            )
            raise JournalError('重命名事务日志更新失败。') from exc

    def _write_transaction(self, transaction_id: str, values: dict[str, object]) -> None:
        self._ensure_available()
        try:
            with self._database.session() as session:
                transaction = session.get(RenameTransactionRecord, transaction_id)
                if transaction is None:
                    raise JournalError(f'找不到重命名事务日志：{transaction_id}')
                for key, value in values.items():
                    setattr(transaction, key, value)
                session.commit()
        except JournalError:
            raise
        except Exception as exc:
            logger.exception('Could not update rename transaction %s', transaction_id)
            raise JournalError('重命名事务日志更新失败。') from exc

    def _ensure_available(self) -> None:
        if not self.available:
            raise JournalUnavailableError('事务日志不可用，已禁止文件系统重命名。')


def _lock_undo_candidate(session: Session, transaction_id: str) -> RenameTransactionRecord:
    """Serialize preflight diagnostics and undo intent against other writers."""
    session.execute(text("BEGIN IMMEDIATE"))
    if session.scalar(
        select(RenameTransactionRecord.id).where(_unresolved_condition()).limit(1)
    ) is not None:
        raise JournalError("有待核对的重命名记录，已暂停撤销。")
    transaction = session.get(RenameTransactionRecord, transaction_id)
    if transaction is None:
        raise JournalError(f"找不到重命名批次 {transaction_id}")
    if transaction.status not in {
        TransactionStatus.COMPLETED.value,
        TransactionStatus.PARTIAL.value,
        TransactionStatus.UNDO_PARTIAL.value,
    }:
        raise JournalError("当前批次无法撤销。")
    return transaction


def _pending_operations(transaction_id):
    return (
        RenameOperationRecord.transaction_id == transaction_id,
        RenameOperationRecord.status == ExecutionStatus.SUCCESS.value,
        RenameOperationRecord.undo_status != UndoStatus.SUCCESS.value,
    )


def _latest_undoable():
    # Match history's tie-breaker. Older journals have a NULL undo_state,
    # which NOT IN alone would silently omit.
    header = RenameTransactionRecord
    eligible = (
        TransactionStatus.COMPLETED.value,
        TransactionStatus.PARTIAL.value,
        TransactionStatus.UNDO_PARTIAL.value,
    )
    pending = select(1).where(*_pending_operations(header.id)).exists()
    return (
        select(header)
        .where(
            # Completed batches are common. Prefer reading newest first and
            # stopping at the first match over sorting all matching statuses.
            func.likely(header.status.in_(eligible)),
            or_(header.undo_state.is_(None), header.undo_state.not_in(_UNRESOLVED_UNDO_STATES)),
            pending,
        )
        .order_by(header.created_at.desc(), header.id.desc())
        .limit(1)
    )


def _unresolved_condition():
    """Shared durable mutation guard for forward creation and undo reservation."""
    return or_(
        RenameTransactionRecord.status.in_(
            [TransactionStatus.PENDING.value, TransactionStatus.RECOVERY_REQUIRED.value]
        ),
        RenameTransactionRecord.undo_state.in_(_UNRESOLVED_UNDO_STATES),
    )


def _operation_or_raise(
    session: Session, transaction_id: str, sequence: int
) -> RenameOperationRecord:
    operation = session.scalar(
        select(RenameOperationRecord).where(
            RenameOperationRecord.transaction_id == transaction_id,
            RenameOperationRecord.sequence == sequence,
        )
    )
    if operation is None:
        raise JournalError(f'找不到重命名操作：{transaction_id}/{sequence}')
    return operation


def _read_identity(value: str | None) -> DirectoryIdentity | None:
    if value is None:
        return None
    device, index, birth_ns = json.loads(value)
    return device, index, birth_ns


def _read_transaction(session: Session, record: RenameTransactionRecord) -> RenameTransaction:
    operations = session.scalars(
        select(RenameOperationRecord)
        .where(RenameOperationRecord.transaction_id == record.id)
        .order_by(RenameOperationRecord.sequence)
    )
    return RenameTransaction(
        transaction_id=record.id,
        root=Path(record.root),
        created_at=_as_utc(record.created_at),
        completed_at=_as_utc(record.completed_at) if record.completed_at else None,
        status=TransactionStatus(record.status),
        recovery_stage=record.recovery_stage,
        recovery_error=record.recovery_error,
        recovery_sequence=record.recovery_sequence,
        undo_state=UndoTransactionState(record.undo_state) if record.undo_state else None,
        undo_started_at=_as_utc(record.undo_started_at) if record.undo_started_at else None,
        undo_completed_at=_as_utc(record.undo_completed_at) if record.undo_completed_at else None,
        operations=tuple(
            RenameOperation(
                operation_id=operation.id,
                transaction_id=record.id,
                sequence=operation.sequence,
                source_path=Path(operation.source_path),
                target_path=Path(operation.target_path),
                source_identity=_read_identity(operation.source_identity),
                status=ExecutionStatus(operation.status),
                error=operation.error,
                executed_at=_as_utc(operation.executed_at) if operation.executed_at else None,
                undo_status=UndoStatus(operation.undo_status),
                undo_error=operation.undo_error,
                undone_at=_as_utc(operation.undone_at) if operation.undone_at else None,
            )
            for operation in operations
        ),
    )


def _to_transaction_summary(
    record: RenameTransactionRecord,
    operation_count: int,
    source: str | None,
    target: str | None,
) -> RenameTransactionSummary:
    return RenameTransactionSummary(
        transaction_id=record.id,
        root=Path(record.root),
        created_at=_as_utc(record.created_at),
        status=TransactionStatus(record.status),
        undo_state=UndoTransactionState(record.undo_state) if record.undo_state else None,
        operation_count=operation_count,
        first_source_name=Path(source).name if source else "",
        first_target_name=Path(target).name if target else "",
    )


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _absolute_path(path: Path) -> Path:
    """Normalize lexically without following a possibly changed child link."""
    return Path(path).expanduser().absolute()
