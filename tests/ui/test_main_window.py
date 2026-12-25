import threading
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from tests.services.test_lookup import FakeProvider
from tests.ui.organizer_fixtures import synthetic_preview
from tests.ui.qt_helpers import select_navigation_label, wait_until

from dlsite_organizer import __version__
from dlsite_organizer.app.quick_action_controller import QuickActionFinished, QuickActionRequest
from dlsite_organizer.app.runtime import RuntimeSignals
from dlsite_organizer.domain.organizer import ScanResult
from dlsite_organizer.domain.rename_execution import (
    ExecutionStatus,
    RenameExecutionResult,
    RenameOperation,
    TransactionStatus,
)
from dlsite_organizer.domain.work import Work
from dlsite_organizer.persistence.database import Database
from dlsite_organizer.persistence.rename_journal import TransactionJournal
from dlsite_organizer.services.cover import CoverService
from dlsite_organizer.services.lookup import LookupService
from dlsite_organizer.services.naming import NamingService
from dlsite_organizer.services.organizer import (
    OrganizerPreview,
    OrganizerService,
    WorkLookup,
    WorkLookupStatus,
)
from dlsite_organizer.services.quick_rename import QuickRenameResult, QuickRenameStatus
from dlsite_organizer.services.rename_executor import RenameExecutor
from dlsite_organizer.services.rename_history import RenameHistoryService
from dlsite_organizer.services.undo_service import UndoService
from dlsite_organizer.services.update_checker import UpdateCheckResult, UpdateCheckStatus
from dlsite_organizer.ui.main_window import MainPage, MainWindow
from dlsite_organizer.ui.widgets.quick_failures import QuickFailureBar


class BlockingUpdateService:
    def __init__(self, result: UpdateCheckResult) -> None:
        self.result = result
        self.started = threading.Event()
        self.release = threading.Event()

    def check(self) -> UpdateCheckResult:
        self.started.set()
        self.release.wait(timeout=2)
        return self.result


def _quick_completion(result=None, error=None, request_id=1) -> QuickActionFinished:
    return QuickActionFinished(
        QuickActionRequest(request_id, Path(f"X{request_id}"), f"x{request_id}"), result, error,
    )


@pytest.mark.parametrize("page", list(MainPage))
def test_quick_failure_is_accessible_across_full_pages_without_focus_change(
    qapp: QApplication, page: MainPage, tmp_path: Path,
) -> None:
    window = MainWindow(LookupService(FakeProvider(), NamingService()), CoverService())
    if page is MainPage.ORGANIZER:
        window.organizer_page.set_preview(synthetic_preview(tmp_path, 8))
    window.show()
    window.navigate_to(page)
    window.settings_button.setFocus()
    qapp.processEvents()
    focus = qapp.focusWidget()
    reason = "controlled lookup failure " + "long reason " * 300
    preview = OrganizerPreview(
        Path("X"), ScanResult(Path("X"), (), ()),
        (WorkLookup("RJ123456", WorkLookupStatus.FAILED, error="specific lookup reason"),), (),
    )
    result = QuickRenameResult(QuickRenameStatus.LOOKUP_FAILED, preview=preview, error=reason)
    window.present_quick_action_failure(_quick_completion(result))
    qapp.processEvents()

    assert window.current_page is page
    assert window.quick_failures.isVisible()
    assert "controlled lookup failure" in window.quick_failures.summary.text()
    assert "未修改任何文件" in window.quick_failures.summary.text()
    assert reason in window.quick_failures.details.toPlainText()
    assert "specific lookup reason" in window.quick_failures.details.toPlainText()
    assert qapp.focusWidget() is focus
    assert window.quick_failures.summary.accessibleDescription()
    assert not window.quick_failures.dialog.isVisible()
    button = window.quick_failures.details_button
    assert button.focusPolicy() is Qt.FocusPolicy.StrongFocus
    # Tab traversal reaches the action using the existing shell focus chain.
    for _ in range(100):
        if qapp.focusWidget() is button:
            break
        QTest.keyClick(qapp.focusWidget() or window, Qt.Key.Key_Tab)
    assert qapp.focusWidget() is button
    QTest.keyClick(button, Qt.Key.Key_Space)
    qapp.processEvents()
    assert window.quick_failures.dialog.isVisible()
    assert not window.quick_failures.dialog.isModal()
    assert window.quick_failures.details.isReadOnly()
    assert window.quick_failures.details.height() > 120
    assert "未修改任何文件" in window.quick_failures.dialog_summary.text()
    assert window.quick_failures.details.toPlainText().count(reason) == 1
    window.resize(960, 749)
    qapp.processEvents()
    pages_geometry = window.pages.geometry()
    assert window.quick_failures.height() <= 70
    central = window.centralWidget()
    assert central is not None
    assert window.quick_failures.geometry().bottom() <= central.height()
    assert window.quick_failures.details.viewport().height() > 0
    if page is MainPage.ORGANIZER:
        organizer = window.organizer_page
        assert not organizer.table.geometry().intersects(organizer.footer.geometry())
    details = window.quick_failures.details
    details.selectAll()
    old_selection = details.textCursor().selectedText()
    assert old_selection
    old_dialog_detail = details.toPlainText()
    viewer_focus = qapp.focusWidget()
    window.present_quick_action_failure(
        _quick_completion(error="newest background failure", request_id=2),
    )
    qapp.processEvents()
    assert qapp.focusWidget() is viewer_focus
    assert details.toPlainText() == old_dialog_detail
    assert details.textCursor().selectedText() == old_selection
    assert "#2" in window.quick_failures.summary.text()
    assert window.quick_failures.selector.currentText().endswith("#1")
    assert window.pages.geometry() == pages_geometry
    window.quick_failures.dialog.close()
    assert not window.quick_failures.dialog.isVisible()
    window.quick_failures.details_button.click()
    qapp.processEvents()
    assert window.quick_failures.dialog.isVisible()
    assert "controlled lookup failure" in window.quick_failures.details.toPlainText()
    assert "newest background failure" not in window.quick_failures.details.toPlainText()
    assert window.quick_failures.selector.count() == 2
    window.navigate_to(MainPage.LOOKUP)
    assert window.quick_failures.isVisible()
    window.hide()
    qapp.processEvents()
    assert not window.quick_failures.dialog.isVisible()
    window.close()


@pytest.mark.parametrize("status", list(QuickRenameStatus))
def test_quick_failure_classifies_typed_status_with_no_worker_exception(
    qapp: QApplication, status: QuickRenameStatus,
) -> None:
    window = MainWindow(LookupService(FakeProvider(), NamingService()), CoverService())
    result = QuickRenameResult(status, error="reason")
    window.present_quick_action_failure(_quick_completion(result))
    if status in {QuickRenameStatus.SUCCESS, QuickRenameStatus.NO_CHANGE}:
        assert window.quick_failures.selector.count() == 0
        assert window.quick_failures.isHidden()
    else:
        assert window.quick_failures.selector.count() == 1
        assert "reason" in window.quick_failures.details.toPlainText()
        if status is QuickRenameStatus.RECOVERY_REQUIRED:
            assert "需要恢复" in window.quick_failures.summary.text()
            assert "未修改任何文件" not in window.quick_failures.summary.text()
    window.close()


@pytest.mark.parametrize("status", [TransactionStatus.PARTIAL, TransactionStatus.RECOVERY_REQUIRED])
def test_quick_failure_preserves_partial_and_recovery_facts(
    qapp: QApplication, status: TransactionStatus,
) -> None:
    window = MainWindow(LookupService(FakeProvider(), NamingService()), CoverService())
    execution = RenameExecutionResult(status, None, (
        RenameOperation("tx", 0, Path("A"), Path("B"), ExecutionStatus.SUCCESS),
        RenameOperation("tx", 1, Path("C"), Path("D"), ExecutionStatus.FAILED, "denied"),
    ), error="stopped")
    result = QuickRenameResult(
        QuickRenameStatus.RECOVERY_REQUIRED if status is TransactionStatus.RECOVERY_REQUIRED
        else QuickRenameStatus.EXECUTION_FAILED, execution=execution,
    )
    window.present_quick_action_failure(_quick_completion(result))
    text = window.quick_failures.details.toPlainText()
    outcome = "需要恢复" if status is TransactionStatus.RECOVERY_REQUIRED else "部分操作已完成"
    assert outcome in window.quick_failures.dialog_summary.text()
    assert "已完成 1 项" in text and "denied" in text and "stopped" in text
    assert "未修改任何文件" not in text
    window.close()


def test_quick_failure_retains_bounded_matching_request_details(qapp: QApplication) -> None:
    window = MainWindow(LookupService(FakeProvider(), NamingService()), CoverService())
    for request_id in range(1, 13):
        window.present_quick_action_failure(_quick_completion(
            error=f"runner diagnostic {request_id}", request_id=request_id,
        ))
    selector = window.quick_failures.selector
    assert selector.count() == 10
    assert "X12" in selector.currentText() and selector.currentText().endswith("#12")
    assert "runner diagnostic 12" in window.quick_failures.details.toPlainText()
    selector.setCurrentIndex(0)
    assert selector.currentText().endswith("#3")
    assert "runner diagnostic 3" in window.quick_failures.details.toPlainText()
    assert "runner diagnostic 12" not in window.quick_failures.details.toPlainText()
    assert "未修改任何文件" not in window.quick_failures.details.toPlainText()
    window.quick_failures.details_button.click()
    qapp.processEvents()
    assert window.quick_failures.dialog.isVisible()
    window.present_quick_action_failure(
        _quick_completion(error="runner diagnostic 13", request_id=13),
    )
    assert selector.count() == 10
    assert "X4" in selector.currentText() and selector.currentText().endswith("#4")
    assert "runner diagnostic 4" in window.quick_failures.details.toPlainText()
    assert "runner diagnostic 3" not in window.quick_failures.details.toPlainText()
    window.present_quick_action_failure(_quick_completion(QuickRenameResult(QuickRenameStatus.SUCCESS)))
    assert selector.count() == 10 and selector.currentIndex() == 0
    window.close()


def test_quick_failure_viewer_keeps_organizer_geometry_and_scrolls_long_details(
    qapp: QApplication, tmp_path: Path,
) -> None:

    window = MainWindow(LookupService(FakeProvider(), NamingService()), CoverService())
    window.organizer_page.set_preview(synthetic_preview(tmp_path, 8))
    window.show()
    window.resize(960, 749)
    minimum_before_feedback = window.minimumSize()
    qapp.processEvents()
    no_feedback_pages = window.pages.geometry()
    window.present_quick_action_failure(
        _quick_completion(error="diagnostic detail " * 500),
    )
    qapp.processEvents()
    assert window.minimumSize() == minimum_before_feedback
    baseline_pages = window.pages.geometry()
    assert baseline_pages.height() < no_feedback_pages.height()
    organizer = window.organizer_page
    assert not organizer.table.geometry().intersects(organizer.footer.geometry())

    window.quick_failures.details_button.click()
    qapp.processEvents()
    viewer = window.quick_failures.dialog
    assert viewer.isVisible() and not viewer.isModal()
    assert window.pages.geometry() == baseline_pages
    assert not organizer.table.geometry().intersects(organizer.footer.geometry())
    assert window.quick_failures.details.verticalScrollBar().maximum() > 0
    window.resize(1160, 800)
    qapp.processEvents()
    medium_pages = window.pages.geometry()
    assert medium_pages.bottom() + 1 == window.quick_failures.geometry().top()
    assert medium_pages.height() > baseline_pages.height()
    assert not organizer.table.geometry().intersects(organizer.footer.geometry())
    scrollbar = window.quick_failures.details.verticalScrollBar()
    assert scrollbar.maximum() > 0
    scrollbar.setValue(scrollbar.maximum())
    position = scrollbar.value()
    window.present_quick_action_failure(_quick_completion(error="second", request_id=2))
    assert scrollbar.value() == position
    screen = QApplication.screenAt(window.frameGeometry().center()) or QApplication.primaryScreen()
    if screen is not None:
        available = screen.availableGeometry()
        assert viewer.width() <= available.width()
        assert viewer.height() <= available.height()

    viewer.close()
    qapp.processEvents()
    assert window.pages.geometry() == medium_pages
    window.resize(960, 749)
    qapp.processEvents()
    assert window.pages.geometry() == baseline_pages
    assert not organizer.table.geometry().intersects(organizer.footer.geometry())
    window.quick_failures.dismiss_button.click()
    qapp.processEvents()
    assert not window.quick_failures.isVisible()
    assert window.pages.geometry() == no_feedback_pages
    window.navigate_to(MainPage.HISTORY)
    assert window.rename_history_page.quick_failures_button.isVisible()
    window.rename_history_page.quick_failures_button.click()
    assert viewer.isVisible() and window.quick_failures.selector.count() == 2
    assert "diagnostic detail" in window.quick_failures.details.toPlainText()
    viewer.close()
    window.present_quick_action_failure(_quick_completion(error="third", request_id=3))
    assert window.quick_failures.isVisible()
    assert "third" in window.quick_failures.details.toPlainText()
    window.close()


def test_quick_failure_viewer_placement_fits_constrained_available_geometry(
    qapp: QApplication,
) -> None:
    available = QRect(40, 70, 640, 420)
    geometry = QuickFailureBar.viewer_geometry(available)
    assert available.contains(geometry)
    assert geometry.size() == available.size()

    short_screen = QRect(-300, 20, 640, 360)
    geometry = QuickFailureBar.viewer_geometry(short_screen)
    assert short_screen.contains(geometry)
    assert geometry.height() <= 360
    assert geometry.width() <= 640

    window = MainWindow(LookupService(FakeProvider(), NamingService()), CoverService())
    window.present_quick_action_failure(
        _quick_completion(error="constrained screen detail " * 200),
    )
    window.quick_failures.details_button.click()
    window.quick_failures.dialog.setMaximumSize(640, 360)
    window.quick_failures.dialog.resize(640, 360)
    qapp.processEvents()
    assert window.quick_failures.dialog.width() <= 640
    assert window.quick_failures.dialog.height() <= 360
    assert window.quick_failures.details.viewport().height() > 0
    assert window.quick_failures.details.verticalScrollBar().maximum() > 0
    window.close()


def test_main_window_exposes_organizer_page_without_running_filesystem_work(
    qapp: QApplication,
) -> None:
    lookup_service = LookupService(FakeProvider(), NamingService())
    window = MainWindow(lookup_service, CoverService())

    assert [
        window.navigation_list.item(index).text()
        for index in range(window.navigation_list.count())
    ] == ["整理", "查询", "重命名历史"]
    assert "关于" in window.about_button.text()
    assert __version__ in window.about_button.accessibleName()
    assert window.pages.currentWidget() is window.organizer_page
    assert window.organizer_page.preview_model.rowCount() == 0
    assert not window.organizer_page.is_busy()
    assert window.current_page is MainPage.ORGANIZER
    assert window.about_page.version_value.text() == f"v{__version__}"
    window.close()


def test_lookup_selected_work_and_return_to_the_same_preview(qapp, tmp_path):
    from dataclasses import replace


    provider = FakeProvider(Work(workno="RJ000001", title="微光", maker_name="雨音"))
    window = MainWindow(LookupService(provider, NamingService()), CoverService())
    organizer = window.organizer_page
    preview = replace(synthetic_preview(tmp_path, 2),
                      settings_generation=organizer.state.settings_generation)
    organizer.set_preview(preview)
    window.show()
    window.activateWindow()
    qapp.processEvents()
    try:
        assert organizer.selected_ready_count() == 2
        organizer.table.selectRow(1)
        assert organizer.detail_lookup_button.isVisible()
        QTest.keyClick(organizer.detail_lookup_button, Qt.Key.Key_Space)
        wait_until(qapp, lambda: not window.lookup_page.is_busy())
        assert provider.received_workno == "RJ000001"
        assert window.current_page is MainPage.LOOKUP
        assert window.lookup_page.code_input.text() == "RJ000001"
        ctrl = Qt.KeyboardModifier.ControlModifier
        for key, page in (
            (Qt.Key.Key_3, MainPage.HISTORY),
            (Qt.Key.Key_Comma, MainPage.SETTINGS),
            (Qt.Key.Key_2, MainPage.LOOKUP),
            (Qt.Key.Key_1, MainPage.ORGANIZER),
        ):
            QTest.keyClick(window, key, ctrl)
            assert window.current_page is page
        assert organizer.preview is preview
        assert organizer.table.currentIndex().row() == 1
        assert organizer.selected_ready_count() == 2
        assert not window.lookup_page.is_busy()
    finally:
        window.close()


def test_active_footer_stays_selected_on_repeat_click_and_help_shortcut(qapp):
    window = MainWindow(LookupService(FakeProvider(), NamingService()), CoverService())
    window.show()
    window.activateWindow()
    qapp.processEvents()
    try:
        for button, page in (
            (window.settings_button, MainPage.SETTINGS),
            (window.about_button, MainPage.ABOUT),
        ):
            button.click()
            button.click()
            assert window.current_page is page
            assert button.isChecked()
        window.navigate_to(MainPage.LOOKUP)
        window.lookup_page.code_input.setFocus()
        QTest.keyClick(window.lookup_page.code_input, Qt.Key.Key_F1)
        assert window.current_page is MainPage.ABOUT
        assert window.about_button.isChecked()
        assert not window.about_page.is_busy()
    finally:
        window.close()


def test_navigation_reuses_pages_and_preserves_preview(qapp, tmp_path, monkeypatch):
    provider = FakeProvider()
    window = MainWindow(LookupService(provider, NamingService()), CoverService())
    pages = {
        MainPage.ORGANIZER: window.organizer_page,
        MainPage.LOOKUP: window.lookup_page,
        MainPage.HISTORY: window.rename_history_page,
        MainPage.SETTINGS: window.settings_page,
        MainPage.ABOUT: window.about_page,
    }
    refreshes = []
    monkeypatch.setattr(
        window.settings_page, "refresh_explorer_registration", lambda: refreshes.append(True)
    )
    organizer = window.organizer_page
    organizer.set_preview(synthetic_preview(tmp_path, 3))
    before = organizer.preview
    revision = organizer.state.preview_revision

    def check_page(identity: MainPage) -> None:
        assert window.current_page is identity
        assert window.pages.currentWidget() is pages[identity]
        assert window.settings_button.isChecked() == (identity is MainPage.SETTINGS)
        assert window.about_button.isChecked() == (identity is MainPage.ABOUT)
        if identity in (MainPage.SETTINGS, MainPage.ABOUT):
            assert window.navigation_list.currentRow() == -1
        else:
            item = window.navigation_list.currentItem()
            assert item is not None and item.data(Qt.ItemDataRole.UserRole) == identity

    try:
        check_page(MainPage.ORGANIZER)
        sidebar = window.navigation_list
        assert [sidebar.item(i).text() for i in range(sidebar.count())] == [
            "整理", "查询", "重命名历史",
        ]
        select_navigation_label(window, "查询")
        check_page(MainPage.LOOKUP)
        select_navigation_label(window, "重命名历史")
        check_page(MainPage.HISTORY)
        window.settings_button.click()
        check_page(MainPage.SETTINGS)
        assert not refreshes
        window.about_button.click()
        check_page(MainPage.ABOUT)
        window.show_settings_page()
        check_page(MainPage.SETTINGS)
        assert refreshes == [True]
        select_navigation_label(window, "整理")
        check_page(MainPage.ORGANIZER)

        assert window.pages.count() == len(MainPage)
        assert {window.pages.widget(i) for i in range(window.pages.count())} == set(pages.values())
        assert organizer.preview is before and organizer.state.preview_revision == revision
        assert provider.received_workno is None and not window.is_busy()
    finally:
        window.close()


def test_tab_to_sidebar_keeps_settings_until_a_page_is_chosen(qapp):
    window = MainWindow(LookupService(FakeProvider(), NamingService()), CoverService())
    window.show()
    qapp.processEvents()
    sidebar = window.navigation_list
    try:
        window.settings_button.setFocus()
        QTest.keyClick(window.settings_button, Qt.Key.Key_Space)
        QTest.keyClick(window.settings_button, Qt.Key.Key_Backtab)
        assert sidebar.hasFocus()
        assert window.current_page is MainPage.SETTINGS
        assert window.settings_button.isChecked()
        assert not sidebar.selectedItems()

        QTest.keyClick(sidebar, Qt.Key.Key_Return)
        assert window.current_page is MainPage.HISTORY
        assert not window.settings_button.isChecked()
        history = sidebar.item(2)
        QTest.mouseClick(
            sidebar.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier,
            pos=sidebar.visualItemRect(history).center(),
        )
        QTest.keyRelease(sidebar, Qt.Key.Key_Control)
        assert window.current_page is MainPage.HISTORY
        assert sidebar.selectedItems() == [history]
    finally:
        window.close()


def test_sidebar_arrow_keys_keep_keyboard_navigation_functional(
    qapp: QApplication,
) -> None:
    window = MainWindow(LookupService(FakeProvider(), NamingService()), CoverService())
    window.show()
    qapp.processEvents()

    try:
        window.navigation_list.setFocus()
        QTest.keyClick(window.navigation_list, Qt.Key.Key_Down)
        assert window.navigation_list.hasFocus()
        assert window.current_page is MainPage.LOOKUP
        assert window.pages.currentWidget() is window.lookup_page

        QTest.keyClick(window.navigation_list, Qt.Key.Key_Down)
        assert window.current_page is MainPage.HISTORY
        assert window.pages.currentWidget() is window.rename_history_page
    finally:
        window.close()


def test_history_selection_survives_navigation_and_hidden_journal_refresh(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    root = tmp_path / "library"
    root.mkdir()
    for index in range(3):
        transaction = journal.create_transaction(
            root,
            ((root / f"source-{index}", root / f"target-{index}"),),
        )
        journal.mark_operation_success(
            transaction.transaction_id,
            1,
            transaction.created_at,
        )
        journal.mark_transaction_completed(transaction.transaction_id, transaction.created_at)

    signals = RuntimeSignals()
    window = MainWindow(
        LookupService(FakeProvider(), NamingService()),
        CoverService(),
        runtime_signals=signals,
        rename_history_service=RenameHistoryService(journal),
    )
    try:
        window.navigate_to(MainPage.HISTORY)
        history = window.rename_history_page
        history.transaction_list.setCurrentRow(1)
        selected = history._selected_transaction
        assert selected is not None
        selected_id = selected.transaction_id

        window.navigate_to(MainPage.ORGANIZER)
        newest = journal.create_transaction(
            root,
            ((root / "new-source", root / "new-target"),),
        )
        journal.mark_operation_success(
            newest.transaction_id,
            1,
            newest.created_at,
        )
        journal.mark_transaction_completed(newest.transaction_id, newest.created_at)
        signals.notify_mutation_history_changed()
        assert history.transaction_list.count() == 3
        assert history._selected_transaction is not None
        assert history._selected_transaction.transaction_id == selected_id

        window.navigate_to(MainPage.HISTORY)
        current_item = history.transaction_list.currentItem()
        assert current_item is not None
        assert current_item.data(history.transaction_list.ID_ROLE) == selected_id
        assert history._selected_transaction is not None
        assert history._selected_transaction.transaction_id == selected_id
        assert history.transaction_list.count() == 4
    finally:
        window.close()
        database.dispose()


def test_unresolved_organizer_link_opens_read_only_transaction_history(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    root = tmp_path / "library"
    root.mkdir()
    source = root / "old RJ01609020"
    source.mkdir()
    target = root / "new RJ01609020"
    transaction = journal.create_transaction(root, ((source, target),))
    journal.mark_recovery_required(
        transaction.transaction_id,
        1,
        "success journal update was interrupted",
        transaction.created_at,
    )
    lookup_service = LookupService(
        FakeProvider(work=Work(workno="RJ01609020", title="Fixture title")),
        NamingService(),
    )
    organizer_service = OrganizerService(lookup_service)
    window = MainWindow(
        lookup_service,
        CoverService(),
        organizer_service=organizer_service,
        rename_executor=RenameExecutor(journal),
        undo_service=UndoService(journal),
        rename_history_service=RenameHistoryService(journal),
    )
    window.organizer_page.set_root_path(root)
    window.organizer_page.set_preview(organizer_service.preview(root))
    before = journal.get_transaction(transaction.transaction_id)
    before_entries = sorted((path.name, path.is_dir()) for path in root.iterdir())

    assert window.organizer_page.selected_ready_count() == 1
    assert not window.organizer_page.execute_button.isEnabled()
    assert not window.organizer_page.undo_button.isEnabled()
    assert not window.organizer_page.view_transaction_button.isHidden()
    assert not window.organizer_page.status_banner.isHidden()
    assert window.organizer_page.status_banner.property("state") == "blocked"
    assert window.organizer_page.status_banner.title_label.text() == "上次重命名需要核对"
    window.organizer_page.view_transaction_button.click()

    assert window.pages.currentWidget() is window.rename_history_page
    expected_heading = "需要检查"
    assert window.rename_history_page.detail_heading.text() == expected_heading
    assert window.rename_history_page.transaction_id_value.text() == transaction.transaction_id
    recovery_text = window.rename_history_page.recovery_label.text()
    assert "success journal update was interrupted" in recovery_text
    assert journal.get_transaction(transaction.transaction_id) == before
    assert sorted((path.name, path.is_dir()) for path in root.iterdir()) == before_entries
    assert source.is_dir()
    assert not target.exists()
    window.close()
    database.dispose()


def test_small_desktop_starts_with_both_folder_actions_and_undo_in_view(qapp, tmp_path):
    database = Database(tmp_path / "journal.sqlite3")
    database.initialize()
    journal = TransactionJournal(database)
    batch = journal.create_transaction(tmp_path, ((tmp_path / "RJ123456", tmp_path / "new"),))
    journal.mark_operation_success(batch.transaction_id, 1, batch.created_at)
    journal.mark_transaction_completed(batch.transaction_id, batch.created_at)
    window = MainWindow(
        LookupService(FakeProvider(), NamingService()), CoverService(),
        rename_executor=RenameExecutor(journal), undo_service=UndoService(journal),
    )
    try:
        page = window.organizer_page
        window.resize(776, 402)
        window.show()
        qapp.processEvents()
        assert page.undo_button.isVisible()
        assert page.review_scroll.verticalScrollBar().maximum() == 0
        viewport = page.review_scroll.viewport()
        for button in (page.open_folder_button, page.enter_path_button):
            assert button.isVisible()
            assert viewport.rect().contains(QRect(button.mapTo(viewport, QPoint()), button.size()))
    finally:
        window.close()
        database.dispose()


def test_short_window_keeps_the_selected_row_and_actions_reachable(qapp, tmp_path):
    window = MainWindow(LookupService(FakeProvider(), NamingService()), CoverService())
    page = window.organizer_page
    window.resize(776, 402)
    window.show()
    page.set_preview(synthetic_preview(tmp_path, 100))
    page.invalidate_preview()
    try:
        window.activateWindow()
        qapp.processEvents()
        assert window.width() <= 800 and window.height() <= 426
        assert not window.settings_button.text()
        assert window.settings_button.accessibleName() == "设置"
        assert window.navigation_list.horizontalScrollBar().maximum() == 0
        assert not page.review_scroll.horizontalScrollBar().maximum()
        assert page.review_scroll.verticalScrollBar().maximum() > 0
        assert page.review_scroll.geometry().bottom() < page.footer.geometry().top()
        assert page.footer.geometry().bottom() <= page.rect().bottom()
        assert page.execute_button.isVisible()
        page.table.selectRow(2)
        viewport = page.review_scroll.viewport()

        def selected_row_is_visible():
            row = page.table.visualRect(page.table.currentIndex())
            top = page.table.viewport().mapTo(viewport, row.topLeft())
            return viewport.rect().contains(QRect(top, row.size()))

        wait_until(qapp, selected_row_is_visible)
        QTest.mouseClick(page.detail_toggle, Qt.MouseButton.LeftButton)
        wait_until(qapp, lambda: viewport.rect().contains(
            QRect(page.detail_panel.mapTo(viewport, QPoint()), page.detail_panel.size())
        ))
        assert page.detail_title_label.isVisible()
        assert page.detail_title_label.geometry().bottom() < page.detail_metadata_label.y()
        assert not page.table.geometry().intersects(page.detail_panel.geometry())
        QTest.keyClick(window, Qt.Key.Key_2, Qt.KeyboardModifier.ControlModifier)
        QTest.keyRelease(window, Qt.Key.Key_Control)
        assert window.current_page is MainPage.LOOKUP
        window.resize(1160, 800)
        qapp.processEvents()
        assert window.settings_button.text() == "设置"
        assert window.about_button.text() and window.lightweight_button.text()
        assert window.navigation_list.currentRow() == 1
    finally:
        window.close()


def test_organizer_minimum_height_keeps_table_and_footer_disjoint(
    qapp: QApplication, tmp_path: Path,
) -> None:
    window = MainWindow(LookupService(FakeProvider(), NamingService()), CoverService())
    page = window.organizer_page

    page.set_preview(synthetic_preview(tmp_path, 8))

    try:
        window.show()
        qapp.processEvents()
        assert window.minimumHeight() >= page.minimumSizeHint().height()

        for width, height in (
            (window.minimumWidth(), window.minimumHeight()),
            (1080, 900),
        ):
            window.resize(width, height)
            qapp.processEvents()

            table_rect = page.table.geometry()
            assert not table_rect.intersects(page.footer.geometry())
            assert page.table.isVisible()
            assert page.table.viewport().isVisible()
            assert page.table.viewport().height() > 0
            assert page.footer.isVisible()

            footer_widgets = (
                page.summary_label,
                page.execute_button,
                page.clear_button,
                page.remove_button,
            )
            assert not page.undo_region.isVisible()
            for widget in footer_widgets:
                assert widget.isVisible()
                widget_rect = QRect(widget.mapTo(page, QPoint(0, 0)), widget.size())
                assert not table_rect.intersects(widget_rect)
                assert widget_rect.bottom() <= page.rect().bottom()
    finally:
        window.close()


def test_main_window_close_guard_includes_about_update_worker(
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = BlockingUpdateService(
        UpdateCheckResult(
            status=UpdateCheckStatus.UP_TO_DATE,
            current_version=__version__,
        )
    )
    window = MainWindow(
        LookupService(FakeProvider(), NamingService()),
        CoverService(),
        update_check_service=service,
    )
    monkeypatch.setattr("PySide6.QtWidgets.QMessageBox.information", lambda *_args: None)
    window.show()

    try:
        window.show_about_page()
        window.about_page.check_update_button.click()
        wait_until(qapp, service.started.is_set)

        close_while_busy = QCloseEvent()
        window.closeEvent(close_while_busy)
        assert not close_while_busy.isAccepted()
        assert window.is_busy()

        service.release.set()
        wait_until(qapp, lambda: not window.about_page.is_busy())
        close_after_finish = QCloseEvent()
        window.closeEvent(close_after_finish)
        assert close_after_finish.isAccepted()
    finally:
        service.release.set()
        wait_until(qapp, lambda: not window.about_page.is_busy())
        window.close()


def test_about_update_survives_navigation_away_and_back(qapp: QApplication) -> None:
    service = BlockingUpdateService(
        UpdateCheckResult(
            status=UpdateCheckStatus.UP_TO_DATE,
            current_version=__version__,
        )
    )
    window = MainWindow(
        LookupService(FakeProvider(), NamingService()),
        CoverService(),
        update_check_service=service,
    )
    window.show()

    try:
        window.show_about_page()
        window.about_page.check_update_button.click()
        wait_until(qapp, service.started.is_set)
        select_navigation_label(window, "整理")
        service.release.set()
        wait_until(qapp, lambda: not window.about_page.is_busy())
        window.show_about_page()
        assert window.about_page.update_status_label.text() == "已是最新版本"
    finally:
        service.release.set()
        wait_until(qapp, lambda: not window.about_page.is_busy())
        window.close()
