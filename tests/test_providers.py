import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from mental_wellness_sop.providers import (
    GroqProvider,
    MissingApiKeyError,
    MockProvider,
    create_provider,
)


class _FakeGroqClient:
    def __init__(self, responses: list[httpx.Response]) -> None:
        self.responses = responses
        self.payloads: list[dict[str, Any]] = []

    def post(
        self,
        endpoint: str,
        *,
        json: dict[str, Any],
        headers: dict[str, str],
        timeout: float,
    ) -> httpx.Response:
        del endpoint, headers, timeout
        self.payloads.append(json)
        return self.responses.pop(0)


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


def test_mock_provider_drafter_reads_fixture() -> None:
    provider = MockProvider()

    response = provider.generate_json(
        "CHAPTER_NUMBER: 1\nCHAPTER_TITLE: Purpose",
        system_prompt="You are the Drafter.",
    )

    assert response["markdown"].startswith("# Purpose, scope, and definitions")
    assert len(response["claims"]) == 3
    assert all(
        claim["claim_text"] in response["markdown"]
        for claim in response["claims"]
    )


def test_mock_provider_uses_campus_config(tmp_path: Path) -> None:
    config_path = tmp_path / "campus.json"
    config_path.write_text(
        Path("config/campus.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    response = MockProvider(config_path=config_path).generate_json(
        "CHAPTER_NUMBER: 3\nCHAPTER_TITLE: Roles",
        system_prompt="You are the Drafter.",
    )

    assert (
        "SYNTHETIC Campus Emergency Desk, extension 0000 "
        "(fictional, do not dial)"
    ) in response["markdown"]
    assert "SYNTHETIC Student Well-being Lead (Primary)" in response["markdown"]
    assert "[NAME / TITLE]" not in response["markdown"]
    assert "CAMPUS EMERGENCY CONTACT: CAMPUS EMERGENCY CONTACT:" not in response[
        "markdown"
    ]


def test_mock_draft_fixture_does_not_use_amit_47ii() -> None:
    provider = MockProvider()

    all_claims = []
    for chapter in range(1, 12):
        response = provider.generate_json(
            f"CHAPTER_NUMBER: {chapter}\nCHAPTER_TITLE: Test",
            system_prompt="You are the Drafter.",
        )
        all_claims.extend(response["claims"])

    assert all(
        "47(ii)" not in (claim.get("provision_page_paragraph") or "")
        for claim in all_claims
    )


def test_groq_provider_requires_api_key(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setenv("GROQ_MODEL", "test-model")

    with pytest.raises(MissingApiKeyError, match="GROQ_API_KEY"):
        create_provider("groq", env_path=tmp_path / "missing.env")


def test_groq_provider_respects_retry_after_and_caps_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = httpx.Request("POST", GroqProvider.endpoint)
    responses = [
        httpx.Response(429, headers={"Retry-After": "7"}, request=request),
        httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": json.dumps({"source_ids": []})}}
                ]
            },
            request=request,
        ),
    ]
    client = _FakeGroqClient(responses)
    sleeps: list[float] = []
    monkeypatch.setattr("mental_wellness_sop.providers.time.sleep", sleeps.append)

    provider = GroqProvider(
        api_key="test-key",
        model="test-model",
        max_retries=1,
        request_interval_seconds=0,
        client=client,
    )

    assert provider.generate_json("test") == {"source_ids": []}
    assert sleeps == [7]
    assert client.payloads[0]["max_tokens"] == 4096


def test_groq_provider_spaces_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = httpx.Request("POST", GroqProvider.endpoint)
    responses = [
        httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": json.dumps({"source_ids": []})}}
                ]
            },
            request=request,
        ),
        httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": json.dumps({"source_ids": []})}}
                ]
            },
            request=request,
        ),
    ]
    client = _FakeGroqClient(responses)
    monotonic_values = iter([100.0, 100.5, 101.0])
    sleeps: list[float] = []
    monkeypatch.setattr(
        "mental_wellness_sop.providers.time.monotonic",
        lambda: next(monotonic_values),
    )
    monkeypatch.setattr("mental_wellness_sop.providers.time.sleep", sleeps.append)

    provider = GroqProvider(
        api_key="test-key",
        model="test-model",
        request_interval_seconds=1,
        client=client,
    )

    provider.generate_json("first")
    provider.generate_json("second")

    assert sleeps == [0.5]

