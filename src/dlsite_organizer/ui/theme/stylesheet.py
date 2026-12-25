"""Shared desktop colors, typography and interaction states."""

from __future__ import annotations

from PySide6.QtWidgets import QPushButton

from dlsite_organizer.ui.theme.tokens import (
    FONT_ROLES,
    LIGHT_COLORS,
    ButtonRole,
    FontRole,
    Geometry,
    Shape,
    Spacing,
)


def set_button_role(
    button: QPushButton, role: ButtonRole, *, native_focus: bool = False
) -> None:
    """Apply the role and its keyboard focus border as a single style change."""
    button.setProperty("customFocusBorder", None if native_focus else True)
    button.setProperty("visualRole", role.value)
    style = button.style()
    style.unpolish(button)
    style.polish(button)


def light_stylesheet() -> str:
    """Return shared shell and control styles while leaving native behavior intact."""
    colors = LIGHT_COLORS
    page_title = FONT_ROLES[FontRole.PAGE_TITLE]
    page_description = FONT_ROLES[FontRole.PAGE_DESCRIPTION]
    section_title = FONT_ROLES[FontRole.SECTION_TITLE]

    return f"""
QToolTip {{
  background: {colors.text_primary};
  color: {colors.surface};
  padding: 5px 8px;
  border: 0;
}}
QMessageBox QLabel#qt_msgbox_label {{
  color: {colors.text_primary};
  font-size: 11pt;
  font-weight: 600;
}}
QMenu {{
  background: {colors.surface};
  border: 1px solid {colors.border};
  padding: 4px;
}}
QMenu::item {{ border-radius: 5px; padding: 6px 18px; }}
QMenu::item:selected {{ color: {colors.accent}; background: {colors.selection}; }}
QMenu::separator {{ height: 1px; background: {colors.border}; margin: 4px; }}
QMainWindow, QStackedWidget {{ background: {colors.background}; }}
#navigation {{
  background: {colors.sidebar};
  border-right: 1px solid {colors.border};
}}
#windowTitle {{ color: {colors.text_primary}; font-size: 10.5pt; font-weight: 600; }}
#systemMenuIcon {{ background: transparent; border: 0; padding: 0; }}
#systemMenuIcon:hover {{ background: {colors.surface_secondary}; }}
#navigationList {{ background: transparent; border: 0; font-size: 11pt; }}
#navigationList::item {{
  min-height: {Geometry.NAVIGATION_ITEM_HEIGHT}px;
  border-radius: {Shape.SOFT_RADIUS}px;
  padding: 0 {Spacing.MD}px;
  color: {colors.text_secondary};
}}
#navigationList::item:hover {{ background: {colors.sidebar_hover}; color: {colors.text_primary}; }}
#navigationList::item:selected {{
  background: {colors.navigation_background};
  color: {colors.navigation_active};
  font-weight: 600;
}}
#settingsButton, #aboutButton, #modeButton {{
  font-size: 11pt;
  min-height: {Geometry.NAVIGATION_ITEM_HEIGHT - 2}px;
  border-radius: {Shape.SOFT_RADIUS}px;
  padding: 0 {Spacing.MD + 2}px;
  text-align: left;
}}
#settingsButton, #aboutButton {{
  color: {colors.text_secondary};
  background: transparent;
  border: 1px solid transparent;
}}
#settingsButton:hover, #aboutButton:hover {{
  color: {colors.text_primary};
  background: {colors.sidebar_hover};
}}
#settingsButton:checked, #aboutButton:checked {{
  color: {colors.navigation_active};
  background: {colors.navigation_background};
  font-weight: 600;
}}
#settingsButton:focus, #aboutButton:focus, #modeButton:focus,
QPushButton:focus, QLineEdit:focus, QComboBox:focus,
QSpinBox:focus, QDoubleSpinBox:focus, QPlainTextEdit:focus, QTextEdit:focus {{
  border: 1px solid {colors.focus};
}}
#modeButton {{
  color: {colors.text_secondary};
  background: {colors.surface};
  border: 1px solid {colors.border};
}}
#modeButton:hover {{ color: {colors.accent}; background: {colors.selection}; }}
#modeButton:pressed {{ background: {colors.surface_secondary}; }}
#pageTitle {{
  color: {colors.text_primary};
  font-size: {page_title.point_size}pt;
  font-weight: {page_title.weight};
}}
#pageDescription {{
  color: {colors.text_secondary};
  font-size: {page_description.point_size}pt;
  font-weight: {page_description.weight};
}}
#sectionLabel {{
  color: {colors.text_primary};
  font-size: {section_title.point_size}pt;
  font-weight: {section_title.weight};
}}
#aboutHero {{
  background: qlineargradient(x1:0, y1:0, x2:1, y2:0.25,
    stop:0 {colors.preview}, stop:0.5 {colors.surface}, stop:1 {colors.navigation_background});
  border: 1px solid {colors.border};
  border-radius: {Shape.PANEL_RADIUS}px;
}}
#aboutVersion {{
  color: {colors.accent}; background: {colors.surface}; font-weight: 600;
  padding: 4px 9px; border-radius: 6px;
}}
#shortcutKey {{
  font-size: 9.5pt; font-weight: 600; background: {colors.background};
  border: 1px solid {colors.border}; border-radius: 5px; padding: 2px 7px;
}}
#aboutInfo, #shortcutLabel {{ color: {colors.text_secondary}; }}
#aboutHero QPushButton {{
  min-height: {Geometry.CONTROL_HEIGHT - 10}px; padding: 4px {Spacing.MD}px;
}}
#aboutLicenses QPushButton[visualRole="quiet"] {{
  color: {colors.accent}; padding: 0 8px;
}}
#resultCard, #relationCard, #bonusCard, #renameHistoryMaster, #aboutSection, #aboutLicenses {{
  background: {colors.surface};
  border: 1px solid {colors.border};
  border-radius: {Shape.PANEL_RADIUS}px;
}}
#historyHeading {{ color: {colors.text_primary}; font-size: 13pt; font-weight: 600; }}
#renameHistorySplitter::handle {{ background: transparent; }}
#renameHistorySplitter::handle:hover {{
  background: {colors.border_strong};
  margin: 8px 5px;
}}
#renameHistoryOperations {{
  background: {colors.surface};
  border: 1px solid {colors.border};
  border-radius: {Shape.CONTROL_RADIUS}px;
}}
#renameHistoryOperations QHeaderView::section {{
  color: {colors.text_secondary};
  background: {colors.surface_secondary};
  border: none;
  border-bottom: 1px solid {colors.border};
  padding: 6px 0 6px 8px;
  font-size: 9.5pt;
  font-weight: 600;
}}
#renameHistoryDetailScroll QPushButton[visualRole="quiet"] {{
  min-height: 26px;
  padding: 0 8px;
  color: {colors.accent};
}}
#renameHistoryDetailScroll QPushButton[visualRole="quiet"]:disabled {{
  color: {colors.text_muted};
}}
#lookupIdentity QLabel#lookupFactCaption {{ color: {colors.text_secondary}; }}
#lookupIdentity QLabel, #lookupIdentity QTextBrowser, QTextBrowser#lookupFormattedName {{
  font-size: 10.5pt;
}}
#translationEditions, #translationAttribution {{ font-size: 10.5pt; }}
#translationAttribution, #translationEvidence {{ color: {colors.text_secondary}; }}
#lookupIdentity QTextBrowser#lookupTitle {{ font-size: 14.5pt; font-weight: 600; }}
QSlider#lookupBonusRange {{ min-height: 22px; border: 1px solid transparent; }}
QSlider#lookupBonusRange:focus {{ border: 1px solid {colors.focus}; border-radius: 5px; }}
QSlider#lookupBonusRange::groove:horizontal {{
  background: {colors.border};
  height: 5px;
  border-radius: 2px;
}}
QSlider#lookupBonusRange::sub-page:horizontal {{
  background: {colors.navigation_active};
  border-radius: 2px;
}}
QSlider#lookupBonusRange::handle:horizontal {{
  background: {colors.surface};
  border: 3px solid {colors.navigation_active};
  width: 10px;
  margin: -6px 0;
  border-radius: 8px;
}}
QSlider#lookupBonusRange::handle:horizontal:hover {{ border-color: {colors.accent_hover}; }}
QSlider#lookupBonusRange::handle:horizontal:disabled {{ border-color: {colors.text_muted}; }}
QToolButton#organizerDetailLookup {{
  color: {colors.accent};
  border: 1px solid transparent;
  border-radius: {Shape.CONTROL_RADIUS}px;
  padding: 3px 6px;
}}
QToolButton#organizerDetailLookup:hover {{ background: {colors.surface_secondary}; }}
QToolButton#organizerDetailLookup:pressed {{ background: {colors.selection}; }}
QToolButton#organizerDetailLookup:focus {{ border-color: {colors.focus}; }}
#lookupSecondaryText {{
  color: {colors.text_secondary};
}}
#lookupFreshness {{
  padding: 4px 10px;
  color: {colors.text_secondary};
  background: {colors.surface};
  border: 1px solid {colors.border};
  border-radius: 12px;
  font-size: 9.5pt;
}}
#lookupFreshness[state="success"] {{
  color: {colors.navigation_active};
  background: {colors.navigation_background};
  border-color: transparent;
}}
#lookupFreshness[state="stale"] {{
  color: {colors.stale};
  background: {colors.preview};
  border-color: {colors.preview_border};
}}
#bonusReviewRow {{
  background: {colors.background};
  border-radius: {Shape.SOFT_RADIUS}px;
}}
#bonusDecision {{
  font-size: 9.5pt;
  color: {colors.text_secondary};
}}
#bonusDecision[tone="matched"] {{ color: {colors.success}; }}
#bonusDecision[tone="pending"] {{ color: {colors.warning}; }}
QTextBrowser#lookupCampaignTitle, QTextBrowser#bonusReviewTitle {{
  border: 1px solid transparent;
  border-radius: {Shape.SOFT_RADIUS}px;
}}
#lookupCampaignTitle:hover {{ background: {colors.surface_secondary}; }}
#lookupCampaignTitle:focus, #bonusReviewTitle:focus {{ border-color: {colors.focus}; }}
#lookupDisclosure {{
  background: transparent;
  color: {colors.text_secondary};
  border: 1px solid transparent;
  border-radius: {Shape.CONTROL_RADIUS}px;
  padding: {Spacing.XS}px;
}}
#lookupDisclosure:hover {{ background: {colors.surface_secondary}; }}
#lookupDisclosure:pressed {{ background: {colors.selection}; }}
#lookupDisclosure:focus {{ border-color: {colors.focus}; }}
#lookupDisclosure:disabled {{ color: {colors.text_muted}; }}
#coverPlaceholder {{
  background: {colors.surface_secondary};
  border: 1px solid {colors.border};
  border-radius: {Shape.CONTROL_RADIUS}px;
  color: {colors.text_muted};
}}
QTabBar#settingsTabs::tab {{
  padding: 7px 17px;
  background: transparent;
  color: {colors.text_secondary};
  border: 1px solid transparent;
  border-radius: {Shape.CONTROL_RADIUS}px;
  margin-right: 5px;
}}
QTabBar#settingsTabs::tab:hover {{ background: {colors.surface}; }}
QTabBar#settingsTabs::tab:selected {{
  color: {colors.navigation_active};
  font-weight: 600;
  background: {colors.navigation_background};
}}
QTabBar#settingsTabs:focus::tab:selected {{ border-color: {colors.focus}; }}
QPushButton#templateVariableButton {{
  color: {colors.text_secondary};
  background: {colors.surface_secondary};
  padding: 0 8px;
  border: 1px solid transparent;
  min-height: 28px;
  font-size: 9.5pt;
}}
QPushButton#templateVariableButton:hover, QPushButton#templateVariableButton:focus {{
  color: {colors.accent};
  border-color: {colors.focus};
  background: {colors.selection};
}}
QPushButton#templateVariableButton:pressed {{ background: {colors.border_strong}; }}
#namePreview {{
  background: {colors.preview};
  border: 1px solid {colors.preview_border};
  border-radius: {Shape.CONTROL_RADIUS}px;
}}
QTextEdit[wrapText="true"] {{
  border: 0;
  border-radius: 0;
  padding: 0;
  min-height: 0;
  background: transparent;
}}
QTextBrowser#lookupFormattedName {{
  background: {colors.preview};
  border: 1px solid {colors.preview_border};
  border-radius: {Shape.CONTROL_RADIUS}px;
  padding: 9px 0 9px 12px;
}}
QTextBrowser#lookupFormattedName:hover {{ background: {colors.selection}; }}
QTextBrowser#lookupFormattedName:focus {{ border-color: {colors.focus}; }}
QTextBrowser#lookupFormattedName:focus:hover {{ background: {colors.surface_secondary}; }}
#settingsPreviewLabel {{ color: {colors.text_primary}; font-weight: 600; }}
#settingsErrorLabel {{ color: {colors.error}; }}
#explorerRegistrationStatus {{
  background: {colors.surface_secondary};
  border-radius: 11px;
  color: {colors.text_secondary};
  padding: 3px 9px;
  font-size: 9pt;
}}
#explorerRegistrationStatus[state="success"] {{ color: {colors.success}; background: #E1F7EE; }}
#explorerRegistrationStatus[state="error"] {{ color: {colors.error}; background: #FBE8EB; }}
#explorerRegistrationPath, #pathLabel {{ color: {colors.text_secondary}; }}
QScrollArea {{ border: 0; background: transparent; }}
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
  background: {colors.surface};
  border: 1px solid {colors.border_strong};
  border-radius: {Shape.CONTROL_RADIUS}px;
  padding: 0 10px;
  min-height: {Geometry.CONTROL_HEIGHT - 2}px;
  selection-background-color: {colors.accent};
  selection-color: {colors.surface};
}}
QLineEdit:read-only {{ background: {colors.surface_secondary}; }}
QLineEdit:hover:enabled:!focus {{ border-color: {colors.text_muted}; }}
QLineEdit:disabled {{ background: {colors.surface_secondary}; color: {colors.text_muted}; }}
QPushButton {{
  min-height: {Geometry.CONTROL_HEIGHT - 2}px;
  background: {colors.surface};
  border: 1px solid {colors.border};
  border-radius: {Shape.CONTROL_RADIUS}px;
  padding: 0 {Spacing.MD}px;
}}
QPushButton:hover {{ background: {colors.surface_secondary}; }}
QPushButton:pressed {{ background: {colors.selection}; }}
QPushButton:disabled {{ color: {colors.text_muted}; background: {colors.surface_secondary}; }}
QPushButton[visualRole="primary"], #primaryButton {{
  background: {colors.accent};
  color: {colors.surface};
  border: 1px solid {colors.accent};
  font-weight: 600;
}}
QPushButton[visualRole="primary"]:hover, #primaryButton:hover {{
  background: {colors.accent_hover};
  border-color: {colors.accent_hover};
}}
QPushButton[visualRole="primary"]:pressed, #primaryButton:pressed {{
  background: {colors.accent_pressed};
  border-color: {colors.accent_pressed};
}}
QPushButton[visualRole="primary"]:focus, #primaryButton:focus {{
  border: 1px solid {colors.focus};
}}
QPushButton[visualRole="primary"]:disabled, #primaryButton:disabled {{
  background: {colors.surface_secondary};
  color: {colors.text_muted};
  border-color: {colors.border};
}}
QPushButton[visualRole="secondary"] {{
  background: {colors.surface};
  color: {colors.text_primary};
  border: 1px solid {colors.border};
}}
QPushButton[visualRole="secondary"]:hover {{
  background: {colors.surface_secondary};
  border-color: {colors.border_strong};
}}
QPushButton[visualRole="secondary"]:pressed {{
  background: {colors.selection};
}}
QPushButton[visualRole="secondary"]:focus {{ border-color: {colors.focus}; }}
QPushButton#lookupHistoryButton {{ padding: 0; }}
QPushButton[visualRole="secondary"]:disabled {{
  color: {colors.text_muted};
  background: {colors.surface_secondary};
  border-color: {colors.border};
}}
QPushButton[visualRole="quiet"] {{
  background: transparent;
  color: {colors.text_secondary};
  border-color: transparent;
}}
QPushButton[visualRole="quiet"]:hover {{
  background: {colors.sidebar_hover};
  color: {colors.text_primary};
}}
QPushButton[visualRole="quiet"]:pressed {{ background: {colors.selection}; }}
QPushButton[visualRole="quiet"]:disabled {{
  color: {colors.text_muted};
  background: transparent;
  border-color: transparent;
}}
QPushButton[visualRole="quiet"][customFocusBorder="true"]:focus {{ border-color: {colors.focus}; }}
QPushButton[visualRole="danger"] {{
  background: {colors.surface};
  color: {colors.error};
  border: 1px solid {colors.border};
}}
QPushButton[visualRole="danger"]:hover {{
  background: {colors.surface_secondary};
  border-color: {colors.error};
}}
QPushButton[visualRole="danger"]:pressed {{ background: {colors.selection}; }}
QPushButton[visualRole="danger"]:focus {{ border: 1px solid {colors.focus}; }}
QPushButton[visualRole="danger"]:disabled {{
  color: {colors.text_muted};
  background: {colors.surface_secondary};
  border-color: {colors.border};
}}
QScrollBar:vertical {{
  width: 9px;
  margin: 0;
  border: 0;
  background: transparent;
}}
QScrollBar#reviewScrollBar:vertical {{ width: 16px; margin-left: 7px; }}
QScrollBar:horizontal {{
  height: 9px;
  margin: 0;
  border: 0;
  background: transparent;
}}
QScrollBar::handle:vertical {{
  min-height: 28px;
  margin: 0;
  border-radius: {Shape.SCROLLBAR_RADIUS}px;
  background: {colors.border_strong};
}}
QScrollBar::handle:horizontal {{
  min-width: 28px;
  margin: 0;
  border-radius: {Shape.SCROLLBAR_RADIUS}px;
  background: {colors.border_strong};
}}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{
  background: {colors.text_muted};
}}
QScrollBar::handle:vertical:pressed, QScrollBar::handle:horizontal:pressed {{
  background: {colors.accent};
}}
QScrollBar::add-line, QScrollBar::sub-line {{
  width: 0;
  height: 0;
  border: 0;
  background: transparent;
}}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
#quickFailureBar {{ background: {colors.surface}; border-top: 1px solid {colors.border}; }}
#statusLabel {{ color: {colors.text_secondary}; min-height: 22px; }}
#statusLabel[state="loading"] {{ color: {colors.accent}; }}
#statusLabel[state="success"] {{ color: {colors.success}; }}
#statusLabel[state="error"] {{ color: {colors.error}; }}
#statusLabel[state="warning"] {{ color: {colors.warning}; }}
#statusLabel[state="blocked"] {{ color: {colors.blocked}; }}
#statusLabel[state="stale"] {{ color: {colors.stale}; }}
#emptyTitle, #dropZoneTitle {{ color: {colors.text_primary}; font-size: 14pt; font-weight: 600; }}
#emptyCaption, #dropZoneDescription {{ color: {colors.text_secondary}; font-size: 10pt; }}
"""
