"""Single-tenant WSGI reporting boundary for trusted deployments.

No server is started here. A production host must enforce TLS, timeouts,
request limits, OS isolation and rate limits. Tokens are provisioned out of
band, and the application retains only SHA-256 digests. No tenant isolation.
"""
from dataclasses import dataclass, asdict
from datetime import datetime
import hashlib
import hmac
import json
import re
import sqlite3

from .contracts import _utc
from .exposure import Holding, candidate_exposures
from .screening import BaselinePair, screen_portfolio
from .storage import StorageError
from .research_book import ResearchBook, _id

MAX_BODY = 65536
MAX_RESPONSE = 2 * 1024 * 1024
_SCOPES = frozenset(("report:read","screen:read","research:read"))
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43,128}")


@dataclass(frozen=True)
class Credential:
    digest: bytes
    scopes: frozenset[str]

    def __post_init__(self):
        if type(self.digest) is not bytes or len(self.digest)!=32:
            raise ValueError("invalid credential digest")
        if type(self.scopes) is not frozenset or not self.scopes or not self.scopes <= _SCOPES:
            raise ValueError("invalid credential scopes")


def token_digest(token):
    """Accept a provisioned URL-safe token; use secrets.token_urlsafe(32+)."""
    if not isinstance(token,str) or not _TOKEN.fullmatch(token):
        raise ValueError("invalid token format")
    return hashlib.sha256(token.encode("ascii")).digest()


def _unique(pairs):
    result={}
    for k,v in pairs:
        if k in result:
            raise ValueError("duplicate key")
        result[k]=v
    return result


def _bad_constant(value):
    raise ValueError("invalid numeric constant")


def _time(value):
    if not isinstance(value,str) or len(value)>64:
        raise ValueError("invalid timestamp")
    return _utc(datetime.fromisoformat(value[:-1]+"+00:00" if value.endswith("Z") else value))


def _decode_query(obj, *, screening):
    common={"holdings","predicates","cutoff","effective_at"}
    required=common|({"event_ids"} if screening else {"event_id"})
    allowed=required|{"max_depth","max_edges","max_paths","max_evidence"}
    if screening:
        allowed.add("baseline")
    if not isinstance(obj,dict) or not required<=obj.keys() or obj.keys()-allowed:
        raise ValueError("invalid query fields")
    rows=obj["holdings"]
    if not isinstance(rows,list) or not 1<=len(rows)<=100:
        raise ValueError("invalid holdings")
    holdings=[]
    for row in rows:
        if not isinstance(row,dict) or set(row)!={"holding_id","entity"}:
            raise ValueError("invalid holding")
        holdings.append(Holding(**row))
    params=dict(holdings=holdings,predicates=obj["predicates"],
                cutoff=_time(obj["cutoff"]),effective_at=_time(obj["effective_at"]))
    for name,cap in (("max_depth",4),("max_edges",100),("max_paths",100),("max_evidence",100)):
        value=obj.get(name,cap)
        if type(value) is not int or not 1<=value<=cap:
            raise ValueError("invalid API budget")
        params[name]=value
    if screening:
        if not isinstance(obj["event_ids"],list) or not 1<=len(obj["event_ids"])<=20:
            raise ValueError("invalid event selection")
        params["event_ids"]=obj["event_ids"]
        baseline=obj.get("baseline")
        if baseline is not None:
            if not isinstance(baseline,list) or len(baseline)>2000:
                raise ValueError("invalid baseline")
            pairs=[]
            for pair in baseline:
                if not isinstance(pair,dict) or set(pair)!={"event_id","holding_id"}:
                    raise ValueError("invalid baseline pair")
                pairs.append(BaselinePair(**pair))
            params["baseline"]=pairs
    else:
        params["event_id"]=obj["event_id"]
    return params


def _encode(obj):
    encoder=json.JSONEncoder(ensure_ascii=True,sort_keys=True,allow_nan=False,
        default=lambda v:v.isoformat() if isinstance(v,datetime) else _unsupported(v))
    result=bytearray()
    for chunk in encoder.iterencode(obj):
        raw=chunk.encode("ascii")
        if len(result)+len(raw)>MAX_RESPONSE:
            raise OverflowError("response limit")
        result.extend(raw)
    return bytes(result)


def _unsupported(value):
    raise TypeError("unsupported response value")


class ReportApplication:
    """Trusted host provides a context-managed store factory per request."""
    def __init__(self, store_factory, credentials):
        self.store_factory=store_factory
        self.credentials=tuple(credentials)
        if (not 1<=len(self.credentials)<=100 or any(type(c) is not Credential for c in self.credentials)
                or len({c.digest for c in self.credentials})!=len(self.credentials)):
            raise ValueError("invalid credential configuration")

    def _authorize(self, header, scope):
        if not isinstance(header,str) or not header.startswith("Bearer ") or len(header)>135:
            return False
        try:
            digest=token_digest(header[7:])
        except ValueError:
            return False
        permitted=False
        # Compare every configured digest without early return.
        for credential in self.credentials:
            matched=hmac.compare_digest(digest,credential.digest)
            permitted |= matched and scope in credential.scopes
        return permitted

    def __call__(self,environ,start_response):
        def respond(status, body):
            headers=[("Content-Type","application/json"),("Content-Length",str(len(body))),
                     ("Cache-Control","no-store"),("X-Content-Type-Options","nosniff")]
            start_response(status,headers)
            return [body]

        routes={"/v1/report":("report:read",False),"/v1/screen":("screen:read",True),
                "/v1/research":("research:read",None)}
        route=routes.get(environ.get("PATH_INFO"))
        if route is None or environ.get("QUERY_STRING",""):
            return respond("404 Not Found",b'{"error":"not_found"}')
        if environ.get("REQUEST_METHOD")!="POST":
            return respond("405 Method Not Allowed",b'{"error":"method_not_allowed"}')
        scope,screening=route
        if not self._authorize(environ.get("HTTP_AUTHORIZATION"),scope):
            return respond("403 Forbidden",b'{"error":"forbidden"}')
        if environ.get("CONTENT_TYPE")!="application/json" or environ.get("HTTP_TRANSFER_ENCODING"):
            return respond("415 Unsupported Media Type",b'{"error":"unsupported_body"}')
        length=environ.get("CONTENT_LENGTH","")
        if not isinstance(length,str) or not re.fullmatch(r"[0-9]{1,7}",length):
            return respond("400 Bad Request",b'{"error":"invalid_length"}')
        size=int(length)
        if not 1<=size<=MAX_BODY:
            return respond("413 Payload Too Large",b'{"error":"body_limit"}')
        try:
            raw=environ["wsgi.input"].read(size)
            if len(raw)!=size:
                raise ValueError("incomplete body")
            obj=json.loads(raw.decode("utf-8"),object_pairs_hook=_unique,parse_constant=_bad_constant)
            if screening is None:
                if type(obj) is not dict or set(obj)!={"run_id"}:
                    raise ValueError("invalid research query")
                _id(obj["run_id"])
                params=obj
            else:
                params=_decode_query(obj,screening=screening)
        except (ValueError,TypeError,KeyError,OSError,RecursionError):
            return respond("400 Bad Request",b'{"error":"invalid_query"}')
        try:
            with self.store_factory() as store:
                if screening is None:
                    with store.transaction():
                        book=ResearchBook(store)
                        run=book.get(params["run_id"])
                        if run is None:
                            return respond("404 Not Found",b'{"error":"research_run_not_found"}')
                        payload={"schema_version":1,"kind":"recorded_research_run",
                            "scope_notice":"Recorded research only; no publication or live signal authority.",
                            "result":{"run_id":run.run_id,"manifest":json.loads(run.manifest.encode()),
                                "registered_at":run.registered_at,"completed_at":run.completed_at,
                                "status":"pending" if run.completed_at is None else "recorded",
                                "result":None if run.result_json is None else json.loads(run.result_json),
                                "result_sha256":run.result_sha256,
                                "review":book.review_record(run.run_id),
                                "publication_authorized":False}}
                else:
                    result=(screen_portfolio if screening else candidate_exposures)(store,**params)
                    payload={"schema_version":1,
                        "kind":"portfolio_candidate_screen" if screening else "candidate_relationship_report",
                        "scope_notice":"Candidate relationships only; not a verified exposure or risk estimate.",
                        "result":asdict(result)}
            output=_encode(payload)
        except OverflowError:
            return respond("422 Unprocessable Entity",b'{"error":"response_limit"}')
        except ValueError:
            return respond("422 Unprocessable Entity",b'{"error":"query_unavailable"}')
        except (StorageError,sqlite3.Error,OSError):
            return respond("503 Service Unavailable",b'{"error":"storage_unavailable"}')
        return respond("200 OK",output)
