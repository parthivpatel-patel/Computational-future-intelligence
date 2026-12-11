"""Import candidate claims emitted by the independent extraction component.

The caller supplies original bytes and the exact extractor text layer.
No parsing, inference, entity resolution, event creation or network I/O.
"""
from dataclasses import dataclass
import hashlib
import re

from .contracts import _utc, _categories

MAX_CLAIMS = 10000
MAX_RAW = 64 * 1024 * 1024
MAX_TEXT = 16 * 1024 * 1024


@dataclass(frozen=True)
class ImportedClaims:
    source_version_id: str
    mappings: tuple[tuple[str,str], ...]
    batch_id: str | None = None


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _prepare_claims(*, document, raw, text, claims, available_at, recorded_at):
    """Validate the original extractor handoff without changing the ledger."""
    if type(document) is not dict:
        raise ValueError("document manifest entry required")
    available_at,recorded_at=_utc(available_at),_utc(recorded_at)
    if available_at>recorded_at:
        raise ValueError("invalid chronology")
    if type(raw) is not bytes or not 1<=len(raw)<=MAX_RAW:
        raise ValueError("invalid original bytes")
    if type(text) is not str or not 1<=len(text)<=MAX_TEXT:
        raise ValueError("invalid parser text")
    if type(claims) not in (list,tuple) or len(claims)>MAX_CLAIMS:
        raise ValueError("bounded claim batch required")
    if type(document.get("claims")) is not int or document["claims"]!=len(claims):
        raise ValueError("manifest claim count mismatch")
    doc_id=document.get("document_id")
    url=document.get("url")
    parser=document.get("parser_version")
    if (not isinstance(doc_id,str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,256}",doc_id)
            or not isinstance(url,str) or not url.strip() or len(url)>4096
            or not isinstance(parser,str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}",parser)):
        raise ValueError("invalid source identity")
    raw_hash,text_hash=_digest(raw),_digest(text.encode("utf-8"))
    if (document.get("source_sha256")!=raw_hash or document.get("text_sha256")!=text_hash):
        raise ValueError("source or parser text digest mismatch")
    scope=document.get("scope")
    if scope is None:
        scope=(0,len(text))
    if (type(scope) not in (list,tuple) or len(scope)!=2
            or any(type(i) is not int for i in scope)
            or not 0<=scope[0]<=scope[1]<=len(text)):
        raise ValueError("invalid document scope")
    prepared=[]
    seen=set()
    for row in claims:
        if (type(row) is not dict or row.get("document_id")!=doc_id
                or row.get("claim_type")!="document_assertion"
                or row.get("review_state")!="candidate"):
            raise ValueError("invalid candidate claim")
        source=row.get("source")
        if type(source) is not dict or any(source.get(k)!=document.get(k)
            for k in ("document_id","url","source_sha256","text_sha256","parser_version")):
            raise ValueError("claim provenance mismatch")
        loc=row.get("locator")
        if type(loc) is not dict:
            raise ValueError("locator required")
        start,end=loc.get("start"),loc.get("end")
        if type(start) is not int or type(end) is not int or not scope[0]<=start<end<=scope[1]:
            raise ValueError("claim outside source scope")
        quote=row.get("quote")
        if not isinstance(quote,str) or not quote.strip() or quote!=text[start:end]:
            raise ValueError("quote does not match source")
        expected=_digest(f"{raw_hash}:{text_hash}:{start}:{end}".encode("utf-8"))[:20]
        if row.get("claim_id")!=expected or expected in seen:
            raise ValueError("invalid or duplicate claim identifier")
        seen.add(expected)
        categories=row.get("categories")
        if type(categories) is not list or not 1<=len(categories)<=32:
            raise ValueError("invalid categories")
        tags=_categories(categories)
        prepared.append((expected,start,end,quote,tags))
    from .contracts import build_source
    candidate=build_source(source_id="extractor:"+doc_id,reference=url,raw=raw,text=text,
        parser_version=parser,available_at=available_at,recorded_at=recorded_at)
    return candidate,prepared


def import_claims(store, *, document, raw, text, claims, available_at, recorded_at):
    """Atomically import candidate spans and preserve their original metadata.

    The manifest and full candidate rows are archived as canonical JSON, not
    interpreted as verified facts. Identical batches retain their first
    recording time and conflicting span categories fail closed.
    """
    from .contracts import build_evidence
    from .extraction_archive import _record_batch
    candidate,prepared=_prepare_claims(document=document,raw=raw,text=text,
        claims=claims,available_at=available_at,recorded_at=recorded_at)
    available_at,recorded_at=candidate.available_at,candidate.recorded_at
    url,parser=candidate.reference,candidate.parser_version
    with store.transaction():
        source=store.source_version(candidate.version_id)
        if source is None:
            source=store.add_source(source_id=candidate.source_id,reference=url,raw=raw,text=text,
                parser_version=parser,available_at=available_at,recorded_at=recorded_at)
        elif (source.reference!=url or source.available_at!=available_at
                or source.recorded_at>recorded_at):
            raise ValueError("existing source metadata conflict")
        mappings=[]
        for claim_id,start,end,quote,tags in prepared:
            record=build_evidence(source,source_version_id=source.version_id,start=start,
                end=end,quote=quote,categories=tags,recorded_at=recorded_at)
            prior=store.evidence_record(record.evidence_id)
            if prior is None:
                prior=store.add_evidence(source_version_id=source.version_id,start=start,
                    end=end,quote=quote,categories=tags,recorded_at=recorded_at)
            elif prior.categories!=tags or prior.recorded_at>recorded_at:
                raise ValueError("existing evidence metadata conflict")
            mappings.append((claim_id,prior.evidence_id))
        batch_id=_record_batch(store,source_version_id=source.version_id,document=document,
            claims=claims,mappings=mappings,recorded_at=recorded_at)
        return ImportedClaims(source.version_id,tuple(mappings),batch_id)
