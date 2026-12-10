from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest

from platform_core.capabilities import (
    Capability, Dependency, Install, RegistryError, SetEnabled, StaleGeneration,
)
from platform_core.contracts import Ledger
from platform_core.storage import SQLiteStore, StorageError, DATABASE_VERSION

T = datetime(2026, 1, 1, tzinfo=timezone.utc)
LATER = T + timedelta(microseconds=1)
TEXT = "A café reported an outage. 😀"
V1 = (1, 0, 0)


def source(store, **changes):
    args = dict(source_id="synthetic:1", reference="synthetic://1",
                raw=TEXT.encode(), text=TEXT, parser_version="fixture-v1",
                available_at=T, recorded_at=T)
    return store.add_source(**(args | changes))


def evidence(store, s, **changes):
    args = dict(source_version_id=s.version_id, start=0, end=len(TEXT),
                quote=TEXT, categories=("event_report",), recorded_at=LATER)
    return store.add_evidence(**(args | changes))


def event(store, e, **changes):
    args = dict(category="operations.outage", evidence_ids=[e.evidence_id],
                recorded_at=LATER, occurred_at=T)
    return store.propose_event(**(args | changes))


def cap(name, deps=()):
    return Capability(name, name, V1, V1, deps, True)


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "ledger.db"

    def seed(self, store):
        s = source(store)
        e = evidence(store, s)
        return s, e, event(store, e)

    def test_restart_and_parity(self):
        expected = self.seed(Ledger())
        with SQLiteStore(self.path) as db:
            self.assertEqual(self.seed(db), expected)
        with SQLiteStore(self.path) as db:
            self.assertEqual(db.sources_as_of(LATER), (expected[0],))
            self.assertEqual(db.evidence_as_of(LATER), (expected[1],))
            self.assertEqual(db.events_as_of(LATER), (expected[2],))
            self.assertTrue(db.check_integrity())

    def test_microsecond_cutoff(self):
        with SQLiteStore(self.path) as db:
            s, e, v = self.seed(db)
            self.assertEqual(db.sources_as_of(T), (s,))
            self.assertEqual(db.evidence_as_of(T), ())
            self.assertEqual(db.events_as_of(T), ())
            self.assertEqual(db.evidence_as_of(LATER), (e,))
            self.assertEqual(db.events_as_of(LATER), (v,))
            self.assertEqual(db.events_as_of(LATER.astimezone(
                timezone(timedelta(hours=-5)))), (v,))

    def test_idempotent_replay(self):
        with SQLiteStore(self.path) as db:
            first = self.seed(db)
            self.assertEqual(self.seed(db), first)
            self.assertEqual(len(db.events_as_of(LATER)), 1)

    def test_conflicts(self):
        with SQLiteStore(self.path) as db:
            s, e, _ = self.seed(db)
            with self.assertRaises(ValueError):
                source(db, reference="different")
            with self.assertRaises(ValueError):
                evidence(db, s, categories=["other"])
            with self.assertRaises(ValueError):
                event(db, e, recorded_at=LATER + timedelta(seconds=1))
            self.assertTrue(db.check_integrity())

    def test_source_and_span_validation(self):
        with SQLiteStore(self.path) as db:
            with self.assertRaises(ValueError):
                source(db, recorded_at=T-timedelta(seconds=1))
            s = source(db)
            with self.assertRaises(ValueError):
                evidence(db, s, quote="invented")
            with self.assertRaises(ValueError):
                evidence(db, s, source_version_id="missing")
            with self.assertRaises(ValueError):
                evidence(db, s, recorded_at=T-timedelta(seconds=1))
            self.assertEqual(db.evidence_as_of(LATER), ())

    def test_event_validation(self):
        with SQLiteStore(self.path) as db:
            e = evidence(db, source(db))
            for ids in ([], ["missing"]):
                with self.assertRaises(ValueError):
                    event(db, e, evidence_ids=ids)
            with self.assertRaises(ValueError):
                event(db, e, recorded_at=T)
            self.assertEqual(db.events_as_of(LATER), ())

    def test_batch_rollback(self):
        with SQLiteStore(self.path) as db:
            with self.assertRaises(ValueError):
                with db.transaction():
                    s = source(db)
                    evidence(db, s, quote="bad")
            self.assertEqual(db.sources_as_of(LATER), ())
        with SQLiteStore(self.path) as db:
            self.assertEqual(db.sources_as_of(LATER), ())

    def test_savepoint_and_commit(self):
        with SQLiteStore(self.path) as db:
            with db.transaction():
                s = source(db)
                with self.assertRaises(ValueError):
                    with db.transaction():
                        evidence(db, s)
                        raise ValueError("abort nested unit")
                self.assertEqual(db.evidence_as_of(LATER), ())
                e = evidence(db, s)
                event(db, e)
        with SQLiteStore(self.path) as db:
            self.assertEqual(len(db.events_as_of(LATER)), 1)

    def test_uncommitted_invisible_to_other_connection(self):
        with SQLiteStore(self.path) as a, SQLiteStore(self.path) as b:
            with a.transaction():
                source(a)
                self.assertEqual(b.sources_as_of(T), ())
            self.assertEqual(len(b.sources_as_of(T)), 1)

    def test_registry_history_and_noop(self):
        with SQLiteStore(self.path) as db:
            s = db.apply_capabilities([Install(cap("feed"))], expected_generation=0)
            self.assertEqual(s.generation, 1)
            self.assertEqual(db.apply_capabilities([], expected_generation=1), s)
            db.apply_capabilities([SetEnabled("feed", False)], expected_generation=1)
        with SQLiteStore(self.path) as db:
            self.assertEqual(db.registry_snapshot(0).capabilities, ())
            self.assertEqual(db.registry_snapshot(1), s)
            self.assertEqual(db.registry_snapshot().generation, 2)
            self.assertFalse(db.registry_snapshot().get("feed").enabled)
            with self.assertRaises(KeyError):
                db.registry_snapshot(3)

    def test_registry_cas_across_connections(self):
        with SQLiteStore(self.path) as a, SQLiteStore(self.path) as b:
            a.apply_capabilities([Install(cap("a"))], expected_generation=0)
            with self.assertRaises(StaleGeneration):
                b.apply_capabilities([Install(cap("b"))], expected_generation=0)
            self.assertEqual(b.registry_snapshot().generation, 1)

    def test_registry_dependencies_survive(self):
        with SQLiteStore(self.path) as db:
            db.apply_capabilities([Install(cap("feed")), Install(cap("analytics", (
                Dependency("feed", V1, (2,0,0)),)))], expected_generation=0)
        with SQLiteStore(self.path) as db:
            with self.assertRaises(RegistryError):
                db.apply_capabilities([SetEnabled("feed", False)], expected_generation=1)
            self.assertEqual(db.registry_snapshot().activation_order, ("feed", "analytics"))

    def test_cross_component_atomicity(self):
        with SQLiteStore(self.path) as db:
            with self.assertRaises(RegistryError):
                with db.transaction():
                    self.seed(db)
                    db.apply_capabilities([SetEnabled("missing", True)], expected_generation=0)
            self.assertEqual(db.events_as_of(LATER), ())
            self.assertEqual(db.sources_as_of(LATER), ())
            self.assertEqual(db.registry_snapshot().generation, 0)

    def test_foreign_database_rejected(self):
        conn = sqlite3.connect(self.path)
        conn.execute("CREATE TABLE foreign_data(x)")
        conn.close()
        with self.assertRaises(StorageError):
            SQLiteStore(self.path)

    def test_future_version_rejected(self):
        with SQLiteStore(self.path):
            pass
        conn = sqlite3.connect(self.path)
        conn.execute(f"PRAGMA user_version = {DATABASE_VERSION + 1}")
        conn.close()
        with self.assertRaises(StorageError):
            SQLiteStore(self.path)

    def test_source_tampering_detected(self):
        with SQLiteStore(self.path) as db:
            source(db)
        conn = sqlite3.connect(self.path)
        conn.execute("UPDATE sources SET raw = ?", (b"changed",))
        conn.commit()
        conn.close()
        with SQLiteStore(self.path) as db:
            with self.assertRaises(StorageError):
                db.check_integrity()

    def test_event_link_tampering_detected(self):
        with SQLiteStore(self.path) as db:
            self.seed(db)
        conn = sqlite3.connect(self.path)
        conn.execute("DELETE FROM event_evidence")
        conn.commit()
        conn.close()
        with SQLiteStore(self.path) as db:
            with self.assertRaises(StorageError):
                db.check_integrity()

    def test_registry_history_gap_detected(self):
        with SQLiteStore(self.path) as db:
            db.apply_capabilities([Install(cap("a"))], expected_generation=0)
        conn = sqlite3.connect(self.path)
        conn.execute("DELETE FROM registry_history WHERE generation=0")
        conn.commit()
        conn.close()
        with SQLiteStore(self.path) as db:
            with self.assertRaises(StorageError):
                db.check_integrity()

    def test_backup_restore_and_no_overwrite(self):
        backup = Path(self.tmp.name) / "backup.db"
        with SQLiteStore(self.path) as db:
            expected = self.seed(db)
            db.apply_capabilities([Install(cap("feed"))], expected_generation=0)
            db.backup_to(backup)
            with self.assertRaises(FileExistsError):
                db.backup_to(backup)
        with SQLiteStore(backup) as restored:
            self.assertEqual(restored.events_as_of(LATER), (expected[2],))
            self.assertEqual(restored.registry_snapshot().generation, 1)

    def test_backup_rejected_during_transaction(self):
        target = Path(self.tmp.name) / "backup.db"
        with SQLiteStore(self.path) as db:
            with db.transaction():
                with self.assertRaises(StorageError):
                    db.backup_to(target)
            self.assertFalse(target.exists())

    def test_corrupt_backup_not_published(self):
        target = Path(self.tmp.name) / "backup.db"
        with SQLiteStore(self.path) as db:
            source(db)
        conn = sqlite3.connect(self.path)
        conn.execute("UPDATE sources SET text = 'bad'")
        conn.commit()
        conn.close()
        with SQLiteStore(self.path) as db:
            with self.assertRaises(StorageError):
                db.backup_to(target)
        self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
