"""Small shared spacing, shape, typography, and color-role tokens."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Spacing:
    """Logical pixel spacing used by the application shell."""

    XS = 4
    SM = 8
    MD = 12
    LG = 16
    XL = 24
    XXL = 32


class Shape:
    """Shared corner radii."""

    CONTROL_RADIUS = 7
    SOFT_RADIUS = 8
    PANEL_RADIUS = 10
    SCROLLBAR_RADIUS = 4


class Geometry:
    """Shared control and navigation dimensions in logical pixels."""

    CONTROL_HEIGHT = 36
    NAVIGATION_ITEM_HEIGHT = 42
    SIDEBAR_WIDTH = 184
    SIDEBAR_RAIL_WIDTH = 72
    TITLE_BAR_HEIGHT = 40
    CAPTION_WIDTH = 46
    PAGE_HEADER_HEIGHT = 36
    COMPACT_PAGE_HEIGHT = 680
    SHORT_PAGE_HEIGHT = 600


class FontRole(StrEnum):
    PAGE_TITLE = "page_title"
    PAGE_DESCRIPTION = "page_description"
    SECTION_TITLE = "section_title"
    BODY = "body"
    BODY_STRONG = "body_strong"
    SECONDARY = "secondary"
    CAPTION = "caption"
    TABLE = "table"
    STATUS = "status"


class ButtonRole(StrEnum):
    """Presentation-only hierarchy for shared push button styling."""

    PRIMARY = "primary"
    SECONDARY = "secondary"
    QUIET = "quiet"
    DANGER = "danger"


@dataclass(frozen=True, slots=True)
class FontSpec:
    point_size: float
    weight: int = 400


FONT_ROLES: dict[FontRole, FontSpec] = {
    FontRole.PAGE_TITLE: FontSpec(18, 600),
    FontRole.PAGE_DESCRIPTION: FontSpec(9.5),
    FontRole.SECTION_TITLE: FontSpec(11, 600),
    FontRole.BODY: FontSpec(10.5),
    FontRole.BODY_STRONG: FontSpec(10.5, 600),
    FontRole.SECONDARY: FontSpec(9.5),
    FontRole.CAPTION: FontSpec(9),
    FontRole.TABLE: FontSpec(10),
    FontRole.STATUS: FontSpec(9.5),
}


@dataclass(frozen=True, slots=True)
class SemanticColors:
    background: str
    surface: str
    surface_secondary: str
    alternate_row: str
    sidebar: str
    sidebar_hover: str
    navigation_active: str
    navigation_background: str
    preview: str
    preview_border: str
    border: str
    border_strong: str
    text_primary: str
    text_secondary: str
    text_muted: str
    accent: str
    accent_hover: str
    accent_pressed: str
    selection: str
    focus: str
    success: str
    warning: str
    error: str
    blocked: str
    stale: str


class Artwork:
    """Decorative colors from 收仓's coat and stack of folders."""

    GOLD = "#FFAD18"
    LIGHT_GOLD = "#FFD577"
    TEAL = "#12A79A"
    BLUE = "#3B84E4"
    LIGHT_BLUE = "#9DBFE4"
    PALE_BLUE = "#D2E5FA"


LIGHT_COLORS = SemanticColors(
    background="#F4F8FB",
    surface="#FFFFFF",
    surface_secondary="#ECF3F8",
    alternate_row="#F7FAFD",
    sidebar="#FFFFFF",
    sidebar_hover="#EFF7F8",
    navigation_active="#006864",
    navigation_background="#DDF4F1",
    preview="#FFF6E1",
    preview_border="#F3DCA9",
    border="#D9E5EF",
    border_strong="#BBCFDF",
    text_primary="#162B47",
    text_secondary="#465E76",
    text_muted="#5A6D82",
    accent="#104CBA",
    accent_hover="#0D40A2",
    accent_pressed="#103681",
    selection="#E3EFFD",
    focus="#088D82",
    success="#116D4E",
    warning="#905004",
    error="#AE3445",
    blocked="#9D2B3F",
    stale="#814A09",
)
