"""Connect imported candidate evidence to explicit event and graph proposals.

No relationship, entity, polarity or event time is inferred from a quote.
The trusted caller supplies interpretations; exact source provenance is
rechecked before the existing ledger APIs are used.
"""
from dataclasses import dataclass, replace
from datetime import datetime
import re

from .contracts import _utc
from .extraction_bridge import ImportedClaims, import_claims, _digest
from .temporal_graph import RelationClaim
from .contracts import EventProposal


@dataclass(frozen=True)
class ClaimRef:
    source_version_id: str
    claim_id: str

    def __post_init__(self):
        if (not isinstance(self.source_version_id,str)
                or not re.fullmatch(r"source:[0-9a-f]{64}",self.source_version_id)
                or not isinstance(self.claim_id,str)
                or not re.fullmatch(r"[0-9a-f]{20}",self.claim_id)):
            raise ValueError("invalid imported claim reference")


@dataclass(frozen=True)
class DocumentClaimRef:
    document_id: str
    claim_id: str

    def __post_init__(self):
        if (not isinstance(self.document_id,str)
                or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,256}",self.document_id)
                or not isinstance(self.claim_id,str)
                or not re.fullmatch(r"[0-9a-f]{20}",self.claim_id)):
            raise ValueError("invalid document claim reference")


@dataclass(frozen=True)
class DocumentImport:
    document: dict
    raw: bytes
    text: str
    claims: tuple[dict,...]
    available_at: datetime


@dataclass(frozen=True)
class RelationInput:
    subject: str | None
    predicate: str
    object: str
    polarity: str
    evidence: ClaimRef | DocumentClaimRef
    valid_from: datetime | None = None
    valid_until: datetime | None = None


@dataclass(frozen=True)
class LinkedEvent:
    event: EventProposal
    relations: tuple[RelationClaim,...]


def link_imported_event(store, *, receipts, category, event_claims, relations,
                        recorded_at, occurred_at=None):
    """Atomically register explicit candidate event and relationship proposals.

    None as a relation subject means the newly proposed event. Other subjects
    and objects are explicit node identifiers. Source-scoped external claim
    IDs must resolve against a supplied receipt and an immutable stored span.
    Replaying identical inputs at the original recording time is idempotent.
    """
    recorded_at=_utc(recorded_at)
    occurred_at=None if occurred_at is None else _utc(occurred_at)
    if (type(receipts) not in (list,tuple) or not 1<=len(receipts)<=32
            or any(type(r) is not ImportedClaims for r in receipts)
            or type(event_claims) not in (list,tuple) or not 1<=len(event_claims)<=32
            or any(type(ref) is not ClaimRef for ref in event_claims)
            or len(set(event_claims))!=len(event_claims)
            or type(relations) not in (list,tuple) or len(relations)>100
            or any(type(row) is not RelationInput or type(row.evidence) is not ClaimRef
                   for row in relations)):
        raise ValueError("invalid bounded linkage request")

    with store.transaction():
        mappings={}
        sources={}
        for receipt in receipts:
            if (type(receipt.mappings) is not tuple or len(receipt.mappings)>10000
                    or not isinstance(receipt.source_version_id,str)
                    or not re.fullmatch(r"source:[0-9a-f]{64}",receipt.source_version_id)):
                raise ValueError("invalid receipt")
            source=store.source_version(receipt.source_version_id)
            if (source is None or not source.source_id.startswith("extractor:")
                    or source.recorded_at>recorded_at):
                raise ValueError("imported source unavailable")
            sources[source.version_id]=source
            for pair in receipt.mappings:
                if type(pair) is not tuple or len(pair)!=2:
                    raise ValueError("invalid claim mapping")
                ref=ClaimRef(source.version_id,pair[0])
                eid=pair[1]
                if not isinstance(eid,str) or not re.fullmatch(r"evidence:[0-9a-f]{64}",eid):
                    raise ValueError("invalid platform evidence ID")
                if ref in mappings and mappings[ref]!=eid:
                    raise ValueError("conflicting claim mapping")
                mappings[ref]=eid

        def resolve(ref):
            eid=mappings.get(ref)
            source=sources.get(ref.source_version_id)
            evidence=None if eid is None else store.evidence_record(eid)
            if (source is None or evidence is None
                    or evidence.source_version_id!=source.version_id
                    or evidence.recorded_at>recorded_at):
                raise ValueError("imported evidence unavailable")
            key=f"{source.raw_sha256}:{source.text_sha256}:{evidence.start}:{evidence.end}"
            if _digest(key.encode("utf-8"))[:20]!=ref.claim_id:
                raise ValueError("imported claim mapping mismatch")
            return evidence.evidence_id

        ids=tuple(resolve(ref) for ref in event_claims)
        edge_evidence=tuple(resolve(row.evidence) for row in relations)
        event=store.propose_event(category=category,evidence_ids=ids,
            recorded_at=recorded_at,occurred_at=occurred_at)
        edges=[]
        for row,eid in zip(relations,edge_evidence):
            edge=store.add_relation(subject=event.event_id if row.subject is None else row.subject,
                predicate=row.predicate,object=row.object,polarity=row.polarity,
                evidence_id=eid,recorded_at=recorded_at,
                valid_from=row.valid_from,valid_until=row.valid_until)
            edges.append(edge)
        return LinkedEvent(event,tuple(edges))


@dataclass(frozen=True)
class ImportedEvent:
    receipts: tuple[ImportedClaims,...]
    linked: LinkedEvent


def import_and_link_event(store, *, documents, category, event_claims, relations,
                          recorded_at, occurred_at=None):
    """Import a bounded document batch and link explicit claims atomically.

    Document IDs must be unique within this batch. Caller-selected document
    claim references are resolved to the source-version-scoped ledger IDs;
    no automatic event or relationship interpretation is performed. Existing
    evidence is reused under the importer's original chronology rules.
    """
    recorded_at=_utc(recorded_at)
    if (type(documents) not in (list,tuple) or not 1<=len(documents)<=8
            or any(type(d) is not DocumentImport or type(d.document) is not dict
                   or type(d.claims) is not tuple for d in documents)
            or type(event_claims) not in (list,tuple) or not 1<=len(event_claims)<=32
            or any(type(ref) is not DocumentClaimRef for ref in event_claims)
            or type(relations) not in (list,tuple) or len(relations)>100
            or any(type(row) is not RelationInput
                   or type(row.evidence) is not DocumentClaimRef for row in relations)):
        raise ValueError("invalid bounded document handoff")
    ids=[d.document.get("document_id") for d in documents]
    if (any(not isinstance(i,str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,256}",i)
            for i in ids) or len(set(ids))!=len(ids)):
        raise ValueError("unique document IDs required")
    if sum(len(d.claims) for d in documents)>10000:
        raise ValueError("combined claim limit exceeded")
    if (any(type(d.raw) is not bytes or type(d.text) is not str for d in documents)
            or sum(len(d.raw) for d in documents)>64*1024*1024
            or sum(len(d.text) for d in documents)>16*1024*1024):
        raise ValueError("combined source limit exceeded")
    with store.transaction():
        receipts=[]
        lookup={}
        for d in documents:
            receipt=import_claims(store,document=d.document,raw=d.raw,text=d.text,
                claims=d.claims,available_at=d.available_at,recorded_at=recorded_at)
            receipts.append(receipt)
            for claim_id,_ in receipt.mappings:
                lookup[DocumentClaimRef(d.document["document_id"],claim_id)]=ClaimRef(
                    receipt.source_version_id,claim_id)

        def resolve(ref):
            if ref not in lookup:
                raise ValueError("document claim not in handoff")
            return lookup[ref]

        linked=link_imported_event(store,receipts=tuple(receipts),category=category,
            event_claims=tuple(resolve(ref) for ref in event_claims),
            relations=tuple(replace(row,evidence=resolve(row.evidence)) for row in relations),
            recorded_at=recorded_at,occurred_at=occurred_at)
        return ImportedEvent(tuple(receipts),linked)
