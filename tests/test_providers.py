from pathlib import Path

import pytest

from mental_wellness_sop.providers import (
    MissingApiKeyError,
    MockProvider,
    create_provider,
)


def test_mock_provider_is_deterministic_without_network_or_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_MODEL", raising=False)

    provider = MockProvider()
    first = provider.generate_json(
        "Draft a synthetic crisis-response chapter.",
        system_prompt="Return JSON.",
    )
    second = provider.generate_json(
        "Draft a synthetic crisis-response chapter.",
        system_prompt="Return JSON.",
    )

    assert first == second
    assert first["provider"] == "mock"
    assert first["request_digest"] == second["request_digest"]


def test_groq_provider_requires_api_key(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setenv("GROQ_MODEL", "test-model")

    with pytest.raises(MissingApiKeyError, match="GROQ_API_KEY"):
        create_provider("groq", env_path=tmp_path / "missing.env")

