"""Tests for the LLM client layer. None of them calls the real API."""

import json
import logging
from dataclasses import dataclass, field
from typing import Any

import anthropic
import httpx
import pytest
from pydantic import ValidationError

from carta_clara.anonymize import PiiLeakDetected
from carta_clara.llm import AnthropicClient, FakeLLMClient, LLMError, ModelTier
from carta_clara.schemas import Classification, DocumentType

PROMPT = "Clasifica la carta."
CLEAN_TEXT = (
    "[NOMBRE_1]: multa de 200 euros por exceso de velocidad con el vehículo [MATRICULA_1]. "
    "Plazo de veinte días naturales."
)
TEXT_WITH_DNI = "El titular con DNI 12345678Z debe pagar la multa."
SECRET_OUTPUT = "Ayuntamiento de Pruebasvilla"

CLASSIFICATION = Classification(
    supported=True,
    document_type=DocumentType.COMPLAINT,
    issuer=SECRET_OUTPUT,
    confidence=0.9,
)


# --- Fake SDK ------------------------------------------------------------------------------


@dataclass
class _Usage:
    input_tokens: int = 120
    output_tokens: int = 30
    cache_creation_input_tokens: int | None = None
    cache_read_input_tokens: int | None = None


@dataclass
class _Response:
    parsed_output: Any
    stop_reason: str = "end_turn"
    usage: _Usage = field(default_factory=_Usage)


class _FakeMessages:
    def __init__(self, response: _Response | Exception) -> None:
        self.response = response
        self.calls: list[dict[str, Any]] = []

    def parse(self, **kwargs: Any) -> _Response:
        self.calls.append(kwargs)
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


class _FakeSdk:
    def __init__(self, response: _Response | Exception) -> None:
        self.messages = _FakeMessages(response)


def _client(response: _Response | Exception) -> tuple[AnthropicClient, _FakeSdk]:
    sdk = _FakeSdk(response)
    return AnthropicClient(sdk_client=sdk), sdk  # type: ignore[arg-type]


# --- FakeLLMClient --------------------------------------------------------------------------


def test_fake_returns_fixed_response_and_records_call() -> None:
    fake = FakeLLMClient({Classification: CLASSIFICATION})

    result = fake.structured(
        prompt=PROMPT, text=CLEAN_TEXT, schema=Classification, tier=ModelTier.CLASSIFY
    )

    assert result == CLASSIFICATION
    assert len(fake.calls) == 1
    call = fake.calls[0]
    assert (call.tier, call.schema, call.text_length) == (
        ModelTier.CLASSIFY,
        Classification,
        len(CLEAN_TEXT),
    )


def test_fake_without_response_for_schema_fails_clearly() -> None:
    fake = FakeLLMClient({})

    with pytest.raises(LookupError, match="Classification"):
        fake.structured(
            prompt=PROMPT, text=CLEAN_TEXT, schema=Classification, tier=ModelTier.CLASSIFY
        )


def test_fake_rejects_text_with_dni() -> None:
    fake = FakeLLMClient({Classification: CLASSIFICATION})

    with pytest.raises(PiiLeakDetected):
        fake.structured(
            prompt=PROMPT, text=TEXT_WITH_DNI, schema=Classification, tier=ModelTier.CLASSIFY
        )
    assert fake.calls == []


# --- AnthropicClient ------------------------------------------------------------------------


def test_anthropic_client_rejects_dni_without_calling_api() -> None:
    client, sdk = _client(_Response(parsed_output=CLASSIFICATION))

    with pytest.raises(PiiLeakDetected):
        client.structured(
            prompt=PROMPT, text=TEXT_WITH_DNI, schema=Classification, tier=ModelTier.CLASSIFY
        )
    assert sdk.messages.calls == []


def test_anthropic_client_rejects_dni_in_prompt_without_calling_api() -> None:
    client, sdk = _client(_Response(parsed_output=CLASSIFICATION))

    with pytest.raises(PiiLeakDetected):
        client.structured(
            prompt=TEXT_WITH_DNI, text=CLEAN_TEXT, schema=Classification, tier=ModelTier.CLASSIFY
        )
    assert sdk.messages.calls == []


def test_anthropic_client_sends_structured_request() -> None:
    client, sdk = _client(_Response(parsed_output=CLASSIFICATION))

    result = client.structured(
        prompt=PROMPT, text=CLEAN_TEXT, schema=Classification, tier=ModelTier.CLASSIFY
    )

    assert result == CLASSIFICATION
    (call,) = sdk.messages.calls
    assert call["model"] == "claude-haiku-5-5"
    # Only the system prompt is marked for caching; the letter stays outside that block.
    assert call["system"] == [
        {"type": "text", "text": PROMPT, "cache_control": {"type": "ephemeral"}}
    ]
    assert call["messages"] == [{"role": "user", "content": CLEAN_TEXT}]
    assert call["output_format"] is Classification
    assert call["output_config"] == {"effort": "low"}
    assert "temperature" not in call


@pytest.mark.parametrize(
    ("tier", "env_var", "default"),
    [
        (ModelTier.CLASSIFY, "CARTA_CLARA_MODEL_CLASSIFY", "claude-haiku-5-5"),
        (ModelTier.EXTRACT, "CARTA_CLARA_MODEL_EXTRACT", "claude-sonnet-5-5"),
    ],
)
def test_models_configurable_by_environment(
    monkeypatch: pytest.MonkeyPatch, tier: ModelTier, env_var: str, default: str
) -> None:
    monkeypatch.delenv(env_var, raising=False)
    assert _client(_Response(parsed_output=None))[0].model_for(tier) == default

    monkeypatch.setenv(env_var, "otro-modelo")
    client, sdk = _client(_Response(parsed_output=CLASSIFICATION))
    client.structured(prompt=PROMPT, text=CLEAN_TEXT, schema=Classification, tier=tier)
    assert sdk.messages.calls[0]["model"] == "otro-modelo"


@pytest.mark.parametrize(
    "response",
    [
        _Response(parsed_output=None, stop_reason="refusal"),
        _Response(parsed_output=None, stop_reason="max_tokens"),
        _Response(parsed_output=None),
    ],
    ids=["refusal", "max_tokens", "no_output"],
)
def test_anthropic_client_raises_without_usable_output(response: _Response) -> None:
    client, _ = _client(response)

    with pytest.raises(LLMError):
        client.structured(
            prompt=PROMPT, text=CLEAN_TEXT, schema=Classification, tier=ModelTier.CLASSIFY
        )


def test_schema_mismatch_raises_llm_error_without_model_output() -> None:
    try:
        Classification.model_validate_json(f'{{"supported": "{SECRET_OUTPUT}"}}')
    except ValidationError as error:
        validation_error = error
    client, _ = _client(validation_error)

    with pytest.raises(LLMError) as excinfo:
        client.structured(
            prompt=PROMPT, text=CLEAN_TEXT, schema=Classification, tier=ModelTier.CLASSIFY
        )
    assert SECRET_OUTPUT not in str(excinfo.value)
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__suppress_context__


def test_api_error_raises_llm_error_without_content() -> None:
    request = httpx.Request("POST", "http://127.0.0.1:9/v1/messages")
    client, _ = _client(anthropic.APIConnectionError(message=SECRET_OUTPUT, request=request))

    with pytest.raises(LLMError, match="APIConnectionError") as excinfo:
        client.structured(
            prompt=PROMPT, text=CLEAN_TEXT, schema=Classification, tier=ModelTier.CLASSIFY
        )
    assert SECRET_OUTPUT not in str(excinfo.value)
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__suppress_context__


def test_fake_model_for_names_the_tier() -> None:
    fake = FakeLLMClient({})

    assert fake.model_for(ModelTier.CLASSIFY) == "fake-classify"
    assert fake.model_for(ModelTier.EXTRACT) == "fake-extract"


def test_fake_error_is_raised_after_safety_check() -> None:
    fake = FakeLLMClient({Classification: CLASSIFICATION}, error=LLMError("boom"))

    with pytest.raises(LLMError, match="boom"):
        fake.structured(
            prompt=PROMPT, text=CLEAN_TEXT, schema=Classification, tier=ModelTier.CLASSIFY
        )
    with pytest.raises(PiiLeakDetected):
        fake.structured(
            prompt=PROMPT, text=TEXT_WITH_DNI, schema=Classification, tier=ModelTier.CLASSIFY
        )


def test_usage_is_logged_without_content(caplog: pytest.LogCaptureFixture) -> None:
    client, _ = _client(_Response(parsed_output=CLASSIFICATION))

    with caplog.at_level(logging.INFO, logger="carta_clara.llm"):
        client.structured(
            prompt=PROMPT, text=CLEAN_TEXT, schema=Classification, tier=ModelTier.CLASSIFY
        )

    log = caplog.text
    event = json.loads(caplog.records[0].getMessage())
    assert event["event"] == "llm_call"
    assert (event["input_tokens"], event["output_tokens"]) == (120, 30)
    assert "latency_ms" in event
    assert "multa" not in log
    assert PROMPT not in log
    assert SECRET_OUTPUT not in log


def test_default_sdk_client_never_reaches_real_api(monkeypatch: pytest.MonkeyPatch) -> None:
    """Guard from conftest: even with a key, the real SDK only reaches an unroutable address."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-not-a-real-key")
    client = AnthropicClient(max_retries=0, timeout=2.0)

    # Connection errors (`APIConnectionError` or its subclass `APITimeoutError`) arrive as
    # `LLMError`.
    with pytest.raises(LLMError, match=r"API call failed: API(Connection|Timeout)Error"):
        client.structured(
            prompt=PROMPT, text=CLEAN_TEXT, schema=Classification, tier=ModelTier.CLASSIFY
        )


def test_models_override_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CARTA_CLARA_MODEL_EXTRACT", "modelo-entorno")
    sdk = _FakeSdk(_Response(parsed_output=CLASSIFICATION))
    client = AnthropicClient(
        sdk_client=sdk,  # type: ignore[arg-type]
        models={ModelTier.EXTRACT: "modelo-cli"},
    )

    assert client.model_for(ModelTier.EXTRACT) == "modelo-cli"
    assert client.model_for(ModelTier.CLASSIFY) == "claude-haiku-5-5"


def test_usage_is_recorded_per_call_without_content() -> None:
    client, _ = _client(_Response(parsed_output=CLASSIFICATION))

    client.structured(
        prompt=PROMPT, text=CLEAN_TEXT, schema=Classification, tier=ModelTier.CLASSIFY
    )

    [usage] = client.usage
    assert usage.tier is ModelTier.CLASSIFY
    assert usage.model == "claude-haiku-5-5"
    assert (usage.input_tokens, usage.output_tokens) == (120, 30)
    assert usage.latency_ms >= 0
    assert (usage.cache_creation_input_tokens, usage.cache_read_input_tokens) == (0, 0)
    assert set(vars(usage)) == {
        "tier",
        "model",
        "input_tokens",
        "output_tokens",
        "latency_ms",
        "cache_creation_input_tokens",
        "cache_read_input_tokens",
    }


def test_cache_tokens_are_recorded_and_logged(caplog: pytest.LogCaptureFixture) -> None:
    tokens = _Usage(cache_creation_input_tokens=700, cache_read_input_tokens=5000)
    client, _ = _client(_Response(parsed_output=CLASSIFICATION, usage=tokens))

    with caplog.at_level(logging.INFO, logger="carta_clara.llm"):
        client.structured(
            prompt=PROMPT, text=CLEAN_TEXT, schema=Classification, tier=ModelTier.CLASSIFY
        )

    [usage] = client.usage
    assert (usage.cache_creation_input_tokens, usage.cache_read_input_tokens) == (700, 5000)
    event = json.loads(caplog.records[0].getMessage())
    assert event["cache_creation_input_tokens"] == 700
    assert event["cache_read_input_tokens"] == 5000
