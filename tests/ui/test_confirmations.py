from datetime import UTC, datetime
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from dlsite_organizer.domain.organizer import RenamePlan, RenamePlanStatus
from dlsite_organizer.domain.rename_execution import (
    ExecutionStatus,
    RenameOperation,
    RenameTransaction,
    TransactionStatus,
    UndoStatus,
)
from dlsite_organizer.ui.confirmations import confirm_action, confirm_rename, confirm_undo
from dlsite_organizer.ui.formatting import elided_folder_name


def test_rename_requires_an_explicit_choice(qapp: QApplication) -> None:
    parent = QWidget()
    context = r"D:\作品库\音声 & 故事"
    details = "RJ123456 → 新名称"
    observed = []

    def respond() -> None:
        dialog = qapp.activeModalWidget()
        assert isinstance(dialog, QMessageBox)
        confirm = dialog.button(QMessageBox.StandardButton.Yes)
        cancel = dialog.button(QMessageBox.StandardButton.Cancel)
        observed.append((dialog.informativeText(), dialog.detailedText(), confirm.text()))
        if key is None:
            confirm.click()
        else:
            QTest.keyClick(dialog, key)
            # Close an unresponsive dialog even if default handling regresses.
            if dialog.isVisible():
                dialog.reject()
                observed.append(("unhandled", cancel.text(), key.name))

    for key in (Qt.Key.Key_Return, Qt.Key.Key_Escape, None):
        QTimer.singleShot(0, respond)
        confirmed = confirm_action(
            parent, "确认重命名", "重命名这 1 个文件夹？",
            action="重命名", context=context, details=details,
        )
        assert confirmed is (key is None)
    assert observed == [(context, details, "重命名")] * 3


def test_narrow_folder_labels_keep_the_complete_work_number(qapp):
    metrics = QWidget().fontMetrics()
    code = "RJ01142500"
    width = metrics.horizontalAdvance(f"[{code}] ... 特")
    for name in (f"[{code}]" + "作品" * 20, "作品" * 20 + f" [{code}]"):
        shown = elided_folder_name(name, metrics, width)
        assert code in shown and metrics.horizontalAdvance(shown) <= width


def test_confirmation_names_checked_folders_and_keeps_complete_details(qapp, monkeypatch):
    parent = QWidget()
    root = Path("ready")
    dialogs = []

    def cancel(dialog):
        dialogs.append((dialog.text(), dialog.informativeText(), dialog.detailedText()))
        return QMessageBox.StandardButton.Cancel

    monkeypatch.setattr(QMessageBox, "exec", cancel)
    plans = []
    for n in range(6):
        code = f"RJ0114250{n}"
        target = f"[{code}]海 & 空" if n != 2 else "長" * 200 + code
        plans.append(RenamePlan(
            root / code, code, code, None, target, root / target, RenamePlanStatus.READY,
            warnings=("路径过长",) if n == 2 else (),
        ))
    assert not confirm_rename(parent, root, plans[:1], preview_count=len(plans))
    _, context, _ = dialogs.pop()
    assert "当前　RJ01142500\n改为　[RJ01142500]海 & 空" in context
    assert "位置　ready" in context
    assert not confirm_rename(parent, root, plans[1:3], preview_count=len(plans))
    title, context, details = dialogs.pop()
    assert "勾选的 2 个" in title and context.count("→") == 2
    assert "1 项有路径警告" in context and "路径过长" in details
    assert "RJ01142500" not in context + details and plans[2].target_path.name in details
    assert not confirm_rename(parent, root, plans, preview_count=len(plans))
    title, context, details = dialogs.pop()
    assert "预览中的全部 6 个" in title
    assert "另有 3 项" in context and context.count("→") == 3
    assert details.count("→") == 6 and "RJ01142505" in details


def test_undo_shows_only_remaining_successes_in_reverse_order(qapp, monkeypatch):
    root = Path("ready")
    now = datetime.now(UTC)
    operations = tuple(
        RenameOperation(
            "txn", i, root / f"old-{i}", root / f"new-{i}",
            ExecutionStatus.FAILED if i == 4 else ExecutionStatus.SUCCESS,
            undo_status={2: UndoStatus.CONFLICT, 3: UndoStatus.SUCCESS}.get(i, UndoStatus.PENDING),
        )
        for i in range(1, 5)
    )
    transaction = RenameTransaction(
        "txn", root, now, now, TransactionStatus.UNDO_PARTIAL, operations,
    )
    seen = []

    def cancel(dialog):
        seen.append((dialog.text(), dialog.informativeText(), dialog.detailedText()))
        return QMessageBox.StandardButton.Cancel

    monkeypatch.setattr(QMessageBox, "exec", cancel)
    assert not confirm_undo(QWidget(), transaction)
    title, shown, details = seen.pop()
    assert "2 个" in title
    assert shown.startswith("new-2  →  old-2\nnew-1  →  old-1")
    assert "旧记录只能核对路径" in shown
    assert "new-2 → old-2\nnew-1 → old-1" in details
    assert "new-3" not in shown + details and "new-4" not in shown + details
