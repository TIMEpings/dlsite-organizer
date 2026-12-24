"""Interpret folders dropped on the organizer or sent for quick renaming."""

from __future__ import annotations

import stat
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from dlsite_organizer.domain.quick_rename import (
    MAX_QUICK_RENAME_ITEMS,
    quick_rename_batch_limit_message,
)
from dlsite_organizer.domain.work_code import extract_work_codes
from dlsite_organizer.services.rename_paths import (
    absolute_path,
    is_link_like,
    normalized_path_identity,
)


class DropInputError(ValueError):
    """A folder selection cannot be used as a rename batch."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.user_message = message


@dataclass(frozen=True, slots=True)
class DroppedDirectorySelection:
    """A validated root and, optionally, explicitly selected direct children."""

    root_path: Path
    selected_paths: tuple[Path, ...] | None
    work_codes: tuple[str, ...] = ()

    @property
    def is_selective(self) -> bool:
        return self.selected_paths is not None


class DropInputService:
    def validate_full_drop(self, paths: Sequence[Path | str]) -> DroppedDirectorySelection:
        """In full mode a single folder without a code selects the scan root."""
        return _selection(paths, allow_root=True)

    def validate_work_folders(self, paths: Sequence[Path | str]) -> DroppedDirectorySelection:
        """Quick rename always operates on the selection itself."""
        return _selection(paths, allow_root=False)


def _selection(paths: Sequence[Path | str], *, allow_root: bool) -> DroppedDirectorySelection:
    if len(paths) > MAX_QUICK_RENAME_ITEMS:
        raise DropInputError(quick_rename_batch_limit_message())

    selected = tuple(absolute_path(path) for path in paths)
    if not selected:
        raise DropInputError("请至少拖入一个作品文件夹。")
    root = selected[0].parent
    codes: list[str] = []
    seen: set[str] = set()
    for path in selected:
        _validate_directory(path)
        found = extract_work_codes(path.name)
        if not found:
            if allow_root and len(selected) == 1:
                return DroppedDirectorySelection(root_path=path, selected_paths=None)
            raise DropInputError(f"“{path.name}”不包含作品编号。")
        if len(found) > 1:
            raise DropInputError(f"“{path.name}”含多个不同作品编号，请保留一个。")
        if len(selected) > 1:
            key = normalized_path_identity(path)
            if key in seen:
                raise DropInputError(f"重复选择了“{path.name}”。")
            seen.add(key)
        codes.append(found[0])

    # Validate each spelling before resolving aliases for comparison.
    parents = tuple(dict.fromkeys(str(path.parent) for path in selected))
    for parent in parents:
        _validate_directory(Path(parent))
    if len(parents) > 1 and len({normalized_path_identity(p) for p in parents}) > 1:
        raise DropInputError("请选择同一父目录下的文件夹。")
    return DroppedDirectorySelection(root, selected, tuple(codes))


def _validate_directory(path: Path) -> None:
    name = path.name or str(path)
    try:
        info = path.lstat()
    except (FileNotFoundError, NotADirectoryError) as exc:
        raise DropInputError(f"找不到文件夹“{name}”。") from exc
    except (OSError, ValueError) as exc:
        raise DropInputError(f"无法读取“{name}”，请检查访问权限。") from exc
    if is_link_like(info):
        raise DropInputError(f"“{name}”是链接或重解析点，请选择原文件夹。")
    if not stat.S_ISDIR(info.st_mode):
        raise DropInputError(f"“{name}”不是文件夹。")
