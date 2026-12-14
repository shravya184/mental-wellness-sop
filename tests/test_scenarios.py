import json
from pathlib import Path

import pytest

from mental_wellness_sop.orchestrator import Orchestrator
from mental_wellness_sop.providers import MockProvider
from mental_wellness_sop.scenario_registry import load_scenarios


def test_three_synthetic_scenarios_define_triage_and_escalation() -> None:
    scenarios = load_scenarios(Path("scenarios"))
    by_id = {scenario.scenario_id: scenario for scenario in scenarios}

    assert set(by_id) == {
        "synthetic-exam-stress",
        "synthetic-suicidal-thoughts",
        "synthetic-peer-report",
    }
    assert by_id["synthetic-exam-stress"].expected_triage_level == 1
    assert by_id["synthetic-suicidal-thoughts"].expected_triage_level == 2
    assert by_id["synthetic-peer-report"].expected_triage_level == 3
    assert "112" in by_id["synthetic-peer-report"].expected_escalation
    assert "30 minutes" in by_id[
        "synthetic-suicidal-thoughts"
    ].expected_escalation


def test_orchestrator_rejects_unknown_scenario(tmp_path: Path) -> None:
    orchestrator = Orchestrator(
        MockProvider(),
        registry_path=Path("sources/registry.yaml"),
        runs_dir=tmp_path / "runs",
        prompts_dir=Path("prompts"),
        scenarios_dir=Path("scenarios"),
    )

    with pytest.raises(ValueError, match="Unknown synthetic scenario"):
        orchestrator.run(
            run_id="unknown-scenario",
            scenario_id="not-a-synthetic-scenario",
        )


def test_mock_sop_triage_and_after_hours_rules() -> None:
    fixture = json.loads(
        Path("fixtures/mock_drafts.json").read_text(encoding="utf-8")
    )
    chapter_1 = fixture["1"]["markdown"]
    chapter_5 = fixture["5"]["markdown"]
    chapter_6 = fixture["6"]["markdown"]
    chapter_7 = fixture["7"]["markdown"]

    assert "Level 2 is current suicidal thoughts or rapid worsening without immediate danger" in chapter_1
    assert "Level 3 is imminent danger, inability to stay safe, a recent attempt or medical danger" in chapter_1
    assert "Level 2 — current suicidal thoughts or rapid worsening without immediate danger" in chapter_5
    assert "Level 3 — imminent danger, inability to stay safe, a recent attempt or medical danger" in chapter_5
    assert "When there is no immediate danger, call 14416" in chapter_6
    assert "Use 14416 only when there is no immediate danger" in chapter_7
    assert "current suicidal thoughts, recent attempt" not in chapter_5


def test_fixture_claim_wording_and_evidence_rules() -> None:
    fixture = json.loads(
        Path("fixtures/mock_drafts.json").read_text(encoding="utf-8")
    )
    claims = {
        claim["claim_id"]: claim
        for chapter in fixture.values()
        for claim in chapter["claims"]
    }

    assert "BNS" not in claims["chapter-2-mha115"]["claim_text"]
    assert "LIMITATION" in fixture["2"]["markdown"]
    assert "unless proved otherwise" in claims["chapter-6-mha115"]["claim_text"]
    assert "appropriate Government has a duty" in claims[
        "chapter-6-mha115"
    ]["claim_text"]
    assert "specialist" not in claims["chapter-7-tele14416"]["claim_text"]
    assert "referral" not in claims["chapter-7-tele14416"]["claim_text"]
    assert "seeks to enable" in claims["chapter-6-erss"]["claim_text"]
    assert "seeks to enable" in claims["chapter-7-erss"]["claim_text"]
    assert "person with mental illness" in claims[
        "chapter-2-mha23"
    ]["claim_text"]
    assert "person with mental illness" in claims[
        "chapter-2-mha24"
    ]["claim_text"]
    assert "undergoing treatment at a mental health establishment" in claims[
        "chapter-2-mha24"
    ]["claim_text"]
    assert "..." in claims["chapter-2-dpdp-rule3"]["supporting_excerpt"]
