"""Durable orchestrator for the 11-chapter SOP pipeline."""

from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .agents import (
    CitationVerifier,
    Drafter,
    Evaluator,
    Researcher,
    Reviser,
    SafetyReviewer,
)
from .models import (
    ApprovalDecision,
    CHAPTER_TITLES,
    ChapterDraft,
    ChapterNumber,
    PipelineStatus,
    RevisionResult,
    RunState,
    SOPDocument,
    SourceRegistry,
    StepState,
    WorkflowStep,
    utc_now,
)
from .providers import Provider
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
        scenario_id: str,
    ) -> RunState:
        path = self._run_dir(run_id)
        if path.exists():
            raise ValueError(f"Run already exists: {run_id}")
        now = utc_now()
        state = RunState(
            run_id=run_id,
            scenario_id=scenario_id,
            provider="mock",
            current_step=WorkflowStep.LOAD_SOURCES,
            status=PipelineStatus.PENDING,
            created_at=now,
            updated_at=now,
        )
        self._save_state(state)
        return state

    def run(
        self,
        *,
        run_id: str,
        scenario_id: str,
        stop_after: WorkflowStep | None = None,
    ) -> RunState:
        state = self.start(run_id=run_id, scenario_id=scenario_id)
        return self._run_from(state, stop_after=stop_after)

    def resume(
        self,
        *,
        run_id: str,
        stop_after: WorkflowStep | None = None,
    ) -> RunState:
        state = self._load_state(run_id)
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
                    ).research(chapter)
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
                    ).draft(chapter, CHAPTER_TITLES[chapter], sources)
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
                for chapter, draft in drafts.items():
                    result = CitationVerifier(
                        self.provider,
                        registry,
                        self.prompts_dir,
                    ).verify(draft)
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
                    ).review(chapter, draft.markdown)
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
                    )
                    evaluations[str(chapter.value)] = evaluation.model_dump(
                        mode="json",
                        exclude={"is_passing"},
                    )
                    if not evaluation.is_passing:
                        state.chapter_statuses[str(chapter.value)] = PipelineStatus.BLOCKED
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
                    if not findings:
                        continue
                    revision = Reviser(
                        self.provider,
                        self.prompts_dir,
                    ).revise(draft, findings, 1)
                    if revision.rounds[0].remaining_blockers:
                        revision = Reviser(
                            self.provider,
                            self.prompts_dir,
                        ).revise(draft, findings, 2)
                    revisions[str(chapter.value)] = revision.model_dump(mode="json")
                    draft.markdown = revision.rounds[-1].revised_markdown
                    state.revision_count = max(
                        state.revision_count,
                        revision.rounds[-1].round_number,
                    )
                self._save_auxiliary(state.run_id, "revisions.json", revisions)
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
        if state.approval is None or not state.approval.approved:
            raise ApprovalRequiredError("Human approval is required before export")

        document = self._load_document(run_id)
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
        lines = [f"# {document.title}", "", f"**Institution:** {document.institution_name}"]
        for chapter in document.chapters:
            lines.extend(["", chapter.markdown])
        sop_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

        manifest = {
            "run_id": run_id,
            "document_sha256": current_hash,
            "approved_by": state.approval.approver_name,
            "approved_at": state.approval.approved_at.isoformat(),
        }
        (out / "export_manifest.json").write_text(
            json.dumps(manifest, indent=2),
            encoding="utf-8",
        )
        state.current_step = WorkflowStep.EXPORT
        state.status = PipelineStatus.PASSED
        self._set_step(state, WorkflowStep.EXPORT, PipelineStatus.PASSED)
        return sop_path

