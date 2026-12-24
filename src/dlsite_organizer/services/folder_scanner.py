"""Safe, non-recursive scanning of local work folders."""

from __future__ import annotations

import logging
import os
import stat
from collections.abc import Callable, Sequence
from enum import StrEnum
from pathlib import Path

from dlsite_organizer.domain.organizer import (
    ScanCandidate,
    ScanCandidateStatus,
    ScanResult,
    ScanSkipped,
    ScanSkipReason,
)
from dlsite_organizer.domain.work_code import extract_work_codes
from dlsite_organizer.services.rename_paths import is_link_like, normalized_path_identity

logger = logging.getLogger(__name__)
CancelCheck = Callable[[], bool]
ScanEntry = Path | os.DirEntry[str]


class FolderScanFailureKind(StrEnum):
    """User-facing categories for a root scan that cannot start."""

    INVALID_ROOT = "invalid_root"
    ACCESS = "access"


class FolderScanFailure(Exception):
    """A root scan failure that is safe to show in the GUI."""

    def __init__(self, kind: FolderScanFailureKind, message: str) -> None:
        super().__init__(message)
        self.kind = kind
        self.user_message = message


class FolderScanner:
    """Scan only the direct, non-symlink child directories of a root."""

    def scan(
        self,
        root: Path | str,
        *,
        cancel_check: CancelCheck | None = None,
    ) -> ScanResult:
        """Return valid and ambiguous candidates without touching their contents."""
        root_path = self._validated_root(root)
        try:
            # Windows supplies directory attributes in the enumeration. Use them
            # only for this preview, never as authorization for a later rename.
            with os.scandir(root_path) as entries:
                children = sorted(entries, key=lambda item: (item.name.casefold(), item.name))
        except OSError as exc:
            logger.warning("Cannot read organizer root %s: %s", root_path, exc)
            raise FolderScanFailure(
                FolderScanFailureKind.ACCESS,
                "无法读取作品根目录，请检查权限后重试。",
            ) from exc

        return self._scan_children(root_path, children, cancel_check=cancel_check)

    def scan_paths(
        self,
        root: Path | str,
        paths: Sequence[Path | str],
        *,
        cancel_check: CancelCheck | None = None,
        preserve_order: bool = False,
    ) -> ScanResult:
        """Scan only explicitly selected direct children of ``root``.

        This is intentionally narrower than :meth:`scan`: it never traverses
        siblings or descendants and is used by full-mode selective drops and
        Quick Rename.
        """
        root_path = self._validated_root(root)
        normalized = tuple(Path(path).expanduser().absolute() for path in paths)
        for parent in dict.fromkeys(str(path.parent) for path in normalized):
            if parent == str(root_path):
                continue
            alternative = self._validated_root(parent)
            if normalized_path_identity(alternative) != normalized_path_identity(root_path):
                raise FolderScanFailure(
                    FolderScanFailureKind.INVALID_ROOT,
                    "作品文件夹必须是所选根目录的直接子目录。",
                )
        children = normalized if preserve_order else tuple(
            sorted(normalized, key=lambda path: (path.name.casefold(), path.name))
        )
        return self._scan_children(root_path, children, cancel_check=cancel_check)

    def _validated_root(self, root: Path | str) -> Path:
        try:
            root_path = Path(root).expanduser().absolute()
            metadata = root_path.lstat()
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            raise FolderScanFailure(
                FolderScanFailureKind.INVALID_ROOT,
                "无法打开所选目录，请检查路径和访问权限。",
            ) from exc
        if is_link_like(metadata):
            raise FolderScanFailure(
                FolderScanFailureKind.INVALID_ROOT,
                "请选择原文件夹，暂不支持链接和重解析点。",
            )
        if not stat.S_ISDIR(metadata.st_mode):
            raise FolderScanFailure(
                FolderScanFailureKind.INVALID_ROOT,
                "请选择文件夹。",
            )
        return root_path

    def _scan_children(
        self,
        root_path: Path,
        children: Sequence[ScanEntry],
        *,
        cancel_check: CancelCheck | None = None,
    ) -> ScanResult:

        candidates: list[ScanCandidate] = []
        skipped: list[ScanSkipped] = []
        cancelled = False
        for entry in children:
            if cancel_check is not None and cancel_check():
                cancelled = True
                break
            child = entry if isinstance(entry, Path) else Path(entry.path)
            reason = self._skip_reason(entry)
            if reason is not None:
                skipped.append(ScanSkipped(source_path=child, reason=reason))
                continue

            try:
                codes = extract_work_codes(child.name)
            except OSError as exc:
                logger.warning("Cannot inspect organizer child %s: %s", child, exc)
                skipped.append(
                    ScanSkipped(
                        source_path=child,
                        reason=ScanSkipReason.READ_ERROR,
                        detail="无法读取目录名称。",
                    )
                )
                continue

            if not codes:
                skipped.append(ScanSkipped(source_path=child, reason=ScanSkipReason.NO_WORK_CODE))
                continue
            if len(codes) > 1:
                candidates.append(
                    ScanCandidate(
                        source_path=child,
                        work_code=None,
                        work_codes=tuple(codes),
                        status=ScanCandidateStatus.AMBIGUOUS_WORK_CODE,
                        error=f"目录名包含多个不同作品编号：{'、'.join(codes)}。",
                    )
                )
                continue
            candidates.append(
                ScanCandidate(
                    source_path=child,
                    work_code=codes[0],
                    work_codes=(codes[0],),
                    status=ScanCandidateStatus.VALID,
                )
            )

        logger.info(
            "Scanned organizer root %s: %d candidates, %d skipped, cancelled=%s",
            root_path,
            len(candidates),
            len(skipped),
            cancelled,
        )
        return ScanResult(
            root_path=root_path,
            candidates=tuple(candidates),
            skipped=tuple(skipped),
            cancelled=cancelled,
        )

    @staticmethod
    def _skip_reason(entry: ScanEntry) -> ScanSkipReason | None:
        try:
            metadata = entry.stat(follow_symlinks=False)
        except (OSError, ValueError):
            return ScanSkipReason.READ_ERROR
        if is_link_like(metadata):
            return ScanSkipReason.SYMLINK
        attributes = getattr(metadata, "st_file_attributes", 0)
        if entry.name.startswith(".") or attributes & (
            stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM
        ):
            return ScanSkipReason.HIDDEN
        if not stat.S_ISDIR(metadata.st_mode):
            return ScanSkipReason.NOT_DIRECTORY
        return None
