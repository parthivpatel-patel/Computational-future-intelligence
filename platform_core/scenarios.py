"""Explicit-assumption scenario arithmetic, not an estimated risk model.

Amounts are signed base-currency marked exposures for linear instruments.
No leverage, option payoff, FX conversion, price prediction or trading logic.
"""
from dataclasses import dataclass
from decimal import Decimal, localcontext
import re

from .exposure import ExposureResult


def _id(value):
    if not isinstance(value,str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}",value):
        raise ValueError("invalid identifier")


def _decimal(value):
    if (type(value) is not Decimal or not value.is_finite()
            or len(value.as_tuple().digits)>24
            or abs(value.as_tuple().exponent)>12 or abs(value)>Decimal("1e15")):
        raise ValueError("bounded exact decimal required")
    return value


@dataclass(frozen=True)
class LinearPosition:
    holding_id: str
    marked_exposure: Decimal
    currency: str

    def __post_init__(self):
        _id(self.holding_id)
        _decimal(self.marked_exposure)
        if not isinstance(self.currency,str) or not re.fullmatch(r"[A-Z]{3}",self.currency):
            raise ValueError("currency code required")


@dataclass(frozen=True)
class Shock:
    holding_id: str
    return_fraction: Decimal
    assumption_reference: str

    def __post_init__(self):
        _id(self.holding_id)
        if not Decimal("-1")<=_decimal(self.return_fraction)<=Decimal("10"):
            raise ValueError("shock outside supported bounds")
        if (not isinstance(self.assumption_reference,str) or not self.assumption_reference.strip()
                or len(self.assumption_reference)>256):
            raise ValueError("explicit assumption reference required")


@dataclass(frozen=True)
class ScenarioLine:
    holding_id: str
    marked_exposure: Decimal
    return_fraction: Decimal
    conditional_pnl: Decimal
    assumption_reference: str
    candidate_path_count: int
    returned_disputes: bool


@dataclass(frozen=True)
class ScenarioResult:
    event_id: str
    currency: str
    lines: tuple[ScenarioLine,...]
    included_gross_exposure: Decimal
    total_gross_exposure: Decimal
    included_conditional_pnl: Decimal
    unmodeled_holding_ids: tuple[str,...]
    graph_incomplete: bool
    all_supplied_positions_modeled: bool
    method: str = "user_assumed_linear_scenario"


def evaluate_scenario(report, positions, shocks, *, currency):
    """Compute sum of signed exposure times explicit return shock.

    Shocks must reference a returned candidate path, but path presence does
    not establish causal validity or direction. Disputes remain visible.
    Missing shocks remain unmodeled, never zero-imputed. No expected P&L.
    """
    if type(report) is not ExposureResult:
        raise ValueError("candidate exposure report required")
    if (not isinstance(currency,str) or not re.fullmatch(r"[A-Z]{3}",currency)
            or not isinstance(positions,(tuple,list)) or not 1<=len(positions)<=1000
            or not isinstance(shocks,(tuple,list)) or len(shocks)>1000):
        raise ValueError("invalid scenario configuration")
    paths={}
    for p in report.candidates:
        paths.setdefault(p.holding_id,[]).append(p)
    report_ids=set(paths)|set(report.unmatched_holding_ids)
    by_id={}
    for p in positions:
        if (type(p) is not LinearPosition or p.currency!=currency
                or p.holding_id in by_id or p.holding_id not in report_ids):
            raise ValueError("invalid or duplicate position")
        by_id[p.holding_id]=p
    if set(by_id)!=report_ids:
        raise ValueError("positions must cover the report holdings")
    selected={}
    for s in shocks:
        if (type(s) is not Shock or s.holding_id not in by_id
                or s.holding_id not in paths or s.holding_id in selected):
            raise ValueError("shock requires unique candidate-linked holding")
        selected[s.holding_id]=s
    with localcontext() as ctx:
        ctx.prec=64
        lines=tuple(ScenarioLine(k,by_id[k].marked_exposure,
            selected[k].return_fraction,by_id[k].marked_exposure*selected[k].return_fraction,
            selected[k].assumption_reference,len(paths[k]),any(p.contested for p in paths[k]))
            for k in sorted(selected))
        included=sum((abs(line.marked_exposure) for line in lines),Decimal(0))
        total=sum((abs(p.marked_exposure) for p in positions),Decimal(0))
        pnl=sum((line.conditional_pnl for line in lines),Decimal(0))
    unmodeled=tuple(sorted(set(by_id)-set(selected)))
    return ScenarioResult(report.event_id,currency,lines,included,total,pnl,unmodeled,
                          report.incomplete,not unmodeled)
