from datetime import UTC, datetime
from pathlib import Path

import pytest
from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QThread, QUrl
from PySide6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDropEvent, QImage, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QMessageBox

from dlsite_organizer.app.quick_action_controller import (
    QuickActionController,
    QuickActionRequest,
)
from dlsite_organizer.app.runtime import RuntimeSignals
from dlsite_organizer.app.settings import AppSettings, SettingsService
from dlsite_organizer.domain.rename_execution import (
    ExecutionStatus,
    RenameOperation,
    TransactionStatus,
    UndoResult,
    UndoStatus,
)
from dlsite_organizer.domain.work import Work
from dlsite_organizer.persistence.database import Database
from dlsite_organizer.persistence.rename_journal import TransactionJournal
from dlsite_organizer.services.lookup import LookupResult
from dlsite_organizer.services.organizer import OrganizerService
from dlsite_organizer.services.quick_rename import QuickRenameService
from dlsite_organizer.services.rename_executor import RenameExecutor
from dlsite_organizer.services.undo_service import UndoService
from dlsite_organizer.ui.lightweight_window import LightweightWindow
from dlsite_organizer.ui.widgets import drop_zone as drop_zone_module
from dlsite_organizer.ui.widgets.drop_zone import (
    UnifiedDropZone,
    local_directory_paths,
)


class FakeLookupService:
    def lookup(self, raw_workno: str) -> LookupResult:
        work = Work(workno=raw_workno, title="Target", maker_name="Circle")
        return LookupResult(work=work, formatted_name=f"[{raw_workno}] Target")


class FakeQuickActionRunner:
    def __init__(self, completion) -> None:
        self._completion = completion

    def start(self) -> None:
        return

    def finish(self) -> None:
        self._completion(None, None)


def _window(tmp_path: Path) -> LightweightWindow:
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    settings = SettingsService(AppSettings(database_path=tmp_path / "metadata.sqlite3"))
    service = QuickRenameService(
        OrganizerService(FakeLookupService()),
        RenameExecutor(journal),
    )
    return LightweightWindow(service, UndoService(journal), settings)


def test_idle_surface_explains_immediate_action_and_shows_no_empty_history(qapp, tmp_path):
    window = _window(tmp_path)
    window.show()
    qapp.processEvents()
    try:
        surface = window.drop_zone
        assert surface.acceptDrops()
        assert "立即" in surface._instruction_detail.text()
        assert "重命名" in surface._instruction_detail.text()
        assert window.operation_list.count() == 0
        assert not window.operation_list.isVisible()
        assert not window.status_label.isVisible()
        assert window.full_mode_button.text() == "完整模式"
        assert window.full_mode_button.accessibleName() == "切换到完整模式"
        assert not window.undo_button.isEnabled()
        assert window.minimumSize().height() >= window.minimumSizeHint().height()
    finally:
        window.close()


def test_two_results_fit_at_minimum_size(qapp, tmp_path, geometry_font_environment):
    window = _window(tmp_path)
    window.resize(window.minimumSize())
    window.show()
    try:
        for i in range(2):
            window.operation_list.add_full_text(f"RJ00000{i}  →  " + "作品" * 50)
        window._show_progress("2 / 2")
        qapp.processEvents()
        surface = window.drop_zone
        assert surface.main_content.geometry().contains(surface._art_rect().toRect())
        assert not surface.main_content.geometry().intersects(window.status_label.geometry())
        assert not window.status_label.geometry().intersects(window.operation_list.geometry())
        assert window.operation_list.isVisible()
        assert window.operation_list.verticalScrollBar().maximum() == 0
        for i in range(2):
            row = window.operation_list.visualItemRect(window.operation_list.item(i))
            assert window.operation_list.viewport().rect().contains(row)
            assert row.height() >= window.operation_list.fontMetrics().height()
    finally:
        window.close()


def test_unified_surface_busy_state_blocks_duplicate_drop_and_restores_controls(
    qapp: QApplication, tmp_path: Path
) -> None:
    window = _window(tmp_path)
    thread = QThread()
    window._thread = thread

    try:
        window._set_busy()
        assert not window.drop_zone.acceptDrops()
        assert not window.undo_button.isEnabled()
        assert not window.settings_button.isEnabled()
        assert not window.full_mode_button.isEnabled()

        window.start_quick_rename(tmp_path / "RJ01609020")
        assert window._worker is None
    finally:
        window._thread = None
        window._set_busy()
        thread.deleteLater()
        qapp.processEvents()
        window.close()


def test_drop_zone_accepts_only_local_directories(tmp_path: Path) -> None:
    folder = tmp_path / "RJ01609020"
    folder.mkdir()
    file_path = tmp_path / "RJ01609020.txt"
    file_path.write_text("x", encoding="utf-8")

    directory_mime = QMimeData()
    directory_mime.setUrls([QUrl.fromLocalFile(str(folder))])
    mixed_mime = QMimeData()
    mixed_mime.setUrls([QUrl.fromLocalFile(str(folder)), QUrl.fromLocalFile(str(file_path))])
    remote_mime = QMimeData()
    remote_mime.setUrls([QUrl("https://example.invalid/RJ01609020")])

    assert local_directory_paths(directory_mime) == (folder,)
    assert local_directory_paths(mixed_mime) == ()
    assert local_directory_paths(remote_mime) == ()


def test_drop_zone_accepts_directory_drag_and_emits_paths(
    qapp: QApplication, tmp_path: Path
) -> None:
    folder = tmp_path / "RJ01609020"
    folder.mkdir()
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(folder))])
    zone = UnifiedDropZone("title", "detail")
    captured: list[tuple[Path, ...]] = []
    zone.paths_dropped.connect(captured.append)

    enter = QDragEnterEvent(
        QPoint(20, 20),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    zone.dragEnterEvent(enter)
    assert enter.isAccepted()
    assert zone.property("dragActive") is True

    drop = QDropEvent(
        QPointF(20, 20),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    zone.dropEvent(drop)

    assert drop.isAccepted()
    assert captured == [(folder,)]
    assert zone.property("dragActive") is False
    zone.close()


def test_drag_rechecks_folders_at_release_without_reading_the_disk_on_every_move(qapp, tmp_path):
    from unittest.mock import patch

    from PySide6.QtGui import QDragMoveEvent

    folder = tmp_path / "RJ01609020"
    folder.mkdir()
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(folder))])
    args = Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
    zone = UnifiedDropZone("title", "detail")
    captured = []
    zone.paths_dropped.connect(captured.append)
    try:
        with patch("dlsite_organizer.ui.widgets.drop_zone.local_directory_paths",
                   wraps=local_directory_paths) as check:
            zone.dragEnterEvent(QDragEnterEvent(QPoint(1, 1), *args))
            for x in range(2, 12):
                move = QDragMoveEvent(QPoint(x, 1), *args)
                zone.dragMoveEvent(move)
                assert move.isAccepted()
            assert check.call_count == 1
            folder.rename(tmp_path / "moved")
            drop = QDropEvent(QPointF(12, 1), *args)
            zone.dropEvent(drop)
            assert check.call_count == 2
            assert not drop.isAccepted() and not captured
    finally:
        zone.close()


def test_recent_operation_list_elides_long_text_and_delegates_drag_events(
    qapp: QApplication, tmp_path: Path
) -> None:
    folder = tmp_path / "RJ01609020"
    folder.mkdir()
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(folder))])
    zone = UnifiedDropZone("title", "detail")
    captured: list[tuple[Path, ...]] = []
    zone.paths_dropped.connect(captured.append)
    long_text = "RJ01609020  ✓ 已重命名\n" + ("很长的目录名称-" * 30)
    item = zone.operation_list.add_full_text(long_text)
    zone.resize(460, zone.minimumHeight())
    zone.show()
    qapp.processEvents()

    try:
        assert item.toolTip() == long_text
        assert item.data(Qt.ItemDataRole.AccessibleTextRole) == long_text
        assert zone.operation_list.visualItemRect(item).width() <= zone.operation_list.width()
        assert (
            zone.operation_list.horizontalScrollBarPolicy()
            == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )

        enter = QDragEnterEvent(
            QPoint(20, 20),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        zone.operation_list.dragEnterEvent(enter)
        assert enter.isAccepted()
        assert zone.property("dragActive") is True

        leave = QDragLeaveEvent()
        zone.operation_list.dragLeaveEvent(leave)
        assert zone.property("dragActive") is False

        drop = QDropEvent(
            QPointF(20, 20),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        zone.operation_list.dropEvent(drop)
        assert drop.isAccepted()
        assert captured == [(folder,)]
    finally:
        zone.close()


def test_lightweight_recent_list_keeps_a_styled_scrollbar_for_many_cjk_entries(
    qapp: QApplication, tmp_path: Path
) -> None:
    window = _window(tmp_path)
    window.show()
    window.operation_list.clear()
    for index in range(12):
        window.operation_list.add_full_text(
            f"RJ01609020  ✓ 已重命名  {index}  " + ("很长的目录名称-" * 12)
        )
    qapp.processEvents()

    try:
        scrollbar = window.operation_list.verticalScrollBar()
        assert scrollbar.maximum() > 0
        assert scrollbar.isVisible()

        before = scrollbar.value()
        window.operation_list.setFocus()
        window.operation_list.setCurrentRow(0)
        for _ in range(window.operation_list.count() - 1):
            QTest.keyClick(window.operation_list, Qt.Key.Key_Down)
        qapp.processEvents()
        assert scrollbar.value() > before

        scrollbar.setValue(scrollbar.minimum())
        viewport = window.operation_list.viewport()
        point = viewport.rect().center()
        wheel = QWheelEvent(
            QPointF(point),
            QPointF(viewport.mapToGlobal(point)),
            QPoint(0, 0),
            QPoint(0, -120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.ScrollUpdate,
            False,
        )
        qapp.sendEvent(viewport, wheel)
        qapp.processEvents()
        assert scrollbar.value() > scrollbar.minimum()
        assert window.operation_list.item(0).toolTip().startswith("RJ01609020")
    finally:
        window.close()


def test_drop_zone_without_branding_still_paints(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(drop_zone_module, "load_branding_pixmap", lambda _size: None)
    zone = UnifiedDropZone("title", "detail")
    zone.resize(420, zone.minimumHeight())
    zone.show()
    qapp.processEvents()
    image = QImage(zone.size(), QImage.Format.Format_ARGB32)
    zone.render(image)

    assert zone.branding_pixmap is None
    zone.close()


def test_explorer_entry_point_forwards_one_path_batch_to_drop_handler(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _window(tmp_path)
    paths = (tmp_path / "RJ00000001", tmp_path / "RJ00000002")
    captured: list[tuple[Path, ...]] = []
    monkeypatch.setattr(window, "_handle_drop", lambda value: captured.append(tuple(value)))

    window.start_quick_rename(paths)

    assert captured == [paths]
    window.close()


@pytest.fixture
def controller_window(qapp: QApplication, tmp_path: Path):
    """Hold a controller before journal creation; seed only an older journal record."""
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    transaction = journal.create_transaction(
        tmp_path, [(tmp_path / "old", tmp_path / "renamed")]
    )
    when = datetime.now(UTC)
    journal.mark_operation_success(transaction.transaction_id, 1, when)
    journal.mark_transaction_completed(transaction.transaction_id, when)
    runners: list[FakeQuickActionRunner] = []

    def factory(_request: QuickActionRequest, completion) -> FakeQuickActionRunner:
        runner = FakeQuickActionRunner(completion)
        runners.append(runner)
        return runner

    controller = QuickActionController(factory)
    signals = RuntimeSignals()
    window = LightweightWindow(
        QuickRenameService(OrganizerService(FakeLookupService()), RenameExecutor(journal)),
        UndoService(journal),
        SettingsService(AppSettings(database_path=tmp_path / "metadata.sqlite3")),
        runtime_signals=signals,
        quick_action_controller=controller,
    )
    try:
        yield window, controller, runners, signals, journal
    finally:
        window._thread = None
        while controller.active_request is not None:
            runners[-1].finish()
        window.close()
        database.dispose()


@pytest.mark.parametrize("refresh", ["show", "journal"])
def test_controller_busy_survives_eligibility_refresh(
    qapp: QApplication, tmp_path: Path, controller_window, refresh: str
) -> None:
    window, controller, runners, signals, journal = controller_window
    # An inert Full surface represents Full Mode with no active page worker.
    # Exercise Lightweight's actual showEvent, without changing lifecycle policy.
    full = QMainWindow()
    full.show()
    try:
        assert window.isHidden()
        assert window.undo_button.isEnabled()
        assert controller.submit(tmp_path / "active").accepted
        assert full.isVisible()
        assert window._thread is None
        assert journal.find_unresolved_transaction() is None
        assert not window.undo_button.isEnabled()
        if refresh == "show":
            window.show()
            full.hide()
            qapp.processEvents()
        else:
            signals.notify_mutation_history_changed()
        assert window.is_busy()
        assert not window.undo_button.isEnabled()
        assert not window.drop_zone.acceptDrops()
        assert not window.settings_button.isEnabled()
        assert not window.full_mode_button.isEnabled()
        runners[0].finish()
        assert not window.is_busy()
        assert window.undo_button.isEnabled()
        assert window.drop_zone.acceptDrops()
        assert window.settings_button.isEnabled()
        assert window.full_mode_button.isEnabled()
    finally:
        full.close()


def test_controller_busy_rejects_direct_undo_and_worker_admission(
    tmp_path: Path, controller_window, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, controller, _, _, _ = controller_window
    assert controller.submit(tmp_path / "active").accepted
    confirmations = []
    workers = []

    def confirm(*args):
        confirmations.append(args)
        return QMessageBox.StandardButton.Yes

    def unexpected_worker(*args):
        workers.append(args)
        raise AssertionError("conflicting Undo worker constructed")

    monkeypatch.setattr(QMessageBox, "exec", confirm)
    monkeypatch.setattr(
        "dlsite_organizer.ui.lightweight_window.RenameActionWorker", unexpected_worker
    )
    window.undo_button.setEnabled(True)  # Deliberately stale UI cannot authorize Undo.
    window.undo_recent()
    window._start_action(lambda _: None, lambda _: None)
    assert confirmations == []
    assert workers == []
    assert window._thread is None


def test_controller_start_during_undo_confirmation_rejects_worker(
    tmp_path: Path, controller_window, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, controller, _, _, _ = controller_window

    def confirm(*args):
        assert controller.submit(tmp_path / "active").accepted
        return QMessageBox.StandardButton.Yes

    def unexpected_worker(*args):
        raise AssertionError("Undo worker constructed after controller admission")

    monkeypatch.setattr(QMessageBox, "exec", confirm)
    monkeypatch.setattr(
        "dlsite_organizer.ui.lightweight_window.RenameActionWorker", unexpected_worker
    )
    window.undo_recent()
    assert window._thread is None


@pytest.mark.parametrize("recovery", [False, True])
def test_controller_completion_rereads_unresolved_journal(
    tmp_path: Path, controller_window, recovery: bool
) -> None:
    window, controller, runners, signals, journal = controller_window
    assert controller.submit(tmp_path / "active").accepted
    transaction = journal.create_transaction(
        tmp_path, [(tmp_path / "pending", tmp_path / "target")]
    )
    if recovery:
        journal.mark_recovery_required(
            transaction.transaction_id, 1, "isolated recovery", datetime.now(UTC)
        )
    signals.notify_mutation_history_changed()
    assert not window.undo_button.isEnabled()
    assert not window.drop_zone.acceptDrops()
    runners[0].finish()
    assert not window.undo_button.isEnabled()
    assert not window.drop_zone.acceptDrops()
    assert window.settings_button.isEnabled()
    assert window.full_mode_button.isEnabled()
    assert "恢复" in window.status_label.text()


@pytest.mark.parametrize("controller_active", [False, True])
def test_local_worker_busy_survives_refresh_and_controller_completion(
    tmp_path: Path, controller_window, controller_active: bool
) -> None:
    window, controller, runners, signals, _ = controller_window
    if controller_active:
        assert controller.submit(tmp_path / "active").accepted
    thread = QThread()  # Ownership sentinel only; never started.
    window._thread = thread
    try:
        window._set_busy()
        if controller_active:
            runners[0].finish()
        signals.notify_mutation_history_changed()
        assert window.is_busy()
        assert not window.undo_button.isEnabled()
        assert not window.drop_zone.acceptDrops()
        assert not window.settings_button.isEnabled()
        assert not window.full_mode_button.isEnabled()
    finally:
        window._operation_finished()
    assert window.undo_button.isEnabled()


def test_controller_queue_preserves_busy_eligibility_through_fifo(
    tmp_path: Path, controller_window
) -> None:
    window, controller, runners, signals, _ = controller_window
    first, second = tmp_path / "first", tmp_path / "second"
    window.start_quick_rename(first)
    signals.notify_mutation_history_changed()
    assert not window.drop_zone.acceptDrops()
    # Programmatic input still reaches controller admission while the surface is busy.
    window.start_quick_rename(second)
    window.start_quick_rename(first)
    window.start_quick_rename(second)
    assert controller.queue_depth == 1
    assert len(runners) == 1
    assert "队列" in window.status_label.text()
    completion_states = []
    controller.request_finished.connect(
        lambda _: completion_states.append(
            (window.is_busy(), window.undo_button.isEnabled(), window.settings_button.isEnabled())
        )
    )
    runners[0].finish()
    assert len(runners) == 2
    assert controller.active_request is not None
    assert controller.active_request.paths == (second,)
    assert completion_states == [(True, False, False)]
    runners[1].finish()
    assert controller.active_request is None
    assert completion_states[-1] == (False, True, True)
    # Completed identities are released for an explicit later request.
    window.start_quick_rename(first)
    assert len(runners) == 3


def test_controller_wiring_keeps_local_and_follow_up_actions_on_one_queue(
    qapp: QApplication, tmp_path: Path
) -> None:
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    settings = SettingsService(AppSettings(database_path=tmp_path / "metadata.sqlite3"))
    service = QuickRenameService(
        OrganizerService(FakeLookupService()),
        RenameExecutor(journal),
    )
    runners: list[FakeQuickActionRunner] = []

    def factory(_request: QuickActionRequest, completion) -> FakeQuickActionRunner:
        runner = FakeQuickActionRunner(completion)
        runners.append(runner)
        return runner

    controller = QuickActionController(factory)
    window = LightweightWindow(
        service,
        UndoService(journal),
        settings,
        quick_action_controller=controller,
    )
    first = tmp_path / "RJ00000001"
    second = tmp_path / "RJ00000002"

    try:
        window.start_quick_rename(first)
        queued = controller.submit(second)

        assert queued.accepted
        assert len(runners) == 1
        assert controller.queue_depth == 1

        runners[0].finish()
        assert len(runners) == 2
        runners[1].finish()
        assert controller.active_request is None
    finally:
        window.close()
        database.dispose()


def test_partial_quick_rename_shows_only_the_folders_actually_renamed(qapp, tmp_path):
    window = _window(tmp_path)
    paths = [tmp_path / f"RJ00000{i}" for i in (2, 1)]
    for path in paths:
        path.mkdir()

    def occupy_second_target(index, total, source, target):
        if index == 2:
            target.mkdir()

    try:
        result = window._quick_rename_service.rename(
            paths, execution_progress_callback=occupy_second_target,
        )
        window._show_result(result)
        assert result.mutated and paths[0].exists() and not paths[1].exists()
        rows = [window.operation_list.item(i).toolTip() for i in range(2)]
        assert any("RJ000001" in row and "已重命名" in row for row in rows)
        assert any("RJ000002" in row and "占用" in row for row in rows)
        assert "已重命名 1" in window.status_label.text()
        assert window.undo_button.isEnabled()
    finally:
        window.close()


def test_undo_replaces_previous_recent_operation_without_scrollbar(
    qapp: QApplication, tmp_path: Path
) -> None:
    window = _window(tmp_path)
    operation = RenameOperation(
        transaction_id="tx",
        sequence=1,
        source_path=tmp_path / "RJ01609020",
        target_path=tmp_path / "[RJ01609020] Target",
        status=ExecutionStatus.SUCCESS,
        undo_status=UndoStatus.SUCCESS,
    )
    result = UndoResult(
        status=TransactionStatus.UNDONE,
        transaction=None,
        operations=(operation,),
    )

    try:
        window.show()
        qapp.processEvents()
        window.operation_list.add_full_text("RJ01609020  ✓ 已重命名")
        window._show_undo_result(result)
        qapp.processEvents()

        assert window.operation_list.count() == 1
        assert window.operation_list.item(0) is not None
        row = window.operation_list.item(0)
        assert row.text() == f"{operation.target_path.name}  →  {operation.source_path.name}"
        assert "已恢复 1" in window.status_label.text()
        scrollbar = window.operation_list.verticalScrollBar()
        assert scrollbar.minimum() == 0
        assert scrollbar.maximum() == 0
        assert scrollbar.value() == 0
        assert not scrollbar.isVisible()
    finally:
        window.close()


def test_partial_undo_replaces_stale_rename_with_cumulative_outcome(
    qapp: QApplication, tmp_path: Path
) -> None:
    window = _window(tmp_path)
    restored = RenameOperation(
        transaction_id="tx",
        sequence=2,
        source_path=tmp_path / "RJ01609020",
        target_path=tmp_path / "[RJ01609020] Target",
        status=ExecutionStatus.SUCCESS,
        undo_status=UndoStatus.SUCCESS,
    )
    failed = RenameOperation(
        transaction_id="tx",
        sequence=1,
        source_path=tmp_path / "RJ01609021",
        target_path=tmp_path / "[RJ01609021] Target",
        status=ExecutionStatus.SUCCESS,
        undo_status=UndoStatus.FAILED,
        undo_error="synthetic failure",
    )
    pending = RenameOperation(
        transaction_id="tx",
        sequence=0,
        source_path=tmp_path / "RJ01609022",
        target_path=tmp_path / "[RJ01609022] Target",
        status=ExecutionStatus.SUCCESS,
        undo_status=UndoStatus.PENDING,
    )
    result = UndoResult(
        status=TransactionStatus.UNDO_PARTIAL,
        transaction=None,
        operations=(restored, failed, pending),
        error="撤销已停止，后续撤销操作未执行。",
    )

    try:
        window.operation_list.add_full_text("RJ01609020  ✓ 已重命名")
        window._show_undo_result(result)

        assert window.operation_list.count() == 3
        rows = [window.operation_list.item(i).toolTip() for i in range(3)]
        assert rows[0].endswith(restored.source_path.name)
        assert failed.undo_error and failed.undo_error in rows[1]
        assert "尚未撤销" in rows[2]
        assert "恢复 1" in window.status_label.text()
        assert "1 项失败" in window.status_label.text()
        assert "尚未撤销 2 项" in window.status_label.text()
        assert result.error is not None
        assert result.error in window.status_label.text()
        assert "本次" not in window.status_label.text()
    finally:
        window.close()


def test_initial_undo_failure_does_not_claim_a_restore(qapp: QApplication, tmp_path: Path) -> None:
    window = _window(tmp_path)
    operation = RenameOperation(
        transaction_id="tx",
        sequence=1,
        source_path=tmp_path / "RJ01609020",
        target_path=tmp_path / "[RJ01609020] Target",
        status=ExecutionStatus.SUCCESS,
        undo_status=UndoStatus.FAILED,
    )
    result = UndoResult(
        status=TransactionStatus.FAILED,
        transaction=None,
        operations=(operation,),
        error="撤销前验证失败；未执行文件操作。",
    )
    try:
        window._show_undo_result(result)
        assert window.status_label.text() == result.error
        assert "恢复" not in window.status_label.text()
    finally:
        window.close()


def test_recovery_required_undo_clears_old_rows_and_preserves_warning(
    qapp: QApplication, tmp_path: Path
) -> None:
    window = _window(tmp_path)
    result = UndoResult(
        status=TransactionStatus.RECOVERY_REQUIRED,
        transaction=None,
        error="撤销文件操作已完成，但 journal 更新失败。",
    )
    try:
        window.operation_list.add_full_text("先前的重命名")
        window._show_undo_result(result)
        assert "需要恢复" in window.status_label.text()
        assert "journal 更新失败" in window.status_label.text()
        assert window.operation_list.count() == 0
    finally:
        window.close()


def test_native_qt_drop_owner_covers_descendants(qapp, tmp_path):
    window = _window(tmp_path)
    window.show()
    surface = window.drop_zone
    surface.paths_dropped.disconnect(window._handle_drop)
    captured = []
    surface.paths_dropped.connect(captured.append)
    for index in range(5):
        window.operation_list.add_full_text(f"RJ00000{index}")
    window._show_progress("5 / 5")
    qapp.processEvents()
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(tmp_path))])
    clicked = []
    actions = [window.undo_button, window.settings_button, window.full_mode_button]
    for button in actions:
        button.clicked.connect(lambda: clicked.append(True))
    try:
        for target in (surface, *surface.main_content.findChildren(QLabel),
                       window.operation_list.viewport(), window.operation_list.verticalScrollBar(),
                       window.status_label, *actions):
            assert target.isVisible()
            owner = target
            while not owner.acceptDrops():
                owner = owner.parentWidget()
                assert owner is not None
            assert owner is surface
            point = target.mapTo(surface, target.rect().center())
            assert surface.rect().contains(point)
            enter = QDragEnterEvent(point, Qt.DropAction.CopyAction, mime,
                                    Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
            qapp.sendEvent(owner, enter)
            assert enter.isAccepted()
            drop = QDropEvent(QPointF(point), Qt.DropAction.CopyAction, mime,
                              Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
            qapp.sendEvent(owner, drop)
            assert drop.isAccepted()
            assert captured == [(tmp_path,)]
            captured.clear()
            assert not clicked
            assert surface.property("dragActive") is False
    finally:
        window.close()


def test_icon_actions_focus_routing_and_blocked_surface(qapp, tmp_path):
    from PySide6.QtWidgets import QPushButton

    window = _window(tmp_path)
    window.show()
    qapp.processEvents()
    buttons = [window.undo_button, window.settings_button, window.full_mode_button]
    try:
        assert window.findChildren(QPushButton) == buttons
        for button in buttons:
            assert button.toolTip() and button.accessibleName()
            assert not button.icon().isNull()
            assert button.parentWidget() is window.drop_zone
            assert button.focusPolicy() == Qt.FocusPolicy.StrongFocus
        settings, full = [], []
        window.settings_requested.connect(lambda: settings.append(True))
        window.full_mode_requested.connect(lambda: full.append(True))
        window.settings_button.setFocus()
        QTest.keyClick(window.settings_button, Qt.Key.Key_Space)
        QTest.keyClick(window.settings_button, Qt.Key.Key_Tab)
        assert window.full_mode_button.hasFocus()
        QTest.keyClick(window.full_mode_button, Qt.Key.Key_Space)
        assert settings == [True]
        assert full == [True]
        window.drop_zone.set_drop_enabled(False)
        assert window.status_label.isEnabled()
        assert window.settings_button.isEnabled()
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(tmp_path))])
        event = QDragEnterEvent(QPoint(20, 20), Qt.DropAction.CopyAction, mime,
                                Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        window.drop_zone.dragEnterEvent(event)
        assert not event.isAccepted()
        assert window.drop_zone.property("dragActive") is False
    finally:
        window.close()


def test_unified_rejected_drag_resets_highlight(qapp):
    zone = UnifiedDropZone("title", "detail")
    try:
        zone._set_highlight(True)
        mime = QMimeData()
        event = QDragEnterEvent(QPoint(10, 10), Qt.DropAction.CopyAction, mime,
                                Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        zone.dragEnterEvent(event)
        assert not event.isAccepted()
        assert zone.property("dragActive") is False
    finally:
        zone.close()


def test_undo_icon_keeps_confirmation_and_recovery_navigation(qapp, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from PySide6.QtWidgets import QMessageBox

    window = _window(tmp_path)
    transaction = SimpleNamespace(root=tmp_path, operations=[
        RenameOperation("recent", 1, tmp_path / "old", tmp_path / "new", ExecutionStatus.SUCCESS)
    ])
    confirmations = []
    try:
        monkeypatch.setattr(window._undo_service, "latest_transaction", lambda: transaction)
        monkeypatch.setattr(window._undo_service, "latest_summary",
                            lambda: SimpleNamespace(pending_count=1, next_name="new"))
        window.refresh_mutation_state()
        assert window.undo_button.isEnabled()
        assert "new" in window.undo_button.toolTip()

        def cancel(dialog):
            confirmations.append((dialog.informativeText(), dialog.detailedText()))
            return QMessageBox.StandardButton.Cancel

        monkeypatch.setattr(QMessageBox, "exec", cancel)
        QTest.mouseClick(window.undo_button, Qt.MouseButton.LeftButton)
        assert len(confirmations) == 1
        context, details = confirmations[0]
        assert "当前　new\n恢复　old" in context
        assert str(tmp_path) in context or str(tmp_path) in details
        assert window._thread is None
        monkeypatch.setattr(window._undo_service, "unresolved_transaction", lambda: transaction)
        window.refresh_mutation_state()
        assert not window.drop_zone.acceptDrops()
        assert not window.undo_button.isEnabled()
        assert window.settings_button.isEnabled()
        assert window.full_mode_button.isEnabled()
        assert "恢复" in window.status_label.text()
    finally:
        window.close()


def test_unified_move_leave_and_invalid_drop_reset_drag_state(qapp, tmp_path):
    from PySide6.QtGui import QDragMoveEvent

    zone = UnifiedDropZone("title", "detail")
    valid = QMimeData()
    valid.setUrls([QUrl.fromLocalFile(str(tmp_path))])
    invalid = QMimeData()
    captured = []
    zone.paths_dropped.connect(captured.append)
    try:
        for mime, accepted in ((valid, True), (invalid, False)):
            move = QDragMoveEvent(QPoint(10, 10), Qt.DropAction.CopyAction, mime,
                                  Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
            zone.dragMoveEvent(move)
            assert move.isAccepted() is accepted
            assert zone.property("dragActive") is accepted
        zone._set_highlight(True)
        zone.dragLeaveEvent(QDragLeaveEvent())
        assert zone.property("dragActive") is False
        zone._set_highlight(True)
        drop = QDropEvent(QPointF(10, 10), Qt.DropAction.CopyAction, invalid,
                          Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        zone.dropEvent(drop)
        assert not drop.isAccepted()
        assert zone.property("dragActive") is False
        assert captured == []
    finally:
        zone.close()


def test_undo_disabled_artwork_is_readable_and_distinct(qapp, tmp_path):
    from PySide6.QtGui import QIcon

    from dlsite_organizer.ui.theme.icons import lightweight_action_icon
    from dlsite_organizer.ui.theme.tokens import LIGHT_COLORS

    window = _window(tmp_path)
    try:
        assert not window.undo_button.isEnabled()
        assert window.undo_button.accessibleName() == "撤销最近一次"
        assert "撤销" in window.undo_button.toolTip()
        assert window.undo_button.shortcut().toString() == "Ctrl+Z"
        icon = lightweight_action_icon("undo")
        images = [icon.pixmap(18, 18, mode).toImage() for mode in
                  (QIcon.Mode.Normal, QIcon.Mode.Disabled)]
        for image, color in zip(images, (LIGHT_COLORS.text_secondary,
                                        LIGHT_COLORS.text_muted), strict=True):
            pixels = [image.pixelColor(x, y) for y in range(image.height())
                      for x in range(image.width()) if image.pixelColor(x, y).alpha() > 200]
            assert len(pixels) >= 12
            assert any(pixel.name() == color.lower() for pixel in pixels)
            assert all(image.pixelColor(x, 0).alpha() == 0 for x in range(image.width()))
        assert images[0] != images[1]
    finally:
        window.close()


def test_lightweight_shared_native_caption_and_body_geometry(qapp, tmp_path, monkeypatch):
    from dlsite_organizer.ui.widgets.title_bar import TitleBar
    from dlsite_organizer.ui.windows.native_chrome import Hit

    window = _window(tmp_path)
    window.resize(540, 280)
    window.show()
    qapp.processEvents()
    try:
        assert len(window.findChildren(TitleBar)) == 1
        assert window.title_bar.title_label.text() == window.windowTitle()
        assert not window.windowFlags() & Qt.WindowType.FramelessWindowHint
        surface = window.drop_zone
        body = window.drop_body
        assert surface.width() == body.width() - 12
        assert surface.height() == body.height() - 12
        assert surface.width() * surface.height() / (body.width() * body.height()) > 0.92
        if window._native_chrome is not None:
            assert window.title_bar.isVisible()
            assert body.y() == 40
            for widget, hit in ((window.title_bar.title_label, Hit.CAPTION),
                                (window.title_bar.icon_button, Hit.SYSTEM_MENU),
                                (window.title_bar.maximize_button, Hit.MAXIMIZE),
                                (window.title_bar.minimize_button, Hit.CLIENT),
                                (window.title_bar.close_button, Hit.CLIENT),
                                (surface, Hit.CLIENT)):
                point = widget.mapToGlobal(widget.rect().center())
                ratio = window.devicePixelRatioF()
                assert window._native_chrome.hit_test(
                    int(window.winId()), round(point.x() * ratio), round(point.y() * ratio)
                ) == hit
        window.title_bar.minimize_button.click()
        assert window.isMinimized()
        window.showNormal()
        window.title_bar.maximize_button.click()
        qapp.processEvents()
        assert window.isMaximized()
        assert window.title_bar.maximize_button.accessibleName() == "还原"
        window.title_bar.maximize_button.click()
        qapp.processEvents()
        assert not window.isMaximized()
        assert window.title_bar.maximize_button.accessibleName() == "最大化"
        assert window.size().width() == 540
        monkeypatch.setattr(window, "is_busy", lambda: True)
        monkeypatch.setattr("PySide6.QtWidgets.QMessageBox.information", lambda *_: None)
        window.title_bar.close_button.click()
        assert window.isVisible()
        monkeypatch.setattr(window, "is_busy", lambda: False)
        window.title_bar.close_button.click()
        assert not window.isVisible()
    finally:
        window.close()


def test_lightweight_native_chrome_fallback(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr("dlsite_organizer.ui.windows.native_chrome.sys.platform", "linux")
    window = _window(tmp_path)
    try:
        assert window._native_chrome is None
        assert window.title_bar.isHidden()
        assert window.nativeEvent(b"windows_generic_MSG", 0) == (False, 0)
        assert not window.windowFlags() & Qt.WindowType.FramelessWindowHint
    finally:
        window.close()


def test_drag_gives_visible_feedback_and_resets_on_leave_or_drop(qapp, tmp_path):
    window = _window(tmp_path)
    window.resize(540, 280)
    window.show()
    zone = window.drop_zone
    qapp.processEvents()
    try:
        zone.paths_dropped.disconnect(window._handle_drop)
        idle = zone.grab().toImage()
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(tmp_path))])
        enter = QDragEnterEvent(QPoint(20, 20), Qt.DropAction.CopyAction, mime,
                                Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        zone.dragEnterEvent(enter)
        assert enter.isAccepted()
        qapp.processEvents()
        active = zone.grab().toImage()
        # QWidget geometry is logical, but QImage samples physical pixels.
        # Stay inside the two clear gutters beside the text and artwork.
        panel = zone.main_content.geometry()
        ratio = idle.devicePixelRatio()
        samples = [
            (round(x * ratio), round((panel.top() + panel.height() * fraction) * ratio))
            for x in (panel.left() + 8, panel.right() - 8)
            for fraction in (0.25, 0.5, 0.75)
        ]
        diffs = []
        for x, y in samples:
            before = idle.pixelColor(x, y)
            after = active.pixelColor(x, y)
            diffs.append(sum(abs(a - b) for a, b in zip(
                (before.red(), before.green(), before.blue()),
                (after.red(), after.green(), after.blue()), strict=True)))
        assert sum(diff >= 12 for diff in diffs) >= 4
        zone.dragLeaveEvent(QDragLeaveEvent())
        qapp.processEvents()
        assert zone.grab().toImage() == idle

        invalid = QMimeData()
        invalid.setText("unsupported input")
        rejected = QDragEnterEvent(QPoint(20, 20), Qt.DropAction.CopyAction, invalid,
                                   Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        zone.dragEnterEvent(rejected)
        qapp.processEvents()
        rejected_frame = zone.grab().toImage()
        assert not rejected.isAccepted()
        assert all(rejected_frame.pixelColor(x, y) == idle.pixelColor(x, y)
                   for x, y in samples)
        zone.dragLeaveEvent(QDragLeaveEvent())

        for _ in range(2):
            repeated = QDragEnterEvent(QPoint(20, 20), Qt.DropAction.CopyAction, mime,
                                       Qt.MouseButton.LeftButton,
                                       Qt.KeyboardModifier.NoModifier)
            zone.dragEnterEvent(repeated)
            qapp.processEvents()
            assert zone.grab().toImage() == active
            zone.dragLeaveEvent(QDragLeaveEvent())
            qapp.processEvents()
            assert zone.grab().toImage() == idle

        zone.dragEnterEvent(enter)
        qapp.processEvents()
        assert zone.grab().toImage() == active
        drop = QDropEvent(QPointF(20, 20), Qt.DropAction.CopyAction, mime,
                          Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        zone.dropEvent(drop)
        qapp.processEvents()
        assert drop.isAccepted()
        assert zone.grab().toImage() == idle
    finally:
        window.close()


@pytest.mark.parametrize("status", ["部分成功", "需要恢复，禁止修改", "排队等待"])
def test_drag_instruction_is_temporary_and_preserves_domain_status(qapp, tmp_path, status):
    window = _window(tmp_path)
    zone = window.drop_zone
    heading = zone.findChild(QLabel, "dropZoneTitle")
    detail = zone.findChild(QLabel, "dropZoneDescription")
    assert heading is not None and detail is not None
    original = (heading.text(), detail.text())
    window.status_label.setText(status)
    valid = QMimeData()
    valid.setUrls([QUrl.fromLocalFile(str(tmp_path))])
    invalid = QMimeData()
    captured = []
    # Avoid real submission while checking the surface's one-emission contract.
    zone.paths_dropped.disconnect(window._handle_drop)
    zone.paths_dropped.connect(captured.append)
    enter = QDragEnterEvent(QPoint(10, 10), Qt.DropAction.CopyAction, valid,
                            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    try:
        for _ in range(3):
            zone.dragEnterEvent(enter)
            assert enter.isAccepted()
            assert "立即重命名" in heading.text()
            assert window.status_label.text() == status
            zone.dragLeaveEvent(QDragLeaveEvent())
            assert (heading.text(), detail.text()) == original
        rejected = QDragEnterEvent(QPoint(10, 10), Qt.DropAction.CopyAction, invalid,
                                   Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        zone.dragEnterEvent(rejected)
        assert not rejected.isAccepted()
        assert "本地文件夹" in heading.text()
        assert zone.property("dragActive") is False
        zone.dragLeaveEvent(QDragLeaveEvent())
        assert (heading.text(), detail.text()) == original
        zone.dragEnterEvent(enter)
        drop = QDropEvent(QPointF(10, 10), Qt.DropAction.CopyAction, valid,
                          Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        zone.dropEvent(drop)
        assert drop.isAccepted()
        assert len(captured) == 1
        assert (heading.text(), detail.text()) == original
        assert zone.property("dragActive") is False
        zone.set_drop_enabled(False)
        zone.dragEnterEvent(enter)
        assert not enter.isAccepted()
        assert "暂停" in heading.text()
        assert window.status_label.text() == status
    finally:
        window.close()
