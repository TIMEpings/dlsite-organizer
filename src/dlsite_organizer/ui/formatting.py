"""Formatting shared across desktop views."""

from datetime import UTC, datetime, tzinfo
from math import ceil

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontMetrics, QFontMetricsF

from dlsite_organizer.domain.work_code import extract_work_codes


def local_datetime(value: datetime, local_timezone: tzinfo | None = None) -> datetime:
    """Journal timestamps from older SQLite databases are naive UTC."""
    timestamp = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return (
        timestamp.astimezone(local_timezone)
        if local_timezone is not None
        else timestamp.astimezone()
    )


def local_wall_time(value: datetime, local_timezone: tzinfo | None = None) -> str:
    local = local_datetime(value, local_timezone)
    return f"{local:%Y-%m-%d %H:%M:%S}"


def batch_title(name: str, count: int) -> str:
    """Identify a batch by a folder involved in the operation."""
    return f"{name} 等 {count} 项" if count > 1 else name


def elided_folder_name(name: str, metrics: QFontMetrics | QFontMetricsF, width: int) -> str:
    """Keep both ends when possible, but prefer a complete work number."""
    shown = metrics.elidedText(name, Qt.TextElideMode.ElideMiddle, width)
    if shown == name:
        return shown
    codes = extract_work_codes(name)
    if not codes or codes[0] in shown.upper():
        return shown
    code = codes[0]
    # With the default [code][maker]title layout keep the end of the title
    # as well. Otherwise titles by the same maker can look identical.
    for start in (code, f"[{code}]"):
        prefix, rest = name[:len(start)], name[len(start):]
        if prefix.upper() == start:
            room = width - ceil(metrics.horizontalAdvance(prefix))
            tail = metrics.elidedText(rest, Qt.TextElideMode.ElideLeft, max(0, room))
            if tail:
                return prefix + tail
    for mode in (Qt.TextElideMode.ElideRight, Qt.TextElideMode.ElideLeft):
        candidate = metrics.elidedText(name, mode, width)
        if code in candidate.upper():
            return candidate
    return shown
