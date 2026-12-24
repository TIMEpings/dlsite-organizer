"""Compact drag-and-drop window for the immediate, journalled rename flow."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import cast

from PySide6.QtCore import QEvent, QSize, Qt, QThread, Signal, Slot
from PySide6.QtGui import QCloseEvent, QShowEvent
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from dlsite_organizer.app.branding import load_application_icon
from dlsite_organizer.app.quick_action_controller import (
    QuickActionAdmissionResult,
    QuickActionAdmissionStatus,
    QuickActionController,
    QuickActionFinished,
    QuickActionProgress,
    QuickActionRequest,
)
from dlsite_organizer.app.runtime import RuntimeSignals
from dlsite_organizer.app.settings import SettingsService
from dlsite_organizer.domain.organizer import RenamePlanStatus
from dlsite_organizer.domain.rename_execution import ExecutionStatus, UndoResult, UndoStatus
from dlsite_organizer.services.quick_rename import (
    QuickRenameResult,
    QuickRenameService,
    QuickRenameStatus,
)
from dlsite_organizer.services.undo_service import UndoService
from dlsite_organizer.ui.theme import apply_light_theme, light_stylesheet
from dlsite_organizer.ui.theme.icons import lightweight_action_icon
from dlsite_organizer.ui.theme.palette import use_custom_focus_border
from dlsite_organizer.ui.theme.tokens import LIGHT_COLORS
from dlsite_organizer.ui.widgets.drop_zone import UnifiedDropZone
from dlsite_organizer.ui.widgets.title_bar import TitleBar
from dlsite_organizer.ui.windows.native_chrome import WindowsChrome
from dlsite_organizer.ui.workers.quick_rename_worker import QuickRenameWorker
from dlsite_organizer.ui.workers.rename_worker import RenameActionWorker


class LightweightWindow(QMainWindow):
    """A small, shared-services window whose drop is explicit quick-action intent."""

    full_mode_requested = Signal()
    settings_requested = Signal()
    quick_action_finished = Signal(object)
    quick_action_failed = Signal(str)

    def __init__(
        self,
        quick_rename_service: QuickRenameService,
        undo_service: UndoService,
        settings_service: SettingsService,
        parent: QWidget | None = None,
        runtime_signals: RuntimeSignals | None = None,
        quick_action_controller: QuickActionController | None = None,
    ) -> None:
        super().__init__(parent)
        self._native_chrome: WindowsChrome | None = None
        application = QApplication.instance()
        if isinstance(application, QApplication):
            apply_light_theme(application)
        self._quick_rename_service = quick_rename_service
        self._undo_service = undo_service
        self._settings_service = settings_service
        self._runtime_signals = runtime_signals
        self._quick_action_controller = quick_action_controller
        self._quick_action_active_request_id: int | None = None
        self._close_handler: Callable[[object, object], None] | None = None
        self._thread: QThread | None = None
        self._worker: QuickRenameWorker | RenameActionWorker | None = None
        self._last_result: QuickRenameResult | None = None
        self._last_undo_result: UndoResult | None = None
        self.setWindowTitle("DLsite Organizer — 轻量模式")
        self.setWindowIcon(load_application_icon())
        self._build_ui()
        # Match Full Mode's initialization order: remove native frame margins
        # before Qt records the requested normal/restore client geometry.
        self.ensurePolished()
        if self._native_chrome is not None:
            self._native_chrome.attach()
        # Derive the compact default from the post-header layout rather than
        # preserving a screenshot-sized fixed height.  The explicit minimum
        # keeps the operation list and action row usable on resize.
        minimum_height = self.minimumSizeHint().height()
        self.setMinimumSize(460, max(280, minimum_height))
        self.resize(540, max(310, minimum_height))
        self.drop_zone.paths_dropped.connect(self._handle_drop)
        self.undo_button.clicked.connect(self.undo_recent)
        self.settings_button.clicked.connect(self.settings_requested.emit)
        self.full_mode_button.clicked.connect(self._request_full_mode)
        self._refresh_recent_transaction()
        if self._runtime_signals is not None:
            self._runtime_signals.mutation_history_changed.connect(
                self.refresh_mutation_state
            )
        if self._quick_action_controller is not None:
            self._quick_action_controller.request_started.connect(self._quick_action_started)
            self._quick_action_controller.request_progress.connect(self._quick_action_progress)
            self._quick_action_controller.request_finished.connect(self._quick_action_finished)

    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("applicationSurface")
        frame = QVBoxLayout(central)
        frame.setContentsMargins(0, 0, 0, 0)
        frame.setSpacing(0)
        self.title_bar = TitleBar(central)
        self.title_bar.title_label.setText(self.windowTitle())
        self.title_bar.minimize_requested.connect(self.showMinimized)
        self.title_bar.maximize_requested.connect(self._toggle_maximized)
        self.title_bar.close_requested.connect(self.close)
        self._native_chrome = WindowsChrome.create(self)
        self.title_bar.setVisible(self._native_chrome is not None)
        frame.addWidget(self.title_bar)
        self.drop_body = QWidget(central)
        layout = QVBoxLayout(self.drop_body)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(8)
        frame.addWidget(self.drop_body, 1)

        self.drop_zone = UnifiedDropZone(
            "拖入作品文件夹",
            "松开后立即按当前规则重命名",
        )
        layout.addWidget(self.drop_zone)

        self.status_label = self.drop_zone.status_label
        self.operation_list = self.drop_zone.operation_list

        actions = QHBoxLayout()
        self.undo_button = self._action_button("undo", "撤销最近一次")
        self.settings_button = self._action_button("settings", "设置")
        self.full_mode_button = self._action_button("full", "切换到完整模式")
        self.undo_button.setText("撤销上次")
        self.full_mode_button.setText("完整模式")
        self.full_mode_button.setProperty("modeSwitch", True)
        self.undo_button.setShortcut("Ctrl+Z")
        self.undo_button.setToolTip("撤销最近一次重命名  Ctrl+Z")
        self.settings_button.setShortcut("Ctrl+,")
        self.settings_button.setToolTip("设置  Ctrl+,")
        self.full_mode_button.setToolTip("先预览再重命名，也可以查询作品和查看历史")
        actions.addWidget(self.undo_button)
        actions.addStretch(1)
        actions.addWidget(self.settings_button)
        actions.addWidget(self.full_mode_button)
        self.drop_zone.surface.addLayout(actions)
        self.drop_zone.configure_drop_descendants()
        self.setCentralWidget(central)
        self.setStyleSheet(light_stylesheet() + _LIGHTWEIGHT_STYLES)

    def _action_button(self, icon: str, name: str) -> QPushButton:
        button = QPushButton()
        button.setObjectName("lightweightAction")
        # _LIGHTWEIGHT_STYLES supplies this action's explicit :focus border.
        use_custom_focus_border(button)
        button.setIcon(lightweight_action_icon(icon))
        button.setIconSize(QSize(18, 18))
        button.setFixedHeight(36)
        if icon == "settings":
            button.setFixedWidth(36)
        button.setToolTip(name)
        button.setAccessibleName(name)
        button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        return button

    def focus_quick_rename(self) -> None:
        target = self.operation_list if self.operation_list.count() else self.full_mode_button
        target.setFocus(Qt.FocusReason.OtherFocusReason)

    def start_quick_rename(
        self,
        paths: Path | str | Sequence[Path | str],
    ) -> None:
        """Start one explicit quick action, used by the Explorer boundary."""
        normalized = (paths,) if isinstance(paths, (str, Path)) else tuple(paths)
        self._handle_drop(normalized)

    @Slot(object)
    def _handle_drop(self, value: object) -> None:
        paths = tuple(cast(Sequence[Path | str], value))
        if not paths:
            return
        if self._quick_action_controller is not None:
            if self._thread is not None:
                return
            admission = self._quick_action_controller.submit(paths)
            if not admission.accepted:
                self._show_admission_result(admission)
            elif admission.request is not None and self._quick_action_active_request_id != (
                admission.request.request_id
            ):
                self.status_label.setProperty("state", "loading")
                self.status_label.setText(
                    f"已排队，前面还有 {admission.queue_depth} 批。"
                )
                self._refresh_status_style()
            return
        if self._thread is not None:
            return
        self.operation_list.clear()
        self.status_label.setProperty("state", "loading")
        self.status_label.setText("正在查询作品信息…")
        self._refresh_status_style()
        thread = QThread()
        worker = QuickRenameWorker(self._quick_rename_service, paths)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._show_progress)
        worker.result_ready.connect(self._show_result)
        worker.failed.connect(self._show_error)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._operation_finished)
        self._thread = thread
        self._worker = worker
        self._set_busy()
        thread.start()

    @Slot(str)
    def _show_progress(self, message: str) -> None:
        self.status_label.setProperty("state", "loading")
        self.status_label.setText(message)
        self._refresh_status_style()

    @Slot(object)
    def _quick_action_started(self, value: object) -> None:
        request = cast(QuickActionRequest, value)
        self._quick_action_active_request_id = request.request_id
        self.operation_list.clear()
        self.status_label.setProperty("state", "loading")
        self.status_label.setText("正在查询作品信息…")
        self._refresh_status_style()
        self._set_busy()

    @Slot(object)
    def _quick_action_progress(self, value: object) -> None:
        progress = cast(QuickActionProgress, value)
        if progress.request.request_id != self._quick_action_active_request_id:
            return
        self._show_progress(progress.message)

    @Slot(object)
    def _quick_action_finished(self, value: object) -> None:
        finished = cast(QuickActionFinished, value)
        if finished.request.request_id != self._quick_action_active_request_id:
            return
        self._quick_action_active_request_id = None
        if finished.error is not None:
            self._show_error(finished.error)
        elif isinstance(finished.result, QuickRenameResult):
            self._show_result(finished.result)
        else:
            self._show_error("轻量模式执行失败，详细信息已写入日志。")
        self._set_busy()

    def _show_admission_result(self, result: QuickActionAdmissionResult) -> None:
        messages = {
            QuickActionAdmissionStatus.DUPLICATE: "该目录已在 Quick Rename 队列中。",
            QuickActionAdmissionStatus.QUEUE_FULL: "Quick Rename 队列已满，请稍后重试。",
            QuickActionAdmissionStatus.SHUTTING_DOWN: (
                "应用正在退出，未接受新的 Quick Rename 操作。"
            ),
            QuickActionAdmissionStatus.REJECTED: "本次 Quick Rename 输入无效，未执行任何文件修改。",
        }
        self._show_error(result.detail or messages.get(result.status, "Quick Rename 未被接受。"))

    @Slot(object)
    def _show_result(self, value: object) -> None:
        result = cast(QuickRenameResult, value)
        self._last_result = result
        self.operation_list.clear()
        operations = (
            {op.source_path: op for op in result.execution.operations} if result.execution else {}
        )
        for plan in result.plans:
            operation = operations.get(plan.source_path)
            target = plan.proposed_name
            if operation and operation.status is ExecutionStatus.SUCCESS:
                outcome = "已重命名"
                summary = f"{plan.current_name}  →  {operation.target_path.name}"
            elif plan.status is RenamePlanStatus.UNCHANGED:
                outcome = "无需改动"
                summary = f"{plan.current_name}  ·  {outcome}"
            else:
                outcome = plan.error or (operation.error if operation else None) or "未执行"
                summary = f"{plan.current_name}  ·  {outcome}"
            details = f"{outcome}\n{plan.current_name}"
            if target:
                details += f"  →  {target}"
            self.operation_list.add_full_text(details, summary=summary)

        if result.status is QuickRenameStatus.SUCCESS:
            self.status_label.setProperty("state", "success")
            self.status_label.setText(
                f"已重命名 {result.execution.success_count if result.execution else 0} 个文件夹"
            )
        elif result.status is QuickRenameStatus.NO_CHANGE:
            self.status_label.setProperty("state", "success")
            self.status_label.setText("名称已符合规则，无需改动")
        elif result.status is QuickRenameStatus.RECOVERY_REQUIRED:
            self.status_label.setProperty("state", "error")
            self.status_label.setText("上次重命名需要恢复，请在完整模式下查看历史。")
        elif result.mutated:
            self.status_label.setProperty("state", "error")
            count = result.execution.success_count if result.execution else 0
            self.status_label.setText(f"已重命名 {count} 项，遇到错误后停止")
        else:
            self.status_label.setProperty("state", "error")
            self.status_label.setText(result.error or "未执行重命名")
        self._refresh_status_style()
        self._refresh_recent_transaction()
        self.quick_action_finished.emit(result)

    @Slot()
    def undo_recent(self) -> None:
        if self.is_busy():
            return
        try:
            transaction = self._undo_service.latest_transaction()
        except Exception as exc:
            self._show_error(f"无法读取最近事务：{exc}")
            return
        if transaction is None:
            self._refresh_recent_transaction()
            return
        count = sum(
            operation.status.name == "SUCCESS" and operation.undo_status.name != "SUCCESS"
            for operation in transaction.operations
        )
        answer = QMessageBox.question(
            self,
            "确认撤销重命名",
            f"将 {count} 个文件夹恢复原名？\n{transaction.root}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._start_action(
            lambda callback: self._undo_service.undo(
                transaction.transaction_id,
                confirmed=True,
                progress_callback=callback,
            ),
            self._show_undo_result,
        )

    def _start_action(self, action, result_handler) -> None:
        if self.is_busy():
            return
        thread = QThread()
        worker = RenameActionWorker(action)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._show_action_progress)
        worker.result_ready.connect(result_handler)
        worker.failed.connect(self._show_error)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._operation_finished)
        self._thread = thread
        self._worker = worker
        self._set_busy()
        thread.start()

    @Slot(int, int, str, str)
    def _show_action_progress(self, completed: int, total: int, source: str, target: str) -> None:
        self.status_label.setProperty("state", "loading")
        self.status_label.setText(f"正在处理 {completed} / {total}: {source} → {target}")
        self._refresh_status_style()

    @Slot(object)
    def _show_undo_result(self, value: object) -> None:
        result = cast(UndoResult, value)
        self._last_undo_result = result
        self.operation_list.clear()
        for operation in result.operations:
            if operation.status is not ExecutionStatus.SUCCESS:
                continue
            if operation.undo_status is UndoStatus.SUCCESS:
                text = f"{operation.target_path.name}  →  {operation.source_path.name}"
            else:
                text = f"{operation.target_path.name}  ·  {operation.undo_error or '尚未撤销'}"
            self.operation_list.add_full_text(text)
        if result.status.name == "UNDONE":
            self.status_label.setProperty("state", "success")
            self.status_label.setText(f"已恢复 {result.success_count} 个文件夹的原名")
        elif result.status.name == "UNDO_PARTIAL":
            summary = (
                f"已恢复 {result.success_count} 项，尚未撤销 {result.pending_count} 项"
                f"（其中 {result.failed_count} 项失败）。"
            )
            self.status_label.setProperty("state", "error")
            detail = f" {result.error}" if result.error else ""
            self.status_label.setText(summary + detail)
        elif result.status.name == "RECOVERY_REQUIRED":
            self._show_error(
                "撤销中断，需要恢复。"
                + (f" {result.error}" if result.error else "")
            )
        else:
            self._show_error(result.error or "撤销未执行。")
        self._refresh_status_style()
        self._refresh_recent_transaction()

    @Slot(str)
    def _show_error(self, message: str) -> None:
        self.status_label.setProperty("state", "error")
        self.status_label.setText(message)
        self._refresh_status_style()
        self.quick_action_failed.emit(message)

    @Slot()
    def _operation_finished(self) -> None:
        self._thread = None
        self._worker = None
        self._set_busy()

    @Slot()
    def refresh_mutation_state(self) -> None:
        """Refresh journal-backed controls from the shared undo truth."""
        self._refresh_recent_transaction()

    def showEvent(self, event: QShowEvent) -> None:
        """Re-read mutation state whenever a hidden lightweight window is activated."""
        super().showEvent(event)
        self.refresh_mutation_state()
        if self._native_chrome is not None:
            self._native_chrome.attach()

    @Slot()
    def _toggle_maximized(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and hasattr(self, "title_bar"):
            self.title_bar.set_maximized(self.isMaximized())

    def nativeEvent(self, event_type, message) -> tuple[bool, int]:
        chrome = self._native_chrome
        if chrome is not None and event_type == b"windows_generic_MSG":
            handled, result = chrome.handle(int(message))
            if handled:
                return handled, result
        return False, 0

    @Slot()
    def _request_full_mode(self) -> None:
        if self._thread is not None:
            return
        self.full_mode_requested.emit()

    def _set_busy(self) -> None:
        busy = self.is_busy()
        self.settings_button.setEnabled(not busy)
        self.full_mode_button.setEnabled(not busy)
        self._refresh_recent_transaction()

    def _refresh_recent_transaction(self) -> None:
        try:
            unresolved = self._undo_service.unresolved_transaction()
            if unresolved is not None:
                self.drop_zone.set_drop_enabled(False)
                self.undo_button.setEnabled(False)
                if not self.is_busy():
                    self.status_label.setProperty("state", "error")
                    self.status_label.setText("上次重命名需要恢复，请在完整模式下查看历史。")
                    self._refresh_status_style()
                return
            transaction = self._undo_service.latest_transaction()
        except Exception:
            self.drop_zone.set_drop_enabled(False)
            self.undo_button.setEnabled(False)
            self.status_label.setProperty("state", "error")
            self.status_label.setText("无法读取重命名记录。")
            self._refresh_status_style()
            return
        if self.is_busy():
            self.drop_zone.set_drop_enabled(False, busy=True)
            self.undo_button.setEnabled(False)
            return
        if transaction is None:
            self.drop_zone.set_drop_enabled(True)
            self.undo_button.setEnabled(False)
            return
        pending = sum(
            operation.status.name == "SUCCESS" and operation.undo_status.name != "SUCCESS"
            for operation in transaction.operations
        )
        self.drop_zone.set_drop_enabled(True)
        self.undo_button.setEnabled(pending > 0)

    def is_busy(self) -> bool:
        return self._thread is not None or (
            self._quick_action_controller is not None
            and self._quick_action_controller.active_request is not None
        )

    def _refresh_status_style(self) -> None:
        self.status_label.setVisible(bool(self.status_label.text()))
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)

    def set_close_handler(self, handler: Callable[[object, object], None]) -> None:
        """Install the application lifecycle's explicit close boundary."""
        self._close_handler = handler

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._close_handler is not None:
            self._close_handler(self, event)
            return
        if self.is_busy():
            event.ignore()
            QMessageBox.information(self, "任务进行中", "请等待当前任务结束后再退出。")
            return
        event.accept()


_LIGHTWEIGHT_STYLES = f"""
#applicationSurface {{ background: {LIGHT_COLORS.surface}; }}
#unifiedDropZone {{ background: transparent; border: 0; }}
QPushButton#lightweightAction {{
  background: transparent; color: {LIGHT_COLORS.text_secondary};
  border: 1px solid transparent; border-radius: 8px; padding: 0 10px;
}}
QPushButton#lightweightAction:hover {{ background: {LIGHT_COLORS.selection}; }}
QPushButton#lightweightAction:pressed {{ background: {LIGHT_COLORS.border}; }}
QPushButton#lightweightAction:focus {{ border-color: {LIGHT_COLORS.focus}; }}
QPushButton#lightweightAction[modeSwitch="true"]:enabled {{
  color: {LIGHT_COLORS.text_primary}; background: {LIGHT_COLORS.background};
  border-color: {LIGHT_COLORS.border};
}}
QPushButton#lightweightAction[modeSwitch="true"]:hover {{
  color: {LIGHT_COLORS.accent}; background: {LIGHT_COLORS.selection};
}}
QPushButton#lightweightAction[modeSwitch="true"]:focus {{ border-color: {LIGHT_COLORS.focus}; }}
QPushButton#lightweightAction:disabled {{ color: #9099AD; }}
#quickOperationList {{ background: {LIGHT_COLORS.background}; border: 0; border-radius: 8px; }}
#quickOperationList::item {{ padding: 3px 7px; color: {LIGHT_COLORS.text_secondary}; }}
#quickOperationList::item:selected {{
  background: {LIGHT_COLORS.selection};
  color: {LIGHT_COLORS.text_primary};
}}
"""
