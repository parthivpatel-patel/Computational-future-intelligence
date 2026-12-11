"""Durable local event research manifests, results and review dispositions.

Registered runs are explicit retrospective analyses, not prospective
preregistration of experiments before the market outcome. No review grants
publication, deployment, or live signal authority.
"""
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
import re

from .contracts import _utc
from .event_study import EventStudyPlan
from .event_research import run_event_research
from .model_gateway import ResearchGrant, ModelSpec
from .hypothesis_screen import BASELINE, graph_baseline, run_hypothesis_research
from .research_workflow import _canonical, MAX_OUTPUT
from .storage import StorageError, _time, _parse

METHOD = "event_sensitivity_v1"
HYPOTHESIS_METHOD = "local_hypothesis_research_v1"
MAX_RESULT = 512 * 1024


def _encode(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True,
                      separators=(",",":"), allow_nan=False)


def _hash(value):
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def _id(value):
    if not isinstance(value,str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}",value):
        raise ValueError("invalid run identifier")


@dataclass(frozen=True)
class Manifest:
    plan: EventStudyPlan
    asset_sources: tuple[str,...]
    benchmark_sources: tuple[str,...]
    alternative_minutes: tuple[int,...]
    cutoff: datetime

    def __post_init__(self):
        if type(self.plan) is not EventStudyPlan:
            raise ValueError("invalid plan")
        for ids in (self.asset_sources,self.benchmark_sources):
            if (type(ids) is not tuple or not 1<=len(ids)<=32
                    or any(not isinstance(s,str) or not re.fullmatch(r"source:[0-9a-f]{64}",s) for s in ids)
                    or len(set(ids))!=len(ids)):
                raise ValueError("invalid source selection")
        a=self.alternative_minutes
        if (type(a) is not tuple or not 1<=len(a)<=5
                or any(type(n) is not int or not 20<=n<=390 or n==self.plan.estimation_minutes for n in a)
                or len(set(a))!=len(a)):
            raise ValueError("invalid alternative windows")
        _utc(self.cutoff)

    def encode(self):
        return _encode(dict(method=METHOD,plan=asdict(self.plan),
            asset_sources=self.asset_sources,benchmark_sources=self.benchmark_sources,
            alternative_minutes=self.alternative_minutes,cutoff=_time(self.cutoff)))

    @classmethod
    def decode(cls,raw):
        obj=json.loads(raw)
        if obj.pop("method")!=METHOD:
            raise ValueError("unsupported method")
        m=cls(EventStudyPlan(**obj["plan"]),tuple(obj["asset_sources"]),
              tuple(obj["benchmark_sources"]),tuple(obj["alternative_minutes"]),_parse(obj["cutoff"]))
        if m.encode()!=raw:
            raise ValueError("noncanonical manifest")
        return m


@dataclass(frozen=True)
class HypothesisManifest:
    grant: ResearchGrant
    predicates: tuple[str,...]
    cutoff: datetime
    effective_at: datetime

    def __post_init__(self):
        if type(self.grant) is not ResearchGrant or self.grant.model.locality!="local":
            raise ValueError("local research grant required")
        p=self.predicates
        if (type(p) is not tuple or not 1<=len(p)<=32
                or any(not isinstance(v,str) or not re.fullmatch(r"[a-z][a-z0-9_.]{0,127}",v) for v in p)
                or len(set(p))!=len(p)):
            raise ValueError("invalid predicate scope")
        _utc(self.cutoff)
        _utc(self.effective_at)

    def encode(self):
        return _encode(dict(method=HYPOTHESIS_METHOD,grant=asdict(self.grant),
            predicates=self.predicates,cutoff=_time(self.cutoff),effective_at=_time(self.effective_at)))

    @classmethod
    def decode(cls,raw):
        obj=json.loads(raw)
        if obj["method"]!=HYPOTHESIS_METHOD:
            raise ValueError("unsupported method")
        g=obj["grant"]
        grant=ResearchGrant(ModelSpec(**g["model"]),g["event_id"],
            tuple(g["evidence_ids"]),tuple(g["target_nodes"]),g["approval_reference"])
        m=cls(grant,tuple(obj["predicates"]),_parse(obj["cutoff"]),_parse(obj["effective_at"]))
        if m.encode()!=raw:
            raise ValueError("noncanonical manifest")
        return m


def _decode_manifest(raw):
    method=json.loads(raw)["method"]
    if method==METHOD:
        return Manifest.decode(raw)
    if method==HYPOTHESIS_METHOD:
        return HypothesisManifest.decode(raw)
    raise ValueError("unsupported method")


@dataclass(frozen=True)
class Run:
    run_id: str
    manifest: Manifest | HypothesisManifest
    registered_at: datetime
    result_json: str | None
    result_sha256: str | None
    completed_at: datetime | None


def _result(value):
    return _encode(dict(cutoff=_time(value.cutoff),steps=[asdict(s) for s in value.steps],
                        complete=value.complete,publication_authorized=False))


def _validate_result(raw,manifest):
    if not isinstance(raw,str) or len(raw)>MAX_RESULT:
        raise ValueError("invalid result size")
    obj=json.loads(raw)
    if (_encode(obj)!=raw or set(obj)!={"cutoff","steps","complete","publication_authorized"}
            or obj["cutoff"]!=_time(manifest.cutoff) or obj["publication_authorized"] is not False
            or type(obj["complete"]) is not bool):
        raise ValueError("invalid result metadata")
    roles=(("observe","observe"),("hypothesis","hypothesize"),("test","test"),
           ("challenge","challenge"),("validate","validate"))
    if type(manifest) is HypothesisManifest:
        roles=(("observe","observe"),("hypothesize","hypothesize"),
               ("challenge","challenge"),("validate","validate"))
    steps=obj["steps"]
    if not isinstance(steps,list) or len(steps)!=len(roles):
        raise ValueError("invalid step list")
    prior=True
    for step,(name,role) in zip(steps,roles):
        if (set(step)!={"step_id","role","status","output_json","sha256","reason"}
                or (step["step_id"],step["role"])!=(name,role)):
            raise ValueError("invalid step")
        status=step["status"]
        output=step["output_json"]
        if not prior and status!="blocked":
            raise ValueError("invalid blocked dependency")
        if status=="completed":
            if (not isinstance(output,str) or len(output)>MAX_OUTPUT
                    or _canonical(json.loads(output))!=output
                    or _hash(output)!=step["sha256"] or step["reason"] is not None):
                raise ValueError("invalid completed step")
        elif (status not in ("blocked","abstained","failed")
                or output is not None or step["sha256"] is not None
                or step["reason"] not in ("dependency_unavailable","step_budget","handler_abstained","invalid_output")):
            raise ValueError("invalid unavailable step")
        prior=prior and status=="completed"
    if obj["complete"]!=prior:
        raise ValueError("inconsistent completion")


class ResearchBook:
    def __init__(self,store,*,clock=lambda:datetime.now(timezone.utc)):
        self.store=store
        self.clock=clock

    @property
    def _db(self):
        return self.store._connection

    def _inputs(self,m):
        if type(m) is HypothesisManifest:
            event=self.store.event_proposal(m.grant.event_id)
            if event is None or event.recorded_at>m.cutoff:
                raise ValueError("event unavailable")
            if not set(event.evidence_ids)<=set(m.grant.evidence_ids):
                raise ValueError("event evidence scope incomplete")
            for eid in m.grant.evidence_ids:
                record=self.store.evidence_record(eid)
                if record is None or record.recorded_at>m.cutoff:
                    raise ValueError("evidence unavailable")
                source=self.store.source_version(record.source_version_id)
                if source is None or source.recorded_at>m.cutoff:
                    raise ValueError("source unavailable")
            return
        event=self.store.event_proposal(m.plan.event_id)
        if event is None or event.recorded_at>m.cutoff:
            raise ValueError("event unavailable")
        for sid in (*m.asset_sources,*m.benchmark_sources):
            source=self.store.source_version(sid)
            if source is None or source.recorded_at>m.cutoff:
                raise ValueError("source unavailable")

    def get(self,run_id):
        _id(run_id)
        row=self._db.execute("SELECT * FROM research_runs WHERE id=?",(run_id,)).fetchone()
        if row is None:
            return None
        try:
            m=_decode_manifest(row["manifest"])
            registered=_parse(row["registered_at"])
            completed=None if row["completed_at"] is None else _parse(row["completed_at"])
            if (_hash(row["manifest"])!=row["manifest_sha256"] or registered<m.cutoff
                    or _time(registered)!=row["registered_at"]):
                raise ValueError("invalid manifest record")
            self._inputs(m)
            if completed is not None:
                if (completed<registered or _time(completed)!=row["completed_at"]
                        or _hash(row["result"])!=row["result_sha256"]):
                    raise ValueError("invalid result record")
                _validate_result(row["result"],m)
            return Run(run_id,m,registered,row["result"],row["result_sha256"],completed)
        except (ValueError,KeyError,TypeError,RecursionError) as exc:
            raise StorageError("invalid research run") from exc

    def register(self,run_id,manifest):
        _id(run_id)
        if type(manifest) not in (Manifest,HypothesisManifest):
            raise ValueError("expected supported manifest")
        if self.store._depth:
            raise StorageError("registration requires independent commit")
        with self.store.transaction():
            existing=self.get(run_id)
            if existing is not None:
                if existing.manifest.encode()!=manifest.encode():
                    raise ValueError("immutable manifest conflict")
                return existing
            now=_utc(self.clock())
            if manifest.cutoff>now:
                raise ValueError("future analysis cutoff")
            self._inputs(manifest)
            raw=manifest.encode()
            self._db.execute("INSERT INTO research_runs VALUES (?,?,?,?,NULL,NULL,NULL)",
                             (run_id,raw,_hash(raw),_time(now)))
            return self.get(run_id)

    def _compute(self,manifest,*,gateway=None):
        if type(manifest) is HypothesisManifest:
            if gateway is None:
                if manifest.grant.model!=BASELINE:
                    raise ValueError("explicit local model gateway required")
                gateway=graph_baseline(self.store,manifest.grant,
                    predicates=manifest.predicates,cutoff=manifest.cutoff,
                    effective_at=manifest.effective_at)
            return _result(run_hypothesis_research(self.store,gateway,manifest.grant,
                predicates=manifest.predicates,cutoff=manifest.cutoff,
                effective_at=manifest.effective_at))
        if gateway is not None:
            raise ValueError("gateway not applicable to event sensitivity")
        return _result(run_event_research(self.store,manifest.plan,
            asset_sources=manifest.asset_sources,benchmark_sources=manifest.benchmark_sources,
            alternative_minutes=manifest.alternative_minutes,cutoff=manifest.cutoff))

    def execute(self,run_id,*,gateway=None):
        if self.store._depth:
            raise StorageError("execution requires independent commit")
        with self.store.transaction():
            run=self.get(run_id)
            if run is None:
                raise ValueError("unknown run")
            if run.completed_at is not None:
                return run
            if _utc(self.clock())<run.registered_at:
                raise ValueError("clock regression")
            raw=self._compute(run.manifest,gateway=gateway)
            _validate_result(raw,run.manifest)
            now=_utc(self.clock())
            if now<run.registered_at:
                raise ValueError("clock regression")
            self._db.execute("UPDATE research_runs SET result=?,result_sha256=?,completed_at=? WHERE id=?",
                             (raw,_hash(raw),_time(now),run_id))
            return self.get(run_id)

    def reproduce(self,run_id,*,gateway=None):
        with self.store.transaction():
            run=self.get(run_id)
            if run is None or run.result_json is None:
                raise ValueError("completed run required")
            return self._compute(run.manifest,gateway=gateway)==run.result_json

    def review(self,run_id,*,disposition,reviewer_reference):
        if disposition not in ("reviewed","needs_revision","rejected"):
            raise ValueError("invalid disposition")
        if (not isinstance(reviewer_reference,str) or not reviewer_reference.strip()
                or len(reviewer_reference)>256):
            raise ValueError("review reference required")
        with self.store.transaction():
            run=self.get(run_id)
            if run is None or run.completed_at is None:
                raise ValueError("completed run required")
            prior=self.review_record(run_id)
            if prior is not None:
                if (prior["disposition"],prior["reviewer_reference"])!=(disposition,reviewer_reference):
                    raise ValueError("immutable review conflict")
                return prior
            now=_utc(self.clock())
            if now<run.completed_at:
                raise ValueError("review predates completion")
            self._db.execute("INSERT INTO research_reviews VALUES (?,?,?,?,?)",
                             (run_id,run.result_sha256,disposition,reviewer_reference,_time(now)))
            return self.review_record(run_id)

    def review_record(self,run_id):
        _id(run_id)
        row=self._db.execute("SELECT * FROM research_reviews WHERE run_id=?",(run_id,)).fetchone()
        if row is None:
            return None
        run=self.get(run_id)
        if (run is None or run.completed_at is None or row["result_sha256"]!=run.result_sha256
                or _parse(row["recorded_at"])<run.completed_at
                or _time(_parse(row["recorded_at"]))!=row["recorded_at"]
                or not row["reviewer_reference"].strip() or len(row["reviewer_reference"])>256):
            raise StorageError("invalid research review")
        return dict(row)

    def check_integrity(self):
        for row in self._db.execute("SELECT id FROM research_runs"):
            self.get(row[0])
        for row in self._db.execute("SELECT run_id FROM research_reviews"):
            self.review_record(row[0])
