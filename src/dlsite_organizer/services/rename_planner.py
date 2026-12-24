"""Create and validate rename previews without changing the filesystem."""

from __future__ import annotations

import logging
import ntpath
import stat
from collections.abc import Callable, Iterable
from copy import copy
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from dlsite_organizer.domain.naming import sanitize_windows_name
from dlsite_organizer.domain.organizer import (
    RenamePlan,
    RenamePlanStatus,
    ScanCandidate,
    ScanCandidateStatus,
)
from dlsite_organizer.domain.work import Work
from dlsite_organizer.domain.work_code import WorkCodeError, normalize_workno
from dlsite_organizer.services.naming import NamingService
from dlsite_organizer.services.rename_paths import path_key

logger = logging.getLogger(__name__)

# Windows Explorer and many Win32 APIs become risky before MAX_PATH itself.
WINDOWS_PATH_WARNING_THRESHOLD = 240
BATCH_CONFLICT_WARNING = "本轮扫描中的多个目录计划使用同一个目标目录。"
TARGET_INSPECTION_WARNING = "无法确认目标目录是否已存在，因此不会标记为 READY。"


@dataclass(frozen=True, slots=True)
class RenamePlanningRequest:
    """One item to plan in a shared-root Organizer batch."""

    source_path: Path | str
    work_code: str
    work: Work
    formatted_name: str | None = None
    warnings: tuple[str, ...] = ()


class RenamePlanner:
    """Build safe, reviewable plans and never perform a filesystem mutation."""

    def __init__(
        self,
        naming: NamingService | None = None,
        *,
        case_insensitive: bool = True,
        path_warning_threshold: int = WINDOWS_PATH_WARNING_THRESHOLD,
    ) -> None:
        self._naming = naming or NamingService()
        self._case_insensitive = case_insensitive
        self._path_warning_threshold = path_warning_threshold

    def snapshot(self) -> RenamePlanner:
        """Keep standalone naming configuration stable through a planning operation."""
        planner = copy(self)
        planner._naming = copy(self._naming)
        return planner

    def apply_settings(self, settings: Any) -> None:
        """Update the shared naming renderer for subsequent plans."""
        self._naming.apply_settings(settings)

    def plan(
        self,
        root_path: Path | str,
        source_path: Path | str,
        work_code: str,
        work: Work,
        *,
        formatted_name: str | None = None,
    ) -> RenamePlan:
        """Build one plan from a validated work number and normalized Work.

        ``formatted_name`` is accepted from ``LookupResult`` so the organizer
        reuses the existing NamingService pipeline.  Direct callers can omit it
        and let this planner apply its configured NamingService.
        """
        request = RenamePlanningRequest(source_path, work_code, work, formatted_name)
        return self.plan_batch(root_path, (request,))[0]

    def plan_batch(
        self,
        root_path: Path | str,
        requests: Iterable[RenamePlanningRequest],
        *,
        finalize: bool = False,
    ) -> tuple[RenamePlan, ...]:
        """Share one directory snapshot. Finalize here only for a complete batch."""
        batch = _PlanningBatch(root_path, self._case_insensitive)
        plans = tuple(self._plan(batch, request) for request in requests)
        return self._finalize(plans, batch.key) if finalize else plans

    def _plan(self, batch: _PlanningBatch, request: RenamePlanningRequest) -> RenamePlan:
        plan = self._build_plan(batch, request)
        if not request.warnings:
            return plan
        warnings = tuple(dict.fromkeys((*plan.warnings, *request.warnings)))
        return replace(plan, warnings=warnings)

    def _build_plan(self, batch: _PlanningBatch, request: RenamePlanningRequest) -> RenamePlan:
        root = batch.root
        source = Path(request.source_path)
        work_code, work, formatted_name = request.work_code, request.work, request.formatted_name
        current_name = source.name
        try:
            normalized_code = normalize_workno(work_code)
        except WorkCodeError as exc:
            return RenamePlan(
                source_path=source,
                current_name=current_name,
                work_code=None,
                work=work,
                proposed_name=None,
                target_path=None,
                status=RenamePlanStatus.INVALID_CODE,
                error=str(exc),
            )

        if normalized_code != work.workno:
            return RenamePlan(
                source_path=source,
                current_name=current_name,
                work_code=normalized_code,
                work=work,
                proposed_name=None,
                target_path=None,
                status=RenamePlanStatus.INVALID_CODE,
                error="目录作品编号与查询到的作品编号不一致。",
                work_codes=(normalized_code,),
            )

        if not batch.contains(source):
            return self._invalid_target_plan(
                source,
                normalized_code,
                work,
                "源目录不在所选作品根目录内。",
            )

        try:
            proposed = formatted_name if formatted_name is not None else self._naming.format(work)
        except Exception as exc:
            logger.warning("Could not format organizer name for %s: %s", normalized_code, exc)
            return self._invalid_target_plan(
                source,
                normalized_code,
                work,
                "无法生成安全的目标目录名。",
            )

        if not _is_safe_name_component(proposed):
            return self._invalid_target_plan(
                source,
                normalized_code,
                work,
                "生成的目标目录名不是安全的单一文件名。",
                proposed_name=proposed,
            )

        target = root / proposed
        if not batch.contains(target):
            return self._invalid_target_plan(
                source,
                normalized_code,
                work,
                "目标目录不在所选作品根目录内。",
                proposed_name=proposed,
                target_path=target,
            )

        warnings = _path_warnings(target, self._path_warning_threshold)
        try:
            sibling_index = batch.siblings()
        except OSError as exc:
            logger.warning("Cannot inspect rename target under %s: %s", root, exc)
            return RenamePlan(
                source_path=source,
                current_name=current_name,
                work_code=normalized_code,
                work=work,
                proposed_name=proposed,
                target_path=target,
                status=RenamePlanStatus.CONFLICT,
                warnings=(*warnings, TARGET_INSPECTION_WARNING),
                error="无法检查目标目录是否已存在。",
                work_codes=(normalized_code,),
            )

        matching_children = sibling_index.get(
            _name_key(proposed, case_insensitive=self._case_insensitive),
            (),
        )
        # A differently named link to the source still occupies its own name.
        unchanged = _same_name(current_name, proposed, case_insensitive=self._case_insensitive)
        if matching_children and not (
            unchanged and all(batch.key(child) == batch.key(source) for child in matching_children)
        ):
            return RenamePlan(
                source_path=source,
                current_name=current_name,
                work_code=normalized_code,
                work=work,
                proposed_name=proposed,
                target_path=target,
                status=RenamePlanStatus.CONFLICT,
                warnings=warnings,
                error="目标目录已存在，未生成可执行的重命名计划。",
                work_codes=(normalized_code,),
            )

        status = RenamePlanStatus.UNCHANGED if unchanged else RenamePlanStatus.READY
        return RenamePlan(
            source_path=source,
            current_name=current_name,
            work_code=normalized_code,
            work=work,
            proposed_name=proposed,
            target_path=target,
            status=status,
            warnings=warnings,
            work_codes=(normalized_code,),
        )

    def plan_scan_issue(self, root_path: Path | str, candidate: ScanCandidate) -> RenamePlan:
        """Represent a scanner warning as a visible, non-renameable plan row."""
        status = (
            RenamePlanStatus.AMBIGUOUS_CODE
            if candidate.status is ScanCandidateStatus.AMBIGUOUS_WORK_CODE
            else RenamePlanStatus.INVALID_CODE
        )
        return RenamePlan(
            source_path=candidate.source_path,
            current_name=candidate.current_name,
            work_code=candidate.work_code,
            work=None,
            proposed_name=None,
            target_path=None,
            status=status,
            error=candidate.error or "无法从目录名确定唯一的作品编号。",
            work_codes=candidate.work_codes,
        )

    def finalize(self, plans: Iterable[RenamePlan]) -> tuple[RenamePlan, ...]:
        """Mark every plan involved in a same-target collision as CONFLICT."""
        return self._finalize(plans, lambda path: path_key(path, self._case_insensitive))

    @staticmethod
    def _finalize(
        plans: Iterable[RenamePlan], path_key: Callable[[Path], str],
    ) -> tuple[RenamePlan, ...]:
        ordered = list(plans)
        by_target: dict[str, list[int]] = {}
        for index, plan in enumerate(ordered):
            if plan.target_path is None or plan.status not in {
                RenamePlanStatus.READY,
                RenamePlanStatus.UNCHANGED,
            }:
                continue
            key = path_key(plan.target_path)
            by_target.setdefault(key, []).append(index)

        for indexes in by_target.values():
            if len(indexes) < 2:
                continue
            for index in indexes:
                plan = ordered[index]
                warning = BATCH_CONFLICT_WARNING
                ordered[index] = replace(
                    plan,
                    status=RenamePlanStatus.CONFLICT,
                    warnings=(*plan.warnings, warning),
                    error=plan.error or "目标目录与本轮其他计划重复。",
                )
        return tuple(ordered)

    def reevaluate(
        self, root_path: Path, plans: Iterable[RenamePlan], *, recheck_ready: bool = False,
    ) -> tuple[RenamePlan, ...]:
        """Recheck captured proposals against fresh siblings, without metadata lookup.

        Finalize is intentionally one-way. By default rebuild CONFLICT rows using
        captured work/name, then finalize the entire surviving batch. Append also
        rechecks READY/UNCHANGED: an incoming source may now occupy an old target.
        All reconsidered proposals share fresh sibling truth for occupancy/Windows
        aliases. Other statuses retain their inputs. Execution still revalidates
        the complete selected batch independently.
        """
        ordered = list(plans)
        batch = _PlanningBatch(root_path, self._case_insensitive)
        affected = {RenamePlanStatus.CONFLICT}
        if recheck_ready:
            affected.update({RenamePlanStatus.READY, RenamePlanStatus.UNCHANGED})
        for index, plan in enumerate(ordered):
            if (plan.status not in affected or plan.work is None
                    or not plan.work_code or not plan.proposed_name):
                continue
            # Keep metadata cautions, replacing obsolete planner diagnostics.
            warnings = tuple(w for w in plan.warnings if w not in {
                BATCH_CONFLICT_WARNING, TARGET_INSPECTION_WARNING,
            })
            request = RenamePlanningRequest(
                plan.source_path, plan.work_code, plan.work, plan.proposed_name, warnings,
            )
            ordered[index] = self._plan(batch, request)
        return self._finalize(ordered, batch.key)

    @staticmethod
    def _invalid_target_plan(
        source: Path,
        work_code: str,
        work: Work,
        error: str,
        *,
        proposed_name: str | None = None,
        target_path: Path | None = None,
    ) -> RenamePlan:
        return RenamePlan(
            source_path=source,
            current_name=source.name,
            work_code=work_code,
            work=work,
            proposed_name=proposed_name,
            target_path=target_path,
            status=RenamePlanStatus.INVALID_TARGET,
            error=error,
            work_codes=(work_code,),
        )


class _PlanningBatch:
    """Resolve each spelling once per preview. Never reused by the executor."""

    def __init__(self, root: Path | str, case_insensitive: bool) -> None:
        self.root = Path(root).expanduser().resolve(strict=False)
        self._case_insensitive = case_insensitive
        self._root_key = _name_key(
            ntpath.normpath(str(self.root)), case_insensitive=case_insensitive,
        )
        self._keys: dict[str, str] = {str(self.root): self._root_key}
        self._siblings: dict[str, tuple[Path, ...]] | OSError | None = None

    def key(self, path: Path) -> str:
        spelling = str(path)
        if spelling not in self._keys:
            self._keys[spelling] = self._resolve_key(path)
        return self._keys[spelling]

    def _resolve_key(self, path: Path) -> str:
        # The root is canonical. Inspect the last component without following
        # links. Keep the full resolver for aliases, reparse points and errors.
        if (self._case_insensitive and str(path.parent) == str(self.root)
                and "~" not in path.name and _is_safe_name_component(path.name)):
            try:
                info = path.lstat()
            except FileNotFoundError:
                return ntpath.join(self._root_key, path.name.casefold())
            except OSError:
                pass
            else:
                reparse = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                if not reparse and not stat.S_ISLNK(info.st_mode):
                    return ntpath.join(self._root_key, path.name.casefold())
        return path_key(path, self._case_insensitive)

    def contains(self, path: Path) -> bool:
        try:
            return ntpath.commonpath([self.key(path), self._root_key]) == self._root_key
        except ValueError:
            return False

    def siblings(self) -> dict[str, tuple[Path, ...]]:
        if self._siblings is None:
            try:
                self._siblings = _build_sibling_index(
                    self.root, case_insensitive=self._case_insensitive,
                )
            except OSError as exc:
                self._siblings = exc
        if isinstance(self._siblings, OSError):
            raise self._siblings.with_traceback(None)
        return self._siblings


def _same_name(left: str, right: str, *, case_insensitive: bool) -> bool:
    return _name_key(left, case_insensitive=case_insensitive) == _name_key(
        right,
        case_insensitive=case_insensitive,
    )


def _name_key(value: str, *, case_insensitive: bool) -> str:
    return value.casefold() if case_insensitive else value


def _build_sibling_index(
    root: Path,
    *,
    case_insensitive: bool,
) -> dict[str, tuple[Path, ...]]:
    children_by_name: dict[str, list[Path]] = {}
    for child in root.iterdir():
        key = _name_key(child.name, case_insensitive=case_insensitive)
        children_by_name.setdefault(key, []).append(child)
    return {key: tuple(children) for key, children in children_by_name.items()}


def _is_safe_name_component(value: str) -> bool:
    return isinstance(value, str) and bool(value) and sanitize_windows_name(value) == value


def _path_warnings(target_path: Path, threshold: int) -> tuple[str, ...]:
    if len(str(target_path)) <= threshold:
        return ()
    return (f"目标路径长度为 {len(str(target_path))}，超过保守阈值 {threshold}。",)
