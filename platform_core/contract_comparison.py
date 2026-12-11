"""Compare reviewed prediction contract quote observations, not forecasts.

The review is a caller assertion bound to exact snapshot content and outcome
labels. No text similarity or automatic contract equivalence is accepted.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, localcontext
import re

from .contracts import _utc
from .prediction_markets import normalize_market


@dataclass(frozen=True)
class ComparisonReview:
    left_source_id: str
    right_source_id: str
    left_outcome: str
    right_outcome: str
    reviewer_reference: str
    reviewed_at: datetime

    def __post_init__(self):
        for source in (self.left_source_id,self.right_source_id):
            if not isinstance(source,str) or not re.fullmatch(r"source:[0-9a-f]{64}",source):
                raise ValueError("invalid review source")
        if self.left_source_id==self.right_source_id:
            raise ValueError("distinct snapshots required")
        for value in (self.left_outcome,self.right_outcome,self.reviewer_reference):
            if not isinstance(value,str) or not value.strip() or len(value)>256:
                raise ValueError("invalid review metadata")
        _utc(self.reviewed_at)


@dataclass(frozen=True)
class QuoteComparison:
    review: ComparisonReview
    left_provider: str
    right_provider: str
    left_price: Decimal
    right_price: Decimal
    difference: Decimal
    absolute_difference: Decimal
    left_recording_age: timedelta
    right_recording_age: timedelta
    recording_skew: timedelta
    cutoff: datetime
    measure: str = "reported_price_difference"


def compare_quotes(store, review, *, cutoff, maximum_age, maximum_skew):
    """Difference of two provider-reported prices for a reviewed outcome pair.

    Receipt recording time is not exchange quote freshness. Even a small
    recording skew cannot establish contemporaneous executable quotes.
    No fees, bid/ask crossing, probability calibration or trading signal.
    """
    if type(review) is not ComparisonReview:
        raise ValueError("explicit snapshot-specific review required")
    cutoff=_utc(cutoff)
    reviewed=_utc(review.reviewed_at)
    for duration in (maximum_age,maximum_skew):
        if not isinstance(duration,timedelta) or duration<timedelta(0):
            raise ValueError("invalid freshness limit")
    if reviewed>cutoff:
        raise ValueError("review unavailable at cutoff")
    with store.transaction():
        left=normalize_market(store.source_version(review.left_source_id),cutoff=cutoff)
        right=normalize_market(store.source_version(review.right_source_id),cutoff=cutoff)
    if left.provider==right.provider:
        raise ValueError("cross-provider review required")
    if max(left.recorded_at,right.recorded_at)>reviewed:
        raise ValueError("review predates snapshot")
    if not left.rules or not right.rules:
        raise ValueError("settlement text required")
    if left.closed is True or right.closed is True or left.active is False or right.active is False:
        raise ValueError("inactive snapshot")
    if any(s.status is not None and s.status not in ("active","open") for s in (left,right)):
        raise ValueError("unsupported market status")
    if any(s.closes_or_ends_at is None or s.closes_or_ends_at<=cutoff for s in (left,right)):
        raise ValueError("unknown or elapsed market end")
    ages=(cutoff-left.recorded_at,cutoff-right.recorded_at)
    skew=abs(left.recorded_at-right.recorded_at)
    if max(ages)>maximum_age or skew>maximum_skew:
        raise ValueError("recording age or skew exceeds limit")
    def price(snapshot,label):
        values=[o.reported_price for o in snapshot.outcomes if o.label==label]
        if len(values)!=1 or values[0] is None:
            raise ValueError("reviewed outcome price unavailable")
        return values[0]
    a,b=price(left,review.left_outcome),price(right,review.right_outcome)
    with localcontext() as context:
        context.prec=32
        delta=a-b
        magnitude=abs(delta)
    return QuoteComparison(review,left.provider,right.provider,a,b,delta,magnitude,
                           *ages,skew,cutoff)
