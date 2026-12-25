"""Safe execution of already validated RenamePlan objects."""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol

from dlsite_organizer.domain.naming import sanitize_windows_name
from dlsite_organizer.domain.organizer import RenamePlan, RenamePlanStatus
from dlsite_organizer.domain.rename_execution import (
    ExecutionStatus,
    RenameExecutionResult,
    RenameOperation,
    RenameTransaction,
    TransactionStatus,
)
from dlsite_organizer.persistence.rename_journal import RenameJournal
from dlsite_organizer.services.mutation_gate import MutationGate, shared_mutation_gate
from dlsite_organizer.services.mutation_history import (
    MutationHistoryChanged,
    notify_mutation_history_changed,
)
from dlsite_organizer.services.rename_paths import (
    DirectoryIdentity,
    RenamePreconditionError,
    absolute_path,
    batch_conflicts,
    check_destination,
    directory_identity,
    path_key,
)

logger = logging.getLogger(__name__)

ExecutionProgressCallback = Callable[[int, int, Path, Path], None]


class RenameFilesystem(Protocol):
    """Minimal mutation seam used by the executor and deterministic tests."""

    def rename(self, source: Path, target: Path) -> None:
        """Perform one same-parent rename without replacing the target."""
        ...


class LocalRenameFilesystem:
    """Use the standard same-filesystem Path.rename primitive."""

    def rename(self, source: Path, target: Path) -> None:
        # The preflight check is repeated at the mutation seam.  On Windows,
        # Path.rename maps to a non-replacing rename operation.  The explicit
        # check also gives test doubles and non-Windows runs the same policy.
        if os.path.lexists(target):
            raise FileExistsError(str(target))
        source.rename(target)


class RenameExecutor:
    """Execute only confirmed READY plans after a batch-wide revalidation."""

    def __init__(
        self,
        journal: RenameJournal | None,
        *,
        filesystem: RenameFilesystem | None = None,
        case_insensitive: bool = True,
        mutation_history_changed: MutationHistoryChanged | None = None,
        mutation_gate: MutationGate | None = None,
    ) -> None:
        self._journal = journal
        self._filesystem = filesystem or LocalRenameFilesystem()
        self._case_insensitive = case_insensitive
        self._mutation_history_changed = mutation_history_changed
        self._mutation_gate = mutation_gate or shared_mutation_gate()

    @property
    def mutation_gate(self) -> MutationGate:
        """Return the gate protecting this executor's complete transactions."""
        return self._mutation_gate

    @property
    def available(self) -> bool:
        """Whether a durable journal is available for a mutation."""
        return (
            self._journal is not None
            and _journal_available(self._journal)
            and (os.name == 'nt' or not isinstance(self._filesystem, LocalRenameFilesystem))
        )

    def unresolved_transaction(self) -> RenameTransaction | None:
        if self._journal is None or not _journal_available(self._journal):
            return None
        return self._journal.find_unresolved_transaction()

    def execute(
        self,
        root_path: Path | str,
        plans: Sequence[RenamePlan],
        *,
        confirmed: bool = False,
        progress_callback: ExecutionProgressCallback | None = None,
    ) -> RenameExecutionResult:
        """Serialize and execute one complete rename transaction."""
        with self._mutation_gate.acquire():
            return self._execute(
                root_path,
                plans,
                confirmed=confirmed,
                progress_callback=progress_callback,
            )

    def reapply(
        self,
        transaction: RenameTransaction,
        *,
        confirmed: bool = False,
        progress_callback: ExecutionProgressCallback | None = None,
    ) -> RenameExecutionResult:
        """Repeat the confirmed names as a fresh batch, preserving the undone record."""
        def reject(message: str) -> RenameExecutionResult:
            return RenameExecutionResult(
                status=TransactionStatus.FAILED, transaction=None, error=message,
            )

        if not confirmed:
            return reject("尚未确认重新应用。")
        if self._journal is None or not self.available:
            return reject("重命名记录暂不可用，已暂停重新应用。")
        with self._mutation_gate.acquire():
            try:
                current = self._journal.get_transaction(transaction.transaction_id)
                if current != transaction:
                    return reject("批次记录已变化，请重新核对后再应用。")
                operations = current.reapply_operations
                if not operations:
                    return reject("这个批次没有可重新应用的项目。")
                reused = self._journal.newer_rename(
                    current.transaction_id, [op.source_path for op in operations],
                )
            except Exception:
                logger.exception("Could not verify journal before reapplying a rename")
                return reject("无法核对重命名记录，已暂停重新应用。")
            if reused is not None:
                return reject(f"后续批次使用了“{reused.name}”，请先撤销相关批次。")
            plans = tuple(
                RenamePlan(
                    source_path=op.source_path, current_name=op.source_path.name,
                    target_path=op.target_path, proposed_name=op.target_path.name,
                    work_code=None, work=None, status=RenamePlanStatus.READY,
                )
                for op in operations
            )
            return self._execute(
                current.root, plans, confirmed=True, progress_callback=progress_callback,
                expected_identities={
                    op.source_path: op.source_identity for op in operations
                    if op.source_identity is not None
                },
            )

    def _execute(
        self,
        root_path: Path | str,
        plans: Sequence[RenamePlan],
        *,
        expected_identities: Mapping[Path, DirectoryIdentity] | None = None,
        confirmed: bool = False,
        progress_callback: ExecutionProgressCallback | None = None,
    ) -> RenameExecutionResult:
        """Execute a selected batch, or return a no-mutation rejection.

        Confirmation is an explicit application input, not inferred from the
        presence of plans.  The journal intent is committed before the first
        filesystem mutation, and every successful mutation is committed before
        the next one starts.
        """
        ordered = tuple(sorted(plans, key=self._plan_sort_key))
        if not ordered:
            return RenameExecutionResult(
                status=TransactionStatus.FAILED,
                transaction=None,
                error='未选择要重命名的文件夹。',
            )
        if not confirmed:
            return self._no_mutation_result(
                ordered,
                ExecutionStatus.REJECTED,
                '尚未确认重命名。',
            )
        if any(plan.status is not RenamePlanStatus.READY for plan in ordered):
            return self._no_mutation_result(
                ordered,
                ExecutionStatus.REJECTED,
                '选中的项目中有无法重命名的文件夹。',
            )
        if self._journal is None or not _journal_available(self._journal):
            return self._no_mutation_result(
                ordered,
                ExecutionStatus.REJECTED,
                '重命名记录暂不可用，已暂停重命名。',
            )
        assert self._journal is not None
        if os.name != 'nt' and isinstance(self._filesystem, LocalRenameFilesystem):
            return self._no_mutation_result(
                ordered, ExecutionStatus.REJECTED, '仅支持在 Windows 上重命名文件夹。'
            )
        try:
            unresolved = self._journal.find_unresolved_transaction()
        except Exception:
            logger.exception('Could not read journal before rename')
            return self._no_mutation_result(
                ordered, ExecutionStatus.REJECTED, '无法读取重命名记录，已暂停重命名。'
            )
        if unresolved is not None:
            logger.warning('Unresolved rename transaction=%s', unresolved.transaction_id)
            return self._no_mutation_result(
                ordered, ExecutionStatus.REJECTED, '请在重命名历史中核对上次操作。'
            )
        root = absolute_path(root_path)
        checks = _preflight(
            root, ordered, case_insensitive=self._case_insensitive,
            expected_identities=expected_identities,
        )
        issues = checks.issues
        if issues:
            logger.warning(
                'Rename batch preflight rejected: root=%s operations=%d issues=%s',
                root,
                len(ordered),
                issues,
            )
            first = min(issues)
            message = f"整批未执行。{ordered[first - 1].source_path.name} · {issues[first]}"
            if len(issues) > 1:
                message += f" 另有 {len(issues) - 1} 项需要检查。"
            return RenameExecutionResult(
                status=TransactionStatus.FAILED,
                transaction=None,
                operations=tuple(
                    _uncommitted_operation(
                        plan,
                        index,
                        ExecutionStatus.PRECONDITION_FAILED,
                        issues.get(index, '同批其他项目未通过检查，未重命名。'),
                    )
                    for index, plan in enumerate(ordered, start=1)
                ),
                error=message,
            )

        try:
            transaction = self._journal.create_transaction(
                root,
                tuple(
                    (plan.source_path, _require_target(plan), checks.sources[index])
                    for index, plan in enumerate(ordered, start=1)
                ),
            )
        except Exception:
            logger.exception('Could not create journal before rename mutation')
            return RenameExecutionResult(
                status=TransactionStatus.FAILED,
                transaction=None,
                operations=tuple(
                    _uncommitted_operation(
                        plan,
                        index,
                        ExecutionStatus.REJECTED,
                        '未能保存重命名记录。',
                    )
                    for index, plan in enumerate(ordered, start=1)
                ),
                error='无法保存重命名记录，整批未执行。',
            )

        logger.info(
            'Starting rename transaction id=%s root=%s operation_count=%d',
            transaction.transaction_id,
            root,
            len(ordered),
        )
        current_operations = list(transaction.operations)
        for index, operation in enumerate(transaction.operations):
            if progress_callback is not None:
                progress_callback(
                    index + 1,
                    len(transaction.operations),
                    operation.source_path,
                    operation.target_path,
                )
            try:
                _validate_before_rename(root, operation, checks, self._case_insensitive)
                self._filesystem.rename(operation.source_path, operation.target_path)
            except Exception as exc:
                error = _filesystem_error(exc, operation.source_path, operation.target_path)
                logger.exception(
                    'Rename failed transaction=%s sequence=%d source=%s target=%s',
                    transaction.transaction_id,
                    operation.sequence,
                    operation.source_path,
                    operation.target_path,
                )
                current_operations[index] = replace(
                    operation,
                    status=(
                        ExecutionStatus.PRECONDITION_FAILED
                        if isinstance(exc, RenamePreconditionError)
                        else ExecutionStatus.FAILED
                    ),
                    error=error,
                )
                status = (
                    TransactionStatus.PARTIAL
                    if any(item.status is ExecutionStatus.SUCCESS for item in current_operations)
                    else TransactionStatus.FAILED
                )
                try:
                    self._journal.record_execution_failure(
                        transaction.transaction_id,
                        operation.sequence,
                        error,
                        status,
                        _now(),
                    )
                    self._notify_mutation_history_changed()
                except Exception as journal_exc:
                    return self._recovery_result(
                        transaction,
                        current_operations,
                        operation.sequence,
                        f'{error} 未能记录本次失败。{journal_exc}',
                    )
                snapshot = self._read_transaction_or_local(
                    transaction.transaction_id,
                    transaction,
                    current_operations,
                )
                logger.info(
                    'Rename transaction=%s stopped status=%s',
                    transaction.transaction_id,
                    status,
                )
                return RenameExecutionResult(
                    status=status,
                    transaction=snapshot,
                    operations=snapshot.operations,
                    error='重命名已停止，后续操作未执行。',
                )

            current_operations[index] = replace(
                operation,
                status=ExecutionStatus.SUCCESS,
                executed_at=_now(),
            )
            try:
                self._journal.mark_operation_success(
                    transaction.transaction_id,
                    operation.sequence,
                    current_operations[index].executed_at or _now(),
                )
            except Exception as exc:
                recovery_error = f'文件夹已改名，结果未能保存。请核对路径。{exc}'
                return self._recovery_result(
                    transaction,
                    current_operations,
                    operation.sequence,
                    recovery_error,
                )
            logger.info(
                'Rename succeeded transaction=%s sequence=%d source=%s target=%s',
                transaction.transaction_id,
                operation.sequence,
                operation.source_path,
                operation.target_path,
            )

        try:
            self._journal.mark_transaction_completed(transaction.transaction_id, _now())
            self._notify_mutation_history_changed()
        except Exception as exc:
            return self._recovery_result(
                transaction,
                current_operations,
                None,
                f'文件夹已全部改名，批次状态未能保存。{exc}',
            )
        snapshot = self._read_transaction_or_local(
            transaction.transaction_id,
            transaction,
            current_operations,
        )
        logger.info('Rename transaction completed id=%s', transaction.transaction_id)
        return RenameExecutionResult(
            status=TransactionStatus.COMPLETED,
            transaction=snapshot,
            operations=snapshot.operations,
        )

    def _plan_sort_key(self, plan: RenamePlan) -> tuple[str, str]:
        return (
            path_key(absolute_path(plan.source_path), self._case_insensitive),
            plan.current_name,
        )

    def _no_mutation_result(
        self,
        plans: Sequence[RenamePlan],
        status: ExecutionStatus,
        error: str,
    ) -> RenameExecutionResult:
        return RenameExecutionResult(
            status=TransactionStatus.FAILED,
            transaction=None,
            operations=tuple(
                _uncommitted_operation(plan, index, status, error)
                for index, plan in enumerate(plans, start=1)
            ),
            error=error,
        )

    def _read_transaction_or_local(
        self,
        transaction_id: str,
        original: RenameTransaction,
        operations: Sequence[RenameOperation],
    ) -> RenameTransaction:
        assert self._journal is not None
        try:
            return self._journal.get_transaction(transaction_id)
        except Exception:
            logger.exception('Could not read transaction snapshot %s', transaction_id)
            return replace(original, operations=tuple(operations))

    def _recovery_result(
        self,
        transaction: RenameTransaction,
        operations: Sequence[RenameOperation],
        sequence: int | None,
        error: str,
    ) -> RenameExecutionResult:
        assert self._journal is not None
        logger.critical(
            'Rename transaction requires recovery id=%s root=%s sequence=%s',
            transaction.transaction_id,
            transaction.root,
            sequence,
            exc_info=True,
        )
        try:
            self._journal.mark_recovery_required(
                transaction.transaction_id,
                sequence,
                error,
                _now(),
            )
            self._notify_mutation_history_changed()
        except Exception:
            logger.critical(
                'Could not persist recovery-required state transaction=%s',
                transaction.transaction_id,
                exc_info=True,
            )
        snapshot = self._read_transaction_or_local(
            transaction.transaction_id,
            replace(transaction, status=TransactionStatus.RECOVERY_REQUIRED),
            operations,
        )
        return RenameExecutionResult(
            status=TransactionStatus.RECOVERY_REQUIRED,
            transaction=snapshot,
            operations=snapshot.operations,
            error=error,
        )

    def _notify_mutation_history_changed(self) -> None:
        notify_mutation_history_changed(
            self._mutation_history_changed,
            logger=logger,
        )


@dataclass(frozen=True)
class _RenamePreflight:
    issues: dict[int, str]
    root_identity: DirectoryIdentity | None
    sources: dict[int, DirectoryIdentity]


def _preflight(
    root: Path,
    plans: Sequence[RenamePlan],
    *,
    case_insensitive: bool,
    expected_identities: Mapping[Path, DirectoryIdentity] | None = None,
) -> _RenamePreflight:
    issues: dict[int, str] = {}
    paths: dict[int, tuple[Path, Path]] = {}
    try:
        root_identity = directory_identity(root, "根目录")
        root_key = path_key(root, case_insensitive)
    except (OSError, RuntimeError) as exc:
        return _RenamePreflight(
            {i: str(exc) for i in range(1, len(plans) + 1)}, None, {},
        )
    identities: dict[int, DirectoryIdentity] = {}
    for index, plan in enumerate(plans, start=1):
        if plan.status is not RenamePlanStatus.READY:
            issues[index] = "这个文件夹无法重命名。"
            continue
        if plan.target_path is None:
            issues[index] = "缺少目标路径。"
            continue
        source = absolute_path(plan.source_path)
        target = absolute_path(plan.target_path)
        if not target.name or sanitize_windows_name(target.name) != target.name:
            issues[index] = "目标名称不是有效的 Windows 文件夹名。"
            continue
        try:
            if path_key(source.parent, case_insensitive) != root_key:
                issues[index] = "源文件夹不在根目录下。"
                continue
            if path_key(target.parent, case_insensitive) != root_key:
                issues[index] = "目标文件夹不在根目录下。"
                continue
            identities[index] = directory_identity(source, "源文件夹")
            if expected_identities is not None:
                expected = expected_identities.get(source)
                if expected is not None and identities[index] != expected:
                    raise RenamePreconditionError("源文件夹已被替换。")
            paths[index] = source, target
        except RenamePreconditionError as exc:
            issues[index] = str(exc)
        except (OSError, RuntimeError) as exc:
            issues[index] = f"无法检查文件夹。{exc}"

    issues.update(batch_conflicts(root, paths, case_insensitive))
    return _RenamePreflight(issues, root_identity, identities)


def _uncommitted_operation(
    plan: RenamePlan,
    sequence: int,
    status: ExecutionStatus,
    error: str,
) -> RenameOperation:
    target = plan.target_path or plan.source_path
    return RenameOperation(
        transaction_id='',
        sequence=sequence,
        source_path=absolute_path(plan.source_path),
        target_path=absolute_path(target),
        status=status,
        error=error,
    )


def _require_target(plan: RenamePlan) -> Path:
    if plan.target_path is None:
        raise ValueError('READY plan has no target path')
    return absolute_path(plan.target_path)


def _journal_available(journal: RenameJournal) -> bool:
    try:
        return journal.available
    except Exception:
        logger.exception('Could not inspect journal availability')
        return False


def _filesystem_error(exc: Exception, source: Path, target: Path) -> str:
    if isinstance(exc, RenamePreconditionError):
        return str(exc)
    if isinstance(exc, FileExistsError):
        return f'目标已存在，未覆盖“{target.name}”。'
    if isinstance(exc, FileNotFoundError):
        return f'源文件夹“{source.name}”已不存在。'
    if isinstance(exc, PermissionError):
        return f'没有权限重命名：{source}'
    if isinstance(exc, OSError):
        return f'文件系统错误：{exc}'
    return f'重命名异常：{exc}'


def _now():
    from datetime import UTC, datetime

    return datetime.now(UTC)


def _validate_before_rename(
    root: Path, operation: RenameOperation, checks: _RenamePreflight, case_insensitive: bool,
) -> None:
    """Detect replacement since preflight. The following OS rename is still path-based."""
    source, target = operation.source_path, operation.target_path
    if directory_identity(root, "根目录") != checks.root_identity:
        raise RenamePreconditionError("根目录已被替换。")
    root_key = path_key(root, case_insensitive)
    if any(path_key(path.parent, case_insensitive) != root_key for path in (source, target)):
        raise RenamePreconditionError("源文件夹或目标位置已离开根目录。")
    if directory_identity(source, "源文件夹") != checks.sources[operation.sequence]:
        raise RenamePreconditionError("源文件夹已被替换。")
    if not target.name or sanitize_windows_name(target.name) != target.name:
        raise RenamePreconditionError("目标名称不是有效的 Windows 文件夹名。")
    check_destination(root, source, target, case_insensitive)
