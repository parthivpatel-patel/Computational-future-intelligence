from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from platform_core.ingestion import (
    Grant, Ingestor, Limits, Payload, ProviderError, Request, UTF8Parser,
)
from platform_core.storage import SQLiteStore, StorageError, APPLICATION_ID, DATABASE_VERSION, _SCHEMA
from platform_core.capabilities import Registry
from platform_core.storage import _encode_snapshot

T = datetime(2026, 1, 1, tzinfo=timezone.utc)
R = Request("fixture.sec", "1", "synthetic://1")
G = Grant(*R.identity, "test-grant")


class Provider:
    name = R.provider

    def __init__(self, result=Payload(b"fixture")):
        self.result = result

    def fetch(self, request, *, max_bytes):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class JournalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.db"

    def engine(self, db, provider=None, grants=(G,)):
        return Ingestor(db, [provider or Provider()], UTF8Parser(), grants,
                        limits=Limits(minimum_interval=0), clock=lambda: T)

    def test_success_duplicate_and_restart(self):
        with SQLiteStore(self.path) as db:
            a, b = self.engine(db).ingest_batch([R, R])
            self.assertEqual((a.status, b.status), ("stored", "duplicate"))
            self.assertNotEqual(a.journal_id, b.journal_id)
            self.assertEqual(a.version_id, b.version_id)
        with SQLiteStore(self.path) as db:
            rows = db.acquisitions()
            self.assertEqual([r["status"] for r in rows], ["stored", "duplicate"])
            self.assertTrue(all(r["approval_ref"] == G.approval_ref for r in rows))
            self.assertTrue(db.check_integrity())

    def test_rejection_and_failure_durable(self):
        with SQLiteStore(self.path) as db:
            denied = self.engine(db, grants=()).ingest(R)
            failed = self.engine(db, Provider(ProviderError("sensitive"))).ingest(R)
            self.assertEqual(db.acquisition(denied.journal_id)["attempts"], 0)
            self.assertEqual(db.acquisition(failed.journal_id)["reason"], "provider_failure")
            self.assertNotIn("sensitive", repr(db.acquisitions()))
            self.assertTrue(db.check_integrity())

    def test_unexpected_error_leaves_pending(self):
        with SQLiteStore(self.path) as db:
            with self.assertRaises(RuntimeError):
                self.engine(db, Provider(RuntimeError("crashed"))).ingest(R)
        with SQLiteStore(self.path) as db:
            row, = db.acquisitions(status="pending")
            self.assertIsNone(row["attempts"])
            db.interrupt_acquisition(row["id"], finished_at=T)
            self.assertEqual(db.acquisition(row["id"])["status"], "interrupted")
            self.assertTrue(db.check_integrity())

    def test_source_and_terminal_write_atomic(self):
        with SQLiteStore(self.path) as db:
            with patch.object(db, "finish_acquisition", side_effect=StorageError("disk fault")):
                with self.assertRaises(StorageError):
                    self.engine(db).ingest(R)
            self.assertEqual(db.sources_as_of(T), ())
            self.assertEqual(len(db.acquisitions(status="pending")), 1)
            self.assertTrue(db.check_integrity())

    def test_abrupt_process_exit_recovers_pending_and_rolls_back(self):
        # Exit without Python cleanup after inserting a source in the same
        # transaction as its intended terminal receipt.
        script = """
import os, sys
from datetime import datetime, timezone
from platform_core.storage import SQLiteStore
from platform_core.ingestion import Request
t = datetime(2026, 1, 1, tzinfo=timezone.utc)
db = SQLiteStore(sys.argv[1])
r = Request('fixture.sec', '1', 'synthetic://1')
db.begin_acquisition(r, approval_ref='test-grant', started_at=t)
with db.transaction():
    db.add_source(source_id='crash-fixture', reference='synthetic://1',
                  raw=b'fixture', text='fixture', parser_version='utf8-v1',
                  available_at=t, recorded_at=t)
    os._exit(73)
"""
        result = subprocess.run([sys.executable, "-c", script, str(self.path)],
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 73, result.stderr.decode(errors="replace"))
        with SQLiteStore(self.path) as db:
            self.assertEqual(db.sources_as_of(T), ())
            pending, = db.acquisitions(status="pending")
            db.interrupt_acquisition(pending["id"], finished_at=T)
            retried = self.engine(db).ingest(R)
            self.assertEqual(retried.status, "stored")
            self.assertTrue(db.check_integrity())

    def test_pending_visible_before_io(self):
        class Observer(Provider):
            def fetch(self, request, *, max_bytes):
                with SQLiteStore(path) as second:
                    assert len(second.acquisitions(status="pending")) == 1
                return super().fetch(request, max_bytes=max_bytes)
        path = self.path
        with SQLiteStore(path) as db:
            self.assertEqual(self.engine(db, Observer()).ingest(R).status, "stored")

    def test_terminal_is_immutable_via_adapter(self):
        with SQLiteStore(self.path) as db:
            receipt = self.engine(db).ingest(R)
            with self.assertRaises(StorageError):
                db.interrupt_acquisition(receipt.journal_id, finished_at=T)
            with self.assertRaises(StorageError):
                db.finish_acquisition(receipt.journal_id, status="failed",
                                      attempts=1, reason="other", finished_at=T)

    def test_invalid_success_rolls_back(self):
        with SQLiteStore(self.path) as db:
            jid = db.begin_acquisition(R, approval_ref="test", started_at=T)
            with self.assertRaises(StorageError):
                db.finish_acquisition(jid, status="stored", attempts=1,
                                      version_id="missing", observed_at=T, finished_at=T)
            self.assertEqual(db.acquisition(jid)["status"], "pending")

    def test_clock_regression_rejected(self):
        with SQLiteStore(self.path) as db:
            jid = db.begin_acquisition(R, approval_ref="test", started_at=T)
            with self.assertRaises(StorageError):
                db.interrupt_acquisition(jid, finished_at=T-timedelta(seconds=1))
            self.assertEqual(db.acquisition(jid)["status"], "pending")

    def test_keyset_pagination(self):
        with SQLiteStore(self.path) as db:
            self.engine(db).ingest_batch([R, R, R])
            first, = db.acquisitions(limit=1)
            rest = db.acquisitions(after_id=first["id"], limit=2)
            self.assertEqual(len(rest), 2)
            self.assertGreater(rest[0]["id"], first["id"])
            with self.assertRaises(ValueError):
                db.acquisitions(limit=1001)

    def test_cannot_start_under_outer_transaction(self):
        with SQLiteStore(self.path) as db:
            with db.transaction():
                with self.assertRaises(StorageError):
                    self.engine(db).ingest(R)
            self.assertEqual(db.acquisitions(), ())

    def test_backup_preserves_journal(self):
        backup = self.path.with_name("backup.db")
        with SQLiteStore(self.path) as db:
            result = self.engine(db).ingest(R)
            db.backup_to(backup)
        with SQLiteStore(backup) as db:
            self.assertEqual(db.acquisition(result.journal_id)["status"], "stored")

    def test_migrate_real_v1_schema(self):
        with sqlite3.connect(self.path) as conn:
            for sql in _SCHEMA:
                conn.execute(sql)
            conn.execute("INSERT INTO registry_history VALUES (?,?)",
                         (0, _encode_snapshot(Registry().snapshot())))
            conn.execute(f"PRAGMA application_id={APPLICATION_ID}")
            conn.execute("PRAGMA user_version=1")
        with SQLiteStore(self.path) as db:
            self.assertEqual(db.registry_snapshot().generation, 0)
            self.assertEqual(db.acquisitions(), ())
            self.assertEqual(self.engine(db).ingest(R).status, "stored")
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0],
                             DATABASE_VERSION)

    def test_migration_preserves_existing_records(self):
        from platform_core.contracts import build_source
        record = build_source(source_id="legacy", reference="synthetic://legacy",
                              raw=b"legacy", text="legacy", parser_version="utf8-v1",
                              available_at=T, recorded_at=T)
        timestamp = T.isoformat(timespec="microseconds")
        with sqlite3.connect(self.path) as conn:
            for sql in _SCHEMA:
                conn.execute(sql)
            conn.execute("INSERT INTO registry_history VALUES (?,?)",
                         (0, _encode_snapshot(Registry().snapshot())))
            conn.execute("INSERT INTO sources VALUES (?,?,?,?,?,?,?,?,?,?)",
                         (record.version_id, record.source_id, record.reference,
                          record.raw, record.text, record.raw_sha256, record.text_sha256,
                          record.parser_version, timestamp, timestamp))
            conn.execute(f"PRAGMA application_id={APPLICATION_ID}")
            conn.execute("PRAGMA user_version=1")
        with SQLiteStore(self.path) as db:
            self.assertEqual(db.source_version(record.version_id), record)
            self.assertEqual(db.sources_as_of(T), (record,))
            self.assertEqual(db.acquisitions(), ())
            self.assertTrue(db.check_integrity())

    def test_migration_failure_is_atomic(self):
        with sqlite3.connect(self.path) as conn:
            for sql in _SCHEMA:
                conn.execute(sql)
            conn.execute("INSERT INTO registry_history VALUES (?,?)",
                         (0, _encode_snapshot(Registry().snapshot())))
            conn.execute("CREATE TABLE acquisition_journal(bad)")
            conn.execute(f"PRAGMA application_id={APPLICATION_ID}")
            conn.execute("PRAGMA user_version=1")
        with self.assertRaises(sqlite3.OperationalError):
            SQLiteStore(self.path)
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM registry_history").fetchone()[0], 1)

    def test_wrong_source_link_detected(self):
        with SQLiteStore(self.path) as db:
            receipt = self.engine(db).ingest(R)
        with sqlite3.connect(self.path) as conn:
            conn.execute("UPDATE acquisition_journal SET source_key='wrong' WHERE id=?",
                         (receipt.journal_id,))
        with SQLiteStore(self.path) as db:
            with self.assertRaises(StorageError):
                db.check_integrity()

    def test_parser_clock_regression_cannot_create_backdated_source(self):
        # Clock regresses while parsing, then recovers by journal completion.
        ticks = iter([T, T + timedelta(seconds=2), T + timedelta(seconds=1),
                      T + timedelta(seconds=3)])
        with SQLiteStore(self.path) as db:
            engine = Ingestor(db, [Provider(Payload(b"fixture", T))],
                              UTF8Parser(), [G], clock=lambda: next(ticks))
            receipt = engine.ingest(R)
            self.assertEqual(receipt.reason, "clock_regression")
            self.assertEqual(db.sources_as_of(T + timedelta(seconds=3)), ())
            self.assertEqual(db.acquisition(receipt.journal_id)["status"], "failed")

    def test_recorded_time_after_parser(self):
        current = [T]
        class Parser(UTF8Parser):
            def parse(self, raw):
                current[0] += timedelta(seconds=1)
                return super().parse(raw)
        with SQLiteStore(self.path) as db:
            engine = Ingestor(db, [Provider()], Parser(), [G], clock=lambda: current[0])
            receipt = engine.ingest(R)
            self.assertEqual(receipt.observed_at, T)
            self.assertEqual(db.sources_as_of(T), ())
            self.assertEqual(len(db.sources_as_of(current[0])), 1)


if __name__ == "__main__":
    unittest.main()
