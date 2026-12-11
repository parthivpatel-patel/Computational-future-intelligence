"""Executable local event-study sensitivity workflow, not autonomous discovery.

The caller selects the event, source versions and alternative estimation
windows in advance. No model calls, network I/O or deployment actions.
"""
from dataclasses import replace
from decimal import Decimal
from .event_study import EventStudyPlan, estimate_event_study
from .research_workflow import Step, Workflow, execute, ExpectedResearchFailure


def run_event_research(store, plan, *, asset_sources, benchmark_sources,
                       alternative_minutes, cutoff):
    if type(plan) is not EventStudyPlan:
        raise ValueError("expected EventStudyPlan")
    if (not isinstance(alternative_minutes,(list,tuple))
            or not 1<=len(alternative_minutes)<=5
            or any(type(n) is not int or not 20<=n<=390 or n==plan.estimation_minutes
                   for n in alternative_minutes)
            or len(set(alternative_minutes))!=len(alternative_minutes)):
        raise ValueError("explicit distinct alternative estimation windows required")
    alternatives=tuple(alternative_minutes)
    variants=(plan,*(replace(plan,estimation_minutes=n) for n in alternatives))
    if any(not isinstance(ids,(list,tuple)) or not 1<=len(ids)<=32
           or any(not isinstance(s,str) for s in ids) for ids in (asset_sources,benchmark_sources)):
        raise ValueError("bounded source selection required")
    asset_ids,benchmark_ids=tuple(asset_sources),tuple(benchmark_sources)
    def observe(ctx):
        event=store.event_proposal(plan.event_id)
        if event is None or event.recorded_at>ctx.cutoff or event.occurred_at is None:
            raise ExpectedResearchFailure("unavailable event")
        return {"event_id":plan.event_id,"asset":plan.asset,"benchmark":plan.benchmark,
                "event_time":event.occurred_at.isoformat(),
                "asset_sources":list(asset_ids),"benchmark_sources":list(benchmark_ids),
                "event_minutes":plan.event_minutes,"gap_minutes":plan.gap_minutes}
    def hypothesis(ctx):
        return {"method":"descriptive_ols_market_model_v1",
                "estimation_minutes":[v.estimation_minutes for v in variants],
                "question":"Does CAR direction persist across supplied estimation windows?"}
    def test(ctx):
        results=[]
        for variant in variants:
            try:
                study=estimate_event_study(store,variant,asset_sources=asset_ids,
                    benchmark_sources=benchmark_ids,cutoff=ctx.cutoff)
            except ValueError:
                results.append({"estimation_minutes":variant.estimation_minutes,
                                "status":"unavailable"})
            else:
                results.append({"estimation_minutes":variant.estimation_minutes,
                    "status":"computed","car":str(study.cumulative_abnormal_return),
                    "beta":str(study.beta),"intercept":str(study.intercept),
                    "event_known_before_window":study.event_known_before_window})
        return {"variants":results}
    def challenge(ctx):
        rows=ctx.dependencies["test"]["variants"]
        computed=[Decimal(row["car"]) for row in rows if row["status"]=="computed"]
        sign=lambda n: (n>0)-(n<0)
        signs={sign(x) for x in computed}
        return {"computed_count":len(computed),"requested_count":len(rows),
                "all_windows_available":len(computed)==len(rows),
                "direction_consistent":len(signs)==1 if len(computed)==len(rows) else None,
                "minimum_car":str(min(computed)) if computed else None,
                "maximum_car":str(max(computed)) if computed else None}
    def validate(ctx):
        challenge=ctx.dependencies["challenge"]
        return {"status":"requires_independent_review",
                "sensitivity_complete":challenge["all_windows_available"],
                "direction_consistent":challenge["direction_consistent"],
                "causal_claim_authorized":False,"live_signal_authorized":False}
    workflow=Workflow((
        Step("observe","observe","observe"),
        Step("hypothesis","hypothesis","hypothesize",("observe",)),
        Step("test","test","test",("hypothesis",)),
        Step("challenge","challenge","challenge",("test",)),
        Step("validate","validate","validate",("challenge",))))
    with store.transaction():
        return execute(workflow,{"observe":observe,"hypothesis":hypothesis,"test":test,
                                 "challenge":challenge,"validate":validate},cutoff=cutoff)
