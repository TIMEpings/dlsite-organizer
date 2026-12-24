"""Read the current state of a batch's paths without occupying the UI thread."""

from __future__ import annotations

from threading import Event

from PySide6.QtCore import QObject, QThreadPool, Signal

from dlsite_organizer.domain.rename_execution import RenameTransaction
from dlsite_organizer.services.rename_history import (
    OperationPathObservations,
    RenameHistoryService,
)


class PathInspection(QObject):
    """One cancellable snapshot. Only the page that requested it may publish it."""

    finished = Signal(object)

    def __init__(self, service: RenameHistoryService, transaction: RenameTransaction) -> None:
        super().__init__()
        self.transaction = transaction
        self.observations: tuple[OperationPathObservations, ...] = ()
        self.error = ""
        self._service = service
        self._cancelled = Event()

    def start(self) -> None:
        QThreadPool.globalInstance().start(self._read)

    def cancel(self) -> None:
        self._cancelled.set()

    def _read(self) -> None:
        if self._cancelled.is_set():
            return
        try:
            self.observations = self._service.observe_paths(
                self.transaction, cancelled=self._cancelled.is_set
            )
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__
        if not self._cancelled.is_set():
            self.finished.emit(self)
