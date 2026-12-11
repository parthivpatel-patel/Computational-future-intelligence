"""Point-in-time binary forecast evaluation; no forecast generation.

Targets and resolutions are explicit operator inputs. Evidence anchors can
establish provenance, not the correctness of a settlement interpretation.
Only matched resolved targets enter the comparison; coverage is reported.
"""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, localcontext
import re

from .contracts import _utc


def _name(value):
    if not isinstance(value,str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}",value):
        raise ValueError("invalid identifier")


def _prob(value):
    if (type(value) is not Decimal or not value.is_finite()
            or not Decimal(0)<=value<=Decimal(1)
            or len(value.as_tuple().digits)>20 or abs(value.as_tuple().exponent)>18):
        raise ValueError("bounded Decimal probability required")


@dataclass(frozen=True)
class Target:
    target_id: str
    definition: str
    forecast_cutoff: datetime
    resolution_not_before: datetime

    def __post_init__(self):
        _name(self.target_id)
        if not isinstance(self.definition,str) or not self.definition.strip() or len(self.definition)>4096:
            raise ValueError("explicit target definition required")
        if _utc(self.forecast_cutoff)>=_utc(self.resolution_not_before):
            raise ValueError("invalid target chronology")


@dataclass(frozen=True)
class Forecast:
    target_id: str
    model_id: str
    probability: Decimal
    recorded_at: datetime

    def __post_init__(self):
        _name(self.target_id)
        _name(self.model_id)
        _prob(self.probability)
        _utc(self.recorded_at)


@dataclass(frozen=True)
class Resolution:
    target_id: str
    outcome: int
    recorded_at: datetime
    evidence_id: str

    def __post_init__(self):
        _name(self.target_id)
        if type(self.outcome) is not int or self.outcome not in (0,1):
            raise ValueError("binary outcome required")
        _utc(self.recorded_at)
        if not isinstance(self.evidence_id,str) or not re.fullmatch(r"evidence:[0-9a-f]{64}",self.evidence_id):
            raise ValueError("exact evidence identifier required")


@dataclass(frozen=True)
class CalibrationBin:
    lower: Decimal
    upper: Decimal
    count: int
    mean_probability: Decimal | None
    observed_frequency: Decimal | None


@dataclass(frozen=True)
class ModelScore:
    model_id: str
    brier: Decimal | None
    bins: tuple[CalibrationBin,...]


@dataclass(frozen=True)
class Evaluation:
    cutoff: datetime
    target_count: int
    paired_target_ids: tuple[str,...]
    unresolved_target_ids: tuple[str,...]
    missing_forecast_target_ids: tuple[str,...]
    scores: tuple[ModelScore,...]
    method: str = "matched_binary_brier"


def evaluate_binary(store, targets, forecasts, resolutions, *, model_ids, cutoff, bins=10):
    """Compute Brier and calibration summaries on identical resolved targets.

    One forecast per model and target; no last-minute forecast selection.
    Resolutions and forecasts after cutoff are unavailable. Forecasts after
    their target cutoff are invalid. An exact stored evidence span is required
    for visible resolutions. No claim of statistical independence, confidence
    intervals, or ground-truth adjudication is made.
    """
    cutoff=_utc(cutoff)
    for values,limit in ((targets,10000),(forecasts,100000),(resolutions,10000),
                         (model_ids,20)):
        if not isinstance(values,(tuple,list)) or len(values)>limit:
            raise ValueError("bounded collections required")
    if not targets or not model_ids or type(bins) is not int or not 1<=bins<=20:
        raise ValueError("invalid evaluation configuration")
    for m in model_ids:
        _name(m)
    if len(set(model_ids))!=len(model_ids):
        raise ValueError("duplicate model")
    by_target={}
    for t in targets:
        if type(t) is not Target or t.target_id in by_target:
            raise ValueError("invalid or duplicate target")
        by_target[t.target_id]=t
    predicted={}
    all_forecasts=set()
    for f in forecasts:
        if type(f) is not Forecast or f.target_id not in by_target or f.model_id not in model_ids:
            raise ValueError("unregistered forecast")
        key=(f.target_id,f.model_id)
        if key in all_forecasts:
            raise ValueError("duplicate forecast")
        all_forecasts.add(key)
        if _utc(f.recorded_at)>_utc(by_target[f.target_id].forecast_cutoff):
            raise ValueError("forecast recorded after target cutoff")
        if _utc(f.recorded_at)<=cutoff:
            predicted[key]=f.probability
    resolved={}
    all_resolutions=set()
    with store.transaction():
        for r in resolutions:
            if type(r) is not Resolution or r.target_id not in by_target or r.target_id in all_resolutions:
                raise ValueError("invalid or duplicate resolution")
            all_resolutions.add(r.target_id)
            recorded=_utc(r.recorded_at)
            if recorded<_utc(by_target[r.target_id].resolution_not_before):
                raise ValueError("resolution before target boundary")
            if recorded>cutoff:
                continue
            evidence=store.evidence_record(r.evidence_id)
            if evidence is None or evidence.recorded_at>recorded:
                raise ValueError("resolution evidence unavailable")
            resolved[r.target_id]=r.outcome
    paired=tuple(sorted(t for t in resolved if all((t,m) in predicted for m in model_ids)))
    unresolved=tuple(sorted(set(by_target)-set(resolved)))
    missing=tuple(sorted(set(resolved)-set(paired)))
    scores=[]
    with localcontext() as ctx:
        ctx.prec=64
        for m in model_ids:
            groups=[[] for _ in range(bins)]
            errors=[]
            for t in paired:
                p,y=predicted[t,m],Decimal(resolved[t])
                errors.append((p-y)**2)
                index=min(int(p*bins),bins-1)
                groups[index].append((p,y))
            calibration=[]
            for i,group in enumerate(groups):
                count=len(group)
                calibration.append(CalibrationBin(Decimal(i)/bins,Decimal(i+1)/bins,count,
                    sum((p for p,y in group),Decimal(0))/count if count else None,
                    sum((y for p,y in group),Decimal(0))/count if count else None))
            scores.append(ModelScore(m,sum(errors,Decimal(0))/len(errors) if errors else None,
                                      tuple(calibration)))
    return Evaluation(cutoff,len(targets),paired,unresolved,missing,tuple(scores))
