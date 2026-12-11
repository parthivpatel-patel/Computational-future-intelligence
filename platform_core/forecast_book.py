"""Durable registration and evaluation of explicitly defined binary targets.

Recording times come from a trusted service clock. This is not a tamper-proof
timestamp service, independently adjudicated settlement, or a trained model.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from .contracts import _utc
from .forecast_evaluation import Target, Forecast, Resolution, evaluate_binary, _name
from .storage import StorageError, _time, _parse


@dataclass(frozen=True)
class RegisteredTarget:
    target: Target
    registered_at: datetime


class ForecastBook:
    def __init__(self, store, *, clock=lambda: datetime.now(timezone.utc)):
        self.store=store
        self.clock=clock

    @property
    def _db(self):
        return self.store._connection

    def _now(self):
        return _utc(self.clock())

    def target(self, target_id):
        _name(target_id)
        row=self._db.execute("SELECT * FROM forecast_targets WHERE target_id=?",
                             (target_id,)).fetchone()
        if row is None:
            return None
        result=RegisteredTarget(Target(row["target_id"],row["definition"],
            _parse(row["forecast_cutoff"]),_parse(row["resolution_not_before"])),
            _parse(row["registered_at"]))
        if result.registered_at>result.target.forecast_cutoff:
            raise StorageError("invalid target registration chronology")
        if any(_time(value)!=row[key] for key,value in (
                ("forecast_cutoff",result.target.forecast_cutoff),
                ("resolution_not_before",result.target.resolution_not_before),
                ("registered_at",result.registered_at))):
            raise StorageError("noncanonical target timestamps")
        return result

    def register(self,target):
        if type(target) is not Target:
            raise ValueError("expected Target")
        with self.store.transaction():
            existing=self.target(target.target_id)
            if existing is not None:
                if existing.target!=target:
                    raise ValueError("immutable target conflict")
                return existing
            now=self._now()
            if now>_utc(target.forecast_cutoff):
                raise ValueError("late target registration")
            self._db.execute("INSERT INTO forecast_targets VALUES (?,?,?,?,?)",
                (target.target_id,target.definition,_time(target.forecast_cutoff),
                 _time(target.resolution_not_before),_time(now)))
            return self.target(target.target_id)

    def _forecast(self,row,target):
        result=Forecast(row["target_id"],row["model_id"],Decimal(row["probability"]),
                        _parse(row["recorded_at"]))
        if (not target.registered_at<=result.recorded_at<=target.target.forecast_cutoff
                or _time(result.recorded_at)!=row["recorded_at"]
                or str(result.probability)!=row["probability"]):
            raise StorageError("invalid forecast record")
        return result

    def submit(self,target_id,model_id,probability):
        _name(target_id)
        _name(model_id)
        with self.store.transaction():
            target=self.target(target_id)
            if target is None:
                raise ValueError("unknown target")
            # Validate the supplied probability even for a repeat submission.
            forecast=Forecast(target_id,model_id,probability,self._now())
            row=self._db.execute("SELECT * FROM forecasts WHERE target_id=? AND model_id=?",
                                 (target_id,model_id)).fetchone()
            if row is not None:
                existing=self._forecast(row,target)
                if existing.probability!=probability:
                    raise ValueError("immutable forecast conflict")
                return existing
            if not target.registered_at<=forecast.recorded_at<=target.target.forecast_cutoff:
                raise ValueError("forecast outside registration window")
            self._db.execute("INSERT INTO forecasts VALUES (?,?,?,?)",
                (target_id,model_id,str(probability),_time(forecast.recorded_at)))
            return forecast

    def _resolution(self,row,target):
        result=Resolution(row["target_id"],row["outcome"],_parse(row["recorded_at"]),
                          row["evidence_id"])
        evidence=self.store.evidence_record(result.evidence_id)
        if (result.recorded_at<target.target.resolution_not_before
                or evidence is None or evidence.recorded_at>result.recorded_at
                or _time(result.recorded_at)!=row["recorded_at"]):
            raise StorageError("invalid resolution record")
        return result

    def resolve(self,target_id,outcome,evidence_id):
        _name(target_id)
        with self.store.transaction():
            target=self.target(target_id)
            if target is None:
                raise ValueError("unknown target")
            result=Resolution(target_id,outcome,self._now(),evidence_id)
            row=self._db.execute("SELECT * FROM forecast_resolutions WHERE target_id=?",
                                 (target_id,)).fetchone()
            if row is not None:
                existing=self._resolution(row,target)
                if (existing.outcome,existing.evidence_id)!=(outcome,evidence_id):
                    raise ValueError("immutable resolution conflict")
                return existing
            evidence=self.store.evidence_record(evidence_id)
            if (result.recorded_at<target.target.resolution_not_before
                    or evidence is None or evidence.recorded_at>result.recorded_at):
                raise ValueError("resolution unavailable or premature")
            self._db.execute("INSERT INTO forecast_resolutions VALUES (?,?,?,?)",
                (target_id,outcome,_time(result.recorded_at),evidence_id))
            return result

    def evaluate(self,target_ids,*,model_ids,cutoff,bins=10):
        cutoff=_utc(cutoff)
        if (not isinstance(target_ids,(tuple,list)) or not 1<=len(target_ids)<=10000
                or any(not isinstance(x,str) for x in target_ids)
                or len(set(target_ids))!=len(target_ids)
                or not isinstance(model_ids,(tuple,list)) or not 1<=len(model_ids)<=20):
            raise ValueError("invalid evaluation selection")
        for model in model_ids:
            _name(model)
        if len(set(model_ids))!=len(model_ids):
            raise ValueError("duplicate model")
        targets,forecasts,resolutions=[],[],[]
        with self.store.transaction():
            for target_id in target_ids:
                registered=self.target(target_id)
                if registered is None or registered.registered_at>cutoff:
                    raise ValueError("target unavailable at cutoff")
                targets.append(registered.target)
                for model in model_ids:
                    row=self._db.execute(
                        "SELECT * FROM forecasts WHERE target_id=? AND model_id=? AND recorded_at<=?",
                        (target_id,model,_time(cutoff))).fetchone()
                    if row is not None:
                        forecasts.append(self._forecast(row,registered))
                    if len(forecasts)>100000:
                        raise ValueError("forecast budget exceeded")
                row=self._db.execute(
                    "SELECT * FROM forecast_resolutions WHERE target_id=? AND recorded_at<=?",
                    (target_id,_time(cutoff))).fetchone()
                if row is not None:
                    resolutions.append(self._resolution(row,registered))
            return evaluate_binary(self.store,targets,forecasts,resolutions,
                model_ids=model_ids,cutoff=cutoff,bins=bins)

    def check_integrity(self):
        for row in self._db.execute("SELECT target_id FROM forecast_targets"):
            self.target(row[0])
        for row in self._db.execute("SELECT * FROM forecasts"):
            self._forecast(row,self.target(row["target_id"]))
        for row in self._db.execute("SELECT * FROM forecast_resolutions"):
            self._resolution(row,self.target(row["target_id"]))
