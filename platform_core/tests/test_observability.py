from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest

from platform_core.storage import SQLiteStore, StorageError
from platform_core.provider_control import ProviderControl
from platform_core.ingestion import Request

T = datetime(2026, 1, 1, tzinfo=timezone.utc)


class ObservabilityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "test.db"

    def test_transition_history_and_recovery_reference(self):
        with SQLiteStore(self.path) as db:
            c = ProviderControl(db, clock=lambda:T, wait_seconds=0)
            c.finish(c.acquire("sec"), suspend=True)
            generation = c.state("sec")["generation"]
            c.recover("sec", expected_generation=generation,
                      confirmed_stopped=True, operator_reference="incident-001")
            self.assertTrue(db.check_integrity())
        with SQLiteStore(self.path) as db:
            history = db.provider_history("sec")
            self.assertEqual([r["state"] for r in history],
                             ["active", "suspended", "ready"])
            self.assertEqual(history[-1]["operator_reference"], "incident-001")
            self.assertNotIn("token", history[0])
            self.assertEqual(db.provider_history("sec", after_generation=1, limit=1),
                             (history[1],))

    def test_v3_migration_preserves_current_state_without_fabricating_history(self):
        with SQLiteStore(self.path) as db:
            c = ProviderControl(db, clock=lambda:T)
            c.finish(c.acquire("sec"), suspend=True)
            old = c.state("sec")
        with sqlite3.connect(self.path) as conn:
            conn.execute("DROP TABLE IF EXISTS extraction_batches")
            for table in ("research_reviews","research_runs","forecast_resolutions","forecasts","forecast_targets"):
                conn.execute("DROP TABLE "+table)
            conn.execute("DROP TABLE relation_claims")
            conn.execute("DROP TABLE provider_history")
            conn.execute("PRAGMA user_version=3")
        with SQLiteStore(self.path) as db:
            self.assertEqual(db.provider_control("sec"), old)
            self.assertEqual(len(db.provider_history("sec")), 1)
            self.assertEqual(db.provider_history("sec")[0]["generation"], old["generation"])
            self.assertTrue(db.check_integrity())

    def test_history_head_corruption_detected(self):
        with SQLiteStore(self.path) as db:
            ProviderControl(db, clock=lambda:T).acquire("sec")
        with sqlite3.connect(self.path) as conn:
            conn.execute("DELETE FROM provider_history")
        with SQLiteStore(self.path) as db:
            with self.assertRaises(StorageError):
                db.check_integrity()

    def test_metrics_durable_and_no_sensitive_fields(self):
        with SQLiteStore(self.path) as db:
            req = Request("sec.submissions", "1", "synthetic://1")
            jid = db.begin_acquisition(req, approval_ref="private-ref", started_at=T)
            db.finish_acquisition(jid, status="failed", attempts=1,
                                  reason="provider_failure", finished_at=T)
            db.begin_acquisition(req, approval_ref="private-ref", started_at=T)
        with SQLiteStore(self.path) as db:
            self.assertEqual(db.acquisition_metrics(), (
                {"provider":"sec.submissions","status":"failed","count":1},
                {"provider":"sec.submissions","status":"pending","count":1},
            ))
            self.assertNotIn("private-ref", repr(db.acquisition_metrics()))


if __name__ == "__main__":
    unittest.main()
