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
    return HypothesisScreen(cutoff,receipt,_challenges(report,mapping,receipt.hypotheses),
        report.incomplete,tuple(sorted(mapping[k] for k in report.unmatched_holding_ids)))


def _challenges(report,mapping,hypotheses):
    challenges=[]
    for h in hypotheses:
        matching=[p for p in report.candidates if mapping[p.holding_id]==h.target
                  and _path_refs(p)<=set(h.evidence_ids)]
        disputed=any(p.contested for p in matching)
        status=("matching_contested_path" if disputed else
                "matching_candidate_path" if matching else "no_matching_returned_path")
        challenges.append(Challenge(h,len(matching),disputed,report.incomplete,status))
    return tuple(challenges)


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


def run_hypothesis_research(store,gateway,grant,*,predicates,cutoff,effective_at):
    """Run scoped local proposal, graph challenge and review-ready roles.

    This is a trusted in-process workflow, not autonomous learned agents.
    The common transaction prevents concurrent SQLite writers between roles.
    No publication, causal claim, trading or deployment is authorized.
    """
    from .research_workflow import Step, Workflow, execute, ExpectedResearchFailure

    if type(gateway) is not Gateway or type(grant) is not ResearchGrant:
        raise ValueError("gateway and scoped grant required")
    cutoff,effective_at=_utc(cutoff),_utc(effective_at)
    if not isinstance(predicates,(list,tuple)) or not 1<=len(predicates)<=32:
        raise ValueError("bounded explicit predicate selection required")
    predicates=tuple(predicates)

    def observe(ctx):
        event=store.event_proposal(grant.event_id)
        if event is None or event.recorded_at>ctx.cutoff:
            raise ExpectedResearchFailure("event unavailable")
        return {"event_id":grant.event_id,"effective_at":effective_at.isoformat(),
                "target_nodes":list(grant.target_nodes),"predicates":list(predicates)}

    def hypothesize(ctx):
        receipt=gateway.propose(store,grant,cutoff=ctx.cutoff)
        return {"status":receipt.status,"reason":receipt.reason,
                "model":receipt.model.name,"version":receipt.model.version,
                "approval_reference":receipt.approval_reference,
                "input_sha256":receipt.input_sha256,"output_sha256":receipt.output_sha256,
                "hypotheses":[{"target":h.target,"statement":h.statement,
                               "evidence_ids":list(h.evidence_ids)} for h in receipt.hypotheses],
                "verified":False}

    def challenge(ctx):
        proposed=ctx.dependencies["hypothesize"]
        report,mapping=_report(store,grant,predicates=predicates,cutoff=ctx.cutoff,
                               effective_at=effective_at)
        hypotheses=tuple(Hypothesis(h["target"],h["statement"],tuple(h["evidence_ids"]))
                         for h in proposed["hypotheses"])
        rows=_challenges(report,mapping,hypotheses)
        return {"proposal_status":proposed["status"],"graph_incomplete":report.incomplete,
                "unmatched_targets":sorted(mapping[k] for k in report.unmatched_holding_ids),
                "challenges":[{"index":i,"status":c.status,"matching_paths":c.matching_paths,
                               "returned_disputes":c.returned_disputes}
                              for i,c in enumerate(rows)]}

    def validate(ctx):
        result=ctx.dependencies["challenge"]
        return {"status":"requires_independent_review" if result["proposal_status"]=="candidate"
                         else "no_candidate_for_review",
                "proposal_status":result["proposal_status"],
                "graph_incomplete":result["graph_incomplete"],
                "candidate_count":len(result["challenges"]),
                "semantic_truth_verified":False,"publication_authorized":False,
                "live_signal_authorized":False}

    workflow=Workflow((
        Step("observe","observe","observe"),
        Step("hypothesize","hypothesize","hypothesize",("observe",)),
        Step("challenge","challenge","challenge",("hypothesize",)),
        Step("validate","validate","validate",("challenge",))))
    with store.transaction():
        return execute(workflow,{"observe":observe,"hypothesize":hypothesize,
                                 "challenge":challenge,"validate":validate},cutoff=cutoff)
