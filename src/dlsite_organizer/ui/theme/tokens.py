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
    sidebar: str
    sidebar_hover: str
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


LIGHT_COLORS = SemanticColors(
    background="#F6F7FB",
    surface="#FFFFFF",
    surface_secondary="#F0F2F8",
    sidebar="#FFFFFF",
    sidebar_hover="#F3F4FA",
    border="#E1E5F0",
    border_strong="#C9D0E2",
    text_primary="#1B2240",
    text_secondary="#53607B",
    text_muted="#6D7890",
    accent="#4A50CB",
    accent_hover="#3E42B8",
    accent_pressed="#34369F",
    selection="#EAEDFF",
    focus="#7178E9",
    success="#107653",
    warning="#92530E",
    error="#B63749",
    blocked="#9C2C43",
    stale="#85500F",
)
