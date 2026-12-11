"""Evidence-linked descriptive event-to-equity impact analysis.

Caller-supplied entity-to-symbol mappings remain unverified. Graph paths and
observed abnormal returns are separate evidence, not causal estimates.
"""
from dataclasses import dataclass
from datetime import datetime
import re

from .contracts import _utc
from .exposure import Holding, ExposureResult, candidate_exposures
from .event_study import EventStudyPlan, EventStudy, estimate_event_study


@dataclass(frozen=True)
class EquityStudyInput:
    holding: Holding
    plan: EventStudyPlan
    asset_sources: tuple[str,...]
    benchmark_sources: tuple[str,...]

    def __post_init__(self):
        if (type(self.holding) is not Holding or type(self.plan) is not EventStudyPlan
                or self.holding.entity.split(":",1)[0] not in ("issuer","equity","security")):
            raise ValueError("explicit equity holding and study plan required")
        for ids in (self.asset_sources,self.benchmark_sources):
            if (type(ids) is not tuple or not 1<=len(ids)<=32
                    or any(not isinstance(i,str) or not re.fullmatch(r"source:[0-9a-f]{64}",i) for i in ids)
                    or len(set(ids))!=len(ids)):
                raise ValueError("invalid source version selection")


@dataclass(frozen=True)
class EquityImpact:
    holding: Holding
    symbol: str
    path_status: str
    study_status: str
    study: EventStudy | None


@dataclass(frozen=True)
class LinkedImpact:
    event_id: str
    cutoff: datetime
    exposure: ExposureResult
    equities: tuple[EquityImpact,...]
    complete: bool
    causal_claim_authorized: bool=False
    live_signal_authorized: bool=False


def estimate_linked_impact(store,event_id,studies,*,predicates,cutoff,effective_at,
                           additional_holdings=()):
    """Run bounded graph and historical-return analysis in one DB snapshot.

    Studies and source versions must be chosen explicitly. Additional
    holdings, including prediction contracts, receive graph analysis only.
    Unmatched holdings are retained and not assigned zero impact.
    Contested paths remain visible and never imply verified economic links.
    """
    cutoff,effective_at=_utc(cutoff),_utc(effective_at)
    if (type(studies) not in (list,tuple) or not 1<=len(studies)<=32
            or any(type(s) is not EquityStudyInput or s.plan.event_id!=event_id for s in studies)
            or type(additional_holdings) not in (list,tuple) or len(additional_holdings)>68
            or any(type(h) is not Holding for h in additional_holdings)):
        raise ValueError("bounded explicit study selection required")
    studies=tuple(studies)
    holdings=tuple(s.holding for s in studies)+tuple(additional_holdings)
    with store.transaction():
        exposure=candidate_exposures(store,event_id,holdings,predicates=predicates,
            cutoff=cutoff,effective_at=effective_at,max_depth=3,max_edges=100,
            max_paths=100,max_evidence=100)
        paths={}
        for path in exposure.candidates:
            paths.setdefault(path.holding_id,[]).append(path)
        rows=[]
        for selection in studies:
            matches=paths.get(selection.holding.holding_id,())
            path_status=("no_returned_path" if not matches else
                         "contested_candidate" if any(p.contested for p in matches)
                         else "candidate_path")
            study=None
            status="not_requested_without_path"
            if matches:
                try:
                    study=estimate_event_study(store,selection.plan,
                        asset_sources=selection.asset_sources,
                        benchmark_sources=selection.benchmark_sources,cutoff=cutoff)
                except ValueError:
                    status="unavailable"
                else:
                    status="computed_descriptive"
            rows.append(EquityImpact(selection.holding,selection.plan.asset,
                                     path_status,status,study))
        complete=not exposure.incomplete and all(r.study is not None for r in rows)
        return LinkedImpact(event_id,cutoff,exposure,tuple(rows),complete)
