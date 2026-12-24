"""Shared path comparisons and fresh preconditions for rename and undo."""

from __future__ import annotations

import ntpath
import os
import stat
from pathlib import Path

DirectoryIdentity = tuple[int, int, int | None]


class RenamePreconditionError(RuntimeError):
    """An operation is ineligible before the filesystem mutation."""


def absolute_path(path: Path | str) -> Path:
    return Path(path).expanduser().absolute()


def normalized_path_identity(path: Path | str) -> str:
    """Compare local selections case-insensitively, including Windows short names."""
    try:
        value = str(Path(path).resolve(strict=False))
    except OSError:
        value = str(path)
    return ntpath.normcase(value)


def is_link_like(metadata: os.stat_result) -> bool:
    """Classify metadata obtained without following links, including Windows junctions."""
    return stat.S_ISLNK(metadata.st_mode) or bool(
        getattr(metadata, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def path_key(path: Path, case_insensitive: bool) -> str:
    # Windows may present the same directory as an 8.3 short path or a long
    # path.  Resolve only for comparison; filesystem checks and mutations keep
    # the original absolute path so symlink/junction validation is preserved.
    value = ntpath.normpath(str(path.resolve(strict=False)))
    return value.casefold() if case_insensitive else value


def _link_like(path: Path, role: str) -> bool:
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(path, 'is_junction', None)
        return bool(is_junction is not None and is_junction())
    except OSError as exc:
        raise RenamePreconditionError(f"无法安全检查{role}。") from exc


def directory_identity(path: Path, role: str) -> DirectoryIdentity:
    """Inspect the entry without following links; retain only stable metadata."""
    if _link_like(path, role):
        raise RenamePreconditionError(f'{role}是符号链接或目录联接。')
    try:
        metadata = path.lstat()
    except FileNotFoundError as exc:
        raise RenamePreconditionError(f'{role}已不存在。') from exc
    if is_link_like(metadata):
        raise RenamePreconditionError(f'{role}是重解析点，无法直接重命名。')
    if not stat.S_ISDIR(metadata.st_mode):
        raise RenamePreconditionError(f'{role}不再是目录。')
    if not metadata.st_ino:
        raise RenamePreconditionError(f'无法取得目录身份（{role}）。')
    # Path.lstat (unlike cached DirEntry.stat on Windows) exposes the file index.
    # Birth time, when available, reduces file-index reuse ambiguity. Do not use
    # mtime/ctime: normal child mutations may change them during a multi-op undo.
    return metadata.st_dev, metadata.st_ino, getattr(metadata, 'st_birthtime_ns', None)


def entry_exists(root: Path, path: Path, case_insensitive: bool) -> bool:
    """Check an occupied destination, including case aliases and reparse targets.

    Re-enumerate on every call. Ordinary children have the same resolved parent,
    so comparing their names suffices. Resolve links separately, including links
    that would start pointing to the destination after the rename.
    """
    if os.path.lexists(path):
        return True
    try:
        name = path.name.casefold() if case_insensitive else path.name
        destination = None
        with os.scandir(root) as children:
            for child in children:
                if (child.name.casefold() if case_insensitive else child.name) == name:
                    return True
                if child.is_symlink() or (
                    os.name == "nt"
                    and child.stat(follow_symlinks=False).st_file_attributes
                    & stat.FILE_ATTRIBUTE_REPARSE_POINT
                ):
                    if destination is None:
                        destination = path_key(path, case_insensitive)
                    if path_key(Path(child.path), case_insensitive) == destination:
                        return True
    except (OSError, RuntimeError):
        return True
    return False
