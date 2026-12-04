"""Shared pytest configuration."""

import pytest


@pytest.fixture(autouse=True)
def _no_real_llm_api(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make sure no test can reach the real LLM API, even by mistake.

    Credentials are removed and the SDK base URL points to an unroutable address, so a test
    that forgets to inject a fake SDK client fails instead of spending money.
    """
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:9")
