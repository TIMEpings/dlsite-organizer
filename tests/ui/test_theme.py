from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication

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
    for text in (colors.text_primary, colors.text_secondary, colors.accent,
                 colors.success, colors.error, colors.warning):
        for canvas in (colors.background, colors.surface, colors.selection):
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
