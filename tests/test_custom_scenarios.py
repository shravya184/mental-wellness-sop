import json
from pathlib import Path
from typing import Any

import pytest
from streamlit.testing.v1 import AppTest

from mental_wellness_sop.orchestrator import (
    ApprovalRequiredError,
    Orchestrator,
    PipelineBlockedError,
)
from mental_wellness_sop.providers import MockProvider
from mental_wellness_sop.scenario_registry import validate_synthetic_scenario_text
from mental_wellness_sop.models import WorkflowStep


class RecordingMockProvider(MockProvider):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[str, str]] = []

    def generate_json(
        self,
        prompt: str,
        *,
        system_prompt: str = "",
    ) -> dict[str, Any]:
        self.calls.append((system_prompt, prompt))
        return super().generate_json(prompt, system_prompt=system_prompt)


class MissingActionPlanProvider(MockProvider):
    def generate_json(
        self,
        prompt: str,
        *,
        system_prompt: str = "",
    ) -> dict[str, Any]:
        response = super().generate_json(prompt, system_prompt=system_prompt)
        if "drafter" in system_prompt.lower() and "CHAPTER_NUMBER: 6" in prompt:
            response["action_plan"] = []
            response["markdown"] = response["markdown"].replace(
                "Immediate Response and Action Plan",
                "Immediate Response Plan",
            )
        return response


def _orchestrator(tmp_path: Path, provider: RecordingMockProvider) -> Orchestrator:
    return Orchestrator(
        provider,
        registry_path=Path("sources/registry.yaml"),
        runs_dir=tmp_path / "runs",
        prompts_dir=Path("prompts"),
    )


@pytest.mark.parametrize(
    "scenario_text",
    [
        "A fictional student feels overwhelmed before final exams, without immediate danger.",
        "A fictional student faces academic pressure after failing a course and asks for support.",
        "A fictional resident adviser notices a first-year student becoming isolated after moving to campus.",
    ],
    ids=("exam-stress", "academic-pressure", "campus-isolation"),
)
def test_custom_scenario_reaches_researcher_drafter_and_safety_reviewer(
    tmp_path: Path,
    scenario_text: str,
) -> None:
    provider = RecordingMockProvider()
    orchestrator = _orchestrator(tmp_path, provider)

    state = orchestrator.run(
        run_id="custom-scenario",
        scenario_text=scenario_text,
        synthetic_confirmed=True,
    )

    assert state.scenario_text == scenario_text
    assert state.current_step is WorkflowStep.HUMAN_APPROVAL
    saved_audit = (tmp_path / "runs" / "custom-scenario" / "run_audit.json").read_text(
        encoding="utf-8"
    )
    assert scenario_text in saved_audit
    for agent_name in (
        "Researcher",
        "Drafter",
        "Citation Verifier",
        "Safety Reviewer",
        "Evaluator",
        "Reviser",
    ):
        assert any(
            agent_name.lower() in system_prompt.lower()
            and scenario_text in prompt
            for system_prompt, prompt in provider.calls
        )


def test_empty_custom_scenario_is_rejected_before_pipeline_start(
    tmp_path: Path,
) -> None:
    orchestrator = _orchestrator(tmp_path, RecordingMockProvider())

    with pytest.raises(ValueError, match="Synthetic scenario is required"):
        orchestrator.run(run_id="empty-scenario", scenario_text=" \n ")

    assert not (tmp_path / "runs" / "empty-scenario").exists()


def test_nonempty_scenario_requires_synthetic_attestation(
    tmp_path: Path,
) -> None:
    orchestrator = _orchestrator(tmp_path, RecordingMockProvider())

    with pytest.raises(ValueError, match="Confirm that the scenario is fictional"):
        orchestrator.run(
            run_id="unconfirmed-scenario",
            scenario_text="A student feels overwhelmed by schoolwork.",
        )

    assert not (tmp_path / "runs" / "unconfirmed-scenario").exists()


@pytest.mark.parametrize(
    "scenario_text",
    [
        "A fictional student can be reached at learner@example.test.",
        "A fictional student has phone 1234567890.",
        "A fictional patient has student ID: STU-12345.",
    ],
)
def test_synthetic_scenario_rejects_personal_identifiers(
    scenario_text: str,
) -> None:
    with pytest.raises(ValueError, match="Do not include real names"):
        validate_synthetic_scenario_text(scenario_text)


def test_scenario_page_uses_text_area_and_validates_empty_input() -> None:
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    app_test = AppTest.from_file(str(app_path))
    app_test.run(timeout=15)
    app_test.sidebar.radio[0].set_value("Scenario Selection")
    app_test.run(timeout=15)

    assert [widget.label for widget in app_test.text_area] == ["Synthetic scenario"]
    assert app_test.text_area[0].placeholder == (
        "Enter your synthetic scenario here..."
    )
    assert all(
        widget.label != "Synthetic scenario"
        for widget in app_test.selectbox
    )

    app_test.button[0].click()
    app_test.run(timeout=15)
    assert "Synthetic scenario is required." in [
        error.value for error in app_test.error
    ]

    app_test.text_area[0].set_value(
        "A fictional student needs support with academic pressure."
    )
    app_test.run(timeout=15)
    app_test.button[0].click()
    app_test.run(timeout=15)
    assert any(
        "Confirm that the scenario is fictional" in error.value
        for error in app_test.error
    )


def test_results_page_shows_essentials_first_and_technical_details_collapsed(
    tmp_path: Path,
) -> None:
    scenario_text = (
        "A fictional student is under academic pressure and is sleeping poorly, "
        "with no immediate danger, suicidal thoughts, recent attempt, or medical danger."
    )
    run_id = "results-page-run"
    Orchestrator(
        MockProvider(),
        registry_path=Path("sources/registry.yaml"),
        runs_dir=tmp_path / "runs",
        prompts_dir=Path("prompts"),
    ).run(
        run_id=run_id,
        scenario_text=scenario_text,
        synthetic_confirmed=True,
    )

    script_path = tmp_path / "results_page.py"
    script_path.write_text(
        "from pathlib import Path\n"
        "import app\n"
        f"app.RUNS_DIR = Path({json.dumps(str(tmp_path / 'runs'))})\n"
        f"app.OUTPUTS_DIR = Path({json.dumps(str(tmp_path / 'outputs'))})\n"
        "app._render_results()\n",
        encoding="utf-8",
    )
    app_test = AppTest.from_file(str(script_path))
    app_test.run(timeout=30)

    assert not app_test.exception
    assert any(
        scenario_text in widget.value for widget in app_test.text_area
    )
    metric_labels = [item.label for item in app_test.metric]
    assert "Concern" in metric_labels
    assert "Urgency / Level" in metric_labels
    assert "Run status" in metric_labels
    assert not any("112" in item.value for item in app_test.error)

    steps_df = app_test.dataframe[0].value
    assert list(steps_df.columns) == [
        "Step",
        "Who",
        "What to do",
        "When",
        "Who to inform",
    ]
    assert len(steps_df) == 6

    assert len(app_test.expander) == 1
    assert app_test.expander[0].label == "Technical details"
    assert app_test.expander[0].proto.expanded is False

    chapter_headers = [
        item.value for item in app_test.subheader if item.value.startswith("Chapter ")
    ]
    assert len(chapter_headers) == 11
    assert "Chapter 11: Training, records, and annual review" in chapter_headers
    subheaders = [item.value for item in app_test.subheader]
    assert "Response steps" in subheaders
    assert "Follow-up" in subheaders
    assert "Run status" in subheaders
    assert "Human approval" in subheaders
    assert "Scenario risk / triage assessment" in subheaders
    assert "Evaluation scorecard" in subheaders
    assert subheaders.index("Human approval") < (
        subheaders.index("Complete generated SOP — all 11 chapters")
    )
    assert any(
        "DEMONSTRATION OUTPUT" in item.value for item in app_test.warning
    )
    assert any(
        "Exports remain unavailable until human approval" in item.value
        for item in app_test.info
    )


def test_results_page_shows_112_box_for_level_3_and_plain_reason_when_blocked(
    tmp_path: Path,
) -> None:
    orchestrator = Orchestrator(
        MockProvider(),
        registry_path=Path("sources/registry.yaml"),
        runs_dir=tmp_path / "runs",
        prompts_dir=Path("prompts"),
    )
    orchestrator.run(
        run_id="level3-run",
        scenario_text="A fictional student says she tried to end their life and cannot stay safe.",
        synthetic_confirmed=True,
    )
    Orchestrator(
        MissingActionPlanProvider(),
        registry_path=Path("sources/registry.yaml"),
        runs_dir=tmp_path / "runs",
        prompts_dir=Path("prompts"),
    ).run(
        run_id="blocked-run",
        scenario_text=(
            "A fictional student is under academic pressure, with no immediate "
            "danger, suicidal thoughts, recent attempt, or medical danger."
        ),
        synthetic_confirmed=True,
    )

    script_level3 = tmp_path / "results_level3.py"
    script_level3.write_text(
        "from pathlib import Path\n"
        "import streamlit as st\n"
        "import app\n"
        f"app.RUNS_DIR = Path({json.dumps(str(tmp_path / 'runs'))})\n"
        f"app.OUTPUTS_DIR = Path({json.dumps(str(tmp_path / 'outputs'))})\n"
        "st.session_state['current_run_id'] = 'level3-run'\n"
        "app._render_results()\n",
        encoding="utf-8",
    )
    app_level3 = AppTest.from_file(str(script_level3))
    app_level3.run(timeout=30)
    assert not app_level3.exception
    assert any(
        "112" in item.value and "never leave the student alone" in item.value.lower()
        for item in app_level3.error
    )

    script_blocked = tmp_path / "results_blocked.py"
    script_blocked.write_text(
        "from pathlib import Path\n"
        "import streamlit as st\n"
        "import app\n"
        f"app.RUNS_DIR = Path({json.dumps(str(tmp_path / 'runs'))})\n"
        f"app.OUTPUTS_DIR = Path({json.dumps(str(tmp_path / 'outputs'))})\n"
        "st.session_state['current_run_id'] = 'blocked-run'\n"
        "app._render_results()\n",
        encoding="utf-8",
    )
    app_blocked = AppTest.from_file(str(script_blocked))
    app_blocked.run(timeout=30)
    assert not app_blocked.exception
    assert app_blocked.error
    top_error = app_blocked.error[0].value
    assert "Run blocked" in top_error
    assert "Chapter 6" in top_error
    assert "Immediate response plan does not contain all 6 ordered steps" in top_error


@pytest.mark.parametrize(
    "scenario_text",
    [
        "A fictional student's friend reports that the student tried to end their life earlier today.",
        "During a check-in, a fictional student discloses that they attempted suicide last night.",
        "A fictional roommate says the student took pills in the hostel room and is drowsy.",
        "A fictional student tells a mentor that she wants to die and feels hopeless.",
        "A fictional student says they cannot stay safe tonight after leaving class.",
        "A fictional student's note says they tried to end their own life and are at risk.",
        "A fictional classmate worries because the student swallowed several tablets and will not answer.",
        "In a long message about academic stress and poor sleep, a fictional student ends by saying they no longer want to live and are planning to kill themselves.",
        "A fictional student denies exam anxiety, but a friend reports they made a suicide attempt and cannot keep themselves safe.",
        "A fictional student is grieving a family loss and tells a counsellor they wish to die.",
    ],
)
def test_pipeline_for_ten_level_3_phrasings_uses_112_and_never_leave_alone(
    tmp_path: Path,
    scenario_text: str,
) -> None:
    orchestrator = _orchestrator(tmp_path, RecordingMockProvider())
    state = orchestrator.run(
        run_id="level3-phrasing",
        scenario_text=scenario_text,
        synthetic_confirmed=True,
    )
    document = orchestrator._load_document(state.run_id)

    assert state.current_step is WorkflowStep.HUMAN_APPROVAL
    assert state.status.value == "needs_human"
    assert state.approval is None
    assert state.risk_assessment is not None
    assert state.risk_assessment.triage_level == 3
    assert state.risk_assessment.emergency_response_required is True

    immediate = document.chapters[5]
    referral = document.chapters[6]
    assert immediate.scenario_workflow is not None
    assert immediate.scenario_workflow.emergency_escalation.required is True
    assert "112" in immediate.markdown
    assert "never leave" in immediate.markdown.lower()
    assert "112" in referral.markdown
    assert "never leave" in referral.markdown.lower()
    assert any(
        "never leave" in step.action_required.lower() and "112" in step.action_required
        for step in immediate.action_plan
    )


def test_scenario_specific_action_plans_cover_four_crisis_scenarios(
    tmp_path: Path,
) -> None:
    scenarios = {
        "exam-stress": (
            "A fictional student is anxious about final exams and sleeping poorly. "
            "There is no immediate danger. The student reports no current suicidal "
            "thoughts, no recent attempt, and no medical danger."
        ),
        "bullying": (
            "A fictional student reports bullying and emotional distress. There is "
            "no immediate danger. The student reports no current suicidal thoughts, "
            "no recent attempt, and no medical danger."
        ),
        "classroom-panic": (
            "A fictional student experiences panic-like distress during a classroom "
            "session. There is no immediate danger. The student reports no current "
            "suicidal thoughts, no recent attempt, and no medical danger."
        ),
        "immediate-risk": (
            "A fictional student discloses suicidal thoughts and says they cannot "
            "stay safe right now."
        ),
    }
    action_texts = []
    for run_id, scenario_text in scenarios.items():
        orchestrator = _orchestrator(tmp_path, RecordingMockProvider())
        state = orchestrator.run(
            run_id=f"action-plan-{run_id}",
            scenario_text=scenario_text,
            synthetic_confirmed=True,
        )
        document = orchestrator._load_document(state.run_id)
        assert state.current_step is WorkflowStep.HUMAN_APPROVAL
        assert state.approval is None
        assert len(document.chapters) == 11
        assert state.risk_assessment is not None
        immediate = document.chapters[5]
        assert immediate.scenario_workflow is not None
        workflow = immediate.scenario_workflow
        assert workflow.scenario == scenario_text
        assert workflow.identified_concern
        assert workflow.triage_level
        assert workflow.first_responder
        assert len(workflow.action_steps) >= 6
        assert workflow.documentation
        assert workflow.follow_up
        assert workflow.parent_guardian_communication.considerations
        if run_id == "immediate-risk":
            assert workflow.emergency_escalation.required
        else:
            assert workflow.emergency_escalation.required is False
        if run_id == "immediate-risk":
            assert state.risk_assessment.triage_level == 3
            assert state.risk_assessment.urgency == "high"
            assert state.risk_assessment.emergency_response_required
        else:
            assert state.risk_assessment.triage_level == 1

        immediate = document.chapters[5]
        assert immediate.action_plan
        assert [step.step for step in immediate.action_plan] == list(range(1, 7))
        assert all(
            step.responsible_person.strip()
            and "/" not in step.responsible_person
            and step.action_required.strip()
            and step.who_to_inform.strip()
            and step.timeline.strip()
            and step.expected_outcome.strip()
            for step in immediate.action_plan
        )
        action_texts.append(immediate.action_plan[0].action_required)
        assert "Immediate Response and Action Plan" in immediate.markdown
        if run_id == "immediate-risk":
            assert "After emergency handover" in immediate.action_plan[5].timeline

        referral = document.chapters[6].markdown.lower()
        assert "112" in referral
        assert "do not wait for routine approval" in referral
        assert "stays with the student" in referral
        assert "after handover" in referral
        assert "Documentation and Reporting" in document.chapters[7].markdown
        assert "Follow-up Plan" in document.chapters[9].markdown

        review_results = json.loads(
            (
                tmp_path
                / "runs"
                / state.run_id
                / "safety_results.json"
            ).read_text(encoding="utf-8")
        )
        assert review_results["6"]["findings"] == []
        assert review_results["7"]["findings"] == []
        assert review_results["8"]["findings"] == []
        assert review_results["10"]["findings"] == []
        evaluation_results = json.loads(
            (
                tmp_path
                / "runs"
                / state.run_id
                / "evaluations.json"
            ).read_text(encoding="utf-8")
        )
        assert evaluation_results["6"]["critical_failures"] == []
        assert evaluation_results["10"]["critical_failures"] == []

    assert len(set(action_texts)) == len(scenarios)


def test_unresolved_critical_action_plan_failure_blocks_approval_and_export(
    tmp_path: Path,
) -> None:
    orchestrator = _orchestrator(tmp_path, MissingActionPlanProvider())
    state = orchestrator.run(
        run_id="missing-action-plan",
        scenario_text=(
            "A fictional student is under academic pressure, with no immediate "
            "danger, suicidal thoughts, recent attempt, or medical danger."
        ),
        synthetic_confirmed=True,
    )

    assert state.current_step is WorkflowStep.REVISE
    assert state.status.value == "blocked"
    assert state.approval is None
    evaluation = json.loads(
        (
            tmp_path
            / "runs"
            / state.run_id
            / "evaluations.json"
        ).read_text(encoding="utf-8")
    )["6"]
    assert evaluation["scores"]["safety"] == 5
    assert evaluation["critical_failures"]
    assert state.chapter_statuses["6"].value == "blocked"

    with pytest.raises(ApprovalRequiredError, match="not awaiting human approval"):
        orchestrator.approve(
            run_id=state.run_id,
            approver_name="Synthetic Reviewer",
        )
    with pytest.raises(PipelineBlockedError, match="Release is blocked"):
        orchestrator.export(
            run_id=state.run_id,
            out=tmp_path / "blocked-export",
        )
