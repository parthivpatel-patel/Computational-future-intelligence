"""Bounded provider-neutral source ingestion. No live network clients.

The caller supplies explicit local acquisition grants; this does not establish
legal entitlement. Providers and parsers are trusted application code, not
sandboxed plugins. One coordinator per worker; rate limits are worker-local.
"""
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import hashlib
from itertools import islice
import json
import math
from pathlib import Path
import re
import time
from typing import Protocol

from .contracts import SourceVersion, build_source, _utc


class IngestionError(ValueError):
    """Invalid ingestion configuration or source."""


class ProviderError(Exception):
    """Expected permanent provider failure."""


class RetryableProviderError(ProviderError):
    """Expected transient failure; retry within configured bounds."""


def _text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise IngestionError(f"invalid {field}")
    return value


def _provider(value):
    if not isinstance(value, str) or not re.fullmatch(
            r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*", value):
        raise IngestionError("invalid provider name")
    return value


@dataclass(frozen=True)
class Request:
    provider: str
    key: str
    reference: str
    expected_sha256: str | None = None

    def __post_init__(self):
        _provider(self.provider)
        _text(self.key, "source key")
        _text(self.reference, "source reference")
        if self.expected_sha256 is not None and (
                not isinstance(self.expected_sha256, str)
                or not re.fullmatch(r"[0-9a-f]{64}", self.expected_sha256)):
            raise IngestionError("invalid SHA-256 pin")

    @property
    def identity(self):
        return (self.provider, self.key, self.reference)


@dataclass(frozen=True)
class Grant:
    provider: str
    key: str
    reference: str
    approval_ref: str

    def __post_init__(self):
        Request(self.provider, self.key, self.reference)
        _text(self.approval_ref, "approval reference")

    @property
    def identity(self):
        return (self.provider, self.key, self.reference)


@dataclass(frozen=True)
class Payload:
    raw: bytes
    # Optional claimed historical availability, never a claim of independent
    # verification. The recording time is always measured at ingestion.
    available_at: datetime | None = None


class Provider(Protocol):
    name: str
    def fetch(self, request: Request, *, max_bytes: int) -> Payload: ...


class Parser(Protocol):
    version: str
    def parse(self, raw: bytes) -> str: ...


class UTF8Parser:
    version = "utf8-v1"

    def parse(self, raw):
        return raw.decode("utf-8", errors="strict")


class LocalFileProvider:
    """Read explicitly configured local files, not paths from request keys.

    Intended for authorized snapshots (filings, economic observations,
    market records) already acquired by an operator. Not a downloader.
    """
    def __init__(self, name, files):
        self.name = _provider(name)
        self._files = {key: Path(path) for key, path in files.items()}
        for key in self._files:
            _text(key, "configured source key")

    def fetch(self, request, *, max_bytes):
        if request.provider != self.name or request.key not in self._files:
            raise ProviderError("unknown local source")
        path = self._files[request.key]
        try:
            if not path.is_file():
                raise ProviderError("source is not a regular file")
            with path.open("rb") as stream:
                return Payload(stream.read(max_bytes + 1))
        except OSError as exc:
            raise ProviderError("local read failed") from exc


@dataclass(frozen=True)
class Limits:
    max_bytes: int = 4 * 1024 * 1024
    max_text_chars: int = 4 * 1024 * 1024
    max_batch: int = 100
    max_attempts: int = 3
    minimum_interval: float = 0.25
    initial_backoff: float = 0.5
    maximum_backoff: float = 4.0

    def __post_init__(self):
        for value in (self.max_bytes, self.max_text_chars, self.max_batch,
                      self.max_attempts):
            if type(value) is not int or value < 1:
                raise IngestionError("positive integer limit required")
        if self.max_attempts > 20:
            raise IngestionError("at most 20 attempts allowed")
        for value in (self.minimum_interval, self.initial_backoff,
                      self.maximum_backoff):
            if (type(value) not in (int, float) or not math.isfinite(value)
                    or value < 0):
                raise IngestionError("finite nonnegative interval required")
        if self.initial_backoff > self.maximum_backoff:
            raise IngestionError("initial backoff exceeds maximum")


@dataclass(frozen=True)
class Receipt:
    request: Request
    status: str
    attempts: int
    reason: str | None = None
    version_id: str | None = None
    approval_ref: str | None = None
    observed_at: datetime | None = None
    journal_id: int | None = None


class Ingestor:
    """Sequential bounded ingestion with one atomic source write per request.

    The store must support transaction(), source_version() and add_source().
    Expected acquisition/data errors become receipts; unexpected programming
    errors and database faults propagate rather than masquerade as failures.
    Intent is committed before I/O; terminal receipts are durably journaled.
    """
    def __init__(self, store, providers, parser, grants, *, limits=Limits(),
                 clock=lambda: datetime.now(timezone.utc),
                 monotonic=time.monotonic, sleep=time.sleep):
        self.store = store
        self.parser = parser
        _text(parser.version, "parser version")
        self.providers = {}
        for provider in providers:
            name = _provider(provider.name)
            if name in self.providers:
                raise IngestionError("duplicate provider")
            self.providers[name] = provider
        self.grants = {}
        for grant in grants:
            if type(grant) is not Grant or grant.identity in self.grants:
                raise IngestionError("invalid or duplicate grant")
            self.grants[grant.identity] = grant
        if type(limits) is not Limits:
            raise IngestionError("invalid limits")
        self.limits = limits
        self.clock = clock
        self.monotonic = monotonic
        self.sleep = sleep
        self._last_start = {}

    def _pace(self, provider):
        previous = self._last_start.get(provider)
        if previous is not None:
            delay = self.limits.minimum_interval - (self.monotonic() - previous)
            if delay > 0:
                self.sleep(delay)
        self._last_start[provider] = self.monotonic()

    def ingest(self, request):
        if type(request) is not Request:
            raise IngestionError("expected Request")
        grant = self.grants.get(request.identity)
        approval = None if grant is None else grant.approval_ref
        journal_id = self.store.begin_acquisition(request, approval_ref=approval,
                                                  started_at=_utc(self.clock()))

        def finish(receipt):
            self.store.finish_acquisition(
                journal_id, status=receipt.status, attempts=receipt.attempts,
                reason=receipt.reason, version_id=receipt.version_id,
                observed_at=receipt.observed_at, finished_at=_utc(self.clock()))
            return replace(receipt, journal_id=journal_id)

        if grant is None:
            return finish(Receipt(request, "rejected", 0, "acquisition_not_approved"))
        provider = self.providers.get(request.provider)
        if provider is None:
            return finish(Receipt(request, "rejected", 0, "provider_not_registered",
                                  approval_ref=grant.approval_ref))

        def failure(attempts, reason, observed=None):
            return finish(Receipt(request, "failed", attempts, reason,
                                  approval_ref=grant.approval_ref, observed_at=observed))

        for attempt in range(1, self.limits.max_attempts + 1):
            self._pace(request.provider)
            try:
                payload = provider.fetch(request, max_bytes=self.limits.max_bytes)
            except RetryableProviderError:
                if attempt == self.limits.max_attempts:
                    return failure(attempt, "retry_exhausted")
                self.sleep(min(self.limits.maximum_backoff,
                               self.limits.initial_backoff * 2 ** (attempt - 1)))
                continue
            except ProviderError:
                return failure(attempt, "provider_failure")
            break

        observed = _utc(self.clock())
        if type(payload) is not Payload or type(payload.raw) is not bytes:
            return failure(attempt, "invalid_payload", observed)
        raw = payload.raw
        if not raw or len(raw) > self.limits.max_bytes:
            return failure(attempt, "payload_size", observed)
        if (request.expected_sha256 is not None
                and hashlib.sha256(raw).hexdigest() != request.expected_sha256):
            return failure(attempt, "digest_mismatch", observed)
        try:
            available = observed if payload.available_at is None else _utc(payload.available_at)
            text = self.parser.parse(raw)
            if not isinstance(text, str) or len(text) > self.limits.max_text_chars:
                return failure(attempt, "text_size_or_type", observed)
            recorded = _utc(self.clock())
            if recorded < observed:
                return failure(attempt, "clock_regression", observed)
            args = dict(source_id=json.dumps([request.provider, request.key],
                                             ensure_ascii=False, separators=(",", ":")),
                        reference=request.reference, raw=raw, text=text,
                        parser_version=self.parser.version, available_at=available,
                        recorded_at=recorded)
            candidate = build_source(**args)
        except (ValueError, UnicodeError):
            return failure(attempt, "invalid_source_or_text", observed)

        with self.store.transaction():
            existing = self.store.source_version(candidate.version_id)
            if existing is None:
                stored = self.store.add_source(**args)
                status = "stored"
            else:
                # Same bytes/parser are a duplicate observation, not a new
                # historical source. Never rewrite first-recorded timestamps.
                if (existing.reference != candidate.reference
                        or existing.recorded_at > candidate.recorded_at
                        or existing.raw != candidate.raw or existing.text != candidate.text):
                    return failure(attempt, "source_conflict", observed)
                stored = existing
                status = "duplicate"
            return finish(Receipt(request, status, attempt, version_id=stored.version_id,
                                  approval_ref=grant.approval_ref, observed_at=observed))

    def ingest_batch(self, requests):
        batch = tuple(islice(requests, self.limits.max_batch + 1))
        if len(batch) > self.limits.max_batch:
            raise IngestionError("batch exceeds limit")
        if any(type(request) is not Request for request in batch):
            raise IngestionError("batch contains invalid request")
        return tuple(self.ingest(request) for request in batch)
