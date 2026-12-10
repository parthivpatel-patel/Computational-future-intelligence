"""Bounded candidate relationship paths to caller-supplied portfolio entities.

This is evidence-linked connectivity, not causal attribution, a probability
forecast, investment advice, or a verified economic exposure model.
"""
from collections import deque
from dataclasses import dataclass
from datetime import datetime
import re

from .contracts import _utc
from .temporal_graph import EvidenceLineage, RelationClaim, validate_node


@dataclass(frozen=True)
class Holding:
    holding_id: str
    entity: str

    def __post_init__(self):
        if not isinstance(self.holding_id, str) or not re.fullmatch(
                r"[A-Za-z0-9_.:-]{1,128}", self.holding_id):
            raise ValueError("invalid holding identifier")
        validate_node(self.entity)
        if self.entity.split(":", 1)[0] in ("event", "source", "evidence"):
            raise ValueError("holding must identify a market/entity node")


@dataclass(frozen=True)
class CandidatePath:
    holding_id: str
    nodes: tuple[str, ...]
    supporting: tuple[RelationClaim, ...]
    disputes: tuple[RelationClaim, ...]

    @property
    def contested(self):
        return bool(self.disputes)


@dataclass(frozen=True)
class ExposureResult:
    event_id: str
    cutoff: datetime
    effective_at: datetime
    candidates: tuple[CandidatePath, ...]
    unmatched_holding_ids: tuple[str, ...]
    lineage: tuple[EvidenceLineage, ...]
    scanned_edges: int
    explored_paths: int
    incomplete: bool
    reasons: tuple[str, ...]


def candidate_exposures(store, event_id, holdings, *, predicates, cutoff,
                        effective_at, max_depth=3, max_edges=500,
                        max_paths=500, max_evidence=1000):
    """Return bounded, explicit candidate paths, with visible disputes.

    Direction and predicate allowlist are caller-chosen. No reverse edges,
    inferred links, or implied truth. Unmatched means no returned path, not
    no exposure. Effective time and recorded cutoff are independent.
    """
    cutoff, effective_at = _utc(cutoff), _utc(effective_at)
    if not isinstance(event_id, str) or not re.fullmatch(r"event:[0-9a-f]{64}", event_id):
        raise ValueError("invalid event identifier")
    if (type(max_depth) is not int or not 1 <= max_depth <= 8
            or type(max_edges) is not int or not 1 <= max_edges <= 1000
            or type(max_paths) is not int or not 1 <= max_paths <= 1000
            or type(max_evidence) is not int or not 1 <= max_evidence <= 1000):
        raise ValueError("invalid query budget")
    if not isinstance(holdings, (tuple, list)) or not 1 <= len(holdings) <= 1000:
        raise ValueError("bounded holdings required")
    targets, ids = {}, set()
    for holding in holdings:
        if type(holding) is not Holding or holding.holding_id in ids:
            raise ValueError("invalid or duplicate holding")
        ids.add(holding.holding_id)
        targets.setdefault(holding.entity, []).append(holding.holding_id)
    if (not isinstance(predicates, (tuple, list, frozenset))
            or not 1 <= len(predicates) <= 32
            or any(not isinstance(v,str) or not re.fullmatch(r"[a-z][a-z0-9_.]{0,127}",v)
                   for v in predicates)):
        raise ValueError("explicit predicate allowlist required")
    allowed = frozenset(predicates)
    queue = deque([((event_id,), (), ())])
    cache, matches, found, reasons = {}, [], set(), set()
    scanned, explored = 0, 0
    with store.transaction():
        event = store.event_proposal(event_id)
        if event is None or event.recorded_at > cutoff:
            raise ValueError("event unavailable at cutoff")
        while queue:
            if explored >= max_paths:
                reasons.add("path_budget")
                break
            nodes, support, disputes = queue.popleft()
            explored += 1
            node = nodes[-1]
            if support and node in targets:
                for holding_id in sorted(targets[node]):
                    if len(matches) >= max_paths:
                        reasons.add("result_budget")
                        break
                    matches.append(CandidatePath(holding_id, nodes, support, disputes))
                    found.add(holding_id)
            if len(support) >= max_depth:
                continue
            if node not in cache:
                remaining = max_edges - scanned
                rows = store.relations_from(node, cutoff=cutoff,
                    effective_at=effective_at, limit=remaining+1)
                if len(rows) > remaining:
                    reasons.add("edge_budget")
                rows = rows[:remaining]
                scanned += len(rows)
                groups = {}
                for claim in rows:
                    if claim.predicate in allowed:
                        groups.setdefault((claim.predicate, claim.object), []).append(claim)
                cache[node] = groups
            for (_, target), claims in sorted(cache[node].items()):
                if target in nodes:
                    continue
                opposing = tuple(c for c in claims if c.polarity == "disputes")
                for claim in claims:
                    if claim.polarity != "supports":
                        continue
                    # Count pending paths as well as explored paths, bounding memory.
                    if explored + len(queue) >= max_paths:
                        reasons.add("path_budget")
                        break
                    queue.append((nodes+(target,),support+(claim,),disputes+opposing))
        evidence_ids = tuple(dict.fromkeys((*event.evidence_ids,
            *(c.evidence_id for path in matches for c in (*path.supporting,*path.disputes)))))
        if len(evidence_ids) > max_evidence:
            reasons.add("evidence_budget")
        lineage = []
        for eid in evidence_ids[:max_evidence]:
            evidence = store.evidence_record(eid)
            if evidence is None or evidence.recorded_at > cutoff:
                raise ValueError("unavailable path evidence")
            source = store.source_version(evidence.source_version_id)
            if source is None or source.recorded_at > cutoff:
                raise ValueError("unavailable path source")
            lineage.append(EvidenceLineage(eid, source.version_id, source.reference,
                source.raw_sha256, evidence.start, evidence.end, evidence.quote,
                evidence.recorded_at))
    return ExposureResult(event_id, cutoff, effective_at, tuple(matches),
        tuple(sorted(ids-found)), tuple(lineage), scanned, explored,
        bool(reasons), tuple(sorted(reasons)))
