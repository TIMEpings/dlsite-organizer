"""User-initiated limited bonus discovery over local metadata and exact RJ lookups."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from functools import partial
from itertools import batched, chain
from time import monotonic, sleep
from typing import Protocol

from dlsite_organizer.domain.bonus import (
    AJAX_TITLE_CROSS_VALIDATION,
    DEFAULT_BONUS_DATE_TOLERANCE_DAYS,
    BonusCampaign,
    BonusEvidence,
    BonusEvidenceSnapshot,
    BonusListingSnapshot,
    BonusMatch,
)
from dlsite_organizer.domain.candidate import KnownWorkSnapshot
from dlsite_organizer.domain.manual_review import (
    CandidateEvidenceSnapshot,
    CandidateReviewOutcome,
    ManualRelationType,
    ManualReviewEvent,
    ManualReviewProvenance,
)
from dlsite_organizer.domain.relation import (
    Confidence,
    EvidenceType,
    RelationEvidence,
    RelationType,
    WorkRelation,
)
from dlsite_organizer.domain.work_code import WorkCode
from dlsite_organizer.persistence.metadata_store import (
    MetadataObservation,
    MetadataSample,
    MetadataStore,
)
from dlsite_organizer.providers.dlsite.client import (
    BONUS_BATCH_SIZE,
    DLSITE_ENRICHED_SOURCE,
    DLSITE_PRODUCT_INFO_AJAX,
    BonusBatchLookup,
    DlsiteWorkLookup,
)
from dlsite_organizer.providers.dlsite.exceptions import (
    DlsiteConnectionError,
    DlsiteHttpError,
    DlsiteParseError,
    WorkNotFoundError,
)
from dlsite_organizer.providers.dlsite.sources import TranslationInfoSource
from dlsite_organizer.services.bonus_scan import (
    BonusRange,
    BonusScanProgress,
    BonusScanSession,
    ObservedListing,
    RangeScan,
    Unverified,
)
from dlsite_organizer.services.bonus_scan import (
    bonus_range_count as bonus_range_count,
)
from dlsite_organizer.services.bonus_scan import (
    bonus_range_worknos as bonus_range_worknos,
)
from dlsite_organizer.services.manual_reviews import ManualReviewService

MAX_CANDIDATE_REQUESTS = 5
DEFAULT_RANGE_END = 100
MAX_BATCH_REQUESTS = DEFAULT_RANGE_END // BONUS_BATCH_SIZE
BONUS_REQUEST_INTERVAL = 10.0
BONUS_SEARCH_SECONDS = 240.0
_AJAX_SOURCES = {DLSITE_PRODUCT_INFO_AJAX, DLSITE_ENRICHED_SOURCE}


class BonusLookupProvider(Protocol):
    @property
    def supports_bonus_range(self) -> bool: ...

    def fetch_bonus_lookup(self, workno: str) -> DlsiteWorkLookup: ...
    def fetch_bonus_batch(self, worknos: tuple[str, ...]) -> BonusBatchLookup: ...


@dataclass(frozen=True, slots=True)
class BonusSearchRequest:
    main_workno: str
    maker_id: str | None
    regist_date: date | None
    candidate_workno: str = ""
    offsets: tuple[int, int] | None = None
    continue_online: bool = False
    local_only: bool = False
    main_evidence: BonusEvidenceSnapshot | None = None
    main_ajax_at: datetime | None = None
    main_evidence_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class BonusSearchResult:
    main_workno: str
    matches: tuple[BonusMatch, ...] = ()
    notices: tuple[str, ...] = ()
    cancelled: bool = False
    unmatched_entries: tuple[BonusEvidence, ...] = ()
    scan: BonusScanProgress | None = None
    campaigns: tuple[BonusCampaign, ...] = ()
    fresh_campaign_at: datetime | None = None
    used_local_results: bool = False
    requests: int = 0
    evaluated_at: datetime | None = None
    review_deferred: bool = False

    @property
    def has_reliable_match(self) -> bool:
        return any(_reliable(match) for match in self.matches)


@dataclass(frozen=True, slots=True)
class BonusPair:
    """Provider evidence plus the user's latest decision for this direction."""

    match: BonusMatch
    review: ManualReviewEvent | None = None

    @property
    def rejected(self) -> bool:
        return bool(self.review and self.review.outcome is CandidateReviewOutcome.NOT_RELATED)

    @property
    def confirmed(self) -> bool:
        return bool(self.review and self.review.outcome is CandidateReviewOutcome.RELATED)

    @property
    def automatically_linked(self) -> bool:
        return self.review is None and self.match.automatically_linked

    @property
    def pending(self) -> bool:
        if self.review is not None:
            return self.review.outcome is CandidateReviewOutcome.UNSURE
        return not (
            self.automatically_linked or self.match.relation.confidence is Confidence.CONFIRMED
        )

    def effective_match(self) -> BonusMatch:
        if not self.confirmed:
            return self.match
        assert self.review is not None
        relation = self.match.relation.model_copy(update={
            "confidence": Confidence.CONFIRMED,
            "detection_source": ManualReviewProvenance.MANUAL_USER_REVIEW.value,
            "evidence": [
                *self.match.relation.evidence,
                RelationEvidence(
                    evidence_type=EvidenceType.OTHER, description="本机人工确认",
                    attributes={"review_id": self.review.id},
                ),
            ],
        })
        return self.match.model_copy(update={"relation": relation})


def _review_direction(review: ManualReviewEvent) -> tuple[str, str] | None:
    # Non-RELATED legacy events cannot store subject/target. Our scoped review
    # snapshots carry direction without changing the generic review contract.
    for context in review.evidence_snapshot.context:
        main, bonus = context.get("limited_bonus_main"), context.get("limited_bonus_candidate")
        if isinstance(main, str) and isinstance(bonus, str) and {main, bonus} == {
            review.workno_a, review.workno_b,
        }:
            return main, bonus
    if (review.relation_type is ManualRelationType.LIMITED_BONUS_OF
            and review.target_workno and review.subject_workno
            and review.target_workno.startswith("RJ") and review.subject_workno.startswith("RJ")):
        return review.target_workno, review.subject_workno
    return None


def _rj(value: str) -> str:
    return str(WorkCode.parse(value, allowed_prefixes=("RJ",)))


def _translated(info: TranslationInfoSource | None, code: str) -> bool:
    return bool(info and (
        info.is_parent or info.is_child or info.is_translation_bonus_child
        or info.parent_workno or info.child_worknos
        or (info.original_workno and info.original_workno != code)
    ))


def _local_listing(row: MetadataObservation) -> ObservedListing | None:
    snapshot = row.bonus_listing
    if snapshot is None:
        return None
    try:
        info = TranslationInfoSource.model_validate_json(row.translation_json) if (
            row.translation_json is not None
        ) else None
    except ValueError:
        return None
    return ObservedListing(
        snapshot, info, row.observed_at.replace(tzinfo=UTC), row.source,
        _identity_conflict(snapshot, row.title, row.maker_id, row.release_date),
    )


def _identity_conflict(
    snapshot: BonusListingSnapshot, title: str | None, maker: str | None, day: date | None,
) -> bool:
    return any(
        observed is not None and other is not None and observed != other
        for observed, other in (
            (snapshot.title, title), (snapshot.maker_id, maker), (snapshot.regist_date, day),
        )
    )


@dataclass(slots=True)
class _OnlineSearch:
    """Share one deadline and one request gate across exact and batch lookups."""

    provider: BonusLookupProvider | None
    scan: RangeScan
    cancelled: Callable[[], bool]
    progress: Callable[[str], None]
    notices: list[str]
    deadline: float
    requests: int = 0

    @property
    def available(self) -> bool:
        return self.provider is not None

    def report(self, message: str) -> None:
        status = self.scan.progress(self.requests)
        self.progress(f"{status.describe()}\n{message}" if status else message)

    def _stop(self, code: str, exc: Exception) -> None:
        detail = (
            "无法读取 DLsite 返回的作品信息。" if isinstance(exc, DlsiteParseError) else str(exc)
        )
        self.notices.append(f"{code} · {detail} 已停止在线查询。")
        self.provider = None

    def _request[T](
        self, codes: tuple[str, ...], send: Callable[[], T], *, exact: bool = False,
    ) -> T | None:
        session = self.scan.session
        acquired = False
        try:
            while not self.cancelled() and monotonic() < self.deadline:
                acquired = session.request_lock.acquire(timeout=0.1)
                if acquired:
                    wait_until = min(session.next_request, self.deadline)
                    while (remaining := wait_until - monotonic()) > 0 and not self.cancelled():
                        sleep(min(0.1, remaining))
                    break
            if self.cancelled():
                return None
            if not acquired or monotonic() >= self.deadline:
                self.notices.append("已达在线搜索时间上限。")
                self.provider = None
                return None
            self.requests += 1
            span = self.scan.span
            if span is not None:
                self.scan.submitted.update(code for code in codes if code in span)
            session.next_request = monotonic() + BONUS_REQUEST_INTERVAL
            return send()
        except WorkNotFoundError:
            self.scan.mark_unverified(codes, Unverified.MISSING)
            if exact:
                self.notices.append(f"DLsite 未返回 {codes[0]} 的记录。")
        except (DlsiteConnectionError, DlsiteHttpError, DlsiteParseError) as exc:
            state = Unverified.MALFORMED if isinstance(exc, DlsiteParseError) else Unverified.FAILED
            self.scan.mark_unverified(codes, state)
            self._stop(codes[0], exc)
        finally:
            if acquired:
                session.request_lock.release()
        return None

    def fetch(self, code: str) -> DlsiteWorkLookup | None:
        provider = self.provider
        if provider is None:
            return None
        return self._request((code,), partial(provider.fetch_bonus_lookup, code), exact=True)

    def batches(self) -> Iterator[BonusBatchLookup]:
        provider = self.provider
        if provider is None or self.cancelled():
            return
        for index, batch in enumerate(batched(self.scan.pending(), BONUS_BATCH_SIZE)):
            if self.cancelled() or not self.available:
                break
            if not provider.supports_bonus_range:
                self.notices.append("该分类暂不支持批量查询，范围搜索只用本地记录。")
                break
            if index >= MAX_BATCH_REQUESTS:
                self.notices.append(f"已达 {MAX_BATCH_REQUESTS} 次范围请求上限，部分编号尚未查询。")
                break
            self.report("正在查找期限特典…")
            response = self._request(batch, partial(provider.fetch_bonus_batch, batch))
            if response is None:
                if not self.available or self.cancelled():
                    break
                continue
            self.scan.mark_unverified(
                (code for code in batch if code in response.missing), Unverified.MISSING,
            )
            self.scan.mark_unverified(
                (code for code in batch if code in response.malformed), Unverified.MALFORMED,
            )
            # Store usable rows even if a sibling in this response was malformed.
            yield response
            if response.malformed:
                self._stop(batch[0], DlsiteParseError())
                break


class BonusSearchService:
    def __init__(
        self,
        provider: BonusLookupProvider | None,
        store: MetadataStore | None,
        manual_reviews: ManualReviewService | None,
        *,
        clock: Callable[[], datetime],
        cache_ttl: timedelta,
        save_scan_metadata: bool = True,
        date_tolerance_days: int = DEFAULT_BONUS_DATE_TOLERANCE_DAYS,
        scan_session: BonusScanSession | None = None,
    ) -> None:
        self._provider = provider
        self._store = store
        self._manual_reviews = manual_reviews
        self._clock = clock
        self._cache_ttl = cache_ttl
        self._save_scan_metadata = save_scan_metadata
        self._date_tolerance_days = date_tolerance_days
        self._scan_session = scan_session if scan_session is not None else BonusScanSession()

    @property
    def can_review(self) -> bool:
        return self._manual_reviews is not None

    def pairs_for_work(
        self, code: str, *, as_bonus: bool = False,
        extra: tuple[BonusMatch, ...] = (),
    ) -> tuple[BonusPair, ...]:
        return self._pairs(code, self._reviews_for_work(code), as_bonus=as_bonus, extra=extra)

    def _pairs(
        self, code: str, reviews: dict[tuple[str, str], ManualReviewEvent], *,
        as_bonus: bool = False, extra: tuple[BonusMatch, ...] = (),
    ) -> tuple[BonusPair, ...]:
        matches: dict[tuple[str, str], BonusMatch] = {}
        for match in (
            *(self._store.list_limited_bonus_matches(code, as_bonus=as_bonus)
              if self._store else ()),
            *extra,
        ):
            key = (match.relation.source_workno, match.relation.target_workno)
            if key[int(as_bonus)] == code:
                previous = matches.get(key)
                if previous is None or _evidence_order(match) > _evidence_order(previous):
                    matches[key] = match
        for key, review in reviews.items():
            if key[int(as_bonus)] != code:
                continue
            # Includes legacy confirmations and evidence saved in the review
            # itself (for example, when the metadata cache was disabled).
            saved = next(
                (context["match"] for context in review.evidence_snapshot.context
                 if "limited_bonus_main" in context and "match" in context),
                None,
            )
            if saved is not None:
                saved_match = BonusMatch.model_validate(saved)
                current = matches.get(key)
                if current is None or _evidence_order(saved_match) > _evidence_order(current):
                    matches[key] = saved_match
            elif key not in matches and review.outcome is CandidateReviewOutcome.RELATED:
                matches[key] = BonusMatch(
                    relation=WorkRelation(
                        source_workno=key[0], target_workno=key[1],
                        relation_type=RelationType.LIMITED_BONUS, confidence=Confidence.UNKNOWN,
                        detection_source=review.provenance.value,
                    ),
                    title=key[1], observed_at=review.reviewed_at,
                )
        return tuple(
            BonusPair(match, reviews.get(key)) for key, match in matches.items()
            if key in reviews or match.automatically_linked
            or match.relation.confidence is Confidence.CONFIRMED
            or _within_date_tolerance(match, self._date_tolerance_days)
        )

    def _reviews_for_work(self, code: str) -> dict[tuple[str, str], ManualReviewEvent]:
        if self._manual_reviews is None:
            return {}
        events = sorted(self._manual_reviews.reviews_for_work(code),
                        key=lambda event: (event.reviewed_at, event.id or 0))
        decisions: dict[tuple[str, str], ManualReviewEvent] = {}
        legacy: dict[tuple[str, str], ManualReviewEvent] = {}
        for event in events:
            key = _review_direction(event)
            if any("limited_bonus_main" in context for context in event.evidence_snapshot.context):
                if key is not None:
                    decisions[key] = event
            else:
                legacy[event.workno_a, event.workno_b] = event
        for event in legacy.values():
            key = _review_direction(event)
            if key is not None:
                decisions.setdefault(key, event)
        return decisions

    def review_match(self, match: BonusMatch, outcome: CandidateReviewOutcome) -> None:
        if self._manual_reviews is None:
            raise RuntimeError("人工审阅数据库不可用。")
        main, bonus = _rj(match.relation.source_workno), _rj(match.relation.target_workno)
        previous = self._reviews_for_work(main).get((main, bonus))
        if previous is not None and previous.outcome is outcome:
            return
        related = outcome is CandidateReviewOutcome.RELATED
        self._manual_reviews.submit_review(
            main, bonus, outcome,
            relation_type=ManualRelationType.LIMITED_BONUS_OF if related else None,
            subject_workno=bonus if related else None,
            target_workno=main if related else None,
            evidence_snapshot=CandidateEvidenceSnapshot(
                supporting_evidence=tuple(
                    item.model_dump(mode="json") for item in match.relation.evidence
                ),
                context=({
                    "limited_bonus_main": main,
                    "limited_bonus_candidate": bonus,
                    "match": match.model_dump(mode="json"),
                },),
            ),
        )

    def search(
        self,
        request: BonusSearchRequest,
        *,
        cancelled: Callable[[], bool],
        progress: Callable[[str], None],
    ) -> BonusSearchResult:
        main = _rj(request.main_workno)
        range_codes = (
            BonusRange.from_offsets(main, request.offsets) if request.offsets is not None else None
        )
        manual = _rj(request.candidate_workno) if request.candidate_workno.strip() else None
        if manual and int(manual[2:]) == int(main[2:]):
            raise ValueError("候选特典编号须与本体编号不同。")

        store = self._store
        decisions = self._reviews_for_work(main)
        pairs = self._pairs(main, decisions)
        rejected = {pair.match.relation.target_workno for pair in pairs if pair.rejected}
        confirmed = {pair.match.relation.target_workno for pair in pairs if pair.confirmed}
        matches = {
            pair.match.relation.target_workno: pair.effective_match()
            for pair in pairs if not pair.rejected
        }
        notices: list[str] = []
        conflicting_reviews: set[str] = set()
        deadline = monotonic() + BONUS_SEARCH_SECONDS
        fresh_campaign_at: datetime | None = None
        scan = RangeScan(
            main, range_codes, self._scan_session, clock=self._clock, ttl=self._cache_ttl,
            keep_in_memory=not store or not self._save_scan_metadata,
        )
        online = _OnlineSearch(
            None if request.local_only else self._provider, scan, cancelled,
            progress, notices, deadline,
        )
        campaigns = _CampaignIndex((), scan.now)

        def result(
            *, used_local_results: bool = False, review_deferred: bool = False,
        ) -> BonusSearchResult:
            evaluated_at = self._clock()
            matched_entries = {
                match.entry.model_dump_json() for match in matches.values() if match.entry
            }
            return BonusSearchResult(
                main_workno=main,
                matches=tuple(sorted(matches.values(), key=lambda match: (
                    -_confidence_rank(match.relation.confidence),
                    abs(int(match.relation.target_workno[2:]) - int(main[2:])),
                    match.relation.target_workno,
                ))),
                notices=tuple(notices),
                cancelled=cancelled(),
                unmatched_entries=tuple(
                    campaign.entry for key, campaign in campaigns.latest.items()
                    if key not in matched_entries
                ),
                scan=scan.progress(online.requests, final=True),
                campaigns=tuple(campaigns.latest.values()),
                fresh_campaign_at=(
                    fresh_campaign_at if fresh_campaign_at is not None
                    and timedelta(0) <= evaluated_at - fresh_campaign_at < self._cache_ttl else None
                ),
                used_local_results=used_local_results,
                requests=online.requests,
                evaluated_at=evaluated_at,
                review_deferred=review_deferred,
            )

        if cancelled():
            return result()
        progress("正在读取本体与历史特典记录…")
        observations = store.list_bonus_observations(main) if store else ()
        observations_by_entry = [
            BonusCampaign(entry, row.observed_at, row.source)
            for row in observations if row.evidence is not None
            for entry in row.evidence.entries
        ]
        latest_evidence_at = next(
            (row.observed_at for row in reversed(observations) if row.evidence is not None), None
        )
        local_main = store.latest_bonus_listings((main,)).get(main) if store else None
        main_listing = _local_listing(local_main) if local_main is not None else None
        current_evidence = local_main.bonus_evidence if local_main is not None else None
        main_ajax_at = local_main.observed_at.replace(tzinfo=UTC) if local_main else None
        if request.main_ajax_at is not None:
            main_ajax_at = max(filter(None, (main_ajax_at, request.main_ajax_at)))
        if request.main_evidence is not None and request.main_evidence_at is not None:
            observations_by_entry.extend(
                BonusCampaign(entry, request.main_evidence_at, DLSITE_PRODUCT_INFO_AJAX)
                for entry in request.main_evidence.entries
            )
            latest_evidence_at = max(
                filter(None, (latest_evidence_at, request.main_evidence_at))
            )

        campaigns = _CampaignIndex(observations_by_entry, scan.now)
        if latest_evidence_at == main_ajax_at and scan.fresh(latest_evidence_at):
            fresh_campaign_at = latest_evidence_at

        cached_main = store.get(main) if store and main_listing is None else None
        legacy_main = None
        translation = main_listing.translation if main_listing else (
            cached_main.translation_info if cached_main else None
        )
        if store and main_listing is None and cached_main is None:
            legacy_main = next(iter(reversed(store.list_observations(main))), None)
            if legacy_main and legacy_main.translation_json:
                try:
                    translation = TranslationInfoSource.model_validate_json(
                        legacy_main.translation_json
                    )
                except ValueError:
                    notices.append("本体的历史翻译关系无法验证。")
                    return result()
        if _translated(translation, main):
            notices.append("该编号属于翻译条目，请使用本体的 RJ 编号搜索。")
            return result()

        maker = (main_listing.snapshot.maker_id if main_listing else None) or (
            cached_main.work.maker_id if cached_main else
            legacy_main.maker_id if legacy_main else request.maker_id
        ) or request.maker_id
        day = (main_listing.snapshot.regist_date if main_listing else None) or (
            cached_main.work.release_date if cached_main else
            legacy_main.release_date if legacy_main else request.regist_date
        ) or request.regist_date
        days = self._date_tolerance_days
        discovered: dict[str, BonusMatch] = {}
        listings: dict[str, ObservedListing] = {}
        local_listings: dict[str, ObservedListing] = {}

        def evaluate(code: str, listing: ObservedListing, *, cached: bool) -> bool:
            listings[code] = listing
            scan.observe(code, listing, cached=cached)
            if maker is not None and day is not None:
                match = _match(main, code, maker, day, days, listing, campaigns)
                if match is not None:
                    if code in rejected:
                        if match.relation.confidence in {Confidence.HIGH, Confidence.CONFIRMED}:
                            conflicting_reviews.add(code)
                            discovered[code] = match
                        return True
                    discovered[code] = match
                    return True
            discovered.pop(code, None)
            return False

        def evaluate_response(items: Iterable[tuple[str, DlsiteWorkLookup]]) -> set[str]:
            found: set[str] = set()
            retained: list[tuple[DlsiteWorkLookup, ObservedListing]] = []
            for code, lookup in items:
                listing = self._listing(lookup)
                if evaluate(code, listing, cached=False):
                    found.add(code)
                if self._save_scan_metadata or code in found:
                    retained.append((lookup, listing))
            self._record_listings(retained)
            return found

        def evaluate_local() -> list[str]:
            progress("正在检索本地候选…")
            local = store.list_bonus_candidate_summaries(maker, day, days=days) if (
                store and maker and day
            ) else ()
            summaries = {item.workno: item for item in local}
            explicit = campaigns.direct.keys()
            codes = explicit | set(summaries) | set(matches)
            if manual:
                codes.add(manual)
            ordered = sorted(
                (code for code in codes if int(code[2:]) != int(main[2:])),
                key=lambda code: (
                    code != manual,
                    code not in explicit,
                    code not in summaries or summaries[code].title not in campaigns.active_titles,
                    code not in summaries or summaries[code].title not in campaigns.by_title,
                    _date_distance(day, summaries.get(code)),
                    abs(int(code[2:]) - int(main[2:])),
                    code,
                ),
            )
            # The range query below already covers any candidates in that interval.
            outside = tuple(
                code for code in ordered if range_codes is None or code not in range_codes
            )
            rows = (
                store.latest_bonus_listings(outside)
                if store and outside and not cancelled() else {}
            )
            if store and range_codes is not None and not cancelled():
                for row in store.latest_bonus_listings_in_ranges(range_codes.listing_bounds()):
                    if cancelled():
                        break
                    if row.workno in range_codes:
                        rows[row.workno] = row
            local_listings.clear()
            extra = (rows.keys() | scan.session_listings.keys()).difference(ordered)
            for code in chain(ordered, sorted(extra, key=lambda code: int(code[2:]))):
                if cancelled():
                    break
                listing = _local_listing(rows[code]) if code in rows else None
                previous = scan.session_listings.get(code)
                if previous is not None and (
                    listing is None or previous.observed_at > listing.observed_at
                ):
                    listing = previous
                if listing is not None:
                    local_listings[code] = listing
                    evaluate(code, listing, cached=True)
            # The date tolerance expands local evaluation only. Keep the original
            # same-day metadata seeds for individual network requests.
            if not online.available or cancelled():
                return []
            same_day = set(summaries)
            if days and store and maker and day and same_day:
                same_day.intersection_update(store.same_day_bonus_codes(maker, day))
            online_seeds = same_day | explicit | set(matches)
            if manual:
                online_seeds.add(manual)
            return [code for code in ordered if code in online_seeds]

        def retain_discoveries(*, persist: bool) -> None:
            for code in sorted(conflicting_reviews):
                notices.append(f"{code} 有匹配证据，已保留人工排除决定。")
            known = {
                code: match for code, match in matches.items()
                if code not in listings or code in confirmed
                or match.automatically_linked or match.relation.confidence is Confidence.CONFIRMED
            }
            known.update(discovered)
            for code in rejected:
                known.pop(code, None)
            resolved = _resolve_title_conflicts(known.values())
            evaluated_at = self._clock()
            current = (
                current_evidence.entries
                if current_evidence is not None and main_listing is not None
                and main_listing.source in _AJAX_SOURCES and not main_listing.core_conflict
                and main_listing.observed_at == main_ajax_at
                and timedelta(0) <= evaluated_at - main_listing.observed_at < self._cache_ttl
                and not _identity_conflict(
                    main_listing.snapshot, None, request.maker_id, request.regist_date,
                )
                else ()
            )
            explicit_pairs = (
                set(store.list_current_relation_pairs_for_work(main))
                if current and discovered and persist and store and not request.local_only
                else set()
            )
            proposed: list[BonusMatch] = []
            for match in resolved:
                code = match.relation.target_workno
                if code not in discovered:
                    continue
                listing = listings[code]
                if (
                    persist and store is not None and not request.local_only and not cancelled()
                    and main_listing is not None and code not in confirmed
                    and (main, code) not in decisions
                    and _can_auto_link(
                        match, main_listing, listing, current, evaluated_at, self._cache_ttl,
                    )
                ):
                    cached = store.get(code)
                    if not (
                        cached is not None and (
                            _translated(cached.translation_info, code)
                            or _identity_conflict(
                                listing.snapshot, cached.work.title,
                                cached.work.maker_id, cached.work.release_date,
                            )
                        )
                    ) and tuple(sorted((main, code))) not in explicit_pairs:
                        match = match.model_copy(update={"relation": match.relation.model_copy(
                            update={"detection_source": AJAX_TITLE_CROSS_VALIDATION}
                        )})
                proposed.append(match)
            proposed.extend(
                discovered[code] for code in sorted(conflicting_reviews & discovered.keys())
            )
            retained = (
                store.save_limited_bonus_matches(tuple(proposed))
                if persist and store and proposed else proposed
            )
            if not retained:
                return
            # A decision made during a search takes priority over a new automatic match.
            latest = self._reviews_for_work(main)
            for match in retained:
                code = match.relation.target_workno
                pair = BonusPair(match, latest.get((main, code)))
                if pair.rejected:
                    matches.pop(code, None)
                    if code not in conflicting_reviews and _reliable(match):
                        notices.append(f"{code} 有匹配证据，已保留人工排除决定。")
                elif pair.confirmed:
                    matches[code] = pair.effective_match()
                else:
                    self._retain(matches, match)

        ordered = evaluate_local()
        if manual in rejected:
            notices.append(f"{manual} 已排除。点击“更改判断”可重新确认。")
            return result(used_local_results=True)
        if manual in matches and not request.continue_online:
            retain_discoveries(persist=not cancelled())
            return result(used_local_results=not cancelled())
        if manual is None and not request.continue_online and not request.local_only and any(
            pair.pending for pair in pairs
        ):
            retain_discoveries(persist=not cancelled())
            return result(used_local_results=not cancelled(), review_deferred=not cancelled())
        reliable = any(_reliable(match) for match in (
            *matches.values(), *_resolve_title_conflicts(
                match for code, match in discovered.items() if code not in rejected
            ),
        ))
        manual_match = matches.get(manual) if manual else None
        manual_listing = local_listings.get(manual) if manual else None
        manual_needs_check = manual is not None and manual_match is None and not (
            manual_listing is not None and manual_listing.can_screen
            and scan.fresh(manual_listing.observed_at)
        )
        if cancelled() or request.local_only or (
            reliable and not request.continue_online and not manual_needs_check
        ):
            retain_discoveries(persist=not cancelled())
            return result(used_local_results=not cancelled() and not request.local_only)

        if not online.available:
            notices.append("当前数据源不支持在线查询特典。")
        if store is None:
            notices.append("元数据缓存已关闭或不可用。")

        if not scan.fresh(main_ajax_at):
            online.report("正在查询本体…")
            live_main = online.fetch(main)
            if live_main is not None and live_main.product_info is not None and not cancelled():
                main_listing = self._listing(live_main)
                if self._save_scan_metadata or live_main.bonus_evidence is not None:
                    self._record_listings([(live_main, main_listing)])
                main_ajax_at = main_listing.observed_at
                current_evidence = live_main.bonus_evidence
                if _translated(main_listing.translation, main):
                    notices.append("该编号属于翻译条目，请使用本体的 RJ 编号搜索。")
                    return result()
                maker = main_listing.snapshot.maker_id or maker
                day = main_listing.snapshot.regist_date or day
                fresh_campaign_at = None
                if live_main.bonus_evidence is not None:
                    fresh_campaign_at = main_listing.observed_at
                    observations_by_entry.extend(
                        BonusCampaign(entry, fresh_campaign_at, live_main.source)
                        for entry in live_main.bonus_evidence.entries
                    )
                    campaigns = _CampaignIndex(observations_by_entry, scan.now)
                discovered.clear()
                listings.clear()
                ordered = evaluate_local()

        if cancelled() or not maker or not day:
            if not cancelled():
                notices.append("本体缺少可核对的社团编号或登记日期。")
            retain_discoveries(persist=True)
            return result()

        attempts = 0
        for code in ordered:
            if cancelled() or not online.available:
                break
            listing = local_listings.get(code)
            screenable = listing is not None and listing.can_screen
            if code in rejected or (code != manual and (
                code in scan.retry_codes or code in scan.verified or code in matches or screenable
            )):
                continue
            if (code == manual and listing is not None
                    and screenable and scan.fresh(listing.observed_at)):
                if code not in discovered and code not in matches:
                    notices.append(f"{code} 未通过社团、日期、特典状态或翻译关系检查。")
                continue
            if attempts >= MAX_CANDIDATE_REQUESTS:
                notices.append(
                    f"已达 {MAX_CANDIDATE_REQUESTS} 次候选请求上限，部分本地编号待验证。"
                )
                break
            attempts += 1
            online.report(f"正在查询候选 · {code}")
            lookup = online.fetch(code)
            if cancelled() and (range_codes is None or code not in range_codes):
                break
            if lookup is not None and lookup.product_info is not None:
                found = evaluate_response(((code, lookup),))
                if code not in found and code == manual and code not in matches:
                    notices.append(f"{code} 未通过社团、日期、特典状态或翻译关系检查。")

        for response in online.batches():
            evaluate_response(response.listings.items())
        retain_discoveries(persist=True)
        return result()

    def _listing(self, lookup: DlsiteWorkLookup) -> ObservedListing:
        product = lookup.product_info
        assert product is not None
        return ObservedListing(
            product.bonus_listing, lookup.translation_info, self._clock(), lookup.source,
            _identity_conflict(product.bonus_listing, lookup.work.title, lookup.work.maker_id,
                               lookup.work.release_date),
        )

    def _record_listings(self, listings: list[tuple[DlsiteWorkLookup, ObservedListing]]) -> None:
        if not self._store or not listings:
            return
        samples = []
        for lookup, listing in listings:
            product = lookup.product_info
            assert product is not None
            samples.append(MetadataSample(
                work=lookup.work, translation_info=listing.translation, source=listing.source,
                observed_at=listing.observed_at, work_type=product.work_type,
                age_category=product.age_category, regist_datetime=lookup.regist_datetime,
                bonus_evidence=lookup.bonus_evidence, bonus_listing=listing.snapshot,
                core_source=lookup.core_source,
                translation_attribution=lookup.translation_attribution,
            ))
        self._store.record(samples, cache=self._save_scan_metadata, from_bonus_scan=True)

    @staticmethod
    def _retain(matches: dict[str, BonusMatch], match: BonusMatch) -> None:
        code = match.relation.target_workno
        previous = matches.get(code)
        if previous is None or _evidence_order(match) > _evidence_order(previous):
            matches[code] = match


def _date_distance(day: date | None, item: KnownWorkSnapshot | None) -> int:
    return abs((day - item.regist_date).days) if day and item and item.regist_date else 999999


class _CampaignIndex:
    """Resolve each captured entry once, before screening any candidate listings."""

    def __init__(self, campaigns: Iterable[BonusCampaign], now: datetime) -> None:
        self.latest: dict[str, BonusCampaign] = {}
        self.direct: dict[str, BonusCampaign] = {}
        self.by_title: dict[str, BonusCampaign] = {}
        self.active_titles: set[str] = set()
        # Keep the same tie order as the observation log and prefer an explicit
        # identifier even if there is a more recent title-only entry.
        for campaign in sorted(campaigns, key=lambda item: item.observed_at, reverse=True):
            entry = campaign.entry
            key = entry.model_dump_json()
            if key in self.latest or not entry.model_dump(exclude_none=True):
                continue
            self.latest[key] = campaign
            if code := campaign.workno:
                self.direct.setdefault(code, campaign)
            elif entry.title and not (entry.workno or entry.product_id):
                self.by_title.setdefault(entry.title, campaign)
                if entry.is_current_at(now):
                    self.active_titles.add(entry.title)


def _can_auto_link(
    match: BonusMatch, main: ObservedListing, candidate: ObservedListing,
    entries: tuple[BonusEvidence, ...], now: datetime, ttl: timedelta,
) -> bool:
    entry = match.entry
    if (
        match.relation.confidence is not Confidence.HIGH or entry is None
        or match.observed_at != main.observed_at or candidate.core_conflict
        or candidate.source not in _AJAX_SOURCES
        or not timedelta(0) <= now - candidate.observed_at < ttl
        or main.snapshot.maker_id is None or main.snapshot.regist_date is None
        or main.snapshot.maker_id != candidate.snapshot.maker_id
        or main.snapshot.regist_date != candidate.snapshot.regist_date
    ):
        return False
    plausible_entries = {
        item.model_dump_json() for item in entries if item.title == match.title
        and item.activity_status(now, recently_reported=True) not in {"已结束", "尚未开始"}
    }
    return (
        entry.activity_status(now, recently_reported=True) == "活动进行中"
        and plausible_entries == {entry.model_dump_json()}
    )


def _resolve_title_conflicts(matches: Iterable[BonusMatch]) -> tuple[BonusMatch, ...]:
    matches = tuple(matches)
    title_counts: dict[str, int] = {}
    for match in matches:
        title_counts[match.title] = title_counts.get(match.title, 0) + 1
    resolved = []
    for match in matches:
        if match.relation.confidence == Confidence.HIGH and title_counts[match.title] > 1:
            relation = match.relation.model_copy(update={
                "confidence": Confidence.LOW,
                "evidence": [
                    *match.relation.evidence,
                    RelationEvidence(
                        evidence_type=EvidenceType.OTHER,
                        description="多个特典候选使用相同标题",
                    ),
                ],
            })
            match = match.model_copy(update={"relation": relation})
        resolved.append(match)
    return tuple(resolved)


def _reliable(match: BonusMatch) -> bool:
    return match.relation.confidence in {Confidence.CONFIRMED, Confidence.HIGH}


def _confidence_rank(confidence: Confidence) -> int:
    return {Confidence.CONFIRMED: 3, Confidence.HIGH: 2, Confidence.LOW: 1}.get(confidence, 0)


def _evidence_order(match: BonusMatch) -> tuple[int, bool, datetime]:
    return (
        _confidence_rank(match.relation.confidence),
        match.automatically_linked,
        match.observed_at or datetime.min.replace(tzinfo=UTC),
    )


def _within_date_tolerance(match: BonusMatch, days: int) -> bool:
    for item in match.relation.evidence:
        main = item.attributes.get("main_date")
        bonus = item.attributes.get("bonus_date")
        if isinstance(main, str) and isinstance(bonus, str):
            try:
                return abs((date.fromisoformat(main) - date.fromisoformat(bonus)).days) <= days
            except ValueError:
                continue
    return True


def _match(
    main: str, code: str, maker: str, day: date, days: int,
    listing: ObservedListing, campaigns: _CampaignIndex,
) -> BonusMatch | None:
    snapshot = listing.snapshot
    if (
        snapshot.maker_id != maker or snapshot.regist_date is None
        or abs((day - snapshot.regist_date).days) > days
        or not snapshot.status.matches_bonus_profile
        or _translated(listing.translation, code)
    ):
        return None
    confidence = Confidence.LOW
    evidence = [
        RelationEvidence(
            evidence_type=EvidenceType.DLSITE_PARAMETER,
            description="符合独立特典的商品状态",
            attributes={"source": listing.source, "observed_at": listing.observed_at.isoformat(),
                        **snapshot.status.model_dump(mode="json")},
        ),
        RelationEvidence(
            evidence_type=EvidenceType.SAME_MAKER, description=f"同社团 {maker}",
            attributes={"maker_id": maker},
        ),
        RelationEvidence(
            evidence_type=(
                EvidenceType.SAME_RELEASE_DATE
                if day == snapshot.regist_date else EvidenceType.OTHER
            ),
            description=(
                f"同日登记 {day}" if day == snapshot.regist_date
                else f"登记日相差 {abs((day - snapshot.regist_date).days)} 天"
            ),
            attributes={
                "main_date": day.isoformat(), "bonus_date": snapshot.regist_date.isoformat()
            },
        ),
    ]
    direct = campaigns.direct.get(code)
    campaign = direct or campaigns.by_title.get(snapshot.title)
    if campaign:
        if day == snapshot.regist_date:
            confidence = Confidence.CONFIRMED if direct else Confidence.HIGH
        evidence.insert(0, RelationEvidence(
            evidence_type=EvidenceType.DLSITE_PARAMETER,
            description="本体页列出了该特典编号" if direct else "与活动标题完全一致",
            attributes={"source": campaign.source, "observed_at": campaign.observed_at.isoformat()},
        ))
    return BonusMatch(
        relation=WorkRelation(
            source_workno=main, target_workno=code, relation_type=RelationType.LIMITED_BONUS,
            confidence=confidence, evidence=evidence,
            detection_source=campaign.source if campaign else listing.source,
        ),
        title=snapshot.title, entry=campaign.entry if campaign else None,
        observed_at=campaign.observed_at if campaign else listing.observed_at,
    )
