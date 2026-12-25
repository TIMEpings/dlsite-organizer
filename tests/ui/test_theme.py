from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QHelpEvent, QPalette
from PySide6.QtWidgets import QApplication, QPushButton, QToolTip

from dlsite_organizer.ui.theme.palette import create_light_palette
from dlsite_organizer.ui.theme.stylesheet import light_stylesheet
from dlsite_organizer.ui.theme.tokens import (
    FONT_ROLES,
    LIGHT_COLORS,
    FontRole,
)


def test_light_theme_has_readable_text_and_action_contrast() -> None:
    def luminance(color: str) -> float:
        channels = [int(color[i:i+2], 16) / 255 for i in (1, 3, 5)]
        linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055)**2.4 for c in channels]
        return sum(c * w for c, w in zip(linear, (0.2126, 0.7152, 0.0722), strict=True))

    colors = LIGHT_COLORS
    for text in (colors.text_primary, colors.text_secondary, colors.text_muted, colors.accent,
                 colors.navigation_active, colors.success, colors.error, colors.warning):
        for canvas in (colors.background, colors.surface, colors.selection,
                       colors.navigation_background, colors.preview):
            assert (luminance(canvas) + 0.05) / (luminance(text) + 0.05) >= 4.5, (text, canvas)


def test_light_palette_sets_selection_disabled_and_surface_roles() -> None:
    palette = create_light_palette()

    assert palette.color(QPalette.ColorRole.Window).name().upper() == LIGHT_COLORS.background
    assert palette.color(QPalette.ColorRole.Base).name().upper() == LIGHT_COLORS.surface
    assert palette.color(QPalette.ColorRole.Highlight).name().upper() == LIGHT_COLORS.selection
    assert (
        palette.color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text).name().upper()
        == LIGHT_COLORS.text_muted
    )


def test_shared_styles_keep_keyboard_focus_visible() -> None:
    stylesheet = light_stylesheet().lower()

    assert "qpushbutton:focus" in stylesheet
    assert "qlineedit:focus" in stylesheet
    assert "#navigationlist::item:hover" in stylesheet
    assert "outline: 0" not in stylesheet


def test_light_theme_can_be_applied_to_an_offscreen_application(qapp: QApplication) -> None:
    from dlsite_organizer.ui.theme.palette import apply_light_theme

    apply_light_theme(qapp)

    assert qapp.palette().color(QPalette.ColorRole.Window).name().upper() == LIGHT_COLORS.background
    assert qapp.font().pointSizeF() == FONT_ROLES[FontRole.BODY].point_size


def test_first_tooltip_is_visible_without_another_mouse_event(qapp: QApplication) -> None:
    from dlsite_organizer.ui.theme import apply_light_theme

    effects = qapp.isEffectEnabled(Qt.UIEffect.UI_General)
    qapp.setEffectEnabled(Qt.UIEffect.UI_General, True)
    qapp.setEffectEnabled(Qt.UIEffect.UI_FadeTooltip, True)
    apply_light_theme(qapp)
    button = QPushButton("设置")
    button.setStyleSheet(light_stylesheet())
    button.setToolTip("保存设置 (Ctrl+S)")
    button.show()
    try:
        qapp.processEvents()
        pos = button.rect().center()
        event = QHelpEvent(QEvent.Type.ToolTip, pos, button.mapToGlobal(pos))
        qapp.sendEvent(button, event)
        qapp.processEvents()
        assert QToolTip.isVisible() and QToolTip.text() == button.toolTip()
        tip = next(
            widget for widget in qapp.topLevelWidgets()
            if widget.windowType() == Qt.WindowType.ToolTip and widget.isVisible()
        )
        assert tip.windowOpacity() == 1
    finally:
        qapp.setEffectEnabled(Qt.UIEffect.UI_General, effects)
        QToolTip.hideText()
        button.close()


def test_long_path_tooltips_fit_without_changing_the_path(qapp: QApplication) -> None:
    from dlsite_organizer.ui.widgets.drop_zone import DirectoryDropZone, RecentOperationList
    from dlsite_organizer.ui.widgets.path_display import PathDisplay

    path = "H:\\ready\\[RJ01142500]🐹" + "longname" * 28 + "期限特典"
    display = PathDisplay()
    display.set_path(path)
    zone = DirectoryDropZone()
    operations = RecentOperationList(zone)
    outcome = f"已恢复\n{path}"
    item = operations.add_full_text(outcome)
    display.show()
    zone.show()
    try:
        qapp.processEvents()
        for widget, pos, original in (
            (display.path_input, display.path_input.rect().center(), path),
            (operations.viewport(), operations.visualItemRect(item).center(), outcome),
        ):
            event = QHelpEvent(QEvent.Type.ToolTip, pos, widget.mapToGlobal(pos))
            qapp.sendEvent(widget, event)
            qapp.processEvents()
            tip = next(
                w for w in qapp.topLevelWidgets()
                if w.windowType() == Qt.WindowType.ToolTip and w.isVisible()
            )
            assert QToolTip.text().replace("\n", "") == original.replace("\n", "")
            assert QToolTip.text().count("\n") > original.count("\n")
            assert tip.width() <= widget.screen().availableGeometry().width()
            QToolTip.hideText()
        assert display.text() == display.path_input.toolTip() == path
        assert item.toolTip() == item.data(Qt.ItemDataRole.UserRole) == outcome
    finally:
        QToolTip.hideText()
        display.close()
        zone.close()
