"""Bounded, source-linked market page assembly and temporal alignment.

No interpolation, inferred prices or cross-market contract equivalence.
Freshness here is elapsed time since durable recording, not exchange latency.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta

from .authenticated import Plan, next_plan
from .contracts import _utc
from .observations import EconomicPage, EquityPage


@dataclass(frozen=True)
class PageAssembly:
    plans: tuple[Plan, ...]
    pages: tuple
    complete: bool
    reason: str
    continuation: Plan | None


def assemble_pages(initial, fetch_page, *, max_pages=100):
    """Call an operator-authorized acquisition function for each exact plan.

    The callback must return (plan, normalized page) or None on unavailable
    acquisition. It is responsible for real grants and durable storage.
    A bounded or interrupted traversal is never reported complete.
    """
    if type(initial) is not Plan or type(max_pages) is not int or not 1 <= max_pages <= 1000:
        raise ValueError("invalid assembly configuration")
    if initial.offset != 0 or initial.page_token is not None:
        raise ValueError("assembly must start at the first page")
    plan = initial
    plans, pages, seen, ids = [], [], set(), set()
    expected_count = None
    last_bar = None
    for _ in range(max_pages):
        if plan.key in seen:
            return PageAssembly(tuple(plans),tuple(pages),False,"pagination_cycle",plan)
        seen.add(plan.key)
        response = fetch_page(plan)
        if response is None:
            return PageAssembly(tuple(plans),tuple(pages),False,"page_unavailable",plan)
        actual, page = response
        if actual != plan:
            raise ValueError("unexpected page plan")
        if type(page) not in (EconomicPage, EquityPage):
            raise ValueError("unexpected page type")
        if page.source_version_id in ids:
            raise ValueError("repeated source version across pages")
        ids.add(page.source_version_id)
        continuation = next_plan(plan,page)
        if type(page) is EconomicPage:
            if expected_count is None:
                expected_count = page.count
            elif expected_count != page.count:
                raise ValueError("economic result count changed during pagination")
            if not page.observations and continuation is not None:
                raise ValueError("economic page did not advance")
        else:
            if page.bars:
                if last_bar is not None and page.bars[0].start <= last_bar:
                    raise ValueError("overlapping or unordered equity pages")
                last_bar = page.bars[-1].start
        plans.append(plan)
        pages.append(page)
        if continuation is None:
            return PageAssembly(tuple(plans),tuple(pages),True,"provider_end",None)
        plan = continuation
    return PageAssembly(tuple(plans),tuple(pages),False,"page_budget",plan)


@dataclass(frozen=True)
class AlignedObservation:
    key: str
    recorded_at: datetime
    source_version_id: str
    age: timedelta
    fresh: bool
    value: object


def align_latest(observations, *, cutoff, maximum_age):
    """Select latest visible observation per explicit caller-assigned key.

    Input tuples are (key, recorded_at, source_version_id, value). Values
    remain unchanged. Conflicting simultaneous observations fail closed.
    Missing keys are absent, not imputed. This is a recording-time join,
    not a claim of economic event or market timestamp alignment.
    """
    cutoff = _utc(cutoff)
    if not isinstance(maximum_age,timedelta) or maximum_age < timedelta(0):
        raise ValueError("invalid freshness threshold")
    chosen = {}
    seen = {}
    for key, recorded, source_id, value in observations:
        if (not isinstance(key,str) or not key.strip() or
                not isinstance(source_id,str) or not source_id.strip()):
            raise ValueError("invalid observation identity")
        recorded = _utc(recorded)
        if recorded > cutoff:
            continue
        identity = (key, recorded)
        if identity in seen and value != seen[identity]:
            raise ValueError("conflicting simultaneous observations")
        seen[identity] = value
        old = chosen.get(key)
        if old is None or recorded > old.recorded_at or (
                recorded == old.recorded_at and source_id < old.source_version_id):
            age = cutoff-recorded
            chosen[key] = AlignedObservation(key,recorded,source_id,age,
                                             age <= maximum_age,value)
    return tuple(chosen[key] for key in sorted(chosen))
