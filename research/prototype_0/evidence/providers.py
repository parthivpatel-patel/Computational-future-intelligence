"""LLM provider adapters: Claude (Anthropic), OpenAI and Gemini (Google).

Each adapter sends one system prompt and one user message with a JSON schema
for structured output, and returns a :class:`Completion` in a common shape.
SDK-specific stop reasons and exceptions are mapped here so that
``evidence.llm`` never depends on a particular SDK:

- ``Completion.stop`` is ``"ok"``, ``"refusal"`` or ``"max_tokens"``; anything
  but ``"ok"`` is recorded and the chunk skipped.
- :class:`ProviderError` with ``fatal=True`` (bad key, unknown model, invalid
  request parameters) stops the run; other request failures skip the chunk.

API keys come from the environment, which ``extract_evidence.py`` fills from
``.env``. The SDKs are imported only when their provider is selected.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

MAX_OUTPUT_TOKENS = 16000
# Default model per provider; override with --model or <PROVIDER>_MODEL in .env.
DEFAULT_MODELS = {"claude": "claude-opus-5-5", "openai": "gpt-5", "gemini": "gemini-2.5-pro"}
MODEL_ENV = {"claude": "ANTHROPIC_MODEL", "openai": "OPENAI_MODEL", "gemini": "GEMINI_MODEL"}
KEY_ENV = {"claude": ("ANTHROPIC_API_KEY",), "openai": ("OPENAI_API_KEY",), "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY")}
NAMES = {"claude": "Anthropic", "openai": "OpenAI", "gemini": "Google"}
PROVIDERS = tuple(DEFAULT_MODELS)


@dataclass
class Completion:
    text: str
    input_tokens: int
    output_tokens: int
    stop: str
    detail: str = ""


class ProviderError(Exception):
    def __init__(self, message: str, fatal: bool = False) -> None:
        super().__init__(message)
        self.fatal = fatal


def resolve_model(provider: str, model: str | None = None) -> str:
    return model or os.environ.get(MODEL_ENV[provider]) or DEFAULT_MODELS[provider]


def api_key(provider: str) -> str:
    for name in KEY_ENV[provider]:
        if os.environ.get(name):
            return os.environ[name]
    raise ValueError(f"Set {' or '.join(KEY_ENV[provider])} in .env or the environment to use --provider {provider}")


class ClaudeProvider:
    name = "claude"

    def __init__(self, model: str, client: Any = None) -> None:
        self.model = model
        if client is None:
            key = api_key(self.name)
            import anthropic
            client = anthropic.Anthropic(api_key=key)
        self.client = client

    def complete(self, system: str, content: str, schema: dict[str, Any], effort: str) -> Completion:
        try:
            import anthropic
        except ImportError:  # offline tests pass a fake client
            anthropic = None
        fatal = (anthropic.AuthenticationError, anthropic.PermissionDeniedError, anthropic.NotFoundError) if anthropic else ()
        status_error = anthropic.APIStatusError if anthropic else ()
        connection_error = anthropic.APIConnectionError if anthropic else ()
        try:
            response = self.client.beta.messages.create(
                model=self.model,
                max_tokens=MAX_OUTPUT_TOKENS,
                # On a safety decline the API re-runs the request on a fallback model.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
                system=system,
                messages=[{"role": "user", "content": content}],
            )
        except fatal as exc:
            raise ProviderError(f"HTTP {exc.status_code}: {exc.message}", fatal=True) from exc
        except status_error as exc:
            raise ProviderError(f"HTTP {exc.status_code}: {exc.message}") from exc
        except connection_error as exc:
            raise ProviderError(f"connection error: {exc}") from exc
        stop = {"refusal": "refusal", "max_tokens": "max_tokens"}.get(response.stop_reason, "ok")
        return Completion(
            text=next((block.text for block in response.content if block.type == "text"), ""),
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            stop=stop,
            detail=f"stop_reason={response.stop_reason}",
        )


class OpenAIProvider:
    """OpenAI Responses API with strict JSON-schema output."""

    name = "openai"
    # OpenAI reasoning effort has no levels above "high".
    EFFORT = {"low": "low", "medium": "medium", "high": "high", "xhigh": "high", "max": "high"}

    def __init__(self, model: str, client: Any = None) -> None:
        self.model = model
        if client is None:
            key = api_key(self.name)
            import openai
            client = openai.OpenAI(api_key=key)
        self.client = client

    def complete(self, system: str, content: str, schema: dict[str, Any], effort: str) -> Completion:
        try:
            import openai
        except ImportError:
            openai = None
        # A 400 is a configuration problem (e.g. reasoning effort on a non-reasoning
        # model) that would repeat for every chunk, so it stops the run.
        fatal = (openai.AuthenticationError, openai.PermissionDeniedError, openai.NotFoundError,
                 openai.BadRequestError) if openai else ()
        status_error = openai.APIStatusError if openai else ()
        connection_error = openai.APIConnectionError if openai else ()
        try:
            response = self.client.responses.create(
                model=self.model,
                instructions=system,
                input=content,
                max_output_tokens=MAX_OUTPUT_TOKENS,
                reasoning={"effort": self.EFFORT[effort]},
                text={"format": {"type": "json_schema", "name": "evidence_claims", "schema": schema, "strict": True}},
                # Do not retain source excerpts on the provider side for later retrieval.
                store=False,
            )
        except fatal as exc:
            raise ProviderError(f"HTTP {exc.status_code}: {exc.message}", fatal=True) from exc
        except status_error as exc:
            raise ProviderError(f"HTTP {exc.status_code}: {exc.message}") from exc
        except connection_error as exc:
            raise ProviderError(f"connection error: {exc}") from exc

        refused = any(
            getattr(part, "type", None) == "refusal"
            for item in response.output if getattr(item, "type", None) == "message"
            for part in item.content
        )
        stop, detail = "ok", f"status={response.status}"
        if refused:
            stop = "refusal"
        elif response.status == "incomplete":
            reason = getattr(response.incomplete_details, "reason", None)
            stop = "max_tokens" if reason == "max_output_tokens" else "refusal"
            detail += f" reason={reason}"
        return Completion(
            text=response.output_text or "",
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            stop=stop,
            detail=detail,
        )


class GeminiProvider:
    """Google Gen AI SDK (google-genai) with JSON-schema output.

    ``effort`` is not mapped: Gemini thinking controls differ between model
    generations, so the model's default thinking is used. Thinking tokens are
    billed as output and are counted in ``output_tokens``.
    """

    name = "gemini"
    BLOCKED = {"SAFETY", "RECITATION", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "IMAGE_SAFETY"}

    def __init__(self, model: str, client: Any = None) -> None:
        self.model = model
        if client is None:
            key = api_key(self.name)
            from google import genai
            client = genai.Client(api_key=key)
        self.client = client

    def complete(self, system: str, content: str, schema: dict[str, Any], effort: str) -> Completion:
        try:
            from google.genai import errors
            import httpx
            api_error, connection_error = errors.APIError, httpx.TransportError
        except ImportError:
            api_error = connection_error = ()
        try:
            response = self.client.models.generate_content(
                model=self.model,
                contents=content,
                config={
                    "system_instruction": system,
                    "response_mime_type": "application/json",
                    "response_json_schema": schema,
                    "max_output_tokens": MAX_OUTPUT_TOKENS,
                },
            )
        except api_error as exc:
            # Gemini reports an invalid API key as 400, so 400 is fatal here too.
            raise ProviderError(f"HTTP {exc.code}: {exc.message}", fatal=exc.code in {400, 401, 403, 404}) from exc
        except connection_error as exc:
            raise ProviderError(f"connection error: {exc}") from exc

        usage = response.usage_metadata
        input_tokens = getattr(usage, "prompt_token_count", None) or 0
        output_tokens = (getattr(usage, "candidates_token_count", None) or 0) + (getattr(usage, "thoughts_token_count", None) or 0)
        if not response.candidates:
            block = getattr(response.prompt_feedback, "block_reason", None)
            return Completion("", input_tokens, output_tokens, "refusal", f"block_reason={getattr(block, 'name', block)}")
        reason = response.candidates[0].finish_reason
        reason = getattr(reason, "name", None) or str(reason)
        stop = "max_tokens" if reason == "MAX_TOKENS" else "refusal" if reason in self.BLOCKED else "ok"
        message = response.candidates[0].content
        parts = (message.parts if message else None) or []
        text = "".join(part.text or "" for part in parts if not getattr(part, "thought", False)) if stop == "ok" else ""
        return Completion(text, input_tokens, output_tokens, stop, f"finish_reason={reason}")


ADAPTERS = {"claude": ClaudeProvider, "openai": OpenAIProvider, "gemini": GeminiProvider}


def create(provider: str, model: str | None = None, client: Any = None) -> Any:
    if provider not in ADAPTERS:
        raise ValueError(f"Unknown provider {provider!r}; choose one of {', '.join(PROVIDERS)}")
    return ADAPTERS[provider](resolve_model(provider, model), client)
