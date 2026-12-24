"""Shared confirmation dialogs for actions that change names or settings."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QWidget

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


def confirm_undo(parent: QWidget, root: Path, count: int) -> bool:
    return confirm_action(
        parent,
        "撤销重命名",
        f"将 {count} 个文件夹恢复为原名？",
        action="恢复原名",
        context=str(root),
    )
