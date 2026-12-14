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
    PipelineStatus,
    RunState,
    SafetyReviewResult,
    SOPDocument,
)
from mental_wellness_sop.orchestrator import (
    WORKFLOW_ORDER,
    ApprovalRequiredError,
    Orchestrator,
    RunNotFoundError,
)
from mental_wellness_sop.providers import MockProvider, ProviderError, create_provider
from mental_wellness_sop.scenario_registry import load_scenarios
from mental_wellness_sop.source_registry import load_registry, registry_summary


PROJECT_ROOT = Path(__file__).resolve().parent
REGISTRY_PATH = PROJECT_ROOT / "sources" / "registry.yaml"
RUNS_DIR = PROJECT_ROOT / "runs"
PROMPTS_DIR = PROJECT_ROOT / "prompts"
SCENARIOS_DIR = PROJECT_ROOT / "scenarios"
ENV_PATH = PROJECT_ROOT / ".env"

PAGES = ("Dashboard", "Scenario Selection", "Results")


@st.cache_data(show_spinner=False)
def _load_scenarios() -> list[Any]:
    return load_scenarios(SCENARIOS_DIR)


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
        scenarios_dir=SCENARIOS_DIR,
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

    scenarios = _load_scenarios()
    registry_counts = _load_registry_summary()
    run_ids = _list_run_ids()

    col1, col2, col3, col4 = st.columns(4)
    metrics = (
        ("Synthetic scenarios", len(scenarios)),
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
        "Choose a synthetic scenario, provider, and run identifier."
        "</p>",
        unsafe_allow_html=True,
    )

    scenarios = _load_scenarios()
    scenario_by_id = {scenario.scenario_id: scenario for scenario in scenarios}

    provider_name = st.selectbox(
        "Provider",
        options=("mock", "groq"),
        format_func=lambda value: (
            "Mock provider (offline, deterministic)"
            if value == "mock"
            else "Groq provider (environment API key)"
        ),
    )
    scenario_id = st.selectbox(
        "Synthetic scenario",
        options=list(scenario_by_id),
        format_func=lambda value: (
            f"{value} - {scenario_by_id[value].title}"
        ),
    )
    scenario = scenario_by_id[scenario_id]

    st.markdown(
        '<div class="card">'
        f'<div class="card-label">Selected scenario</div>'
        f'<h3>{scenario.title}</h3>'
        f'<p>{scenario.description}</p>'
        f'<p><strong>Triage level:</strong> {scenario.expected_triage_level}</p>'
        f'<p><strong>Expected escalation:</strong> '
        f'{scenario.expected_escalation}</p>'
        f'<p><strong>Expected role:</strong> {scenario.expected_role}</p>'
        f'<p><strong>Expected timing:</strong> {scenario.expected_timing}</p>'
        "</div>",
        unsafe_allow_html=True,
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
                    scenario_id=scenario_id,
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
    st.metric("Rubric average", f"{scores.average:.2f} / 5")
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


def _render_results() -> None:
    st.title("Results")
    st.markdown(
        '<p class="subtitle">'
        "Inspect the persisted SOP, citations, safety validation, and approval."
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

    col1, col2, col3, col4 = st.columns(4)
    with col1:
        st.metric("Run status", _enum_label(state.status))
    with col2:
        st.metric("Current step", _enum_label(state.current_step))
    with col3:
        st.metric("Provider", state.provider.upper())
    with col4:
        st.metric(
            "Human approval",
            "Recorded" if state.approval else "Not recorded",
        )

    _render_approval(state)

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
        _render_pipeline_state(state)
        return

    st.subheader("Generated SOP chapters")
    chapter_options = [chapter.chapter for chapter in document.chapters]
    selected_number = st.selectbox(
        "Chapter",
        options=chapter_options,
        format_func=lambda number: (
            f"Chapter {number}: {CHAPTER_TITLES[ChapterNumber(number)]}"
        ),
    )
    chapter = next(
        item for item in document.chapters if item.chapter == selected_number
    )
    chapter_key = str(chapter.chapter.value)

    chapter_status = state.chapter_statuses.get(
        chapter_key,
        PipelineStatus.PENDING,
    )
    st.markdown(
        f'<div class="card">'
        f'<div class="card-label">Chapter status</div>'
        f'{_status_badge(chapter_status)}'
        f'</div>',
        unsafe_allow_html=True,
    )
    st.markdown(chapter.markdown)

    st.subheader("Source citations")
    st.write("Selected source IDs:", ", ".join(chapter.source_ids) or "None")
    claims_rows = []
    for claim in chapter.claims:
        citation = claim.citation
        claims_rows.append(
            {
                "claim_id": claim.claim_id,
                "claim_type": claim.claim_type.value,
                "verification": claim.verification_status.value,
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

    citation_raw = artifacts.get("citation_results.json", {}).get(chapter_key)
    if citation_raw:
        with st.expander("Citation verification", expanded=False):
            _render_citation_verification(citation_raw)

    safety_raw = artifacts.get("safety_results.json", {}).get(chapter_key)
    if safety_raw:
        with st.expander("Safety validation", expanded=False):
            _render_safety_review(safety_raw)

    evaluation_raw = artifacts.get("evaluations.json", {}).get(chapter_key)
    if evaluation_raw:
        with st.expander("Rubric evaluation", expanded=False):
            _render_evaluation(evaluation_raw)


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
