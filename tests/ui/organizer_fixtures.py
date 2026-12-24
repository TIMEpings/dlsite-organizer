"""Offline lookup doubles and organizer data, independent of test collection order."""

import threading
from pathlib import Path
from threading import Event

from PySide6.QtCore import Qt

from dlsite_organizer.domain.organizer import RenamePlan, RenamePlanStatus, ScanResult
from dlsite_organizer.domain.work import Work
from dlsite_organizer.services.lookup import LookupResult
from dlsite_organizer.services.organizer import OrganizerPreview, OrganizerService


class FakeLookupService:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.thread_ids: list[int] = []

    def lookup(self, raw_workno: str) -> LookupResult:
        self.calls.append(raw_workno)
        self.thread_ids.append(threading.get_ident())
        work = Work(workno=raw_workno, title="Preview Title", maker_name="Circle")
        return LookupResult(work=work, formatted_name=f"[Circle][{raw_workno}] Preview Title")


class BlockingLookupService(FakeLookupService):
    def __init__(self) -> None:
        super().__init__()
        self.entered = Event()
        self.release = Event()
        self.block_next = True

    def lookup(self, raw_workno: str) -> LookupResult:
        if self.block_next:
            self.block_next = False
            self.entered.set()
            self.release.wait(timeout=5)
        return super().lookup(raw_workno)


class ControlledOrganizer(OrganizerService):
    generation = 0
    fail = False
    entered: Event | None = None
    release: Event | None = None

    @property
    def settings_generation(self):
        return self.generation

    def _preview_scan(self, scan, **kwargs):
        if self.entered is not None and self.release is not None:
            self.entered.set()
            assert self.release.wait(3)
        if self.fail:
            raise RuntimeError("controlled refresh failure")
        return super()._preview_scan(scan, **kwargs)


def synthetic_preview(root: Path, count: int) -> OrganizerPreview:
    work = Work(workno="RJ000001", title="中文作品・日本語 title", maker_name="社团")
    plans = tuple(RenamePlan(
        source_path=root / f"old-{i}", current_name=f"old-{i}",
        work_code=work.workno, work=work, proposed_name=f"新名称-{i}",
        target_path=root / f"新名称-{i}", status=RenamePlanStatus.READY,
    ) for i in range(count))
    return OrganizerPreview(root, ScanResult(root, (), ()), (), plans)


def checked_codes(page, codes):
    for row, plan in enumerate(page.state.plans):
        if plan.status is RenamePlanStatus.READY:
            page.preview_model.setData(page.preview_model.index(row, 0),
                                       Qt.CheckState.Checked if plan.work_code in codes
                                       else Qt.CheckState.Unchecked,
                                       Qt.ItemDataRole.CheckStateRole)
