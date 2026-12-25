from pathlib import Path
from threading import Event

import pytest
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QDoubleSpinBox,
    QLineEdit,
    QMessageBox,
)
from tests.services.test_lookup import FakeProvider
from tests.ui.qt_helpers import wait_until

from dlsite_organizer.app.settings import (
    AppSettings,
    CacheSettings,
    ProviderSettings,
    SettingsService,
    load_settings,
)
from dlsite_organizer.domain.work import Work
from dlsite_organizer.services.cover import CoverService
from dlsite_organizer.services.explorer_integration import (
    ExplorerRegistration,
    ExplorerRegistrationState,
)
from dlsite_organizer.services.lookup import LookupService
from dlsite_organizer.services.naming import NamingService
from dlsite_organizer.services.organizer import OrganizerService
from dlsite_organizer.ui.main_window import MainPage, MainWindow
from dlsite_organizer.ui.pages.organizer_page import PreviewStaleReason
from dlsite_organizer.ui.pages.settings_page import SettingsPage


def test_settings_page_has_live_preview_and_rejects_invalid_template(
    qapp: QApplication, tmp_path: Path
) -> None:
    service = SettingsService(
        AppSettings(database_path=tmp_path / "metadata.sqlite3"),
        config_path=tmp_path / "config.toml",
    )
    page = SettingsPage(service)

    initial = page.preview_label.toPlainText()
    page.template_input.setText("[{maker_name}][{series}] {title}")
    changed = page.preview_label.toPlainText()
    page.template_input.setText("{unknown_field}")

    assert initial != changed
    assert "雨音レコード" in changed
    assert "unknown_field" in page.template_error_label.toPlainText()
    assert not page.save_button.isEnabled()
    assert page.open_config_button is not None
    assert page.open_database_button is not None
    assert page.open_logs_button is not None
    assert "多个作品文件夹" in page.explorer_help.text()
    assert "{workno}" in page.template_variable_buttons
    assert "{rjcode}" not in page.template_variable_buttons
    assert "RJ01234567" in initial
    assert page.explorer_status_label.text() == "打包版可用"
    assert not page.register_explorer_button.isEnabled()
    assert not page.remove_explorer_button.isEnabled()
    page.close()


@pytest.mark.parametrize(
    ("state", "label"),
    (
        (ExplorerRegistrationState.ABSENT, "未添加"),
        (ExplorerRegistrationState.LEGACY, "需要更新"),
        (ExplorerRegistrationState.STALE, "需要更新"),
        (ExplorerRegistrationState.CURRENT, "已添加"),
    ),
)
def test_settings_page_renders_explorer_registration_states(
    qapp: QApplication,
    tmp_path: Path,
    state: ExplorerRegistrationState,
    label: str,
) -> None:
    service = SettingsService(
        AppSettings(database_path=tmp_path / "metadata.sqlite3"),
        config_path=tmp_path / "config.toml",
    )
    page = SettingsPage(service)

    page._render_explorer_registration(
        ExplorerRegistration(
            state=state,
            current_executable=tmp_path / "dlsite-organizer.exe",
        )
    )

    assert page.explorer_status_label.text() == label
    assert page.register_explorer_button.isHidden() is (state is ExplorerRegistrationState.CURRENT)
    assert page.remove_explorer_button.isHidden() is (state is ExplorerRegistrationState.ABSENT)
    page.close()


def test_settings_sections_preserve_draft_and_expose_the_actions(qapp, tmp_path):
    service = SettingsService(
        AppSettings(database_path=tmp_path / "metadata.sqlite3"),
        config_path=tmp_path / "config.toml",
    )
    page = SettingsPage(service)
    page.resize(776, 600)
    page.show()
    try:
        assert page.quick_access_box.isVisible() and page.explorer_box.isVisible()
        page.full_mode.click()
        for index, control in enumerate((
            page.full_mode, page.template_input, page.cache_ttl_input, page.open_database_button
        )):
            page.tabs.setCurrentIndex(index)
            qapp.processEvents()
            assert control.isVisible()
            assert page.save_button.isVisible()
            assert page.discard_button.isVisible()
            assert page.scroll_area.horizontalScrollBar().maximum() == 0
            assert page.scroll_area.verticalScrollBar().maximum() == 0
        assert not service.config_path.exists()
        page.discard_button.click()
        assert page.light_mode.isChecked()
        assert page.discard_button.isHidden()
        assert not service.config_path.exists()
    finally:
        page.close()


def test_canonical_variable_button_inserts_workno_token(
    qapp: QApplication, tmp_path: Path
) -> None:
    service = SettingsService(
        AppSettings(database_path=tmp_path / "metadata.sqlite3"),
        config_path=tmp_path / "config.toml",
    )
    page = SettingsPage(service)

    page.template_input.clear()
    page.template_variable_buttons["{workno}"].click()

    assert page.template_input.text() == "{workno}"
    assert "RJ01234567" in page.preview_label.toPlainText()
    page.close()


def test_settings_page_save_writes_config_and_main_window_invalidates_preview(
    qapp: QApplication, tmp_path: Path
) -> None:
    config_path = tmp_path / "config.toml"
    settings_service = SettingsService(
        AppSettings(database_path=tmp_path / "metadata.sqlite3"),
        config_path=config_path,
    )
    provider = FakeProvider(
        work=Work(
            workno="RJ01234567", title="Example Title", maker_name="Example Circle"
        )
    )
    lookup = LookupService(provider, NamingService())
    organizer = OrganizerService(lookup)
    window = MainWindow(
        lookup,
        CoverService(),
        organizer_service=organizer,
        settings_service=settings_service,
    )
    root = tmp_path / "works"
    root.mkdir()
    (root / "old RJ01234567").mkdir()
    window.organizer_page.set_preview(organizer.preview(root))
    assert not window.organizer_page.preview_stale

    window.settings_page.template_input.setText("{title}")
    window.settings_page.save_settings()

    assert load_settings(config_path).naming_template == "{title}"
    assert window.organizer_page.preview_stale
    assert window.organizer_page.preview_stale_reason is PreviewStaleReason.SETTINGS_CHANGED
    assert window.settings_page.settings_status_label.text().startswith("设置已保存")
    window.close()


def test_settings_save_without_naming_change_keeps_preview_fresh(
    qapp: QApplication, tmp_path: Path
) -> None:
    settings_service = SettingsService(
        AppSettings(database_path=tmp_path / "metadata.sqlite3"),
        config_path=tmp_path / "config.toml",
    )
    lookup = LookupService(FakeProvider(), NamingService())
    organizer = OrganizerService(lookup)
    window = MainWindow(
        lookup,
        CoverService(),
        organizer_service=organizer,
        settings_service=settings_service,
    )
    root = tmp_path / "works"
    root.mkdir()
    (root / "old RJ01234567").mkdir()
    window.organizer_page.set_preview(organizer.preview(root))

    try:
        window.settings_page.save_settings()

        assert not window.organizer_page.preview_stale
        assert window.organizer_page.preview_stale_reason is None
    finally:
        window.close()


def test_reset_defaults_requires_confirmation_and_does_not_write(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_path = tmp_path / "config.toml"
    service = SettingsService(
        AppSettings(naming_template="{title}"),
        config_path=config_path,
    )
    page = SettingsPage(service)
    monkeypatch.setattr(
        QMessageBox,
        "exec",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )

    page.reset_defaults()

    defaults = AppSettings()
    assert page.template_input.text() == defaults.naming_template
    assert page._settings_from_widgets().startup_mode == defaults.startup_mode
    assert page.metadata_locale_input.currentData() == defaults.provider.metadata_locale
    assert not config_path.exists()
    page.close()


@pytest.mark.parametrize(
    ("timeout", "ttl"),
    (
        (15.0, 24.0),
        (1.25, 10000.25),
        (1.2345678901234567, 1.2345678901234567),
        (0.00000123456789, 0.000000123456789),
        (5e-324, 5e-324),
        (120.0, 1.7976931348623157e308),
    ),
)
def test_settings_numeric_controls_display_and_collect_configured_values(
    qapp: QApplication, tmp_path: Path, timeout: float, ttl: float
) -> None:
    service = SettingsService(
        AppSettings(
            database_path=tmp_path / "metadata.sqlite3",
            provider=ProviderSettings(timeout_seconds=timeout),
            cache=CacheSettings(ttl_hours=ttl),
        ),
        config_path=tmp_path / "config.toml",
    )
    page = SettingsPage(service)

    assert _numeric_control_value(page.timeout_input) == timeout
    assert _numeric_control_value(page.cache_ttl_input) == ttl
    collected = page._settings_from_widgets().model_dump()
    assert collected["provider"]["timeout_seconds"] == timeout
    assert collected["cache"]["ttl_hours"] == ttl
    page.close()


def test_unedited_numeric_controls_survive_unrelated_saves_and_reload(
    qapp: QApplication, tmp_path: Path
) -> None:
    config_path = tmp_path / "config.toml"
    service = SettingsService(
        AppSettings(
            database_path=tmp_path / "metadata.sqlite3",
            provider=ProviderSettings(timeout_seconds=1.25),
            cache=CacheSettings(ttl_hours=10000.25),
        ),
        config_path=config_path,
    )
    page = SettingsPage(service)
    assert page.save_bonus_scan_metadata.isChecked()
    page.save_bonus_scan_metadata.setChecked(False)

    for template in ("[{workno}] {title}", "[{maker_name}] {title}"):
        page.template_input.setText(template)
        page.save_settings()
        reloaded = load_settings(config_path)
        assert reloaded.provider.timeout_seconds == 1.25
        assert reloaded.cache.ttl_hours == 10000.25
        assert not reloaded.cache.save_bonus_scan_metadata
        assert not page.save_bonus_scan_metadata.isChecked()
        assert service.settings.provider.timeout_seconds == 1.25
        assert service.settings.cache.ttl_hours == 10000.25
    page.close()


def test_explicit_valid_numeric_text_edits_save_exact_values(
    qapp: QApplication, tmp_path: Path
) -> None:
    config_path = tmp_path / "config.toml"
    service = SettingsService(
        AppSettings(database_path=tmp_path / "metadata.sqlite3"), config_path=config_path
    )
    page = SettingsPage(service)
    _set_numeric_control_text(page.timeout_input, "2.375")
    _set_numeric_control_text(page.cache_ttl_input, "10000.375")
    assert page.explorer_auto_wake.isChecked()
    assert page.bonus_date_tolerance_input.value() == 7
    page.explorer_auto_wake.setChecked(False)
    page.bonus_date_tolerance_input.setValue(14)

    page.save_settings()

    reloaded = load_settings(config_path)
    assert reloaded.provider.timeout_seconds == 2.375
    assert reloaded.cache.ttl_hours == 10000.375
    assert not reloaded.explorer_auto_wake
    assert reloaded.bonus_date_tolerance_days == 14
    assert _numeric_control_value(page.timeout_input) == 2.375
    assert _numeric_control_value(page.cache_ttl_input) == 10000.375
    page.close()


@pytest.mark.parametrize(
    ("field", "invalid_text"),
    (
        ("timeout", "0"),
        ("timeout", "120.1"),
        ("timeout", "not a number"),
        ("ttl", "0"),
        ("ttl", "not a number"),
    ),
)
def test_invalid_numeric_edit_is_rejected_without_saving_old_value(
    qapp: QApplication, tmp_path: Path, field: str, invalid_text: str
) -> None:
    config_path = tmp_path / "config.toml"
    service = SettingsService(
        AppSettings(database_path=tmp_path / "metadata.sqlite3"), config_path=config_path
    )
    page = SettingsPage(service)
    input_widget = page.timeout_input if field == "timeout" else page.cache_ttl_input
    _set_numeric_control_text(input_widget, invalid_text)

    page.save_settings()

    assert not config_path.exists()
    assert service.settings.provider.timeout_seconds == 15.0
    assert page.tabs.currentIndex() == 2
    assert input_widget.selectedText() == invalid_text
    assert page.settings_status_label.text().startswith("保存失败：")
    page.close()


def test_reset_restores_editable_numeric_defaults(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = SettingsService(
        AppSettings(
            database_path=tmp_path / "metadata.sqlite3",
            provider=ProviderSettings(timeout_seconds=1.25),
            cache=CacheSettings(ttl_hours=10000.25),
        ),
        config_path=tmp_path / "config.toml",
    )
    page = SettingsPage(service)
    monkeypatch.setattr(
        QMessageBox,
        "exec",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )

    page.reset_defaults()

    defaults = AppSettings()
    assert _numeric_control_value(page.timeout_input) == defaults.provider.timeout_seconds
    assert _numeric_control_value(page.cache_ttl_input) == defaults.cache.ttl_hours
    assert not service.config_path.exists()
    page.close()


def test_failed_numeric_save_preserves_disk_and_service_model(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_path = tmp_path / "config.toml"
    service = SettingsService(
        AppSettings(
            database_path=tmp_path / "metadata.sqlite3",
            provider=ProviderSettings(timeout_seconds=1.25),
            cache=CacheSettings(ttl_hours=10000.25),
        ),
        config_path=config_path,
    )
    service.save(service.settings)
    previous_disk = config_path.read_text(encoding="utf-8")
    previous_model = service.settings
    page = SettingsPage(service)
    _set_numeric_control_text(page.timeout_input, "2.375")

    def fail_replace(*_args: object) -> None:
        raise OSError("replace failed")

    monkeypatch.setattr("dlsite_organizer.app.settings.os.replace", fail_replace)

    page.save_settings()

    assert config_path.read_text(encoding="utf-8") == previous_disk
    assert service.settings == previous_model
    assert page.settings_status_label.text().startswith("保存失败：")
    page.close()


def test_database_path_display_tracks_custom_configured_value(
    qapp: QApplication, tmp_path: Path
) -> None:
    custom_path = tmp_path / "custom-profile" / "metadata.sqlite3"
    service = SettingsService(
        AppSettings(database_path=custom_path), config_path=tmp_path / "config.toml"
    )
    page = SettingsPage(service)

    assert page.database_path_label.toPlainText() == str(service.settings.database_path)
    assert Path(page.database_path_label.toPlainText()) == custom_path
    assert not custom_path.exists()
    page.close()


def test_reset_and_save_preserve_custom_database_path(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_path = tmp_path / "config.toml"
    custom_path = tmp_path / "custom-profile" / "metadata.sqlite3"
    service = SettingsService(AppSettings(database_path=custom_path), config_path=config_path)
    page = SettingsPage(service)
    monkeypatch.setattr(
        QMessageBox,
        "exec",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )

    page.reset_defaults()
    assert page.database_path_label.toPlainText() == str(custom_path)
    assert page._collect_values()["database_path"] == custom_path
    page.save_settings()

    assert load_settings(config_path).database_path == custom_path
    assert service.settings.database_path == custom_path
    assert page.database_path_label.toPlainText() == str(custom_path)
    assert not custom_path.exists()
    page.close()


def test_cancelled_reset_preserves_custom_database_path_and_draft(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    custom_path = tmp_path / "custom-profile" / "metadata.sqlite3"
    service = SettingsService(
        AppSettings(database_path=custom_path, naming_template="{title}"),
        config_path=tmp_path / "config.toml",
    )
    page = SettingsPage(service)
    page.template_input.setText("DRAFT {title}")
    monkeypatch.setattr(
        QMessageBox,
        "exec",
        lambda *args, **kwargs: QMessageBox.StandardButton.Cancel,
    )

    page.reset_defaults()

    assert page.database_path_label.toPlainText() == str(custom_path)
    assert page.template_input.text() == "DRAFT {title}"
    assert page._collect_values()["database_path"] == custom_path
    assert not custom_path.exists()
    page.close()


def test_database_path_display_and_opener_follow_service_publication(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    initial_path = tmp_path / "initial" / "metadata.sqlite3"
    updated_path = tmp_path / "updated" / "metadata.sqlite3"
    service = SettingsService(
        AppSettings(database_path=initial_path), config_path=tmp_path / "config.toml"
    )
    page = SettingsPage(service)
    opened: list[QUrl] = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url) or True)

    service.save(service.settings.model_copy(update={"database_path": updated_path}))
    page.open_database_button.click()

    assert page.database_path_label.toPlainText() == str(updated_path)
    assert len(opened) == 1
    assert Path(opened[0].toLocalFile()) == updated_path.parent
    assert not initial_path.exists()
    assert not updated_path.exists()
    page.close()


def _numeric_control_value(widget: QDoubleSpinBox | QLineEdit) -> float:
    if isinstance(widget, QDoubleSpinBox):
        return widget.value()
    return float(widget.text())


def _set_numeric_control_text(widget: QDoubleSpinBox | QLineEdit, text: str) -> None:
    if isinstance(widget, QDoubleSpinBox):
        widget.lineEdit().setText(text)
    else:
        widget.setText(text)

def test_local_paths_wrap_and_copy_verbatim_even_in_narrow_layout(qapp, tmp_path):
    path = tmp_path / ("verylongname" * 14) / "library.sqlite3"
    page = SettingsPage(SettingsService(
        AppSettings(database_path=path), config_path=tmp_path / "config.toml"
    ))
    page.resize(776, 600)
    page.show()
    try:
        page.tabs.setCurrentIndex(3)
        label = page.database_path_label
        qapp.processEvents()
        block = label.document().firstBlock()
        assert block.layout().lineCount() > 1
        assert page.scroll_area.horizontalScrollBar().maximum() == 0
        assert label.horizontalScrollBar().maximum() == label.verticalScrollBar().maximum() == 0
        label.selectAll()
        label.copy()
        assert qapp.clipboard().text() == str(path)
        assert not path.exists()
    finally:
        page.close()


def test_network_draft_does_not_break_local_naming_and_save_focuses_invalid_field(qapp, tmp_path):
    service = SettingsService(AppSettings(), config_path=tmp_path / "config.toml")
    page = SettingsPage(service)
    page.resize(776, 600)
    page.show()
    page.activateWindow()
    try:
        page.tabs.setCurrentIndex(2)
        page.timeout_input.setText("bad")
        page.tabs.setCurrentIndex(1)
        page.template_input.setText("[{maker_name}]{title}")
        page.sample_choice.setCurrentIndex(1)
        assert page.preview_label.toPlainText() == "花と月とプラネタリウム"
        assert page.save_button.isEnabled()
        page.save_button.click()
        qapp.processEvents()
        assert page.tabs.currentIndex() == 2
        assert page.timeout_input.hasFocus() and page.timeout_input.selectedText() == "bad"
        assert not service.config_path.exists()
        page.timeout_input.setText("1.25")
        QTest.keyClick(page.timeout_input, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
        assert load_settings(service.config_path).provider.timeout_seconds == 1.25
        assert not page.discard_button.isVisible()
    finally:
        page.close()


def test_new_template_updates_displayed_and_previous_work_without_fetching_again(qapp, tmp_path):
    calls = []

    class Provider:
        def fetch_work(self, workno):
            calls.append(workno)
            return Work(workno=workno, title=f"Title {workno}")

    service = SettingsService(AppSettings(), config_path=tmp_path / "config.toml")
    window = MainWindow(
        LookupService(Provider(), NamingService()), CoverService(), settings_service=service
    )
    window.show()
    try:
        lookup = window.lookup_page
        window.navigate_to(MainPage.LOOKUP)
        for workno in ("RJ01000001", "RJ01000002"):
            lookup.open_work(workno)
            wait_until(qapp, lambda: not lookup.is_busy())
        window.navigate_to(MainPage.SETTINGS)
        page = window.settings_page
        page.tabs.setCurrentIndex(1)
        page.sample_choice.setCurrentIndex(2)
        page.template_input.setText("{title}")
        assert page.preview_label.toPlainText() == "Title RJ01000002"
        assert lookup.name_output.toPlainText() != page.preview_label.toPlainText()
        page.save_button.click()
        window.navigate_to(MainPage.LOOKUP)
        assert lookup.name_output.toPlainText() == "Title RJ01000002"
        lookup.copy_name()
        assert qapp.clipboard().text() == "Title RJ01000002"
        lookup.back_button.click()
        assert lookup.name_output.toPlainText() == "Title RJ01000001"
        assert calls == ["RJ01000001", "RJ01000002"]
    finally:
        window.close()

def test_template_saved_while_query_pending_applies_to_the_delivered_name(qapp, tmp_path):
    entered, release = Event(), Event()
    calls = []

    class SlowProvider:
        def fetch_work(self, workno):
            calls.append(workno)
            entered.set()
            assert release.wait(5)
            return Work(workno=workno, title="Returned work")

    service = SettingsService(AppSettings(), config_path=tmp_path / "config.toml")
    window = MainWindow(
        LookupService(SlowProvider(), NamingService()), CoverService(), settings_service=service
    )
    page = window.lookup_page
    try:
        window.navigate_to(MainPage.LOOKUP)
        page.open_work("RJ01234567")
        wait_until(qapp, entered.is_set)
        window.navigate_to(MainPage.SETTINGS)
        window.settings_page.template_input.setText("{title}")
        window.settings_page.save_settings()
        release.set()
        wait_until(qapp, lambda: not page.is_busy())
        window.navigate_to(MainPage.LOOKUP)
        assert page.name_output.toPlainText() == "Returned work"
        assert calls == ["RJ01234567"]
    finally:
        release.set()
        wait_until(qapp, lambda: not page.is_busy())
        window.close()
