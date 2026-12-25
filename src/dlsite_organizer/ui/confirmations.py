"""Shared confirmation dialogs for actions that change names or settings."""

from collections.abc import Sequence
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QWidget

from dlsite_organizer.domain.organizer import RenamePlan
from dlsite_organizer.domain.rename_execution import RenameTransaction, pending_undo_operations
from dlsite_organizer.ui.formatting import elided_folder_name
from dlsite_organizer.ui.theme import ButtonRole, set_button_role


def confirm_action(
    parent: QWidget,
    title: str,
    question: str,
    *,
    action: str,
    context: str,
    details: str = "",
) -> bool:
    """Keep paths literal and require an explicit choice to proceed."""
    dialog = QMessageBox(parent)
    dialog.setOption(QMessageBox.Option.DontUseNativeDialog)
    dialog.setIcon(QMessageBox.Icon.Question)
    dialog.setWindowTitle(title)
    dialog.setTextFormat(Qt.TextFormat.PlainText)
    dialog.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    dialog.setText(question)
    dialog.setInformativeText(context)
    if details:
        dialog.setDetailedText(details)
    confirm = dialog.addButton(QMessageBox.StandardButton.Yes)
    confirm.setText(action)
    set_button_role(confirm, ButtonRole.PRIMARY)
    cancel = dialog.addButton(QMessageBox.StandardButton.Cancel)
    cancel.setText("取消")
    dialog.setDefaultButton(cancel)
    dialog.setEscapeButton(cancel)
    try:
        return dialog.exec() == QMessageBox.StandardButton.Yes
    finally:
        dialog.deleteLater()


def confirm_rename(
    parent: QWidget, root: Path, plans: Sequence[RenamePlan], *, preview_count: int
) -> bool:
    """Describe the checked rows in the committed preview, never the path being edited."""
    count = len(plans)
    if count == 1:
        question = "重命名这个文件夹？"
    elif count == preview_count:
        question = f"重命名预览中的全部 {count} 个文件夹？"
    else:
        question = f"重命名勾选的 {count} 个文件夹？"
    changes = [
        (plan.source_path.name, plan.target_path.name, plan.warnings)
        for plan in plans if plan.target_path is not None
    ]
    return len(changes) == count and _confirm_changes(parent, root, question, changes)


def confirm_undo(parent: QWidget, transaction: RenameTransaction) -> bool:
    """Show the reverse mapping, omitting failed and already restored operations."""
    operations = pending_undo_operations(transaction.operations)
    changes = [
        (op.target_path.name, op.source_path.name, ())
        for op in operations
    ]
    count = len(changes)
    question = "恢复这个文件夹的原名？" if count == 1 else f"将这 {count} 个文件夹恢复为原名？"
    return _confirm_changes(
        parent, transaction.root, question, changes, title="撤销重命名", action="恢复原名",
        destination_label="恢复",
        legacy=any(op.source_identity is None for op in operations),
    )


def confirm_reapply(parent: QWidget, transaction: RenameTransaction) -> bool:
    """Confirm the original journal mapping, independent of current naming settings."""
    operations = transaction.reapply_operations
    changes = [
        (op.source_path.name, op.target_path.name, ())
        for op in operations
    ]
    count = len(changes)
    subject = "这个文件夹" if count == 1 else f"这 {count} 个文件夹"
    return _confirm_changes(
        parent, transaction.root, f"按历史记录重新命名{subject}？", changes,
        title="重新应用重命名", action="重新应用", note="将新增一条重命名记录。",
        legacy=any(op.source_identity is None for op in operations),
    )


def _confirm_changes(
    parent: QWidget, root: Path, question: str,
    changes: Sequence[tuple[str, str, tuple[str, ...]]], *,
    title: str = "确认重命名", action: str = "重命名", destination_label: str = "改为",
    note: str = "", legacy: bool = False,
) -> bool:
    if not changes:
        return False

    # Keep the action buttons reachable on small screens, even for long paths.
    metrics = parent.fontMetrics()
    width = max(300, min(480, parent.screen().availableGeometry().width() // 2 - 72))
    location = metrics.elidedText(
        str(root), Qt.TextElideMode.ElideMiddle, width - metrics.horizontalAdvance("位置　")
    )
    show_details = len(changes) > 1 or str(root) != location
    shown: list[str] = []
    if len(changes) == 1:
        before, after, _ = changes[0]
        for label, name in (("当前", before), (destination_label, after)):
            available = width - metrics.horizontalAdvance(label + "　")
            value = elided_folder_name(name, metrics, available)
            show_details |= value != name
            shown.append(f"{label}　{value}")
    else:
        # Short names donate their spare space to the other side of the arrow.
        available = width - metrics.horizontalAdvance("  →  ")
        for before, after, _ in changes[:3]:
            half = available // 2
            left = available - min(half, metrics.horizontalAdvance(after) + 1)
            right = available - min(half, metrics.horizontalAdvance(before) + 1)
            source = elided_folder_name(before, metrics, left)
            target = elided_folder_name(after, metrics, right)
            shown.append(f"{source}  →  {target}")
        if len(changes) > 3:
            shown.append(f"另有 {len(changes) - 3} 项")
    warning_count = sum(bool(warnings) for _, _, warnings in changes)
    details = ""
    if show_details or warning_count:
        rows = [f"位置　{root}"]
        for before, after, warnings in changes:
            rows.append(f"{before} → {after}")
            rows.extend(warnings)
        details = "\n".join(rows)
    shown.append(f"\n位置　{location}")
    if warning_count:
        shown.append(f"其中 {warning_count} 项有路径警告。")
    if note:
        shown.append(note)
    if legacy:
        shown.append("旧记录只能核对路径，请确认仍是原文件夹。")
    return confirm_action(
        parent, title, question, action=action, context="\n".join(shown), details=details,
    )
