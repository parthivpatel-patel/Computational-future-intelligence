"""Conservative, evidence-linked entity identity lookup.

No fuzzy matching, transitive identity inference, or ticker-based automatic
merges. The graph contains caller assertions, not independently verified IDs.
"""
from dataclasses import dataclass
from .contracts import _utc
from .temporal_graph import RelationClaim, validate_node

PREDICATE = "identity.maps_to"


@dataclass(frozen=True)
class IdentityResolution:
    alias: str
    canonical: str | None
    status: str
    claims: tuple[RelationClaim, ...]


def resolve_identity(store, alias, *, cutoff, effective_at, limit=100):
    """Return a direct mapping only when exactly one candidate is undisputed.

    A mapping with unspecified effective bounds remains a caller assertion.
    No result under a truncated query is considered resolved.
    """
    validate_node(alias)
    if not alias.startswith("alias."):
        raise ValueError("expected explicit alias namespace")
    cutoff,effective_at=_utc(cutoff),_utc(effective_at)
    if type(limit) is not int or not 1<=limit<=1000:
        raise ValueError("invalid claim budget")
    with store.transaction():
        rows=store.relations_from(alias,cutoff=cutoff,effective_at=effective_at,limit=limit+1)
        claims=tuple(c for c in rows[:limit] if c.predicate==PREDICATE)
        if len(rows)>limit:
            return IdentityResolution(alias,None,"incomplete",claims)
        supported={c.object for c in claims if c.polarity=="supports"}
        disputed={c.object for c in claims if c.polarity=="disputes"}
        if any(not target.startswith(("issuer:","security:","contract:"))
               for target in supported|disputed):
            return IdentityResolution(alias,None,"invalid_mapping",claims)
        if not supported:
            return IdentityResolution(alias,None,"unresolved",claims)
        if len(supported)>1:
            return IdentityResolution(alias,None,"ambiguous",claims)
        target=next(iter(supported))
        if target in disputed:
            return IdentityResolution(alias,None,"contested",claims)
        return IdentityResolution(alias,target,"candidate_mapping",claims)
