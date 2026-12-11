"""Durable, local SQLite adapter for evidence, events and capabilities.

Standard library only. One connection per thread; separate connections can
coordinate writers via SQLite. The database is trusted local infrastructure,
not an authentication boundary. Record timestamps are supplied by callers.
"""
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime
import json
import os
import sqlite3
from typing import Protocol

from .contracts import (
    SourceVersion, Evidence, EventProposal, build_source, build_evidence,
    build_event, _utc,
)
from .capabilities import Capability, Dependency, Registry, Snapshot

DATABASE_VERSION = 8
APPLICATION_ID = 0x43464931


class StorageError(RuntimeError):
    """Invalid database identity, schema or persisted record."""


class LedgerPort(Protocol):
    def add_source(self, *, source_id, reference, raw, text, parser_version,
                   available_at, recorded_at) -> SourceVersion: ...
    def add_evidence(self, *, source_version_id, start, end, quote, categories,
                     recorded_at) -> Evidence: ...
    def propose_event(self, *, category, evidence_ids, recorded_at,
                      occurred_at=None) -> EventProposal: ...
    def sources_as_of(self, cutoff) -> tuple[SourceVersion, ...]: ...
    def evidence_as_of(self, cutoff) -> tuple[Evidence, ...]: ...
    def events_as_of(self, cutoff) -> tuple[EventProposal, ...]: ...


def _time(value):
    return _utc(value).isoformat(timespec="microseconds")


def _parse(value):
    return _utc(datetime.fromisoformat(value))


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


_SCHEMA = (
    """CREATE TABLE sources (
        id TEXT PRIMARY KEY NOT NULL, source_id TEXT NOT NULL,
        reference TEXT NOT NULL, raw BLOB NOT NULL, text TEXT NOT NULL,
        raw_sha256 TEXT NOT NULL, text_sha256 TEXT NOT NULL,
        parser_version TEXT NOT NULL, available_at TEXT NOT NULL,
        recorded_at TEXT NOT NULL CHECK(recorded_at >= available_at)
    )""",
    """CREATE TABLE evidence (
        id TEXT PRIMARY KEY NOT NULL, source_version_id TEXT NOT NULL
            REFERENCES sources(id),
        start_offset INTEGER NOT NULL CHECK(start_offset >= 0),
        end_offset INTEGER NOT NULL CHECK(end_offset > start_offset),
        quote TEXT NOT NULL, categories TEXT NOT NULL,
        recorded_at TEXT NOT NULL
    )""",
    """CREATE TABLE events (
        id TEXT PRIMARY KEY NOT NULL, category TEXT NOT NULL,
        recorded_at TEXT NOT NULL, occurred_at TEXT
    )""",
    """CREATE TABLE event_evidence (
        event_id TEXT NOT NULL REFERENCES events(id),
        evidence_id TEXT NOT NULL REFERENCES evidence(id),
        PRIMARY KEY(event_id, evidence_id)
    )""",
    """CREATE TABLE registry_history (
        generation INTEGER PRIMARY KEY CHECK(generation >= 0),
        payload TEXT NOT NULL
    )""",
    "CREATE INDEX sources_recorded_idx ON sources(recorded_at)",
    "CREATE INDEX evidence_recorded_idx ON evidence(recorded_at)",
    "CREATE INDEX evidence_source_idx ON evidence(source_version_id)",
    "CREATE INDEX events_recorded_idx ON events(recorded_at)",
    "CREATE INDEX event_evidence_reverse_idx ON event_evidence(evidence_id)",
)


# Additive migration: the original v1 tables and IDs remain unchanged.
_JOURNAL_SCHEMA = (
    """CREATE TABLE acquisition_journal (
        id INTEGER PRIMARY KEY,
        provider TEXT NOT NULL, source_key TEXT NOT NULL,
        reference TEXT NOT NULL, expected_sha256 TEXT,
        approval_ref TEXT, started_at TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN
            ('pending','stored','duplicate','failed','rejected','interrupted')),
        attempts INTEGER, reason TEXT, version_id TEXT REFERENCES sources(id),
        observed_at TEXT, finished_at TEXT,
        CHECK((status = 'pending') = (finished_at IS NULL)),
        CHECK(finished_at IS NULL OR finished_at >= started_at)
    )""",
    "CREATE INDEX acquisition_status_idx ON acquisition_journal(status,id)",
)


_PROVIDER_SCHEMA = (
    """CREATE TABLE provider_control (
        scope TEXT PRIMARY KEY NOT NULL,
        generation INTEGER NOT NULL CHECK(generation >= 1),
        state TEXT NOT NULL CHECK(state IN ('ready','active','suspended')),
        changed_at TEXT NOT NULL, token TEXT, next_at TEXT NOT NULL,
        reason TEXT,
        CHECK((state = 'active') = (token IS NOT NULL)),
        CHECK((state = 'suspended') = (reason IS NOT NULL))
    )""",
)


_CONTROL_HISTORY_SCHEMA = (
    """CREATE TABLE provider_history (
        scope TEXT NOT NULL, generation INTEGER NOT NULL,
        state TEXT NOT NULL, changed_at TEXT NOT NULL,
        next_at TEXT NOT NULL, reason TEXT, operator_reference TEXT,
        PRIMARY KEY(scope,generation)
    )""",
    """INSERT INTO provider_history(scope,generation,state,changed_at,next_at,reason)
       SELECT scope,generation,state,changed_at,next_at,reason FROM provider_control""",
)


_GRAPH_SCHEMA = (
    """CREATE TABLE relation_claims (
        id TEXT PRIMARY KEY NOT NULL, subject TEXT NOT NULL,
        predicate TEXT NOT NULL, object TEXT NOT NULL,
        polarity TEXT NOT NULL CHECK(polarity IN ('supports','disputes')),
        evidence_id TEXT NOT NULL REFERENCES evidence(id),
        recorded_at TEXT NOT NULL, valid_from TEXT, valid_until TEXT,
        CHECK(valid_from IS NULL OR valid_until IS NULL OR valid_from < valid_until)
    )""",
    "CREATE INDEX relation_subject_idx ON relation_claims(subject,recorded_at,id)",
    "CREATE INDEX relation_evidence_idx ON relation_claims(evidence_id)",
)


_FORECAST_SCHEMA = (
    """CREATE TABLE forecast_targets (
        target_id TEXT PRIMARY KEY NOT NULL, definition TEXT NOT NULL,
        forecast_cutoff TEXT NOT NULL, resolution_not_before TEXT NOT NULL,
        registered_at TEXT NOT NULL,
        CHECK(registered_at <= forecast_cutoff),
        CHECK(forecast_cutoff < resolution_not_before)
    )""",
    """CREATE TABLE forecasts (
        target_id TEXT NOT NULL REFERENCES forecast_targets(target_id),
        model_id TEXT NOT NULL, probability TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        PRIMARY KEY(target_id, model_id)
    )""",
    """CREATE TABLE forecast_resolutions (
        target_id TEXT PRIMARY KEY NOT NULL REFERENCES forecast_targets(target_id),
        outcome INTEGER NOT NULL CHECK(outcome IN (0,1)),
        recorded_at TEXT NOT NULL,
        evidence_id TEXT NOT NULL REFERENCES evidence(id)
    )""",
)


_RESEARCH_SCHEMA = (
    """CREATE TABLE research_runs (
        id TEXT PRIMARY KEY NOT NULL, manifest TEXT NOT NULL,
        manifest_sha256 TEXT NOT NULL, registered_at TEXT NOT NULL,
        result TEXT, result_sha256 TEXT, completed_at TEXT,
        CHECK((result IS NULL) = (result_sha256 IS NULL)),
        CHECK((result IS NULL) = (completed_at IS NULL)),
        CHECK(completed_at IS NULL OR completed_at >= registered_at)
    )""",
    """CREATE TABLE research_reviews (
        run_id TEXT PRIMARY KEY NOT NULL REFERENCES research_runs(id),
        result_sha256 TEXT NOT NULL, disposition TEXT NOT NULL
            CHECK(disposition IN ('reviewed','needs_revision','rejected')),
        reviewer_reference TEXT NOT NULL, recorded_at TEXT NOT NULL
    )""",
)


_EXTRACTION_SCHEMA = (
    """CREATE TABLE extraction_batches (
        id TEXT PRIMARY KEY NOT NULL,
        source_version_id TEXT NOT NULL REFERENCES sources(id),
        recorded_at TEXT NOT NULL,
        payload TEXT NOT NULL
    )""",
    "CREATE INDEX extraction_source_idx ON extraction_batches(source_version_id,recorded_at,id)",
)


def _encode_snapshot(snapshot):
    return _json(asdict(snapshot))


def _decode_snapshot(payload):
    obj = json.loads(payload)
    capabilities = []
    for c in obj["capabilities"]:
        dependencies = tuple(Dependency(d["capability"], tuple(d["minimum"]),
                                        tuple(d["maximum_exclusive"]))
                             for d in c["dependencies"])
        capabilities.append(Capability(c["name"], c["implementation"],
                                       tuple(c["api_version"]),
                                       tuple(c["implementation_version"]),
                                       dependencies, c["enabled"]))
    snapshot = Snapshot(obj["generation"], tuple(capabilities),
                        tuple(obj["activation_order"]))
    Registry(snapshot)  # reuse graph and canonical-order validation
    if _encode_snapshot(snapshot) != payload:
        raise StorageError("noncanonical registry record")
    return snapshot


class SQLiteStore:
    """Context-managed adapter with atomic batches and durable registry history.

    Public writes commit individually unless enclosed in transaction().
    Nested operations use savepoints so a caught failed operation never
    leaks partial writes. No external code should access _connection.
    """
    def __init__(self, path, *, timeout=5.0):
        self._connection = sqlite3.connect(path, timeout=timeout,
                                           isolation_level=None)
        self._connection.row_factory = sqlite3.Row
        self._depth = 0
        self._savepoint = 0
        try:
            self._connection.execute("PRAGMA foreign_keys = ON")
            self._connection.execute("PRAGMA synchronous = FULL")
            self._initialize()
        except BaseException:
            self._connection.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        if self._depth:
            raise StorageError("cannot close during transaction")
        self._connection.close()

    @contextmanager
    def transaction(self):
        """Start a write transaction or nested savepoint; rollback on errors."""
        db = self._connection
        outer = self._depth == 0
        self._savepoint += 1
        name = f"cfi_sp_{self._savepoint}"
        db.execute("BEGIN IMMEDIATE" if outer else f"SAVEPOINT {name}")
        self._depth += 1
        try:
            yield self
            db.execute("COMMIT" if outer else f"RELEASE SAVEPOINT {name}")
        except BaseException:
            if outer:
                if db.in_transaction:
                    db.execute("ROLLBACK")
            else:
                db.execute(f"ROLLBACK TO SAVEPOINT {name}")
                db.execute(f"RELEASE SAVEPOINT {name}")
            raise
        finally:
            self._depth -= 1

    def _initialize(self):
        with self.transaction():
            db = self._connection
            version = db.execute("PRAGMA user_version").fetchone()[0]
            app = db.execute("PRAGMA application_id").fetchone()[0]
            if version == 0 and app == 0:
                if db.execute("SELECT 1 FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchone():
                    raise StorageError("refusing to initialize a foreign database")
                for statement in _SCHEMA:
                    db.execute(statement)
                db.execute("INSERT INTO registry_history VALUES (?, ?)",
                           (0, _encode_snapshot(Registry().snapshot())))
                db.execute(f"PRAGMA application_id = {APPLICATION_ID}")
                version = 1
                app = APPLICATION_ID
            if app != APPLICATION_ID or version not in (1, 2, 3, 4, 5, 6, 7, DATABASE_VERSION):
                raise StorageError(f"unsupported database identity/version: {app}/{version}")
            if version == 1:
                for statement in _JOURNAL_SCHEMA:
                    db.execute(statement)
                version = 2
            if version == 2:
                for statement in _PROVIDER_SCHEMA:
                    db.execute(statement)
                version = 3
            if version == 3:
                for statement in _CONTROL_HISTORY_SCHEMA:
                    db.execute(statement)
                version = 4
            if version == 4:
                for statement in _GRAPH_SCHEMA:
                    db.execute(statement)
                version = 5
            if version == 5:
                for statement in _FORECAST_SCHEMA:
                    db.execute(statement)
                version = 6
            if version == 6:
                for statement in _RESEARCH_SCHEMA:
                    db.execute(statement)
                version = 7
            if version == 7:
                for statement in _EXTRACTION_SCHEMA:
                    db.execute(statement)
                db.execute(f"PRAGMA user_version = {DATABASE_VERSION}")
            self.registry_snapshot()

    def _source(self, row):
        if row is None:
            return None
        try:
            source = build_source(source_id=row["source_id"], reference=row["reference"],
                                  raw=row["raw"], text=row["text"],
                                  parser_version=row["parser_version"],
                                  available_at=_parse(row["available_at"]),
                                  recorded_at=_parse(row["recorded_at"]))
            if (source.version_id != row["id"] or source.raw_sha256 != row["raw_sha256"]
                    or source.text_sha256 != row["text_sha256"]
                    or _time(source.available_at) != row["available_at"]
                    or _time(source.recorded_at) != row["recorded_at"]):
                raise StorageError("source integrity mismatch")
            return source
        except (ValueError, TypeError, KeyError) as exc:
            raise StorageError("invalid persisted source") from exc

    def _get_source(self, id):
        row = self._connection.execute("SELECT * FROM sources WHERE id = ?", (id,)).fetchone()
        return self._source(row)

    def _evidence(self, row):
        if row is None:
            return None
        try:
            source = self._get_source(row["source_version_id"])
            evidence = build_evidence(source, source_version_id=row["source_version_id"],
                                      start=row["start_offset"], end=row["end_offset"],
                                      quote=row["quote"], categories=json.loads(row["categories"]),
                                      recorded_at=_parse(row["recorded_at"]))
            if (evidence.evidence_id != row["id"] or _json(evidence.categories) != row["categories"]
                    or _time(evidence.recorded_at) != row["recorded_at"]):
                raise StorageError("evidence integrity mismatch")
            return evidence
        except (ValueError, TypeError, KeyError) as exc:
            raise StorageError("invalid persisted evidence") from exc

    def _get_evidence(self, id):
        row = self._connection.execute("SELECT * FROM evidence WHERE id = ?", (id,)).fetchone()
        return self._evidence(row)

    def _event(self, row):
        if row is None:
            return None
        try:
            ids = tuple(r[0] for r in self._connection.execute(
                "SELECT evidence_id FROM event_evidence WHERE event_id = ? ORDER BY evidence_id",
                (row["id"],)))
            occurred = None if row["occurred_at"] is None else _parse(row["occurred_at"])
            event = build_event(self._get_evidence, category=row["category"],
                                evidence_ids=ids, recorded_at=_parse(row["recorded_at"]),
                                occurred_at=occurred)
            if (event.event_id != row["id"] or _time(event.recorded_at) != row["recorded_at"]
                    or (None if occurred is None else _time(occurred)) != row["occurred_at"]):
                raise StorageError("event integrity mismatch")
            return event
        except (ValueError, TypeError, KeyError) as exc:
            raise StorageError("invalid persisted event") from exc

    def source_version(self, version_id):
        """Return an exact immutable source version, or None if absent."""
        return self._get_source(version_id)

    def add_source(self, *, source_id, reference, raw, text, parser_version,
                   available_at, recorded_at):
        record = build_source(source_id=source_id, reference=reference, raw=raw,
                              text=text, parser_version=parser_version,
                              available_at=available_at, recorded_at=recorded_at)
        with self.transaction():
            existing = self._get_source(record.version_id)
            if existing is not None:
                if existing != record:
                    raise ValueError("immutable record conflict")
                return existing
            self._connection.execute("INSERT INTO sources VALUES (?,?,?,?,?,?,?,?,?,?)",
                (record.version_id, record.source_id, record.reference, record.raw,
                 record.text, record.raw_sha256, record.text_sha256, record.parser_version,
                 _time(record.available_at), _time(record.recorded_at)))
        return record

    def add_evidence(self, *, source_version_id, start, end, quote, categories,
                     recorded_at):
        with self.transaction():
            record = build_evidence(self._get_source(source_version_id),
                                    source_version_id=source_version_id, start=start,
                                    end=end, quote=quote, categories=categories,
                                    recorded_at=recorded_at)
            existing = self._get_evidence(record.evidence_id)
            if existing is not None:
                if existing != record:
                    raise ValueError("immutable record conflict")
                return existing
            self._connection.execute("INSERT INTO evidence VALUES (?,?,?,?,?,?,?)",
                (record.evidence_id, record.source_version_id, record.start, record.end,
                 record.quote, _json(record.categories), _time(record.recorded_at)))
        return record

    def propose_event(self, *, category, evidence_ids, recorded_at, occurred_at=None):
        with self.transaction():
            record = build_event(self._get_evidence, category=category,
                                 evidence_ids=evidence_ids, recorded_at=recorded_at,
                                 occurred_at=occurred_at)
            existing = self._event(self._connection.execute(
                "SELECT * FROM events WHERE id = ?", (record.event_id,)).fetchone())
            if existing is not None:
                if existing != record:
                    raise ValueError("immutable record conflict")
                return existing
            self._connection.execute("INSERT INTO events VALUES (?,?,?,?)",
                (record.event_id, record.category, _time(record.recorded_at),
                 None if record.occurred_at is None else _time(record.occurred_at)))
            self._connection.executemany("INSERT INTO event_evidence VALUES (?,?)",
                ((record.event_id, eid) for eid in record.evidence_ids))
        return record

    def sources_as_of(self, cutoff):
        t = _time(cutoff)
        return tuple(self._source(row) for row in self._connection.execute(
            "SELECT * FROM sources WHERE recorded_at <= ? AND available_at <= ? ORDER BY id", (t,t)))

    def evidence_as_of(self, cutoff):
        return tuple(self._evidence(row) for row in self._connection.execute(
            "SELECT * FROM evidence WHERE recorded_at <= ? ORDER BY id", (_time(cutoff),)))

    def events_as_of(self, cutoff):
        return tuple(self._event(row) for row in self._connection.execute(
            "SELECT * FROM events WHERE recorded_at <= ? ORDER BY id", (_time(cutoff),)))

    def registry_snapshot(self, generation=None):
        if generation is None:
            row = self._connection.execute(
                "SELECT * FROM registry_history ORDER BY generation DESC LIMIT 1").fetchone()
        else:
            if type(generation) is not int or generation < 0:
                raise ValueError("invalid generation")
            row = self._connection.execute(
                "SELECT * FROM registry_history WHERE generation = ?", (generation,)).fetchone()
            if row is None:
                raise KeyError(generation)
        if row is None:
            raise StorageError("missing registry history")
        try:
            snapshot = _decode_snapshot(row["payload"])
            if snapshot.generation != row["generation"]:
                raise StorageError("registry generation mismatch")
            return snapshot
        except (ValueError, TypeError, KeyError) as exc:
            raise StorageError("invalid registry snapshot") from exc

    def apply_capabilities(self, operations, *, expected_generation):
        ops = tuple(operations)
        with self.transaction():
            current = self.registry_snapshot()
            updated = Registry(current).apply(ops, expected_generation=expected_generation)
            if updated != current:
                self._connection.execute("INSERT INTO registry_history VALUES (?,?)",
                                         (updated.generation, _encode_snapshot(updated)))
        return updated

    def begin_acquisition(self, request, *, approval_ref, started_at):
        """Persist intent before provider I/O. IDs are local journal cursors."""
        from .ingestion import Request
        if type(request) is not Request:
            raise ValueError("expected Request")
        if approval_ref is not None and (
                not isinstance(approval_ref, str) or not approval_ref.strip()):
            raise ValueError("invalid approval reference")
        if self._depth:
            raise StorageError("acquisition must start outside a write transaction")
        with self.transaction():
            cursor = self._connection.execute(
                """INSERT INTO acquisition_journal
                   (provider,source_key,reference,expected_sha256,approval_ref,
                    started_at,status) VALUES (?,?,?,?,?,?,'pending')""",
                (*request.identity, request.expected_sha256, approval_ref,
                 _time(started_at)))
            return cursor.lastrowid

    def acquisition(self, journal_id):
        if type(journal_id) is not int or journal_id < 1:
            raise ValueError("invalid journal id")
        row = self._connection.execute(
            "SELECT * FROM acquisition_journal WHERE id=?", (journal_id,)).fetchone()
        return None if row is None else dict(row)

    def acquisitions(self, *, after_id=0, limit=100, status=None):
        """Bounded deterministic keyset pagination over local journal records."""
        if (type(after_id) is not int or after_id < 0 or type(limit) is not int
                or not 1 <= limit <= 1000):
            raise ValueError("invalid journal page")
        if status is not None and status not in (
                "pending", "stored", "duplicate", "failed", "rejected", "interrupted"):
            raise ValueError("invalid journal status")
        sql = "SELECT * FROM acquisition_journal WHERE id > ?"
        args = [after_id]
        if status is not None:
            sql += " AND status = ?"
            args.append(status)
        sql += " ORDER BY id LIMIT ?"
        return tuple(dict(row) for row in self._connection.execute(sql, (*args, limit)))

    def _validate_acquisition(self, row):
        from .ingestion import Request
        try:
            request = Request(row["provider"], row["source_key"], row["reference"],
                              row["expected_sha256"])
            start = _parse(row["started_at"])
            if _time(start) != row["started_at"]:
                raise ValueError("noncanonical start")
            approval = row["approval_ref"]
            if approval is not None and (not isinstance(approval, str) or not approval.strip()):
                raise ValueError("invalid approval")
            status = row["status"]
            attempts, reason, version = row["attempts"], row["reason"], row["version_id"]
            observed, finished = row["observed_at"], row["finished_at"]
            if status == "pending":
                if any(v is not None for v in (attempts, reason, version, observed, finished)):
                    raise ValueError("pending record has terminal fields")
                return
            if finished is None or _time(_parse(finished)) != finished or finished < row["started_at"]:
                raise ValueError("invalid completion time")
            if observed is not None and (_time(_parse(observed)) != observed
                    or not row["started_at"] <= observed <= finished):
                raise ValueError("invalid observation time")
            if status in ("stored", "duplicate"):
                if (approval is None or observed is None or reason is not None
                        or type(attempts) is not int or not 1 <= attempts <= 20):
                    raise ValueError("invalid successful receipt")
                source = self.source_version(version)
                identity = json.dumps([request.provider, request.key], ensure_ascii=False,
                                      separators=(",", ":"))
                if (source is None or source.source_id != identity
                        or source.reference != request.reference
                        or _time(source.recorded_at) > finished
                        or (status == "stored" and _time(source.recorded_at) < observed)
                        or (request.expected_sha256 is not None
                            and source.raw_sha256 != request.expected_sha256)):
                    raise ValueError("receipt source mismatch")
            elif status in ("failed", "rejected", "interrupted"):
                if version is not None or not isinstance(reason, str) or not reason.strip():
                    raise ValueError("invalid unsuccessful receipt")
                if status == "failed" and (approval is None or type(attempts) is not int
                                           or not 1 <= attempts <= 20):
                    raise ValueError("invalid failed attempt")
                if status == "rejected" and (type(attempts) is not int or attempts != 0
                                             or observed is not None):
                    raise ValueError("invalid rejection")
                if status == "interrupted" and (attempts is not None or observed is not None):
                    raise ValueError("interruption cannot assert an attempt count")
            else:
                raise ValueError("invalid status")
        except (ValueError, TypeError, KeyError) as exc:
            raise StorageError("invalid acquisition journal record") from exc

    def finish_acquisition(self, journal_id, *, status, attempts, reason=None,
                           version_id=None, observed_at=None, finished_at):
        if status not in ("stored", "duplicate", "failed", "rejected"):
            raise ValueError("invalid terminal status")
        with self.transaction():
            row = self.acquisition(journal_id)
            if row is None or row["status"] != "pending":
                raise StorageError("acquisition is not pending")
            row.update(status=status, attempts=attempts, reason=reason,
                       version_id=version_id, observed_at=None if observed_at is None
                       else _time(observed_at), finished_at=_time(finished_at))
            self._validate_acquisition(row)
            self._connection.execute(
                """UPDATE acquisition_journal SET status=?,attempts=?,reason=?,
                   version_id=?,observed_at=?,finished_at=? WHERE id=?""",
                (status, attempts, reason, version_id, row["observed_at"],
                 row["finished_at"], journal_id))

    def interrupt_acquisition(self, journal_id, *, finished_at):
        """Operator-only recovery after confirming the original worker is dead.

        No automatic timeout: a slow active worker must not be mistaken for
        an interrupted one. Unknown remote I/O outcome is retained explicitly.
        """
        with self.transaction():
            row = self.acquisition(journal_id)
            if row is None or row["status"] != "pending":
                raise StorageError("acquisition is not pending")
            row.update(status="interrupted", reason="operator_confirmed_interruption",
                       finished_at=_time(finished_at))
            self._validate_acquisition(row)
            self._connection.execute(
                """UPDATE acquisition_journal SET status=?,reason=?,finished_at=?
                   WHERE id=?""",
                (row["status"], row["reason"], row["finished_at"], journal_id))

    def provider_control(self, scope):
        from .provider_control import validate_scope
        validate_scope(scope)
        row = self._connection.execute(
            "SELECT * FROM provider_control WHERE scope=?", (scope,)).fetchone()
        return None if row is None else dict(row)

    def update_provider_control(self, scope, *, expected_generation, state,
                                changed_at, next_at, token=None, reason=None, operator_reference=None):
        """CAS state transitions; called only by the trusted control service."""
        from .provider_control import validate_control
        if self._depth:
            raise StorageError("provider control requires independent commit")
        if type(expected_generation) is not int or expected_generation < 0:
            raise ValueError("invalid control generation")
        record = dict(scope=scope, generation=expected_generation + 1,
                      state=state, changed_at=_time(changed_at), next_at=_time(next_at),
                      token=token, reason=reason)
        validate_control(record)
        if operator_reference is not None and (
                not isinstance(operator_reference, str) or
                not operator_reference.strip() or len(operator_reference) > 256):
            raise ValueError("invalid operator reference")
        with self.transaction():
            old = self.provider_control(scope)
            if (0 if old is None else old["generation"]) != expected_generation:
                return False
            if old is not None and record["changed_at"] < old["changed_at"]:
                raise StorageError("provider control clock regression")
            self._connection.execute(
                """INSERT INTO provider_control
                   (scope,generation,state,changed_at,token,next_at,reason)
                   VALUES (?,?,?,?,?,?,?) ON CONFLICT(scope) DO UPDATE SET
                   generation=excluded.generation,state=excluded.state,
                   changed_at=excluded.changed_at,token=excluded.token,
                   next_at=excluded.next_at,reason=excluded.reason""",
                tuple(record[k] for k in ("scope","generation","state","changed_at",
                                         "token","next_at","reason")))
            self._connection.execute(
                """INSERT INTO provider_history
                   (scope,generation,state,changed_at,next_at,reason,operator_reference)
                   VALUES (?,?,?,?,?,?,?)""",
                (scope, record["generation"], state, record["changed_at"],
                 record["next_at"], reason, operator_reference))
            return True

    def provider_history(self, scope, *, after_generation=0, limit=100):
        from .provider_control import validate_scope
        validate_scope(scope)
        if (type(after_generation) is not int or after_generation < 0
                or type(limit) is not int or not 1 <= limit <= 1000):
            raise ValueError("invalid history page")
        return tuple(dict(row) for row in self._connection.execute(
            """SELECT * FROM provider_history WHERE scope=? AND generation>?
               ORDER BY generation LIMIT ?""", (scope, after_generation, limit)))

    def acquisition_metrics(self):
        """Current durable acquisition totals, with no payloads or contact details."""
        rows = self._connection.execute(
            """SELECT provider,status,COUNT(*) AS count
               FROM acquisition_journal GROUP BY provider,status
               ORDER BY provider,status""")
        return tuple(dict(row) for row in rows)

    def evidence_record(self, evidence_id):
        return self._get_evidence(evidence_id)

    def event_proposal(self, event_id):
        row = self._connection.execute(
            "SELECT * FROM events WHERE id=?", (event_id,)).fetchone()
        return self._event(row)

    def _validate_relation_nodes(self, claim):
        # Reserved namespaces identify actual ledger records, not arbitrary
        # strings. Other namespaces remain unverified caller-supplied entities.
        for node in (claim.subject, claim.object):
            prefix = node.split(":",1)[0]
            if prefix == "event":
                record = self.event_proposal(node)
            elif prefix == "evidence":
                record = self.evidence_record(node)
            elif prefix == "source":
                record = self.source_version(node)
            else:
                continue
            if record is None or record.recorded_at > claim.recorded_at:
                raise ValueError("reserved graph node unavailable")

    def _relation(self, row):
        from .temporal_graph import build_relation
        try:
            claim = build_relation(self._get_evidence, subject=row["subject"],
                predicate=row["predicate"], object=row["object"],
                polarity=row["polarity"], evidence_id=row["evidence_id"],
                recorded_at=_parse(row["recorded_at"]),
                valid_from=None if row["valid_from"] is None else _parse(row["valid_from"]),
                valid_until=None if row["valid_until"] is None else _parse(row["valid_until"]))
            if (claim.claim_id != row["id"] or _time(claim.recorded_at) != row["recorded_at"]
                    or (None if claim.valid_from is None else _time(claim.valid_from)) != row["valid_from"]
                    or (None if claim.valid_until is None else _time(claim.valid_until)) != row["valid_until"]):
                raise ValueError("relation identity mismatch")
            self._validate_relation_nodes(claim)
            return claim
        except (ValueError, TypeError, KeyError) as exc:
            raise StorageError("invalid relation claim") from exc

    def add_relation(self, *, subject, predicate, object, polarity, evidence_id,
                     recorded_at, valid_from=None, valid_until=None):
        from .temporal_graph import build_relation
        with self.transaction():
            claim = build_relation(self._get_evidence, subject=subject,
                predicate=predicate, object=object, polarity=polarity,
                evidence_id=evidence_id, recorded_at=recorded_at,
                valid_from=valid_from, valid_until=valid_until)
            self._validate_relation_nodes(claim)
            row = self._connection.execute(
                "SELECT * FROM relation_claims WHERE id=?", (claim.claim_id,)).fetchone()
            if row is not None:
                if self._relation(row) != claim:
                    raise ValueError("immutable relation conflict")
                return claim
            self._connection.execute(
                "INSERT INTO relation_claims VALUES (?,?,?,?,?,?,?,?,?)",
                (claim.claim_id,claim.subject,claim.predicate,claim.object,
                 claim.polarity,claim.evidence_id,_time(claim.recorded_at),
                 None if claim.valid_from is None else _time(claim.valid_from),
                 None if claim.valid_until is None else _time(claim.valid_until)))
            return claim

    def relations_from(self, subject, *, cutoff, effective_at=None, limit=100):
        from .temporal_graph import validate_node
        validate_node(subject)
        if type(limit) is not int or not 1 <= limit <= 1001:
            raise ValueError("invalid relation limit")
        sql = "SELECT * FROM relation_claims WHERE subject=? AND recorded_at<=?"
        args = [subject,_time(cutoff)]
        if effective_at is not None:
            t = _time(effective_at)
            sql += " AND (valid_from IS NULL OR valid_from<=?) AND (valid_until IS NULL OR valid_until>?)"
            args.extend((t,t))
        sql += " ORDER BY id LIMIT ?"
        return tuple(self._relation(row) for row in self._connection.execute(sql,(*args,limit)))

    def forecast_book(self):
        """Trusted local forecast registration service, sharing this connection."""
        from .forecast_book import ForecastBook
        return ForecastBook(self)

    def research_book(self):
        from .research_book import ResearchBook
        return ResearchBook(self)

    def check_integrity(self):
        """Run SQLite structural checks and replay stored record validators."""
        with self.transaction():
            db = self._connection
            if [r[0] for r in db.execute("PRAGMA integrity_check")] != ["ok"]:
                raise StorageError("SQLite integrity check failed")
            if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise StorageError("foreign key check failed")
            for table, decoder in (("sources", self._source), ("evidence", self._evidence),
                                   ("events", self._event)):
                for row in db.execute(f"SELECT * FROM {table}"):
                    decoder(row)
            for expected, row in enumerate(db.execute(
                    "SELECT generation FROM registry_history ORDER BY generation")):
                if row[0] != expected:
                    raise StorageError("registry history gap")
                self.registry_snapshot(expected)
            self.registry_snapshot()
            for row in db.execute("SELECT * FROM acquisition_journal"):
                self._validate_acquisition(dict(row))
            from .provider_control import validate_control
            for row in db.execute("SELECT * FROM provider_control"):
                validate_control(dict(row))
                latest = db.execute(
                    """SELECT generation,state,changed_at,next_at,reason
                       FROM provider_history WHERE scope=? ORDER BY generation DESC LIMIT 1""",
                    (row["scope"],)).fetchone()
                fields = ("generation","state","changed_at","next_at","reason")
                if latest is None or any(latest[k] != row[k] for k in fields):
                    raise StorageError("provider history head mismatch")
            if db.execute(
                    """SELECT 1 FROM provider_history h LEFT JOIN provider_control c
                       ON c.scope=h.scope WHERE c.scope IS NULL LIMIT 1""").fetchone():
                raise StorageError("orphan provider history")
            for row in db.execute("SELECT * FROM relation_claims"):
                self._relation(row)
            self.forecast_book().check_integrity()
            self.research_book().check_integrity()
            from .extraction_archive import _check_integrity
            _check_integrity(self)
        return True

    def backup_to(self, destination):
        """Create a new consistent SQLite backup; never overwrite an existing file."""
        if self._depth:
            raise StorageError("backup requires no active transaction")
        target = os.fspath(destination)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(fd)
        try:
            backup = sqlite3.connect(target)
            try:
                self._connection.backup(backup)
            finally:
                backup.close()
            with SQLiteStore(target) as restored:
                restored.check_integrity()
        except BaseException:
            os.unlink(target)
            raise
