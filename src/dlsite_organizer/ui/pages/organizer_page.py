"""Organizer page: review RenamePlans and execute confirmed safe renames."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import cast

from PySide6.QtCore import (
    QEvent,
    QItemSelectionModel,
    QModelIndex,
    QPoint,
    QSize,
    Qt,
    QThread,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import QAction, QKeySequence, QResizeEvent, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTableView,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from dlsite_organizer.domain.organizer import (
    RenamePlan,
    RenamePlanStatus,
)
from dlsite_organizer.domain.rename_execution import (
    RenameExecutionResult,
    RenameTransaction,
    TransactionStatus,
    UndoResult,
    UndoStatus,
)
from dlsite_organizer.services.drop_input import (
    DropInputError,
    DropInputService,
)
from dlsite_organizer.services.organizer import OrganizerPreview, OrganizerService
from dlsite_organizer.services.rename_executor import RenameExecutor
from dlsite_organizer.services.rename_paths import normalized_path_identity
from dlsite_organizer.services.undo_service import UndoService
from dlsite_organizer.ui.confirmations import confirm_rename, confirm_undo
from dlsite_organizer.ui.delegates.organizer_delegates import (
    OrganizerCheckDelegate,
    OrganizerStatusDelegate,
    OrganizerTextDelegate,
    OrganizerWorkDelegate,
)
from dlsite_organizer.ui.formatting import batch_title, local_datetime
from dlsite_organizer.ui.models.organizer_preview_model import (
    OrganizerPreviewModel,
    plan_status_label,
)
from dlsite_organizer.ui.organizer_feedback import operation_feedback
from dlsite_organizer.ui.state.organizer_state import (
    BusyOperation,
    OrganizerState,
    ScanMode,
    merge_previews,
)
from dlsite_organizer.ui.state.organizer_state import (
    PreviewStaleReason as PreviewStaleReason,
)
from dlsite_organizer.ui.theme.icons import (
    execution_check_icon,
    lightweight_action_icon,
    navigation_icon,
)
from dlsite_organizer.ui.theme.stylesheet import set_button_role
from dlsite_organizer.ui.theme.tokens import LIGHT_COLORS, ButtonRole, Geometry
from dlsite_organizer.ui.widgets.compact_drop_area import CompactDirectoryDropArea
from dlsite_organizer.ui.widgets.elided_label import ElidedLabel
from dlsite_organizer.ui.widgets.illustration import Illustration
from dlsite_organizer.ui.widgets.organizer_review import (
    OrganizerBulkMenuButton,
    OrganizerPathDisplay,
    OrganizerSummary,
)
from dlsite_organizer.ui.widgets.page_header import PageHeader, PageLayout
from dlsite_organizer.ui.widgets.preview_search import PreviewSearch, adjacent_row
from dlsite_organizer.ui.widgets.status_banner import BannerState, StatusBanner
from dlsite_organizer.ui.workers.organizer_worker import OrganizerWorker, OrganizerWorkerResult
from dlsite_organizer.ui.workers.rename_worker import RenameActionWorker

logger = logging.getLogger(__name__)


class OrganizerPage(QWidget):
    """Present scan results and expose explicit rename and undo actions."""

    view_transaction_requested = Signal(str)
    lookup_requested = Signal(str)
    busy_changed = Signal(bool)
    action_result = Signal(object)

    def __init__(
        self,
        organizer_service: OrganizerService,
        parent: QWidget | None = None,
        *,
        execution_service: RenameExecutor | None = None,
        undo_service: UndoService | None = None,
        drop_input_service: DropInputService | None = None,
    ) -> None:
        super().__init__(parent)
        self._organizer_service = organizer_service
        self._execution_service = execution_service
        self._undo_service = undo_service
        self._drop_input_service = drop_input_service or DropInputService()
        self._thread: QThread | None = None
        self._worker: OrganizerWorker | None = None
        self._action_worker: RenameActionWorker | None = None
        self.state = OrganizerState(settings_generation=organizer_service.settings_generation)
        self.preview_model = OrganizerPreviewModel(self.state, self)
        self._next_scan_mode = ScanMode.REPLACE
        self._ready_count = 0
        self._issue_rows: list[int] = []
        self._status_kinds: set[RenamePlanStatus] = set()
        self._build_ui()
        self._install_workspace_drop_routing()

        self.browse_button.clicked.connect(self.choose_root)
        self.open_folder_button.clicked.connect(self.open_folder)
        self.enter_path_button.clicked.connect(self.focus_root_input)
        self.root_input.returnPressed.connect(self._start_scan_from_button)
        self.search.row_requested.connect(self._locate_row)
        self.lookup_action.triggered.connect(self._lookup_current_work)
        self.issue_button.clicked.connect(self._locate_issue)
        for key, callback in (
            ("Ctrl+O", self.open_folder),
            ("Ctrl+L", self.focus_root_input),
            ("F8", self._locate_issue),
            ("Shift+F8", lambda: self._locate_issue(previous=True)),
        ):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(callback)
        # QPushButton.clicked carries a checked: bool argument.  Keep that
        # signal payload away from start_scan(), whose optional argument is
        # reserved for selective dropped-folder scans.
        self.scan_button.clicked.connect(self._start_scan_from_button)
        self.cancel_button.clicked.connect(self.cancel_scan)
        self.execute_button.clicked.connect(self.execute_rename)
        self.undo_button.clicked.connect(self.undo_recent)
        self.view_transaction_button.clicked.connect(self._view_unresolved_transaction)
        self.root_input.textChanged.connect(self._input_root_changed)
        self.preview_model.checked_changed.connect(self._update_checks)
        self.table.selectionModel().selectionChanged.connect(self._table_selection_changed)
        self.table.selectionModel().currentRowChanged.connect(self._current_row_changed)
        self.remove_button.clicked.connect(self.remove_selected)
        self.clear_button.clicked.connect(self.clear_preview)
        self.detail_toggle.toggled.connect(self._detail_expanded_changed)
        self._refresh_recent_transaction()
        self._update_preview_controls()

    def _build_ui(self) -> None:
        self._page_layout = PageLayout(self)

        self.search = PreviewSearch(self)
        self.page_header = PageHeader("整理文件夹", secondary_action=self.search)
        self.page_header.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Fixed,
        )
        self._page_layout.addWidget(self.page_header)

        # Keep Find, Rename and Undo within reach when details or banners grow.
        self.review_scroll = QScrollArea()
        self.review_scroll.setWidgetResizable(True)
        self.review_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.review_scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._review_body = QWidget()
        layout = self._review_layout = QVBoxLayout(self._review_body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.review_scroll.verticalScrollBar().setObjectName("reviewScrollBar")
        self.review_scroll.setWidget(self._review_body)
        self._review_body.setAutoFillBackground(False)
        self._page_layout.addWidget(self.review_scroll, 1)
        self._build_directory_input()
        layout.addWidget(self.input_panel)
        self._build_preview_context()
        layout.addWidget(self.preview_context)

        self.status_banner = StatusBanner(self)
        layout.addWidget(self.status_banner)
        self.retry_refresh_button = QPushButton("重试刷新")
        set_button_role(self.retry_refresh_button, ButtonRole.SECONDARY)
        self.retry_refresh_button.setAccessibleName("重新刷新当前预览目录")
        self.retry_refresh_button.clicked.connect(self.retry_refresh)
        self.retry_refresh_button.hide()
        layout.addWidget(self.retry_refresh_button, 0, Qt.AlignmentFlag.AlignLeft)

        self._build_empty_state()
        layout.addWidget(self.empty_state, 1)
        self._build_preview_table()
        layout.addWidget(self.table, 1)
        self._build_details()
        layout.addWidget(self.detail_panel)
        self._build_footer()
        self._page_layout.addWidget(self.footer)

        self._feedback_timer = QTimer(self)
        self._feedback_timer.setSingleShot(True)
        self._feedback_timer.setInterval(6500)
        self._feedback_timer.timeout.connect(self._clear_feedback)
        self._detail_user_touched = False
        self._compact_layout = False
        self._journal_unavailable = False
        self._undo_pending = False
        self._undo_successes_before_attempt: frozenset[int] = frozenset()
        self._journal_error_message = ""
        self._resize_table_columns()
        self._update_preview_context()
        self._update_empty_state()
        self._update_detail_expanded(self.detail_toggle.isChecked())

    def _build_directory_input(self) -> None:
        self.input_panel = CompactDirectoryDropArea(self)
        self.drop_zone = self.input_panel
        self.drop_zone.paths_dropped.connect(self._handle_drop_paths)
        input_layout = self._input_layout = QVBoxLayout(self.input_panel)
        input_layout.setContentsMargins(10, 9, 10, 9)
        input_layout.setSpacing(0)
        self._editing_path = False

        root_label = QLabel("扫描目录")
        self.root_label = root_label
        root_label.setObjectName("sectionLabel")
        root_label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        root_label.setMinimumWidth(root_label.sizeHint().width() + 8)
        self.root_input = QLineEdit()
        root_label.setBuddy(self.root_input)
        self.root_input.setAccessibleName("扫描目录")
        self.root_input.setPlaceholderText("输入作品所在的根目录，按 Enter 扫描")
        self.root_input.setClearButtonEnabled(True)
        self.root_input.setMinimumWidth(0)
        self.root_input.setAcceptDrops(False)
        escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self.root_input)
        escape.setContext(Qt.ShortcutContext.WidgetShortcut)
        escape.activated.connect(self._leave_path_input)
        self.browse_button = QPushButton("浏览…")
        set_button_role(self.browse_button, ButtonRole.SECONDARY)
        self.browse_button.setIcon(navigation_icon("organizer"))
        self.browse_button.setAccessibleName("选择扫描目录")
        root_row = QHBoxLayout()
        root_row.setSpacing(7)
        root_row.addWidget(root_label)
        root_row.addWidget(self.root_input, 1)
        root_row.addWidget(self.browse_button)
        self.scan_button = QPushButton("扫描并预览")
        self.scan_button.setAccessibleName("扫描并预览此目录")
        set_button_role(self.scan_button, ButtonRole.SECONDARY)
        self.cancel_button = QPushButton("取消扫描")
        set_button_role(self.cancel_button, ButtonRole.SECONDARY)
        self.cancel_button.setAccessibleName("取消扫描")
        self.cancel_button.setEnabled(False)
        self.cancel_button.hide()
        root_row.addWidget(self.scan_button)
        root_row.addWidget(self.cancel_button)
        input_layout.addLayout(root_row)

    def _build_preview_context(self) -> None:
        self.preview_context = QWidget(self)
        self.preview_context.setObjectName("organizerPreviewContext")
        context_layout = QVBoxLayout(self.preview_context)
        context_layout.setContentsMargins(0, 0, 0, 0)
        context_layout.setSpacing(2)
        self.preview_path_row = QWidget()
        root_context_row = QHBoxLayout(self.preview_path_row)
        root_context_row.setContentsMargins(0, 0, 0, 0)
        root_context_row.setSpacing(7)
        current_root_label = QLabel("当前预览")
        current_root_label.setObjectName("sectionLabel")
        self.preview_root_display = OrganizerPathDisplay(copy_button=False)
        self.preview_root_display.setAccessibleName("当前预览目录")
        self.summary_label = OrganizerSummary()
        self.summary_label.setObjectName("organizerSummary")
        self.summary_label.setAccessibleName("预览项目统计")
        root_context_row.addWidget(current_root_label)
        root_context_row.addWidget(self.preview_root_display, 1)
        context_layout.addWidget(self.preview_path_row)
        summary_row = QHBoxLayout()
        summary_row.setContentsMargins(0, 0, 0, 0)
        summary_row.addWidget(self.summary_label, 1)
        self.issue_button = QPushButton("定位问题")
        self.issue_button.setAccessibleName("定位下一个问题")
        self.issue_button.setToolTip("下一个问题  F8\n上一个问题  Shift+F8")
        set_button_role(self.issue_button, ButtonRole.QUIET)
        self.issue_button.setStyleSheet("QPushButton { min-height: 30px; padding: 0 8px; }")
        self.issue_button.setFixedHeight(32)
        self.issue_button.hide()
        summary_row.addWidget(self.issue_button)
        self._build_bulk_menu()
        summary_row.addWidget(self.bulk_toolbar)
        context_layout.addLayout(summary_row)
        self.input_root_difference_label = ElidedLabel()
        self.input_root_difference_label.setObjectName("organizerRootDifference")
        self.input_root_difference_label.hide()
        root_context_row.addWidget(self.input_root_difference_label)

    def _build_bulk_menu(self) -> None:
        self.bulk_toolbar = QWidget(self.preview_context)
        bulk_layout = QHBoxLayout(self.bulk_toolbar)
        bulk_layout.setContentsMargins(0, 0, 0, 0)
        bulk_layout.setSpacing(2)
        self.bulk_menu_button = OrganizerBulkMenuButton(self.bulk_toolbar)
        self.bulk_menu_button.setFixedSize(102, 32)
        self.bulk_menu_button.setText("批量勾选")
        self.bulk_menu_button.setIcon(execution_check_icon("select"))
        self.bulk_menu_button.setIconSize(QSize(18, 18))
        self.bulk_menu_button.setToolTip("批量设置执行勾选")
        self.bulk_menu_button.setAccessibleName("批量设置执行勾选")
        self.bulk_menu_button.setAccessibleDescription("打开菜单，仅设置可执行项目的执行勾选。")
        self.bulk_menu_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        set_button_role(self.bulk_menu_button, ButtonRole.QUIET)
        self.bulk_menu_button.setStyleSheet(f"""
            QPushButton {{ min-height: 0; padding: 0 9px 0 0; }}
            QPushButton:focus {{ border: 1px solid {LIGHT_COLORS.focus}; }}
            QPushButton::menu-indicator {{ width: 5px; height: 5px; }}
        """)
        self.bulk_menu = QMenu(self.bulk_menu_button)
        self.bulk_actions: dict[str, QAction] = {}
        for action, label in (
            ("select", "全选所有可执行项"),
            ("invert", "反选所有可执行项"),
            ("clear", "清除所有执行勾选"),
        ):
            menu_action = self.bulk_menu.addAction(label)
            menu_action.triggered.connect(
                lambda _checked=False, action=action: self.preview_model.bulk_check(action)
            )
            self.bulk_actions[action] = menu_action
        self.bulk_menu_button.setMenu(self.bulk_menu)
        bulk_layout.addWidget(self.bulk_menu_button)

    def _build_empty_state(self) -> None:
        self.empty_state = QFrame(self)
        self.empty_state.setObjectName("organizerEmptyState")
        self.empty_state.setStyleSheet(f"""
            QFrame#organizerEmptyState {{
                background: {LIGHT_COLORS.surface};
                border: 1px dashed {LIGHT_COLORS.border_strong};
                border-radius: 14px;
            }}
        """)
        empty_layout = QVBoxLayout(self.empty_state)
        empty_layout.setContentsMargins(20, 18, 20, 28)
        empty_layout.setSpacing(8)
        empty_layout.addStretch(8)
        self.illustration = Illustration("folder")
        empty_layout.addWidget(self.illustration, 0, Qt.AlignmentFlag.AlignHCenter)
        self.empty_title_label = QLabel()
        self.empty_title_label.setObjectName("emptyTitle")
        self.empty_description_label = QLabel()
        self.empty_description_label.setObjectName("emptyCaption")
        self.empty_description_label.setWordWrap(True)
        for label in (self.empty_title_label, self.empty_description_label):
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty_layout.addWidget(label)
        self.empty_actions = QWidget()
        start = QHBoxLayout(self.empty_actions)
        start.setContentsMargins(0, 14, 0, 0)
        start.setSpacing(10)
        self.open_folder_button = QPushButton("选择目录…")
        self.open_folder_button.setToolTip("选择根目录并生成预览  Ctrl+O")
        set_button_role(self.open_folder_button, ButtonRole.PRIMARY)
        self.open_folder_button.setMinimumWidth(116)
        self.enter_path_button = QPushButton("输入路径")
        self.enter_path_button.setToolTip("输入或粘贴目录路径  Ctrl+L")
        set_button_role(self.enter_path_button, ButtonRole.SECONDARY)
        self.enter_path_button.setMinimumWidth(104)
        start.addWidget(self.open_folder_button)
        start.addWidget(self.enter_path_button)
        empty_layout.addWidget(self.empty_actions, 0, Qt.AlignmentFlag.AlignHCenter)
        empty_layout.addStretch(10)

    def _build_preview_table(self) -> None:
        self.table = QTableView()
        self._row_scroll_timer = QTimer(self)
        self._row_scroll_timer.setSingleShot(True)
        self._row_scroll_timer.timeout.connect(self._reveal_selection)
        self._column_layout_timer = QTimer(self)
        self._column_layout_timer.setSingleShot(True)
        self._column_layout_timer.timeout.connect(self._resize_table_columns)
        self.table.viewport().installEventFilter(self)
        self.table.setModel(self.preview_model)
        self.remove_action = QAction("从预览移除", self.table)
        self.remove_action.setShortcut(QKeySequence(Qt.Key.Key_Delete))
        self.remove_action.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        self.remove_action.triggered.connect(self.remove_selected)
        self.table.addAction(self.remove_action)
        self.preview_menu = QMenu(self.table)
        self.lookup_action = self.preview_menu.addAction(navigation_icon("lookup"), "查询作品")
        self.preview_menu.addSeparator()
        self.preview_menu.addAction(self.remove_action)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_preview_menu)
        self.preview_model.modelReset.connect(self._schedule_column_layout)
        self.preview_model.rowsInserted.connect(self._schedule_column_layout)
        self.preview_model.rowsRemoved.connect(self._schedule_column_layout)
        self.preview_model.dataChanged.connect(self._preview_data_changed)
        # Keep a useful width hint while the empty state hides the table.
        self.table.setMinimumWidth(600)
        self.table.setSortingEnabled(False)
        self.table.setAcceptDrops(False)
        self.table.viewport().setAcceptDrops(False)
        self.table.setDragDropMode(QAbstractItemView.DragDropMode.NoDragDrop)
        self.table.setObjectName("organizerTable")
        self.table.setAccessibleName("重命名预览")
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.table.verticalHeader().setDefaultSectionSize(46)
        header = self.table.horizontalHeader()
        header.setMinimumSectionSize(36)
        header.setFixedHeight(36)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionsClickable(False)
        header.setSortIndicatorShown(False)
        for column in range(self.preview_model.columnCount()):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
        self.table.setItemDelegateForColumn(0, OrganizerCheckDelegate(self.table))
        self.table.setItemDelegateForColumn(1, OrganizerStatusDelegate(self.table))
        self.table.setItemDelegateForColumn(2, OrganizerWorkDelegate(self.table))
        for column in (3, 4):
            self.table.setItemDelegateForColumn(column, OrganizerTextDelegate(self.table))
        self.table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.table.setMinimumHeight(150)
        self.table.hide()
        self.table.setStyleSheet(
            f"""
            QTableView#organizerTable {{
              background: {LIGHT_COLORS.surface};
              alternate-background-color: {LIGHT_COLORS.alternate_row};
              border: 1px solid {LIGHT_COLORS.border};
              border-radius: 7px;
              selection-background-color: {LIGHT_COLORS.selection};
              selection-color: {LIGHT_COLORS.text_primary};
            }}
            QTableView#organizerTable::item {{ padding: 2px 5px; border: 0; }}
            QTableView#organizerTable::item:selected {{
              background: {LIGHT_COLORS.selection};
              color: {LIGHT_COLORS.text_primary};
            }}
            QHeaderView::section {{
              background: {LIGHT_COLORS.surface_secondary};
              color: {LIGHT_COLORS.text_secondary};
              border: 0;
              border-bottom: 1px solid {LIGHT_COLORS.border};
              padding: 5px 9px;
              font-weight: 600;
            }}
            """
        )

    def _build_details(self) -> None:
        self.detail_panel = QFrame(self)
        self.detail_panel.setObjectName("organizerDetailPane")
        self.detail_panel.setStyleSheet(
            f"""
            QFrame#organizerDetailPane {{
              background: {LIGHT_COLORS.surface};
              border: 1px solid {LIGHT_COLORS.border};
              border-radius: 8px;
            }}
            """
        )
        detail_layout = QVBoxLayout(self.detail_panel)
        detail_layout.setContentsMargins(12, 6, 12, 8)
        detail_layout.setSpacing(1)
        self._build_detail_header(detail_layout)
        self.detail_content = QWidget(self.detail_panel)
        detail_content_layout = QVBoxLayout(self.detail_content)
        detail_content_layout.setContentsMargins(2, 0, 2, 0)
        detail_content_layout.setSpacing(1)
        self.detail_title_label = ElidedLabel()
        self.detail_title_label.setObjectName("sectionLabel")
        self.detail_metadata_label = ElidedLabel()
        self.detail_metadata_label.setObjectName("pageDescription")
        detail_content_layout.addWidget(self.detail_title_label)
        detail_content_layout.addWidget(self.detail_metadata_label)

        self.detail_source_path = self._add_detail_path(detail_content_layout, "来源路径")
        self.detail_target_path = self._add_detail_path(detail_content_layout, "目标路径")

        self.detail_diagnostics = QPlainTextEdit()
        self.detail_diagnostics.setObjectName("organizerDetailDiagnostics")
        self.detail_diagnostics.setReadOnly(True)
        self.detail_diagnostics.document().setDocumentMargin(0)
        self.detail_diagnostics.setFixedHeight(
            self.detail_diagnostics.fontMetrics().height() * 2 + 6
        )
        self.detail_diagnostics.setStyleSheet(
            f"""
            QPlainTextEdit#organizerDetailDiagnostics {{
              background: transparent;
              border: 0;
              color: {LIGHT_COLORS.text_secondary};
              min-height: 20px;
              padding: 1px 0;
            }}
            """
        )
        self.detail_diagnostics.hide()
        self.detail_diagnostics.setAccessibleName("当前行警告与错误")
        self.detail_diagnostics.setTabChangesFocus(True)
        detail_layout.addWidget(self.detail_content)
        detail_layout.addWidget(self.detail_diagnostics)
        self.detail_panel.hide()

    def _build_detail_header(self, detail_layout: QVBoxLayout) -> None:
        detail_header = QHBoxLayout()
        detail_header.setContentsMargins(0, 0, 0, 0)
        detail_header.setSpacing(7)
        self.detail_toggle = QToolButton(self.detail_panel)
        self.detail_toggle.setObjectName("organizerDetailToggle")
        self.detail_toggle.setCheckable(True)
        self.detail_toggle.setChecked(True)
        self.detail_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.detail_toggle.setText("作品详情")
        self.detail_toggle.setAccessibleName("展开或折叠当前行详情")
        self.detail_toggle.setAutoRaise(True)
        self.detail_toggle.setStyleSheet(
            f"""
            QToolButton#organizerDetailToggle {{
              background: transparent;
              border: 0;
              border-radius: 5px;
              color: {LIGHT_COLORS.text_secondary};
              padding: 3px 5px;
              font-weight: 600;
            }}
            QToolButton#organizerDetailToggle:hover {{
              background: {LIGHT_COLORS.surface_secondary};
              color: {LIGHT_COLORS.text_primary};
            }}
            QToolButton#organizerDetailToggle:focus {{
              border: 1px solid {LIGHT_COLORS.focus};
            }}
            """
        )
        self.detail_summary_label = ElidedLabel()
        self.detail_summary_label.setObjectName("pageDescription")
        self.detail_summary_label.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        detail_header.addWidget(self.detail_toggle)
        detail_header.addWidget(self.detail_summary_label, 1)
        self.detail_lookup_button = QToolButton()
        self.detail_lookup_button.setDefaultAction(self.lookup_action)
        self.detail_lookup_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.detail_lookup_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.detail_lookup_button.setObjectName("organizerDetailLookup")
        self.detail_lookup_button.setAutoRaise(True)
        detail_header.addWidget(self.detail_lookup_button)
        detail_layout.addLayout(detail_header)

    @staticmethod
    def _add_detail_path(layout: QVBoxLayout, caption: str) -> OrganizerPathDisplay:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        label = QLabel(caption)
        label.setObjectName("pageDescription")
        display = OrganizerPathDisplay()
        label.setBuddy(display.path_input)
        row.addWidget(label)
        row.addWidget(display, 1)
        layout.addLayout(row)
        return display

    def _build_footer(self) -> None:
        self.footer = QWidget()
        self.footer.setObjectName("organizerFooter")
        footer_layout = QVBoxLayout(self.footer)
        footer_layout.setContentsMargins(0, 0, 0, 0)
        footer_layout.setSpacing(4)

        self.preview_actions = QWidget(self.footer)
        preview_action_layout = QVBoxLayout(self.preview_actions)
        preview_action_layout.setContentsMargins(0, 0, 0, 0)
        preview_action_layout.setSpacing(4)
        action_row = QHBoxLayout()
        action_row.setContentsMargins(0, 0, 0, 0)
        action_row.setSpacing(6)
        self.remove_button = QPushButton("移除选中")
        self.remove_button.setAccessibleName("从预览移除选中的行")
        self.remove_button.setToolTip("仅从列表中移除选中行  Delete")
        self.remove_button.setEnabled(False)
        set_button_role(self.remove_button, ButtonRole.QUIET)
        self.clear_button = QPushButton("清空预览")
        self.clear_button.setAccessibleName("清空当前内存预览")
        self.clear_button.setToolTip("移除列表中的所有项目，保留扫描路径")
        self.clear_button.setEnabled(False)
        set_button_role(self.clear_button, ButtonRole.QUIET)
        self.execute_button = QPushButton("执行重命名（0 项）")
        self.execute_button.setAccessibleName("执行已勾选的可执行重命名")
        self.execute_button.setDefault(False)
        self.execute_button.setAutoDefault(False)
        set_button_role(self.execute_button, ButtonRole.PRIMARY)
        self.execute_button.setEnabled(False)
        self.action_hint_label = ElidedLabel()
        self.action_hint_label.setObjectName("pageDescription")
        action_row.addWidget(self.remove_button)
        action_row.addWidget(self.clear_button)
        action_row.addWidget(self.action_hint_label, 1)
        action_row.addWidget(self.execute_button)
        preview_action_layout.addLayout(action_row)
        footer_layout.addWidget(self.preview_actions)

        self.status_label = QLabel()
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setObjectName("statusLabel")
        self.status_label.setWordWrap(True)
        self.status_label.hide()
        self.progress_label = QLabel()
        self.progress_label.setTextFormat(Qt.TextFormat.PlainText)
        self.progress_label.setObjectName("organizerProgress")
        self.progress_label.setWordWrap(True)
        self.progress_label.hide()
        footer_layout.addWidget(self.progress_label)
        feedback = QHBoxLayout()
        feedback.addWidget(self.status_label, 1)
        self._feedback_transaction_id: str | None = None
        self.result_details_button = QPushButton("查看记录")
        set_button_role(self.result_details_button, ButtonRole.QUIET)
        self.result_details_button.setAccessibleName("在重命名历史中查看本次操作")
        self.result_details_button.clicked.connect(self._view_result_transaction)
        self.result_details_button.hide()
        feedback.addWidget(self.result_details_button)
        footer_layout.addLayout(feedback)

        self._build_undo_region()
        footer_layout.addWidget(self.undo_region)

    def _build_undo_region(self) -> None:
        self.undo_region = QWidget(self.footer)
        undo_layout = QVBoxLayout(self.undo_region)
        undo_layout.setContentsMargins(0, 0, 0, 0)
        undo_layout.setSpacing(4)
        recent_row = QHBoxLayout()
        recent_row.setContentsMargins(0, 0, 0, 0)
        recent_row.setSpacing(6)
        separator = QFrame()
        separator.setFixedHeight(1)
        separator.setStyleSheet(f"background: {LIGHT_COLORS.border}; border: 0;")
        undo_layout.addWidget(separator)
        self.recent_transaction_label = ElidedLabel("最近可撤销：无")
        self.recent_transaction_label.setObjectName("pageDescription")
        self.recent_transaction_label.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        self.undo_button = QPushButton("撤销最近一次")
        self.undo_button.setAccessibleName("撤销最近一次重命名")
        self.undo_button.setIcon(lightweight_action_icon("undo"))
        self.undo_button.setEnabled(False)
        self.undo_button.setShortcut("Ctrl+Z")
        self.undo_button.setToolTip("撤销最近一次重命名  Ctrl+Z")
        set_button_role(self.undo_button, ButtonRole.QUIET)
        self.view_transaction_button = QPushButton("查看记录")
        self.view_transaction_button.setAccessibleName("在重命名历史中查看未解决事务")
        self.view_transaction_button.setToolTip("在重命名历史中查看该事务的记录和恢复信息")
        set_button_role(self.view_transaction_button, ButtonRole.QUIET)
        self.view_transaction_button.hide()
        recent_row.addWidget(self.recent_transaction_label, 1)
        recent_row.addWidget(self.view_transaction_button)
        recent_row.addWidget(self.undo_button)
        undo_layout.addLayout(recent_row)

    @Slot()
    def focus_root_input(self) -> None:
        if self.is_busy():
            return
        self._editing_path = True
        self._update_empty_state()
        self.root_input.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.root_input.selectAll()

    def _leave_path_input(self) -> None:
        if self.state.preview is not None:
            self.set_root_path(self.state.preview.root_path)
            return
        self.root_input.clear()
        self._editing_path = False
        self._update_empty_state()
        self.open_folder_button.setFocus()

    @Slot()
    def open_folder(self) -> None:
        if self.choose_root():
            self.start_scan()

    def choose_root(self) -> bool:
        if self.is_busy():
            return False
        selected = QFileDialog.getExistingDirectory(self, "选择作品根目录", self.root_input.text())
        if selected:
            self.set_root_path(selected)
        return bool(selected)

    def set_root_path(self, path: Path | str) -> None:
        """Set the root field for tests and callers that provide a known path."""
        self.root_input.setText(str(path))

    @Slot()
    def _start_scan_from_button(self) -> None:
        """Start an ordinary root scan from the button without its bool payload."""
        self.start_scan()

    @Slot()
    def start_scan(self, selected_paths: Sequence[Path | str] | None = None) -> None:
        """Start one background organizer run."""
        mode = self._next_scan_mode
        self._next_scan_mode = ScanMode.REPLACE
        self._start_scan(self.state.input_root.strip(), mode, selected_paths)

    def _start_scan(self, root: str, mode: ScanMode,
                    selected_paths: Sequence[Path | str] | None = None) -> None:
        if self._thread is not None:
            return
        if not root:
            self._set_feedback("请选择要扫描的目录。", "error")
            return

        self.state.settings_generation = self._organizer_service.settings_generation
        self.state.begin_scan(mode)
        self._clear_feedback()
        self._set_operation_progress("" if mode is ScanMode.RECONCILE else "正在扫描目录…")
        self._set_loading(True)

        thread: QThread | None = None
        worker: OrganizerWorker | None = None
        try:
            thread = QThread()
            thread.setObjectName("organizer-scan")
            worker = OrganizerWorker(
                self._organizer_service, root, selected_paths,
                request_id=self.state.request_id, preview_revision=self.state.preview_revision,
                reconcile=mode is ScanMode.RECONCILE,
                append_to=self.state.preview if mode is ScanMode.APPEND else None,
            )
            worker.moveToThread(thread)
            thread.started.connect(worker.run)
            worker.progress.connect(self._show_progress)
            worker.result_ready.connect(self._show_preview)
            worker.request_failed.connect(self._show_scan_error)
            worker.finished.connect(thread.quit)
            worker.finished.connect(worker.deleteLater)
            thread.finished.connect(thread.deleteLater)
            thread.finished.connect(self._scan_finished)
            self._thread = thread
            self._worker = worker
            logger.debug(
                "organizer scan thread created name=%s id=%s root=%s",
                thread.objectName(),
                id(thread),
                root,
            )
            thread.start()
            logger.debug(
                "organizer scan thread started name=%s id=%s",
                thread.objectName(),
                id(thread),
            )
        except Exception:
            logger.exception("Failed to start organizer scan")
            if thread is not None:
                thread.quit()
                if thread.isRunning():
                    thread.wait()
                thread.deleteLater()
            self._thread = None
            self._worker = None
            self._show_error("无法启动扫描，请稍后重试。")
            self._set_operation_progress("")
            self._set_loading(False)
            self._refresh_recent_transaction()

    @Slot(object)
    def _handle_drop_paths(self, value: object) -> None:
        """Interpret a full-mode drop before starting the existing scan worker."""
        if self._thread is not None:
            return
        if (stale_reason := self.state.stale_reason) is not None:
            reason = {
                PreviewStaleReason.SETTINGS_CHANGED: "命名设置已更改",
                PreviewStaleReason.CANCELLED: "上次扫描已取消",
            }.get(stale_reason, "文件夹已发生变化")
            self._show_error(f"{reason}。重新扫描或清空预览后可继续添加。")
            return
        paths = tuple(cast(Sequence[Path | str], value))
        try:
            selection = self._drop_input_service.validate_full_drop(paths)
        except DropInputError as exc:
            self._show_error(exc.user_message)
            return
        has_existing_preview = self._has_preview_content() or bool(self.state.review_scope)
        if self.state.preview is not None and has_existing_preview and normalized_path_identity(
            self.state.preview.root_path
        ) != normalized_path_identity(selection.root_path):
            self._show_error(
                "同一批只能添加同一目录下的文件夹。清空预览后可以换目录。\n"
                f"当前目录　{self.state.preview.root_path}"
            )
            return
        self.set_root_path(selection.root_path)
        # Keep start_scan compatible with existing callers while making this
        # drop explicitly append/merge instead of replacing the preview.
        self._next_scan_mode = ScanMode.APPEND if has_existing_preview else ScanMode.REPLACE
        try:
            self.start_scan(selection.selected_paths)
        finally:
            self._next_scan_mode = ScanMode.REPLACE

    @Slot()
    def cancel_scan(self) -> None:
        """Request cooperative cancellation and leave the current request bounded."""
        if self._worker is None:
            return
        self.state.cancel_requested = True
        self._worker.cancel()
        self.cancel_button.setEnabled(False)
        self.cancel_button.setText("正在取消…")
        self._set_operation_progress("正在等待当前查询结束…")

    @Slot(int, int, str)
    def _show_progress(self, completed: int, total: int, work_code: str) -> None:
        prefix = "正在刷新预览" if self.state.scan_mode is ScanMode.RECONCILE else "正在查询"
        self._set_operation_progress(f"{prefix} {completed + 1} / {total}：{work_code}")

    @Slot(object)
    def _show_preview(self, value: object) -> None:
        result = cast(OrganizerWorkerResult, value)
        preview = result.preview
        if not self.state.owns_result(result.request_id, result.preview_revision):
            return
        self.state.settings_generation = self._organizer_service.settings_generation
        if preview.settings_generation != self.state.settings_generation:
            self.invalidate_preview()
            return
        if self.state.cancel_requested:
            preview = replace(preview, cancelled=True)
        if preview.cancelled:
            if self.state.scan_mode is ScanMode.RECONCILE:
                self._show_error("预览刷新已取消。")
                return
            if self.state.preview is not None:
                action = "添加" if self.state.scan_mode is ScanMode.APPEND else "扫描"
                self._set_feedback(f"{action}已取消，当前预览保持不变。", "info")
                self._set_operation_progress("")
                return
            # With no previous collection, retain the existing useful behavior
            # of showing completed rows from a cancelled replace scan.
            self._commit_preview(preview)
            return

        if self.state.scan_mode is ScanMode.APPEND and self.state.preview is not None:
            if (
                self.state.stale
                or self.state.preview.settings_generation != preview.settings_generation
            ):
                self.invalidate_preview()
                return
            # The worker reconciles its captured batch before delivery. Direct
            # embedding callers use the same service seam before publication.
            try:
                combined = (preview if result.append_reconciled else
                            self._organizer_service.reevaluate_preview(
                                merge_previews(self.state.preview, preview), recheck_ready=True))
            except Exception:
                logger.exception("Could not re-evaluate appended Organizer plans")
                self._show_error("无法检查新增项目。")
                return
            self.preview_model.append_preview(combined)
            self._table_selection_changed()
            self._refresh_detail(self.table.currentIndex().row())
            preview = self.state.preview
            assert preview is not None
            self._update_summary(preview)
            self._update_preview_controls()
            self._clear_feedback()
        else:
            self._commit_preview(preview, reconcile=self.state.scan_mode is ScanMode.RECONCILE)

        if self.state.scan_mode is ScanMode.RECONCILE:
            unmatched = (
                self.state.completed_targets.intersection(self.state.review_scope)
                .difference(self.state.row_keys)
            )
            if unmatched:
                logger.warning("Completed rename targets absent from refreshed preview: %s",
                               sorted(unmatched))
            if result_info := self._reconciliation_result():
                self._show_operation_feedback(result_info, missing=len(unmatched))

        self._set_operation_progress("")

    def set_preview(self, preview: OrganizerPreview) -> None:
        """Render a preview directly for smoke tests and embedding callers."""
        self._clear_feedback()
        self._commit_preview(preview)
        self._update_execute_button()

    @property
    def preview(self) -> OrganizerPreview | None:
        """Return the single authoritative collection behind the table."""
        return self.state.preview

    def selected_ready_plans(self) -> tuple[RenamePlan, ...]:
        self.state.settings_generation = self._organizer_service.settings_generation
        return self.state.checked_ready_plans()

    def selected_ready_count(self) -> int:
        self.state.settings_generation = self._organizer_service.settings_generation
        return self.state.checked_ready_count

    @property
    def preview_stale(self) -> bool:
        return self.state.stale

    @property
    def preview_stale_reason(self) -> PreviewStaleReason | None:
        return self.state.stale_reason

    def invalidate_preview(self) -> None:
        """Invalidate existing rows and in-flight ownership after runtime settings change."""
        self._invalidate_preview(PreviewStaleReason.SETTINGS_CHANGED)

    def apply_settings(self, settings: object) -> None:
        """Apply validated settings to the organizer's next preview."""
        self._organizer_service.apply_settings(settings)

    @Slot(str)
    def _input_root_changed(self, value: str) -> None:
        self.state.input_root = value
        if value:
            self._editing_path = True
        self._update_root_difference()
        self._update_empty_state()

    @Slot()
    def _current_row_changed(self) -> None:
        row = self.table.currentIndex().row()
        self.search.set_current_row(row)
        self.state.project_current(row)
        self._refresh_detail(row)
        if row >= 0:
            self._row_scroll_timer.start(0)

    @Slot()
    def _table_selection_changed(self) -> None:
        # SelectRows gives us whole ranges. selectedRows() asks Python for
        # every cell's flags, even when all 5,000 rows form one rectangle.
        selection = self.table.selectionModel()
        ranges = selection.selection().toList()
        columns = self.preview_model.columnCount()
        if all(span.width() == columns for span in ranges):
            rows = (row for span in ranges for row in range(span.top(), span.bottom() + 1))
        else:
            # Programmatic cell selections may cover only part of a row.
            rows = (index.row() for index in selection.selectedRows())
        self.state.project_highlight(rows, self.table.currentIndex().row())
        self._update_preview_controls()

    def _clear_highlight(self) -> None:
        self.table.clearSelection()
        self.table.setCurrentIndex(QModelIndex())
        self.state.clear_highlight()
        self._update_action_labels()
        self._refresh_detail(None)

    def refresh_mutation_state(self) -> None:
        """Refresh only journal-backed controls after another UI entry point mutates."""
        self._refresh_recent_transaction()

    @Slot()
    def mark_filesystem_changed(self) -> None:
        """An owned history action may affect a different root or only update the journal."""
        if self.state.busy in {BusyOperation.UNDO, BusyOperation.REAPPLY}:
            self.refresh_mutation_state()
            return
        self._invalidate_preview(PreviewStaleReason.FILESYSTEM_CHANGED)
        self._refresh_recent_transaction()

    def _update_execute_button(self) -> None:
        self._update_checks()
        self._refresh_status_banner()

    def _update_checks(self) -> None:
        self.state.settings_generation = self._organizer_service.settings_generation
        self.execute_button.setText(f"执行重命名（{self.state.checked_ready_count} 项）")
        self.execute_button.setEnabled(self.state.can_execute)
        self._update_action_hint()
        self._update_bulk_controls()

    def _reconciliation_result(self) -> RenameExecutionResult | UndoResult | None:
        if self.state.reconciliation_origin is BusyOperation.UNDO:
            return self.state.reconciliation_undo_result
        return self.state.last_execution_result

    def _show_operation_feedback(
        self, result: RenameExecutionResult | UndoResult, *, missing: int = 0,
    ) -> None:
        feedback = operation_feedback(result)
        message, state = feedback.message, feedback.state
        if missing:
            message += f" · 刷新后未找到 {missing} 个目标"
            if state == "success":
                state = "warning"
        saved = (
            result.transaction is not None and not result.transaction.unresolved
            and result.transaction.status is result.status
        )
        self._set_feedback(
            message, state,
            transaction_id=result.transaction_id if saved and state != "success" else None,
        )

    @Slot(object)
    def _show_execution_result(self, value: object) -> None:
        result = cast(RenameExecutionResult, value)
        self.state.last_execution_result = result
        self._invalidate_preview(PreviewStaleReason.FILESYSTEM_CHANGED)
        self._refresh_recent_transaction()
        if (not self._journal_unavailable and self.state.unresolved_transaction_id is None
                and self.state.prepare_reconciliation(result)):
            if self._thread is None:
                self.retry_refresh()
        else:
            self._show_operation_feedback(result)
        self.action_result.emit(result)

    @Slot(object)
    def _show_reapply_result(self, result: RenameExecutionResult) -> None:
        if not self.state.affects_preview(result):
            self._refresh_recent_transaction()
            self.action_result.emit(result)
            return
        self._show_execution_result(result)

    @Slot()
    def retry_refresh(self) -> None:
        """Refresh preserved members under the committed root through ownership gates."""
        root = self.state.reconciliation_root
        if self._thread is not None or root is None:
            return
        self._refresh_recent_transaction()
        if self._journal_unavailable or self.state.unresolved_transaction_id is not None:
            return
        self.state.reconciliation_pending = True
        self._start_scan(str(root), ScanMode.RECONCILE, tuple(self.state.review_scope.values()))

    @Slot(object)
    def _show_undo_result(self, value: object) -> None:
        result = cast(UndoResult, value)
        self.state.last_undo_result = result
        self._show_operation_feedback(result)
        self._refresh_recent_transaction()

        previously_undone = self._undo_successes_before_attempt
        self._undo_successes_before_attempt = frozenset()
        self._reconcile_undo_result(result, previously_undone)
        self.action_result.emit(result)

    def _reconcile_undo_result(self, result: UndoResult, previously_undone: frozenset[int]) -> None:
        if not self.state.affects_preview(result):
            return
        if (not self._journal_unavailable and self.state.unresolved_transaction_id is None
                and self.state.prepare_undo_reconciliation(
                    result, previously_undone=previously_undone)):
            if self.state.preview is not None:
                self._update_summary(self.state.preview)
            # The old preview cannot authorize mutation while either worker finishes.
            if self.state.reconciliation_pending:
                self._invalidate_preview(PreviewStaleReason.FILESYSTEM_CHANGED)
                if self._thread is None:
                    self.retry_refresh()
            return

        finalized = result.status in {TransactionStatus.UNDONE, TransactionStatus.UNDO_PARTIAL}
        changed = finalized and any(
            op.undo_status is UndoStatus.SUCCESS and op.sequence not in previously_undone
            for op in result.operations
        )
        if (changed or result.status is TransactionStatus.RECOVERY_REQUIRED
                or (result.transaction is not None and result.transaction.unresolved)):
            self.state.reconciliation_root = None
            self.state.reconciliation_pending = False
            self._invalidate_preview(PreviewStaleReason.FILESYSTEM_CHANGED)

    @Slot()
    def execute_rename(self) -> None:
        self._refresh_recent_transaction()
        plans = self.selected_ready_plans()
        preview = self.state.preview
        service = self._execution_service
        if service is None or preview is None or not self.state.can_execute or not plans:
            return
        if not confirm_rename(self, preview.root_path, plans, preview_count=len(preview.plans)):
            return
        # A modal dialog runs a nested event loop. A quick rename can invalidate
        # the preview while the user is checking the names.
        if self.state.preview is not preview or not self.state.can_execute:
            return
        self._start_action(
            lambda callback: service.execute(
                preview.root_path,
                plans,
                confirmed=True,
                progress_callback=callback,
            ),
            BusyOperation.EXECUTE,
        )

    @Slot()
    def undo_recent(self) -> None:
        if self._undo_service is None or self.is_busy():
            return
        try:
            transaction = self._undo_service.latest_transaction()
        except Exception as exc:
            self._show_error(f"无法读取上次重命名记录：{exc}")
            return
        if transaction is None:
            self._refresh_recent_transaction()
            return
        if confirm_undo(self, transaction):
            self.undo_batch(transaction)

    def undo_batch(self, transaction: RenameTransaction) -> bool:
        """Run the confirmed snapshot, including retries from the history page."""
        service = self._undo_service
        if service is None or self.is_busy() or not transaction.undoable_count:
            return False
        # Undo snapshots/counts include successes from earlier partial attempts.
        # Only new SUCCESS facts from this attempt changed the filesystem now.
        self._undo_successes_before_attempt = frozenset(
            op.sequence for op in transaction.operations if op.undo_status is UndoStatus.SUCCESS)
        self._start_action(
            lambda callback: service.undo(
                transaction.transaction_id,
                expected=transaction,
                confirmed=True,
                progress_callback=callback,
            ),
            BusyOperation.UNDO,
        )
        return True

    def reapply_batch(self, transaction: RenameTransaction) -> bool:
        """Share the organizer worker and review reconciliation with history."""
        service = self._execution_service
        if service is None or self.is_busy() or not transaction.reapply_operations:
            return False
        self._start_action(
            lambda callback: service.reapply(
                transaction, confirmed=True, progress_callback=callback,
            ),
            BusyOperation.REAPPLY,
        )
        return True

    def _start_action(self, action, operation: BusyOperation) -> None:
        if self._thread is not None:
            return
        result_handler = {
            BusyOperation.EXECUTE: self._show_execution_result,
            BusyOperation.UNDO: self._show_undo_result,
            BusyOperation.REAPPLY: self._show_reapply_result,
        }[operation]
        thread = QThread()
        worker = RenameActionWorker(action)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._show_action_progress)
        worker.result_ready.connect(result_handler)
        worker.failed.connect(self._show_action_error)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._action_finished)
        self._thread = thread
        self._action_worker = worker
        self.state.busy = operation
        self._clear_feedback()
        self._set_operation_progress(
            "正在撤销重命名…"
            if self.state.busy is BusyOperation.UNDO else "正在准备重命名…"
        )
        self._set_action_loading(True)
        thread.start()

    @Slot(int, int, str, str)
    def _show_action_progress(self, completed: int, total: int, source: str, target: str) -> None:
        self._set_operation_progress(
            f"正在尝试 {completed} / {total}：{source} → {target}"
        )

    @Slot(str)
    def _show_error(self, message: str) -> None:
        if self.state.scan_mode is ScanMode.RECONCILE:
            self.state.reconciliation_pending = False
            self._invalidate_preview(PreviewStaleReason.REFRESH_FAILED)
            result = self._reconciliation_result()
            self._set_feedback(
                message, "error", transaction_id=result.transaction_id if result else None,
            )
            return
        if self._worker is not None and self.state.preview is not None:
            message = f"{message} 当前预览保持不变。"
        self._set_feedback(message, "error")

    @Slot(int, int, str)
    def _show_scan_error(self, request_id: int, revision: int, message: str) -> None:
        if self.state.owns_result(request_id, revision):
            self._show_error(message)

    @Slot(str)
    def _show_action_error(self, message: str) -> None:
        """Treat an escaped action exception as a stale preview as well."""
        self._undo_successes_before_attempt = frozenset()
        self._invalidate_preview(PreviewStaleReason.FILESYSTEM_CHANGED)
        self._show_error(message)
        self._refresh_recent_transaction()
        self.action_result.emit(message)

    @Slot()
    def _scan_finished(self) -> None:
        logger.debug("organizer scan thread finished; clearing UI busy state")
        self._thread = None
        self._worker = None
        if (self.state.scan_mode is ScanMode.RECONCILE
                and self.state.reconciliation_root is not None):
            # Covers errors, cancellation and rejected settings/revision results.
            self.state.reconciliation_pending = False
            if self.state.stale_reason is not PreviewStaleReason.SETTINGS_CHANGED:
                self.preview_model.mark_stale(PreviewStaleReason.REFRESH_FAILED)
        self.state.finish_operation()
        self._set_loading(False)
        self.cancel_button.setText("取消扫描")
        self._set_operation_progress("")
        self._refresh_recent_transaction()

    @Slot()
    def _action_finished(self) -> None:
        self._thread = None
        self._action_worker = None
        self.state.finish_operation()
        self._set_action_loading(False)
        self._set_operation_progress("")
        self._refresh_recent_transaction()
        if self.state.reconciliation_pending:
            self.retry_refresh()

    def _set_action_loading(self, loading: bool) -> None:
        self.busy_changed.emit(loading)
        self.preview_model.refresh_editability()
        self.input_panel.setAcceptDrops(not loading)
        self.root_input.setEnabled(not loading)
        self.browse_button.setEnabled(not loading)
        self.scan_button.setEnabled(not loading)
        self.scan_button.setVisible(not loading)
        self.cancel_button.setEnabled(False)
        self.cancel_button.hide()
        self.execute_button.setEnabled(False)
        self.undo_button.setEnabled(False)
        self.table.setEnabled(not loading)
        self._update_preview_controls()

    def is_busy(self) -> bool:
        """Return whether the organizer worker thread is active."""
        return self.state.busy is not None

    def _set_loading(self, loading: bool) -> None:
        if not loading:
            self.state.finish_operation()
        self.busy_changed.emit(loading)
        self.preview_model.refresh_editability()
        self.input_panel.setAcceptDrops(not loading)
        self.root_input.setEnabled(not loading)
        self.browse_button.setEnabled(not loading)
        self.scan_button.setEnabled(not loading)
        self.scan_button.setVisible(not loading)
        self.cancel_button.setEnabled(loading)
        self.cancel_button.setVisible(loading)
        self.table.setEnabled(not loading)
        self._update_preview_controls()
        self._refresh_status_banner()
        if loading:
            self.execute_button.setEnabled(False)
            self.undo_button.setEnabled(False)

    def _invalidate_preview(self, reason: PreviewStaleReason) -> None:
        self.state.settings_generation = self._organizer_service.settings_generation
        self.preview_model.mark_stale(reason)
        if not self.state.stale:
            return
        # Rows and selection stay readable; the model itself removes check editability.
        self.table.setEnabled(not self.is_busy())
        self._update_preview_controls()
        self._update_execute_button()

    def _refresh_recent_transaction(self) -> None:
        """Refresh mutation gates at operation boundaries, never per checkbox."""
        self._journal_unavailable = False
        self._journal_error_message = ""
        self.state.executor_available = False
        self.state.unresolved_transaction_id = None
        transaction = unresolved = None
        try:
            if self._execution_service is not None:
                self.state.executor_available = self._execution_service.available
                self._journal_unavailable = not self.state.executor_available
            journal = self._undo_service or self._execution_service
            if journal is not None:
                unresolved = journal.unresolved_transaction()
            if unresolved is not None:
                self.state.unresolved_transaction_id = unresolved.transaction_id
            elif self._undo_service is not None and not self._journal_unavailable:
                transaction = self._undo_service.latest_summary()
        except Exception as exc:
            self._journal_unavailable = True
            self._journal_error_message = f"读取重命名记录失败：{exc}。"

        self.state.mutation_blocked = (
            self._journal_unavailable or unresolved is not None or not self.state.executor_available
        )
        self.view_transaction_button.setVisible(unresolved is not None)
        self._undo_pending = False
        if unresolved is not None:
            self.recent_transaction_label.setText(f"待处理目录：{unresolved.root}")
            self.recent_transaction_label.set_extra_tooltip(
                f"{unresolved.transaction_id} · {unresolved.display_status.value}"
            )
        elif transaction is not None:
            pending = transaction.pending_count
            self._undo_pending = pending > 0
            folder = batch_title(transaction.next_name, pending)
            self.recent_transaction_label.setText(
                f"可撤销：{pending} 项 · {local_datetime(transaction.created_at):%Y-%m-%d %H:%M}"
                f" · {transaction.next_name}"
            )
            self.recent_transaction_label.set_extra_tooltip(
                f"{folder}\n{transaction.root} · {transaction.transaction_id}"
            )
        else:
            self.recent_transaction_label.setText("最近可撤销：无")
        self.undo_button.setEnabled(not self.is_busy() and self._undo_pending)
        self.undo_button.setVisible(self._undo_pending)
        self._update_execute_button()
        self._update_empty_state()

    def _clear_preview(self) -> None:
        self._clear_highlight()
        self.preview_model.clear_preview()
        self.table.setEnabled(True)
        self._update_preview_context()
        self._update_summary(None)
        self._update_empty_state()
        self._refresh_detail(None)
        self._refresh_status_banner()
        self._update_preview_controls()

    def _has_preview_content(self) -> bool:
        return self.state.preview is not None and bool(self.state.preview.plans)

    @Slot()
    def remove_selected(self) -> None:
        """Remove selected rows from the in-memory preview only."""
        if self.is_busy() or self.state.preview is None or self.state.stale:
            return
        rows = [
            row for row, key in enumerate(self.state.row_keys)
            if key in self.state.highlighted_keys
        ]
        if not rows:
            return
        self._clear_highlight()
        self.preview_model.remove_rows(rows)
        assert self.state.preview is not None
        try:
            replanned = self._organizer_service.reevaluate_preview(self.state.preview)
        except Exception:
            logger.exception("Could not re-evaluate surviving Organizer plans")
            self._update_summary(self.state.preview)
            self._invalidate_preview(PreviewStaleReason.FILESYSTEM_CHANGED)
            self._show_error("项目已移除。其余项目需要重新扫描。")
            return
        self.preview_model.reevaluate_preview(replanned)
        self._set_feedback(f"已从预览移除 {len(rows)} 项", "success")
        assert self.state.preview is not None
        self._update_summary(self.state.preview)
        self._update_preview_context()
        self._update_empty_state()
        self._refresh_detail(None)
        self._update_execute_button()

    def _select_context_row(self, pos: QPoint) -> bool:
        index = self.table.indexAt(pos)
        if not index.isValid():
            return False
        selection = self.table.selectionModel()
        flags = QItemSelectionModel.SelectionFlag.NoUpdate
        if not selection.isRowSelected(index.row(), QModelIndex()):
            flags = (QItemSelectionModel.SelectionFlag.ClearAndSelect
                     | QItemSelectionModel.SelectionFlag.Rows)
        selection.setCurrentIndex(index, flags)
        self.table.setFocus(Qt.FocusReason.MouseFocusReason)
        return True

    def _locate_row(self, row: int) -> None:
        if 0 <= row < len(self.state.plans) and not self.is_busy():
            # selectRow() applies held modifiers, so Shift+F3/F8 could otherwise
            # select hundreds of unrelated rows for the next Remove action.
            index = self.preview_model.index(row, 0)
            flags = QItemSelectionModel.SelectionFlag
            self.table.selectionModel().setCurrentIndex(index, flags.ClearAndSelect | flags.Rows)
            self.table.scrollTo(index)
            self._row_scroll_timer.start(0)

    def _reveal_selection(self) -> None:
        scroll = self.review_scroll
        if not self.detail_panel.isVisible() or not scroll.verticalScrollBar().maximum():
            return
        # After the detail panel changes height, a row may be visible in the
        # table's own viewport but outside the visible part of the workspace.
        scroll.ensureWidgetVisible(self.detail_panel, 0, 2)
        row = self.table.visualRect(self.table.currentIndex())
        if row.isValid():
            center = self.table.viewport().mapTo(self._review_body, row.center())
            scroll.ensureVisible(center.x(), center.y(), 0, row.height() // 2 + 1)

    @Slot()
    def _locate_issue(self, *, previous: bool = False) -> None:
        if not self._issue_rows or self.is_busy():
            return
        current = self.table.currentIndex().row()
        row = adjacent_row(self._issue_rows, current, -1 if previous else 1)
        self._locate_row(row)

    def _lookup_current_work(self) -> None:
        row = self.table.currentIndex().row()
        if 0 <= row < len(self.state.plans):
            code = self.state.plans[row].work_code
            if code:
                self.lookup_requested.emit(code)

    def _show_preview_menu(self, pos: QPoint) -> None:
        if self._select_context_row(pos):
            self.preview_menu.popup(self.table.viewport().mapToGlobal(pos))

    @Slot()
    def _view_result_transaction(self) -> None:
        if self._feedback_transaction_id is not None:
            self.view_transaction_requested.emit(self._feedback_transaction_id)

    @Slot()
    def _view_unresolved_transaction(self) -> None:
        if self.state.unresolved_transaction_id is not None:
            self.view_transaction_requested.emit(self.state.unresolved_transaction_id)

    @Slot()
    def clear_preview(self) -> None:
        """Clear the in-memory preview without touching the selected root."""
        if self.is_busy():
            return
        self._clear_preview()
        self._clear_feedback()
        self._update_execute_button()

    def _commit_preview(self, preview: OrganizerPreview, *, reconcile: bool = False) -> None:
        self.state.settings_generation = self._organizer_service.settings_generation
        if not self.state.input_root.strip():
            self.set_root_path(preview.root_path)
        self._clear_highlight()
        self.preview_model.replace_preview(preview, reconcile=reconcile)
        self.table.setEnabled(not self.is_busy())
        self._update_preview_context()
        self._update_summary(preview)
        self._update_empty_state()
        self._refresh_detail(None)
        self._refresh_status_banner()
        self._update_preview_controls()
        if self.state.stale:
            self._update_execute_button()

    def _update_preview_controls(self) -> None:
        active = not self.is_busy() and not self.state.stale
        has_rows = self.state.preview is not None and bool(self.state.preview.plans)
        has_selection = bool(self.state.highlighted_keys)
        self.remove_button.setEnabled(active and has_rows and has_selection)
        self.remove_action.setEnabled(self.remove_button.isEnabled())
        # Clearing is also the safe escape hatch for a stale preview.
        self.clear_button.setEnabled(not self.is_busy() and self.state.preview is not None)
        self._update_action_labels()
        self._update_bulk_controls()
        self._update_empty_state()

    def _update_bulk_controls(self) -> None:
        editable = (self.state.checks_editable and not self._journal_unavailable
                    and self._ready_count > 0)
        self.issue_button.setEnabled(not self.is_busy())
        self.bulk_menu_button.setEnabled(editable)
        for action in self.bulk_actions.values():
            action.setEnabled(editable)

    def _update_summary(self, preview: OrganizerPreview | None) -> None:
        plans = preview.plans if preview else ()
        self.search.set_plans(plans)
        ready = blocked = warning = unchanged = completed = 0
        self._issue_rows.clear()
        self._status_kinds.clear()
        for row, plan in enumerate(plans):
            self._status_kinds.add(plan.status)
            if plan.status is RenamePlanStatus.READY:
                ready += 1
                warning += bool(plan.warnings)
                if plan.warnings or self.state.previous_failure(row):
                    self._issue_rows.append(row)
            elif plan.status is RenamePlanStatus.UNCHANGED:
                if self.state.completed(row):
                    completed += 1
                else:
                    unchanged += 1
            else:
                blocked += 1
                self._issue_rows.append(row)
        self._ready_count = ready
        self._schedule_column_layout()
        self.issue_button.setVisible(bool(self._issue_rows))
        if preview is None:
            self.summary_label.clear_counts()
            return
        self.summary_label.set_counts(
            len(plans), ready, blocked, warning, unchanged, preview.skipped_count,
            completed=completed,
        )

    def _refresh_status_style(self) -> None:
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)

    def _update_preview_context(self) -> None:
        root = self.state.committed_preview_root
        self.preview_root_display.set_path(str(root) if root is not None else "")
        self._update_root_difference()

    def _update_root_difference(self) -> None:
        root = self.state.committed_preview_root
        value = self.state.input_root.strip()
        differs = root is not None and (
            not value or normalized_path_identity(value) != normalized_path_identity(root)
        )
        self.preview_path_row.setVisible(differs)
        self.input_root_difference_label.setVisible(differs)
        if differs:
            self.input_root_difference_label.setText("新目录尚未扫描" if value else "未输入新目录")
            self.input_root_difference_label.setAccessibleDescription(f"当前预览目录为 {root}")

    def _update_empty_state(self) -> None:
        has_rows = bool(self.state.plans)
        has_preview = self.state.preview is not None
        busy = self.is_busy()
        show_input = self._editing_path or has_preview or busy
        self.input_panel.setVisible(show_input)
        self.empty_actions.setVisible(not show_input)
        self.search.setVisible(has_rows)
        self.search.setEnabled(not busy)
        skipped = self.state.preview.skipped_count if self.state.preview else 0
        self.summary_label.setVisible(has_rows or skipped > 0)
        self.preview_context.setVisible(has_preview and (not self.summary_label.isHidden()
                                                        or not self.preview_path_row.isHidden()))
        self.preview_actions.setVisible(has_preview)
        self.remove_button.setVisible(has_rows)
        self.execute_button.setVisible(has_rows)
        self.bulk_toolbar.setVisible(has_rows)
        self.undo_region.setVisible(
            self._undo_pending or self.state.unresolved_transaction_id is not None
        )
        show_table = has_rows and self.table.isHidden()
        self.table.setVisible(has_rows)
        self.empty_state.setVisible(not has_rows)
        if show_table and self.table.isVisible():
            # Size the newly visible columns before Qt paints the table. Later
            # viewport changes (e.g. scrollbars) still use the coalesced timer.
            self._column_layout_timer.stop()
            self._resize_table_columns()
        if has_rows:
            return
        self.detail_panel.hide()
        if busy:
            title = "正在生成预览…" if self.state.busy is BusyOperation.SCAN else "正在处理…"
            detail = ""
        elif has_preview:
            title = "预览为空"
            detail = "可以拖入作品文件夹，或重新扫描目录。"
        else:
            title = "拖入作品文件夹"
            detail = "按 RJ、BJ 或 VJ 编号生成重命名预览"
        self.empty_title_label.setText(title)
        self.empty_description_label.setText(detail)
        self.empty_description_label.setVisible(bool(detail))

    def _refresh_detail(self, row: int | None) -> None:
        """Show detail only when a row in this preview is current."""
        plans = self.state.plans
        if (row is None or not 0 <= row < len(plans)
                or self.state.row_keys[row] != self.state.current_key):
            self.detail_panel.hide()
            self.detail_summary_label.clear()
            self.detail_title_label.clear()
            self.detail_metadata_label.clear()
            self.detail_source_path.set_path("")
            self.detail_target_path.set_path("")
            self.detail_diagnostics.clear()
            return
        self.detail_panel.show()
        plan = plans[row]
        code = plan.work_code or "、".join(plan.work_codes) or "未识别到编号"
        self.lookup_action.setEnabled(bool(plan.work_code))
        self.detail_lookup_button.setVisible(bool(plan.work_code))
        work = plan.work
        title = work.title if work else plan.current_name
        metadata = []
        if work:
            if work.maker_name:
                metadata.append(work.maker_name)
            if work.release_date:
                metadata.append(work.release_date.isoformat())
            if work.cvs:
                metadata.append(f"CV　{'、'.join(work.cvs)}")
        status = self.preview_model.status_label(row)
        if plan.warnings and plan.status is RenamePlanStatus.READY:
            status += f" · 另有 {len(plan.warnings)} 条警告"
        self.detail_summary_label.setText(f"{code} · {status}")
        self.detail_title_label.setText(title)
        self.detail_metadata_label.setText(" · ".join(metadata))
        self.detail_metadata_label.setVisible(bool(metadata))
        self.detail_source_path.set_path(str(plan.source_path))
        target = str(plan.target_path) if plan.target_path is not None else (
            plan.proposed_name or "未生成目标路径"
        )
        self.detail_target_path.set_path(target)
        diagnostics = self.preview_model.diagnostics(row)
        self.detail_diagnostics.setPlainText(diagnostics)
        self.detail_diagnostics.setVisible(bool(diagnostics))

    def _detail_expanded_changed(self, expanded: bool) -> None:
        self._detail_user_touched = True
        self._update_detail_expanded(expanded)
        if expanded:
            self._row_scroll_timer.stop()
            QTimer.singleShot(0, self, self._reveal_details)

    def _reveal_details(self) -> None:
        if self.detail_panel.isVisible() and self.detail_toggle.isChecked():
            self.review_scroll.ensureWidgetVisible(self.detail_panel, 0, 2)

    def _update_detail_expanded(self, expanded: bool) -> None:
        self.detail_content.setVisible(expanded)
        self.detail_toggle.setArrowType(
            Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow
        )
        self.detail_toggle.setAccessibleDescription(
            "折叠当前行详情" if expanded else "展开当前行详情"
        )
        self._schedule_column_layout()

    def _set_detail_expanded(self, expanded: bool) -> None:
        if self.detail_toggle.isChecked() == expanded:
            return
        self.detail_toggle.blockSignals(True)
        self.detail_toggle.setChecked(expanded)
        self.detail_toggle.blockSignals(False)
        self._update_detail_expanded(expanded)

    def _preview_data_changed(self, _first, last, roles) -> None:
        if last.column() >= 3 and (not roles or Qt.ItemDataRole.DisplayRole in roles):
            self._schedule_column_layout()

    def _resize_table_columns(self) -> None:
        if not hasattr(self, "table"):
            return
        width = max(1, self.table.viewport().width())
        check_width = 44
        metrics = self.table.fontMetrics()
        # Reserve padding and the leading mark. READY also has a warning mark.
        status_width = max(100, min(148, round(width * 0.12)))
        for status in self._status_kinds:
            space = 60 if status is RenamePlanStatus.READY else 38
            status_width = max(status_width, metrics.horizontalAdvance(plan_status_label(status))
                               + space)
        work_width = min(250, max(140, round(width * 0.22)))
        remaining = max(2, width - check_width - status_width - work_width)
        # Measure a bounded sample once per layout pass. A folder named only by
        # its code can give space to a longer title, or vice versa.
        current = target = 96
        for plan in self.state.plans[:32]:
            current = max(current, metrics.horizontalAdvance(plan.current_name) + 20)
            target = max(target, metrics.horizontalAdvance(plan.proposed_name or "") + 20)
        minimum = min(remaining // 2, max(116, round(remaining * 0.28)))
        current_width = min(
            remaining - minimum,
            max(minimum, round(remaining * current / (current + target))),
        )
        target_width = remaining - current_width
        for column, section_width in enumerate(
            (check_width, status_width, work_width, current_width, target_width)
        ):
            self.table.setColumnWidth(column, section_width)

    def _schedule_column_layout(self, *_args) -> None:
        if not self._column_layout_timer.isActive():
            self._column_layout_timer.start(0)

    def _install_workspace_drop_routing(self) -> None:
        """One event owner across Organizer children and scroll viewports."""
        self.drop_overlay = QFrame(self)
        self.drop_overlay.setObjectName("organizerDropOverlay")
        self.drop_overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.drop_overlay.setStyleSheet(f"""
            QFrame#organizerDropOverlay {{
              background: qlineargradient(x1:0, y1:0, x2:1, y2:0.8,
                stop:0 {LIGHT_COLORS.navigation_background}, stop:0.55 {LIGHT_COLORS.surface},
                stop:1 {LIGHT_COLORS.preview});
              border: 2px solid {LIGHT_COLORS.accent};
              border-radius: 12px;
            }}
        """)
        column = QVBoxLayout(self.drop_overlay)
        column.addStretch()
        column.addWidget(Illustration("folder", width=150), 0, Qt.AlignmentFlag.AlignHCenter)
        self._drop_message = QLabel()
        self._drop_message.setObjectName("emptyTitle")
        column.addWidget(self._drop_message, 0, Qt.AlignmentFlag.AlignHCenter)
        column.addStretch()
        self.drop_overlay.hide()
        for target in (self, *self.findChildren(QWidget)):
            if target is self.drop_overlay or self.drop_overlay.isAncestorOf(target):
                continue
            target.setAcceptDrops(True)
            target.installEventFilter(self)

    def _show_drop_overlay(self, active: bool) -> None:
        if active == (not self.drop_overlay.isHidden()):
            return
        if active:
            self._drop_message.setText(
                "松开以追加到当前预览" if self.state.plans else "松开以生成重命名预览"
            )
            bounds = self.review_scroll.geometry()
            if self.footer.isVisible() and self.footer.height():
                bounds = bounds.united(self.footer.geometry())
            self.drop_overlay.setGeometry(bounds)
            self.drop_overlay.raise_()
        self.drop_overlay.setVisible(active)

    def eventFilter(self, watched, event) -> bool:
        kind = event.type()
        if (hasattr(self, "table") and watched is self.table.viewport()
                and kind is QEvent.Type.MouseButtonPress
                and event.button() == Qt.MouseButton.RightButton):
            self._select_context_row(event.position().toPoint())
            return True
        if hasattr(self, "drop_overlay"):
            if kind in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop):
                if self.is_busy():
                    self.drop_zone.cancel_drag()
                    self._show_drop_overlay(False)
                    event.ignore()
                elif kind == QEvent.Type.Drop:
                    self._show_drop_overlay(False)
                    self.drop_zone.dropEvent(event)
                else:
                    if kind == QEvent.Type.DragEnter:
                        self.drop_zone.dragEnterEvent(event)
                    else:
                        self.drop_zone.dragMoveEvent(event)
                    self._show_drop_overlay(event.isAccepted())
                return True
            if kind == QEvent.Type.DragLeave:
                self._show_drop_overlay(False)
                self.drop_zone.dragLeaveEvent(event)
                return True
            if kind == QEvent.Type.Hide and watched is self:
                self._show_drop_overlay(False)
                self.drop_zone.cancel_drag()
        if hasattr(self, "table") and watched is self.table.viewport() and event.type() in (
            QEvent.Type.Resize, QEvent.Type.Show,
        ):
            # The page can keep its size while an empty/hidden table gains its
            # final geometry or a scrollbar appears. Read that actual viewport
            # after Qt's layout, coalescing signals into one constant-time pass.
            self._schedule_column_layout()
        return super().eventFilter(watched, event)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._schedule_column_layout()
        short = self.height() < Geometry.COMPACT_PAGE_HEIGHT
        self._page_layout.set_compact(short)
        tight = self.height() < Geometry.SHORT_PAGE_HEIGHT
        self._review_layout.setSpacing(6 if tight else self._page_layout.spacing())
        padding = 4 if tight else 9
        self._input_layout.setContentsMargins(10, padding, 10, padding)
        self.illustration.fit_page(self.height())
        row_height = 42 if short else 46
        self.table.verticalHeader().setDefaultSectionSize(row_height)
        # Keep at least two whole rows above the pinned controls.
        minimum = self.table.horizontalHeader().height() + 2 * self.table.frameWidth()
        self.table.setMinimumHeight(minimum + 2 * row_height if tight else 150)
        compact = self.width() < 880 or self.height() < 820
        if compact != self._compact_layout:
            self._compact_layout = compact
            if compact or not self._detail_user_touched:
                self._set_detail_expanded(not compact)
            self._update_action_hint()

    def _update_action_labels(self) -> None:
        highlighted = len(self.state.highlighted_keys)
        checked = self.state.checked_ready_count
        self.remove_button.setText(f"移除选中（{highlighted}）" if highlighted else "移除选中")
        self.execute_button.setText(f"执行重命名（{checked} 项）")
        self._update_action_hint()

    def _update_action_hint(self) -> None:
        message = ""
        if (self.state.checks_editable and self.state.checked_ready_count == 0
                and self._ready_count > 0 and not self._journal_unavailable):
            message = "勾选要重命名的项目"
        self.action_hint_label.setText(message)

    def _refresh_status_banner(self) -> None:
        unresolved = self.state.unresolved_transaction_id
        retry = (self.state.reconciliation_root is not None and not self.is_busy()
                 and unresolved is None and not self._journal_unavailable)
        self.retry_refresh_button.setVisible(retry)
        self.retry_refresh_button.setEnabled(retry)
        if unresolved is not None:
            self.status_banner.show_status(
                BannerState.BLOCKED,
                "上次重命名需要核对",
                "打开记录核对文件夹路径。重命名和撤销已暂停。",
            )
        elif self._journal_unavailable:
            message = self._journal_error_message or ""
            self.status_banner.show_status(
                BannerState.BLOCKED,
                "重命名记录不可用",
                f"{message}已暂停重命名和撤销。",
            )
        elif self.state.reconciliation_root is not None:
            result = self._reconciliation_result()
            feedback = operation_feedback(result) if result else None
            title = feedback.title if feedback else "操作结束"
            if self.state.reconciliation_pending:
                previous = "撤销前" if isinstance(result, UndoResult) else "执行前"
                self.status_banner.show_status(
                    BannerState.INFO if not feedback or feedback.state == "success"
                    else BannerState.WARNING,
                    f"{title}，正在刷新预览…", f"当前列表为{previous}的预览。",
                )
            elif self.state.stale:
                self.status_banner.show_status(
                    BannerState.STALE, f"{title}，预览刷新失败。",
                    "可重试刷新，或重新扫描目录。",
                )
            else:
                self.status_banner.clear_status()
        elif self.state.stale:
            if self.state.stale_reason is PreviewStaleReason.SETTINGS_CHANGED:
                title = "命名设置已更改"
                message = "重新扫描后即可继续整理。"
            elif self.state.stale_reason is PreviewStaleReason.CANCELLED:
                title = "扫描已取消"
                message = "保留了部分预览。重新扫描后即可重命名。"
            else:
                title = "文件夹已发生变化"
                message = "重新扫描后即可继续整理。"
            self.status_banner.show_status(BannerState.STALE, title, message)
        else:
            self.status_banner.clear_status()

    def _set_operation_progress(self, message: str) -> None:
        self.progress_label.setText(message)
        self.progress_label.setVisible(bool(message))

    def _set_feedback(
        self, message: str, state: str = "success", *, transaction_id: str | None = None,
    ) -> None:
        self._feedback_timer.stop()
        self._feedback_transaction_id = transaction_id
        self.result_details_button.setVisible(transaction_id is not None)
        self.status_label.setProperty("state", state)
        self.status_label.setText(message)
        self.status_label.setAccessibleDescription(message)
        self._refresh_status_style()
        self.status_label.show()
        if transaction_id is None:
            self._feedback_timer.start()

    def _clear_feedback(self) -> None:
        self._feedback_timer.stop()
        self._feedback_transaction_id = None
        self.result_details_button.hide()
        self.status_label.clear()
        self.status_label.setAccessibleDescription("")
        self.status_label.hide()
