"""Formatting shared across desktop views."""

from datetime import UTC, datetime, tzinfo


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
