"""Validated RJ ranges and the per-search record of checks and retries."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from itertools import chain, pairwise
from threading import Lock

from dlsite_organizer.domain.bonus import BonusListingSnapshot
from dlsite_organizer.domain.work_code import WorkCode
from dlsite_organizer.providers.dlsite.sources import TranslationInfoSource


@dataclass(frozen=True, slots=True)
class BonusScanProgress:
    first_workno: str
    last_workno: str
    requested: int
    submitted: int
    verified: int
    missing: int
    malformed: int
    cache_hits: int
    requests: int
    offsets: tuple[int, int]
    failed: int = 0
    verified_offsets: frozenset[int] = frozenset()

    @property
    def complete(self) -> bool:
        return self.verified == self.requested

    @property
    def unchecked(self) -> int:
        return self.requested - self.verified - self.missing - self.malformed - self.failed

    def describe(self) -> str:
        remaining = self.requested - self.verified
        return (
            f"已核验 {self.verified:,} / {self.requested:,} 个编号"
            f" · 待核验 {remaining:,} 个"
        )

    def describe_details(self) -> str:
        return (
            f"{self.first_workno} ～ {self.last_workno}\n"
            f"本次新核验 {self.verified - self.cache_hits:,} · 复用 {self.cache_hits:,}"
            f" · 提交 {self.submitted:,} 个范围编号 · 在线请求 {self.requests} 次\n"
            f"未返回 {self.missing:,} · 响应无效 {self.malformed:,}"
            f" · 请求失败 {self.failed:,} · 尚未检查 {self.unchecked:,}"
        )

@dataclass(frozen=True, slots=True)
class BonusRange:
    """A lazy, validated interval of RJ numbers excluding the main work."""

    base: int
    first: int
    last: int
    width: int
    legacy_widths: bool

    @classmethod
    def from_offsets(cls, main: str, offsets: tuple[int, int]) -> BonusRange:
        first, last = offsets
        if type(first) is not int or type(last) is not int or first > last:
            raise ValueError("RJ 偏移须为整数，且起点须小于或等于终点。")
        if first == last == 0:
            raise ValueError("RJ 范围须包含至少 1 个候选编号（跳过偏移 0）。")
        code = WorkCode.parse(main, allowed_prefixes=("RJ",))
        base, width = int(code.digits), len(code.digits)
        if base + first < 1 or base + last >= 10 ** WorkCode.MAX_DIGITS:
            raise ValueError("搜索范围超出支持的 RJ 编号。")
        return cls(base, first, last, width, width == 6 or (width == 8 and base >= 1_000_000))

    def workno(self, number: int) -> str:
        width = (6 if number < 1_000_000 else 8) if self.legacy_widths else self.width
        return f"RJ{number:0{width}d}"

    def __len__(self) -> int:
        return self.last - self.first + 1 - (self.first <= 0 <= self.last)

    def __contains__(self, code: str) -> bool:
        digits = code[2:]
        if not digits.isascii() or not digits.isdigit():
            return False
        number = int(digits)
        offset = number - self.base
        return offset != 0 and self.first <= offset <= self.last and code == self.workno(number)

    def __iter__(self) -> Iterator[str]:
        for offset in range(self.first, self.last + 1):
            if offset != 0:
                yield self.workno(self.base + offset)

    @property
    def endpoints(self) -> tuple[str, str]:
        first, last = self.first or 1, self.last or -1
        return self.workno(self.base + first), self.workno(self.base + last)

    def listing_bounds(self) -> tuple[tuple[str, str], ...]:
        # SQLite orders work numbers lexically. Split where their formatted width changes.
        first, last = self.base + self.first, self.base + self.last
        boundaries = (
            10 ** digits for digits in range(WorkCode.MIN_DIGITS, WorkCode.MAX_DIGITS)
            if first < 10 ** digits <= last
        )
        starts = (first, *boundaries, last + 1)
        return tuple(
            (self.workno(lower), self.workno(upper - 1))
            for lower, upper in pairwise(starts)
        )


def bonus_range_count(main: str, offsets: tuple[int, int]) -> int:
    return len(BonusRange.from_offsets(main, offsets))


def bonus_range_worknos(main: str, offsets: tuple[int, int] | None) -> Iterable[str]:
    if offsets is None:
        return ()
    return BonusRange.from_offsets(main, offsets)


@dataclass(frozen=True, slots=True)
class ObservedListing:
    snapshot: BonusListingSnapshot
    translation: TranslationInfoSource | None
    observed_at: datetime
    source: str
    core_conflict: bool

    @property
    def can_screen(self) -> bool:
        snapshot = self.snapshot
        return snapshot.status.is_complete and (
            not snapshot.status.matches_bonus_profile
            or (snapshot.maker_id is not None and snapshot.regist_date is not None)
        )


class Unverified(StrEnum):
    MISSING = "missing"
    MALFORMED = "malformed"
    FAILED = "failed"


class BonusScanSession:
    """Share unresolved attempts and request spacing across lookup snapshots."""

    def __init__(self) -> None:
        self.lock = Lock()
        self.request_lock = Lock()
        self.next_request = 0.0
        self.unverified: dict[str, dict[str, tuple[Unverified, datetime]]] = {}
        self.listings: dict[str, dict[str, ObservedListing]] = {}

    def discard_expired(self, now: datetime, ttl: timedelta) -> None:
        # Called under lock. Persistent listings keep their existing SQLite TTL.
        for main, attempts in tuple(self.unverified.items()):
            for code, (_, observed) in tuple(attempts.items()):
                if now - observed >= ttl:
                    del attempts[code]
            if not attempts:
                del self.unverified[main]
        for main, listings in tuple(self.listings.items()):
            for code, listing in tuple(listings.items()):
                if now - listing.observed_at >= ttl:
                    del listings[code]
            if not listings:
                del self.listings[main]


class RangeScan:
    """Keep a lazy retry queue and report only codes inside this search's range."""

    def __init__(
        self, main: str, span: BonusRange | None, session: BonusScanSession, *,
        clock: Callable[[], datetime], ttl: timedelta, keep_in_memory: bool,
    ) -> None:
        self.main = main
        self.span = span
        self.session = session
        self._clock = clock
        self.now = clock()
        self._ttl = ttl
        self._keep_in_memory = keep_in_memory
        self.submitted: set[str] = set()
        self.verified: set[str] = set()
        self._cache_hits: set[str] = set()
        self._unresolved: dict[str, Unverified] = {}
        self.session_listings: dict[str, ObservedListing] = {}
        if span is not None:
            with session.lock:
                session.discard_expired(self.now, ttl)
                self._unresolved = {
                    code: state
                    for code, (state, observed) in session.unverified.get(main, {}).items()
                    if code in span and self.fresh(observed)
                }
                self.session_listings = {
                    code: listing for code, listing in session.listings.get(main, {}).items()
                    if code in span and self.fresh(listing.observed_at)
                }
        # Retry gaps from the previous run last, in their original attempt order.
        self.retry_codes = dict.fromkeys(self._unresolved)

    def fresh(self, observed: datetime | None) -> bool:
        return observed is not None and timedelta(0) <= self.now - observed < self._ttl

    def pending(self) -> Iterator[str]:
        if self.span is None:
            return
        untried = (code for code in self.span if code not in self.retry_codes)
        for code in chain(untried, self.retry_codes):
            if code not in self.verified and code not in self.submitted:
                yield code

    def mark_unverified(self, codes: Iterable[str], state: Unverified) -> None:
        if self.span is None:
            return
        observed = self._clock()
        with self.session.lock:
            for code in codes:
                if code not in self.span:
                    continue
                self._unresolved[code] = state
                history = self.session.unverified.setdefault(self.main, {})
                history.pop(code, None)
                history[code] = (state, observed)

    def observe(self, code: str, listing: ObservedListing, *, cached: bool) -> None:
        if self.span is None or code not in self.span:
            return
        if not listing.can_screen:
            if not cached:
                self.mark_unverified((code,), Unverified.MALFORMED)
            return
        if cached:
            if not self.fresh(listing.observed_at):
                return
            self._cache_hits.add(code)
        self.verified.add(code)
        self._unresolved.pop(code, None)
        with self.session.lock:
            if history := self.session.unverified.get(self.main):
                history.pop(code, None)
            if not cached and self._keep_in_memory:
                self.session.listings.setdefault(self.main, {})[code] = listing

    def progress(self, requests: int, *, final: bool = False) -> BonusScanProgress | None:
        span = self.span
        if span is None:
            return None
        states = tuple(self._unresolved.values())
        return BonusScanProgress(
            *span.endpoints, len(span), len(self.submitted),
            len(self.verified), states.count(Unverified.MISSING),
            states.count(Unverified.MALFORMED),
            len(self._cache_hits), requests, (span.first, span.last),
            failed=states.count(Unverified.FAILED),
            verified_offsets=(
                frozenset(int(code[2:]) - span.base for code in self.verified)
                if final else frozenset()
            ),
        )
