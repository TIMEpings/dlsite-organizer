"""Locate a work without filtering out other checked operations."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QToolButton, QWidget

from dlsite_organizer.domain.organizer import RenamePlan
from dlsite_organizer.ui.theme.icons import navigation_icon
from dlsite_organizer.ui.theme.tokens import LIGHT_COLORS


def adjacent_row(rows: Sequence[int], current: int, step: int) -> int:
    """Move in table order, wrapping at either end of the sorted matches."""
    if step > 0:
        return rows[bisect_right(rows, current) % len(rows)]
    return rows[bisect_left(rows, current) - 1]


class PreviewSearch(QWidget):
    """Search the visible batch. The owner decides how to highlight the result."""

    row_requested = Signal(int)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._plans: tuple[RenamePlan, ...] = ()
        self._matches: list[int] = []
        self._current_row = -1
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.input = QLineEdit()
        self.input.setAcceptDrops(False)
        self.input.setPlaceholderText("在预览中查找    Ctrl+F")
        self.input.setAccessibleName("在预览中查找编号、作品名或文件夹名")
        self.input.setClearButtonEnabled(True)
        self.input.addAction(navigation_icon("lookup"), QLineEdit.ActionPosition.LeadingPosition)
        self.input.setFixedWidth(226)
        layout.addWidget(self.input)
        self.counter = QLabel()
        self.counter.setObjectName("pageDescription")
        self.counter.setContentsMargins(4, 0, 4, 0)
        layout.addWidget(self.counter)
        self.previous = self._arrow(Qt.ArrowType.UpArrow, "上一个", -1)
        self.next = self._arrow(Qt.ArrowType.DownArrow, "下一个", 1)
        layout.addWidget(self.previous)
        layout.addWidget(self.next)
        self.input.textChanged.connect(self._search)
        self.input.returnPressed.connect(lambda: self._step(1))
        self._search()
        for key, callback in (
            ("Ctrl+F", self.focus_input),
            ("F3", lambda: self._step(1)),
            ("Shift+F3", lambda: self._step(-1)),
            ("Shift+Return", lambda: self._step(-1)),
            ("Escape", self.input.clear),
        ):
            scope = self if key in ("Shift+Return", "Escape") else parent
            shortcut = QShortcut(QKeySequence(key), scope)
            if scope is self:
                shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(callback)

    def _arrow(self, arrow: Qt.ArrowType, title: str, step: int) -> QToolButton:
        button = QToolButton()
        button.setArrowType(arrow)
        button.setAccessibleName(title)
        button.setToolTip(title + ("  F3" if step == 1 else "  Shift+F3"))
        button.setFixedSize(28, 30)
        button.setStyleSheet(f"""
            QToolButton {{ background: transparent; border: 1px solid transparent;
              border-radius: 5px; color: {LIGHT_COLORS.text_secondary}; }}
            QToolButton:hover {{ background: {LIGHT_COLORS.selection}; }}
            QToolButton:focus {{ border-color: {LIGHT_COLORS.focus}; }}
        """)
        button.clicked.connect(lambda: self._step(step))
        return button

    def focus_input(self) -> None:
        self.input.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.input.selectAll()

    def set_plans(self, plans: tuple[RenamePlan, ...]) -> None:
        self._plans = plans
        if not plans:
            self.input.clear()
        self._search(select=False)

    def _search(self, *, select: bool = True) -> None:
        query = self.input.text().strip().casefold()
        self._matches = [
            row for row, plan in enumerate(self._plans)
            if any(query in field.casefold() for field in (
                plan.work_code or "", plan.current_name, plan.proposed_name or "",
                plan.work.title if plan.work else "",
            ))
        ] if query else []
        self.counter.setVisible(bool(query))
        self.previous.setVisible(len(self._matches) > 1)
        self.next.setVisible(len(self._matches) > 1)
        if select and self._matches:
            self._current_row = -1
            self._step(1)
        else:
            self.set_current_row(self._current_row)

    def set_current_row(self, row: int) -> None:
        self._current_row = row
        total = len(self._matches)
        position = bisect_left(self._matches, row)
        if position < total and self._matches[position] == row:
            self.counter.setText(f"{position + 1} / {total}")
        else:
            self.counter.setText(f"{total} 项" if total else "无匹配")

    def _step(self, offset: int) -> None:
        if not self._matches or not self.isVisible() or not self.isEnabled():
            return
        row = adjacent_row(self._matches, self._current_row, offset)
        self.set_current_row(row)
        self.row_requested.emit(row)
