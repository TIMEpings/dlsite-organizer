"""Measure local rename and undo of eight folders among 250 in a disposable library."""

import json
import statistics
import tempfile
import time
from pathlib import Path

from dlsite_organizer.domain.rename_execution import TransactionStatus
from dlsite_organizer.domain.work import Work
from dlsite_organizer.persistence.database import Database
from dlsite_organizer.persistence.rename_journal import TransactionJournal
from dlsite_organizer.services.rename_executor import RenameExecutor
from dlsite_organizer.services.rename_planner import RenamePlanner, RenamePlanningRequest
from dlsite_organizer.services.undo_service import UndoService


def main() -> None:
    times = {"plan": [], "rename": [], "undo": []}
    with tempfile.TemporaryDirectory(prefix="organizer-rename-") as d:
        base = Path(d)
        db = Database(base / "test.sqlite3")
        db.initialize()
        journal = TransactionJournal(db)
        try:
            root = base / "library"
            root.mkdir()
            for i in range(250):
                (root / f"sample-{i}").mkdir()
            requests = [
                RenamePlanningRequest(
                    root / f"sample-{i}",
                    f"RJ{i + 100000}",
                    Work(workno=f"RJ{i + 100000}", title=f"标题-{i}"),
                )
                for i in range(8)
            ]
            for _ in range(5):
                t = time.perf_counter()
                plans = RenamePlanner().plan_batch(root, requests)
                times["plan"].append(round(1000 * (time.perf_counter() - t), 2))
                t = time.perf_counter()
                result = RenameExecutor(journal).execute(root, plans, confirmed=True)
                times["rename"].append(round(1000 * (time.perf_counter() - t), 2))
                assert result.status == TransactionStatus.COMPLETED and result.success_count == len(
                    requests
                )
                t = time.perf_counter()
                undo = UndoService(journal).undo(result.transaction_id, confirmed=True)
                times["undo"].append(round(1000 * (time.perf_counter() - t), 2))
                assert undo.status == TransactionStatus.UNDONE
                assert all(p.source_path.is_dir() and not p.target_path.exists() for p in plans)
        finally:
            db.dispose()
    print(
        json.dumps(
            {k: dict(median_ms=statistics.median(v), ms=v) for k, v in times.items()}, indent=2
        )
    )


if __name__ == "__main__":
    main()
