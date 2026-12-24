"""Transient notices for quick actions started outside the full organizer."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QRect, QSignalBlocker, Qt, Slot
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from dlsite_organizer.app.quick_action_controller import QuickActionFinished
from dlsite_organizer.domain.rename_execution import TransactionStatus
from dlsite_organizer.services.quick_rename import QuickRenameResult, QuickRenameStatus
from dlsite_organizer.ui.theme import ButtonRole, set_button_role
from dlsite_organizer.ui.widgets.elided_label import ElidedLabel
from dlsite_organizer.ui.widgets.history_operations import execution_text


@dataclass(frozen=True)
class _QuickActionFailure:
    label: str
    outcome: str
    summary: str
    details: str


def _quick_action_failure(value: QuickActionFinished) -> _QuickActionFailure | None:
    """Keep result facts and safe diagnostics, without retaining metadata payloads."""
    result = value.result
    lines: list[str] = []
    if isinstance(result, QuickRenameResult):
        if result.status in {QuickRenameStatus.SUCCESS, QuickRenameStatus.NO_CHANGE}:
            return None
        execution = result.execution
        if result.status is QuickRenameStatus.RECOVERY_REQUIRED or (
            execution is not None and execution.status is TransactionStatus.RECOVERY_REQUIRED
        ):
            outcome = "需要恢复，请在历史中检查文件夹"
        elif result.mutated or (
            execution is not None and execution.status is TransactionStatus.PARTIAL
        ):
            outcome = "部分操作已完成"
        elif execution is None:
            outcome = "未修改任何文件"
        else:
            outcome = "重命名失败"
        reason = result.error or (execution.error if execution else None)
        summary = f"{outcome}：{reason}" if reason else outcome
        if reason:
            lines.append(reason)
        if result.preview is not None:
            lines.extend(
                f"{lookup.work_code}：{lookup.error}"
                for lookup in result.preview.lookups if lookup.error
            )
            lines.extend(
                f"{plan.source_path}：{plan.error}" for plan in result.plans
                if plan.error and plan.error != reason
            )
        if execution is not None:
            lines.append(f"已完成 {execution.success_count} 项")
            if execution.transaction_id:
                lines.append(f"批次 ID    {execution.transaction_id}")
            if execution.error and execution.error != reason:
                lines.append(execution.error)
            lines.extend(
                f"{execution_text(operation.status)}    "
                f"{operation.source_path} → {operation.target_path}"
                + (f"\n{operation.error}" if operation.error else "")
                for operation in execution.operations
            )
            if execution.transaction is not None and execution.transaction.recovery_error:
                lines.append(execution.transaction.recovery_error)
    else:
        outcome = summary = "操作中断，结果待核对"
    if value.error:
        lines.append(value.error)
    paths = value.request.paths
    title = paths[0].name or str(paths[0])
    if len(paths) > 1:
        title += f" 等 {len(paths)} 个文件夹"
    if not (
        isinstance(result, QuickRenameResult) and result.execution and result.execution.operations
    ):
        lines.append("\n".join(str(path) for path in paths))
    return _QuickActionFailure(
        label=f"{title}   ·   #{value.request.request_id}",
        outcome=outcome,
        summary=f"快速重命名 #{value.request.request_id} · {summary}",
        details="\n\n".join(dict.fromkeys(lines)),
    )


class QuickFailureBar(QFrame):
    """Leave focus on the current page and keep recent details after dismissal."""

    LIMIT = 10

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("quickFailureBar")
        row = QHBoxLayout(self)
        row.setContentsMargins(24, 8, 24, 8)
        self.summary = self._summary("快速重命名失败")
        row.addWidget(self.summary, 1)
        self.details_button = QPushButton("查看详情")
        set_button_role(self.details_button, ButtonRole.SECONDARY)
        self.details_button.clicked.connect(self.show_details)
        self.dismiss_button = QPushButton("关闭")
        self.dismiss_button.setToolTip("关闭提示。仍可在重命名历史中查看详情")
        self.dismiss_button.setAccessibleName("关闭快速重命名提示")
        set_button_role(self.dismiss_button, ButtonRole.QUIET)
        self.dismiss_button.clicked.connect(self.hide)
        row.addWidget(self.details_button)
        row.addWidget(self.dismiss_button)
        self.hide()

        self.dialog = QDialog(parent, Qt.WindowType.Window)
        self.dialog.setWindowTitle("快速重命名问题")
        layout = QVBoxLayout(self.dialog)
        layout.setContentsMargins(20, 16, 20, 20)
        layout.setSpacing(12)
        self.selector = QComboBox()
        self.selector.setAccessibleName("本次启动后的快速重命名问题")
        self.selector.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.selector.setMinimumContentsLength(16)
        self.selector.currentIndexChanged.connect(self._select)
        self.dialog_summary = self._summary("所选操作的结果")
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setTabChangesFocus(True)
        self.details.setAccessibleName("文件夹和操作详情")
        layout.addWidget(self.selector)
        layout.addWidget(self.dialog_summary)
        layout.addWidget(self.details, 1)

    @staticmethod
    def _summary(name: str) -> ElidedLabel:
        label = ElidedLabel()
        label.setObjectName("statusLabel")
        label.setProperty("state", "error")
        label.setAccessibleName(name)
        return label

    def present(self, value: QuickActionFinished) -> None:
        failure = _quick_action_failure(value)
        if failure is None:
            return
        selector = self.selector
        previous = selector.currentData()
        with QSignalBlocker(selector):
            if selector.count() == self.LIMIT:
                selector.removeItem(0)
            selector.addItem(failure.label, failure)
            if not self.dialog.isVisible():
                selector.setCurrentIndex(selector.count() - 1)
        # Incoming messages must not reset selection or scroll inside an open report.
        if selector.currentData() != previous:
            self._select(selector.currentIndex())
        self.summary.setText(" ".join(failure.summary.split()))
        self.show()

    @Slot()
    def show_details(self) -> None:
        if not self.selector.count():
            return
        if not self.dialog.isVisible():
            screen = QApplication.screenAt(self.window().frameGeometry().center())
            screen = screen or QApplication.primaryScreen()
            if screen:
                available = screen.availableGeometry()
                self.dialog.setMaximumSize(available.size())
                self.dialog.setGeometry(self.viewer_geometry(available))
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()

    @staticmethod
    def viewer_geometry(available: QRect) -> QRect:
        rect = QRect(0, 0, min(760, available.width()), min(520, available.height()))
        rect.moveCenter(available.center())
        return rect

    @Slot(int)
    def _select(self, index: int) -> None:
        failure = self.selector.itemData(index)
        if isinstance(failure, _QuickActionFailure):
            self.dialog_summary.setText(failure.outcome)
            self.details.setPlainText(failure.details)
