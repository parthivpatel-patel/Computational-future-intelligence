from datetime import datetime, timedelta, timezone
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import tempfile
import threading
import unittest
import sqlite3
import subprocess
import sys
from platform_core.storage import SQLiteStore, DATABASE_VERSION
from platform_core.provider_control import ProviderControl, ControlBusy, ControlConflict
from platform_core.transport import Throttled

T = datetime(2026, 1, 1, tzinfo=timezone.utc)


class ControlTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "control.db"
        self.now = T

    def service(self, db):
        return ProviderControl(db, clock=lambda: self.now, wait_seconds=0)

    def test_single_flight_and_cooldown(self):
        with SQLiteStore(self.path) as a, SQLiteStore(self.path) as b:
            x, y = self.service(a), self.service(b)
            permit = x.acquire("sec")
            with self.assertRaises(ControlBusy):
                y.acquire("sec")
            x.finish(permit)
            with self.assertRaises(ControlBusy):
                y.acquire("sec")
            self.now += timedelta(seconds=1)
            second = y.acquire("sec")
            self.assertNotEqual(permit.token, second.token)
            y.finish(second)
            self.assertTrue(a.check_integrity())

    def test_restart_persistent_suspension(self):
        with SQLiteStore(self.path) as db:
            c = self.service(db)
            c.finish(c.acquire("sec"), suspend=True)
        with SQLiteStore(self.path) as db:
            c = self.service(db)
            with self.assertRaises(Throttled):
                c.acquire("sec")
            state = c.state("sec")
            c.recover("sec", expected_generation=state["generation"],
                      confirmed_stopped=True, operator_reference="test-review")
            with self.assertRaises(ControlBusy):
                c.acquire("sec")
            self.now += timedelta(seconds=1)
            c.finish(c.acquire("sec"))

    def test_abandoned_permit_not_automatically_released(self):
        with SQLiteStore(self.path) as db:
            p = self.service(db).acquire("sec")
        self.now += timedelta(days=1)
        with SQLiteStore(self.path) as db:
            c = self.service(db)
            with self.assertRaises(ControlBusy):
                c.acquire("sec")
            with self.assertRaises(ValueError):
                c.recover("sec", expected_generation=p.generation,
                          confirmed_stopped=False, operator_reference="test")
            c.recover("sec", expected_generation=p.generation,
                      confirmed_stopped=True, operator_reference="test")
            with self.assertRaises(ControlConflict):
                c.finish(p)

    def test_process_exit_leaves_durable_active_permit(self):
        script = """
import os, sys
from datetime import datetime, timezone
from platform_core.storage import SQLiteStore
from platform_core.provider_control import ProviderControl
db = SQLiteStore(sys.argv[1])
ProviderControl(db, clock=lambda: datetime(2026,1,1,tzinfo=timezone.utc)).acquire("sec")
os._exit(71)
"""
        result = subprocess.run([sys.executable, "-c", script, str(self.path)],
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 71, result.stderr.decode(errors="replace"))
        with SQLiteStore(self.path) as db:
            control = self.service(db)
            state = control.state("sec")
            self.assertEqual(state["state"], "active")
            with self.assertRaises(ControlBusy):
                control.acquire("sec")
            control.recover("sec", expected_generation=state["generation"],
                            confirmed_stopped=True, operator_reference="process-exit-test")
            self.now += timedelta(seconds=1)
            control.finish(control.acquire("sec"))
            self.assertTrue(db.check_integrity())

    def test_clock_regression(self):
        with SQLiteStore(self.path) as db:
            c = self.service(db)
            p = c.acquire("sec")
            self.now -= timedelta(seconds=1)
            with self.assertRaises(ControlConflict):
                c.finish(p)
            self.assertEqual(c.state("sec")["state"], "active")

    def test_independent_scopes(self):
        with SQLiteStore(self.path) as db:
            c = self.service(db)
            a = c.acquire("sec")
            b = c.acquire("other")
            c.finish(a, suspend=True)
            c.finish(b)
            self.assertEqual(c.state("other")["state"], "ready")

    def test_concurrent_connections_only_one_permit(self):
        with SQLiteStore(self.path):
            pass
        barrier = threading.Barrier(2)
        def run(_):
            with SQLiteStore(self.path) as db:
                c = self.service(db)
                barrier.wait(timeout=5)
                try:
                    c.acquire("sec")
                    return True
                except ControlBusy:
                    return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(run, range(2))), 1)

    def test_v2_migration_preserves_journal(self):
        with SQLiteStore(self.path):
            pass
        with sqlite3.connect(self.path) as conn:
            conn.execute("DROP TABLE IF EXISTS extraction_batches")
            for table in ("research_reviews","research_runs","forecast_resolutions","forecasts","forecast_targets"):
                conn.execute("DROP TABLE "+table)
            conn.execute("DROP TABLE relation_claims")
            conn.execute("DROP TABLE provider_history")
            conn.execute("DROP TABLE provider_control")
            conn.execute("PRAGMA user_version=2")
        with SQLiteStore(self.path) as db:
            self.assertEqual(db.acquisitions(), ())
            self.assertIsNone(self.service(db).state("sec"))
            self.assertTrue(db.check_integrity())
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0],
                             DATABASE_VERSION)


if __name__ == "__main__":
    unittest.main()
