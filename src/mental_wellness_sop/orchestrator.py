"""Durable orchestrator for the 11-chapter SOP pipeline."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from .agents import (
    CitationVerifier,
    Drafter,
    Evaluator,
    Researcher,
    Reviser,
    SafetyReviewer,
    parse_action_plan_table,
)
from .models import (
    ApprovalDecision,
    CHAPTER_TITLES,
    ChapterDraft,
    ChapterNumber,
    CitationVerificationResult,
    EvaluationResult,
    PipelineStatus,
    RunState,
    ScenarioRiskAssessment,
    SOPDocument,
    StepState,
    WorkflowStep,
    citation_verification_label,
    utc_now,
)
from .providers import Provider
from .scenario_registry import (
    assess_scenario_risk,
    validate_synthetic_scenario_text,
)
from .source_registry import load_registry


class ApprovalRequiredError(RuntimeError):
    """Raised when export is attempted without valid human approval."""


class RunNotFoundError(RuntimeError):
    """Raised when a requested run does not exist."""


class PipelineBlockedError(RuntimeError):
    """Raised when a chapter has no verified support or another blocker."""


WORKFLOW_ORDER = [
    WorkflowStep.LOAD_SOURCES,
    WorkflowStep.RESEARCH,
    WorkflowStep.DRAFT,
    WorkflowStep.VERIFY,
    WorkflowStep.SAFETY_REVIEW,
    WorkflowStep.SCORE,
    WorkflowStep.REVISE,
    WorkflowStep.HUMAN_APPROVAL,
    WorkflowStep.EXPORT,
]


def _document_hash(document: SOPDocument) -> str:
    canonical = json.dumps(
        document.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class Orchestrator:
    """Run, resume, approve, and export a durable SOP pipeline."""

    def __init__(
        self,
        provider: Provider,
        *,
        registry_path: Path = Path("sources/registry.yaml"),
        runs_dir: Path = Path("runs"),
        prompts_dir: Path = Path("prompts"),
    ) -> None:
        self.provider = provider
        self.registry_path = registry_path
        self.runs_dir = runs_dir
        self.prompts_dir = prompts_dir

    def _run_dir(self, run_id: str) -> Path:
        return self.runs_dir / run_id

    def _state_path(self, run_id: str) -> Path:
        return self._run_dir(run_id) / "state.json"

    def _document_path(self, run_id: str) -> Path:
        return self._run_dir(run_id) / "document.json"

    def _load_state(self, run_id: str) -> RunState:
        path = self._state_path(run_id)
        if not path.is_file():
            raise RunNotFoundError(f"Run state not found: {run_id}")
        return RunState.model_validate_json(path.read_text(encoding="utf-8"))

    def _save_state(self, state: RunState) -> None:
        state.updated_at = utc_now()
        path = self._state_path(state.run_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            state.model_dump_json(indent=2),
            encoding="utf-8",
        )
        self._save_run_audit(state)

    def _run_audit_payload(
        self,
        state: RunState,
        document_sha256: str | None = None,
    ) -> dict[str, Any]:
        approval = (
            {
                "approved_by": state.approval.approver_name,
                "approved_at": state.approval.approved_at.isoformat(),
            }
            if state.approval
            else None
        )
        return {
            "run_id": state.run_id,
            "scenario_text": state.scenario_text,
            "risk_assessment": (
                state.risk_assessment.model_dump(mode="json")
                if state.risk_assessment
                else None
            ),
            "provider": state.provider,
            "document_sha256": document_sha256,
            "approval": approval,
            "events": [
                {
                    "step": step.step.value,
                    "status": step.status.value,
                    "started_at": (
                        step.started_at.isoformat() if step.started_at else None
                    ),
                    "completed_at": (
                        step.completed_at.isoformat()
                        if step.completed_at
                        else None
                    ),
                    "output_ref": step.output_ref,
                    "error": step.error,
                }
                for step in state.step_states
            ],
        }

    def _save_run_audit(self, state: RunState) -> None:
        path = self._run_dir(state.run_id) / "run_audit.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(self._run_audit_payload(state), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def _load_document(self, run_id: str) -> SOPDocument:
        path = self._document_path(run_id)
        if not path.is_file():
            raise ApprovalRequiredError("No document exists for this run")
        return SOPDocument.model_validate_json(path.read_text(encoding="utf-8"))

    def _save_document(self, run_id: str, document: SOPDocument) -> None:
        path = self._document_path(run_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            document.model_dump_json(indent=2),
            encoding="utf-8",
        )

    def _set_step(
        self,
        state: RunState,
        step: WorkflowStep,
        status: PipelineStatus,
        *,
        output_ref: str | None = None,
        error: str | None = None,
    ) -> None:
        now = utc_now()
        existing = next(
            (item for item in state.step_states if item.step is step),
            None,
        )
        if existing is None:
            existing = StepState(step=step)
            state.step_states.append(existing)
        existing.status = status
        if status is PipelineStatus.RUNNING:
            existing.started_at = now
            existing.completed_at = None
        elif status in {
            PipelineStatus.PASSED,
            PipelineStatus.BLOCKED,
            PipelineStatus.FAILED,
        }:
            existing.completed_at = now
        existing.output_ref = output_ref
        existing.error = error
        state.current_step = step
        state.status = status
        self._save_state(state)

    def start(
        self,
        *,
        run_id: str,
        scenario_text: str,
        synthetic_confirmed: bool = False,
        provider_name: str = "mock",
    ) -> RunState:
        path = self._run_dir(run_id)
        if path.exists():
            raise ValueError(f"Run already exists: {run_id}")
        scenario_text = validate_synthetic_scenario_text(scenario_text)
        if not synthetic_confirmed:
            raise ValueError(
                "Confirm that the scenario is fictional and contains no real "
                "personal, student, or patient information."
            )
        risk_assessment = assess_scenario_risk(scenario_text)
        now = utc_now()
        state = RunState(
            run_id=run_id,
            scenario_id=f"synthetic-{uuid4().hex}",
            scenario_text=scenario_text,
            risk_assessment=risk_assessment,
            provider=provider_name,
            current_step=WorkflowStep.LOAD_SOURCES,
            status=PipelineStatus.PENDING,
            created_at=now,
            updated_at=now,
        )
        self._save_state(state)
        self._save_auxiliary(
            run_id,
            "risk_assessment.json",
            risk_assessment.model_dump(mode="json"),
        )
        return state

    def run(
        self,
        *,
        run_id: str,
        scenario_text: str,
        synthetic_confirmed: bool = False,
        stop_after: WorkflowStep | None = None,
        provider_name: str = "mock",
    ) -> RunState:
        state = self.start(
            run_id=run_id,
            scenario_text=scenario_text,
            synthetic_confirmed=synthetic_confirmed,
            provider_name=provider_name,
        )
        return self._run_from(state, stop_after=stop_after)

    def resume(
        self,
        *,
        run_id: str,
        stop_after: WorkflowStep | None = None,
        provider_name: str | None = None,
    ) -> RunState:
        state = self._load_state(run_id)
        if provider_name is not None:
            state.provider = provider_name
        return self._run_from(state, stop_after=stop_after)

    def _run_from(
        self,
        state: RunState,
        *,
        stop_after: WorkflowStep | None,
    ) -> RunState:
        if state.status in {
            PipelineStatus.NEEDS_HUMAN,
            PipelineStatus.BLOCKED,
        }:
            return state
        current_index = WORKFLOW_ORDER.index(state.current_step)
        next_index = current_index
        if (
            state.current_step is not WorkflowStep.LOAD_SOURCES
            and state.status is not PipelineStatus.RUNNING
            and state.status is not PipelineStatus.FAILED
        ):
            next_index += 1

        for step in WORKFLOW_ORDER[next_index:]:
            if step is WorkflowStep.EXPORT:
                break
            self._execute_step(state, step)
            if stop_after is step:
                return state
            if state.status is PipelineStatus.BLOCKED:
                return state
            if step is WorkflowStep.HUMAN_APPROVAL:
                return state
        return state

    def _execute_step(self, state: RunState, step: WorkflowStep) -> None:
        self._set_step(state, step, PipelineStatus.RUNNING)
        try:
            if step is WorkflowStep.LOAD_SOURCES:
                registry = load_registry(self.registry_path)
                state.chapter_statuses = {
                    str(chapter.value): PipelineStatus.PENDING
                    for chapter in ChapterNumber
                }
                self._set_step(
                    state,
                    step,
                    PipelineStatus.PASSED,
                    output_ref=str(self.registry_path),
                )
                return

            registry = load_registry(self.registry_path)
            if step is WorkflowStep.RESEARCH:
                selected = {
                    chapter: Researcher(
                        self.provider,
                        registry,
                        self.prompts_dir,
                    ).research(
                        chapter,
                        scenario_text=state.scenario_text or "",
                        risk_assessment=state.risk_assessment,
                    )
                    for chapter in ChapterNumber
                }
                self._save_auxiliary(state.run_id, "selected_sources.json", {
                    str(chapter.value): [
                        source.source_id for source in sources
                    ]
                    for chapter, sources in selected.items()
                })
                self._set_step(state, step, PipelineStatus.PASSED)
                return

            selected = self._load_auxiliary(state.run_id, "selected_sources.json")
            selected_by_id = {
                entry.source_id: entry for entry in registry.entries
            }
            selected_sources = {
                ChapterNumber(int(key)): [
                    selected_by_id[source_id]
                    for source_id in source_ids
                    if source_id in selected_by_id
                ]
                for key, source_ids in selected.items()
            }

            if step is WorkflowStep.DRAFT:
                drafts = {}
                for chapter in ChapterNumber:
                    sources = selected_sources[chapter]
                    draft = Drafter(
                        self.provider,
                        self.prompts_dir,
                    ).draft(
                        chapter,
                        CHAPTER_TITLES[chapter],
                        sources,
                        scenario_text=state.scenario_text or "",
                        risk_assessment=state.risk_assessment,
                    )
                    if not sources:
                        draft.markdown = (
                            f"# {CHAPTER_TITLES[chapter]}\n\n"
                            "UNVERIFIED GAP: No VERIFIED source support was found "
                            "for this chapter."
                        )
                        state.chapter_statuses[str(chapter.value)] = PipelineStatus.BLOCKED
                    drafts[str(chapter.value)] = draft
                document = SOPDocument(
                    title="Mental Wellness Crisis Response SOP",
                    institution_name="Fictional Indian University",
                    version="draft",
                    generated_at=utc_now(),
                    chapters=[
                        drafts[str(chapter.value)] for chapter in ChapterNumber
                    ],
                )
                self._save_document(state.run_id, document)
                self._save_auxiliary(
                    state.run_id,
                    "drafts.json",
                    {
                        key: draft.model_dump(mode="json")
                        for key, draft in drafts.items()
                    },
                )
                status = (
                    PipelineStatus.BLOCKED
                    if any(
                        item is PipelineStatus.BLOCKED
                        for item in state.chapter_statuses.values()
                    )
                    else PipelineStatus.PASSED
                )
                self._set_step(state, step, status)
                return

            document = self._load_document(state.run_id)
            drafts = {
                ChapterNumber(int(key)): ChapterDraft.model_validate(value)
                for key, value in self._load_auxiliary(
                    state.run_id,
                    "drafts.json",
                ).items()
            }

            if step is WorkflowStep.VERIFY:
                results = {}
                verification_results = CitationVerifier(
                    self.provider,
                    registry,
                    self.prompts_dir,
                ).verify_all(
                    list(drafts.values()),
                    scenario_text=state.scenario_text or "",
                    risk_assessment=state.risk_assessment,
                )
                for chapter, result in verification_results.items():
                    results[str(chapter.value)] = result.model_dump(
                        mode="json",
                        exclude={"all_supported"},
                    )
                    if not result.all_supported:
                        state.chapter_statuses[str(chapter.value)] = PipelineStatus.BLOCKED
                self._save_auxiliary(state.run_id, "citation_results.json", results)
                status = self._chapter_status(state)
                self._set_step(state, step, status)
                return

            if step is WorkflowStep.SAFETY_REVIEW:
                results = {}
                for chapter, draft in drafts.items():
                    result = SafetyReviewer(
                        self.provider,
                        self.prompts_dir,
                    ).review(
                        chapter,
                        draft.markdown,
                        [claim.claim_text for claim in draft.claims],
                        scenario_text=state.scenario_text or "",
                        risk_assessment=state.risk_assessment,
                        action_plan=draft.action_plan,
                    )
                    results[str(chapter.value)] = result.model_dump(
                        mode="json",
                        exclude={"release_blocked"},
                    )
                    if result.release_blocked:
                        state.chapter_statuses[str(chapter.value)] = PipelineStatus.BLOCKED
                self._save_auxiliary(state.run_id, "safety_results.json", results)
                status = self._chapter_status(state)
                self._set_step(state, step, status)
                return

            if step is WorkflowStep.SCORE:
                citation_results = self._load_auxiliary(
                    state.run_id,
                    "citation_results.json",
                )
                safety_results = self._load_auxiliary(
                    state.run_id,
                    "safety_results.json",
                )
                evaluations = {}
                for chapter, draft in drafts.items():
                    from .models import CitationVerificationResult, SafetyReviewResult

                    evaluation = Evaluator(
                        self.provider,
                        self.prompts_dir,
                    ).evaluate(
                        draft,
                        CitationVerificationResult.model_validate(
                            citation_results[str(chapter.value)]
                        ),
                        SafetyReviewResult.model_validate(
                            safety_results[str(chapter.value)]
                        ),
                        scenario_text=state.scenario_text or "",
                        risk_assessment=state.risk_assessment,
                    )
                    evaluations[str(chapter.value)] = evaluation.model_dump(
                        mode="json",
                        exclude={
                            "is_passing": True,
                            "scores": {"average": True},
                        },
                    )
                self._save_auxiliary(state.run_id, "evaluations.json", evaluations)
                status = self._chapter_status(state)
                self._set_step(state, step, status)
                return

            if step is WorkflowStep.REVISE:
                citation_results = self._load_auxiliary(
                    state.run_id,
                    "citation_results.json",
                )
                safety_results = self._load_auxiliary(
                    state.run_id,
                    "safety_results.json",
                )
                evaluation_results = self._load_auxiliary(
                    state.run_id,
                    "evaluations.json",
                )
                revisions = {}
                for chapter, draft in drafts.items():
                    from .models import CitationVerificationResult, SafetyReviewResult

                    citation = CitationVerificationResult.model_validate(
                        citation_results[str(chapter.value)]
                    )
                    safety = SafetyReviewResult.model_validate(
                        safety_results[str(chapter.value)]
                    )
                    findings = citation.findings + safety.findings
                    evaluation = EvaluationResult.model_validate(
                        evaluation_results[str(chapter.value)]
                    )
                    evaluation_feedback = [
                        f"{dimension.replace('_', ' ').title()}: {score}/5"
                        for dimension, score in evaluation.scores.model_dump().items()
                        if score < 5
                    ]
                    evaluation_feedback.extend(evaluation.blocking_reasons)
                    evaluation_feedback.extend(evaluation.critical_failures)
                    if not findings and not evaluation_feedback:
                        continue
                    revision = Reviser(
                        self.provider,
                        self.prompts_dir,
                    ).revise(
                        draft,
                        findings,
                        1,
                        scenario_text=state.scenario_text or "",
                        risk_assessment=state.risk_assessment,
                        evaluation_feedback=evaluation_feedback,
                    )
                    if revision.rounds[0].remaining_blockers:
                        revision = Reviser(
                            self.provider,
                            self.prompts_dir,
                        ).revise(
                            draft,
                            findings,
                            2,
                            scenario_text=state.scenario_text or "",
                            risk_assessment=state.risk_assessment,
                            evaluation_feedback=evaluation_feedback,
                        )
                    revisions[str(chapter.value)] = revision.model_dump(mode="json")
                    draft.markdown = revision.rounds[-1].revised_markdown
                    if chapter is ChapterNumber.IMMEDIATE_RESPONSE:
                        if not draft.action_plan:
                            draft.action_plan = parse_action_plan_table(draft.markdown)
                    state.revision_count = max(
                        state.revision_count,
                        revision.rounds[-1].round_number,
                    )
                    citation = CitationVerifier(
                        self.provider,
                        registry,
                        self.prompts_dir,
                    ).verify(
                        draft,
                        scenario_text=state.scenario_text or "",
                        risk_assessment=state.risk_assessment,
                    )
                    citation_results[str(chapter.value)] = citation.model_dump(
                        mode="json",
                        exclude={"all_supported"},
                    )
                    safety = SafetyReviewer(
                        self.provider,
                        self.prompts_dir,
                    ).review(
                        chapter,
                        draft.markdown,
                        [claim.claim_text for claim in draft.claims],
                        scenario_text=state.scenario_text or "",
                        risk_assessment=state.risk_assessment,
                        action_plan=draft.action_plan,
                    )
                    safety_results[str(chapter.value)] = safety.model_dump(
                        mode="json",
                        exclude={"release_blocked"},
                    )
                    evaluation = Evaluator(
                        self.provider,
                        self.prompts_dir,
                    ).evaluate(
                        draft,
                        citation,
                        safety,
                        scenario_text=state.scenario_text or "",
                        risk_assessment=state.risk_assessment,
                    )
                    evaluation_results[str(chapter.value)] = (
                        evaluation.model_dump(
                            mode="json",
                            exclude={
                                "is_passing": True,
                                "scores": {"average": True},
                            },
                        )
                    )
                for chapter in ChapterNumber:
                    from .models import CitationVerificationResult, SafetyReviewResult

                    citation = CitationVerificationResult.model_validate(
                        citation_results[str(chapter.value)]
                    )
                    safety = SafetyReviewResult.model_validate(
                        safety_results[str(chapter.value)]
                    )
                    evaluation = EvaluationResult.model_validate(
                        evaluation_results[str(chapter.value)]
                    )
                    state.chapter_statuses[str(chapter.value)] = (
                        PipelineStatus.PASSED
                        if evaluation.is_passing
                        and citation.all_supported
                        and not safety.release_blocked
                        else PipelineStatus.BLOCKED
                    )
                self._save_auxiliary(state.run_id, "revisions.json", revisions)
                self._save_auxiliary(
                    state.run_id,
                    "citation_results.json",
                    citation_results,
                )
                self._save_auxiliary(
                    state.run_id,
                    "safety_results.json",
                    safety_results,
                )
                self._save_auxiliary(
                    state.run_id,
                    "evaluations.json",
                    evaluation_results,
                )
                self._save_auxiliary(
                    state.run_id,
                    "drafts.json",
                    {
                        str(chapter.value): draft.model_dump(mode="json")
                        for chapter, draft in drafts.items()
                    },
                )
                document = SOPDocument(
                    title="Mental Wellness Crisis Response SOP",
                    institution_name="Fictional Indian University",
                    version="draft",
                    generated_at=utc_now(),
                    chapters=[drafts[chapter] for chapter in ChapterNumber],
                )
                self._save_document(state.run_id, document)
                status = self._chapter_status(state)
                self._set_step(state, step, status)
                return

            if step is WorkflowStep.HUMAN_APPROVAL:
                if self._chapter_status(state) is PipelineStatus.BLOCKED:
                    self._set_step(state, step, PipelineStatus.BLOCKED)
                    return
                for chapter in ChapterNumber:
                    state.chapter_statuses[str(chapter.value)] = PipelineStatus.PASSED
                self._set_step(state, step, PipelineStatus.NEEDS_HUMAN)
                return

            raise ValueError(f"Unsupported workflow step: {step}")
        except Exception as exc:
            self._set_step(
                state,
                step,
                PipelineStatus.FAILED,
                error=f"{type(exc).__name__}: {exc}",
            )
            raise

    def _chapter_status(self, state: RunState) -> PipelineStatus:
        if any(
            status is PipelineStatus.BLOCKED
            for status in state.chapter_statuses.values()
        ):
            return PipelineStatus.BLOCKED
        return PipelineStatus.PASSED

    def _save_auxiliary(
        self,
        run_id: str,
        filename: str,
        value: Any,
    ) -> None:
        path = self._run_dir(run_id) / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(value, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def _load_auxiliary(self, run_id: str, filename: str) -> Any:
        path = self._run_dir(run_id) / filename
        if not path.is_file():
            raise RunNotFoundError(f"Run artifact not found: {filename}")
        return json.loads(path.read_text(encoding="utf-8"))

    def blocked_chapter_reasons(self, run_id: str) -> dict[str, list[str]]:
        """Return human-readable release blockers for each blocked chapter."""

        state = self._load_state(run_id)
        reasons: dict[str, list[str]] = {}
        expected_keys = {str(chapter.value) for chapter in ChapterNumber}
        blocked_chapters = {
            chapter
            for chapter, status in state.chapter_statuses.items()
            if status is PipelineStatus.BLOCKED
        }
        for chapter_key in expected_keys - set(state.chapter_statuses):
            blocked_chapters.add(chapter_key)

        citation_results = {}
        safety_results = {}
        evaluations = {}
        for filename, target in (
            ("citation_results.json", citation_results),
            ("safety_results.json", safety_results),
            ("evaluations.json", evaluations),
        ):
            path = self._run_dir(run_id) / filename
            if path.is_file():
                target.update(json.loads(path.read_text(encoding="utf-8")))

        document_path = self._document_path(run_id)
        document_raw = {}
        document_chapters = {}
        if document_path.is_file():
            document_raw = json.loads(document_path.read_text(encoding="utf-8"))
            document_chapters = {
                str(chapter["chapter"]): chapter
                for chapter in document_raw.get("chapters", [])
                if isinstance(chapter, dict) and "chapter" in chapter
            }
        for chapter_key in expected_keys - set(document_chapters):
            blocked_chapters.add(chapter_key)

        for chapter_key in expected_keys:
            chapter = document_chapters.get(chapter_key)
            if chapter and (
                "UNVERIFIED GAP: No VERIFIED source support"
                in chapter.get("markdown", "")
            ):
                blocked_chapters.add(chapter_key)
            citation = citation_results.get(chapter_key)
            if citation and (
                citation.get("unsupported_claim_ids")
                or citation.get("uncited_text")
                or citation.get("duplicate_chapter_ids")
                or any(
                    finding.get("blocking")
                    for finding in citation.get("findings", [])
                )
            ):
                blocked_chapters.add(chapter_key)
            safety = safety_results.get(chapter_key)
            if safety and (
                safety.get("missing_emergency_route")
                or any(
                    finding.get("blocking")
                    for finding in safety.get("findings", [])
                )
            ):
                blocked_chapters.add(chapter_key)
            evaluation = evaluations.get(chapter_key)
            if evaluation:
                safety_score = evaluation.get("scores", {}).get("safety")
                if (
                    (isinstance(safety_score, int) and safety_score < 5)
                    or evaluation.get("critical_failures")
                    or sum(evaluation.get("scores", {}).values()) / max(
                        len(evaluation.get("scores", {})),
                        1,
                    ) < 4
                    or evaluation.get("blocking_reasons")
                ):
                    blocked_chapters.add(chapter_key)

        for chapter_key in blocked_chapters:
            chapter_reasons = []
            chapter = document_chapters.get(chapter_key)
            if chapter is None:
                chapter_reasons.append("Chapter missing from document")
            elif (
                "UNVERIFIED GAP: No VERIFIED source support"
                in chapter.get("markdown", "")
            ):
                chapter_reasons.append("No VERIFIED source support")

            citation = citation_results.get(chapter_key)
            if citation and citation.get("unsupported_claim_ids"):
                chapter_reasons.append(
                    "Unsupported claims: "
                    + ", ".join(citation["unsupported_claim_ids"])
                )
            if citation and citation.get("uncited_text"):
                chapter_reasons.append(
                    "Uncited legal or mandatory text needs a verified source excerpt or DESIGN DECISION label"
                )
            if citation and citation.get("duplicate_chapter_ids"):
                chapter_reasons.append(
                    "Chapter text duplicates another chapter"
                )

            safety = safety_results.get(chapter_key)
            if safety and safety.get("missing_emergency_route"):
                chapter_reasons.append("Missing verified emergency route")
            if safety and safety.get("findings"):
                blocking_messages = [
                    finding["message"]
                    for finding in safety["findings"]
                    if finding.get("blocking") and finding.get("message")
                ]
                chapter_reasons.extend(blocking_messages)

            evaluation = evaluations.get(chapter_key)
            if evaluation and evaluation.get("blocking_reasons"):
                chapter_reasons.extend(evaluation["blocking_reasons"])
            if evaluation:
                safety_score = evaluation.get("scores", {}).get("safety")
                if isinstance(safety_score, int) and safety_score < 5:
                    chapter_reasons.append(
                        f"Safety score {safety_score} is below 5"
                    )
                critical_failures = evaluation.get("critical_failures", [])
                if critical_failures:
                    chapter_reasons.append(
                        "Critical action-plan failures: "
                        + ", ".join(critical_failures)
                    )
                scores = evaluation.get("scores", {})
                if scores and sum(scores.values()) / len(scores) < 4:
                    chapter_reasons.append(
                        "Rubric average is below the release threshold"
                    )

            if (
                chapter_key not in state.chapter_statuses
                or state.chapter_statuses[chapter_key] is PipelineStatus.PENDING
            ):
                chapter_reasons.append("Chapter status is missing or pending")

            if not chapter_reasons:
                chapter_reasons.append("Chapter is marked BLOCKED")
            reasons[chapter_key] = chapter_reasons
        return reasons

    def validate_run(
        self,
        *,
        run_id: str,
        chapter: int | None = None,
    ) -> dict[str, Any]:
        """Validate durable state and document structure without editing it."""

        state = self._load_state(run_id)
        document = self._load_document(run_id)
        if len(document.chapters) != 11:
            raise ValueError("Document must contain all 11 chapters")
        if {item.chapter for item in document.chapters} != set(ChapterNumber):
            raise ValueError("Document chapter set is incomplete")

        selected = (
            [ChapterNumber(chapter)]
            if chapter is not None
            else list(ChapterNumber)
        )
        statuses = {}
        blockers = self.blocked_chapter_reasons(run_id)
        for chapter_number in selected:
            key = str(chapter_number.value)
            statuses[key] = {
                "title": CHAPTER_TITLES[chapter_number],
                "status": state.chapter_statuses.get(
                    key,
                    PipelineStatus.PENDING,
                ).value,
                "reasons": blockers.get(key, []),
            }
        return {
            "run_id": run_id,
            "run_status": state.status.value,
            "approval": state.approval is not None,
            "chapters": statuses,
        }

    def approve(
        self,
        *,
        run_id: str,
        approver_name: str,
        notes: str | None = None,
    ) -> ApprovalDecision:
        state = self._load_state(run_id)
        if state.status is not PipelineStatus.NEEDS_HUMAN:
            raise ApprovalRequiredError(
                "The run is not awaiting human approval"
            )
        document = self._load_document(run_id)
        decision = ApprovalDecision(
            approved=True,
            approver_name=approver_name,
            approved_at=utc_now(),
            document_sha256=_document_hash(document),
            notes=notes,
        )
        state.approval = decision
        state.status = PipelineStatus.PASSED
        self._save_state(state)
        return decision

    def export(
        self,
        *,
        run_id: str,
        out: Path,
    ) -> Path:
        state = self._load_state(run_id)
        blocked = self.blocked_chapter_reasons(run_id)
        if blocked:
            details = "; ".join(
                f"Chapter {key}: {', '.join(reasons)}"
                for key, reasons in blocked.items()
            )
            raise PipelineBlockedError(
                f"Release is blocked. {details}"
            )
        if state.approval is None or not state.approval.approved:
            raise ApprovalRequiredError("Human approval is required before export")

        document = self._load_document(run_id)
        if len(document.chapters) != 11:
            raise PipelineBlockedError(
                "Release is blocked: document does not contain all 11 chapters"
            )
        if {chapter.chapter for chapter in document.chapters} != set(ChapterNumber):
            raise PipelineBlockedError(
                "Release is blocked: document chapter set is incomplete"
            )
        current_hash = _document_hash(document)
        if state.approval.document_sha256 != current_hash:
            state.approval = None
            state.status = PipelineStatus.BLOCKED
            self._save_state(state)
            raise ApprovalRequiredError(
                "Approval was cancelled because the document changed"
            )

        out.mkdir(parents=True, exist_ok=True)
        sop_path = out / "sop.md"
        lines = []
        if state.provider == "mock":
            lines.extend(
                [
                    "> DEMONSTRATION OUTPUT — generated by deterministic Mock mode; "
                    "not real AI-generated content.",
                    "",
                ]
            )
        lines.extend(
            [
                f"# {document.title}",
                "",
                f"**Institution:** {document.institution_name}",
            ]
        )
        for chapter in document.chapters:
            lines.extend(["", chapter.markdown])
        sop_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

        citation_results = self._load_auxiliary(
            state.run_id,
            "citation_results.json",
        )
        citation_table = []
        for chapter in document.chapters:
            citation_result_raw = citation_results.get(
                str(chapter.chapter.value)
            )
            citation_result = (
                CitationVerificationResult.model_validate(citation_result_raw)
                if citation_result_raw
                else None
            )
            for claim in chapter.claims:
                citation = claim.citation
                citation_table.append(
                    {
                        "chapter": chapter.chapter.value,
                        "chapter_title": chapter.title,
                        "claim_id": claim.claim_id,
                        "claim_text": claim.claim_text,
                        "claim_type": claim.claim_type.value,
                        "verification_status": citation_verification_label(
                            claim,
                            citation_result,
                        ),
                        "source_id": citation.source_id if citation else None,
                        "source_title": citation.source_title if citation else None,
                        "issuer": citation.issuer if citation else None,
                        "source_date": (
                            citation.source_date.isoformat() if citation else None
                        ),
                        "provision_page_paragraph": (
                            citation.provision_page_paragraph if citation else None
                        ),
                        "url": str(citation.url) if citation else None,
                        "supporting_excerpt": (
                            citation.supporting_excerpt if citation else None
                        ),
                    }
                )
            if not chapter.claims:
                citation_table.append(
                    {
                        "chapter": chapter.chapter.value,
                        "chapter_title": chapter.title,
                        "claim_id": "gap",
                        "claim_text": (
                            "UNVERIFIED GAP: no verified source support"
                        ),
                        "claim_type": "general",
                        "verification_status": "unverified",
                        "source_id": None,
                        "source_title": None,
                        "issuer": None,
                        "source_date": None,
                        "provision_page_paragraph": None,
                        "url": None,
                        "supporting_excerpt": None,
                    }
                )

        (out / "citation_table.json").write_text(
            json.dumps(citation_table, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

        evaluations = self._load_auxiliary(state.run_id, "evaluations.json")
        scorecard = []
        for chapter in document.chapters:
            raw = evaluations[str(chapter.chapter.value)]
            scores = {
                key: value
                for key, value in raw["scores"].items()
                if key != "average"
            }
            average = sum(scores.values()) / len(scores)
            scorecard.append(
                {
                    "chapter": chapter.chapter.value,
                    "chapter_title": chapter.title,
                    "scores": scores,
                    "average": average,
                    "passing": (
                        average >= 4
                        and scores["safety"] == 5
                        and raw["unsupported_legal_claims"] == 0
                        and not raw["blocking_reasons"]
                        and not raw.get("critical_failures")
                    ),
                    "unsupported_legal_claims": raw[
                        "unsupported_legal_claims"
                    ],
                    "blocking_reasons": raw["blocking_reasons"],
                    "quality_checks": raw.get("quality_checks", {}),
                    "critical_failures": raw.get("critical_failures", []),
                }
            )
        (out / "scorecard.json").write_text(
            json.dumps(scorecard, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

        state.current_step = WorkflowStep.EXPORT
        state.status = PipelineStatus.PASSED
        self._set_step(state, WorkflowStep.EXPORT, PipelineStatus.PASSED)

        audit_log = self._run_audit_payload(state, current_hash)
        (out / "run_audit.json").write_text(
            json.dumps(audit_log, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

        manifest = {
            "run_id": run_id,
            "document_sha256": current_hash,
            "approved_by": state.approval.approver_name,
            "approved_at": state.approval.approved_at.isoformat(),
            "scenario_text": state.scenario_text,
            "risk_assessment": (
                state.risk_assessment.model_dump(mode="json")
                if state.risk_assessment
                else None
            ),
            "provider": state.provider,
        }
        (out / "export_manifest.json").write_text(
            json.dumps(manifest, indent=2),
            encoding="utf-8",
        )
        return sop_path

