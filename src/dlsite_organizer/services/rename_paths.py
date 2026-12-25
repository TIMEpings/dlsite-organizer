"""Shared path comparisons and fresh preconditions for rename and undo."""

from __future__ import annotations

import ntpath
import os
import stat
from collections import defaultdict
from collections.abc import Mapping
from pathlib import Path

from dlsite_organizer.domain.rename_execution import DirectoryIdentity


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


def _occupied_destinations(
    root: Path, paths: Mapping[int, Path], case_insensitive: bool,
) -> set[int]:
    """Read siblings once for these candidates. Never retain a listing across calls."""
    occupied: set[int] = set()
    names: dict[str, list[int]] = defaultdict(list)
    for index, path in paths.items():
        if os.path.lexists(path):  # Includes broken links and Windows short names.
            occupied.add(index)
        else:
            names[path.name.casefold() if case_insensitive else path.name].append(index)
    if not names:
        return occupied

    # A differently named link could become live after one of these moves.
    linked: set[str] = set()
    try:
        with os.scandir(root) as children:
            for child in children:
                name = child.name.casefold() if case_insensitive else child.name
                if name in names:
                    occupied.update(names[name])
                if child.is_symlink() or (
                    os.name == "nt"
                    and child.stat(follow_symlinks=False).st_file_attributes
                    & stat.FILE_ATTRIBUTE_REPARSE_POINT
                ):
                    linked.add(path_key(Path(child.path), case_insensitive))
        if linked:
            for index, path in paths.items():
                if index not in occupied and path_key(path, case_insensitive) in linked:
                    occupied.add(index)
    except (OSError, RuntimeError) as exc:
        raise RenamePreconditionError("无法检查目录内容，请检查访问权限。") from exc
    return occupied


def _occupied_message(path: Path) -> str:
    return f"名称“{path.name}”已被占用，禁止覆盖。"


def check_destination(root: Path, source: Path, target: Path, case_insensitive: bool) -> None:
    """Fresh per-move check after the journal commit and immediately before rename."""
    if source == target or path_key(source, case_insensitive) == path_key(target, case_insensitive):
        raise RenamePreconditionError("名称相同或仅大小写不同。")
    if _occupied_destinations(root, {0: target}, case_insensitive):
        raise RenamePreconditionError(_occupied_message(target))


def batch_conflicts(
    root: Path, paths: Mapping[int, tuple[Path, Path]], case_insensitive: bool,
) -> dict[int, str]:
    """Check all current → destination pairs before recording rename or undo intent."""
    sources: dict[str, set[int]] = defaultdict(set)
    targets: dict[str, set[int]] = defaultdict(set)
    destinations: dict[int, Path] = {}
    issues: dict[int, list[str]] = defaultdict(list)
    for index, (source, target) in paths.items():
        try:
            source_key = path_key(source, case_insensitive)
            target_key = path_key(target, case_insensitive)
        except (OSError, RuntimeError) as exc:
            issues[index].append(f"无法检查文件夹。{exc}")
            continue
        if source == target or source_key == target_key:
            issues[index].append("名称相同或仅大小写不同。")
        sources[source_key].add(index)
        targets[target_key].add(index)
        destinations[index] = target

    try:
        occupied = _occupied_destinations(root, destinations, case_insensitive)
    except RenamePreconditionError as exc:
        for index in destinations:
            issues[index].append(str(exc))
    else:
        for index in occupied:
            issues[index].append(_occupied_message(destinations[index]))

    for indexes in sources.values():
        if len(indexes) > 1:
            for index in indexes:
                issues[index].append("同一批中重复选择了这个文件夹。")
    for key, indexes in targets.items():
        if len(indexes) > 1:
            for index in indexes:
                issues[index].append("同一批中有多个文件夹使用这个新名称。")
        if key in sources:
            involved = indexes | sources[key]
            if len(involved) > 1:
                for index in involved:
                    issues[index].append("新名称与同批其他文件夹的现名重复。")
    return {index: "".join(dict.fromkeys(messages)) for index, messages in issues.items()}
