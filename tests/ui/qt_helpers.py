"""Shared Qt interactions and bounded waits for observable UI states."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication, QPushButton, QStyle, QStyleOptionButton

if TYPE_CHECKING:
    from dlsite_organizer.ui.main_window import MainWindow
    from dlsite_organizer.ui.pages.organizer_page import OrganizerPage
    from dlsite_organizer.ui.pages.rename_history_page import RenameHistoryPage


def sample_cover(width: int, height: int) -> bytes:
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("#dce7f8"))
    painter = QPainter(image)
    painter.setPen(QColor("#365ea8"))
    painter.drawText(image.rect(), Qt.AlignmentFlag.AlignCenter, "TEST COVER")
    painter.end()
    buffer = QBuffer()
    assert buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer, "PNG")  # pyright: ignore[reportCallIssue, reportArgumentType]
    content = bytes(buffer.data())  # pyright: ignore[reportArgumentType]
    buffer.close()
    return content


def wait_until(
    qapp: QApplication, predicate: Callable[[], bool], timeout_seconds: float = 2
) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        qapp.processEvents()
        if predicate():
            return
        time.sleep(0.005)
    qapp.processEvents()
    assert predicate(), "timed out waiting for Qt state"


def wait_for_paths(page: RenameHistoryPage) -> None:
    app = QApplication.instance()
    assert isinstance(app, QApplication)
    wait_until(app, lambda: not page.checking_paths(), timeout_seconds=5)


def select_navigation_label(window: MainWindow, label: str) -> None:
    (item,) = window.navigation_list.findItems(label, Qt.MatchFlag.MatchExactly)
    window.navigation_list.setCurrentItem(item)


def wait_for_scan_idle(qapp: QApplication, page: OrganizerPage) -> None:
    wait_until(
        qapp,
        lambda: (
            not page.is_busy()
            and page.scan_button.isEnabled()
            and not page.cancel_button.isEnabled()
        ),
        timeout_seconds=3,
    )


def render_button_state(
    button: QPushButton, state: QStyle.StateFlag, *, enabled: bool = True,
) -> QImage:
    option = QStyleOptionButton()
    option.initFrom(button)
    option.rect = button.rect()
    option.text = button.text()
    option.state = (QStyle.StateFlag.State_Enabled | state) if enabled else state
    image = QImage(button.size(), QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    button.style().drawControl(QStyle.ControlElement.CE_PushButton, option, painter, button)
    painter.end()
    return image
