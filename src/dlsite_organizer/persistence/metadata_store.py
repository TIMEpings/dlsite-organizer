"""Persistence for current metadata cache and append-only observations."""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from itertools import batched
from typing import cast

from sqlalchemy import (
    Boolean,
    DateTime,
    Integer,
    String,
    Text,
    UniqueConstraint,
    and_,
    bindparam,
    case,
    func,
    or_,
    select,
    text,
    tuple_,
)
from sqlalchemy.dialects.sqlite import Insert, insert
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from dlsite_organizer.domain.bonus import (
    AJAX_TITLE_CROSS_VALIDATION,
    BonusEvidenceSnapshot,
    BonusListingSnapshot,
    BonusMatch,
)
from dlsite_organizer.domain.candidate import CandidateSnapshotSource, KnownWorkSnapshot
from dlsite_organizer.domain.manual_review import (
    CandidateEvidenceSnapshot,
    ManualRelationType,
    canonical_pair,
)
from dlsite_organizer.domain.relation import Confidence
from dlsite_organizer.domain.work import (
    AgeCategory,
    Availability,
    TranslationAttribution,
    Work,
    WorkLanguage,
    normalize_age_category,
    normalize_language_code,
)
from dlsite_organizer.persistence.database import Base, Database
from dlsite_organizer.persistence.manual_reviews import ManualRelationReviewRecord
from dlsite_organizer.providers.dlsite.sources import TranslationInfoSource

logger = logging.getLogger(__name__)
BONUS_SCAN_CACHE_SOURCE = "DLSITE_BONUS_SCAN"


class WorkMetadataCache(Base):
    __tablename__ = "work_metadata_cache"
    workno: Mapped[str] = mapped_column(String(16), primary_key=True)
    title: Mapped[str] = mapped_column(String)
    maker_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    maker_name: Mapped[str | None] = mapped_column(String, nullable=True)
    release_date: Mapped[date | None] = mapped_column(nullable=True)
    regist_datetime: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    work_regist_datetime: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    series_name: Mapped[str | None] = mapped_column(String, nullable=True)
    cvs_json: Mapped[str] = mapped_column(Text, default="[]")
    tags_json: Mapped[str] = mapped_column(Text, default="[]")
    cover_url: Mapped[str | None] = mapped_column(String, nullable=True)
    availability: Mapped[str] = mapped_column(String(32), default=Availability.UNKNOWN.value)
    source_section: Mapped[str | None] = mapped_column(String(32), nullable=True)
    translation_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    age_category: Mapped[str | None] = mapped_column(String(32), nullable=True)
    language: Mapped[str | None] = mapped_column(String(32), nullable=True)
    translation_attribution_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    core_source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    metadata_source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source: Mapped[str] = mapped_column(String(64))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MetadataObservation(Base):
    __tablename__ = "metadata_observations"
    __table_args__ = (UniqueConstraint("id", name="uq_metadata_observation_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workno: Mapped[str] = mapped_column(String(16), index=True)
    title: Mapped[str] = mapped_column(String)
    maker_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    maker_name: Mapped[str | None] = mapped_column(String, nullable=True)
    release_date: Mapped[date | None] = mapped_column(nullable=True)
    regist_datetime: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    work_type: Mapped[str | None] = mapped_column(String, nullable=True)
    age_category: Mapped[str | None] = mapped_column(String, nullable=True)
    availability: Mapped[str] = mapped_column(String(32), default=Availability.UNKNOWN.value)
    source: Mapped[str] = mapped_column(String(64))
    translation_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    bonus_evidence_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    bonus_listing_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    series_name: Mapped[str | None] = mapped_column(String, nullable=True)
    cvs_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    tags_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    language: Mapped[str | None] = mapped_column(String(32), nullable=True)
    translation_attribution_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    core_source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    metadata_source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)

    @property
    def bonus_evidence(self) -> BonusEvidenceSnapshot | None:
        """Decode the optional typed bonus snapshot without changing legacy rows."""
        return _parse_bonus_evidence(self.bonus_evidence_json)

    @property
    def bonus_listing(self) -> BonusListingSnapshot | None:
        if self.bonus_listing_json is None:
            return None
        try:
            return BonusListingSnapshot.model_validate_json(self.bonus_listing_json)
        except ValueError:
            logger.warning("Ignoring malformed bonus listing observation %s", self.id)
            return None

    @property
    def cvs(self) -> tuple[str, ...] | None:
        """Return observed CVs, preserving NULL as not observed."""
        return _parse_string_list(self.cvs_json)

    @property
    def tags(self) -> tuple[str, ...] | None:
        """Return observed tags, preserving NULL as not observed."""
        return _parse_string_list(self.tags_json)

    @property
    def cv_names(self) -> tuple[str, ...] | None:
        return self.cvs

    @property
    def tag_names(self) -> tuple[str, ...] | None:
        return self.tags

    @property
    def translation_attribution(self) -> TranslationAttribution | None:
        return _parse_translation_attribution(self.translation_attribution_json)


class LimitedBonusRelationRecord(Base):
    __tablename__ = "limited_bonus_relations"
    main_workno: Mapped[str] = mapped_column(String(16), primary_key=True)
    bonus_workno: Mapped[str] = mapped_column(String(16), primary_key=True)
    evidence_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    match_json: Mapped[str] = mapped_column(Text)


@dataclass(frozen=True, slots=True)
class CachedMetadata:
    work: Work
    translation_info: TranslationInfoSource | None
    source: str
    fetched_at: datetime
    regist_datetime: datetime | None = None
    translation_attribution: TranslationAttribution | None = None
    core_source: str | None = None
    metadata_source: str | None = None
    bonus_evidence: BonusEvidenceSnapshot | None = None
    bonus_observed_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class BonusObservation:
    """Local-only historical bonus evidence tied to one observation row."""

    observation_id: int
    workno: str
    observed_at: datetime
    source: str
    evidence: BonusEvidenceSnapshot | None


@dataclass(frozen=True, slots=True)
class RelationObservation:
    """Detached historical fields needed by the explicit relation evaluator."""

    id: int
    workno: str
    translation_json: str | None
    source: str
    observed_at: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class MetadataSample:
    """One listing as seen in a provider response, before applying cache precedence."""

    work: Work
    translation_info: TranslationInfoSource | None
    source: str
    observed_at: datetime
    work_type: str | None = None
    age_category: str | int | None = None
    regist_datetime: datetime | None = None
    translation_attribution: TranslationAttribution | None = None
    core_source: str | None = None
    metadata_source: str | None = None
    bonus_evidence: BonusEvidenceSnapshot | None = None
    bonus_listing: BonusListingSnapshot | None = None

    def common_fields(self) -> dict[str, object]:
        work = self.work
        return dict(
            workno=work.workno, title=work.title, maker_id=work.maker_id,
            maker_name=work.maker_name, release_date=work.release_date,
            regist_datetime=_as_utc(self.regist_datetime or work.regist_datetime),
            series_name=work.series_name, cvs_json=json.dumps(work.cvs, ensure_ascii=False),
            tags_json=json.dumps(work.tags, ensure_ascii=False),
            availability=work.availability.value,
            age_category=_storage_age_category(self.age_category, work.age_category),
            language=_storage_language(work.language),
            translation_json=(
                self.translation_info.model_dump_json() if self.translation_info else None
            ),
            translation_attribution_json=(
                self.translation_attribution.model_dump_json()
                if self.translation_attribution else None
            ),
            core_source=self.core_source, metadata_source=self.metadata_source,
        )


class MetadataStore:
    def __init__(self, database: Database) -> None:
        self._database = database
        self._database.initialize_metadata()

    def get(self, workno: str) -> CachedMetadata | None:
        return self.get_many((workno,)).get(workno)

    def get_many(self, worknos: Sequence[str]) -> dict[str, CachedMetadata]:
        """Return the usable cache entries and each work's latest bonus observation."""
        if not worknos:
            return {}
        model = MetadataObservation
        latest_bonus = (
            select(model.id)
            .where(
                model.workno == WorkMetadataCache.workno,
                model.bonus_evidence_json.is_not(None),
            )
            .order_by(model.observed_at.desc(), model.id.desc())
            .limit(1)
            .correlate(WorkMetadataCache)
            .scalar_subquery()
        )
        statement = select(
            WorkMetadataCache, model.bonus_evidence_json, model.observed_at
        ).outerjoin(model, model.id == latest_bonus)
        result = {}
        try:
            with self._database.session() as session:
                for batch in batched(worknos, 500):
                    rows = session.execute(statement.where(WorkMetadataCache.workno.in_(batch)))
                    for row, bonus_json, observed_at in rows:
                        try:
                            result[row.workno] = self._decode_cache(row, bonus_json, observed_at)
                        except (ValueError, TypeError):
                            logger.warning(
                                "Ignoring malformed cache for %s", row.workno, exc_info=True
                            )
        except Exception:
            logger.exception("Metadata cache read failed for %d works", len(worknos))
        return result

    @staticmethod
    def _decode_cache(
        row: WorkMetadataCache,
        bonus_json: str | None,
        bonus_observed_at: datetime | None,
    ) -> CachedMetadata:
        translation = (
            TranslationInfoSource.model_validate(json.loads(row.translation_json))
            if row.translation_json
            else None
        )
        work = Work(
            workno=row.workno,
            title=row.title,
            maker_id=row.maker_id,
            maker_name=row.maker_name,
            release_date=row.release_date,
            regist_datetime=_as_utc(row.work_regist_datetime),
            series_name=row.series_name,
            cvs=list(_parse_string_list(row.cvs_json) or ()),
            tags=list(_parse_string_list(row.tags_json) or ()),
            language=normalize_language_code(row.language),
            age_category=normalize_age_category(row.age_category),
            cover_url=row.cover_url,
            availability=Availability(row.availability),
            source_section=row.source_section,
        )
        fetched_at = _as_utc(row.fetched_at)
        if fetched_at is None:
            raise ValueError("cached metadata is missing fetched_at")
        return CachedMetadata(
            work,
            translation,
            row.source,
            fetched_at,
            _as_utc(row.regist_datetime),
            _parse_translation_attribution(row.translation_attribution_json),
            row.core_source,
            row.metadata_source,
            _parse_bonus_evidence(bonus_json),
            _as_utc(bonus_observed_at),
        )

    def list_observations(self, workno: str) -> tuple[MetadataObservation, ...]:
        """Return historical rows in deterministic observation order."""
        try:
            with self._database.session() as session:
                rows = session.scalars(
                    select(MetadataObservation)
                    .where(MetadataObservation.workno == workno)
                    .order_by(
                        MetadataObservation.observed_at.asc(),
                        MetadataObservation.id.asc(),
                    )
                ).all()
                for row in rows:
                    row.observed_at = _as_utc(row.observed_at)  # type: ignore[assignment]
                    row.regist_datetime = _as_utc(row.regist_datetime)
                return tuple(rows)
        except Exception:
            logger.exception("Metadata observations read failed for %s", workno)
            return ()

    def list_bonus_observations(self, workno: str) -> tuple[BonusObservation, ...]:
        """Return typed bonus evidence from local history without provider calls."""
        return tuple(
            BonusObservation(
                observation_id=row.id,
                workno=row.workno,
                observed_at=row.observed_at,
                source=row.source,
                evidence=_parse_bonus_evidence(row.bonus_evidence_json),
            )
            for row in self.list_observations(workno)
        )

    def list_limited_bonus_matches(
        self, workno: str, *, as_bonus: bool = False,
    ) -> tuple[BonusMatch, ...]:
        column = (
            LimitedBonusRelationRecord.bonus_workno if as_bonus
            else LimitedBonusRelationRecord.main_workno
        )
        with self._database.session() as session:
            payloads = session.scalars(
                select(LimitedBonusRelationRecord.match_json).where(column == workno)
            ).all()
        return tuple(BonusMatch.model_validate_json(payload) for payload in payloads)

    def save_limited_bonus_matches(self, matches: tuple[BonusMatch, ...]) -> tuple[BonusMatch, ...]:
        """Retain the best evidence in input order, serialized with manual decisions."""
        if not matches:
            return ()
        saved = []
        table = LimitedBonusRelationRecord
        upsert = _bonus_upsert()
        with self._database.session() as session:
            automatic = any(match.automatically_linked for match in matches)
            if automatic:
                session.execute(text("BEGIN IMMEDIATE"))
            has_reviews = automatic and bool(session.scalar(text(
                "SELECT 1 FROM sqlite_master "
                "WHERE name = 'manual_relation_reviews' AND type = 'table'"
            )))
            for batch in _bonus_batches(matches):
                if has_reviews:
                    _apply_bonus_reviews(session, batch)
                rows = []
                for (main, bonus), match in batch.items():
                    assert match.observed_at is not None
                    rows.append({
                        "main_workno": main,
                        "bonus_workno": bonus,
                        "evidence_at": _as_utc(match.observed_at),
                        "match_json": match.model_dump_json(),
                        "is_direct": match.relation.confidence is Confidence.CONFIRMED,
                        "is_auto": match.automatically_linked,
                    })
                session.connection().execute(upsert, rows)
                # ON CONFLICT can keep the previous row. Read those too, in caller order.
                retained = {
                    (main, bonus): payload
                    for main, bonus, payload in session.execute(
                        select(table.main_workno, table.bonus_workno, table.match_json).where(
                            tuple_(table.main_workno, table.bonus_workno).in_(list(batch))
                        )
                    )
                }
                saved.extend(BonusMatch.model_validate_json(retained[key]) for key in batch)
            session.commit()
        return tuple(saved)

    @staticmethod
    def _bonus_candidate_codes(maker_id: str, regist_date: date, days: int):
        radius = timedelta(days=days)
        first = regist_date - min(regist_date - date.min, radius)
        last = regist_date + min(date.max - regist_date, radius)

        def matching(model):
            day = func.coalesce(model.release_date, func.date(model.regist_datetime))
            return select(model.workno).where(
                model.maker_id == maker_id,
                model.workno.like("RJ%"),
                day.between(first.isoformat(), last.isoformat()),
            )

        return matching(WorkMetadataCache).union(matching(MetadataObservation))

    def list_bonus_candidate_summaries(
        self, maker_id: str, regist_date: date, *, days: int
    ) -> tuple[KnownWorkSnapshot, ...]:
        """Read the current summaries of works observed inside the registration window."""
        return self._known_work_summaries(self._bonus_candidate_codes(maker_id, regist_date, days))

    def same_day_bonus_codes(self, maker_id: str, regist_date: date) -> set[str]:
        """Include same-day historical sightings even if newer metadata has a different date."""
        with self._database.session() as session:
            return set(session.scalars(self._bonus_candidate_codes(maker_id, regist_date, 0)))

    def latest_bonus_listings(self, worknos: tuple[str, ...]) -> dict[str, MetadataObservation]:
        """Get the latest AJAX listing observation for each requested local work."""
        with self._database.session() as session:
            return {
                row.workno: row
                for batch in batched(worknos, 500)
                for row in session.scalars(self._latest_bonus_listing_query(
                    MetadataObservation.workno.in_(batch)
                ))
            }

    def latest_bonus_listings_in_ranges(
        self, bounds: tuple[tuple[str, str], ...]
    ) -> Iterator[MetadataObservation]:
        """Read cached listings within fixed-width RJ intervals."""
        workno = MetadataObservation.workno
        conditions = [
            and_(workno.between(first, last), func.length(workno) == len(first))
            for first, last in bounds
        ]
        with self._database.session() as session:
            yield from session.scalars(
                self._latest_bonus_listing_query(or_(*conditions))
                .order_by(workno)
                .execution_options(yield_per=500)
            )

    @staticmethod
    def _latest_bonus_listing_query(condition):
        model = MetadataObservation
        ranked = select(
            model.id,
            func.row_number().over(
                partition_by=model.workno,
                order_by=(model.observed_at.desc(), model.id.desc()),
            ).label("position"),
        ).where(condition, model.bonus_listing_json.is_not(None)).subquery()
        return select(model).join(ranked, model.id == ranked.c.id).where(ranked.c.position == 1)

    def list_all_observations(self) -> tuple[MetadataObservation, ...]:
        """Return all persisted observations for historical relation derivation."""
        try:
            with self._database.session() as session:
                rows = session.scalars(
                    select(MetadataObservation).order_by(
                        MetadataObservation.observed_at.asc(), MetadataObservation.id.asc()
                    )
                ).all()
                for row in rows:
                    row.observed_at = _as_utc(row.observed_at)  # type: ignore[assignment]
                return tuple(rows)
        except Exception:
            logger.exception("All metadata observations read failed")
            return ()

    def list_known_work_summaries(self) -> tuple[KnownWorkSnapshot, ...]:
        """Return one latest local metadata snapshot per known work.

        Current cache rows take precedence.  A work without a current cache is
        represented by its most recently observed historical row instead.
        """
        return self._known_work_summaries()

    def _known_work_summaries(self, worknos=None, *, session=None) -> tuple[KnownWorkSnapshot, ...]:
        """Keep cache/newest-valid-observation authority for a constrained universe."""
        try:
            with (self._database.session() if session is None else nullcontext(session)) as session:
                current = WorkMetadataCache
                history = MetadataObservation
                cache_query = select(
                    current.workno, current.title, current.maker_id, current.maker_name,
                    current.regist_datetime, current.fetched_at,
                )
                observation_query = select(
                    history.workno, history.title, history.maker_id, history.maker_name,
                    history.regist_datetime, history.observed_at,
                ).order_by(history.observed_at.desc(), history.id.desc())
                if worknos is not None:
                    cache_query = cache_query.where(current.workno.in_(worknos))
                    observation_query = observation_query.where(history.workno.in_(worknos))

                # Read only the summary columns. Earlier valid history remains
                # eligible when a cached or newer row cannot be decoded.
                snapshots: dict[str, KnownWorkSnapshot] = {}
                for query, source in (
                    (cache_query, CandidateSnapshotSource.CURRENT_CACHE),
                    (observation_query, CandidateSnapshotSource.HISTORICAL_OBSERVATION),
                ):
                    for row in session.execute(query.execution_options(yield_per=500)):
                        if row.workno in snapshots:
                            continue
                        try:
                            snapshots[row.workno] = KnownWorkSnapshot(
                                **row._mapping, source=source
                            )
                        except ValueError:
                            logger.warning("Ignoring malformed %s for %s", source, row.workno)
                return tuple(sorted(snapshots.values(), key=lambda item: item.workno))
        except Exception:
            logger.exception("Known metadata summary read failed")
            return ()

    def list_relation_candidate_summaries(self, workno: str) -> tuple[KnownWorkSnapshot, ...]:
        """Load the source and its maker context, across all registration dates.

        Candidate policy/evidence remain in the service. Historical maker matches
        only constrain work identities: complete effective snapshots are then
        selected using the same authority rules as the full-universe API.
        """
        from dlsite_organizer.services.candidate_relations import (
            maker_identity_key,
            normalize_maker_name,
        )

        source = next(iter(self._known_work_summaries((workno,))), None)
        if source is None or (identity := maker_identity_key(source)) is None:
            return (source,) if source is not None else ()
        try:
            with self._database.session() as session:
                # This stateless function reproduces Python's NFKC/strip rule.
                # It stores no metadata or derived results and changes no schema.
                connection = cast(
                    sqlite3.Connection, session.connection().connection.driver_connection
                )
                connection.create_function(
                    "dlsite_normalize_maker_name", 1, normalize_maker_name, deterministic=True
                )
                def matching_maker(model):
                    if identity[0] == "id":
                        return model.maker_id == identity[1]
                    return (
                        or_(model.maker_id.is_(None), model.maker_id == "")
                        & (func.dlsite_normalize_maker_name(model.maker_name) == identity[1])
                    )
                worknos = select(WorkMetadataCache.workno).where(
                    matching_maker(WorkMetadataCache)
                ).union(
                    select(MetadataObservation.workno).where(matching_maker(MetadataObservation))
                )
                # Execute on this connection so its normalization function is
                # available for both constrained reads, even with pooled callers.
                snapshots = self._known_work_summaries(worknos, session=session)
            return tuple(item for item in snapshots if maker_identity_key(item) == identity)
        except Exception:
            logger.exception("Relation candidate context read failed for %s", workno)
            return ()

    def list_relation_observations(self, workno: str) -> tuple[RelationObservation, ...]:
        """Load only outgoing or potentially incoming historical evidence.

        JSON filtering is a recall seam, never a confirmation decision. The
        existing DTO and topology evaluator still validate every selected row.
        """
        try:
            with self._database.session() as session:
                rows = session.execute(
                    select(
                        MetadataObservation.id, MetadataObservation.workno,
                        MetadataObservation.translation_json, MetadataObservation.source,
                        MetadataObservation.observed_at,
                    ).where(_relation_context_predicate(MetadataObservation, workno)).order_by(
                        MetadataObservation.observed_at.asc(), MetadataObservation.id.asc()
                    )
                )
                return tuple(
                    RelationObservation(row.id, row.workno, row.translation_json, row.source,
                                        cast(datetime, _as_utc(row.observed_at)))
                    for row in rows
                )
        except Exception:
            # Preserve the existing list_all_observations read-error contract.
            logger.exception("Relation observations read failed for %s", workno)
            return ()

    def latest_translation_observation(self, workno: str) -> MetadataObservation | None:
        """Read the latest translation snapshot by exact work number."""
        model = MetadataObservation
        with self._database.session() as session:
            row = session.scalar(
                select(model).where(model.workno == workno, model.translation_json.is_not(None))
                .order_by(model.observed_at.desc(), model.id.desc()).limit(1)
            )
            if row is not None:
                row.observed_at = cast(datetime, _as_utc(row.observed_at))
            return row

    def list_current_relation_pairs_for_work(self, workno: str) -> tuple[tuple[str, str], ...]:
        """Return only the current explicit pairs involving this work."""
        return self._current_relation_pairs(workno)

    def list_current_relation_pairs(self) -> tuple[tuple[str, str], ...]:
        """Return canonical pairs from current cached explicit relations."""
        return self._current_relation_pairs(None)

    def _current_relation_pairs(self, workno: str | None) -> tuple[tuple[str, str], ...]:
        from dlsite_organizer.services.translation_relations import TranslationRelationService

        model = WorkMetadataCache
        query = select(model.workno, model.translation_json).where(
            model.translation_json.is_not(None)
        )
        if workno is not None:
            query = query.where(_relation_context_predicate(model, workno))
        translator = TranslationRelationService()
        pairs: set[tuple[str, str]] = set()
        try:
            with self._database.session() as session:
                for row in session.execute(query):
                    if not row.translation_json:
                        continue
                    try:
                        info = TranslationInfoSource.model_validate_json(row.translation_json)
                        for relation in translator.analyze(row.workno, info).relations:
                            codes = relation.source_workno, relation.target_workno
                            if workno is None or workno in codes:
                                left, right = sorted(codes)
                                pairs.add((left, right))
                    except Exception:
                        logger.warning("Skipping invalid translations for %s", row.workno)
            return tuple(sorted(pairs))
        except Exception:
            logger.exception("Current relation read failed")
            return ()

    def save(
        self,
        work: Work,
        translation_info: TranslationInfoSource | None,
        *,
        source: str,
        fetched_at: datetime | None = None,
        work_type: str | None = None,
        age_category: str | int | None = None,
        regist_datetime: datetime | None = None,
        translation_attribution: TranslationAttribution | None = None,
        core_source: str | None = None,
        metadata_source: str | None = None,
        from_bonus_scan: bool = False,
    ) -> None:
        sample = MetadataSample(
            work=work, translation_info=translation_info, source=source,
            observed_at=fetched_at or datetime.now(UTC), work_type=work_type,
            age_category=age_category, regist_datetime=regist_datetime,
            translation_attribution=translation_attribution, core_source=core_source,
            metadata_source=metadata_source,
        )
        self.record((sample,), observe=False, from_bonus_scan=from_bonus_scan)

    def append_observation(
        self,
        work: Work,
        translation_info: TranslationInfoSource | None,
        *,
        source: str,
        observed_at: datetime | None = None,
        work_type: str | None = None,
        age_category: str | int | None = None,
        regist_datetime: datetime | None = None,
        bonus_evidence: BonusEvidenceSnapshot | None = None,
        bonus_listing: BonusListingSnapshot | None = None,
        translation_attribution: TranslationAttribution | None = None,
        core_source: str | None = None,
        metadata_source: str | None = None,
    ) -> None:
        sample = MetadataSample(
            work=work, translation_info=translation_info, source=source,
            observed_at=observed_at or datetime.now(UTC), work_type=work_type,
            age_category=age_category, regist_datetime=regist_datetime,
            translation_attribution=translation_attribution, core_source=core_source,
            metadata_source=metadata_source, bonus_evidence=bonus_evidence,
            bonus_listing=bonus_listing,
        )
        self.record((sample,), cache=False)

    def record(
        self,
        samples: Sequence[MetadataSample],
        *,
        cache: bool = True,
        observe: bool = True,
        from_bonus_scan: bool = False,
    ) -> None:
        """Commit a single response before requesting the next one."""
        if not samples:
            return
        try:
            writes = list(_metadata_writes(
                samples, cache=cache, observe=observe, from_bonus_scan=from_bonus_scan,
            ))
            with self._database.session() as session:
                try:
                    for statement, rows in writes:
                        session.connection().execute(statement, rows)
                except (IntegrityError, DataError, UnicodeError):
                    # Only isolate invalid rows after a known rollback. Do not
                    # retry locked databases or indeterminate commits.
                    session.rollback()
                    _write_individually(session, writes)
                    return
                session.commit()
        except Exception:
            logger.exception("Metadata persistence failed for %s", [s.work.workno for s in samples])


type _MetadataWrite = tuple[Insert, list[dict[str, object]]]


def _write_individually(session: Session, writes: Sequence[_MetadataWrite]) -> None:
    for statement, rows in writes:
        for row in rows:
            try:
                session.connection().execute(statement, row)
                session.commit()
            except (IntegrityError, DataError, UnicodeError):
                session.rollback()
                logger.exception("Skipping invalid metadata for %s", row["workno"])


def _metadata_writes(
    samples: Sequence[MetadataSample], *, cache: bool, observe: bool, from_bonus_scan: bool,
) -> Iterator[_MetadataWrite]:
    """Serialize shared columns once, preserving the original source in history."""
    caches: list[dict[str, object]] = []
    observations: list[dict[str, object]] = []
    for sample in samples:
        common = sample.common_fields()
        timestamp = _as_utc(sample.observed_at)
        if cache:
            caches.append(dict(
                **common,
                work_regist_datetime=_as_utc(sample.work.regist_datetime),
                cover_url=sample.work.cover_url, source_section=sample.work.source_section,
                source=BONUS_SCAN_CACHE_SOURCE if from_bonus_scan else sample.source,
                fetched_at=timestamp,
            ))
        if observe:
            observations.append(dict(
                **common,
                source=sample.source, observed_at=timestamp, work_type=sample.work_type,
                bonus_evidence_json=(
                    sample.bonus_evidence.model_dump_json() if sample.bonus_evidence else None
                ),
                bonus_listing_json=(
                    sample.bonus_listing.model_dump_json() if sample.bonus_listing else None
                ),
            ))


    if caches:
        table = WorkMetadataCache
        statement = insert(table)
        newer = statement.excluded.fetched_at >= table.fetched_at
        scan = table.source == BONUS_SCAN_CACHE_SOURCE
        # Scans may only refresh previous scans. Ordinary lookups can
        # replace even newer scan data with full listing metadata.
        update = statement.on_conflict_do_update(
            index_elements=[table.workno],
            set_={k: statement.excluded[k] for k in caches[0] if k != "workno"},
            where=(newer & scan) if from_bonus_scan else (newer | scan),
        )
        yield update, caches
    if observations:
        yield insert(MetadataObservation), observations


type _BonusBatch = dict[tuple[str, str], BonusMatch]


def _bonus_batches(matches: tuple[BonusMatch, ...]) -> Iterator[_BonusBatch]:
    """Bound SQLite parameters and keep each intermediate result for duplicate pairs."""
    batch: _BonusBatch = {}
    for match in matches:
        key = match.relation.source_workno, match.relation.target_workno
        if key in batch or len(batch) >= 400:
            yield batch
            batch = {}
        batch[key] = match
    if batch:
        yield batch


def _bonus_upsert() -> Insert:
    table = LimitedBonusRelationRecord
    statement = insert(table)
    incoming = statement.excluded
    was_direct = func.json_extract(table.match_json, "$.relation.confidence") == "confirmed"
    was_auto = (
        func.json_extract(table.match_json, "$.relation.detection_source")
        == AJAX_TITLE_CROSS_VALIDATION
    )
    direct = bindparam("is_direct", type_=Boolean)
    automatic = bindparam("is_auto", type_=Boolean)
    return statement.on_conflict_do_update(
        index_elements=[table.main_workno, table.bonus_workno],
        set_={"evidence_at": incoming.evidence_at, "match_json": incoming.match_json},
        where=(~was_direct | direct) & (~was_auto | direct | automatic) & (
            (incoming.evidence_at > table.evidence_at)
            | (~was_direct & direct)
            | (~was_auto & automatic)
        ),
    )


def _apply_bonus_reviews(session: Session, batch: _BonusBatch) -> None:
    """Recheck manual decisions under the writer lock before promoting any pair."""
    pairs = {canonical_pair(*pair) for pair, match in batch.items() if match.automatically_linked}
    if not pairs:
        return
    reviews = ManualRelationReviewRecord
    events: dict[tuple[str, str], list[ManualRelationReviewRecord]] = {}
    for row in session.scalars(select(reviews).where(
        tuple_(reviews.workno_a, reviews.workno_b).in_(list(pairs))
    )):
        events.setdefault((row.workno_a, row.workno_b), []).append(row)
    for pair, match in batch.items():
        if not match.automatically_linked:
            continue
        history = events.get(canonical_pair(*pair), ())
        if _blocks_automatic_bonus(history, *pair):
            source = next(
                (item.attributes["source"] for item in match.relation.evidence
                 if "source" in item.attributes),
                "DLSITE_PRODUCT_INFO_AJAX",
            )
            relation = match.relation.model_copy(update={"detection_source": source})
            batch[pair] = match.model_copy(update={"relation": relation})


def _blocks_automatic_bonus(
    events: Sequence[ManualRelationReviewRecord],
    main: str,
    bonus: str,
) -> bool:
    for event in events:
        try:
            snapshot = CandidateEvidenceSnapshot.model_validate_json(event.evidence_snapshot_json)
        except ValueError:
            return True
        scopes = [item for item in snapshot.context if "limited_bonus_main" in item]
        if scopes:
            if any(
                item.get("limited_bonus_main") == main
                and item.get("limited_bonus_candidate") == bonus for item in scopes
            ):
                return True
            continue
        if event.relation_type == ManualRelationType.LIMITED_BONUS_OF:
            if event.target_workno == main and event.subject_workno == bonus:
                return True
            continue
        # An unscoped review of this pair may concern a competing relation.
        return True
    return False


def _relation_context_predicate(model, workno: str):
    # Decode before matching: escaped JSON, lowercase prefixes, and surrounding
    # whitespace must not hide an incoming reference. Invalid JSON is safe and
    # cannot establish an edge. Extra string fields can only add false positives.
    values = func.json_tree(
        case((func.json_valid(model.translation_json), model.translation_json), else_="{}")
    ).table_valued("value", "type")
    references = select(1).select_from(values).where(
        values.c.type == "text", func.instr(func.upper(values.c.value), workno) > 0
    ).exists()
    # A row with no translation payload cannot contribute either direction.
    return and_(
        model.translation_json.is_not(None),
        or_(func.instr(func.upper(model.workno), workno) > 0, references),
    )


def _as_utc(value: datetime | None) -> datetime | None:
    """Normalize datetimes before SQLite strips timezone metadata.

    DLsite's current ``regist_date`` source values are naive timestamps.  The
    application contract treats those values as UTC rather than silently using
    the machine's local timezone.
    """
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _parse_bonus_evidence(value: str | None) -> BonusEvidenceSnapshot | None:
    """Parse a snapshot while treating absent/legacy or corrupt data as unknown."""
    if not value:
        return None
    try:
        return BonusEvidenceSnapshot.model_validate_json(value)
    except Exception:
        logger.warning("Ignoring malformed persisted bonus evidence snapshot", exc_info=True)
        return None


def _parse_string_list(value: str | None) -> tuple[str, ...] | None:
    """Decode a nullable JSON string list without turning corruption into data."""
    if value is None:
        return None
    try:
        decoded = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        logger.warning("Ignoring malformed persisted metadata string list", exc_info=True)
        return None
    if not isinstance(decoded, list):
        return None
    return tuple(
        dict.fromkeys(
            item.strip()
            for item in decoded
            if isinstance(item, str) and item.strip()
        )
    )


def _parse_translation_attribution(value: str | None) -> TranslationAttribution | None:
    if not value:
        return None
    try:
        return TranslationAttribution.model_validate_json(value)
    except Exception:
        logger.warning("Ignoring malformed persisted translation attribution", exc_info=True)
        return None


def _storage_age_category(
    value: str | int | AgeCategory | None,
    fallback: AgeCategory,
) -> str:
    if value is None:
        return fallback.value
    if isinstance(value, AgeCategory):
        return value.value
    return str(value).strip() or fallback.value


def _storage_language(value: WorkLanguage | str | None) -> str | None:
    if value is None:
        return None
    return value.value if isinstance(value, WorkLanguage) else str(value).strip() or None
