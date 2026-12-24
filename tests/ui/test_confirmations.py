from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from dlsite_organizer.ui.confirmations import confirm_action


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
