from pathlib import Path

import pytest

from mental_wellness_sop.models import WorkflowStep
from mental_wellness_sop.orchestrator import (
    ApprovalRequiredError,
    Orchestrator,
)
from mental_wellness_sop.providers import MockProvider


def _orchestrator(tmp_path: Path) -> Orchestrator:
    return Orchestrator(
        MockProvider(),
        registry_path=Path("sources/registry.yaml"),
        runs_dir=tmp_path / "runs",
        prompts_dir=Path("prompts"),
    )


def test_full_mock_run_and_approval_export(tmp_path: Path) -> None:
    orchestrator = _orchestrator(tmp_path)
    state = orchestrator.run(
        run_id="full-run",
        scenario_id="synthetic-exam-stress",
    )

    assert state.current_step is WorkflowStep.HUMAN_APPROVAL
    assert len(state.chapter_statuses) == 11
    assert all(status.value == "passed" for status in state.chapter_statuses.values())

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


def test_resume_after_interruption(tmp_path: Path) -> None:
    orchestrator = _orchestrator(tmp_path)
    interrupted = orchestrator.run(
        run_id="resume-run",
        scenario_id="synthetic-peer-report",
        stop_after=WorkflowStep.DRAFT,
    )

    assert interrupted.current_step is WorkflowStep.DRAFT
    resumed = orchestrator.resume(run_id="resume-run")

    assert resumed.current_step is WorkflowStep.HUMAN_APPROVAL
    assert len(resumed.chapter_statuses) == 11


def test_export_refused_without_approval(tmp_path: Path) -> None:
    orchestrator = _orchestrator(tmp_path)
    orchestrator.run(
        run_id="blocked-export",
        scenario_id="synthetic-suicidal-thoughts",
    )

    with pytest.raises(ApprovalRequiredError, match="Human approval"):
        orchestrator.export(
            run_id="blocked-export",
            out=tmp_path / "output",
        )


def test_later_document_edit_cancels_approval(tmp_path: Path) -> None:
    orchestrator = _orchestrator(tmp_path)
    orchestrator.run(
        run_id="edited-run",
        scenario_id="synthetic-exam-stress",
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
        scenario_id="synthetic-exam-stress",
    )
    document = orchestrator._load_document("gap-run")

    assert state.current_step is WorkflowStep.DRAFT
    assert all(status.value == "blocked" for status in state.chapter_statuses.values())
    assert all("UNVERIFIED GAP" in chapter.markdown for chapter in document.chapters)
