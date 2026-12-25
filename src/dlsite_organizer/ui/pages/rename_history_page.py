"""Inspect journal history and request confirmed actions on the selected batch."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from datetime import datetime, timedelta, tzinfo

from PySide6.QtCore import (
    QModelIndex,
    QSignalBlocker,
    QSize,
    Qt,
    QTimer,
    Slot,
)
from PySide6.QtGui import (
    QCloseEvent,
    QKeySequence,
    QResizeEvent,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from dlsite_organizer.domain.rename_execution import (
    ExecutionStatus,
    RenameExecutionResult,
    RenameOperation,
    RenameTransaction,
    TransactionStatus,
    UndoResult,
    UndoStatus,
    UndoTransactionState,
)
from dlsite_organizer.services.rename_history import (
    CurrentPathObservation,
    CurrentPathState,
    OperationPathObservations,
    RenameHistoryService,
)
from dlsite_organizer.ui.confirmations import confirm_reapply, confirm_undo
from dlsite_organizer.ui.formatting import local_datetime, local_wall_time
from dlsite_organizer.ui.theme import ButtonRole, set_button_role
from dlsite_organizer.ui.theme.tokens import LIGHT_COLORS, Geometry
from dlsite_organizer.ui.tooltips import wrap_long_tooltips
from dlsite_organizer.ui.widgets.history_batches import HistoryBatchList, transaction_status_text
from dlsite_organizer.ui.widgets.history_operations import (
    HistoryOperationsTable,
    execution_text,
    observation_text,
)
from dlsite_organizer.ui.widgets.illustration import Illustration
from dlsite_organizer.ui.widgets.page_header import PageHeader, PageLayout
from dlsite_organizer.ui.widgets.status_banner import BannerState, StatusBanner
from dlsite_organizer.ui.workers.history_worker import PathInspection


class RenameHistoryPage(QWidget):
    """Show persisted rename facts separately from current path observations."""

    PAGE_SIZE = 50

    def __init__(
        self,
        history_service: RenameHistoryService | None,
        parent: QWidget | None = None,
        *,
        run_undo: Callable[[RenameTransaction], bool] | None = None,
        run_reapply: Callable[[RenameTransaction], bool] | None = None,
    ) -> None:
        super().__init__(parent)
        self._history_service = history_service
        self._run_undo = run_undo
        self._run_reapply = run_reapply
        self._organizer_busy = False
        self._running = False
        self._inspection: PathInspection | None = None
        self._offset = 0
        self._selected_id: str | None = None
        self._selected_transaction: RenameTransaction | None = None
        self._operations: tuple[RenameOperation, ...] = ()
        self._observations_by_sequence: dict[int, OperationPathObservations] = {}
        self._build_ui()
        self.transaction_list.currentItemChanged.connect(self._selection_changed)
        self.operations_table.selectionModel().currentChanged.connect(
            self._operation_selection_changed
        )
        self.refresh_button.clicked.connect(self.refresh_history)
        self.action_button.clicked.connect(self._confirm_action)
        self.newer_button.clicked.connect(self._show_newer_page)
        self.older_button.clicked.connect(self._show_older_page)
        self.observe_button.clicked.connect(self.refresh_observations)
        self.technical_toggle.toggled.connect(self._toggle_technical_details)

    def _build_ui(self) -> None:
        layout = self._page_layout = PageLayout(self)

        self.refresh_button = QPushButton("刷新")
        set_button_role(self.refresh_button, ButtonRole.SECONDARY)
        self.refresh_button.setToolTip("刷新历史记录 (F5)")
        self.refresh_button.setAccessibleName("刷新历史记录")
        QShortcut(QKeySequence("F5"), self, self.refresh_history)
        self.quick_failures_button = QPushButton("快速重命名问题")
        set_button_role(self.quick_failures_button, ButtonRole.SECONDARY)
        self.quick_failures_button.setToolTip("本次启动后最近 10 次失败的快速重命名")
        self.quick_failures_button.hide()
        self.action_button = QPushButton()
        set_button_role(self.action_button, ButtonRole.PRIMARY)
        self.action_button.hide()
        actions = QWidget()
        row = QHBoxLayout(actions)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.quick_failures_button)
        row.addWidget(self.action_button)
        row.addWidget(self.refresh_button)
        layout.addWidget(PageHeader("重命名历史", secondary_action=actions))

        content = QSplitter(Qt.Orientation.Horizontal)
        content.setObjectName("renameHistorySplitter")
        content.setChildrenCollapsible(False)
        content.setHandleWidth(12)
        self.master = self._build_master()
        content.addWidget(self.master)

        self.detail_scroll = QScrollArea()
        self.detail_scroll.setObjectName("renameHistoryDetailScroll")
        self.detail_scroll.setWidgetResizable(True)
        self.detail_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.detail_content = QFrame()
        self.detail_content.setObjectName("resultCard")
        self.detail_layout = QVBoxLayout(self.detail_content)
        self.detail_layout.setContentsMargins(16, 14, 16, 14)
        self.detail_layout.setSpacing(0)
        self.detail_scroll.setWidget(self.detail_content)
        self.empty_state = self._build_empty_state()
        self.detail_layout.addWidget(self.empty_state, 1)
        self.history_detail = QWidget()
        self.detail_layout.addWidget(self.history_detail, 1)
        self.history_detail.hide()
        self._build_details()
        content.addWidget(self.detail_scroll)
        content.setStretchFactor(0, 0)
        content.setStretchFactor(1, 1)
        content.setSizes([242, 860])
        layout.addWidget(content, 1)
        self.setTabOrder(self.quick_failures_button, self.action_button)
        self.setTabOrder(self.action_button, self.refresh_button)
        self.setTabOrder(self.refresh_button, self.transaction_list)
        self.setTabOrder(self.older_button, self.copy_root_path_button)
        self.setTabOrder(self.copy_root_path_button, self.observe_button)
        self.setTabOrder(self.observe_button, self.operations_table)
        self.setTabOrder(self.operations_table, self.source_path_value)
        self.setTabOrder(self.source_path_value, self.copy_source_path_button)
        self.setTabOrder(self.copy_source_path_button, self.target_path_value)
        self.setTabOrder(self.target_path_value, self.copy_target_path_button)
        self.setTabOrder(self.copy_target_path_button, self.technical_toggle)
        self.setTabOrder(self.technical_toggle, self.copy_transaction_id_button)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        short = self.height() < Geometry.COMPACT_PAGE_HEIGHT
        self._page_layout.set_compact(short)
        self.illustration.fit_page(self.height())
        tight = self.height() < 420
        if tight:
            vertical, gap = 6, 3
        elif short:
            vertical, gap = 9, 6
        else:
            vertical, gap = 14, 10
        self.detail_layout.setContentsMargins(16, vertical, 16, vertical)
        self._history_layout.setSpacing(gap)
        self.operations_table.set_compact(short)

    def _build_master(self) -> QFrame:
        master = QFrame()
        master.setObjectName("renameHistoryMaster")
        master.setMinimumWidth(232)
        master.setMaximumWidth(300)
        layout = QVBoxLayout(master)
        layout.setContentsMargins(6, 14, 6, 8)
        layout.setSpacing(8)
        heading = QHBoxLayout()
        heading.setContentsMargins(8, 0, 8, 0)
        heading.addWidget(_section_title("整理批次"))
        self.page_label = _caption()
        heading.addWidget(self.page_label, 1, Qt.AlignmentFlag.AlignRight)
        layout.addLayout(heading)
        self.transaction_list = HistoryBatchList()
        layout.addWidget(self.transaction_list, 1)
        controls = QHBoxLayout()
        self.newer_button = QPushButton("上一页")
        set_button_role(self.newer_button, ButtonRole.SECONDARY)
        self.older_button = QPushButton("下一页")
        set_button_role(self.older_button, ButtonRole.SECONDARY)
        for button in (self.newer_button, self.older_button):
            button.hide()
            controls.addWidget(button)
        layout.addLayout(controls)
        return master

    def _build_empty_state(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 0, 12, 24)
        layout.setSpacing(10)
        self.empty_title = QLabel()
        self.empty_title.setObjectName("emptyTitle")
        self.empty_description = _caption()
        self.empty_description.setObjectName("emptyCaption")
        self.empty_description.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_description.setWordWrap(True)
        self.organize_button = QPushButton("整理文件夹")
        set_button_role(self.organize_button, ButtonRole.PRIMARY)
        layout.addStretch(1)
        self.illustration = Illustration("history")
        layout.addWidget(self.illustration, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self.empty_title, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self.empty_description)
        layout.addSpacing(6)
        layout.addWidget(self.organize_button, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(1)
        return panel

    def _build_details(self) -> None:
        layout = self._history_layout = QVBoxLayout(self.history_detail)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.query_status_label = _caption()
        self.query_status_label.setObjectName("statusLabel")
        self.query_status_label.setProperty("state", "error")
        self.query_status_label.setWordWrap(True)
        self.query_status_label.hide()
        layout.addWidget(self.query_status_label)

        heading = QHBoxLayout()
        heading.setSpacing(12)
        self.detail_heading = _section_title("")
        self.detail_heading.setObjectName("historyHeading")
        heading.addWidget(self.detail_heading)
        self.journal_facts_label = _caption()
        self.journal_facts_label.setWordWrap(True)
        heading.addWidget(self.journal_facts_label, 1)
        self.created_at_label = _caption()
        heading.addWidget(self.created_at_label)
        layout.addLayout(heading)
        self.root_path_value, self.copy_root_path_button = self._add_path_detail_row(
            layout, "位置", "复制所在目录"
        )
        self.recovery_banner = StatusBanner(self)
        layout.addWidget(self.recovery_banner)
        self.recovery_label = _caption()
        self.recovery_label.setWordWrap(True)
        self.recovery_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.recovery_label.hide()
        layout.addWidget(self.recovery_label)
        layout.addWidget(_section_divider())

        self.operations_heading = _section_title("路径明细")
        controls = QHBoxLayout()
        controls.setSpacing(8)
        controls.addWidget(self.operations_heading)
        controls.addStretch(1)
        self.observation_updated_label = _caption()
        self.observe_button = QPushButton("检查路径")
        set_button_role(self.observe_button, ButtonRole.QUIET)
        self.observe_button.setToolTip("检查路径是否存在及其类型，不验证目录身份")
        self.observe_button.setAccessibleDescription(self.observe_button.toolTip())
        controls.addWidget(self.observation_updated_label)
        controls.addWidget(self.observe_button)
        layout.addLayout(controls)
        self.operations_table = HistoryOperationsTable()
        self.operations_model = self.operations_table.rows
        layout.addWidget(self.operations_table, 1)
        self.observation_summary = _caption()
        self.observation_summary.setWordWrap(True)
        layout.addWidget(self.observation_summary)
        self.observation_status_banner = StatusBanner(self)
        layout.addWidget(self.observation_status_banner)
        self._build_selected_paths()
        layout.addWidget(self.operation_detail_section)
        layout.addWidget(_section_divider())
        self._build_technical_details()
        layout.addWidget(self.technical_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.technical_section)
        layout.addStretch()

    def _build_selected_paths(self) -> None:
        self.operation_detail_section = QWidget()
        layout = QVBoxLayout(self.operation_detail_section)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.source_path_value, self.copy_source_path_button = self._add_path_detail_row(
            layout, "来源", "复制源路径"
        )
        self.source_observation_diagnostic = _caption()
        self.source_observation_diagnostic.setWordWrap(True)
        layout.addWidget(self.source_observation_diagnostic)
        self.target_path_value, self.copy_target_path_button = self._add_path_detail_row(
            layout, "目标", "复制目标路径"
        )
        self.target_observation_diagnostic = _caption()
        self.target_observation_diagnostic.setWordWrap(True)
        layout.addWidget(self.target_observation_diagnostic)
        self.execution_error_value = self._add_error_detail_row(layout, "重命名失败")
        self.undo_error_value = self._add_error_detail_row(layout, "撤销失败")
        self.operation_detail_section.hide()

    def _build_technical_details(self) -> None:
        self.technical_section = QWidget()
        technical_layout = QVBoxLayout(self.technical_section)
        technical_layout.setContentsMargins(0, 0, 0, 0)
        technical_layout.setSpacing(8)
        self.transaction_id_value = QLabel("")
        self.transaction_id_value.setObjectName("renameHistoryTransactionId")
        self.transaction_id_value.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.transaction_id_value.setWordWrap(True)
        self.transaction_id_value.setTextFormat(Qt.TextFormat.PlainText)
        self.copy_transaction_id_button = _copy_button(
            "复制事务 ID", self.transaction_id_value.text
        )
        transaction_id_row = QHBoxLayout()
        transaction_id_row.addWidget(QLabel("事务 ID"))
        transaction_id_row.addWidget(self.transaction_id_value, 1)
        transaction_id_row.addWidget(self.copy_transaction_id_button)
        technical_layout.addLayout(transaction_id_row)
        self.technical_facts_label = _caption()
        self.technical_facts_label.setWordWrap(True)
        self.technical_facts_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        technical_layout.addWidget(self.technical_facts_label)
        self.technical_operation_label = _caption()
        self.technical_operation_label.setWordWrap(True)
        self.technical_operation_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        technical_layout.addWidget(self.technical_operation_label)
        self.technical_section.hide()

        self.technical_toggle = _DisclosureButton()
        self.technical_toggle.setStyleSheet(
            f"QToolButton {{ background: transparent; color: {LIGHT_COLORS.text_secondary}; "
            "border: 0; padding: 4px 2px; }"
            f"QToolButton:focus {{ border-bottom: 1px solid {LIGHT_COLORS.focus}; }}"
        )
        self.technical_toggle.setObjectName("renameHistoryTechnicalToggle")
        self.technical_toggle.setText("技术详情")
        self.technical_toggle.setAccessibleName("技术详情")
        self.technical_toggle.setAccessibleDescription("展开或收起事务 ID、原始状态和精确时间")
        self.technical_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.technical_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.technical_toggle.setCheckable(True)

    @staticmethod
    def _add_path_detail_row(
        parent_layout: QVBoxLayout,
        label_text: str,
        copy_text: str,
    ) -> tuple[_ElidedPathLabel, QPushButton]:
        row = QHBoxLayout()
        row.setSpacing(8)
        label = _caption(label_text)
        label.setMinimumWidth(label.fontMetrics().horizontalAdvance("位置") + 4)
        row.addWidget(label)
        field = _ElidedPathLabel()
        field.setAccessibleName(label_text)
        button = _copy_button(copy_text, lambda: field.full_path)
        row.addWidget(field, 1)
        row.addWidget(button)
        parent_layout.addLayout(row)
        return field, button

    @staticmethod
    def _add_error_detail_row(
        parent_layout: QVBoxLayout,
        label_text: str,
    ) -> QPlainTextEdit:
        group = QWidget()
        row = QVBoxLayout(group)
        row.setContentsMargins(0, 0, 0, 0)
        label = QLabel(label_text)
        value = QPlainTextEdit()
        value.setReadOnly(True)
        value.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        value.setMaximumHeight(88)
        value.setMinimumHeight(42)
        group.hide()
        row.addWidget(label)
        row.addWidget(value)
        parent_layout.addWidget(group)
        return value

    def _update_action(self, transaction: RenameTransaction) -> None:
        if self._run_undo and (count := transaction.undoable_count):
            partial = any(op.undo_status is UndoStatus.SUCCESS for op in transaction.operations)
            label = "继续撤销" if partial else "撤销本批"
            hint = "将本批尚未撤销的文件夹恢复为原名"
        elif self._run_reapply and (count := len(transaction.reapply_operations)):
            label = "重新应用"
            hint = "使用这条记录中的目标名，生成新批次"
        else:
            self.action_button.hide()
            return
        self.action_button.setText(f"{label}（{count} 项）")
        self.action_button.setToolTip(hint)
        self.action_button.setEnabled(not self._organizer_busy)
        self.action_button.show()

    @Slot(bool)
    def set_organizer_busy(self, busy: bool) -> None:
        self._organizer_busy = busy
        self.action_button.setEnabled(not busy and not self._running)

    @Slot()
    def _confirm_action(self) -> None:
        transaction = self._selected_transaction
        if (transaction is None or self.action_button.isHidden()
                or not self.action_button.isEnabled()):
            return
        undo = bool(transaction.undoable_count)
        confirm = confirm_undo if undo else confirm_reapply
        run = self._run_undo if undo else self._run_reapply
        if run is None or not confirm(self, transaction):
            return
        # The modal dialog can process a selection change or a journal refresh.
        if (self._selected_transaction != transaction or self.action_button.isHidden()
                or not self.action_button.isEnabled() or not run(transaction)):
            return
        self._running = True
        self.master.setEnabled(False)
        self.refresh_button.setEnabled(False)
        self.cancel_inspection()
        self.observe_button.setEnabled(False)
        self.query_status_label.hide()
        self.action_button.setText("正在撤销…" if undo else "正在应用…")

    @Slot(object)
    def finish_action(self, result: RenameExecutionResult | UndoResult | str) -> None:
        """Coalesce intermediate journal writes and keep the confirmed batch selected."""
        if not self._running:
            return
        self._running = False
        self.master.setEnabled(True)
        self.refresh_button.setEnabled(True)
        if isinstance(result, RenameExecutionResult) and result.transaction_id:
            self.open_transaction(result.transaction_id)
        else:
            self.refresh_history()
        message = result if isinstance(result, str) else result.error
        if message and self._selected_transaction and self.query_status_label.isHidden():
            self.query_status_label.setText(_short_error(message))
            self.query_status_label.show()
            self.detail_scroll.verticalScrollBar().setValue(0)
            row = _problem_row(self._selected_transaction)
            if row is not None:
                self.operations_table.selectRow(row)

    def refresh_history(self) -> None:
        """Reload the visible journal page while keeping a still-valid selection."""
        self._load_page(self._offset, self._selected_id)

    def open_transaction(self, transaction_id: str) -> None:
        """Jump directly to a batch, even when it is outside the first page."""
        self._load_page(0, transaction_id, explicit=True)
        transaction = self._selected_transaction
        if transaction is None or transaction.transaction_id != transaction_id:
            return
        row = _problem_row(transaction)
        if row is not None:
            self.operations_table.selectRow(row)
            self.operations_table.scrollTo(self.operations_model.index(row, 0))

    def _load_page(
        self, offset: int, preserved_id: str | None = None, *, explicit: bool = False
    ) -> None:
        if self._running:
            return
        if self._history_service is None:
            self.page_label.setText("无法加载")
            self._show_empty_detail("历史暂不可用", "暂时无法读取重命名记录。")
            return
        try:
            transactions = self._history_service.list_recent(
                limit=self.PAGE_SIZE + 1,
                offset=offset,
            )
        except Exception as exc:
            if self._selected_transaction is None:
                self.page_label.setText("读取失败")
                self._show_empty_detail("无法读取重命名历史", _short_error(str(exc)))
            else:
                self.query_status_label.setText(f"无法读取重命名历史：{_short_error(str(exc))}")
                self.query_status_label.show()
                self.action_button.hide()
                if not self.checking_paths() and not self.observe_button.isEnabled():
                    self.refresh_observations()
            return

        if not transactions and offset:
            self._load_page(0, preserved_id)
            return
        self.query_status_label.clear()
        self.query_status_label.hide()
        self._offset = offset
        has_older_page = len(transactions) > self.PAGE_SIZE
        transactions = transactions[: self.PAGE_SIZE]
        with QSignalBlocker(self.transaction_list):
            self.transaction_list.clear()
            for transaction in transactions:
                self.transaction_list.add_batch(transaction)

        self.master.setVisible(bool(transactions))
        page_number = self._offset // self.PAGE_SIZE + 1
        paged = has_older_page or self._offset > 0
        self.page_label.setText(f"第 {page_number} 页" if paged else f"{len(transactions)} 条")
        self.newer_button.setVisible(paged)
        self.older_button.setVisible(paged)
        self.newer_button.setEnabled(self._offset > 0)
        self.older_button.setEnabled(has_older_page)
        if not transactions and not explicit:
            self._selected_id = None
            self._selected_transaction = None
            self._show_empty_detail(
                "还没有重命名记录",
                "整理后，可以在这里对照原名和新名称。",
                show_action=True,
            )
            return

        selected_item = self.transaction_list.find_batch(preserved_id)
        if selected_item is not None:
            self.transaction_list.setCurrentItem(selected_item)
            return

        if preserved_id is not None:
            try:
                transaction = self._history_service.get_transaction(preserved_id)
            except Exception as exc:
                if explicit:
                    self._show_transaction_error(preserved_id, exc)
                    return
                self._selected_id = None
                self._selected_transaction = None
            else:
                self.transaction_list.setCurrentRow(-1)
                self.page_label.setText(f"第 {page_number} 页 · 跨页")
                self._show_transaction(transaction)
                return

        self.transaction_list.setCurrentItem(self.transaction_list.item(0))

    @Slot()
    def refresh_after_mutation(self) -> None:
        """Refresh journal facts without treating the signal as filesystem truth."""
        self.refresh_history()

    def closeEvent(self, event: QCloseEvent) -> None:
        self.cancel_inspection()
        super().closeEvent(event)

    def checking_paths(self) -> bool:
        return self._inspection is not None

    def cancel_inspection(self) -> None:
        if self._inspection is not None:
            self._inspection.cancel()
            self._inspection = None

    @Slot()
    def refresh_observations(self) -> None:
        """Keep journal facts and row selection usable while checking slow drives."""
        transaction = self._selected_transaction
        if transaction is None or self._history_service is None or self._running:
            return
        self.cancel_inspection()
        request = PathInspection(self._history_service, transaction)
        self._inspection = request
        request.finished.connect(self._observations_ready, Qt.ConnectionType.QueuedConnection)
        self.observe_button.setEnabled(False)
        self.observation_status_banner.clear_status()
        self.observation_summary.hide()
        self.observation_updated_label.setText("正在检查路径…")
        self.observation_updated_label.setAccessibleDescription("")
        if self._observations_by_sequence:
            self._observations_by_sequence = {}
            self.operations_model.set_observations({})
            self._show_operation_detail(self.operations_table.currentIndex().row())
        request.start()

    @Slot(object)
    def _observations_ready(self, request: PathInspection) -> None:
        transaction = request.transaction
        if request is not self._inspection or transaction is not self._selected_transaction:
            return
        self._inspection = None
        self.observe_button.setEnabled(True)
        by_sequence = {item.sequence: item for item in request.observations}
        missing = _short_error(request.error) if request.error else "未收到路径检查结果"
        error_details: list[str] = []
        target_present = 0
        target_absent = 0
        target_unknown = 0
        for operation in transaction.operations:
            observation = by_sequence.get(operation.sequence)
            if observation is None:
                observation = OperationPathObservations(
                    sequence=operation.sequence,
                    source=CurrentPathObservation(
                        operation.source_path, CurrentPathState.ERROR, missing
                    ),
                    target=CurrentPathObservation(
                        operation.target_path, CurrentPathState.ERROR, missing
                    ),
                )
                by_sequence[operation.sequence] = observation
            for path in (observation.source, observation.target):
                if path.state is CurrentPathState.ERROR:
                    error_details.append(path.error or "访问失败")
            if observation.target.state is CurrentPathState.ABSENT:
                target_absent += 1
            elif observation.target.state is CurrentPathState.ERROR:
                target_unknown += 1
            else:
                target_present += 1

        self._observations_by_sequence = by_sequence
        self.operations_model.set_observations(by_sequence)
        observed_at = datetime.now().astimezone()
        self.observation_updated_label.setText(f"{observed_at:%H:%M:%S} 已检查")
        self.observation_updated_label.setAccessibleDescription(
            f"上次检查时间：{observed_at.isoformat(timespec='microseconds')}"
        )
        if len(transaction.operations) > 1:
            self.observation_summary.setText(
                "目标路径  "
                + " · ".join(
                    f"{label} {count}"
                    for count, label in (
                        (target_present, "存在"),
                        (target_absent, "不存在"),
                        (target_unknown, "无法确认"),
                    )
                    if count
                )
            )
            self.observation_summary.show()
        else:
            self.observation_summary.clear()
            self.observation_summary.hide()
        if error_details:
            self.observation_status_banner.show_status(
                BannerState.WARNING,
                f"{len(error_details)} 条路径无法检查",
                _short_error(error_details[0]),
            )
        else:
            self.observation_status_banner.clear_status()
        current = self.operations_table.currentIndex()
        if current.isValid():
            operation = self.operations_model.operation_at(current.row())
            if operation is not None:
                self._show_operation_detail_for(operation)

    @Slot(QListWidgetItem, QListWidgetItem)
    def _selection_changed(
        self, current: QListWidgetItem | None, _previous: QListWidgetItem | None
    ) -> None:
        if current is None:
            return
        transaction_id = current.data(HistoryBatchList.ID_ROLE)
        if isinstance(transaction_id, str):
            self._load_transaction(transaction_id)

    def _load_transaction(self, transaction_id: str) -> None:
        if self._history_service is None:
            return
        try:
            transaction = self._history_service.get_transaction(transaction_id)
        except Exception as exc:
            self._show_transaction_error(transaction_id, exc)
            return
        self._show_transaction(transaction)

    def _show_transaction(self, transaction: RenameTransaction) -> None:
        previous_id = self._selected_id
        current = self.operations_table.currentIndex()
        previous_sequence = None
        if current.isValid() and self._selected_id == transaction.transaction_id:
            previous_operation = self.operations_model.operation_at(current.row())
            previous_sequence = previous_operation.sequence if previous_operation else None
        self._selected_id = transaction.transaction_id
        self._selected_transaction = transaction
        self._update_action(transaction)
        self.query_status_label.clear()
        self.query_status_label.hide()
        self.empty_state.hide()
        self.history_detail.show()
        if previous_id != transaction.transaction_id:
            self.detail_scroll.verticalScrollBar().setValue(0)
        self.technical_toggle.setEnabled(True)
        self.operations_heading.show()
        self.operations_table.show()
        self._render_journal_facts(transaction)
        self.root_path_value.set_path(str(transaction.root))
        self._render_recovery(transaction)
        self._update_technical_details(transaction)
        self._observations_by_sequence = {}
        self._render_operations(
            transaction,
            preserve_sequence=(
                previous_sequence if previous_id == transaction.transaction_id else None
            ),
        )
        self.refresh_observations()
        if self.technical_toggle.isChecked():
            self.technical_section.show()

    def _render_journal_facts(self, transaction: RenameTransaction) -> None:
        self.detail_heading.setText(transaction_status_text(transaction.display_status))
        self.created_at_label.setText(local_wall_time(transaction.created_at))
        self.created_at_label.setToolTip(_format_datetime(transaction.created_at))
        self.created_at_label.setAccessibleName("记录时间")
        forward: Counter[ExecutionStatus] = Counter()
        undo: Counter[UndoStatus] = Counter()
        for operation in transaction.operations:
            forward[operation.status] += 1
            if operation.status is ExecutionStatus.SUCCESS or (
                operation.undo_status is not UndoStatus.PENDING
            ):
                undo[operation.display_undo_status] += 1
        if undo[UndoStatus.CONFLICT] and transaction.display_status is TransactionStatus.COMPLETED:
            self.detail_heading.setText("撤销受阻")
        outcomes = " · ".join(
            f"{count} 项{execution_text(status)}" for status, count in forward.items()
        )
        show_undo = (
            transaction.undo_state is not None
            or transaction.status in {TransactionStatus.UNDONE, TransactionStatus.UNDO_PARTIAL}
            or any(status is not UndoStatus.PENDING for status in undo)
        )
        self.operations_table.setColumnHidden(2, not show_undo)
        if show_undo:
            undo_summary = " · ".join(
                f"{undo[status]} 项{label}"
                for status, label in (
                    (UndoStatus.SUCCESS, "成功"),
                    (UndoStatus.FAILED, "失败"),
                    (UndoStatus.CONFLICT, "冲突"),
                    (UndoStatus.PENDING, "未撤销"),
                )
                if undo[status]
            )
            outcomes = (
                f"重命名 {outcomes}  /  撤销 {undo_summary or _undo_transaction_text(transaction)}"
            )
        self.journal_facts_label.setText(outcomes)

    def _render_recovery(self, transaction: RenameTransaction) -> None:
        has_recovery_info = any(
            value is not None
            for value in (
                transaction.recovery_stage,
                transaction.recovery_sequence,
                transaction.recovery_error,
            )
        )
        if transaction.unresolved:
            stage = "撤销" if transaction.recovery_stage == "undo" else "重命名"
            self.recovery_banner.show_status(
                BannerState.BLOCKED,
                f"{stage}中断，已暂停重命名和撤销",
                "请核对下方的来源和目标路径，确认哪些文件夹已改名。",
            )
        else:
            self.recovery_banner.clear_status()
        if not has_recovery_info and not transaction.unresolved:
            self.recovery_label.clear()
            self.recovery_label.hide()
            return
        details = [
            f"恢复阶段：{_recovery_stage_text(transaction.recovery_stage)}",
            f"操作序号：{_recovery_sequence_text(transaction.recovery_sequence)}",
        ]
        if transaction.recovery_error:
            details.append(f"原因：{_short_error(transaction.recovery_error)}")
        if transaction.undo_state is not None and transaction.undo_state.unresolved:
            details.append(
                f"撤销结果未确认。重命名状态：{transaction_status_text(transaction.status)}"
            )
        self.recovery_label.setText("\n".join(details))
        self.recovery_label.show()

    def _render_operations(
        self,
        transaction: RenameTransaction,
        *,
        preserve_sequence: int | None = None,
    ) -> None:
        self._operations = transaction.operations
        table = self.operations_table
        with QSignalBlocker(table.selectionModel()):
            table.set_operations(self._operations)
            if self._operations:
                row = 0
                if preserve_sequence is not None:
                    row = next(
                        (
                            i
                            for i, op in enumerate(self._operations)
                            if op.sequence == preserve_sequence
                        ),
                        0,
                    )
                table.setCurrentIndex(self.operations_model.index(row, 0))
                table.selectRow(row)
        self._show_operation_detail(table.currentIndex().row())

    def _operation_selection_changed(self, current: QModelIndex, _previous: QModelIndex) -> None:
        self._show_operation_detail(current.row())

    def _show_operation_detail(self, row: int) -> None:
        operation = self.operations_model.operation_at(row)
        if operation is None:
            self._clear_operation_detail()
            return
        self._show_operation_detail_for(operation)

    def _show_operation_detail_for(self, operation: RenameOperation) -> None:
        self.source_path_value.set_path(str(operation.source_path))
        self.target_path_value.set_path(str(operation.target_path))
        observation = self._observations_by_sequence.get(operation.sequence)
        self._set_selected_path_observation(
            self.source_path_value,
            self.source_observation_diagnostic,
            observation.source if observation else None,
        )
        self._set_selected_path_observation(
            self.target_path_value,
            self.target_observation_diagnostic,
            observation.target if observation else None,
        )
        self.execution_error_value.setPlainText(operation.error or "")
        execution_group = self.execution_error_value.parentWidget()
        assert execution_group is not None
        execution_group.setVisible(bool(operation.error))
        self.undo_error_value.setPlainText(operation.undo_error or "")
        undo_group = self.undo_error_value.parentWidget()
        assert undo_group is not None
        undo_group.setVisible(bool(operation.undo_error))
        self.operation_detail_section.show()
        self._update_technical_operation(operation)

    @staticmethod
    def _set_selected_path_observation(
        label: _ElidedPathLabel,
        diagnostic: QLabel,
        observation: CurrentPathObservation | None,
    ) -> None:
        label.setAccessibleDescription(f"{label.full_path}，{observation_text(observation)}")
        detail = (
            observation.error if observation and observation.state is CurrentPathState.ERROR else ""
        )
        diagnostic.setText(_short_error(detail) if detail else "")
        diagnostic.setVisible(bool(detail))

    def _clear_operation_detail(self) -> None:
        self.source_path_value.set_path("")
        self.target_path_value.set_path("")
        self.source_observation_diagnostic.clear()
        self.source_observation_diagnostic.hide()
        self.target_observation_diagnostic.clear()
        self.target_observation_diagnostic.hide()
        self.execution_error_value.clear()
        self.undo_error_value.clear()
        self.operation_detail_section.hide()
        self.technical_operation_label.clear()

    def _update_technical_details(self, transaction: RenameTransaction) -> None:
        self.transaction_id_value.setText(transaction.transaction_id)
        facts = [
            f"原始事务状态：{transaction.status.value}",
            f"撤销状态：{transaction.undo_state.value if transaction.undo_state else '未记录'}",
        ]
        for name, value in (
            ("创建", transaction.created_at),
            ("完成", transaction.completed_at),
            ("开始撤销", transaction.undo_started_at),
            ("完成撤销", transaction.undo_completed_at),
        ):
            if value is not None:
                facts.append(f"{name}时间：{local_datetime(value).isoformat()}")
        if transaction.recovery_error:
            facts.append(f"恢复记录：{transaction.recovery_error}")
        self.technical_facts_label.setText("\n".join(facts))

    def _update_technical_operation(self, operation: RenameOperation) -> None:
        operation_id = operation.operation_id
        facts = [
            f"操作序号：{operation.sequence}",
            f"操作 ID：{operation_id if operation_id is not None else '未记录'}",
            f"原始执行状态：{operation.status.value}",
            f"原始撤销状态：{operation.undo_status.value}",
        ]
        if operation.executed_at:
            facts.append(f"执行时间：{local_datetime(operation.executed_at).isoformat()}")
        if operation.undone_at:
            facts.append(f"撤销时间：{local_datetime(operation.undone_at).isoformat()}")
        self.technical_operation_label.setText("\n".join(facts))

    @Slot(bool)
    def _toggle_technical_details(self, expanded: bool) -> None:
        self.technical_section.setVisible(expanded)
        self.technical_toggle.setArrowType(
            Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow
        )
        action = "收起" if expanded else "展开"
        self.technical_toggle.setAccessibleDescription(f"{action}事务 ID、原始状态和精确时间")

    def _show_transaction_error(self, transaction_id: str, error: Exception) -> None:
        self.transaction_list.setCurrentRow(-1)
        self._show_empty_detail("无法读取这次重命名记录", _short_error(str(error)))
        self.transaction_id_value.setText(transaction_id)

    def _show_empty_detail(
        self, title: str, description: str, *, show_action: bool = False
    ) -> None:
        self.cancel_inspection()
        self.observe_button.setEnabled(False)
        self._selected_id = None
        self._selected_transaction = None
        self.action_button.hide()
        self.master.setVisible(bool(self.transaction_list.count()))
        self.organize_button.setVisible(show_action)
        self.query_status_label.clear()
        self.query_status_label.hide()
        self.detail_heading.clear()
        self.created_at_label.clear()
        self.empty_title.setText(title)
        self.empty_description.setText(description)
        self.empty_state.show()
        self.history_detail.hide()
        self.root_path_value.set_path("")
        self.transaction_id_value.clear()
        self.journal_facts_label.clear()
        self.recovery_label.clear()
        self.recovery_label.hide()
        self.recovery_banner.clear_status()
        self.observation_summary.clear()
        self.observation_summary.hide()
        self.observation_updated_label.clear()
        self.observation_status_banner.clear_status()
        self.technical_toggle.setChecked(False)
        self.technical_toggle.setEnabled(False)
        self.technical_facts_label.clear()
        self.technical_operation_label.clear()
        self.operations_heading.show()
        self.operations_table.show()
        self.operations_table.set_operations(())
        self._operations = ()
        self._observations_by_sequence = {}
        self._clear_operation_detail()

    @Slot()
    def _show_older_page(self) -> None:
        self._load_page(self._offset + self.PAGE_SIZE)

    @Slot()
    def _show_newer_page(self) -> None:
        self._load_page(max(0, self._offset - self.PAGE_SIZE))


def _copy_button(name: str, get_text: Callable[[], str]) -> QPushButton:
    button = QPushButton("复制")
    button.setAccessibleName(name)
    button.setToolTip(name)
    set_button_role(button, ButtonRole.QUIET)
    button.setFixedWidth(button.fontMetrics().horizontalAdvance("已复制") + 24)
    reset = QTimer(button, singleShot=True, interval=1400)
    reset.timeout.connect(lambda: button.setText("复制"))

    def copy() -> None:
        QApplication.clipboard().setText(get_text())
        button.setText("已复制")
        reset.start()

    button.clicked.connect(copy)
    return button


def _caption(text: str = "") -> QLabel:
    label = QLabel()
    label.setObjectName("pageDescription")
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setText(text)
    return label


def _section_title(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("sectionLabel")
    return label


def _section_divider() -> QFrame:
    divider = QFrame()
    divider.setFrameShape(QFrame.Shape.HLine)
    divider.setFrameShadow(QFrame.Shadow.Plain)
    divider.setFixedHeight(1)
    divider.setStyleSheet(f"border: 0; background: {LIGHT_COLORS.border};")
    return divider


def _format_datetime(value: datetime, local_timezone: tzinfo | None = None) -> str:
    local = local_datetime(value, local_timezone)
    offset = local.utcoffset() or timedelta(0)
    offset_minutes = int(offset.total_seconds() // 60)
    sign = "+" if offset_minutes >= 0 else "-"
    hours, minutes = divmod(abs(offset_minutes), 60)
    return f"{local:%Y-%m-%d %H:%M:%S} (UTC{sign}{hours:02d}:{minutes:02d})"


def _recovery_sequence_text(sequence: int | None) -> str:
    return str(sequence) if sequence is not None else "未记录"


def _recovery_stage_text(stage: str | None) -> str:
    if stage is None:
        return "未记录"
    return {"forward": "重命名执行", "undo": "撤销"}.get(stage, "未记录")


def _short_error(value: str, *, limit: int = 240) -> str:
    compact = " ".join(value.split())
    return compact if len(compact) <= limit else f"{compact[: limit - 1]}…"


def _problem_row(transaction: RenameTransaction) -> int | None:
    """Jump to the relevant operation only for explicit record links."""
    if transaction.recovery_sequence is not None:
        for row, op in enumerate(transaction.operations):
            if op.sequence == transaction.recovery_sequence:
                return row
    for row, op in enumerate(transaction.operations):
        if op.display_undo_status in {UndoStatus.CONFLICT, UndoStatus.FAILED}:
            return row
    for row, op in enumerate(transaction.operations):
        if op.status in {
            ExecutionStatus.FAILED, ExecutionStatus.RECOVERY_REQUIRED,
            ExecutionStatus.PRECONDITION_FAILED, ExecutionStatus.REJECTED,
        }:
            return row
    return None


def _undo_transaction_text(transaction: RenameTransaction) -> str:
    state = transaction.undo_state
    if state is None:
        if transaction.status is TransactionStatus.UNDONE:
            return "已完成（旧版记录）"
        if transaction.status is TransactionStatus.UNDO_PARTIAL:
            return "部分完成（旧版记录）"
        return "尚无撤销记录"
    return {
        UndoTransactionState.IN_PROGRESS: "进行中",
        UndoTransactionState.RECOVERY_REQUIRED: "需要检查",
        UndoTransactionState.SUCCESS: "已完成",
        UndoTransactionState.PARTIAL: "部分完成",
    }[state]


class _DisclosureButton(QToolButton):
    """Support both native Space activation and Enter for disclosure."""

    def keyPressEvent(self, event) -> None:
        if event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            self.click()
            event.accept()
        else:
            super().keyPressEvent(event)


class _ElidedPathLabel(QLabel):
    """Selectable read-only path text with a complete-path copy affordance nearby."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.full_path = ""
        wrap_long_tooltips(self)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(60)
        self.setAccessibleName("完整路径")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def set_path(self, path: str) -> None:
        self.full_path = path
        self.setAccessibleDescription(path)
        self.updateGeometry()
        self._update_elision()

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        hint.setWidth(min(560, max(60, self.fontMetrics().horizontalAdvance(self.full_path) + 8)))
        return hint

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_elision()

    def _update_elision(self) -> None:
        shown = self.fontMetrics().elidedText(
            self.full_path,
            Qt.TextElideMode.ElideMiddle,
            max(0, self.width() - 8),
        )
        self.setText(shown)
        self.setToolTip(self.full_path if shown != self.full_path else "")
