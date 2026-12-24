"""Profile cached folder previews and individual lookups on disposable SQLite data."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from sqlalchemy import event, insert

from dlsite_organizer.domain.work import Work
from dlsite_organizer.persistence.database import Database
from dlsite_organizer.persistence.manual_reviews import ManualReviewRepository
from dlsite_organizer.persistence.metadata_store import (
    MetadataObservation,
    MetadataStore,
    WorkMetadataCache,
)
from dlsite_organizer.services.lookup import LookupFreshness, LookupService
from dlsite_organizer.services.manual_reviews import ManualReviewService
from dlsite_organizer.services.naming import NamingService
from dlsite_organizer.services.organizer import OrganizerService


class OfflineProvider:
    def fetch_work(self, workno: str) -> Work:
        raise AssertionError(f"Unexpected cache miss for {workno}")


def measure(path: Path, works: int, folders: int, repeats: int) -> dict:
    database = Database(path / "benchmark.db")
    database.initialize()
    store = MetadataStore(database)
    now = datetime(2026, 1, 1, tzinfo=UTC)
    root = path / "library"
    root.mkdir()
    records = []
    for i in range(works):
        code = f"RJ{i + 1:08}"
        if i < folders:
            (root / code).mkdir()
        records.append(
            {
                "workno": code,
                "title": f"タイトル {i}",
                "maker_id": f"RG{i % 200:05}",
                "maker_name": f"Circle {i % 200}",
                "release_date": date(2025, 1, 1) + timedelta(days=i % 10),
                "regist_datetime": now - timedelta(days=365 - i % 10),
                "source": "fixture",
            }
        )
    with database.session() as session:
        session.execute(insert(WorkMetadataCache), [dict(r, fetched_at=now) for r in records])
        for days in (7, 0):
            at = now - timedelta(days=days)
            session.execute(insert(MetadataObservation), [dict(r, observed_at=at) for r in records])
        session.commit()

    lookup = LookupService(
        OfflineProvider(),
        NamingService(),
        metadata_store=store,
        clock=lambda: now,
        manual_review_service=ManualReviewService(ManualReviewRepository(database)),
    )
    organizer = OrganizerService(lookup)
    sql = []

    @event.listens_for(database._engine, "before_cursor_execute")
    def record(connection, cursor, statement, parameters, context, executemany):
        sql.append(statement)

    def preview():
        result = organizer.preview(root)
        assert len(result.lookups) == len(result.plans) == folders
        assert all(
            item.result and item.result.freshness == LookupFreshness.CACHE_FRESH
            for item in result.lookups
        )

    def manual():
        result = lookup.lookup("RJ00000001", prefer_bonus_review=True)
        assert result.freshness == LookupFreshness.CACHE_FRESH
        lookup.preview_bonuses(result)

    stats = {"works": works, "observations": 2 * works, "folders": folders}
    try:
        for name, action in (("preview", preview), ("manual", manual)):
            action()
            samples = []
            for _ in range(repeats):
                sql.clear()
                start = perf_counter()
                action()
                samples.append((perf_counter() - start) * 1000)
            stats[name] = {"sql": len(sql), "ms": round(median(samples), 3)}
    finally:
        database.dispose()
    return stats


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--works", type=int, default=2000)
    parser.add_argument("--folders", type=int, default=20)
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    if not 0 < args.folders <= args.works or args.repeats <= 0:
        parser.error("Require works >= folders > 0 and repeats > 0")
    with TemporaryDirectory() as folder:
        print(json.dumps(measure(Path(folder), args.works, args.folders, args.repeats)))
