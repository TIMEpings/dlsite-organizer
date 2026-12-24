import json
import sqlite3
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import create_engine, event, inspect

from dlsite_organizer.domain.bonus import AJAX_TITLE_CROSS_VALIDATION, BonusMatch
from dlsite_organizer.domain.candidate import CandidateEvidenceKind, CandidateSnapshotSource
from dlsite_organizer.domain.manual_review import CandidateEvidenceSnapshot
from dlsite_organizer.domain.relation import Confidence, RelationType, WorkRelation
from dlsite_organizer.domain.rename_execution import (
    ExecutionStatus,
    TransactionStatus,
    UndoStatus,
)
from dlsite_organizer.domain.work import AgeCategory, Availability, TranslationAttribution, Work
from dlsite_organizer.persistence.database import (
    Database,
    RenameOperationRecord,
    RenameTransactionRecord,
    WorkObservation,
)
from dlsite_organizer.persistence.manual_reviews import ManualReviewRepository
from dlsite_organizer.persistence.metadata_store import (
    MetadataObservation,
    MetadataStore,
    WorkMetadataCache,
)
from dlsite_organizer.persistence.rename_journal import TransactionJournal
from dlsite_organizer.providers.dlsite.sources import TranslationInfoSource
from dlsite_organizer.services.candidate_relations import CandidateRelationService
from dlsite_organizer.services.rename_history import RenameHistoryService


def make_work(
    workno: str = "RJ01609020",
    *,
    title: str = "作品标题",
    maker_id: str | None = "RG01058997",
    maker_name: str | None = "同名社团",
) -> Work:
    return Work(
        workno=workno,
        title=title,
        maker_id=maker_id,
        maker_name=maker_name,
        release_date=date(2026, 7, 7),
        series_name="系列名",
        cvs=["CV A", "CV B"],
        tags=["标签 A", "标签 B"],
        cover_url="https://img.example.test/cover.jpg",
        availability=Availability.AVAILABLE,
        source_section="maniax",
    )


def make_translation() -> TranslationInfoSource:
    return TranslationInfoSource.model_validate(
        {
            "is_translation_agree": True,
            "is_volunteer": False,
            "is_original": False,
            "is_parent": True,
            "is_child": False,
            "original_workno": "RJ01609020",
            "parent_workno": None,
            "child_worknos": ["RJ01637033", "RJ01636950"],
            "lang": "中文-简体 🌏",
            "unknown_optional_key": {"preserve": True},
        }
    )


def test_metadata_initialization_creates_separate_current_and_history_tables(
    tmp_path: Path,
) -> None:
    path = tmp_path / "nested" / "metadata.sqlite3"
    database = Database(path)
    database.initialize()

    before_engine = create_engine(f"sqlite:///{path.as_posix()}")
    before_store = set(inspect(before_engine).get_table_names())
    assert before_store == {"rename_operations", "rename_transactions", "work_observations"}
    before_engine.dispose()

    store = MetadataStore(database)
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    assert {"work_metadata_cache", "metadata_observations"} <= set(
        inspect(engine).get_table_names()
    )
    assert inspect(engine).get_pk_constraint("work_metadata_cache")["constrained_columns"] == [
        "workno"
    ]
    assert inspect(engine).get_pk_constraint("metadata_observations")["constrained_columns"] == [
        "id"
    ]
    assert store.get("RJ01609020") is None
    engine.dispose()
    database.dispose()


def test_metadata_store_round_trips_complete_work_and_source_fields_across_restart(
    tmp_path: Path,
) -> None:
    path = tmp_path / "metadata.sqlite3"
    database = Database(path)
    database.initialize()
    store = MetadataStore(database)
    work = make_work()
    translation = make_translation()
    fetched_at = datetime(2026, 8, 30, 10, 11, 12, 345678, tzinfo=UTC)
    regist_datetime = datetime(
        2026, 7, 7, 12, 34, 56, 789000, tzinfo=timezone(timedelta(hours=8))
    )
    observed_at = datetime(2026, 8, 30, 10, 11, 13, 456789, tzinfo=UTC)

    store.save(
        work,
        translation,
        source="DLSITE_PRODUCT_INFO_AJAX",
        fetched_at=fetched_at,
        regist_datetime=regist_datetime,
    )
    store.append_observation(
        work,
        translation,
        source="DLSITE_PRODUCT_INFO_AJAX",
        observed_at=observed_at,
        work_type="game",
        age_category=18,
        regist_datetime=regist_datetime,
    )
    database.dispose()

    restarted_database = Database(path)
    restarted_database.initialize()
    restarted_store = MetadataStore(restarted_database)
    cached = restarted_store.get("RJ01609020")

    assert cached is not None
    assert cached.work == work
    assert cached.source == "DLSITE_PRODUCT_INFO_AJAX"
    assert cached.fetched_at == fetched_at
    assert cached.fetched_at.tzinfo is UTC
    assert cached.regist_datetime == regist_datetime
    assert cached.regist_datetime is not None and cached.regist_datetime.tzinfo is UTC
    assert cached.translation_info == translation

    observations = restarted_store.list_observations("RJ01609020")
    assert len(observations) == 1
    observation = observations[0]
    assert observation.workno == work.workno
    assert observation.title == work.title
    assert observation.maker_id == work.maker_id
    assert observation.maker_name == work.maker_name
    assert observation.release_date == work.release_date
    assert observation.work_type == "game"
    assert observation.age_category == "18"
    assert observation.source == "DLSITE_PRODUCT_INFO_AJAX"
    assert observation.observed_at == observed_at
    assert observation.observed_at.tzinfo is UTC
    assert observation.regist_datetime == regist_datetime
    assert observation.regist_datetime is not None and observation.regist_datetime.tzinfo is UTC
    assert observation.translation_json is not None
    assert TranslationInfoSource.model_validate(
        json.loads(observation.translation_json)
    ) == translation
    assert "raw_html" not in observation.translation_json
    assert "unknown_optional_key" in observation.translation_json
    restarted_database.dispose()


def test_metadata_store_round_trips_rich_fields_and_provenance(tmp_path: Path) -> None:
    database = Database(tmp_path / "metadata.sqlite3")
    database.initialize()
    store = MetadataStore(database)
    work = Work(
        workno="RJ01637033",
        title="中性测试作品",
        maker_id="RG01058997",
        maker_name="原作社团",
        release_date=date(2026, 7, 7),
        regist_datetime=datetime(2026, 7, 7, 0, 0, tzinfo=UTC),
        series_name="测试系列",
        cvs=["CV A", "CV B"],
        tags=["ASMR", "标签"],
        language="CHI_HANS",
        age_category=AgeCategory.R18,
        cover_url="https://img.example.test/rich.jpg",
        availability=Availability.AVAILABLE,
        source_section="maniax",
    )
    attribution = TranslationAttribution(maker_id="RG01001331", maker_name="翻译署名")
    observed_at = datetime(2026, 8, 31, 1, 2, 3, tzinfo=UTC)

    store.save(
        work,
        None,
        source="DLSITE_PRODUCT_INFO_AJAX+DLSITE_PRODUCT_JSON",
        fetched_at=observed_at,
        translation_attribution=attribution,
        core_source="DLSITE_PRODUCT_INFO_AJAX",
        metadata_source="DLSITE_PRODUCT_JSON",
    )
    store.append_observation(
        work,
        None,
        source="DLSITE_PRODUCT_INFO_AJAX+DLSITE_PRODUCT_JSON",
        observed_at=observed_at,
        translation_attribution=attribution,
        core_source="DLSITE_PRODUCT_INFO_AJAX",
        metadata_source="DLSITE_PRODUCT_JSON",
    )

    cached = store.get(work.workno)
    assert cached is not None
    assert cached.work == work
    assert cached.translation_attribution == attribution
    assert cached.core_source == "DLSITE_PRODUCT_INFO_AJAX"
    assert cached.metadata_source == "DLSITE_PRODUCT_JSON"
    observation = store.list_observations(work.workno)[0]
    assert observation.series_name == "测试系列"
    assert observation.cvs == ("CV A", "CV B")
    assert observation.tags == ("ASMR", "标签")
    assert observation.language == "CHI_HANS"
    assert observation.translation_attribution == attribution
    assert observation.core_source == "DLSITE_PRODUCT_INFO_AJAX"
    assert observation.metadata_source == "DLSITE_PRODUCT_JSON"
    database.dispose()


def test_metadata_observations_are_append_only_preserve_maker_identity_and_are_ordered(
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / "metadata.sqlite3")
    database.initialize()
    store = MetadataStore(database)
    first_time = datetime(2026, 8, 30, 10, 0, tzinfo=UTC)
    same_time = datetime(2026, 8, 30, 9, 0, tzinfo=UTC)

    first = make_work(title="A", maker_id="RG-one", maker_name="同名社团")
    second = make_work(title="B", maker_id="RG-two", maker_name="同名社团")
    store.append_observation(first, None, source="DLSITE_HTML_JSONLD", observed_at=first_time)
    store.append_observation(second, None, source="DLSITE_HTML_JSONLD", observed_at=same_time)
    store.append_observation(
        make_work(title="C", maker_id="RG-three", maker_name="同名社团"),
        None,
        source="DLSITE_HTML_JSONLD",
        observed_at=same_time,
    )

    observations = store.list_observations("RJ01609020")

    assert [(row.observed_at, row.id) for row in observations] == [
        (same_time, 2),
        (same_time, 3),
        (first_time, 1),
    ]
    assert [(row.title, row.maker_id, row.maker_name) for row in observations] == [
        ("B", "RG-two", "同名社团"),
        ("C", "RG-three", "同名社团"),
        ("A", "RG-one", "同名社团"),
    ]
    database.dispose()


def test_malformed_cached_translation_payload_is_unusable(tmp_path: Path) -> None:
    database = Database(tmp_path / "metadata.sqlite3")
    database.initialize()
    store = MetadataStore(database)
    store.save(
        make_work(),
        make_translation(),
        source="DLSITE_PRODUCT_INFO_AJAX",
        fetched_at=datetime(2026, 8, 30, tzinfo=UTC),
    )

    with database.session() as session:
        row = session.get(WorkMetadataCache, "RJ01609020")
        assert row is not None
        row.translation_json = "{not valid json"
        session.commit()

    assert store.get("RJ01609020") is None
    database.dispose()


def test_v041_schema_migration_keeps_rename_journal_rows_and_adds_v05_metadata_tables(
    tmp_path: Path,
) -> None:
    path = tmp_path / "v041.sqlite3"
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE work_observations (
            id INTEGER PRIMARY KEY,
            workno VARCHAR(16) NOT NULL,
            title VARCHAR NOT NULL,
            maker_id VARCHAR(32),
            maker_name VARCHAR,
            source_section VARCHAR(32),
            observed_at DATETIME NOT NULL
        );
        CREATE TABLE rename_transactions (
            id VARCHAR(64) PRIMARY KEY,
            root VARCHAR NOT NULL,
            created_at DATETIME NOT NULL,
            completed_at DATETIME,
            status VARCHAR(32) NOT NULL
        );
        CREATE TABLE rename_operations (
            id INTEGER PRIMARY KEY,
            transaction_id VARCHAR(64) NOT NULL,
            sequence INTEGER NOT NULL,
            source_path VARCHAR NOT NULL,
            target_path VARCHAR NOT NULL,
            status VARCHAR(32) NOT NULL,
            error VARCHAR,
            executed_at DATETIME,
            undo_status VARCHAR(32) NOT NULL,
            undo_error VARCHAR,
            undone_at DATETIME,
            UNIQUE(transaction_id, sequence)
        );
        INSERT INTO work_observations
            VALUES (1, 'RJ01609020', 'old observation', 'RG-old', '同名社团', 'maniax',
                    '2026-08-01 00:00:00');
        INSERT INTO rename_transactions
            VALUES ('tx-1', 'C:/works', '2026-08-01 00:00:00', '2026-08-01 00:01:00', 'completed');
        INSERT INTO rename_operations
            VALUES (1, 'tx-1', 1, 'C:/works/old', 'C:/works/new', 'success', NULL,
                    '2026-08-01 00:01:00', 'pending', NULL, NULL);
        """
    )
    connection.commit()
    connection.close()

    database = Database(path)
    database.initialize()
    MetadataStore(database)
    history = RenameHistoryService(TransactionJournal(database))

    engine = create_engine(f"sqlite:///{path.as_posix()}")
    table_names = set(inspect(engine).get_table_names())
    assert {"work_observations", "rename_transactions", "rename_operations"} <= table_names
    assert {"work_metadata_cache", "metadata_observations"} <= table_names
    assert {
        "recovery_stage",
        "recovery_error",
        "recovery_sequence",
    } <= {column["name"] for column in inspect(engine).get_columns("rename_transactions")}
    engine.dispose()

    with database.session() as session:
        old_observation = session.get(WorkObservation, 1)
        transaction = session.get(RenameTransactionRecord, "tx-1")
        operation = session.get(RenameOperationRecord, 1)
        assert old_observation is not None and old_observation.title == "old observation"
        assert transaction is not None and transaction.status == "completed"
        assert operation is not None and operation.status == "success"

    summaries = history.list_recent(limit=50)
    assert len(summaries) == 1
    assert summaries[0].transaction_id == "tx-1"
    assert summaries[0].status is TransactionStatus.COMPLETED
    legacy_transaction = history.get_transaction("tx-1")
    assert legacy_transaction.recovery_stage is None
    assert legacy_transaction.recovery_error is None
    assert legacy_transaction.recovery_sequence is None
    assert len(legacy_transaction.operations) == 1
    assert legacy_transaction.operations[0].status is ExecutionStatus.SUCCESS
    assert legacy_transaction.operations[0].error is None
    assert legacy_transaction.operations[0].undo_status is UndoStatus.PENDING
    assert legacy_transaction.operations[0].undo_error is None
    database.dispose()


def test_legacy_database_upgrade_preserves_metadata_reviews_journal_and_unknown_bonus_state(
    tmp_path: Path,
) -> None:
    """The release migration is additive and does not reinterpret old rows."""
    path = tmp_path / "legacy-v0103.sqlite3"
    translation_json = make_translation().model_dump_json()
    review_snapshot = CandidateEvidenceSnapshot(
        schema_version=1,
        same_maker_id="RG01058997",
        same_regist_date="2026-07-07",
        candidate_evaluated_at=datetime(2026, 8, 1, tzinfo=UTC),
    ).model_dump_json()
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE work_observations (
            id INTEGER PRIMARY KEY,
            workno VARCHAR(16) NOT NULL,
            title VARCHAR NOT NULL,
            maker_id VARCHAR(32),
            maker_name VARCHAR,
            source_section VARCHAR(32),
            observed_at DATETIME NOT NULL
        );
        CREATE TABLE rename_transactions (
            id VARCHAR(64) PRIMARY KEY,
            root VARCHAR NOT NULL,
            created_at DATETIME NOT NULL,
            completed_at DATETIME,
            status VARCHAR(32) NOT NULL
        );
        CREATE TABLE rename_operations (
            id INTEGER PRIMARY KEY,
            transaction_id VARCHAR(64) NOT NULL,
            sequence INTEGER NOT NULL,
            source_path VARCHAR NOT NULL,
            target_path VARCHAR NOT NULL,
            status VARCHAR(32) NOT NULL,
            error VARCHAR,
            executed_at DATETIME,
            undo_status VARCHAR(32) NOT NULL,
            undo_error VARCHAR,
            undone_at DATETIME,
            UNIQUE(transaction_id, sequence)
        );
        CREATE TABLE work_metadata_cache (
            workno VARCHAR(16) PRIMARY KEY,
            title VARCHAR NOT NULL,
            maker_id VARCHAR(32),
            maker_name VARCHAR,
            release_date DATE,
            regist_datetime DATETIME,
            series_name VARCHAR,
            cvs_json TEXT NOT NULL,
            tags_json TEXT NOT NULL,
            cover_url VARCHAR,
            availability VARCHAR(32) NOT NULL,
            source_section VARCHAR(32),
            translation_json TEXT,
            source VARCHAR(64) NOT NULL,
            fetched_at DATETIME NOT NULL
        );
        CREATE TABLE metadata_observations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            workno VARCHAR(16) NOT NULL,
            title VARCHAR NOT NULL,
            maker_id VARCHAR(32),
            maker_name VARCHAR,
            release_date DATE,
            regist_datetime DATETIME,
            work_type VARCHAR,
            age_category VARCHAR,
            availability VARCHAR(32) NOT NULL,
            source VARCHAR(64) NOT NULL,
            translation_json TEXT,
            observed_at DATETIME NOT NULL
        );
        CREATE TABLE manual_relation_reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            workno_a VARCHAR(16) NOT NULL,
            workno_b VARCHAR(16) NOT NULL,
            outcome VARCHAR(32) NOT NULL,
            relation_type VARCHAR(32),
            subject_workno VARCHAR(16),
            target_workno VARCHAR(16),
            notes TEXT,
            evidence_snapshot_json TEXT NOT NULL,
            reviewed_at DATETIME NOT NULL,
            provenance VARCHAR(64) NOT NULL
        );
        INSERT INTO work_observations
            VALUES (1, 'RJ01609020', 'placeholder history', 'RG-old', '同名社团', 'maniax',
                    '2026-07-01 00:00:00');
        INSERT INTO rename_transactions
            VALUES ('tx-legacy', 'C:/works', '2026-07-01 00:00:00',
                    '2026-07-01 00:01:00', 'completed');
        INSERT INTO rename_operations
            VALUES (1, 'tx-legacy', 1, 'C:/works/old', 'C:/works/new', 'success', NULL,
                    '2026-07-01 00:01:00', 'pending', NULL, NULL);
        INSERT INTO work_metadata_cache
            VALUES ('RJ01609020', 'cached legacy title', 'RG01058997', '同名社团',
                    '2026-07-07', '2026-07-07 12:34:56', '系列名', '["CV A"]',
                    '["标签 A"]', NULL, 'available', 'maniax', 'legacy-translation',
                    'DLSITE_PRODUCT_INFO_AJAX', '2026-08-01 00:00:00');
        INSERT INTO metadata_observations
            VALUES (1, 'RJ01609020', 'observed legacy title', 'RG01058997', '同名社团',
                    '2026-07-07', '2026-07-07 12:34:56', 'game', '18', 'available',
                    'DLSITE_PRODUCT_INFO_AJAX', 'legacy-translation', '2026-08-01 00:00:00');
        INSERT INTO manual_relation_reviews
            VALUES (1, 'RJ01609020', 'RJ01637033', 'related', 'same_series', NULL, NULL,
                    'legacy note', 'legacy-snapshot', '2026-08-01 00:00:00', 'MANUAL_USER_REVIEW');
        """,
    )
    connection.execute(
        "UPDATE work_metadata_cache SET translation_json = ? WHERE workno = ?",
        (translation_json, "RJ01609020"),
    )
    connection.execute(
        "UPDATE metadata_observations SET translation_json = ? WHERE id = 1",
        (translation_json,),
    )
    connection.execute(
        "UPDATE manual_relation_reviews SET evidence_snapshot_json = ? WHERE id = 1",
        (review_snapshot,),
    )
    connection.commit()
    connection.close()

    database = Database(path)
    database.initialize()
    store = MetadataStore(database)
    reviews = ManualReviewRepository(database)
    history = RenameHistoryService(TransactionJournal(database))

    engine = create_engine(f"sqlite:///{path.as_posix()}")
    assert "bonus_evidence_json" in {
        column["name"] for column in inspect(engine).get_columns("metadata_observations")
    }
    assert {
        "work_regist_datetime",
        "age_category",
        "language",
        "translation_attribution_json",
        "core_source",
        "metadata_source",
    } <= {
        column["name"] for column in inspect(engine).get_columns("work_metadata_cache")
    }
    assert {
        "series_name",
        "cvs_json",
        "tags_json",
        "language",
        "translation_attribution_json",
        "core_source",
        "metadata_source",
    } <= {
        column["name"] for column in inspect(engine).get_columns("metadata_observations")
    }
    engine.dispose()

    observation = store.list_observations("RJ01609020")[0]
    assert observation.title == "observed legacy title"
    assert observation.translation_json == translation_json
    assert observation.bonus_evidence_json is None
    assert observation.bonus_evidence is None
    assert observation.series_name is None
    assert observation.cvs is None
    assert observation.tags is None
    assert observation.language is None
    assert observation.translation_attribution is None
    assert store.list_bonus_observations("RJ01609020")[0].evidence is None

    cached = store.get("RJ01609020")
    assert cached is not None and cached.translation_info == make_translation()
    assert cached.work.age_category is AgeCategory.UNKNOWN
    assert cached.work.language is None
    assert cached.translation_attribution is None
    review = reviews.latest_for_pair("RJ01609020", "RJ01637033")
    assert review is not None
    assert review.notes == "legacy note"
    assert review.evidence_snapshot.schema_version == 1

    summaries = history.list_recent(limit=50)
    assert len(summaries) == 1
    assert summaries[0].transaction_id == "tx-legacy"
    assert summaries[0].status is TransactionStatus.COMPLETED
    legacy_transaction = history.get_transaction("tx-legacy")
    assert legacy_transaction.recovery_stage is None
    assert legacy_transaction.recovery_error is None
    assert legacy_transaction.recovery_sequence is None
    assert len(legacy_transaction.operations) == 1
    assert legacy_transaction.operations[0].status is ExecutionStatus.SUCCESS
    assert legacy_transaction.operations[0].error is None
    assert legacy_transaction.operations[0].undo_status is UndoStatus.PENDING
    assert legacy_transaction.operations[0].undo_error is None

    with database.session() as session:
        transaction = session.get(RenameTransactionRecord, "tx-legacy")
        operation = session.get(RenameOperationRecord, 1)
        placeholder = session.get(WorkObservation, 1)
        assert transaction is not None and transaction.status == "completed"
        assert operation is not None and operation.status == "success"
        assert placeholder is not None and placeholder.title == "placeholder history"
    database.dispose()


def test_bonus_batch_keeps_the_best_evidence_in_input_order(tmp_path: Path) -> None:
    database = Database(tmp_path / "metadata.sqlite3")
    database.initialize()
    store = MetadataStore(database)
    now = datetime(2026, 11, 1, tzinfo=UTC)

    def proposal(index: int, confidence: Confidence, days: int) -> BonusMatch:
        return BonusMatch(
            relation=WorkRelation(
                source_workno=f"RJ{10_000_000 + index % 2}",
                target_workno=f"RJ{20_000_000 + index // 2}",
                relation_type=RelationType.LIMITED_BONUS,
                confidence=confidence, evidence=[],
                detection_source=(
                    AJAX_TITLE_CROSS_VALIDATION if confidence is Confidence.HIGH else "AJAX"
                ),
            ),
            title=f"Bonus {index}", observed_at=now + timedelta(days=days),
        )

    first = tuple(proposal(i, Confidence.LOW, 0) for i in reversed(range(30)))
    stronger = tuple(
        proposal(i, (Confidence.HIGH, Confidence.CONFIRMED, Confidence.LOW)[i % 3], -1)
        for i in reversed(range(30))
    )
    expected = tuple(a if b.relation.confidence is Confidence.LOW else b
                     for a, b in zip(first, stronger, strict=True))
    calls = []

    def count(_connection, _cursor, statement, *_):
        calls.append(statement.partition(" ")[0])

    try:
        assert store.save_limited_bonus_matches(first) == first
        event.listen(database._engine, "before_cursor_execute", count)
        assert store.save_limited_bonus_matches(stronger) == expected
        event.remove(database._engine, "before_cursor_execute", count)
        # One operation per row would scale linearly in database round trips.
        assert len(calls) < 10

        # A repeated pair in one input must report the state at each step.
        weak = proposal(0, Confidence.LOW, 1)
        direct = proposal(0, Confidence.CONFIRMED, -2)
        auto = proposal(0, Confidence.HIGH, 2)
        assert store.save_limited_bonus_matches((weak, direct, auto)) == (
            stronger[-1], direct, direct,
        )
        reverse = store.list_limited_bonus_matches("RJ20000000", as_bonus=True)
        assert sorted(reverse, key=lambda match: match.title) == [direct, stronger[-2]]
    finally:
        database.dispose()


def test_known_work_summaries_prioritize_current_cache_over_old_history(tmp_path: Path) -> None:
    database = Database(tmp_path / "metadata.sqlite3")
    database.initialize()
    store = MetadataStore(database)
    workno = "RJ01609020"
    store.append_observation(
        make_work(workno, title="historical", maker_id="RG-old"),
        None,
        source="old",
        observed_at=datetime(2026, 8, 1, tzinfo=UTC),
        regist_datetime=datetime(2026, 6, 1, tzinfo=UTC),
    )
    store.save(
        make_work(workno, title="current", maker_id="RG-current"),
        None,
        source="current",
        fetched_at=datetime(2026, 8, 2, tzinfo=UTC),
        regist_datetime=datetime(2026, 7, 1, tzinfo=UTC),
    )

    summaries = store.list_known_work_summaries()

    assert len(summaries) == 1
    assert summaries[0].title == "current"
    assert summaries[0].maker_id == "RG-current"
    assert summaries[0].regist_date == date(2026, 7, 1)
    assert summaries[0].source is CandidateSnapshotSource.CURRENT_CACHE
    assert summaries[0].fetched_at == datetime(2026, 8, 2, tzinfo=UTC)
    assert summaries[0].observed_at is None
    database.dispose()


def test_historical_only_target_is_eligible_and_keeps_provenance(tmp_path: Path) -> None:
    database = Database(tmp_path / "metadata.sqlite3")
    database.initialize()
    store = MetadataStore(database)
    observed_at = datetime(2026, 8, 2, tzinfo=UTC)
    store.save(
        make_work("RJ01636949", title="source"),
        None,
        source="current",
        fetched_at=observed_at,
        regist_datetime=datetime(2026, 7, 7, tzinfo=UTC),
    )
    store.append_observation(
        make_work("RJ01637033", title="historical target"),
        None,
        source="history",
        observed_at=observed_at,
        regist_datetime=datetime(2026, 7, 7, tzinfo=UTC),
    )

    result = CandidateRelationService(store, clock=lambda: observed_at).for_work("RJ01636949")

    assert [item.target_workno for item in result.candidates] == ["RJ01637033"]
    target = result.candidates[0].target_snapshot
    assert target is not None
    assert target.source is CandidateSnapshotSource.HISTORICAL_OBSERVATION
    assert target.observed_at == observed_at
    assert target.fetched_at is None
    database.dispose()


def test_multiple_historical_observations_make_one_snapshot_and_one_candidate(
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / "metadata.sqlite3")
    database.initialize()
    store = MetadataStore(database)
    source_time = datetime(2026, 8, 4, tzinfo=UTC)
    store.save(
        make_work("RJ01636949"),
        None,
        source="current",
        fetched_at=source_time,
        regist_datetime=datetime(2026, 7, 7, tzinfo=UTC),
    )
    for offset in (1, 2, 3):
        store.append_observation(
            make_work("RJ01637033", title=f"target-{offset}"),
            None,
            source="history",
            observed_at=source_time.replace(day=offset),
            regist_datetime=datetime(2026, 7, 7, tzinfo=UTC),
        )

    summaries = store.list_known_work_summaries()
    result = CandidateRelationService(store, clock=lambda: source_time).for_work("RJ01636949")

    assert [item.workno for item in summaries] == ["RJ01636949", "RJ01637033"]
    assert len(result.candidates) == 1
    assert result.candidates[0].target_snapshot is not None
    assert result.candidates[0].target_snapshot.title == "target-3"
    database.dispose()


def test_latest_historical_observation_is_used_as_a_complete_snapshot(tmp_path: Path) -> None:
    database = Database(tmp_path / "metadata.sqlite3")
    database.initialize()
    store = MetadataStore(database)
    first = datetime(2026, 8, 1, tzinfo=UTC)
    second = datetime(2026, 8, 2, tzinfo=UTC)
    store.append_observation(
        make_work("RJ01637033", title="old", maker_id="RG-old"),
        None,
        source="history",
        observed_at=first,
        regist_datetime=datetime(2026, 7, 1, tzinfo=UTC),
    )
    store.append_observation(
        make_work("RJ01637033", title="new", maker_id="RG-new"),
        None,
        source="history",
        observed_at=second,
        regist_datetime=datetime(2026, 7, 2, tzinfo=UTC),
    )

    target = next(item for item in store.list_known_work_summaries() if item.workno == "RJ01637033")

    assert target.title == "new"
    assert target.maker_id == "RG-new"
    assert target.regist_date == date(2026, 7, 2)
    database.dispose()


def test_equal_observation_times_use_the_larger_observation_id_as_latest(tmp_path: Path) -> None:
    database = Database(tmp_path / "metadata.sqlite3")
    database.initialize()
    store = MetadataStore(database)
    observed_at = datetime(2026, 8, 2, tzinfo=UTC)
    store.append_observation(
        make_work("RJ01637033", title="first"),
        None,
        source="history",
        observed_at=observed_at,
        regist_datetime=datetime(2026, 7, 1, tzinfo=UTC),
    )
    store.append_observation(
        make_work("RJ01637033", title="second"),
        None,
        source="history",
        observed_at=observed_at,
        regist_datetime=datetime(2026, 7, 2, tzinfo=UTC),
    )

    target = next(item for item in store.list_known_work_summaries() if item.workno == "RJ01637033")

    assert target.title == "second"
    assert target.regist_date == date(2026, 7, 2)
    database.dispose()


def test_invalid_latest_observation_is_skipped_in_favor_of_newest_valid_snapshot(
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / "metadata.sqlite3")
    database.initialize()
    store = MetadataStore(database)
    valid_time = datetime(2026, 8, 1, tzinfo=UTC)
    invalid_time = datetime(2026, 8, 2, tzinfo=UTC)
    store.append_observation(
        make_work("RJ01637033", title="valid"),
        None,
        source="history",
        observed_at=valid_time,
        regist_datetime=datetime(2026, 7, 1, tzinfo=UTC),
    )
    with database.session() as session:
        session.add(
            MetadataObservation(
                workno="not-a-work-code",
                title="invalid latest",
                maker_id="RG-invalid",
                maker_name="bad",
                release_date=None,
                regist_datetime=None,
                work_type=None,
                age_category=None,
                availability=Availability.UNKNOWN.value,
                source="history",
                translation_json=None,
                observed_at=invalid_time,
            )
        )
        session.commit()

    summaries = store.list_known_work_summaries()

    assert [item.workno for item in summaries] == ["RJ01637033"]
    assert summaries[0].title == "valid"
    database.dispose()


def test_deduped_historical_population_drives_context_and_not_observation_count(
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / "metadata.sqlite3")
    database.initialize()
    store = MetadataStore(database)
    current_time = datetime(2026, 8, 4, tzinfo=UTC)
    store.save(
        make_work("RJ01636949"),
        None,
        source="current",
        fetched_at=current_time,
        regist_datetime=datetime(2026, 7, 7, tzinfo=UTC),
    )
    for offset in (1, 2):
        store.append_observation(
            make_work("RJ01637033", title=f"target-{offset}"),
            None,
            source="history",
            observed_at=current_time.replace(day=offset),
            regist_datetime=datetime(2026, 7, 7, tzinfo=UTC),
        )
    store.append_observation(
        make_work("RJ01637034", title="third"),
        None,
        source="history",
        observed_at=current_time,
        regist_datetime=datetime(2026, 7, 7, tzinfo=UTC),
    )

    result = CandidateRelationService(store, clock=lambda: current_time).for_work("RJ01636949")

    assert {item.target_workno for item in result.candidates} == {"RJ01637033", "RJ01637034"}
    for candidate in result.candidates:
        counts = {item.kind.value: item.value for item in candidate.context}
        assert counts[CandidateEvidenceKind.LOCAL_KNOWN_MAKER_WORK_COUNT.value] == 3
        assert counts[CandidateEvidenceKind.LOCAL_MAKER_DAY_GROUP_SIZE.value] == 3
    database.dispose()


def test_candidate_queries_do_not_persist_candidate_rows_or_history(tmp_path: Path) -> None:
    database = Database(tmp_path / "metadata.sqlite3")
    database.initialize()
    store = MetadataStore(database)
    now = datetime(2026, 8, 4, tzinfo=UTC)
    store.save(
        make_work("RJ01636949"),
        None,
        source="current",
        fetched_at=now,
        regist_datetime=datetime(2026, 7, 7, tzinfo=UTC),
    )
    store.save(
        make_work("RJ01637033"),
        None,
        source="current",
        fetched_at=now,
        regist_datetime=datetime(2026, 7, 7, tzinfo=UTC),
    )
    service = CandidateRelationService(store, clock=lambda: now)
    before = _metadata_row_counts(database)
    first = service.for_work("RJ01636949")
    middle = _metadata_row_counts(database)
    second = service.for_work("RJ01636949")
    after = _metadata_row_counts(database)

    assert first.candidates and second.candidates
    assert before == middle == after
    assert not {"candidate", "candidate_relation", "candidate_observation"} & set(
        inspect(database._engine).get_table_names()
    )
    database.dispose()


def _metadata_row_counts(database: Database) -> tuple[int, int]:
    with database.session() as session:
        return (
            session.query(WorkMetadataCache).count(),
            session.query(MetadataObservation).count(),
        )
