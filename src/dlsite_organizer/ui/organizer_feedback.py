"""One set of journal facts for the organizer's progress banner and final summary."""

from dataclasses import dataclass

from dlsite_organizer.domain.rename_execution import (
    RenameExecutionResult,
    TransactionStatus,
    UndoResult,
)


@dataclass(frozen=True, slots=True)
class OperationFeedback:
    title: str
    message: str
    state: str


def operation_feedback(result: RenameExecutionResult | UndoResult) -> OperationFeedback:
    undo = isinstance(result, UndoResult)
    status = result.status
    if status is TransactionStatus.RECOVERY_REQUIRED:
        return OperationFeedback(
            "需要核对文件夹", "文件夹与记录可能不一致。请在历史中核对路径。", "error",
        )
    if status is TransactionStatus.FAILED and (undo or result.transaction is None):
        # A rejected retry can still carry successful undo rows from earlier attempts.
        title = "撤销未执行" if undo else "重命名未执行"
        return OperationFeedback(title, result.error or title, "error")

    completed = result.success_count
    failed = result.failed_count
    label = "已恢复" if undo else "已重命名"
    parts = [f"{label} {completed} 项"] if completed else []
    if failed:
        action = "撤销" if undo else "重命名"
        parts.append(f"{'' if completed else action}失败 {failed} 项")
    if isinstance(result, UndoResult):
        pending = result.pending_count
        if pending:
            parts.append(f"剩余可撤销 {pending} 项")
    elif remaining := result.not_executed_count:
        parts.append(f"未执行 {remaining} 项")

    if status in {TransactionStatus.UNDONE, TransactionStatus.COMPLETED}:
        title = "撤销已完成" if undo else "重命名已完成"
        state = "success"
    elif status in {TransactionStatus.PARTIAL, TransactionStatus.UNDO_PARTIAL}:
        title = "撤销未全部完成" if undo else "重命名未全部完成"
        state = "warning"
    else:
        title = "撤销失败" if undo else "重命名失败"
        state = "error"
    return OperationFeedback(title, " · ".join(parts) or result.error or title, state)
