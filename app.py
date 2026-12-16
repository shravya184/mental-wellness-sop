"""Streamlit frontend for the Mental Wellness Crisis Response SOP pipeline."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import streamlit as st

from mental_wellness_sop.models import (
    CHAPTER_TITLES,
    ChapterNumber,
    CitationVerificationResult,
    EvaluationResult,
    EmergencyEscalation,
    ParentGuardianCommunication,
    PipelineStatus,
    RunState,
    ScenarioRiskAssessment,
    SafetyReviewResult,
    SOPDocument,
    citation_verification_label,
)
from mental_wellness_sop.orchestrator import (
    WORKFLOW_ORDER,
    ApprovalRequiredError,
    Orchestrator,
    PipelineBlockedError,
    RunNotFoundError,
)
from mental_wellness_sop.providers import MockProvider, ProviderError, create_provider
from mental_wellness_sop.scenario_registry import (
    analyze_scenario,
    validate_synthetic_scenario_text,
)
from mental_wellness_sop.source_registry import load_registry, registry_summary


PROJECT_ROOT = Path(__file__).resolve().parent
REGISTRY_PATH = PROJECT_ROOT / "sources" / "registry.yaml"
RUNS_DIR = PROJECT_ROOT / "runs"
OUTPUTS_DIR = PROJECT_ROOT / "outputs"
PROMPTS_DIR = PROJECT_ROOT / "prompts"
ENV_PATH = PROJECT_ROOT / ".env"

PAGES = ("Dashboard", "Scenario Selection", "Results")


@st.cache_data(show_spinner=False)
def _load_registry_summary() -> dict[str, int]:
    return registry_summary(load_registry(REGISTRY_PATH))


def _orchestrator(provider_name: str) -> Orchestrator:
    provider = (
        MockProvider()
        if provider_name == "mock"
        else create_provider(provider_name, env_path=ENV_PATH)
    )
    return Orchestrator(
        provider,
        registry_path=REGISTRY_PATH,
        runs_dir=RUNS_DIR,
        prompts_dir=PROMPTS_DIR,
    )


def _default_run_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"frontend-{stamp}"


def _enum_label(value: Any) -> str:
    return str(value.value).replace("_", " ").title()


def _status_badge(status: PipelineStatus | str) -> str:
    value = status.value if isinstance(status, PipelineStatus) else status
    normalized = value.lower().replace("_", "-")
    label = value.replace("_", " ").title()
    return (
        f'<span class="status-badge status-{normalized}">'
        f"{label}</span>"
    )


def _apply_theme() -> None:
    st.markdown(
        """
        <style>
        :root {
            --ink: #1f2937;
            --muted: #64748b;
            --blue: #3b82f6;
            --lavender: #8b5cf6;
            --surface: #ffffff;
            --surface-soft: #f8fafc;
            --line: #e2e8f0;
        }
        [data-testid="stAppViewContainer"] {
            background: linear-gradient(135deg, #ffffff 0%, #f8fbff 55%, #fbf8ff 100%);
        }
        [data-testid="stSidebar"] {
            background: #f7f8ff;
            border-right: 1px solid var(--line);
        }
        [data-testid="stHeader"] {
            background: transparent;
        }
        .block-container {
            max-width: 1180px;
            padding-top: 2rem;
            padding-bottom: 3rem;
        }
        h1, h2, h3 {
            color: var(--ink);
            letter-spacing: -0.02em;
        }
        .subtitle {
            color: var(--muted);
            font-size: 1.05rem;
            margin-bottom: 1.5rem;
        }
        .card {
            background: var(--surface);
            border: 1px solid var(--line);
            border-radius: 16px;
            padding: 1.1rem;
            box-shadow: 0 8px 24px rgba(70, 80, 120, 0.06);
            margin-bottom: 1rem;
        }
        .card-label {
            color: var(--muted);
            font-size: 0.82rem;
            text-transform: uppercase;
            letter-spacing: 0.06em;
        }
        .card-value {
            color: var(--ink);
            font-size: 1.35rem;
            font-weight: 650;
            margin-top: 0.25rem;
        }
        .status-badge {
            display: inline-block;
            border-radius: 999px;
            padding: 0.24rem 0.65rem;
            font-size: 0.78rem;
            font-weight: 650;
            background: #e2e8f0;
            color: #334155;
        }
        .status-passed { background: #dcfce7; color: #166534; }
        .status-needs-human { background: #fef3c7; color: #92400e; }
        .status-blocked, .status-failed { background: #fee2e2; color: #991b1b; }
        .status-running { background: #dbeafe; color: #1d4ed8; }
        .status-pending { background: #f1f5f9; color: #475569; }
        .step-card {
            min-height: 94px;
        }
        .step-name {
            color: var(--ink);
            font-weight: 600;
            margin-bottom: 0.55rem;
        }
        .small-muted {
            color: var(--muted);
            font-size: 0.86rem;
        }
        @media (max-width: 760px) {
            .block-container {
                padding-left: 1rem;
                padding-right: 1rem;
            }
            .card {
                padding: 0.9rem;
            }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _list_run_ids() -> list[str]:
    if not RUNS_DIR.is_dir():
        return []
    run_ids = [
        path.name
        for path in RUNS_DIR.iterdir()
        if path.is_dir() and (path / "state.json").is_file()
    ]
    return sorted(run_ids, reverse=True)


def _load_run_data(
    run_id: str,
) -> tuple[RunState, SOPDocument | None, dict[str, Any]]:
    run_dir = RUNS_DIR / run_id
    state_path = run_dir / "state.json"
    if not state_path.is_file():
        raise FileNotFoundError(f"Run state not found: {run_id}")

    state = RunState.model_validate_json(state_path.read_text(encoding="utf-8"))
    document: SOPDocument | None = None
    document_path = run_dir / "document.json"
    if document_path.is_file():
        document = SOPDocument.model_validate_json(
            document_path.read_text(encoding="utf-8")
        )

    artifacts: dict[str, Any] = {}
    for filename in (
        "risk_assessment.json",
        "selected_sources.json",
        "drafts.json",
        "citation_results.json",
        "safety_results.json",
        "evaluations.json",
        "revisions.json",
    ):
        path = run_dir / filename
        if path.is_file():
            artifacts[filename] = json.loads(path.read_text(encoding="utf-8"))
    return state, document, artifacts


def _render_pipeline_state(state: RunState) -> None:
    step_states = {item.step: item for item in state.step_states}
    recorded = len(step_states)
    progress = recorded / len(WORKFLOW_ORDER)

    first, second, third = st.columns(3)
    with first:
        st.markdown(
            '<div class="card"><div class="card-label">Run status</div>'
            f'<div class="card-value">{_enum_label(state.status)}</div></div>',
            unsafe_allow_html=True,
        )
    with second:
        st.markdown(
            '<div class="card"><div class="card-label">Current step</div>'
            f'<div class="card-value">{_enum_label(state.current_step)}</div></div>',
            unsafe_allow_html=True,
        )
    with third:
        st.markdown(
            '<div class="card"><div class="card-label">Provider</div>'
            f'<div class="card-value">{state.provider.upper()}</div></div>',
            unsafe_allow_html=True,
        )

    st.progress(progress)
    st.caption(
        f"{recorded} of {len(WORKFLOW_ORDER)} workflow steps recorded "
        f"for run {state.run_id}"
    )

    columns = st.columns(3)
    for index, step in enumerate(WORKFLOW_ORDER):
        item = step_states.get(step)
        status = item.status if item else PipelineStatus.PENDING
        error = item.error if item else None
        with columns[index % 3]:
            st.markdown(
                '<div class="card step-card">'
                f'<div class="step-name">{_enum_label(step)}</div>'
                f'{_status_badge(status)}'
                f'<div class="small-muted">{error or "No error recorded"}</div>'
                "</div>",
                unsafe_allow_html=True,
            )


def _render_dashboard() -> None:
    st.title("Mental Wellness Crisis Response SOP")
    st.markdown(
        '<p class="subtitle">'
        "A durable, source-verified multi-agent SOP pipeline with explicit "
        "human approval controls."
        "</p>",
        unsafe_allow_html=True,
    )

    registry_counts = _load_registry_summary()
    run_ids = _list_run_ids()

    col1, col2, col3, col4 = st.columns(4)
    metrics = (
        ("Scenario input", "Free text"),
        ("Verified sources", registry_counts["verified"]),
        ("Unverified / blocked", registry_counts["unverified"] + registry_counts["blocked"]),
        ("Saved runs", len(run_ids)),
    )
    for column, (label, value) in zip(
        (col1, col2, col3, col4),
        metrics,
    ):
        with column:
            st.metric(label, value)

    left, right = st.columns([1.35, 1])
    with left:
        st.subheader("Project overview")
        st.markdown(
            """
            This project produces a fictional university mental-wellness
            crisis-response SOP through a durable 11-chapter pipeline.
            The frontend calls the existing backend directly and displays
            only persisted backend outputs.
            """
        )
        st.info(
            "This is not a clinical or legal product. The software never "
            "automatically approves a run."
        )
    with right:
        st.subheader("Pipeline")
        st.markdown(
            """
            1. Load and validate sources  
            2. Research verified sources  
            3. Draft 11 chapters  
            4. Verify citations  
            5. Review safety  
            6. Score the rubric  
            7. Revise findings  
            8. Await human approval  
            9. Export only when allowed
            """
        )

    st.subheader("Current run status")
    current_run_id = st.session_state.get("current_run_id")
    if not current_run_id:
        st.caption("No run has been generated in this session.")
        return

    try:
        state, _, _ = _load_run_data(current_run_id)
    except (
        FileNotFoundError,
        RunNotFoundError,
        ValueError,
        OSError,
    ) as exc:
        st.error(f"Could not load current run: {exc}")
        return
    _render_pipeline_state(state)


def _render_scenario_selection() -> None:
    st.title("Scenario Selection")
    st.markdown(
        '<p class="subtitle">'
        "Describe a synthetic scenario, then choose a provider and run identifier."
        "</p>",
        unsafe_allow_html=True,
    )

    provider_name = st.selectbox(
        "Provider",
        options=("mock", "groq"),
        format_func=lambda value: (
            "Mock provider (offline, deterministic)"
            if value == "mock"
            else "Groq provider (environment API key)"
        ),
    )
    scenario_text = st.text_area(
        "Synthetic scenario",
        placeholder="Enter your synthetic scenario here...",
        height=160,
        key="synthetic_scenario_text",
    )
    st.caption(
        "Use fictional details only. Do not enter real names, student or patient "
        "IDs, contact details, or case records."
    )
    if scenario_text.strip():
        try:
            preflight = analyze_scenario(scenario_text)
        except ValueError as exc:
            st.warning(str(exc))
        else:
            for warning in preflight.input_warnings:
                st.warning(warning)
            if not preflight.template_match:
                st.warning(preflight.main_concern)
    synthetic_only_confirmed = st.checkbox(
        "I confirm this scenario is fictional and contains no real personal, "
        "student, or patient information."
    )

    if provider_name == "groq":
        st.caption(
            "Groq credentials are read from GROQ_API_KEY and GROQ_MODEL "
            "in the process environment or project .env file."
        )

    run_id = st.text_input(
        "Run ID",
        value=st.session_state.get("requested_run_id", _default_run_id()),
        key="requested_run_id",
    )
    st.caption("Use letters, numbers, underscores, or hyphens.")

    if st.button("Generate SOP", type="primary", use_container_width=True):
        try:
            clean_scenario_text = validate_synthetic_scenario_text(scenario_text)
        except ValueError as exc:
            st.error(str(exc))
            return
        if not synthetic_only_confirmed:
            st.error(
                "Confirm that the scenario is fictional and contains no real "
                "personal, student, or patient information."
            )
            return

        clean_run_id = run_id.strip()
        if not clean_run_id:
            st.error("Run ID is required.")
            return
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", clean_run_id) is None:
            st.error(
                "Run ID may contain only letters, numbers, underscores, "
                "and hyphens."
            )
            return
        if (RUNS_DIR / clean_run_id).exists():
            st.error(f"Run already exists: {clean_run_id}")
            return

        st.session_state["current_run_id"] = clean_run_id
        try:
            with st.spinner("Running the existing SOP pipeline..."):
                orchestrator = _orchestrator(provider_name)
                state = orchestrator.run(
                    run_id=clean_run_id,
                    scenario_text=clean_scenario_text,
                    synthetic_confirmed=synthetic_only_confirmed,
                    provider_name=provider_name,
                )
        except (ProviderError, ValueError, FileNotFoundError, OSError) as exc:
            st.error(f"Generation failed: {exc}")
            try:
                failed_state, _, _ = _load_run_data(clean_run_id)
            except (FileNotFoundError, ValueError, OSError):
                return
            _render_pipeline_state(failed_state)
            return

        if state.status in {PipelineStatus.BLOCKED, PipelineStatus.FAILED}:
            try:
                _, _, artifacts = _load_run_data(clean_run_id)
                blockers = orchestrator.blocked_chapter_reasons(clean_run_id)
            except (FileNotFoundError, RunNotFoundError, ValueError, OSError):
                artifacts = {}
                blockers = {}
            plain_reasons = _plain_language_block_reasons(state, blockers, artifacts)
            st.error(
                f"**Run blocked ({_enum_label(state.status)}):**\n\n"
                + "\n".join(f"- {item}" for item in plain_reasons)
            )
        else:
            st.success(
                f"Pipeline completed with status: {_enum_label(state.status)}"
            )
        _render_pipeline_state(state)


def _render_citation_verification(raw: dict[str, Any]) -> None:
    result = CitationVerificationResult.model_validate(raw)
    col1, col2, col3 = st.columns(3)
    with col1:
        st.metric("Verified claims", len(result.verified_claim_ids))
    with col2:
        st.metric("Unsupported claims", len(result.unsupported_claim_ids))
    with col3:
        st.metric("Human-review claims", len(result.human_review_claim_ids))

    if result.all_supported:
        st.success("Citation verification reports all claims supported.")
    else:
        st.warning("Citation verification reported blockers or gaps.")

    if result.uncited_text:
        st.write("Uncited mandatory text:")
        st.dataframe(
            [{"text": item} for item in result.uncited_text],
            use_container_width=True,
        )
    if result.duplicate_chapter_ids:
        st.write(
            "Duplicate chapter IDs: "
            + ", ".join(str(item) for item in result.duplicate_chapter_ids)
        )
    if result.findings:
        st.dataframe(
            [
                {
                    "severity": finding.severity.value,
                    "category": finding.category.value,
                    "message": finding.message,
                    "blocking": finding.blocking,
                    "suggested_fix": finding.suggested_fix,
                }
                for finding in result.findings
            ],
            use_container_width=True,
        )
    else:
        st.caption("No citation findings were recorded.")


def _render_safety_review(raw: dict[str, Any]) -> None:
    result = SafetyReviewResult.model_validate(raw)
    if result.release_blocked:
        st.error("Safety review is release-blocked.")
    elif not result.findings:
        st.success("Safety review passed: no release blockers")
    else:
        st.success("Safety review is not release-blocked.")

    st.write(
        "Missing emergency route: "
        + ("Yes" if result.missing_emergency_route else "No")
    )
    if result.findings:
        st.dataframe(
            [
                {
                    "severity": finding.severity.value,
                    "category": finding.category.value,
                    "message": finding.message,
                    "blocking": finding.blocking,
                    "suggested_fix": finding.suggested_fix,
                }
                for finding in result.findings
            ],
            use_container_width=True,
        )
    else:
        st.caption("No safety findings were recorded.")


def _render_evaluation(raw: dict[str, Any]) -> None:
    raw_scores = dict(raw["scores"])
    raw_scores.pop("average", None)
    result = EvaluationResult.model_validate(
        {
            **raw,
            "scores": raw_scores,
        }
    )
    scores = result.scores
    percentage = scores.average * 20
    st.metric(
        "Rubric average",
        f"{scores.average:.2f} / 5 ({percentage:g} / 100)",
    )
    if result.is_passing:
        st.success("Evaluation is passing.")
    else:
        st.warning("Evaluation is not passing.")

    st.dataframe(
        [
            {"dimension": key, "score": value}
            for key, value in scores.model_dump().items()
        ],
        use_container_width=True,
    )
    if result.quality_checks:
        st.caption("Actionability checks")
        st.dataframe(
            [
                {"check": check.replace("_", " "), "passed": passed}
                for check, passed in result.quality_checks.items()
            ],
            use_container_width=True,
        )
    if result.critical_failures:
        st.error("Critical failures: " + ", ".join(result.critical_failures))
    if result.blocking_reasons:
        st.write("Blocking reasons:")
        st.dataframe(
            [{"reason": reason} for reason in result.blocking_reasons],
            use_container_width=True,
        )


def _render_approval(state: RunState) -> None:
    st.subheader("Human approval")
    if state.approval:
        st.success("Human approval is recorded.")
        st.dataframe(
            [
                {
                    "approver": state.approval.approver_name,
                    "approved_at": state.approval.approved_at.isoformat(),
                    "document_sha256": state.approval.document_sha256,
                    "notes": state.approval.notes,
                }
            ],
            use_container_width=True,
        )
        return

    if state.status is PipelineStatus.NEEDS_HUMAN:
        st.warning("This run is awaiting explicit human approval.")
        with st.form("human_approval"):
            approver_name = st.text_input("Approver name")
            notes = st.text_area("Approval notes", height=100)
            submitted = st.form_submit_button(
                "Record human approval",
                type="primary",
            )
        if submitted:
            if not approver_name.strip():
                st.error("Approver name is required.")
                return
            try:
                decision = _orchestrator("mock").approve(
                    run_id=state.run_id,
                    approver_name=approver_name.strip(),
                    notes=notes.strip() or None,
                )
            except (
                ApprovalRequiredError,
                RunNotFoundError,
                ValueError,
                OSError,
            ) as exc:
                st.error(f"Approval failed: {exc}")
                return
            st.success(
                f"Approval recorded for {decision.approver_name}. "
                "The document hash is preserved."
            )
            st.rerun()
        return

    st.info("No human approval is recorded for this run.")


def _render_risk_assessment(raw: dict[str, Any]) -> None:
    result = ScenarioRiskAssessment.model_validate(raw)
    st.subheader("Scenario risk / triage assessment")
    triage_level = (
        f"Level {result.triage_level}"
        if result.triage_level is not None
        else "Unconfirmed"
    )
    st.metric("Preliminary triage", triage_level)
    st.write("Main concern:", result.main_concern)
    st.write("Urgency:", result.urgency.title())
    st.write(
        "Matched concerns:",
        ", ".join(result.concern_categories) or "No matching template",
    )
    st.write(
        "Requested topics:",
        ", ".join(result.requested_topics) or "None detected",
    )
    st.write(result.summary)
    if result.emergency_response_required:
        st.error("Emergency response is required under the preflight rules.")
    elif result.human_review_required:
        st.warning("Human safety review is required; do not assume low risk.")
    else:
        st.info("Explicit negative safety details support the preliminary classification.")
    st.caption("Rule-based preflight only; this is not a clinical diagnosis.")
    st.dataframe(
        [
            {"type": "Risk indicator", "detail": item}
            for item in result.risk_indicators
        ]
        + [
            {"type": "Missing information", "detail": item}
            for item in result.missing_information
        ],
        use_container_width=True,
    )
    for warning in result.input_warnings:
        st.warning(warning)


def _render_chapter_review(
    chapter: Any,
    state: RunState,
    artifacts: dict[str, Any],
    *,
    use_expander: bool = True,
) -> None:
    chapter_key = str(chapter.chapter.value)
    status = state.chapter_statuses.get(chapter_key, PipelineStatus.PENDING)
    st.subheader(f"Chapter {chapter.chapter.value}: {chapter.title}")
    st.markdown(
        f'<div class="card"><div class="card-label">Chapter status</div>'
        f'{_status_badge(status)}</div>',
        unsafe_allow_html=True,
    )
    st.markdown(chapter.markdown)

    details_container = (
        st.expander("Chapter review details", expanded=False)
        if use_expander
        else st.container(border=True)
    )
    with details_container:
        if not use_expander:
            st.markdown("**Chapter review details**")
        st.write("Selected source IDs:", ", ".join(chapter.source_ids) or "None")
        citation_raw = artifacts.get("citation_results.json", {}).get(chapter_key)
        citation_result = (
            CitationVerificationResult.model_validate(citation_raw)
            if citation_raw
            else None
        )
        claims_rows = []
        for claim in chapter.claims:
            citation = claim.citation
            claims_rows.append(
                {
                    "claim_id": claim.claim_id,
                    "claim_type": claim.claim_type.value,
                    "verification": citation_verification_label(
                        claim,
                        citation_result,
                    ),
                    "claim": claim.claim_text,
                    "source_id": citation.source_id if citation else None,
                    "source_title": citation.source_title if citation else None,
                    "issuer": citation.issuer if citation else None,
                    "source_date": (
                        citation.source_date.isoformat() if citation else None
                    ),
                    "provision": (
                        citation.provision_page_paragraph if citation else None
                    ),
                    "url": str(citation.url) if citation else None,
                    "supporting_excerpt": (
                        citation.supporting_excerpt if citation else None
                    ),
                }
            )
        if claims_rows:
            st.dataframe(claims_rows, use_container_width=True)
        else:
            st.caption("No claims were recorded for this chapter.")

        if citation_raw:
            _render_citation_verification(citation_raw)
        else:
            st.caption("No citation-verifier result is recorded.")

        safety_raw = artifacts.get("safety_results.json", {}).get(chapter_key)
        if safety_raw:
            _render_safety_review(safety_raw)
        else:
            st.caption("No safety-review result is recorded.")

        evaluation_raw = artifacts.get("evaluations.json", {}).get(chapter_key)
        if evaluation_raw:
            _render_evaluation(evaluation_raw)
        else:
            st.caption("No evaluation result is recorded.")

        revision_raw = artifacts.get("revisions.json", {}).get(chapter_key)
        if revision_raw and revision_raw.get("rounds"):
            st.write("Revision history:")
            for revision in revision_raw["rounds"]:
                st.markdown(
                    f"**Round {revision['round_number']}**  \n"
                    f"Findings addressed: "
                    f"{', '.join(revision['findings_addressed']) or 'None'}  \n"
                    f"Remaining blockers: "
                    f"{', '.join(revision['remaining_blockers']) or 'None'}"
                )
                st.markdown(revision["revised_markdown"])
        else:
            st.caption("No revision rounds were recorded.")


def _render_export_options(
    state: RunState,
    blockers: dict[str, list[str]],
) -> None:
    st.subheader("Export options")
    if not state.approval or not state.approval.approved:
        st.info("Exports remain unavailable until human approval is recorded.")
        return
    if blockers:
        st.error("Exports remain blocked until all release blockers are resolved.")
        return

    output_dir = OUTPUTS_DIR / state.run_id
    if st.button("Prepare approved export", key=f"export-{state.run_id}"):
        try:
            _orchestrator("mock").export(
                run_id=state.run_id,
                out=output_dir,
            )
        except (
            ApprovalRequiredError,
            PipelineBlockedError,
            RunNotFoundError,
            ValueError,
            OSError,
        ) as exc:
            st.error(f"Export failed: {exc}")
        else:
            st.success("Approved export is ready for download.")
            st.rerun()

    export_files = (
        ("sop.md", "Download SOP"),
        ("citation_table.json", "Download citation table"),
        ("scorecard.json", "Download evaluation scorecard"),
        ("run_audit.json", "Download run audit"),
        ("export_manifest.json", "Download export manifest"),
    )
    for filename, label in export_files:
        path = output_dir / filename
        if path.is_file():
            st.download_button(
                label,
                data=path.read_bytes(),
                file_name=filename,
                key=f"download-{state.run_id}-{filename}",
            )


def _render_scenario_workflow(
    document: SOPDocument,
    state: RunState,
) -> None:
    """Render the agent-generated workflow; do not substitute example cards."""
    immediate = next(
        (
            chapter
            for chapter in document.chapters
            if chapter.chapter is ChapterNumber.IMMEDIATE_RESPONSE
        ),
        None,
    )
    if immediate is None:
        st.info("Scenario workflow is unavailable for this run.")
        return

    workflow = immediate.scenario_workflow
    if workflow is not None:
        identified_concern = workflow.identified_concern
        triage_level = workflow.triage_level
        first_responder = workflow.first_responder
        action_steps = workflow.action_steps
        emergency = workflow.emergency_escalation
        guardian = workflow.parent_guardian_communication
        documentation = workflow.documentation
        follow_up = workflow.follow_up
    else:
        risk = state.risk_assessment
        triage_level = (
            f"Level {risk.triage_level}"
            if risk is not None and risk.triage_level in {1, 2, 3}
            else "Unconfirmed — human review required"
        )
        identified_concern = (
            ", ".join(risk.topics)
            if risk is not None and risk.topics
            else "Student mental-wellness concern"
        )
        action_steps = immediate.action_plan
        first_responder = (
            action_steps[0].responsible_person
            if action_steps
            else "[Person Receiving the Report]"
        )
        emergency_required = bool(
            risk is not None and risk.emergency_response_required
        )
        emergency = EmergencyEscalation(
            required=emergency_required,
            trigger_conditions=[
                "Imminent danger or inability to stay safe",
                "Recent attempt or acute self-harm risk",
                "Possible medical emergency",
            ],
            responsible_role="[Designated Crisis Response Lead]",
        )
        guardian = ParentGuardianCommunication(
            recommendation=(
                "No automatic guardian involvement. "
                "Professional and safeguarding review is required."
            ),
            considerations=[
                "Age and legal status",
                "Consent and confidentiality",
                "Safeguarding requirements",
                "Potential additional risk",
            ],
        )
        documentation = [
            "Record date and time, reporter, factual observations and actions.",
            "Record the risk assessment source and every escalation decision.",
            "Restrict access to authorized personnel.",
        ]
        follow_up = [
            "Name the follow-up owner and first contact.",
            "Monitor worsening concerns and escalate immediately if required.",
            "Record the outcome and close the case after handoff.",
        ]

    st.subheader("Scenario-Based Response Workflow")
    st.caption(
        "Generated from the saved scenario and pipeline agent data. "
        "Institution-specific roles and procedures require local confirmation."
    )

    analysis_columns = st.columns(3)
    analysis_columns[0].metric("Identified concern", identified_concern)
    analysis_columns[1].metric("Triage / urgency", triage_level)
    analysis_columns[2].metric("First responder", first_responder)

    if action_steps:
        for index, step in enumerate(action_steps, start=1):
            role = getattr(step, "responsible_person", "Unspecified role")
            inform = getattr(step, "who_to_inform", "")
            inform_roles = getattr(step, "inform_roles", [])
            if inform_roles:
                inform = "; ".join(inform_roles)
            next_role = getattr(
                step,
                "next_responsible_role",
                "",
            )
            with st.container(border=True):
                st.markdown(f"**Step {index} - {role}**")
                st.write(f"**Action:** {step.action_required}")
                precautions = getattr(step, "precautions", "")
                if precautions:
                    st.write(f"**Precautions:** {precautions}")
                st.write(f"**Inform:** {inform or 'No notification recorded'}")
                st.write(f"**Timeline:** {step.timeline}")
                st.write(f"**Expected outcome:** {step.expected_outcome}")
                if next_role:
                    st.write(f"**Next responsible role:** {next_role}")
    else:
        st.warning("The agent did not provide any validated action steps.")

    emergency_columns = st.columns(2)
    with emergency_columns[0]:
        st.markdown("**Emergency escalation**")
        status = "Required" if emergency.required else "Not indicated"
        st.write(status)
        st.write(
            "Trigger conditions: "
            + (", ".join(emergency.trigger_conditions) or "None recorded")
        )
        st.write(f"Responsible role: {emergency.responsible_role}")
    with emergency_columns[1]:
        st.markdown("**Parent / guardian communication**")
        st.write(guardian.recommendation)
        if guardian.considerations:
            st.write(
                "Considerations: "
                + ", ".join(guardian.considerations)
            )

    st.markdown("**Documentation requirements**")
    for item in documentation:
        st.write(f"- {item}")
    st.markdown("**Follow-up plan**")
    for item in follow_up:
        st.write(f"- {item}")


_CRITICAL_FAILURE_LABELS = {
    "scenario_specific_instructions": (
        "Missing instructions tailored to the scenario's topics"
    ),
    "correct_action_sequence": (
        "Immediate response plan does not contain all 6 ordered steps"
    ),
    "first_responder_identification": (
        "Step 1 does not clearly identify who receives the report"
    ),
    "immediate_actions_clear": (
        "Step 1 is missing an immediate safety check and acknowledgement"
    ),
    "responsible_person_per_action": (
        "One or more steps are missing a named responsible role or notification route"
    ),
    "appropriate_escalation_conditions": (
        "Missing clear emergency escalation trigger conditions"
    ),
    "emergency_response_clarity": (
        "Missing clear verified 112, never-leave-alone, or non-delay instructions"
    ),
    "documentation_completeness": (
        "Documentation section is missing required incident record fields"
    ),
    "follow_up_completeness": (
        "Follow-up plan is missing an owner, first contact, worsening escalation, or closure step"
    ),
    "source_and_citation_accuracy": (
        "One or more claims are not backed by a verified source excerpt"
    ),
    "safety_and_confidentiality": (
        "Safety or confidentiality requirements were not met"
    ),
}


def _plain_language_block_reasons(
    state: RunState,
    blockers: dict[str, list[str]],
    artifacts: dict[str, Any],
) -> list[str]:
    reasons: list[str] = []

    for step_state in state.step_states:
        if (
            step_state.status in {PipelineStatus.BLOCKED, PipelineStatus.FAILED}
            and step_state.error
        ):
            reasons.append(
                f"{_enum_label(step_state.step)} failed: {step_state.error}"
            )

    citation_artifacts = artifacts.get("citation_results.json", {})
    safety_artifacts = artifacts.get("safety_results.json", {})

    for chapter_key, raw_reasons in sorted(
        blockers.items(),
        key=lambda item: int(item[0]) if item[0].isdigit() else 999,
    ):
        try:
            title = CHAPTER_TITLES[ChapterNumber(int(chapter_key))]
            chapter_label = f"Chapter {chapter_key} ({title})"
        except (ValueError, KeyError):
            chapter_label = f"Chapter {chapter_key}"

        chapter_messages: list[str] = []
        for raw in raw_reasons:
            if raw.startswith("Critical action-plan failures: "):
                codes = [
                    item.strip()
                    for item in raw.split(":", 1)[1].split(",")
                    if item.strip()
                ]
                for code in codes:
                    chapter_messages.append(
                        _CRITICAL_FAILURE_LABELS.get(
                            code,
                            code.replace("_", " ").capitalize(),
                        )
                    )
            elif raw == "Safety review blocked release":
                findings = safety_artifacts.get(chapter_key, {}).get(
                    "findings", []
                )
                blocking_msgs = [
                    finding["message"]
                    for finding in findings
                    if finding.get("blocking") and finding.get("message")
                ]
                chapter_messages.extend(
                    blocking_msgs or ["Safety review blocked this chapter."]
                )
            elif raw == "Citation verification failed":
                citation_info = citation_artifacts.get(chapter_key, {})
                added = False
                if citation_info.get("uncited_text"):
                    chapter_messages.append(
                        "Legal or mandatory wording needs a verified source excerpt or DESIGN DECISION label."
                    )
                    added = True
                if citation_info.get("unsupported_claim_ids"):
                    chapter_messages.append(
                        "Claims lack verified source excerpt support: "
                        + ", ".join(citation_info["unsupported_claim_ids"])
                    )
                    added = True
                if citation_info.get("duplicate_chapter_ids"):
                    chapter_messages.append("Chapter text duplicates another chapter.")
                    added = True
                if not added:
                    chapter_messages.append("Citation verification failed.")
            elif raw == "Chapter is marked BLOCKED":
                continue
            else:
                chapter_messages.append(raw)

        if not chapter_messages:
            chapter_messages.append("Required release checks did not pass.")

        for message in dict.fromkeys(chapter_messages):
            reasons.append(f"{chapter_label}: {message}")

    if not reasons:
        reasons.append(
            f"Run stopped at {_enum_label(state.current_step)} with status {_enum_label(state.status)}."
        )
    return list(dict.fromkeys(reasons))


def _render_results() -> None:
    st.title("Results")
    st.markdown(
        '<p class="subtitle">'
        "Review the essential response plan first, then inspect technical details if needed."
        "</p>",
        unsafe_allow_html=True,
    )

    run_ids = _list_run_ids()
    if not run_ids:
        st.info("No saved runs are available.")
        return

    current_run_id = st.session_state.get("current_run_id")
    default_index = (
        run_ids.index(current_run_id)
        if current_run_id in run_ids
        else 0
    )
    run_id = st.selectbox(
        "Saved run",
        options=run_ids,
        index=default_index,
    )

    try:
        state, document, artifacts = _load_run_data(run_id)
    except (
        FileNotFoundError,
        RunNotFoundError,
        ValueError,
        OSError,
    ) as exc:
        st.error(f"Could not load run: {exc}")
        return

    try:
        blockers = _orchestrator("mock").blocked_chapter_reasons(run_id)
    except (
        FileNotFoundError,
        RunNotFoundError,
        ValueError,
        OSError,
    ) as exc:
        st.error(f"Could not load release blockers: {exc}")
        blockers = {}

    if state.status in {PipelineStatus.BLOCKED, PipelineStatus.FAILED} or blockers:
        plain_reasons = _plain_language_block_reasons(state, blockers, artifacts)
        st.error(
            "**Run blocked — cannot be approved or exported until resolved:**\n\n"
            + "\n".join(f"- {reason}" for reason in plain_reasons)
        )

    if state.provider == "mock":
        st.warning(
            "DEMONSTRATION OUTPUT — generated by deterministic Mock mode; "
            "this is not real AI-generated content."
        )

    risk_assessment = state.risk_assessment
    risk_raw = artifacts.get("risk_assessment.json")
    if risk_assessment is None and risk_raw:
        risk_assessment = ScenarioRiskAssessment.model_validate(risk_raw)

    immediate = (
        next(
            (
                chapter
                for chapter in document.chapters
                if chapter.chapter is ChapterNumber.IMMEDIATE_RESPONSE
            ),
            None,
        )
        if document is not None
        else None
    )
    workflow = immediate.scenario_workflow if immediate is not None else None

    concern = (
        workflow.identified_concern
        if workflow is not None
        else (
            risk_assessment.main_concern
            if risk_assessment is not None
            else "Not recorded"
        )
    )
    level_label = (
        f"Level {risk_assessment.triage_level}"
        if risk_assessment is not None and risk_assessment.triage_level in {1, 2, 3}
        else (
            workflow.triage_level
            if workflow is not None
            else "Unconfirmed — human review required"
        )
    )
    urgency_label = (
        risk_assessment.urgency.title()
        if risk_assessment is not None
        else "Uncertain"
    )

    concern_col, urgency_col = st.columns([1.4, 1])
    with concern_col:
        st.metric("Concern", concern)
    with urgency_col:
        st.metric("Urgency / Level", f"{urgency_label} — {level_label}")

    emergency_required = bool(
        (
            risk_assessment is not None
            and (
                risk_assessment.emergency_response_required
                or risk_assessment.triage_level == 3
            )
        )
        or (workflow is not None and workflow.emergency_escalation.required)
    )
    if emergency_required:
        handoff_role = (
            workflow.emergency_escalation.responsible_role
            if workflow is not None
            else "[Designated Crisis Response Lead]"
        )
        st.error(
            "**Emergency route (112) required now**\n\n"
            "- Call verified **112** immediately; do not wait for routine approval.\n"
            "- **Never leave the student alone** while help is arranged.\n"
            f"- Responsible role for responder handoff: {handoff_role}"
        )

    st.subheader("Response steps")
    action_steps = (
        workflow.action_steps
        if workflow is not None
        else (immediate.action_plan if immediate is not None else [])
    )
    if action_steps:
        steps_rows = []
        for step in action_steps:
            inform_roles = getattr(step, "inform_roles", [])
            inform = (
                "; ".join(inform_roles)
                if inform_roles
                else getattr(step, "who_to_inform", "")
            )
            steps_rows.append(
                {
                    "Step": step.step,
                    "Who": getattr(step, "responsible_person", "Unspecified role"),
                    "What to do": step.action_required,
                    "When": step.timeline,
                    "Who to inform": inform or "No notification recorded",
                }
            )
        st.dataframe(steps_rows, use_container_width=True, hide_index=True)
    else:
        st.warning("No validated action steps are recorded for this run.")

    st.subheader("Follow-up")
    follow_up_items = (
        workflow.follow_up
        if workflow is not None and workflow.follow_up
        else (
            [
                "Name one follow-up coordinator.",
                "Set the first contact according to the assessed urgency.",
                "Monitor for worsening concerns and escalate immediately to 112 if required.",
                "Record the outcome and close the case only after handoff and follow-up.",
            ]
            if document is not None
            else []
        )
    )
    if follow_up_items:
        for item in follow_up_items:
            st.write(f"- {item}")
    else:
        st.caption("No follow-up plan is recorded for this run.")

    st.subheader("Run status")
    status_columns = st.columns(4)
    status_values = (
        ("Run ID", state.run_id),
        ("Run status", _enum_label(state.status)),
        ("Current step", _enum_label(state.current_step)),
        (
            "Approval",
            "Recorded" if state.approval else "Not recorded",
        ),
    )
    for column, (label, value) in zip(status_columns, status_values):
        with column:
            st.metric(label, value)

    _render_approval(state)
    _render_export_options(state, blockers)

    with st.expander("Technical details", expanded=False):
        st.text_area(
            "Original custom scenario",
            value=state.scenario_text or "Scenario text is unavailable for this legacy run.",
            height=140,
            disabled=True,
            key=f"scenario-result-{state.run_id}",
        )
        _render_pipeline_state(state)

        if risk_assessment is not None:
            _render_risk_assessment(risk_assessment.model_dump(mode="json"))
        else:
            st.warning("No risk assessment is recorded for this run.")

        if blockers:
            st.error("Release blockers are present.")
            st.dataframe(
                [
                    {"chapter": chapter, "reason": reason}
                    for chapter, reasons in blockers.items()
                    for reason in reasons
                ],
                use_container_width=True,
            )
        else:
            st.success("No chapter release blockers are recorded.")

        if document is None:
            st.warning("This run does not have a saved document.")
            return

        st.subheader("Complete generated SOP — all 11 chapters")
        if state.provider == "mock":
            st.caption("The following content is demonstration output.")
        for chapter in document.chapters:
            _render_chapter_review(
                chapter,
                state,
                artifacts,
                use_expander=False,
            )

        evaluation_artifacts = artifacts.get("evaluations.json", {})
        if evaluation_artifacts:
            scorecard_rows = []
            for chapter in document.chapters:
                evaluation_raw = evaluation_artifacts.get(
                    str(chapter.chapter.value)
                )
                if not evaluation_raw:
                    continue
                scores_raw = dict(evaluation_raw["scores"])
                scores_raw.pop("average", None)
                evaluation = EvaluationResult.model_validate(
                    {**evaluation_raw, "scores": scores_raw}
                )
                scorecard_rows.append(
                    {
                        "chapter": chapter.chapter.value,
                        "chapter_title": chapter.title,
                        **evaluation.scores.model_dump(),
                        "average": evaluation.scores.average,
                        "passing": evaluation.is_passing,
                        "blocking_reasons": ", ".join(evaluation.blocking_reasons),
                        "quality_checks": ", ".join(
                            f"{check}: {'passed' if passed else 'failed'}"
                            for check, passed in evaluation.quality_checks.items()
                        ),
                        "critical_failures": ", ".join(
                            evaluation.critical_failures
                        ),
                    }
                )
            st.subheader("Evaluation scorecard")
            st.dataframe(scorecard_rows, use_container_width=True)


def main() -> None:
    st.set_page_config(
        page_title="Mental Wellness Crisis Response SOP",
        page_icon="MW",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    _apply_theme()

    st.sidebar.title("SOP Dashboard")
    page = st.sidebar.radio("Navigation", PAGES)
    st.sidebar.caption(
        "Source-verified workflow with explicit human approval."
    )
    st.sidebar.divider()
    st.sidebar.caption("Backend: existing Python orchestrator")

    if page == "Dashboard":
        _render_dashboard()
    elif page == "Scenario Selection":
        _render_scenario_selection()
    else:
        _render_results()


if __name__ == "__main__":
    main()
