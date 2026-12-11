"""Constrained local model adapter boundary for research hypotheses.

Trusted adapters run in-process, not in a sandbox. This module does not
implement a hosted API, credential use, model weights, or network isolation.
A structurally valid hypothesis is not a verified fact or investment signal.
"""
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import re
from threading import Lock

from .contracts import _utc
from .research_workflow import _canonical
from .temporal_graph import validate_node

MAX_INPUT=65536
MAX_OUTPUT=16384


def _name(value):
    if not isinstance(value,str) or not re.fullmatch(r"[a-z][a-z0-9_.-]{0,127}",value):
        raise ValueError("invalid model identifier")


def _identifier(value,prefix):
    if not isinstance(value,str) or not re.fullmatch(prefix+r":[0-9a-f]{64}",value):
        raise ValueError("invalid record identifier")


def _unique(pairs):
    result={}
    for k,v in pairs:
        if k in result:
            raise ValueError("duplicate JSON key")
        result[k]=v
    return result


def _hash(raw):
    return hashlib.sha256(raw).hexdigest()


@dataclass(frozen=True)
class ModelSpec:
    name: str
    version: str
    locality: str

    def __post_init__(self):
        _name(self.name)
        if not isinstance(self.version,str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}",self.version):
            raise ValueError("invalid model version")
        if self.locality not in ("local","external"):
            raise ValueError("invalid locality")


@dataclass(frozen=True)
class ResearchGrant:
    model: ModelSpec
    event_id: str
    evidence_ids: tuple[str,...]
    target_nodes: tuple[str,...]
    approval_reference: str

    def __post_init__(self):
        if type(self.model) is not ModelSpec:
            raise ValueError("model specification required")
        _identifier(self.event_id,"event")
        for items,limit,validate in (
                (self.evidence_ids,32,lambda x:_identifier(x,"evidence")),
                (self.target_nodes,32,validate_node)):
            if type(items) is not tuple or not 1<=len(items)<=limit:
                raise ValueError("bounded explicit grant scope required")
            for x in items:
                validate(x)
            if len(set(items))!=len(items):
                raise ValueError("duplicate grant scope")
        if (not isinstance(self.approval_reference,str) or not self.approval_reference.strip()
                or len(self.approval_reference)>256):
            raise ValueError("explicit approval reference required")


@dataclass(frozen=True)
class Hypothesis:
    target: str
    statement: str
    evidence_ids: tuple[str,...]


@dataclass(frozen=True)
class ModelReceipt:
    model: ModelSpec
    event_id: str
    cutoff: datetime
    input_sha256: str
    output_sha256: str | None
    status: str
    hypotheses: tuple[Hypothesis,...]
    reason: str | None
    approval_reference: str
    verified: bool=False


class GatewayError(RuntimeError):
    pass


class ModelAbstention(Exception):
    """An adapter explicitly reports that no usable proposal is available."""


class Gateway:
    """Exact grant scope, per-instance call/byte budgets, strict output parsing.

    No external adapter is invoked. The locality declaration and the adapter
    implementation must be trusted by the host. Byte budgets are not tokens,
    monetary caps or compute limits. No automatic retries.
    """
    def __init__(self,adapters,*,max_calls=8,max_input_bytes=MAX_INPUT,max_output_bytes=MAX_OUTPUT):
        for value,limit in ((max_calls,64),(max_input_bytes,MAX_INPUT),
                            (max_output_bytes,MAX_OUTPUT)):
            if type(value) is not int or not 1<=value<=limit:
                raise ValueError("invalid gateway budget")
        self._adapters=dict(adapters)
        if any(type(m) is not ModelSpec or not callable(fn)
               for m,fn in self._adapters.items()):
            raise ValueError("invalid adapter registry")
        self.max_calls=max_calls
        self.max_input_bytes=max_input_bytes
        self.max_output_bytes=max_output_bytes
        self._calls=0
        self._lock=Lock()

    @property
    def calls(self):
        with self._lock:
            return self._calls

    def propose(self,store,grant,*,cutoff):
        if type(grant) is not ResearchGrant:
            raise ValueError("exact research grant required")
        cutoff=_utc(cutoff)
        if grant.model.locality!="local":
            raise GatewayError("external model invocation disabled")
        adapter=self._adapters.get(grant.model)
        if adapter is None:
            raise GatewayError("model not registered")
        # Construct only the explicitly authorized source spans, not whole
        # documents, source URLs, credentials or arbitrary portfolio inputs.
        with store.transaction():
            event=store.event_proposal(grant.event_id)
            if event is None or event.recorded_at>cutoff:
                raise ValueError("event unavailable at cutoff")
            if not set(event.evidence_ids)<=set(grant.evidence_ids):
                raise ValueError("event evidence scope incomplete")
            evidence=[]
            for eid in sorted(grant.evidence_ids):
                record=store.evidence_record(eid)
                if record is None or record.recorded_at>cutoff:
                    raise ValueError("evidence unavailable at cutoff")
                source=store.source_version(record.source_version_id)
                if source is None or source.recorded_at>cutoff:
                    raise ValueError("source unavailable at cutoff")
                evidence.append(dict(evidence_id=eid,source_version_id=source.version_id,
                    raw_sha256=source.raw_sha256,start=record.start,end=record.end,
                    quote=record.quote))
            request=dict(schema="research_hypotheses_v1",event_id=grant.event_id,
                event_category=event.category,cutoff=cutoff.isoformat(),
                event_evidence_ids=list(event.evidence_ids),
                target_nodes=sorted(grant.target_nodes),evidence=evidence)
            try:
                raw=_canonical(request).encode("ascii")
            except ValueError:
                raise GatewayError("input exceeds supported bounds") from None
            if len(raw)>self.max_input_bytes:
                raise GatewayError("input byte budget exceeded")
        with self._lock:
            if self._calls>=self.max_calls:
                raise GatewayError("call budget exhausted")
            self._calls+=1
        def receipt(status,items=(),reason=None,digest=None):
            return ModelReceipt(grant.model,grant.event_id,cutoff,_hash(raw),digest,
                                status,items,reason,grant.approval_reference)
        try:
            output=adapter(raw)
        except ModelAbstention:
            return receipt("abstained",reason="adapter_abstained")
        # Unexpected adapter failures propagate; no automatic retries.
        if type(output) is not bytes or not 1<=len(output)<=self.max_output_bytes:
            return receipt("rejected",reason="invalid_output_size_or_type")
        digest=_hash(output)
        try:
            parsed=json.loads(output.decode("utf-8"),object_pairs_hook=_unique)
            if type(parsed) is not dict or set(parsed)!={"hypotheses"}:
                raise ValueError("invalid schema")
            rows=parsed["hypotheses"]
            if type(rows) is not list or len(rows)>16:
                raise ValueError("invalid proposal count")
            items=[]
            seen=set()
            for row in rows:
                if type(row) is not dict or set(row)!={"target","statement","evidence_ids"}:
                    raise ValueError("invalid hypothesis")
                target,text,ids=row["target"],row["statement"],row["evidence_ids"]
                if target not in grant.target_nodes or not isinstance(text,str) or not text.strip() or len(text)>1000:
                    raise ValueError("invalid target or statement")
                # Reject unpaired surrogate code points and control characters.
                text.encode("utf-8",errors="strict")
                if any(ord(c)<32 for c in text):
                    raise ValueError("invalid statement characters")
                if (type(ids) is not list or not 1<=len(ids)<=16
                        or any(not isinstance(e,str) or e not in grant.evidence_ids for e in ids)
                        or len(set(ids))!=len(ids)):
                    raise ValueError("unknown evidence reference")
                key=(target,text,tuple(sorted(ids)))
                if key in seen:
                    raise ValueError("duplicate proposal")
                seen.add(key)
                items.append(Hypothesis(*key))
        except (ValueError,TypeError,RecursionError):
            return receipt("rejected",reason="invalid_output_schema",digest=digest)
        if not items:
            return receipt("abstained",reason="no_proposals",digest=digest)
        return receipt("candidate",tuple(items),digest=digest)
