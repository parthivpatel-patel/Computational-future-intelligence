"""Bounded deterministic research workflow for trusted local handlers.

Logical roles are explicit; this executor does not call hosted models,
download tools, trade, publish, or autonomously deploy changes. Handler
side effects, isolation and wall-clock deadlines are host responsibilities.
"""
from dataclasses import dataclass
from datetime import datetime
import hashlib
import heapq
import json
import re
from types import MappingProxyType

from .contracts import _utc

MAX_OUTPUT=65536
ROLES=frozenset(("observe","hypothesize","test","challenge","validate"))


def _name(value):
    if not isinstance(value,str) or not re.fullmatch(r"[a-z][a-z0-9_.-]{0,63}",value):
        raise ValueError("invalid workflow identifier")


@dataclass(frozen=True)
class Step:
    step_id: str
    handler: str
    role: str
    dependencies: tuple[str,...]=()

    def __post_init__(self):
        _name(self.step_id)
        _name(self.handler)
        if self.role not in ROLES:
            raise ValueError("invalid role")
        if type(self.dependencies) is not tuple or len(self.dependencies)>32:
            raise ValueError("invalid dependencies")
        for dep in self.dependencies:
            _name(dep)
        if self.step_id in self.dependencies or len(set(self.dependencies))!=len(self.dependencies):
            raise ValueError("self or duplicate dependency")


@dataclass(frozen=True)
class Workflow:
    steps: tuple[Step,...]

    def order(self):
        if type(self.steps) is not tuple or not 1<=len(self.steps)<=64:
            raise ValueError("bounded step collection required")
        if any(type(step) is not Step for step in self.steps):
            raise ValueError("invalid step")
        items={s.step_id:s for s in self.steps}
        if len(items)!=len(self.steps):
            raise ValueError("duplicate step")
        pending={s.step_id:len(s.dependencies) for s in self.steps}
        children={k:[] for k in items}
        for s in self.steps:
            for d in s.dependencies:
                if d not in items:
                    raise ValueError("missing dependency")
                children[d].append(s.step_id)
        ready=[k for k,v in pending.items() if not v]
        heapq.heapify(ready)
        result=[]
        while ready:
            k=heapq.heappop(ready)
            result.append(items[k])
            for child in children[k]:
                pending[child]-=1
                if not pending[child]:
                    heapq.heappush(ready,child)
        if len(result)!=len(items):
            raise ValueError("dependency cycle")
        return tuple(result)


@dataclass(frozen=True)
class Context:
    cutoff: datetime
    dependencies: object


@dataclass(frozen=True)
class StepResult:
    step_id: str
    role: str
    status: str
    output_json: str | None
    sha256: str | None
    reason: str | None


@dataclass(frozen=True)
class WorkflowResult:
    cutoff: datetime
    steps: tuple[StepResult,...]
    complete: bool
    publication_authorized: bool=False


class ExpectedResearchFailure(Exception):
    """A handler may explicitly abstain without exposing exception text."""


def _canonical(value):
    if not isinstance(value,dict):
        raise ValueError("handler output must be an object")
    # Reject non-string keys and non-JSON types instead of coercing them.
    def visit(v,depth=0):
        if depth>32:
            raise ValueError("nested output exceeds depth")
        if type(v) is dict:
            if any(type(k) is not str for k in v):
                raise ValueError("nonstring JSON key")
            for item in v.values():
                visit(item,depth+1)
        elif type(v) is list:
            for item in v:
                visit(item,depth+1)
        elif v is not None and type(v) not in (str,int,bool,float):
            raise ValueError("unsupported JSON type")
    visit(value)
    out=json.dumps(value,sort_keys=True,ensure_ascii=True,allow_nan=False,separators=(",",":"))
    if len(out)>MAX_OUTPUT:
        raise ValueError("output size exceeded")
    return out


def execute(workflow,handlers,*,cutoff,max_steps=64):
    """Execute validated DAG in deterministic order, with explicit abstention.

    Dependency outputs are independently decoded for each invocation so
    mutations cannot change the prior results. Expected failures and invalid
    outputs block descendants; unexpected exceptions propagate to the host.
    A successful validator step is not approval to deploy or publish.
    """
    if type(workflow) is not Workflow or type(max_steps) is not int or not 1<=max_steps<=64:
        raise ValueError("invalid execution configuration")
    cutoff=_utc(cutoff)
    order=workflow.order()
    if any(s.handler not in handlers or not callable(handlers[s.handler]) for s in order):
        raise ValueError("unregistered handler")
    results={}
    executed=0
    for s in order:
        if any(results[d].status!="completed" for d in s.dependencies):
            result=StepResult(s.step_id,s.role,"blocked",None,None,"dependency_unavailable")
        elif executed>=max_steps:
            result=StepResult(s.step_id,s.role,"blocked",None,None,"step_budget")
        else:
            executed+=1
            deps=MappingProxyType({d:json.loads(results[d].output_json) for d in s.dependencies})
            try:
                value=handlers[s.handler](Context(cutoff,deps))
            except ExpectedResearchFailure:
                result=StepResult(s.step_id,s.role,"abstained",None,None,"handler_abstained")
            else:
                try:
                    text=_canonical(value)
                except (ValueError,TypeError,RecursionError,OverflowError):
                    result=StepResult(s.step_id,s.role,"failed",None,None,"invalid_output")
                else:
                    result=StepResult(s.step_id,s.role,"completed",text,
                                      hashlib.sha256(text.encode("ascii")).hexdigest(),None)
        results[s.step_id]=result
    return WorkflowResult(cutoff,tuple(results.values()),
                          all(r.status=="completed" for r in results.values()))
