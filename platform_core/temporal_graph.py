"""Evidence-linked relationship claims with independent valid and recorded time.

An edge is a candidate assertion, never proof of a causal or economic
relationship. Namespaced entity identifiers are supplied by trusted callers;
no automatic entity resolution or cross-market contract equivalence.
"""
from collections import deque
from dataclasses import dataclass
from datetime import datetime
import re

from .contracts import EventProposal, _id, _utc


def validate_node(value):
    if not isinstance(value,str) or not re.fullmatch(
            r"[a-z][a-z0-9_.]{0,63}:[A-Za-z0-9_.:-]{1,200}",value):
        raise ValueError("invalid namespaced entity identifier")


@dataclass(frozen=True)
class RelationClaim:
    claim_id: str
    subject: str
    predicate: str
    object: str
    polarity: str
    evidence_id: str
    recorded_at: datetime
    valid_from: datetime | None
    valid_until: datetime | None


def build_relation(get_evidence, *, subject,predicate,object,polarity,
                   evidence_id,recorded_at,valid_from=None,valid_until=None):
    validate_node(subject)
    validate_node(object)
    if not isinstance(predicate,str) or not re.fullmatch(
            r"[a-z][a-z0-9_.]{0,127}",predicate):
        raise ValueError("invalid predicate")
    if polarity not in ("supports","disputes"):
        raise ValueError("invalid claim polarity")
    if not isinstance(evidence_id,str):
        raise ValueError("invalid evidence identifier")
    recorded = _utc(recorded_at)
    evidence = get_evidence(evidence_id)
    if evidence is None or evidence.recorded_at > recorded:
        raise ValueError("evidence unavailable at relation recording time")
    start = None if valid_from is None else _utc(valid_from)
    end = None if valid_until is None else _utc(valid_until)
    if start is not None and end is not None and start >= end:
        raise ValueError("invalid effective interval")
    cid = _id("relation",subject,predicate,object,polarity,evidence_id,
              None if start is None else start.isoformat(),
              None if end is None else end.isoformat())
    return RelationClaim(cid,subject,predicate,object,polarity,evidence_id,
                         recorded,start,end)


@dataclass(frozen=True)
class Traversal:
    root: str
    claims: tuple[RelationClaim,...]
    visited: tuple[str,...]
    truncated: bool


def traverse(store, root, *, cutoff, effective_at=None, max_depth=2, max_edges=100):
    """Bounded deterministic outgoing traversal of visible supporting claims.

    Disputes are returned but never expanded; contradictory claims are not
    resolved. Depth is an intentional query boundary. The edge budget reports
    truncation rather than silently implying complete coverage.
    """
    validate_node(root)
    cutoff = _utc(cutoff)
    if effective_at is not None:
        effective_at = _utc(effective_at)
    if (type(max_depth) is not int or not 0 <= max_depth <= 10
            or type(max_edges) is not int or not 1 <= max_edges <= 1000):
        raise ValueError("invalid traversal bounds")
    queue=deque([(root,0)])
    visited={root}
    claims=[]
    truncated=False
    with store.transaction():
        while queue:
            node,depth=queue.popleft()
            if depth >= max_depth:
                continue
            remaining=max_edges-len(claims)
            rows=store.relations_from(node,cutoff=cutoff,effective_at=effective_at,
                                      limit=remaining+1)
            if len(rows)>remaining:
                truncated=True
                rows=rows[:remaining]
            for edge in rows:
                claims.append(edge)
                if edge.polarity=="supports" and edge.object not in visited:
                    visited.add(edge.object)
                    queue.append((edge.object,depth+1))
            if truncated:
                break
    return Traversal(root,tuple(claims),tuple(sorted(visited)),truncated)


@dataclass(frozen=True)
class EvidenceLineage:
    evidence_id: str
    source_version_id: str
    source_reference: str
    raw_sha256: str
    start: int
    end: int
    quote: str
    recorded_at: datetime


@dataclass(frozen=True)
class EventContext:
    event: EventProposal
    graph: Traversal
    lineage: tuple[EvidenceLineage, ...]
    lineage_truncated: bool


def event_context(store, event_id, *, cutoff, effective_at=None,
                  max_depth=2, max_edges=100, max_evidence=200):
    """Retrieve a visible event proposal and bounded candidate graph context.

    Evidence supporting the event and each returned claim is linked to its
    exact stored source version. No score or causal conclusion is inferred.
    """
    cutoff = _utc(cutoff)
    if not isinstance(event_id, str) or not re.fullmatch(r"event:[0-9a-f]{64}", event_id):
        raise ValueError("invalid event identifier")
    if type(max_evidence) is not int or not 1 <= max_evidence <= 1000:
        raise ValueError("invalid evidence budget")
    with store.transaction():
        event = store.event_proposal(event_id)
        if event is None or event.recorded_at > cutoff:
            raise ValueError("event unavailable at cutoff")
        graph = traverse(store, event_id, cutoff=cutoff, effective_at=effective_at,
                         max_depth=max_depth, max_edges=max_edges)
        # Event evidence comes first, followed by deterministic graph claim order.
        ids = tuple(dict.fromkeys((*event.evidence_ids,
                                  *(claim.evidence_id for claim in graph.claims))))
        records = []
        for eid in ids[:max_evidence]:
            evidence = store.evidence_record(eid)
            if evidence is None or evidence.recorded_at > cutoff:
                raise ValueError("unavailable context evidence")
            source = store.source_version(evidence.source_version_id)
            if source is None or source.recorded_at > cutoff:
                raise ValueError("unavailable context source")
            records.append(EvidenceLineage(eid, source.version_id, source.reference,
                source.raw_sha256, evidence.start, evidence.end, evidence.quote,
                evidence.recorded_at))
        return EventContext(event, graph, tuple(records), len(ids) > max_evidence)
