"""Durable, fail-closed single-flight control for cooperating local workers.

A request holds a durable permit until the call returns. There is no automatic
lease expiration: an unknown remote outcome after a crash requires operator
recovery. The next permitted call starts at least interval after completion.
All workers must share one database and one scope; this is not distributed
coordination across independent hosts or external clients.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re
import time
import uuid

from .contracts import _utc
from .ingestion import ProviderError
from .transport import Throttled


class ControlBusy(ProviderError):
    """No permit obtained within local wait budget."""


class ControlConflict(RuntimeError):
    """Invalid or stale control transition; fail closed."""


def validate_scope(scope):
    if not isinstance(scope, str) or not re.fullmatch(r"[a-z][a-z0-9_.]{0,127}", scope):
        raise ValueError("invalid provider scope")


def _stamp(value):
    return _utc(value).isoformat(timespec="microseconds")


def _parse(value):
    result = _utc(datetime.fromisoformat(value))
    if _stamp(result) != value:
        raise ValueError("noncanonical control timestamp")
    return result


def validate_control(row):
    validate_scope(row["scope"])
    if type(row["generation"]) is not int or row["generation"] < 1:
        raise ValueError("invalid generation")
    state = row["state"]
    if state not in ("ready", "active", "suspended"):
        raise ValueError("invalid control state")
    if _parse(row["next_at"]) < _parse(row["changed_at"]):
        raise ValueError("invalid control chronology")
    token, reason = row["token"], row["reason"]
    if state == "active":
        if not isinstance(token, str) or not re.fullmatch(r"[0-9a-f]{32}", token):
            raise ValueError("invalid active permit")
    elif token is not None:
        raise ValueError("unexpected permit")
    if state == "suspended":
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 128:
            raise ValueError("invalid suspension reason")
    elif reason is not None:
        raise ValueError("unexpected suspension reason")


@dataclass(frozen=True)
class Permit:
    scope: str
    generation: int
    token: str


class ProviderControl:
    """One instance per worker with its own SQLite connection.

    interval is fixed at one second for v1; this prevents inconsistent worker
    configuration. Wait budget is bounded with a monotonic clock. Wall clock
    regressions fail closed. A large forward clock jump remains a deployment
    clock-integrity risk.
    """
    def __init__(self, store, *, clock=lambda: datetime.now(timezone.utc),
                 monotonic=time.monotonic, sleep=time.sleep, wait_seconds=5):
        if type(wait_seconds) is not int or not 0 <= wait_seconds <= 60:
            raise ValueError("invalid wait budget")
        self.store = store
        self.clock = clock
        self.monotonic = monotonic
        self.sleep = sleep
        self.wait_seconds = wait_seconds

    def state(self, scope):
        row = self.store.provider_control(scope)
        if row is not None:
            validate_control(row)
        return row

    def acquire(self, scope):
        validate_scope(scope)
        deadline = self.monotonic() + self.wait_seconds
        while True:
            row = self.state(scope)
            now = _utc(self.clock())
            if row is not None:
                if now < _parse(row["changed_at"]):
                    raise ControlConflict("provider clock regression")
                if row["state"] == "suspended":
                    raise Throttled("provider suspended; operator review required")
            if row is None or (row["state"] == "ready" and now >= _parse(row["next_at"])):
                generation = 0 if row is None else row["generation"]
                token = uuid.uuid4().hex
                if self.store.update_provider_control(
                        scope, expected_generation=generation, state="active",
                        changed_at=now, next_at=now, token=token):
                    return Permit(scope, generation + 1, token)
            remaining = deadline - self.monotonic()
            if remaining <= 0:
                raise ControlBusy("provider permit unavailable")
            self.sleep(min(0.1, remaining))

    def finish(self, permit, *, suspend=False):
        if type(permit) is not Permit or type(suspend) is not bool:
            raise ValueError("invalid permit completion")
        row = self.state(permit.scope)
        if (row is None or row["state"] != "active"
                or row["generation"] != permit.generation or row["token"] != permit.token):
            raise ControlConflict("stale provider permit")
        now = _utc(self.clock())
        if now < _parse(row["changed_at"]):
            raise ControlConflict("provider clock regression")
        if not self.store.update_provider_control(
                permit.scope, expected_generation=permit.generation,
                state="suspended" if suspend else "ready",
                changed_at=now, next_at=now + timedelta(seconds=1),
                reason="provider_access_restriction" if suspend else None):
            raise ControlConflict("provider permit changed")

    def recover(self, scope, *, expected_generation, confirmed_stopped,
                operator_reference):
        """Operator-only action after verifying old worker stopped and provider
        restrictions cleared. This is not an authentication mechanism."""
        if confirmed_stopped is not True or not isinstance(operator_reference, str) or not operator_reference.strip():
            raise ValueError("explicit operator confirmation required")
        row = self.state(scope)
        if (row is None or row["generation"] != expected_generation
                or row["state"] not in ("active", "suspended")):
            raise ControlConflict("no matching recoverable state")
        now = _utc(self.clock())
        if now < _parse(row["changed_at"]):
            raise ControlConflict("provider clock regression")
        if not self.store.update_provider_control(
                scope, expected_generation=expected_generation, state="ready",
                changed_at=now, next_at=max(now + timedelta(seconds=1),
                                            _parse(row["next_at"])),
                operator_reference=operator_reference):
            raise ControlConflict("provider control changed")
