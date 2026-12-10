"""Supervise each network attempt in a fresh, bounded subprocess.

The trusted worker emits one status byte followed by at most max_bytes data.
A timeout kills and reaps the worker before returning a retryable failure.
Process creation and OS-level reaping are not guaranteed hard bounded.
No untrusted executable or command-line input is supported.
"""
import json
import math
import subprocess
import sys

from .ingestion import RetryableProviderError
from .network_worker import MAX_BODY_BYTES, MAX_CONFIG_BYTES
from .transport import Endpoint, HTTPSGet, Throttled, TransportDenied


class WorkerFault(RuntimeError):
    """Unexpected worker failure; caller must retain durable active permit."""


class NetworkDeadline(RetryableProviderError):
    """Worker timed out and subprocess.run completed termination and reaping."""


class SupervisedHTTPSGet:
    def __init__(self, endpoints, *, user_agent, deadline=35.0,
                 socket_timeout=10.0, response_budget=30.0):
        # Reuse the transport's validation without making any network calls.
        config = HTTPSGet(endpoints, user_agent=user_agent,
                          timeout=socket_timeout, response_budget=response_budget)
        if (type(deadline) not in (float, int) or not math.isfinite(deadline)
                or not 0 < deadline <= 300):
            raise ValueError("invalid worker deadline")
        self.endpoints = config.endpoints
        self.user_agent = user_agent
        self.deadline = deadline
        self.socket_timeout = socket_timeout
        self.response_budget = response_budget

    def get(self, endpoint, *, max_bytes):
        return self._run(endpoint, max_bytes=max_bytes)

    def _run(self, endpoint, *, max_bytes, plan=None):
        if type(endpoint) is not Endpoint or endpoint not in self.endpoints:
            raise TransportDenied("endpoint not allowlisted")
        if type(max_bytes) is not int or not 1 <= max_bytes <= MAX_BODY_BYTES:
            raise ValueError("invalid supervised byte limit")
        config = dict(host=endpoint.host, path=endpoint.path,
                      max_bytes=max_bytes, user_agent=self.user_agent,
                      socket_timeout=self.socket_timeout,
                      response_budget=self.response_budget)
        if plan is not None:
            config["plan"] = plan
        data = json.dumps(config).encode("utf-8")
        if len(data) > MAX_CONFIG_BYTES:
            raise ValueError("worker configuration exceeds limit")
        try:
            result = subprocess.run(
                [sys.executable, "-m", "platform_core.network_worker"],
                input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=self.deadline, check=False)
        except subprocess.TimeoutExpired:
            # run() kills and waits for the child before raising.
            raise NetworkDeadline("network worker deadline exceeded") from None
        except OSError:
            raise WorkerFault("network worker launch or cleanup failed") from None
        if result.returncode != 0 or not result.stdout:
            raise WorkerFault("network worker failed")
        tag, body = result.stdout[:1], result.stdout[1:]
        if tag == b"S" and 1 <= len(body) <= max_bytes:
            return body
        if not body:
            if tag == b"T":
                raise Throttled("provider access restriction")
            if tag == b"D":
                raise TransportDenied("network response denied")
            if tag == b"R":
                raise RetryableProviderError("transient network failure")
        raise WorkerFault("invalid network worker protocol")
