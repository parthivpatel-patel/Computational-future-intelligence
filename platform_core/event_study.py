"""Descriptive historical market-model event study over stored IEX bars.

No causal estimate, significance test, prospective trading signal, or
corporate-action correction. Exact minute alignment and complete matched
windows are required; no interpolation or silent return imputation.
"""
from dataclasses import dataclass
from datetime import datetime,timedelta
from decimal import Decimal,localcontext
import re

from .contracts import _utc
from .observations import normalize_equity

MINUTE=timedelta(minutes=1)


@dataclass(frozen=True)
class EventStudyPlan:
    event_id: str
    asset: str
    benchmark: str
    estimation_minutes: int=60
    event_minutes: int=10
    gap_minutes: int=5

    def __post_init__(self):
        if not isinstance(self.event_id,str) or not re.fullmatch(r"event:[0-9a-f]{64}",self.event_id):
            raise ValueError("invalid event identifier")
        for symbol in (self.asset,self.benchmark):
            if not isinstance(symbol,str) or not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,15}",symbol):
                raise ValueError("invalid symbol")
        if self.asset==self.benchmark:
            raise ValueError("distinct benchmark required")
        for n,lo,hi in ((self.estimation_minutes,20,390),(self.event_minutes,1,120),
                        (self.gap_minutes,0,60)):
            if type(n) is not int or not lo<=n<=hi:
                raise ValueError("invalid window")


@dataclass(frozen=True)
class ReturnPoint:
    end: datetime
    asset_return: Decimal
    benchmark_return: Decimal
    asset_sources: tuple[str,str]
    benchmark_sources: tuple[str,str]


@dataclass(frozen=True)
class AbnormalReturn:
    observation: ReturnPoint
    expected_return: Decimal
    abnormal_return: Decimal


@dataclass(frozen=True)
class EventStudy:
    plan: EventStudyPlan
    event_time: datetime
    event_recorded_at: datetime
    cutoff: datetime
    event_known_before_window: bool
    intercept: Decimal
    beta: Decimal
    estimation: tuple[ReturnPoint,...]
    event_window: tuple[AbnormalReturn,...]
    cumulative_abnormal_return: Decimal
    method: str="descriptive_ols_market_model_v1"


def _collect(store,ids,cutoff,symbol,required):
    if (not isinstance(ids,(tuple,list)) or not 1<=len(ids)<=32
            or any(not isinstance(i,str) for i in ids) or len(set(ids))!=len(ids)):
        raise ValueError("bounded unique source selection required")
    bars={}
    for sid in ids:
        page=normalize_equity(store.source_version(sid),cutoff=cutoff)
        if page.symbol!=symbol:
            raise ValueError("source symbol mismatch")
        for bar in page.bars:
            if bar.end not in required:
                continue
            if bar.volume<=0:
                raise ValueError("zero-volume bar in required window")
            previous=bars.get(bar.end)
            if previous is not None:
                if (bar.open,bar.high,bar.low,bar.close,bar.volume,bar.trade_count,bar.vwap)!=(
                    previous.open,previous.high,previous.low,previous.close,previous.volume,
                    previous.trade_count,previous.vwap):
                    raise ValueError("conflicting bar versions")
                if (bar.recorded_at,bar.source_version_id)>=(previous.recorded_at,previous.source_version_id):
                    continue
            bars[bar.end]=bar
    if required-set(bars):
        raise ValueError("incomplete matched minute window")
    return bars


def estimate_event_study(store,plan,*,asset_sources,benchmark_sources,cutoff):
    """Fit asset simple returns on benchmark returns in a separate pre-window.

    Event time is the stored proposal's caller-reported occurred_at. Only
    minute-aligned events are supported. The gap excludes immediately
    preceding returns from estimation. A close ending at the event time is
    the post-window baseline. Historical data acquired later is allowed only
    by the analysis cutoff, not represented as available before the event.
    """
    if type(plan) is not EventStudyPlan:
        raise ValueError("expected EventStudyPlan")
    cutoff=_utc(cutoff)
    with store.transaction():
        event=store.event_proposal(plan.event_id)
        if event is None or event.recorded_at>cutoff or event.occurred_at is None:
            raise ValueError("event time unavailable")
        anchor=_utc(event.occurred_at)
        if anchor.second or anchor.microsecond:
            raise ValueError("minute-aligned event required")
        pre_end=anchor-plan.gap_minutes*MINUTE
        pre=tuple(pre_end-(plan.estimation_minutes-i)*MINUTE
                  for i in range(1,plan.estimation_minutes+1))
        post=tuple(anchor+i*MINUTE for i in range(1,plan.event_minutes+1))
        if post[-1]>cutoff:
            raise ValueError("event window not completed")
        required=set(pre+post)|{t-MINUTE for t in pre+post}
        a=_collect(store,asset_sources,cutoff,plan.asset,required)
        b=_collect(store,benchmark_sources,cutoff,plan.benchmark,required)
        with localcontext() as ctx:
            ctx.prec=50
            def point(t):
                x,y=a[t-MINUTE],a[t]
                u,v=b[t-MINUTE],b[t]
                return ReturnPoint(t,y.close/x.close-1,v.close/u.close-1,
                    (x.source_version_id,y.source_version_id),
                    (u.source_version_id,v.source_version_id))
            sample=tuple(map(point,pre))
            mean_x=sum(p.benchmark_return for p in sample)/len(sample)
            mean_y=sum(p.asset_return for p in sample)/len(sample)
            denom=sum((p.benchmark_return-mean_x)**2 for p in sample)
            if denom<=Decimal("1e-24"):
                raise ValueError("insufficient benchmark variation")
            beta=sum((p.benchmark_return-mean_x)*(p.asset_return-mean_y)
                     for p in sample)/denom
            alpha=mean_y-beta*mean_x
            results=[]
            for t in post:
                p=point(t)
                expected=alpha+beta*p.benchmark_return
                results.append(AbnormalReturn(p,expected,p.asset_return-expected))
            car=sum((p.abnormal_return for p in results),Decimal(0))
        return EventStudy(plan,anchor,event.recorded_at,cutoff,event.recorded_at<=anchor,
                          alpha,beta,sample,tuple(results),car)
