"""Process Qt events until an observable state is reached."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtWidgets import QApplication

if TYPE_CHECKING:
    from dlsite_organizer.ui.pages.rename_history_page import RenameHistoryPage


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
