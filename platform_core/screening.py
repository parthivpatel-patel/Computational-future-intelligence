"""Bounded portfolio screening across explicitly selected event proposals.

Baseline membership is an operator assertion, not a learned exposure model.
A new-to-baseline candidate is not proof of an actual portfolio blind spot.
"""
from dataclasses import dataclass
from datetime import datetime
import re

from .contracts import _utc
from .exposure import Holding, ExposureResult, candidate_exposures


@dataclass(frozen=True)
class BaselinePair:
    event_id: str
    holding_id: str

    def __post_init__(self):
        if not isinstance(self.event_id,str) or not re.fullmatch(r"event:[0-9a-f]{64}",self.event_id):
            raise ValueError("invalid baseline event")
        if not isinstance(self.holding_id,str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}",self.holding_id):
            raise ValueError("invalid baseline holding")


@dataclass(frozen=True)
class ScreeningFinding:
    event_id: str
    holding_id: str
    baseline_status: str
    path_count: int
    minimum_hops: int
    returned_disputes: bool
    query_incomplete: bool


@dataclass(frozen=True)
class ScreeningReport:
    cutoff: datetime
    effective_at: datetime
    reports: tuple[ExposureResult,...]
    findings: tuple[ScreeningFinding,...]
    unprocessed_event_ids: tuple[str,...]
    incomplete: bool
    reasons: tuple[str,...]


def screen_portfolio(store, event_ids, holdings, *, predicates, cutoff, effective_at,
                     baseline=None, max_depth=3, max_edges=1000, max_paths=1000,
                     max_evidence=1000):
    """Share global work budgets across selected events in caller priority order.

    Each processed event is read from one database transaction. No implicit
    event discovery, ranking, or claim that the baseline is complete.
    """
    cutoff, effective_at = _utc(cutoff), _utc(effective_at)
    if (not isinstance(event_ids,(tuple,list)) or not 1<=len(event_ids)<=100
            or any(not isinstance(e,str) or not re.fullmatch(r"event:[0-9a-f]{64}",e)
                   for e in event_ids) or len(set(event_ids))!=len(event_ids)):
        raise ValueError("invalid event selection")
    if (not isinstance(holdings,(tuple,list)) or not 1<=len(holdings)<=1000
            or any(type(h) is not Holding for h in holdings)
            or len({h.holding_id for h in holdings})!=len(holdings)):
        raise ValueError("invalid holdings")
    if (not isinstance(predicates,(tuple,list,frozenset)) or not 1<=len(predicates)<=32
            or any(not isinstance(p,str) or not re.fullmatch(r"[a-z][a-z0-9_.]{0,127}",p)
                   for p in predicates)):
        raise ValueError("invalid predicate selection")
    if type(max_depth) is not int or not 1<=max_depth<=8:
        raise ValueError("invalid depth")
    for n in (max_edges,max_paths,max_evidence):
        if type(n) is not int or not 1<=n<=1000:
            raise ValueError("invalid shared budget")
    known=None
    if baseline is not None:
        if not isinstance(baseline,(tuple,list)) or len(baseline)>10000:
            raise ValueError("invalid baseline")
        known=set()
        valid_holdings={h.holding_id for h in holdings}
        for pair in baseline:
            if (type(pair) is not BaselinePair or pair.event_id not in event_ids
                    or pair.holding_id not in valid_holdings or pair in known):
                raise ValueError("invalid or duplicate baseline pair")
            known.add(pair)
    results,findings,reasons=[],[],set()
    remaining_edges,remaining_paths,remaining_evidence=max_edges,max_paths,max_evidence
    with store.transaction():
        # Validate even events that may later be skipped due to work budgets.
        for event_id in event_ids:
            event=store.event_proposal(event_id)
            if event is None or event.recorded_at>cutoff:
                raise ValueError("selected event unavailable")
        for event_id in event_ids:
            if min(remaining_edges,remaining_paths,remaining_evidence)<=0:
                reasons.add("shared_budget")
                break
            report=candidate_exposures(store,event_id,holdings,predicates=predicates,
                cutoff=cutoff,effective_at=effective_at,max_depth=max_depth,
                max_edges=remaining_edges,max_paths=remaining_paths,
                max_evidence=remaining_evidence)
            results.append(report)
            remaining_edges-=report.scanned_edges
            # Paths bound both traversal and report rows individually.
            remaining_paths-=max(report.explored_paths,len(report.candidates))
            remaining_evidence-=len(report.lineage)
            reasons.update(report.reasons)
            grouped={}
            for path in report.candidates:
                grouped.setdefault(path.holding_id,[]).append(path)
            for holding_id,paths in sorted(grouped.items()):
                status=("baseline_unspecified" if known is None else
                        "in_baseline" if BaselinePair(event_id,holding_id) in known
                        else "not_in_supplied_baseline")
                findings.append(ScreeningFinding(event_id,holding_id,status,len(paths),
                    min(len(p.supporting) for p in paths),any(p.contested for p in paths),
                    report.incomplete))
    return ScreeningReport(cutoff,effective_at,tuple(results),tuple(findings),
        tuple(event_ids[len(results):]),bool(reasons),tuple(sorted(reasons)))
