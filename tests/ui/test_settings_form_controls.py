"""Behavioral and rendering characterization for Settings form controls."""

from pathlib import Path
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QFont, QFontDatabase, QImage, QPainter, QPainterPath, QTextLayout
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QMessageBox,
    QScrollArea,
    QSpinBox,
    QStyle,
    QStyleOptionButton,
    QStyleOptionSpinBox,
    QVBoxLayout,
    QWidget,
)

from dlsite_organizer.app.settings import (
    AppSettings,
    SettingsService,
    StartupMode,
    load_settings,
)
from dlsite_organizer.services.explorer_integration import (
    ExplorerIntegrationService,
    ExplorerRegistration,
    ExplorerRegistrationState,
)
from dlsite_organizer.ui.pages.settings_page import SettingsPage
from dlsite_organizer.ui.theme import apply_light_theme, light_stylesheet
from dlsite_organizer.ui.theme.tokens import LIGHT_COLORS, Shape
from dlsite_organizer.ui.widgets.page_header import PageHeader


@pytest.fixture
def qapp() -> QApplication:
    application = QApplication.instance()
    if isinstance(application, QApplication):
        return application
    return QApplication([])


def _page(tmp_path: Path) -> SettingsPage:
    service = SettingsService(
        AppSettings(database_path=tmp_path / "metadata.sqlite3"),
        config_path=tmp_path / "config.toml",
    )
    page = SettingsPage(service)
    page.resize(1160, 800)
    page.show()
    QApplication.processEvents()
    return page


def test_settings_heading_matches_shared_page_typography(
    qapp: QApplication, tmp_path: Path
) -> None:
    apply_light_theme(qapp)
    host = QWidget()
    layout = QVBoxLayout(host)
    reference = PageHeader("整理")
    layout.addWidget(reference)
    page = _page(tmp_path)
    layout.addWidget(page)
    host.setStyleSheet(light_stylesheet())
    host.show()
    qapp.processEvents()
    try:
        header = page.findChild(PageHeader)
        assert header is not None
        actual = header.title_label.font()
        expected = reference.title_label.font()
        assert actual.family() == expected.family() == qapp.font().family()
        assert actual.pointSizeF() == expected.pointSizeF() == 19
        assert actual.weight() == expected.weight() == 600
        assert actual.families() == expected.families()
        assert actual.families()[1:] == ["Microsoft YaHei UI", "Microsoft YaHei"]
        if "Microsoft YaHei UI" in QFontDatabase.families():
            # Inspect the resolved Chinese glyph font, not just QFont properties.
            for font in (actual, expected):
                text_layout = QTextLayout("设置 Settings", font)
                text_layout.beginLayout()
                text_layout.createLine()
                text_layout.endLayout()
                families = {run.rawFont().familyName() for run in text_layout.glyphRuns()}
                assert "Microsoft YaHei UI" in families
                assert "Segoe UI" in families
                assert "SimSun" not in families
    finally:
        host.close()


def test_explorer_action_rendered_states_and_callbacks(qapp: QApplication, tmp_path: Path) -> None:
    integration = Mock(spec=ExplorerIntegrationService)
    absent = ExplorerRegistration(state=ExplorerRegistrationState.ABSENT)
    current = ExplorerRegistration(state=ExplorerRegistrationState.CURRENT)
    integration.inspect.return_value = absent
    integration.register_current_executable.return_value = current
    integration.unregister.return_value = absent
    host = QWidget()
    layout = QVBoxLayout(host)
    page = SettingsPage(
        SettingsService(AppSettings(), config_path=tmp_path / "config.toml"),
        explorer_integration_service=integration,
    )
    layout.addWidget(page)
    host.setStyleSheet(light_stylesheet())
    host.show()
    qapp.processEvents()
    try:
        for button in (page.register_explorer_button, page.remove_explorer_button):
            for enabled, extra_state, background in (
                (True, QStyle.StateFlag.State_None, LIGHT_COLORS.surface),
                (True, QStyle.StateFlag.State_MouseOver, LIGHT_COLORS.surface_secondary),
                (
                    True,
                    QStyle.StateFlag.State_MouseOver | QStyle.StateFlag.State_Sunken,
                    LIGHT_COLORS.selection,
                ),
                (False, QStyle.StateFlag.State_MouseOver, LIGHT_COLORS.surface_secondary),
            ):
                button.setEnabled(enabled)
                option = QStyleOptionButton()
                option.initFrom(button)
                option.state = (
                    extra_state
                    | (QStyle.StateFlag.State_Enabled if enabled else QStyle.StateFlag.State_None)
                    | QStyle.StateFlag.State_HasFocus
                )
                image = QImage(button.size(), QImage.Format.Format_ARGB32)
                image.fill(Qt.GlobalColor.transparent)
                painter = QPainter(image)
                button.style().drawControl(
                    QStyle.ControlElement.CE_PushButton, option, painter, button
                )
                painter.end()
                assert image.pixelColor(8, image.height() // 2).name().upper() == background
                border = LIGHT_COLORS.focus if enabled else LIGHT_COLORS.border
                assert image.pixelColor(0, image.height() // 2).name().upper() == border
        page.register_explorer_button.click()
        integration.register_current_executable.assert_not_called()
        page._render_explorer_registration(absent)
        page.register_explorer_button.click()
        integration.register_current_executable.assert_called_once_with()
        assert page.explorer_status_label.text() == "状态：已注册"
        page.remove_explorer_button.click()
        integration.unregister.assert_called_once_with()
        assert page.explorer_status_label.text() == "状态：未注册"
    finally:
        host.close()


def test_settings_combos_keep_item_data_and_staged_keyboard_selection(
    qapp: QApplication, tmp_path: Path
) -> None:
    page = _page(tmp_path)
    combo = page.startup_mode_input
    assert isinstance(combo, QComboBox)
    assert [combo.itemData(index) for index in range(combo.count())] == [
        StartupMode.FULL.value,
        StartupMode.LIGHTWEIGHT.value,
    ]
    assert combo.currentData() == AppSettings().startup_mode.value

    combo.setCurrentIndex(0)
    combo.setFocus()
    QTest.keyClick(combo, Qt.Key.Key_Down)
    QTest.keyClick(combo, Qt.Key.Key_Enter)

    assert combo.currentData() == StartupMode.LIGHTWEIGHT.value
    assert not page._settings_service.config_path.exists()
    page.close()


def test_metadata_combo_keyboard_selection_and_disabled_rendering(
    qapp: QApplication, tmp_path: Path
) -> None:
    page = _page(tmp_path)
    combo = page.metadata_locale_input
    assert isinstance(combo, QComboBox)
    expected = [(label, code) for label, code in page._LOCALES]
    assert [(combo.itemText(i), combo.itemData(i)) for i in range(combo.count())] == [
        (f"{label} ({code})", code) for label, code in expected
    ]

    combo.setCurrentIndex(0)
    combo.setFocus()
    QTest.keyClick(combo, Qt.Key.Key_Down)
    QTest.keyClick(combo, Qt.Key.Key_Enter)
    assert combo.currentData() == expected[1][1]
    assert not page._settings_service.config_path.exists()

    combo.setEnabled(False)
    image = combo.grab().toImage()
    assert isinstance(image, QImage) and not image.isNull()
    assert image.width() == combo.width()
    page.close()


def test_tag_limit_spinbox_preserves_stepper_bounds_and_unlimited_state(
    qapp: QApplication, tmp_path: Path
) -> None:
    page = _page(tmp_path)
    spin = page.max_tags_input
    assert isinstance(spin, QSpinBox)
    assert (spin.minimum(), spin.maximum(), spin.specialValueText()) == (0, 100, "不限")
    assert spin.text() == "不限"

    spin.setFocus()
    QTest.keyClick(spin, Qt.Key.Key_Up)
    assert spin.value() == 1
    QTest.keyClick(spin, Qt.Key.Key_Down)
    assert spin.value() == 0

    spin.setValue(99)
    enabled = spin.stepEnabled()
    assert enabled & QAbstractSpinBox.StepEnabledFlag.StepUpEnabled
    assert enabled & QAbstractSpinBox.StepEnabledFlag.StepDownEnabled
    QTest.keyClick(spin, Qt.Key.Key_Up)
    QTest.keyClick(spin, Qt.Key.Key_Up)
    assert spin.value() == 100
    assert not spin.stepEnabled() & QAbstractSpinBox.StepEnabledFlag.StepUpEnabled

    spin.setValue(50)
    option = QStyleOptionSpinBox()
    spin.initStyleOption(option)
    up_rect = spin.style().subControlRect(
        QStyle.ComplexControl.CC_SpinBox,
        option,
        QStyle.SubControl.SC_SpinBoxUp,
        spin,
    )
    QTest.mouseMove(spin, up_rect.center())
    assert spin.value() == 50
    QTest.mouseClick(spin, Qt.MouseButton.LeftButton, pos=up_rect.center())
    assert spin.value() == 51
    option = QStyleOptionSpinBox()
    spin.initStyleOption(option)
    down_rect = spin.style().subControlRect(
        QStyle.ComplexControl.CC_SpinBox,
        option,
        QStyle.SubControl.SC_SpinBoxDown,
        spin,
    )
    QTest.mouseClick(spin, Qt.MouseButton.LeftButton, pos=down_rect.center())
    assert spin.value() == 50
    spin.lineEdit().selectAll()
    QTest.keyClicks(spin.lineEdit(), "62")
    QTest.keyClick(spin.lineEdit(), Qt.Key.Key_Enter)
    assert spin.value() == 62
    image = spin.grab().toImage()
    assert not image.isNull()
    assert not page._settings_service.config_path.exists()
    page.close()


@pytest.mark.usefixtures("geometry_font_environment")
def test_combo_and_spinbox_share_settings_field_height_without_forcing_width(
    qapp: QApplication, tmp_path: Path
) -> None:
    # Match MainWindow's font and inherited stylesheet while retaining the page's own QSS.
    qapp.setFont(QFont("Segoe UI", 10))
    host = QWidget()
    layout = QVBoxLayout(host)
    layout.setContentsMargins(0, 0, 0, 0)
    page = _page(tmp_path)
    layout.addWidget(page)
    host.setStyleSheet(light_stylesheet())
    host.resize(960, 640)
    host.show()
    qapp.processEvents()

    try:
        assert page.size().toTuple() == (960, 640)
        fields = (
            page.startup_mode_input,
            page.metadata_locale_input,
            page.max_tags_input,
            page.template_input,
        )
        heights = [widget.height() for widget in fields]
        assert max(heights) - min(heights) <= 6, heights
        assert page.startup_mode_input.width() > page.max_tags_input.width()
        assert page.save_button.isVisible()
        scroll = page.findChild(QScrollArea)
        assert scroll is not None
        assert scroll.horizontalScrollBar().maximum() == 0
        assert list(page.template_variable_buttons) == [value for _, value in page._VARIABLES]
    finally:
        host.close()


def test_combo_save_and_reset_remain_staged_until_explicit_save(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_path = tmp_path / "config.toml"
    page = _page(tmp_path)
    page.startup_mode_input.setCurrentIndex(0)
    page.metadata_locale_input.setCurrentIndex(0)
    assert not config_path.exists()

    page.save_settings()
    saved = load_settings(config_path)
    assert saved.startup_mode is StartupMode.FULL
    assert saved.provider.metadata_locale == "ja_jp"

    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )
    page.reset_defaults()
    assert page.startup_mode_input.currentData() == AppSettings().startup_mode.value
    assert page.metadata_locale_input.currentData() == AppSettings().provider.metadata_locale
    assert load_settings(config_path) == saved

    page.save_settings()
    assert load_settings(config_path).startup_mode is AppSettings().startup_mode
    page.close()


def test_tag_limit_save_and_reset_keep_the_original_contract(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_path = tmp_path / "config.toml"
    page = _page(tmp_path)
    QTest.mouseClick(page.max_tags_input, Qt.MouseButton.LeftButton)
    QTest.keyClick(page.max_tags_input, Qt.Key.Key_Up)
    assert page.max_tags_input.value() == 1
    page.max_tags_input.setValue(42)
    page.save_settings()
    assert load_settings(config_path).max_tags == 42

    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )
    page.reset_defaults()
    assert page.max_tags_input.value() == AppSettings().max_tags
    assert load_settings(config_path).max_tags == 42
    page.save_settings()
    assert load_settings(config_path).max_tags == AppSettings().max_tags
    page.close()


@pytest.mark.parametrize(
    "upper,pressed", [(True, False), (False, False), (True, True), (False, True)]
)
@pytest.mark.parametrize("value,enabled", [(42, True), (0, True), (100, True), (0, False)])
def test_stepper_feedback_preserves_the_rendered_outer_border(
    qapp: QApplication, tmp_path: Path, upper: bool, pressed: bool, value: int, enabled: bool
) -> None:
    host = QWidget()
    host.setStyleSheet(light_stylesheet())
    layout = QVBoxLayout(host)
    page = _page(tmp_path)
    layout.addWidget(page)
    host.resize(960, 640)
    host.show()
    host.activateWindow()
    spin = page.max_tags_input
    scroll = page.findChild(QScrollArea)
    assert scroll is not None
    scroll.ensureWidgetVisible(spin)
    spin.setValue(value)
    spin.setEnabled(enabled)
    spin.setFocus(Qt.FocusReason.TabFocusReason)
    QTest.mouseMove(host, QPoint(1, 1))
    QTest.qWait(30)
    before = spin.grab().toImage()
    option = QStyleOptionSpinBox()
    spin.initStyleOption(option)
    control = QStyle.SubControl.SC_SpinBoxUp if upper else QStyle.SubControl.SC_SpinBoxDown
    target = spin.style().subControlRect(QStyle.ComplexControl.CC_SpinBox, option, control, spin)
    try:
        QTest.mouseMove(spin, target.center())
        QTest.qWait(30)
        if pressed:
            QTest.mousePress(spin, Qt.MouseButton.LeftButton, pos=target.center())
        after = spin.grab().toImage()
        # Compare only the exterior frame, not text, chevrons, or feedback pixels.
        interior = QPainterPath()
        interior.addRoundedRect(
            QRectF(spin.rect()).adjusted(2, 2, -2, -2),
            Shape.CONTROL_RADIUS - 2,
            Shape.CONTROL_RADIUS - 2,
        )
        dpr = before.devicePixelRatio()
        for x in range(before.width()):
            for y in range(before.height()):
                if not interior.contains(QPointF((x + 0.5) / dpr, (y + 0.5) / dpr)):
                    assert before.pixel(x, y) == after.pixel(x, y), (x, y, upper, pressed)
        assert target.width() >= 22
        assert target.height() >= 14
        # Qt includes the unpainted subcontrol margin in its mouse hit rectangle.
        assert spin.rect().contains(target)
        if not pressed:
            assert spin.value() == value
        if value == 0:
            assert spin.specialValueText() == "不限"
    finally:
        if pressed:
            QTest.mouseRelease(spin, Qt.MouseButton.LeftButton, pos=target.center())
        host.close()
