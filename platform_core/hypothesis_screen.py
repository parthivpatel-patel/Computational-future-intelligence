"""Local candidate generation and deterministic graph challenge.

The gateway checks reference scope. The challenger checks only returned
graph-path evidence coverage, never natural-language entailment or causality.
"""
from dataclasses import dataclass
from datetime import datetime
import json

from .contracts import _utc
from .exposure import Holding, candidate_exposures
from .model_gateway import Gateway, ModelReceipt, ModelSpec, ResearchGrant, Hypothesis

BASELINE=ModelSpec("graph.baseline","1","local")


@dataclass(frozen=True)
class Challenge:
    hypothesis: Hypothesis
    matching_paths: int
    returned_disputes: bool
    graph_incomplete: bool
    status: str


@dataclass(frozen=True)
class HypothesisScreen:
    cutoff: datetime
    receipt: ModelReceipt
    challenges: tuple[Challenge,...]
    graph_incomplete: bool
    unmatched_targets: tuple[str,...]
    publication_authorized: bool=False


def _path_refs(path):
    return frozenset(c.evidence_id for c in path.supporting)


def _report(store,grant,*,predicates,cutoff,effective_at):
    holdings=tuple(Holding("target-"+str(i),node) for i,node in enumerate(grant.target_nodes))
    report=candidate_exposures(store,grant.event_id,holdings,predicates=predicates,
        cutoff=cutoff,effective_at=effective_at,max_depth=3,max_edges=100,
        max_paths=100,max_evidence=100)
    mapping={h.holding_id:h.entity for h in holdings}
    return report,mapping


def screen_hypotheses(store,gateway,grant,*,predicates,cutoff,effective_at):
    """Generate candidates then challenge against visible graph paths.

    The two stages use separate read snapshots with the same recording
    cutoff; the host must ensure no backdated concurrent writes.
    Unknown evidence coverage is not evidence against the hypothesis.
    """
    if type(gateway) is not Gateway or type(grant) is not ResearchGrant:
        raise ValueError("gateway and scoped grant required")
    cutoff,effective_at=_utc(cutoff),_utc(effective_at)
    report,mapping=_report(store,grant,predicates=predicates,cutoff=cutoff,
                          effective_at=effective_at)
    receipt=gateway.propose(store,grant,cutoff=cutoff)
    challenges=[]
    for h in receipt.hypotheses:
        matching=[p for p in report.candidates if mapping[p.holding_id]==h.target
                  and _path_refs(p)<=set(h.evidence_ids)]
        disputed=any(p.contested for p in matching)
        status=("matching_contested_path" if disputed else
                "matching_candidate_path" if matching else "no_matching_returned_path")
        challenges.append(Challenge(h,len(matching),disputed,report.incomplete,status))
    return HypothesisScreen(cutoff,receipt,tuple(challenges),report.incomplete,
        tuple(sorted(mapping[k] for k in report.unmatched_holding_ids)))


def graph_baseline(store,grant,*,predicates,cutoff,effective_at):
    """Construct an offline rules baseline from explicit stored paths.

    Only paths whose supporting evidence is wholly authorized are included.
    The baseline is not an LLM, learned predictor, or new fact discovery.
    """
    if type(grant) is not ResearchGrant or grant.model!=BASELINE:
        raise ValueError("graph baseline grant required")
    cutoff,effective_at=_utc(cutoff),_utc(effective_at)
    report,mapping=_report(store,grant,predicates=predicates,cutoff=cutoff,
                          effective_at=effective_at)
    authorized=set(grant.evidence_ids)
    rows=[]
    seen=set()
    for path in report.candidates:
        ids=tuple(sorted(_path_refs(path)))
        if not ids or not set(ids)<=authorized:
            continue
        target=mapping[path.holding_id]
        predicates_used=tuple(c.predicate for c in path.supporting)
        # Generate a question rather than assert the path is an actual exposure.
        question="Investigate candidate path to "+target+" via "+", ".join(predicates_used)+"."
        if len(question)>1000:
            continue
        key=(target,question,ids)
        if key not in seen:
            seen.add(key)
            rows.append(dict(target=target,statement=question,evidence_ids=list(ids)))
        if len(rows)>=16:
            break
    encoded=json.dumps({"hypotheses":rows},ensure_ascii=True,sort_keys=True).encode("ascii")
    def adapter(raw):
        obj=json.loads(raw)
        if (obj["event_id"]!=grant.event_id or obj["cutoff"]!=cutoff.isoformat()
                or set(obj["target_nodes"])!=set(grant.target_nodes)
                or {e["evidence_id"] for e in obj["evidence"]}!=authorized):
            raise ValueError("baseline adapter request scope mismatch")
        return encoded
    return Gateway({BASELINE:adapter},max_calls=1)
