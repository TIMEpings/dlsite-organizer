"""Read-only operations table with journal outcomes and current path metadata."""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetricsF, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHeaderView,
    QSizePolicy,
    QStyle,
    QTableView,
    QWidget,
)

from dlsite_organizer.domain.rename_execution import ExecutionStatus, RenameOperation, UndoStatus
from dlsite_organizer.services.rename_history import (
    CurrentPathObservation,
    CurrentPathState,
    OperationPathObservations,
)
from dlsite_organizer.ui.formatting import elided_folder_name
from dlsite_organizer.ui.theme.tokens import LIGHT_COLORS
from dlsite_organizer.ui.tooltips import ItemToolTipDelegate


class HistoryOperationsTable(QTableView):
    """Let short batches shrink to their contents and long ones share the viewport."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("renameHistoryOperations")
        self.setAccessibleName("重命名和撤销结果，来源和目标路径的当前状态")
        self.rows = _OperationTableModel(self)
        self.setModel(self.rows)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setWordWrap(False)
        self.setSortingEnabled(False)
        self.setShowGrid(False)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        # The enclosing scroll area must use the actual row minimum, not
        # QTableView's generic 192px size hint, when vertical space is tight.
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.verticalHeader().setDefaultSectionSize(54)
        header = self.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setHighlightSections(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        metrics = self.fontMetrics()
        for column, labels in (
            (1, ("重命名", *(execution_text(status) for status in ExecutionStatus))),
            (2, ("撤销", "不适用", "未撤销", "已撤销", "失败", "冲突")),
        ):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            status_width = max(metrics.horizontalAdvance(label) for label in labels) + 24
            self.setColumnWidth(column, status_width)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.setItemDelegate(_OperationRowDelegate(self))

    def set_operations(self, operations: tuple[RenameOperation, ...]) -> None:
        self.rows.set_operations(operations)
        count = len(operations)
        metrics = self.fontMetrics()
        self.setColumnWidth(
            0, max(metrics.horizontalAdvance(str(count)), metrics.horizontalAdvance("#")) + 16
        )
        self._fit_rows()

    def set_compact(self, compact: bool) -> None:
        height = 48 if compact else 54
        if height != self.verticalHeader().defaultSectionSize():
            self.verticalHeader().setDefaultSectionSize(height)
            self._fit_rows()

    def _fit_rows(self) -> None:
        count = self.rows.rowCount()
        header = self.horizontalHeader().sizeHint().height() + self.frameWidth() * 2
        row = self.verticalHeader().defaultSectionSize()
        self.setMinimumHeight(header + row * min(count, 2))
        self.setMaximumHeight(header + row * min(count, 10))


def execution_text(status: ExecutionStatus) -> str:
    return {
        ExecutionStatus.PENDING: "待处理",
        ExecutionStatus.SUCCESS: "成功",
        ExecutionStatus.FAILED: "失败",
        ExecutionStatus.NOT_EXECUTED: "未执行",
        ExecutionStatus.PRECONDITION_FAILED: "预检失败",
        ExecutionStatus.REJECTED: "拒绝",
        ExecutionStatus.RECOVERY_REQUIRED: "需检查",
    }[status]


def _undo_overview_text(operation: RenameOperation) -> str:
    if operation.display_undo_status is UndoStatus.PENDING:
        return "未撤销" if operation.status is ExecutionStatus.SUCCESS else "不适用"
    return {
        UndoStatus.SUCCESS: "已撤销",
        UndoStatus.FAILED: "失败",
        UndoStatus.CONFLICT: "冲突",
        UndoStatus.PENDING: "未撤销",
    }[operation.display_undo_status]


def observation_text(observation: CurrentPathObservation | None) -> str:
    if observation is None:
        return "正在检查…"
    label = {
        CurrentPathState.DIRECTORY: "存在 · 目录",
        CurrentPathState.FILE: "存在 · 文件",
        CurrentPathState.OTHER: "存在 · 其他类型",
        CurrentPathState.LINK_LIKE: "存在 · 链接",
        CurrentPathState.ABSENT: "不存在",
        CurrentPathState.ERROR: "无法确认",
    }[observation.state]
    return f"当前：{label}"


def _durable_status_color(operation: RenameOperation, column: int) -> QColor:
    if column == 1:
        color = {
            ExecutionStatus.SUCCESS: LIGHT_COLORS.success,
            ExecutionStatus.FAILED: LIGHT_COLORS.error,
            ExecutionStatus.PRECONDITION_FAILED: LIGHT_COLORS.warning,
            ExecutionStatus.REJECTED: LIGHT_COLORS.warning,
            ExecutionStatus.RECOVERY_REQUIRED: LIGHT_COLORS.warning,
        }.get(operation.status, LIGHT_COLORS.text_secondary)
    else:
        color = {
            UndoStatus.SUCCESS: LIGHT_COLORS.success,
            UndoStatus.FAILED: LIGHT_COLORS.error,
            UndoStatus.CONFLICT: LIGHT_COLORS.warning,
        }.get(operation.display_undo_status, LIGHT_COLORS.text_secondary)
    return QColor(color)


_EMPTY_MODEL_INDEX = QModelIndex()


class _OperationTableModel(QAbstractTableModel):
    """Project each journal operation beside its sequence-matched observation."""

    _HEADERS = ("#", "重命名", "撤销", "来源", "→ 目标")

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._operations: tuple[RenameOperation, ...] = ()
        self._observations: dict[int, OperationPathObservations] = {}

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = _EMPTY_MODEL_INDEX) -> int:
        return 0 if parent.isValid() else len(self._operations)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex = _EMPTY_MODEL_INDEX) -> int:
        return 0 if parent.isValid() else len(self._HEADERS)

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> str | None:
        if (
            orientation is Qt.Orientation.Horizontal
            and role == Qt.ItemDataRole.DisplayRole
            and 0 <= section < len(self._HEADERS)
        ):
            return self._HEADERS[section]
        return None

    def data(
        self,
        index: QModelIndex | QPersistentModelIndex,
        role: int = Qt.ItemDataRole.DisplayRole,
    ):
        if not index.isValid() or not (0 <= index.row() < len(self._operations)):
            return None
        operation = self._operations[index.row()]
        column = index.column()
        observation = self._observations.get(operation.sequence)
        if role == Qt.ItemDataRole.DisplayRole:
            if column == 0:
                return str(operation.sequence)
            if column == 1:
                return execution_text(operation.status)
            if column == 2:
                return _undo_overview_text(operation)
            path = operation.source_path if column == 3 else operation.target_path
            current = None
            if observation is not None:
                current = observation.source if column == 3 else observation.target
            return f"{path.name or path}\n{observation_text(current)}"
        if role == Qt.ItemDataRole.AccessibleTextRole:
            if column in {3, 4}:
                path = operation.source_path if column == 3 else operation.target_path
                current = None
                if observation is not None:
                    current = observation.source if column == 3 else observation.target
                return f"{path}；{observation_text(current)}"
            return self.data(index, Qt.ItemDataRole.DisplayRole)
        if role == Qt.ItemDataRole.ToolTipRole and column in {3, 4}:
            return str(operation.source_path if column == 3 else operation.target_path)
        if role == Qt.ItemDataRole.ForegroundRole:
            if column in {1, 2}:
                return QBrush(_durable_status_color(operation, column))
            if column == 0:
                return QBrush(QColor(LIGHT_COLORS.text_muted))
        return None

    def flags(self, index: QModelIndex | QPersistentModelIndex) -> Qt.ItemFlag:
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    def operation_at(self, row: int) -> RenameOperation | None:
        return self._operations[row] if 0 <= row < len(self._operations) else None

    def set_operations(self, operations: tuple[RenameOperation, ...]) -> None:
        self.beginResetModel()
        self._operations = operations
        self._observations = {}
        self.endResetModel()

    def set_observations(self, observations: dict[int, OperationPathObservations]) -> None:
        self._observations = observations
        if self._operations:
            self.dataChanged.emit(
                self.index(0, 3),
                self.index(len(self._operations) - 1, 4),
                [Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole],
            )


class _OperationRowDelegate(ItemToolTipDelegate):
    """Paint readable palette-aware row selection and elide overview paths."""

    def paint(self, painter, option, index) -> None:
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        foreground = index.data(Qt.ItemDataRole.ForegroundRole)
        text_color = (
            foreground.color()
            if isinstance(foreground, QBrush)
            else QColor(LIGHT_COLORS.text_primary)
        )
        painter.save()
        background = (
            LIGHT_COLORS.selection
            if selected
            else (LIGHT_COLORS.alternate_row if index.row() % 2 else LIGHT_COLORS.surface)
        )
        painter.fillRect(option.rect, QColor(background))
        display = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        if index.column() in {3, 4}:
            primary, _, secondary = display.partition("\n")
            top = (option.rect.height() - 41) // 2
            text_rect = option.rect.adjusted(8, top, -8, 0)
            primary_font = QFont(option.font)
            primary_font.setWeight(QFont.Weight.Medium)
            painter.setFont(primary_font)
            painter.setPen(text_color)
            primary = elided_folder_name(
                primary, QFontMetricsF(primary_font), max(0, text_rect.width()),
            )
            painter.drawText(
                QRectF(text_rect.left(), text_rect.top(), text_rect.width(), 22),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                primary,
            )
            small = QFont(option.font)
            small.setPointSizeF(9.0)
            painter.setFont(small)
            painter.setPen(QColor(LIGHT_COLORS.text_secondary))
            secondary = QFontMetricsF(small).elidedText(
                secondary,
                Qt.TextElideMode.ElideRight,
                max(0, text_rect.width()),
            )
            painter.drawText(
                QRectF(text_rect.left(), text_rect.top() + 23, text_rect.width(), 18),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                secondary,
            )
        else:
            painter.setFont(option.font)
            painter.setPen(text_color)
            text = option.fontMetrics.elidedText(
                display,
                Qt.TextElideMode.ElideMiddle,
                max(0, option.rect.width() - 16),
            )
            painter.drawText(
                option.rect.adjusted(8, 0, -8, 0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                text,
            )
        if selected and index.column() == 0:
            painter.fillRect(
                option.rect.left(),
                option.rect.top() + 4,
                3,
                max(0, option.rect.height() - 8),
                QColor(LIGHT_COLORS.accent),
            )
        if option.state & QStyle.StateFlag.State_HasFocus:
            painter.setPen(QPen(QColor(LIGHT_COLORS.accent)))
            painter.drawLine(option.rect.bottomLeft(), option.rect.bottomRight())
        painter.restore()
