"""LLM access behind a provider-neutral interface (ADR 002).

Every call goes through `LLMClient.structured`, which runs the anonymization safety check
(`assert_clean`) before anything leaves the server. Usage is logged without any content.
"""

import logging
import os
import time
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

import anthropic
from pydantic import BaseModel, ValidationError

from carta_clara.anonymize import assert_clean
from carta_clara.logs import log_event

logger = logging.getLogger(__name__)


class ModelTier(StrEnum):
    """Which task the call serves; each tier maps to its own model."""

    CLASSIFY = "classify"
    EXTRACT = "extract"


class LLMError(Exception):
    """The model returned no usable structured output (refusal, truncation, invalid output).

    The message never contains letter text or model output, so it can be logged.
    """


class LLMClient(Protocol):
    """Asks a model for structured output validated against a Pydantic model."""

    def structured[T: BaseModel](
        self, *, prompt: str, text: str, schema: type[T], tier: ModelTier
    ) -> T:
        """Return `schema` filled from `text` (already anonymized) following `prompt`.

        Raises `PiiLeakDetected` before any external call if identifiers remain, and
        `LLMError` when the model gives no usable answer.
        """
        ...

    def model_for(self, tier: ModelTier) -> str:
        """Model id used for `tier` (recorded in the pipeline trace)."""
        ...


# --- Anthropic ------------------------------------------------------------------------------


@dataclass(frozen=True)
class _TierConfig:
    env_var: str
    default_model: str
    effort: str
    max_tokens: int


_TIERS: dict[ModelTier, _TierConfig] = {
    ModelTier.CLASSIFY: _TierConfig(
        env_var="CARTA_CLARA_MODEL_CLASSIFY",
        default_model="claude-haiku-5-5",
        effort="low",
        max_tokens=4_000,
    ),
    ModelTier.EXTRACT: _TierConfig(
        env_var="CARTA_CLARA_MODEL_EXTRACT",
        default_model="claude-sonnet-5-5",
        effort="medium",
        max_tokens=16_000,
    ),
}


@dataclass(frozen=True)
class LLMUsage:
    """Metrics of one model call: tokens and latency, never content (used by the evals).

    As in the API, `input_tokens` excludes the tokens written to or read from the cache.
    """

    tier: ModelTier
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0


class AnthropicClient:
    """`LLMClient` backed by Claude (official SDK, structured outputs).

    Sampling temperature is not sent: current models reject it (ADR 007). Variability is
    bounded by the closed output schema and the `effort` level of each tier. Retries and
    timeouts are handled by the SDK; `timeout` and `max_retries` only apply when no
    `sdk_client` is injected. `models` overrides the model of a tier (otherwise its
    environment variable or the default). The system prompt is marked for caching (5 minutes);
    the letter goes in the user message, outside the marked block. Each call's
    tokens and latency are appended to `usage` (no content), so the evals can compute cost.
    """

    def __init__(
        self,
        sdk_client: anthropic.Anthropic | None = None,
        *,
        timeout: float = 60.0,
        max_retries: int = 2,
        models: Mapping[ModelTier, str] | None = None,
    ) -> None:
        self._sdk = sdk_client or anthropic.Anthropic(timeout=timeout, max_retries=max_retries)
        overrides = dict(models or {})
        self._models = {
            tier: overrides.get(tier) or os.environ.get(config.env_var) or config.default_model
            for tier, config in _TIERS.items()
        }
        self.usage: list[LLMUsage] = []

    def model_for(self, tier: ModelTier) -> str:
        """Model id used for `tier` (from `models`, its environment variable or the default)."""
        return self._models[tier]

    def structured[T: BaseModel](
        self, *, prompt: str, text: str, schema: type[T], tier: ModelTier
    ) -> T:
        assert_clean(prompt)
        assert_clean(text)

        config = _TIERS[tier]
        model = self._models[tier]
        started = time.perf_counter()
        try:
            response = self._sdk.messages.parse(
                model=model,
                max_tokens=config.max_tokens,
                system=[{"type": "text", "text": prompt, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": text}],
                output_format=schema,
                output_config={"effort": config.effort},
            )
        except ValidationError:
            # The validation error quotes the model output: drop it (`from None`).
            raise LLMError(
                f"Output does not match the schema ({tier}, {schema.__name__})"
            ) from None
        except anthropic.APIError as exc:
            # Network, timeout or API error after the SDK's retries. Only the class name is
            # kept: the SDK message may echo the request.
            raise LLMError(
                f"API call failed: {type(exc).__name__} ({tier}, {schema.__name__})"
            ) from None
        latency_ms = round((time.perf_counter() - started) * 1000)
        usage = LLMUsage(
            tier=tier,
            model=model,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            latency_ms=latency_ms,
            cache_creation_input_tokens=response.usage.cache_creation_input_tokens or 0,
            cache_read_input_tokens=response.usage.cache_read_input_tokens or 0,
        )
        _log_usage(usage, schema, response.stop_reason)
        self.usage.append(usage)

        if response.stop_reason == "refusal":
            raise LLMError(f"Model refused the request ({tier}, {schema.__name__})")
        if response.stop_reason == "max_tokens":
            raise LLMError(f"Output truncated at max_tokens ({tier}, {schema.__name__})")
        parsed = response.parsed_output
        if not isinstance(parsed, schema):
            raise LLMError(f"No valid structured output ({tier}, {schema.__name__})")
        return parsed


def _log_usage(usage: LLMUsage, schema: type[BaseModel], stop_reason: str | None) -> None:
    """Log metrics only: never the prompt, the letter or the model output."""
    log_event(
        logger,
        "llm_call",
        tier=usage.tier.value,
        model=usage.model,
        schema=schema.__name__,
        input_tokens=usage.input_tokens,
        cache_creation_input_tokens=usage.cache_creation_input_tokens,
        cache_read_input_tokens=usage.cache_read_input_tokens,
        output_tokens=usage.output_tokens,
        latency_ms=usage.latency_ms,
        stop_reason=stop_reason,
    )


# --- Fake for tests -------------------------------------------------------------------------


@dataclass(frozen=True)
class FakeCall:
    """What a `FakeLLMClient` was asked (no letter text is kept)."""

    tier: ModelTier
    schema: type[BaseModel]
    text_length: int


class FakeLLMClient:
    """`LLMClient` returning fixed responses per schema; never touches the network.

    Runs the same `assert_clean` check as the real client, so pipeline tests see the
    same behavior. Build one per test case with that case's responses. With `error`, every
    call raises it after the safety check (to simulate a failing model).
    """

    def __init__(
        self,
        responses: Mapping[type[BaseModel], BaseModel],
        *,
        error: Exception | None = None,
    ) -> None:
        self._responses = dict(responses)
        self._error = error
        self.calls: list[FakeCall] = []

    def model_for(self, tier: ModelTier) -> str:
        return f"fake-{tier.value}"

    def structured[T: BaseModel](
        self, *, prompt: str, text: str, schema: type[T], tier: ModelTier
    ) -> T:
        assert_clean(prompt)
        assert_clean(text)
        self.calls.append(FakeCall(tier=tier, schema=schema, text_length=len(text)))
        if self._error is not None:
            raise self._error
        response = self._responses.get(schema)
        if response is None:
            raise LookupError(f"FakeLLMClient has no response for {schema.__name__}")
        if not isinstance(response, schema):
            raise TypeError(f"Fake response for {schema.__name__} has the wrong type")
        return response
