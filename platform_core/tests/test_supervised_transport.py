from datetime import datetime, timezone
import subprocess
import sys
import unittest
from unittest.mock import patch

from platform_core.ingestion import RetryableProviderError
from platform_core.provider_control import ProviderControl
from platform_core.sec_provider import SECSubmissions, submissions_request
from platform_core.storage import SQLiteStore
from platform_core.supervised_transport import SupervisedHTTPSGet, WorkerFault, NetworkDeadline
from platform_core.transport import Endpoint, Throttled, TransportDenied

E = Endpoint("data.sec.gov", "/submissions/CIK0000320193.json")
R = submissions_request(320193)
RAW = b'{"cik":"320193","filings":{"recent":{}}}'
T = datetime(2026, 1, 1, tzinfo=timezone.utc)


class SupervisorTests(unittest.TestCase):
    def client(self):
        return SupervisedHTTPSGet([E], user_agent="Fixture contact@example.invalid")

    def test_worker_protocol(self):
        for output, error in ((b"T", Throttled), (b"D", TransportDenied),
                              (b"R", RetryableProviderError), (b"X", WorkerFault),
                              (b"S", WorkerFault), (b"Textra", WorkerFault)):
            with self.subTest(output=output), patch("subprocess.run",
                    return_value=subprocess.CompletedProcess([], 0, output)):
                with self.assertRaises(error):
                    self.client().get(E, max_bytes=100)

    def test_success_and_no_contact_in_command(self):
        with patch("subprocess.run", return_value=subprocess.CompletedProcess(
                [], 0, b"S"+RAW)) as run:
            self.assertEqual(self.client().get(E, max_bytes=100), RAW)
            args, kwargs = run.call_args
            self.assertNotIn("contact", repr(args))
            self.assertIn(b"contact@example.invalid", kwargs["input"])
            self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)

    def test_denied_before_worker_launch(self):
        with patch("subprocess.run") as run:
            with self.assertRaises(TransportDenied):
                self.client().get(Endpoint(E.host, "/other"), max_bytes=100)
            run.assert_not_called()

    def test_worker_exit_and_oversize_fail_closed(self):
        for code, output in ((70,b""), (0,b"S"+b"x"*101)):
            with patch("subprocess.run", return_value=subprocess.CompletedProcess(
                    [], code, output)), self.assertRaises(WorkerFault):
                self.client().get(E, max_bytes=100)

    def test_actual_process_timeout(self):
        # Exercise actual subprocess.run timeout and reaping with no network.
        original = subprocess.run
        def sleeping(*args, **kwargs):
            kwargs["timeout"] = 0.1
            return original([sys.executable, "-c", "import time; time.sleep(60)"],
                            **kwargs)
        with patch("subprocess.run", side_effect=sleeping):
            with self.assertRaises(NetworkDeadline):
                self.client().get(E, max_bytes=100)

    def test_real_worker_rejects_invalid_config(self):
        run = subprocess.run([sys.executable, "-m", "platform_core.network_worker"],
                             input=b"{}", capture_output=True, timeout=5)
        self.assertEqual(run.returncode, 70)
        self.assertEqual(run.stdout, b"")

    def test_worker_fault_retains_permit(self):
        with SQLiteStore(":memory:") as db:
            control = ProviderControl(db, clock=lambda:T)
            p = SECSubmissions([320193], user_agent="Fixture contact@example.invalid",
                               control=control)
            with patch("subprocess.run", return_value=subprocess.CompletedProcess(
                    [], 70, b"")), self.assertRaises(WorkerFault):
                p.fetch(R, max_bytes=100)
            self.assertEqual(control.state("sec")["state"], "active")

    def test_deadline_releases_confirmed_stopped_worker(self):
        with SQLiteStore(":memory:") as db:
            control = ProviderControl(db, clock=lambda:T)
            p = SECSubmissions([320193], user_agent="Fixture contact@example.invalid",
                               control=control)
            with patch("subprocess.run", side_effect=subprocess.TimeoutExpired(
                    "fixture", 1)), self.assertRaises(NetworkDeadline):
                p.fetch(R, max_bytes=100)
            self.assertEqual(control.state("sec")["state"], "ready")


if __name__ == "__main__":
    unittest.main()
