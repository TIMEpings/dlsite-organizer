import threading
import time
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from threading import Event
from typing import cast

import pytest
from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
from tests.services.test_lookup_cache import (
    MutableClock,
    SequencedProvider,
    make_lookup,
    open_service,
)

from dlsite_organizer.domain.organizer import RenamePlanStatus
from dlsite_organizer.domain.rename_execution import RenameExecutionResult, TransactionStatus
from dlsite_organizer.domain.work import Work
from dlsite_organizer.persistence.database import Database
from dlsite_organizer.persistence.rename_journal import TransactionJournal, UnavailableRenameJournal
from dlsite_organizer.services.lookup import LookupFreshness, LookupResult
from dlsite_organizer.services.organizer import OrganizerPreview, OrganizerService
from dlsite_organizer.services.rename_executor import RenameExecutor
from dlsite_organizer.services.undo_service import UndoService
from dlsite_organizer.ui.pages.organizer_page import OrganizerPage, PreviewStaleReason


class FakeLookupService:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.thread_ids: list[int] = []

    def lookup(self, raw_workno: str) -> LookupResult:
        self.calls.append(raw_workno)
        self.thread_ids.append(threading.get_ident())
        work = Work(workno=raw_workno, title="Preview Title", maker_name="Circle")
        return LookupResult(work=work, formatted_name=f"[Circle][{raw_workno}] Preview Title")


class BlockingLookupService(FakeLookupService):
    def __init__(self) -> None:
        super().__init__()
        self.entered = Event()
        self.release = Event()
        self.block_next = True

    def lookup(self, raw_workno: str) -> LookupResult:
        if self.block_next:
            self.block_next = False
            self.entered.set()
            self.release.wait(timeout=5)
        return super().lookup(raw_workno)


class FlakyOrganizerService:
    settings_generation = 0

    def snapshot(self):
        return self

    def __init__(self) -> None:
        self._fallback = OrganizerService(FakeLookupService())
        self.fail_next = True

    def preview(self, root_path, **kwargs):
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("fixture failure")
        return self._fallback.preview(root_path, **kwargs)

    def preview_paths(self, root_path, paths, **kwargs):
        return self._fallback.preview_paths(root_path, paths, **kwargs)


def _wait_for(qapp: QApplication, predicate, *, timeout_seconds: float = 3.0) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        qapp.processEvents()
        if predicate():
            return
        time.sleep(0.01)
    qapp.processEvents()
    assert predicate(), "timed out waiting for organizer UI state"


def _wait_for_scan_idle(qapp: QApplication, page: OrganizerPage) -> None:
    _wait_for(
        qapp,
        lambda: (
            not page.is_busy()
            and page.scan_button.isEnabled()
            and not page.cancel_button.isEnabled()
        ),
    )


def test_organizer_page_scan_button_empty_root_completes_and_clears_busy(
    qapp: QApplication, tmp_path: Path
) -> None:
    root = tmp_path / "empty-root"
    root.mkdir()
    lookup = FakeLookupService()
    page = OrganizerPage(OrganizerService(lookup))
    page.set_root_path(root)

    try:
        page.scan_button.click()
        _wait_for_scan_idle(qapp, page)

        assert page.preview is not None
        assert page.preview.scan.candidates == ()
        assert page.preview.plans == ()
        assert lookup.calls == []
        assert page.preview_model.rowCount() == 0
        assert not page.empty_state.isHidden()
        assert page.status_label.isHidden()
        assert not page.is_busy()
        assert page.scan_button.isEnabled()
        assert not page.cancel_button.isEnabled()
    finally:
        page.close()


def test_organizer_page_scan_button_uses_fresh_cache_without_provider_call(
    qapp: QApplication, tmp_path: Path
) -> None:
    root = tmp_path / "one-work-root"
    (root / "RJ01609020 test").mkdir(parents=True)
    provider = SequencedProvider([make_lookup(Work(workno="RJ01609020", title="Cached"))])
    database, _store, lookup_service = open_service(
        tmp_path / "metadata.sqlite3",
        provider,
        MutableClock(datetime(2026, 8, 31, 10, 0, tzinfo=UTC)),
    )
    lookup_service.lookup("RJ01609020")
    assert provider.calls == ["RJ01609020"]
    assert provider.calls is not None
    provider.calls.clear()
    page = OrganizerPage(OrganizerService(lookup_service))
    page.set_root_path(root)

    try:
        page.scan_button.click()
        _wait_for_scan_idle(qapp, page)

        assert provider.calls == []
        assert page.preview is not None
        assert len(page.preview.plans) == 1
        assert page.preview.plans[0].status is RenamePlanStatus.READY
        assert page.preview_model.rowCount() == 1
    finally:
        page.close()
        database.dispose()


def test_organizer_page_scan_lookup_runs_outside_gui_thread(
    qapp: QApplication, tmp_path: Path
) -> None:
    (tmp_path / "RJ01609020 test").mkdir()
    lookup = FakeLookupService()
    page = OrganizerPage(OrganizerService(lookup))
    page.set_root_path(tmp_path)
    gui_thread_id = threading.get_ident()

    try:
        page.scan_button.click()
        _wait_for_scan_idle(qapp, page)

        assert lookup.thread_ids
        assert all(thread_id != gui_thread_id for thread_id in lookup.thread_ids)
    finally:
        page.close()


def test_organizer_page_cancel_is_cooperative_and_leaves_idle_state(
    qapp: QApplication, tmp_path: Path
) -> None:
    (tmp_path / "one RJ01609020").mkdir()
    (tmp_path / "two RJ01636949").mkdir()
    lookup = BlockingLookupService()
    page = OrganizerPage(OrganizerService(lookup))
    page.set_root_path(tmp_path)

    try:
        page.scan_button.click()
        assert lookup.entered.wait(timeout=2)
        assert not page.scan_button.isEnabled()
        assert page.cancel_button.isEnabled()

        page.cancel_button.click()
        assert not page.cancel_button.isEnabled()
        lookup.release.set()
        _wait_for_scan_idle(qapp, page)

        assert page.preview is not None
        assert page.preview.cancelled
        assert lookup.calls == ["RJ01609020"]
        assert "取消" in page.status_banner.title_label.text()
        assert not page.execute_button.isEnabled()
    finally:
        lookup.release.set()
        page.close()


def test_organizer_page_cancel_then_rescan_succeeds(
    qapp: QApplication, tmp_path: Path
) -> None:
    (tmp_path / "one RJ01609020").mkdir()
    (tmp_path / "two RJ01636949").mkdir()
    lookup = BlockingLookupService()
    page = OrganizerPage(OrganizerService(lookup))
    page.set_root_path(tmp_path)

    try:
        page.scan_button.click()
        assert lookup.entered.wait(timeout=2)
        page.cancel_button.click()
        lookup.release.set()
        _wait_for_scan_idle(qapp, page)

        lookup.entered.clear()
        lookup.release.clear()
        page.scan_button.click()
        _wait_for_scan_idle(qapp, page)

        assert page.preview is not None
        assert not page.preview.cancelled
        assert lookup.calls == ["RJ01609020", "RJ01609020", "RJ01636949"]
    finally:
        lookup.release.set()
        page.close()


def test_organizer_page_repeated_scans_do_not_leave_stale_workers(
    qapp: QApplication, tmp_path: Path
) -> None:
    page = OrganizerPage(OrganizerService(FakeLookupService()))
    page.set_root_path(tmp_path)

    try:
        for _ in range(5):
            page.scan_button.click()
            _wait_for_scan_idle(qapp, page)
            assert not page.is_busy()
    finally:
        page.close()


def test_organizer_page_scan_exception_clears_busy_and_allows_retry(
    qapp: QApplication, tmp_path: Path
) -> None:
    service = FlakyOrganizerService()
    page = OrganizerPage(service)  # type: ignore[arg-type]
    page.set_root_path(tmp_path)

    try:
        page.scan_button.click()
        _wait_for_scan_idle(qapp, page)
        assert "扫描时发生意外错误" in page.status_label.text()

        page.scan_button.click()
        _wait_for_scan_idle(qapp, page)
        assert not page.empty_state.isHidden()
        assert page.status_label.isHidden()
    finally:
        page.close()


def test_organizer_page_initializes_and_renders_preview(qapp: QApplication, tmp_path: Path) -> None:
    source = tmp_path / "old RJ01609020"
    source.mkdir()
    before = sorted(path.name for path in tmp_path.iterdir())
    page = OrganizerPage(OrganizerService(FakeLookupService()))
    page.set_root_path(tmp_path)

    preview = OrganizerService(FakeLookupService()).preview(tmp_path)
    page.set_preview(preview)

    assert page.root_input.text() == str(tmp_path)
    assert page.preview_model.rowCount() == 1
    headers = [page.preview_model.headerData(index, Qt.Orientation.Horizontal)
               for index in range(page.preview_model.columnCount())]
    assert headers == ["执行", "状态", "作品", "当前名称", "目标名称"]
    assert "详情" not in headers
    assert page.preview_model.data(page.preview_model.index(0, 1)) == "可执行"
    assert page.preview_model.data(page.preview_model.index(0, 3)) == "old RJ01609020"
    assert "RJ01609020" in page.preview_model.data(page.preview_model.index(0, 2))
    assert page.preview_model.data(page.preview_model.index(0, 4)) == (
        "[Circle][RJ01609020] Preview Title"
    )
    assert "可执行 1" in page.summary_label.text()
    assert not page.search.isHidden()
    assert page.status_label.isHidden()
    assert sorted(path.name for path in tmp_path.iterdir()) == before
    page.close()


def test_choose_directory_scans_once_and_only_previews(qapp, tmp_path, monkeypatch):
    source = tmp_path / "old RJ01609020"
    source.mkdir()
    lookup = FakeLookupService()
    page = OrganizerPage(OrganizerService(lookup))
    answers = iter(["", str(tmp_path)])
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: next(answers))
    try:
        page.show()
        page.open_folder_button.click()
        assert not page.is_busy() and not page.preview
        assert page.open_folder_button.isVisible()
        page.open_folder_button.click()
        _wait_for_scan_idle(qapp, page)
        assert lookup.calls == ["RJ01609020"]
        assert page.preview is not None and page.preview.root_path == tmp_path
        assert page.preview_model.rowCount() == 1
        assert page.root_input.isVisible() and page.empty_state.isHidden()
        assert list(tmp_path.iterdir()) == [source]
    finally:
        page.close()


def test_keyboard_path_entry_and_preview_search_preserve_checks(qapp, tmp_path):
    for name in ("a RJ01609020", "b RJ01636949", "c VJ01609021"):
        (tmp_path / name).mkdir()
    page = OrganizerPage(OrganizerService(FakeLookupService()))
    page.show()
    page.activateWindow()
    qapp.processEvents()
    try:
        ctrl = Qt.KeyboardModifier.ControlModifier
        QTest.keyClick(page, Qt.Key.Key_L, ctrl)
        assert page.root_input.hasFocus()
        QTest.keyClick(page.root_input, Qt.Key.Key_Escape)
        assert page.open_folder_button.isVisible() and not page.root_input.isVisible()
        page.enter_path_button.click()
        page.root_input.setText(str(tmp_path))
        QTest.keyClick(page.root_input, Qt.Key.Key_Return)
        _wait_for_scan_idle(qapp, page)
        assert page.preview_model.rowCount() == 3
        page.preview_model.setData(page.preview_model.index(1, 0), Qt.CheckState.Unchecked,
                                   Qt.ItemDataRole.CheckStateRole)
        checked = page.selected_ready_plans()
        assert len(checked) == 2
        QTest.keyClick(page.table, Qt.Key.Key_F, ctrl)
        search = page.search.input
        assert search.hasFocus()
        search.setText("rj")
        assert page.table.currentIndex().row() == 0
        QTest.keyClick(search, Qt.Key.Key_F3)
        assert page.table.currentIndex().row() == 1
        QTest.keyClick(search, Qt.Key.Key_F3, Qt.KeyboardModifier.ShiftModifier)
        assert page.table.currentIndex().row() == 0
        search.setText("C VJ")
        assert page.table.currentIndex().row() == 2
        assert page.detail_panel.isVisible()
        requests: list[str] = []
        page.lookup_requested.connect(requests.append)
        page.lookup_action.trigger()
        assert requests == ["VJ01609021"]
        search.setText("Preview Title")
        assert page.table.currentIndex().row() == 0
        search.setText("missing")
        assert not page.search.next.isVisible()
        QTest.keyClick(search, Qt.Key.Key_Escape)
        assert not search.text()
        assert page.preview_model.rowCount() == 3
        assert page.selected_ready_plans() == checked
    finally:
        page.close()


def test_organizer_page_selects_ready_rows_and_disables_non_ready_rows(
    qapp: QApplication, tmp_path: Path
) -> None:
    source = tmp_path / 'old RJ01609020'
    source.mkdir()
    database = Database(tmp_path / 'journal.sqlite3')
    database.initialize()
    journal = TransactionJournal(database)
    service = OrganizerService(FakeLookupService())
    page = OrganizerPage(
        service,
        execution_service=RenameExecutor(journal),
        undo_service=UndoService(journal),
    )
    preview = service.preview(tmp_path)

    page.set_preview(preview)

    assert page.selected_ready_count() == 1
    assert page.execute_button.isEnabled()
    ready_item = page.preview_model.index(0, 0)
    assert ready_item.data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked

    page.preview_model.setData(ready_item, Qt.CheckState.Unchecked, Qt.ItemDataRole.CheckStateRole)
    assert page.selected_ready_count() == 0
    assert not page.execute_button.isEnabled()

    non_ready_preview = replace(
        preview,
        plans=(replace(preview.plans[0], status=RenamePlanStatus.CONFLICT),),
    )
    page.set_preview(non_ready_preview)
    non_ready_item = page.preview_model.index(0, 0)
    assert not (page.preview_model.flags(non_ready_item) & Qt.ItemFlag.ItemIsUserCheckable)
    assert not page.execute_button.isEnabled()
    page.close()


def test_organizer_page_disables_execute_without_journal_and_marks_stale_after_action(
    qapp: QApplication, tmp_path: Path
) -> None:
    source = tmp_path / 'old RJ01609020'
    source.mkdir()
    service = OrganizerService(FakeLookupService())
    page = OrganizerPage(
        service,
        execution_service=RenameExecutor(UnavailableRenameJournal()),
        undo_service=UndoService(UnavailableRenameJournal()),
    )
    preview = service.preview(tmp_path)

    page.set_preview(preview)
    assert page.selected_ready_count() == 1
    assert not page.execute_button.isEnabled()

    page._show_execution_result(
        RenameExecutionResult(status=TransactionStatus.COMPLETED, transaction=None)
    )

    assert page.preview_stale
    assert not page.execute_button.isEnabled()
    assert page.table.isEnabled()
    assert not page.status_banner.isHidden()
    assert page.status_banner.title_label.text() == "重命名记录不可用"
    assert not (page.preview_model.flags(page.preview_model.index(0, 0))
                & Qt.ItemFlag.ItemIsUserCheckable)
    page.close()


def test_organizer_page_confirmation_starts_only_selected_ready_action(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / 'old RJ01609020'
    source.mkdir()
    database = Database(tmp_path / 'journal.sqlite3')
    database.initialize()
    journal = TransactionJournal(database)
    execution_service = RenameExecutor(journal)
    page = OrganizerPage(
        OrganizerService(FakeLookupService()),
        execution_service=execution_service,
    )
    page.set_root_path(tmp_path)
    page.set_preview(OrganizerService(FakeLookupService()).preview(tmp_path))
    captured: dict[str, object] = {}

    monkeypatch.setattr(
        QMessageBox,
        'exec',
        lambda _dialog: QMessageBox.StandardButton.Yes,
    )
    page._start_action = lambda action, result_handler: captured.update(
        action=action,
        handler=result_handler,
    )

    page.execute_rename()

    action = captured['action']
    assert callable(action)
    result = action(lambda *_args: None)
    assert isinstance(result, RenameExecutionResult)
    assert result.status is TransactionStatus.COMPLETED
    assert not source.exists()
    assert (tmp_path / '[Circle][RJ01609020] Preview Title').exists()
    page.close()


def test_organizer_page_shows_recent_transaction_and_disables_undo_after_success(
    qapp: QApplication, tmp_path: Path
) -> None:
    source = tmp_path / 'old RJ01609020'
    source.mkdir()
    database = Database(tmp_path / 'journal.sqlite3')
    database.initialize()
    journal = TransactionJournal(database)
    executor = RenameExecutor(journal)
    undo_service = UndoService(journal)
    page = OrganizerPage(
        OrganizerService(FakeLookupService()),
        execution_service=executor,
        undo_service=undo_service,
    )
    preview = OrganizerService(FakeLookupService()).preview(tmp_path)
    page.set_preview(preview)
    execution = executor.execute(tmp_path, page.selected_ready_plans(), confirmed=True)

    page._show_execution_result(execution)
    _wait_for_scan_idle(qapp, page)
    assert not page.preview_stale
    assert page.state.completed(0)
    assert page.undo_button.isEnabled()
    assert '可撤销：1' in page.recent_transaction_label.text()

    undone = undo_service.undo(execution.transaction_id, confirmed=True)
    page._show_undo_result(undone)
    _wait_for_scan_idle(qapp, page)

    assert undone.status is TransactionStatus.UNDONE
    assert not page.preview_stale
    assert not page.state.completed_targets
    assert not page.undo_button.isEnabled()
    assert (tmp_path / 'old RJ01609020').exists()
    page.close()


def test_organizer_page_shows_stale_metadata_warning_but_not_fresh_cache_warning(
    qapp: QApplication, tmp_path: Path
) -> None:
    (tmp_path / "old RJ01609020").mkdir()

    class FreshnessLookupService:
        def __init__(self, freshness: LookupFreshness) -> None:
            self.freshness = freshness

        def lookup(self, raw_workno: str) -> LookupResult:
            work = Work(workno=raw_workno, title="Preview Title", maker_name="Circle")
            return LookupResult(
                work=work,
                formatted_name=f"[Circle][{raw_workno}] Preview Title",
                freshness=self.freshness,
            )

    stale_page = OrganizerPage(
        OrganizerService(FreshnessLookupService(LookupFreshness.CACHE_STALE_FALLBACK))
    )
    stale_page.set_preview(stale_page._organizer_service.preview(tmp_path))
    stale_details = stale_page.preview_model.index(0, 1)
    assert stale_page.preview is not None
    assert stale_page.preview.plans[0].status is RenamePlanStatus.READY
    assert "旧缓存" in stale_details.data(Qt.ItemDataRole.ToolTipRole)
    stale_page.close()

    fresh_page = OrganizerPage(
        OrganizerService(FreshnessLookupService(LookupFreshness.CACHE_FRESH))
    )
    fresh_page.set_preview(fresh_page._organizer_service.preview(tmp_path))
    fresh_status = fresh_page.preview_model.index(0, 1)
    assert fresh_status.data(Qt.ItemDataRole.ToolTipRole) is None
    fresh_page.close()


def test_full_mode_drop_interprets_work_folder_selectively_and_root_ordinarily(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work = tmp_path / "RJ01609020 old"
    work.mkdir()
    sibling = tmp_path / "RJ01636949 sibling"
    sibling.mkdir()
    page = OrganizerPage(OrganizerService(FakeLookupService()))
    captured: list[tuple[Path | str, ...] | None] = []
    monkeypatch.setattr(
        page,
        "start_scan",
        lambda selected_paths=None: captured.append(selected_paths),
    )

    page._handle_drop_paths((work,))

    assert page.root_input.text() == str(tmp_path)
    assert captured == [(work.absolute(),)]

    captured.clear()
    page._handle_drop_paths((tmp_path,))
    assert page.root_input.text() == str(tmp_path)
    assert captured == [None]
    page.close()


def test_full_mode_drop_rejects_different_parents_without_starting_scan(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = tmp_path / "one" / "RJ01609020"
    second = tmp_path / "two" / "RJ01636949"
    first.mkdir(parents=True)
    second.mkdir(parents=True)
    page = OrganizerPage(OrganizerService(FakeLookupService()))
    started = []
    monkeypatch.setattr(page, "start_scan", lambda *_args, **_kwargs: started.append(True))

    page._handle_drop_paths((first, second))

    assert started == []
    assert "同一父目录" in page.status_label.text()
    page.close()


def test_organizer_status_cells_distinguish_normal_warning_and_blocked_states(
    qapp: QApplication, tmp_path: Path
) -> None:
    for code in ("RJ01609020", "RJ01636949", "RJ01637033"):
        (tmp_path / f"old {code}").mkdir()
    service = OrganizerService(FakeLookupService())
    preview = service.preview(tmp_path)
    warning = replace(
        preview.plans[1],
        warnings=("目标路径长度超过保守阈值。",),
    )
    blocked = replace(
        preview.plans[2],
        status=RenamePlanStatus.CONFLICT,
        error="目标目录已存在，未生成可执行的重命名计划。",
    )
    page = OrganizerPage(service)
    page.set_preview(replace(preview, plans=(preview.plans[0], warning, blocked)))

    normal_item = page.preview_model.index(0, 1)
    warning_item = page.preview_model.index(1, 1)
    blocked_item = page.preview_model.index(2, 1)

    assert normal_item.data(Qt.ItemDataRole.DisplayRole) == "可执行"
    assert normal_item.data(Qt.ItemDataRole.DecorationRole) is None
    assert warning_item.data(Qt.ItemDataRole.DecorationRole).isNull() is False
    assert warning_item.data(Qt.ItemDataRole.FontRole).bold()
    assert warning_item.data(Qt.ItemDataRole.DisplayRole) == "可执行"
    assert "悬停查看原因" not in warning_item.data(Qt.ItemDataRole.DisplayRole)
    assert "目标路径长度" in warning_item.data(Qt.ItemDataRole.ToolTipRole)
    assert "悬停查看具体原因" not in warning_item.data(Qt.ItemDataRole.ToolTipRole)
    assert "目标路径长度" in str(warning_item.data(Qt.ItemDataRole.AccessibleTextRole))
    assert blocked_item.data(Qt.ItemDataRole.DecorationRole).isNull() is False
    assert blocked_item.data(Qt.ItemDataRole.FontRole).bold()
    assert blocked_item.data(Qt.ItemDataRole.DisplayRole) == "冲突"
    assert "悬停查看原因" not in blocked_item.data(Qt.ItemDataRole.DisplayRole)
    assert "目标目录已存在" in blocked_item.data(Qt.ItemDataRole.ToolTipRole)
    page.close()


def test_remove_selected_rows_updates_authoritative_preview_and_execution(
    qapp: QApplication, tmp_path: Path
) -> None:
    sources = [tmp_path / f"old {code}" for code in ("RJ01609020", "RJ01636949", "RJ01637033")]
    for source in sources:
        source.mkdir()
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    executor = RenameExecutor(journal)
    service = OrganizerService(FakeLookupService())
    page = OrganizerPage(service, execution_service=executor)
    page.set_root_path(tmp_path)
    page.set_preview(service.preview(tmp_path))

    page.table.selectRow(1)
    assert page.remove_button.isEnabled()
    page.remove_button.click()

    assert page.preview is not None
    assert [plan.source_path for plan in page.preview.plans] == [sources[0], sources[2]]
    assert [plan.source_path for plan in page.selected_ready_plans()] == [sources[0], sources[2]]
    execution = executor.execute(tmp_path, page.selected_ready_plans(), confirmed=True)
    assert execution.success_count == 2
    assert sources[0].exists() is False
    assert sources[1].exists()
    assert sources[2].exists() is False
    page.close()
    database.dispose()


def test_remove_selected_supports_multiple_rows(qapp: QApplication, tmp_path: Path) -> None:
    for code in ("RJ01609020", "RJ01636949", "RJ01637033"):
        (tmp_path / f"old {code}").mkdir()
    service = OrganizerService(FakeLookupService())
    page = OrganizerPage(service)
    page.set_preview(service.preview(tmp_path))
    selection = page.table.selectionModel()
    assert selection is not None
    for row in (0, 2):
        selection.select(
            page.table.model().index(row, 0),
            QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
        )

    page.remove_selected()

    assert page.preview_model.rowCount() == 1
    assert page.preview is not None
    assert [plan.current_name for plan in page.preview.plans] == ["old RJ01636949"]
    page.close()


def test_clear_preview_is_immediate_preview_only_and_keeps_root(
    qapp: QApplication, tmp_path: Path
) -> None:
    source = tmp_path / "old RJ01609020"
    source.mkdir()
    service = OrganizerService(FakeLookupService())
    page = OrganizerPage(service)
    page.set_root_path(tmp_path)
    page.set_preview(service.preview(tmp_path))

    page.clear_button.click()

    assert page.preview is None
    assert page.preview_model.rowCount() == 0
    assert not page.execute_button.isEnabled()
    assert not page.remove_button.isEnabled()
    assert not page.clear_button.isEnabled()
    assert page.root_input.text() == str(tmp_path)
    assert "未发现作品" not in page.status_label.text()
    assert source.exists()
    page.close()


def test_preview_root_remains_committed_when_next_scan_root_changes(
    qapp: QApplication, tmp_path: Path
) -> None:
    root_a = tmp_path / "作品库 A"
    root_b = tmp_path / "作品库 B"
    root_a.mkdir()
    root_b.mkdir()
    (root_a / "old RJ01609020").mkdir()
    service = OrganizerService(FakeLookupService())
    page = OrganizerPage(service)
    page.set_root_path(root_a)
    page.set_preview(service.preview(root_a))

    page.set_root_path(root_b)

    assert page.root_input.text() == str(root_b)
    assert page.state.committed_preview_root == root_a
    assert page.preview_root_display.text() == str(root_a)
    assert not page.preview_path_row.isHidden()
    assert str(root_a) in page.input_root_difference_label.accessibleDescription()
    page.set_root_path(root_a)
    assert page.preview_path_row.isHidden()
    assert not page.preview_stale
    page.close()


def test_summary_counts_executable_warnings_and_actions_use_state_counts(
    qapp: QApplication, tmp_path: Path
) -> None:
    for code in ("RJ01609020", "RJ01636949", "RJ01637033"):
        (tmp_path / f"old {code}").mkdir()
    service = OrganizerService(FakeLookupService())
    preview = service.preview(tmp_path)
    warning_ready = replace(preview.plans[0], warnings=("需要复核目标路径。",))
    unchanged = replace(
        preview.plans[1], status=RenamePlanStatus.UNCHANGED,
        warnings=("缓存数据较旧。",),
    )
    page = OrganizerPage(service)
    page.set_preview(replace(preview, plans=(warning_ready, unchanged, preview.plans[2])))

    assert "共 3 项" in page.summary_label.text()
    assert "可执行 2" in page.summary_label.text()
    assert "无需重命名 1" in page.summary_label.text()
    assert "不可执行 0" in page.summary_label.text()
    assert "含警告 1" in page.summary_label.text()
    assert page.execute_button.text() == "执行重命名（2 项）"
    page.table.selectRow(1)
    assert "1" in page.remove_button.text()
    assert len(page.state.highlighted_keys) == 1
    assert page.selected_ready_count() == 2
    assert "2" in page.execute_button.text()
    page.close()


def test_current_row_detail_remains_inspectable_when_preview_is_stale(
    qapp: QApplication, tmp_path: Path
) -> None:
    source = tmp_path / "old RJ01609020"
    source.mkdir()
    service = OrganizerService(FakeLookupService())
    page = OrganizerPage(service)
    preview = service.preview(tmp_path)
    page.set_preview(preview)
    page.table.setCurrentIndex(page.preview_model.index(0, 0))

    assert page.state.current_key == page.state.row_keys[0]
    assert page.detail_title_label.text() == "Preview Title"
    assert page.detail_metadata_label.text() == "作品编号：RJ01609020 · 社团：Circle"
    assert page.detail_source_path.text() == str(source)
    assert page.detail_target_path.text() == str(preview.plans[0].target_path)

    page.invalidate_preview()

    assert page.table.isEnabled()
    assert page.table.selectionModel().currentIndex().row() == 0
    assert page.detail_title_label.text() == "Preview Title"
    assert page.detail_source_path.text() == str(source)
    assert not page.status_banner.isHidden()
    page.detail_toggle.click()
    assert not page.detail_content.isVisible()
    page.close()


def test_journal_unavailable_has_a_distinct_persistent_banner(
    qapp: QApplication, tmp_path: Path
) -> None:
    page = OrganizerPage(
        OrganizerService(FakeLookupService()),
        execution_service=RenameExecutor(UnavailableRenameJournal()),
        undo_service=UndoService(UnavailableRenameJournal()),
    )

    assert not page.status_banner.isHidden()
    assert page.status_banner.property("state") == "blocked"
    assert page.status_banner.title_label.text() == "重命名记录不可用"
    assert not page.preview_stale
    assert page.undo_region.isHidden() and not page.undo_button.isEnabled()
    assert not page.execute_button.isEnabled()
    page.close()


def test_full_mode_drop_appends_and_redrop_upserts_without_reordering(
    qapp: QApplication, tmp_path: Path
) -> None:
    sources = [tmp_path / f"old {code}" for code in ("RJ01609020", "RJ01636949", "RJ01637033")]
    for source in sources:
        source.mkdir()
    service = OrganizerService(FakeLookupService())
    page = OrganizerPage(service)
    page.set_root_path(tmp_path)
    page.set_preview(service.preview_paths(tmp_path, (sources[0], sources[1])))

    page._handle_drop_paths((sources[2],))
    _wait_for_scan_idle(qapp, page)
    assert page.preview is not None
    assert [plan.source_path for plan in page.preview.plans] == sources

    page._handle_drop_paths((str(sources[1]).upper(),))
    _wait_for_scan_idle(qapp, page)
    assert page.preview is not None
    assert [plan.source_path for plan in page.preview.plans] == sources
    assert page.preview_model.rowCount() == 3
    page.close()


def test_full_mode_root_drop_appends_and_button_scan_replaces(
    qapp: QApplication, tmp_path: Path
) -> None:
    first = tmp_path / "old RJ01609020"
    second = tmp_path / "old RJ01636949"
    third = tmp_path / "old RJ01637033"
    for source in (first, second, third):
        source.mkdir()
    service = OrganizerService(FakeLookupService())
    page = OrganizerPage(service)
    page.set_root_path(tmp_path)
    page.set_preview(service.preview_paths(tmp_path, (first,)))

    page._handle_drop_paths((tmp_path,))
    _wait_for_scan_idle(qapp, page)
    assert page.preview is not None
    assert [plan.current_name for plan in page.preview.plans] == [
        first.name,
        second.name,
        third.name,
    ]

    replacement_root = tmp_path / "replacement"
    replacement_root.mkdir()
    replacement = replacement_root / "new RJ01609020"
    replacement.mkdir()
    page.set_root_path(replacement_root)
    page.scan_button.click()
    _wait_for_scan_idle(qapp, page)
    assert page.preview is not None
    assert [plan.current_name for plan in page.preview.plans] == [replacement.name]
    page.close()


def test_append_failure_preserves_existing_preview(
    qapp: QApplication, tmp_path: Path
) -> None:
    class FailingAppendService:
        settings_generation = 0

        def snapshot(self):
            return self

        def __init__(self) -> None:
            self._fallback = OrganizerService(FakeLookupService())

        def preview(self, root_path, **kwargs):
            return self._fallback.preview(root_path, **kwargs)

        def preview_paths(self, root_path, paths, **kwargs):
            raise RuntimeError("append fixture failure")

    first = tmp_path / "old RJ01609020"
    second = tmp_path / "old RJ01636949"
    first.mkdir()
    second.mkdir()
    fallback = OrganizerService(FakeLookupService())
    page = OrganizerPage(FailingAppendService())  # type: ignore[arg-type]
    page.set_root_path(tmp_path)
    page.set_preview(fallback.preview_paths(tmp_path, (first,)))

    page._handle_drop_paths((second,))
    _wait_for_scan_idle(qapp, page)

    assert page.preview is not None
    assert [plan.source_path for plan in page.preview.plans] == [first]
    assert "当前预览保持不变" in page.status_label.text()
    page.close()


def test_append_cancel_preserves_existing_preview(
    qapp: QApplication, tmp_path: Path
) -> None:
    first = tmp_path / "old RJ01609020"
    second = tmp_path / "old RJ01636949"
    first.mkdir()
    second.mkdir()
    existing = OrganizerService(FakeLookupService()).preview_paths(tmp_path, (first,))
    lookup = BlockingLookupService()
    page = OrganizerPage(OrganizerService(lookup))
    page.set_root_path(tmp_path)
    page.set_preview(existing)

    try:
        page._handle_drop_paths((second,))
        assert lookup.entered.wait(timeout=2)
        page.cancel_button.click()
        lookup.release.set()
        _wait_for_scan_idle(qapp, page)
        assert page.preview is not None
        assert [plan.source_path for plan in page.preview.plans] == [first]
    finally:
        lookup.release.set()
        page.close()


def test_scan_failure_preserves_existing_preview_until_replacement_succeeds(
    qapp: QApplication, tmp_path: Path
) -> None:
    source = tmp_path / "old RJ01609020"
    source.mkdir()
    fallback = OrganizerService(FakeLookupService())
    service = FlakyOrganizerService()
    page = OrganizerPage(service)  # type: ignore[arg-type]
    page.set_root_path(tmp_path)
    page.set_preview(fallback.preview(tmp_path))

    page.scan_button.click()
    _wait_for_scan_idle(qapp, page)

    assert page.preview is not None
    assert [plan.source_path for plan in page.preview.plans] == [source]
    assert "当前预览保持不变" in page.status_label.text()
    page.close()


def test_stale_preview_rejects_append_but_can_be_cleared(
    qapp: QApplication, tmp_path: Path
) -> None:
    first = tmp_path / "old RJ01609020"
    second = tmp_path / "old RJ01636949"
    first.mkdir()
    second.mkdir()
    service = OrganizerService(FakeLookupService())
    page = OrganizerPage(service)
    page.set_root_path(tmp_path)
    page.set_preview(service.preview_paths(tmp_path, (first,)))
    page.invalidate_preview()

    assert page.preview_stale_reason is PreviewStaleReason.SETTINGS_CHANGED
    page._handle_drop_paths((second,))
    assert not page.is_busy()
    assert page.preview is not None
    assert [plan.source_path for plan in page.preview.plans] == [first]
    assert "设置变化失效" in page.status_label.text()
    assert page.clear_button.isEnabled()

    page.clear_button.click()
    assert page.preview is None
    assert not page.preview_stale
    assert page.preview_stale_reason is None
    page._handle_drop_paths((second,))
    _wait_for_scan_idle(qapp, page)
    preview = cast(OrganizerPreview, page.preview)
    assert [plan.source_path for plan in preview.plans] == [second]
    page.close()


def test_empty_preview_resets_settings_stale_and_accepts_new_root_drop(
    qapp: QApplication, tmp_path: Path
) -> None:
    empty_root = tmp_path / "empty"
    empty_root.mkdir()
    new_root = tmp_path / "new"
    source = new_root / "old RJ01609020"
    source.mkdir(parents=True)
    service = OrganizerService(FakeLookupService())
    page = OrganizerPage(service)
    page.set_root_path(empty_root)
    page.set_preview(service.preview(empty_root))
    page.invalidate_preview()

    try:
        assert page.preview is not None
        assert not page.preview.plans
        assert not page.preview_stale
        assert page.preview_stale_reason is None

        page._handle_drop_paths((source,))
        _wait_for_scan_idle(qapp, page)

        assert page.preview is not None
        assert page.preview.root_path == new_root.absolute()
        assert [plan.source_path for plan in page.preview.plans] == [source.absolute()]
        assert not page.preview_stale
        assert page.preview_stale_reason is None
    finally:
        page.close()


def test_stale_preview_explicit_scan_replaces_and_allows_later_append(
    qapp: QApplication, tmp_path: Path
) -> None:
    first = tmp_path / "old RJ01609020"
    second = tmp_path / "old RJ01636949"
    third = tmp_path / "old RJ01637033"
    for source in (first, second, third):
        source.mkdir()
    service = OrganizerService(FakeLookupService())
    page = OrganizerPage(service)
    page.set_root_path(tmp_path)
    page.set_preview(service.preview_paths(tmp_path, (first,)))
    page.invalidate_preview()

    try:
        page.scan_button.click()
        _wait_for_scan_idle(qapp, page)

        assert page.preview is not None
        assert not page.preview_stale
        assert page.preview_stale_reason is None
        assert [plan.source_path for plan in page.preview.plans] == [
            first.absolute(),
            second.absolute(),
            third.absolute(),
        ]
        page._handle_drop_paths((third,))
        _wait_for_scan_idle(qapp, page)
        assert page.preview is not None
        assert not page.preview_stale
    finally:
        page.close()
