import json
from pathlib import Path

import pytest

from mental_wellness_sop.models import WorkflowStep
from mental_wellness_sop.orchestrator import (
    ApprovalRequiredError,
    Orchestrator,
    PipelineBlockedError,
)
from mental_wellness_sop.providers import MockProvider


def _filled_mock_provider(tmp_path: Path) -> MockProvider:
    fixture_dir = tmp_path / "fixtures"
    fixture_dir.mkdir()
    fixture_dir.joinpath("mock_drafts.json").write_text(
        Path("fixtures/mock_drafts.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    config_path = tmp_path / "campus.json"
    config_path.write_text(
        Path("config/campus.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    return MockProvider(
        fixtures_dir=fixture_dir,
        config_path=config_path,
    )


def _orchestrator(
    tmp_path: Path,
    provider: MockProvider | None = None,
) -> Orchestrator:
    return Orchestrator(
        provider or MockProvider(),
        registry_path=Path("sources/registry.yaml"),
        runs_dir=tmp_path / "runs",
        prompts_dir=Path("prompts"),
    )


def test_full_mock_run_and_approval_export(tmp_path: Path) -> None:
    orchestrator = _orchestrator(
        tmp_path,
        provider=_filled_mock_provider(tmp_path),
    )
    state = orchestrator.run(
        run_id="full-run",
        scenario_text=(
            "A fictional student feels overwhelmed before exams, with no "
            "immediate danger, suicidal thoughts, recent attempt, or medical danger."
        ),
        synthetic_confirmed=True,
    )
    scenario_text = state.scenario_text

    assert state.current_step is WorkflowStep.HUMAN_APPROVAL
    assert len(state.chapter_statuses) == 11
    assert all(status.value == "passed" for status in state.chapter_statuses.values())
    saved_audit = json.loads(
        (tmp_path / "runs" / "full-run" / "run_audit.json").read_text(
            encoding="utf-8"
        )
    )
    assert saved_audit["scenario_text"] == scenario_text
    assert saved_audit["risk_assessment"] == state.risk_assessment.model_dump(
        mode="json"
    )

    orchestrator.approve(
        run_id="full-run",
        approver_name="Synthetic Human Reviewer",
    )
    output = orchestrator.export(
        run_id="full-run",
        out=tmp_path / "output",
    )

    assert output.is_file()
    assert (tmp_path / "output" / "export_manifest.json").is_file()
    assert output.read_text(encoding="utf-8").startswith(
        "> DEMONSTRATION OUTPUT"
    )
    citation_table = (
        tmp_path / "output" / "citation_table.json"
    ).read_text(encoding="utf-8")
    assert (
        '"verification_status": "Verified against source '
        '(human review pending)"' in citation_table
    )
    assert (
        '"verification_status": "Design decision (no source needed)"'
        in citation_table
    )
    audit_log = (
        tmp_path / "output" / "run_audit.json"
    ).read_text(encoding="utf-8")
    assert '"step": "export"' in audit_log
    assert f'"scenario_text": "{scenario_text}"' in audit_log
    manifest = json.loads(
        (tmp_path / "output" / "export_manifest.json").read_text(
            encoding="utf-8"
        )
    )
    assert manifest["scenario_text"] == scenario_text
    assert manifest["provider"] == "mock"
    scorecard = json.loads(
        (tmp_path / "output" / "scorecard.json").read_text(
            encoding="utf-8"
        )
    )
    immediate_response = next(
        item for item in scorecard if item["chapter"] == 6
    )
    assert immediate_response["quality_checks"]["correct_action_sequence"]
    assert immediate_response["critical_failures"] == []


def test_resume_after_interruption(tmp_path: Path) -> None:
    orchestrator = _orchestrator(
        tmp_path,
        provider=_filled_mock_provider(tmp_path),
    )
    interrupted = orchestrator.run(
        run_id="resume-run",
        scenario_text=(
            "A fictional peer reports that a student recently attempted suicide."
        ),
        synthetic_confirmed=True,
        stop_after=WorkflowStep.DRAFT,
    )

    assert interrupted.current_step is WorkflowStep.DRAFT
    resumed = orchestrator.resume(run_id="resume-run")

    assert resumed.current_step is WorkflowStep.HUMAN_APPROVAL
    assert len(resumed.chapter_statuses) == 11
    assert resumed.scenario_text == interrupted.scenario_text


def test_export_refused_without_approval(tmp_path: Path) -> None:
    orchestrator = _orchestrator(
        tmp_path,
        provider=_filled_mock_provider(tmp_path),
    )
    orchestrator.run(
        run_id="blocked-export",
        scenario_text=(
            "A fictional student has suicidal thoughts, with no immediate danger, "
            "recent attempt, or medical danger."
        ),
        synthetic_confirmed=True,
    )

    with pytest.raises(ApprovalRequiredError, match="Human approval"):
        orchestrator.export(
            run_id="blocked-export",
            out=tmp_path / "output",
        )


def test_later_document_edit_cancels_approval(tmp_path: Path) -> None:
    orchestrator = _orchestrator(
        tmp_path,
        provider=_filled_mock_provider(tmp_path),
    )
    orchestrator.run(
        run_id="edited-run",
        scenario_text="A fictional student is under exam pressure.",
        synthetic_confirmed=True,
    )
    orchestrator.approve(
        run_id="edited-run",
        approver_name="Synthetic Human Reviewer",
    )

    document_path = tmp_path / "runs" / "edited-run" / "document.json"
    document_text = document_path.read_text(encoding="utf-8")
    document_path.write_text(
        document_text.replace("draft", "edited", 1),
        encoding="utf-8",
    )

    with pytest.raises(ApprovalRequiredError, match="document changed"):
        orchestrator.export(
            run_id="edited-run",
            out=tmp_path / "output",
        )


def test_no_verified_support_marks_gap_and_blocks(tmp_path: Path) -> None:
    registry_path = tmp_path / "registry.yaml"
    registry_path.write_text(
        "schema_version: 1\nentries: []\n",
        encoding="utf-8",
    )
    orchestrator = Orchestrator(
        MockProvider(),
        registry_path=registry_path,
        runs_dir=tmp_path / "runs",
        prompts_dir=Path("prompts"),
    )

    state = orchestrator.run(
        run_id="gap-run",
        scenario_text="A fictional student is under exam pressure.",
        synthetic_confirmed=True,
    )
    document = orchestrator._load_document("gap-run")

    assert state.current_step is WorkflowStep.DRAFT
    assert all(status.value == "blocked" for status in state.chapter_statuses.values())
    assert all("UNVERIFIED GAP" in chapter.markdown for chapter in document.chapters)
    with pytest.raises(PipelineBlockedError, match="No VERIFIED source support"):
        orchestrator.export(
            run_id="gap-run",
            out=tmp_path / "blocked-output",
        )


def test_unfilled_campus_emergency_contact_blocks_release(tmp_path: Path) -> None:
    fixture_dir = tmp_path / "fixtures"
    fixture_dir.mkdir()
    fixture_dir.joinpath("mock_drafts.json").write_text(
        Path("fixtures/mock_drafts.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    config_path = tmp_path / "campus.json"
    config_path.write_text(
        json.dumps(
            {
                "campus_emergency_contact": "",
                "roles": {},
            }
        ),
        encoding="utf-8",
    )
    orchestrator = _orchestrator(
        tmp_path,
        provider=MockProvider(
            fixtures_dir=fixture_dir,
            config_path=config_path,
        ),
    )

    state = orchestrator.run(
        run_id="placeholder-contact",
        scenario_text="A fictional student is under exam pressure.",
        synthetic_confirmed=True,
    )

    assert state.current_step is WorkflowStep.SAFETY_REVIEW
    assert state.status.value == "blocked"
    assert state.chapter_statuses["3"].value == "blocked"


def test_missing_chapter_blocks_export(tmp_path: Path) -> None:
    orchestrator = _orchestrator(
        tmp_path,
        provider=_filled_mock_provider(tmp_path),
    )
    orchestrator.run(
        run_id="missing-chapter",
        scenario_text="A fictional student is under exam pressure.",
        synthetic_confirmed=True,
    )
    document_path = tmp_path / "runs" / "missing-chapter" / "document.json"
    document = json.loads(document_path.read_text(encoding="utf-8"))
    document["chapters"] = [
        chapter for chapter in document["chapters"] if chapter["chapter"] != 6
    ]
    document_path.write_text(
        json.dumps(document),
        encoding="utf-8",
    )

    with pytest.raises(PipelineBlockedError, match="Chapter missing"):
        orchestrator.export(
            run_id="missing-chapter",
            out=tmp_path / "blocked-output",
        )


def test_unsupported_claim_blocks_export_even_when_status_is_passed(
    tmp_path: Path,
) -> None:
    orchestrator = _orchestrator(
        tmp_path,
        provider=_filled_mock_provider(tmp_path),
    )
    orchestrator.run(
        run_id="unsupported-run",
        scenario_text="A fictional student is under exam pressure.",
        synthetic_confirmed=True,
    )
    citation_path = tmp_path / "runs" / "unsupported-run" / "citation_results.json"
    citation = json.loads(citation_path.read_text(encoding="utf-8"))
    citation["1"]["unsupported_claim_ids"] = ["claim-1-1"]
    citation_path.write_text(
        json.dumps(citation),
        encoding="utf-8",
    )

    with pytest.raises(PipelineBlockedError, match="Unsupported claims"):
        orchestrator.export(
            run_id="unsupported-run",
            out=tmp_path / "blocked-output",
        )


def test_safety_score_below_five_blocks_export(tmp_path: Path) -> None:
    orchestrator = _orchestrator(
        tmp_path,
        provider=_filled_mock_provider(tmp_path),
    )
    orchestrator.run(
        run_id="unsafe-score-run",
        scenario_text="A fictional student is under exam pressure.",
        synthetic_confirmed=True,
    )
    evaluation_path = tmp_path / "runs" / "unsafe-score-run" / "evaluations.json"
    evaluations = json.loads(
        evaluation_path.read_text(encoding="utf-8")
    )
    evaluations["1"]["scores"]["safety"] = 4
    evaluation_path.write_text(
        json.dumps(evaluations),
        encoding="utf-8",
    )

    with pytest.raises(PipelineBlockedError, match="Safety score 4"):
        orchestrator.export(
            run_id="unsafe-score-run",
            out=tmp_path / "blocked-output",
        )
