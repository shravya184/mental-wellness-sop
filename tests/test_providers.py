import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from mental_wellness_sop.providers import (
    GroqProvider,
    MissingApiKeyError,
    MockProvider,
    ProviderError,
    ProviderResponseError,
    create_provider,
)
from mental_wellness_sop.scenario_registry import assess_scenario_risk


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


def test_mock_drafter_adapts_to_distinct_custom_scenarios() -> None:
    provider = MockProvider()

    def draft_for(
        scenario_text: str,
        chapter_number: str = "4",
    ) -> dict[str, Any]:
        risk = assess_scenario_risk(scenario_text)
        context = json.dumps(
            {
                "scenario_text": scenario_text,
                "risk_assessment": risk.model_dump(mode="json"),
            },
            ensure_ascii=False,
        )
        return provider.generate_json(
            f"CHAPTER_NUMBER: {chapter_number}\n"
            "CHAPTER_TITLE: Recognising warning signs\n"
            f"SCENARIO_CONTEXT_JSON: {context}",
            system_prompt="You are the Drafter.",
        )

    exam_scenario = (
        "A fictional student is anxious about upcoming examinations and has trouble sleeping."
    )
    exam_draft = draft_for(exam_scenario)
    repeated_exam_draft = draft_for(exam_scenario)
    exam_action_plan = draft_for(exam_scenario, "6")["action_plan"]
    repeated_exam_action_plan = draft_for(exam_scenario, "6")["action_plan"]
    grief_draft = draft_for(
        "A fictional student is grieving a recent loss and has become socially isolated."
    )
    grief_action_plan = draft_for(
        "A fictional student is grieving a recent loss and has become socially isolated.",
        "6",
    )["action_plan"]

    assert exam_draft == repeated_exam_draft
    assert "academic pressure" in exam_draft["markdown"]
    assert "grief or loss" in grief_draft["markdown"]
    assert exam_draft["markdown"] != grief_draft["markdown"]
    assert exam_draft["demonstration_output"] is True
    assert exam_action_plan == repeated_exam_action_plan
    assert exam_action_plan != grief_action_plan
    assert all(
        step["precautions"] and step["next_responsible_role"] and step["inform_roles"]
        for step in exam_action_plan
    )


def test_mock_workflow_changes_across_seven_scenario_types() -> None:
    provider = MockProvider()
    scenarios = [
        "A fictional student has academic exam stress and trouble sleeping, with no immediate danger.",
        "A fictional student reports bullying and harassment, with no immediate danger.",
        "A fictional student has panic symptoms during class, with no immediate danger.",
        "A fictional student is experiencing family pressure and emotional distress.",
        "A fictional student shows self-harm warning signs but reports no recent attempt.",
        "A fictional student reports suicidal thoughts but no immediate danger.",
        "A fictional student says they cannot stay safe and face immediate suicide risk.",
    ]

    workflows = []
    for scenario_text in scenarios:
        risk = assess_scenario_risk(scenario_text)
        context = json.dumps(
            {
                "scenario_text": scenario_text,
                "risk_assessment": risk.model_dump(mode="json"),
            },
            ensure_ascii=False,
        )
        response = provider.generate_json(
            "CHAPTER_NUMBER: 6\n"
            "CHAPTER_TITLE: Immediate response\n"
            f"SCENARIO_CONTEXT_JSON: {context}",
            system_prompt="You are the Drafter.",
        )
        workflow = response["scenario_workflow"]
        assert workflow["scenario"] == scenario_text
        assert workflow["identified_concern"]
        assert workflow["action_steps"]
        assert workflow["documentation"]
        assert workflow["follow_up"]
        workflows.append(workflow)

    concerns = [workflow["identified_concern"] for workflow in workflows]
    assert len(set(concerns)) >= 4
    assert not workflows[0]["emergency_escalation"]["required"]
    assert "No automatic guardian involvement" in workflows[0]["parent_guardian_communication"]["recommendation"]
    assert "No automatic guardian involvement" in workflows[2]["parent_guardian_communication"]["recommendation"]
    assert workflows[-1]["emergency_escalation"]["required"]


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


def test_groq_provider_receives_complete_custom_scenario() -> None:
    request = httpx.Request("POST", GroqProvider.endpoint)
    client = _FakeGroqClient(
        [
            httpx.Response(
                200,
                json={
                    "choices": [
                        {"message": {"content": json.dumps({"markdown": "draft"})}}
                    ]
                },
                request=request,
            )
        ]
    )
    provider = GroqProvider(
        api_key="test-key",
        model="test-model",
        request_interval_seconds=0,
        client=client,
    )
    scenario_text = (
        "A fictional student experiences academic pressure and sleep disruption "
        "before examinations."
    )
    prompt = (
        "CHAPTER_NUMBER: 4\n"
        f"SCENARIO_CONTEXT_JSON: {json.dumps({'scenario_text': scenario_text})}"
    )

    assert provider.generate_json(
        prompt,
        system_prompt="You are the Drafter.",
    ) == {"markdown": "draft"}
    assert client.payloads[0]["messages"] == [
        {"role": "system", "content": "You are the Drafter."},
        {"role": "user", "content": prompt},
    ]
    assert scenario_text in client.payloads[0]["messages"][1]["content"]


def test_groq_invalid_response_is_surfaced_without_fallback() -> None:
    request = httpx.Request("POST", GroqProvider.endpoint)
    client = _FakeGroqClient(
        [
            httpx.Response(
                200,
                json={
                    "choices": [
                        {"message": {"content": "not valid JSON"}}
                    ]
                },
                request=request,
            )
        ]
    )
    provider = GroqProvider(
        api_key="test-key",
        model="test-model",
        max_retries=0,
        request_interval_seconds=0,
        client=client,
    )

    with pytest.raises(ProviderResponseError, match="not valid JSON"):
        provider.generate_json("custom scenario prompt")


def test_groq_timeout_is_surfaced() -> None:
    class TimeoutClient:
        def post(self, *_args: Any, **_kwargs: Any) -> httpx.Response:
            request = httpx.Request("POST", GroqProvider.endpoint)
            raise httpx.TimeoutException("timed out", request=request)

    provider = GroqProvider(
        api_key="test-key",
        model="test-model",
        max_retries=0,
        request_interval_seconds=0,
        client=TimeoutClient(),  # type: ignore[arg-type]
    )

    with pytest.raises(ProviderError, match="Groq request timed out"):
        provider.generate_json("custom scenario prompt")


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

