"""Private immutable archive for the platform's extraction handoff.

Canonical JSON preserves the supplied manifest, all claim fields and their
ledger mappings. It is not an authenticated extractor attestation or review.
"""
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import re

from .contracts import _utc
from .storage import StorageError, _json, _parse, _time

MAX_ARCHIVE_BYTES = 32 * 1024 * 1024
_ID = re.compile(r"extraction:[0-9a-f]{64}")


@dataclass(frozen=True)
class ExtractionBatch:
    batch_id: str
    source_version_id: str
    recorded_at: datetime
    payload_json: str

    @property
    def document(self):
        return json.loads(self.payload_json)["document"]

    @property
    def claims(self):
        return tuple(json.loads(self.payload_json)["claims"])

    @property
    def mappings(self):
        return tuple(tuple(pair) for pair in json.loads(self.payload_json)["mappings"])


def _encode(source_version_id,document,claims,mappings):
    try:
        payload=_json(dict(source_version_id=source_version_id,document=document,
                           claims=claims,mappings=mappings))
        raw=payload.encode("utf-8")
    except (ValueError,TypeError,UnicodeError,RecursionError) as exc:
        raise ValueError("extraction metadata must be finite JSON") from exc
    if not 1<=len(raw)<=MAX_ARCHIVE_BYTES:
        raise ValueError("extraction archive size limit")
    return "extraction:"+hashlib.sha256(raw).hexdigest(),payload


def _decode(store,row):
    from .extraction_bridge import _prepare_claims
    try:
        recorded=_parse(row["recorded_at"])
        if _time(recorded)!=row["recorded_at"]:
            raise ValueError("noncanonical recording time")
        payload=row["payload"]
        if not 1<=len(payload.encode("utf-8"))<=MAX_ARCHIVE_BYTES:
            raise ValueError("extraction archive size limit")
        obj=json.loads(payload)
        if type(obj) is not dict or set(obj)!={"source_version_id","document","claims","mappings"}:
            raise ValueError("invalid extraction archive")
        sid=obj["source_version_id"]
        identifier,canonical=_encode(sid,obj["document"],obj["claims"],obj["mappings"])
        if (identifier!=row["id"] or canonical!=payload
                or sid!=row["source_version_id"]):
            raise ValueError("extraction archive digest mismatch")
        source=store.source_version(sid)
        if (source is None or not source.source_id.startswith("extractor:")
                or source.recorded_at>recorded):
            raise ValueError("archive source unavailable")
        candidate,prepared=_prepare_claims(document=obj["document"],raw=source.raw,
            text=source.text,claims=obj["claims"],available_at=source.available_at,
            recorded_at=recorded)
        if (candidate.version_id!=sid or candidate.reference!=source.reference
                or candidate.parser_version!=source.parser_version):
            raise ValueError("archive source mismatch")
        mappings=obj["mappings"]
        if type(mappings) is not list or len(mappings)!=len(prepared):
            raise ValueError("invalid archived mappings")
        for fields,pair in zip(prepared,mappings):
            claim_id,start,end,quote,tags=fields
            if type(pair) is not list or len(pair)!=2 or pair[0]!=claim_id:
                raise ValueError("archived claim mapping mismatch")
            evidence=store.evidence_record(pair[1])
            if (evidence is None or evidence.source_version_id!=sid
                    or evidence.recorded_at>recorded or evidence.start!=start
                    or evidence.end!=end or evidence.quote!=quote or evidence.categories!=tags):
                raise ValueError("archived evidence mismatch")
        return ExtractionBatch(identifier,sid,recorded,payload)
    except (ValueError,TypeError,KeyError,UnicodeError,RecursionError,OverflowError) as exc:
        raise StorageError("invalid persisted extraction batch") from exc


def _record_batch(store,*,source_version_id,document,claims,mappings,recorded_at):
    """Internal writer; caller has validated and stored every candidate span."""
    identifier,payload=_encode(source_version_id,document,claims,mappings)
    recorded_at=_utc(recorded_at)
    with store.transaction():
        db=store._connection
        prior=db.execute("SELECT * FROM extraction_batches WHERE id=?",(identifier,)).fetchone()
        if prior is not None:
            saved=_decode(store,prior)
            if saved.payload_json!=payload or saved.recorded_at>recorded_at:
                raise ValueError("immutable extraction batch conflict")
            return saved.batch_id
        db.execute("INSERT INTO extraction_batches VALUES (?,?,?,?)",
                   (identifier,source_version_id,_time(recorded_at),payload))
        return identifier


def get_extraction_batch(store,batch_id,*,cutoff):
    """Read one exact archived batch if recorded by the explicit cutoff."""
    if not isinstance(batch_id,str) or not _ID.fullmatch(batch_id):
        raise ValueError("invalid extraction batch identifier")
    cutoff=_utc(cutoff)
    with store.transaction():
        row=store._connection.execute(
            "SELECT * FROM extraction_batches WHERE id=? AND recorded_at<=?",
            (batch_id,_time(cutoff))).fetchone()
        return None if row is None else _decode(store,row)


def _check_integrity(store):
    for row in store._connection.execute("SELECT * FROM extraction_batches"):
        _decode(store,row)
