"""Opt-in fixtures for UI tests that measure rendered layouts."""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication


@pytest.fixture
def geometry_font_environment(qapp: QApplication) -> Iterator[None]:
    """Give offscreen Qt the installed fonts used by the Windows application."""
    original_font = qapp.font()
    registered_ids: list[int] = []
    try:
        if qapp.platformName().casefold() == "offscreen":
            font_directory = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
            font_files = (
                (font_directory / "segoeui.ttf", "Segoe UI"),
                (font_directory / "segoeuib.ttf", "Segoe UI"),
                (font_directory / "msyh.ttc", "Microsoft YaHei"),
            )
            for path, family in font_files:
                assert path.is_file(), f"Required installed system font is unavailable: {path}"
                font_id = QFontDatabase.addApplicationFont(str(path))
                assert font_id >= 0, f"Qt could not register installed system font: {path}"
                registered_ids.append(font_id)
                assert family in QFontDatabase.applicationFontFamilies(font_id)

        families = set(QFontDatabase.families())
        assert "Segoe UI" in families, "Segoe UI must be available in the geometry font environment"
        assert "Microsoft YaHei" in families, (
            "Microsoft YaHei must be available in the geometry font environment"
        )
        yield
    finally:
        qapp.setFont(original_font)
        for font_id in reversed(registered_ids):
            assert QFontDatabase.removeApplicationFont(font_id)
