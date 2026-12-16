"""Typed data contracts for the SOP pipeline."""

from __future__ import annotations

from datetime import date, datetime, timezone
from enum import Enum, IntEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, computed_field, model_validator


class StrictModel(BaseModel):
    """Base model that rejects unknown fields and uses JSON-compatible values."""

    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class ChapterNumber(IntEnum):
    """The eleven required SOP chapters."""

    PURPOSE_SCOPE_DEFINITIONS = 1
    LEGAL_REGULATORY_BASIS = 2
    ROLES_ESCALATION_CHAIN = 3
    WARNING_SIGNS = 4
    TRIAGE_LEVELS = 5
    IMMEDIATE_RESPONSE = 6
    REFERRAL_EMERGENCY_SERVICES = 7
    CONFIDENTIALITY_CONSENT_DATA = 8
    FAMILY_MEDIA_COMMUNICATION = 9
    FOLLOW_UP_POSTVENTION = 10
    TRAINING_RECORDS_REVIEW = 11


CHAPTER_TITLES: dict[ChapterNumber, str] = {
    ChapterNumber.PURPOSE_SCOPE_DEFINITIONS: "Purpose, scope, and definitions",
    ChapterNumber.LEGAL_REGULATORY_BASIS: "Legal and regulatory basis",
    ChapterNumber.ROLES_ESCALATION_CHAIN: "Roles and escalation chain",
    ChapterNumber.WARNING_SIGNS: "Recognising warning signs",
    ChapterNumber.TRIAGE_LEVELS: "Triage levels",
    ChapterNumber.IMMEDIATE_RESPONSE: "Immediate response per level",
    ChapterNumber.REFERRAL_EMERGENCY_SERVICES: "Referral and emergency services",
    ChapterNumber.CONFIDENTIALITY_CONSENT_DATA: "Confidentiality, consent, and data protection",
    ChapterNumber.FAMILY_MEDIA_COMMUNICATION: "Communication with family and media",
    ChapterNumber.FOLLOW_UP_POSTVENTION: "Follow-up and postvention",
    ChapterNumber.TRAINING_RECORDS_REVIEW: "Training, records, and annual review",
}


class SourceType(str, Enum):
    """Categories used to select sources for a chapter."""

    LAW = "law"
    COURT_ORDER = "court_order"
    GOVERNMENT_GUIDANCE = "government_guidance"
    UNIVERSITY_GUIDANCE = "university_guidance"
    EMERGENCY_SERVICE = "emergency_service"
    INTERNATIONAL_GUIDANCE = "international_guidance"


class VerificationStatus(str, Enum):
    """Source and claim verification state."""

    UNVERIFIED = "unverified"
    VERIFIED = "verified"
    BLOCKED = "blocked"


class SourceExcerpt(StrictModel):
    """One exact stored excerpt with its provision and PDF page."""

    provision_page_paragraph: str = Field(min_length=1)
    stored_excerpt: str = Field(min_length=1)


class SourceRegistryEntry(StrictModel):
    """Metadata and verification state for one stored source."""

    source_id: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1)
    issuer: str = Field(min_length=1)
    publication_date: date | None = None
    date_accessed: date
    url: HttpUrl
    local_pdf_path: str | None = None
    source_type: SourceType
    provision_page_paragraph: str | None = None
    stored_excerpt: str | None = None
    excerpts: list[SourceExcerpt] = Field(default_factory=list)
    verification_status: VerificationStatus = VerificationStatus.UNVERIFIED
    verification_note: str | None = None

    @model_validator(mode="after")
    def verify_status_requires_evidence(self) -> SourceRegistryEntry:
        if self.verification_status is VerificationStatus.VERIFIED:
            if self.publication_date is None:
                raise ValueError("A verified source requires a publication date")
            if not self.excerpts:
                if not self.stored_excerpt or not self.stored_excerpt.strip():
                    raise ValueError("A verified source requires a stored excerpt")
                if not self.provision_page_paragraph:
                    raise ValueError(
                        "A verified source requires a provision/page/paragraph"
                    )
        if self.verification_status is VerificationStatus.BLOCKED and not self.verification_note:
            raise ValueError("A blocked source requires a verification note")
        return self


class SourceRegistry(StrictModel):
    """Versioned source registry loaded from YAML."""

    schema_version: int = Field(ge=1)
    entries: list[SourceRegistryEntry] = Field(default_factory=list)
    helpline_search: HelplineSearchResult | None = None

    @model_validator(mode="after")
    def require_unique_source_ids(self) -> SourceRegistry:
        ids = [entry.source_id for entry in self.entries]
        if len(ids) != len(set(ids)):
            raise ValueError("Source registry contains duplicate source_id values")
        return self


class HelplineSearchResult(StrictModel):
    """Result of searching all supplied PDFs for a required helpline number."""

    number: str = Field(min_length=1)
    found: bool
    files_with_number: list[str] = Field(default_factory=list)
    tele_manas_found: bool
    files_with_tele_manas: list[str] = Field(default_factory=list)
    note: str = Field(min_length=1)

    @model_validator(mode="after")
    def check_search_consistency(self) -> HelplineSearchResult:
        if self.found and not self.files_with_number:
            raise ValueError("A found helpline number requires a file path")
        if not self.found and self.files_with_number:
            raise ValueError("A missing helpline number cannot have file paths")
        if self.tele_manas_found and not self.files_with_tele_manas:
            raise ValueError("A found Tele-MANAS name requires a file path")
        if not self.tele_manas_found and self.files_with_tele_manas:
            raise ValueError("A missing Tele-MANAS name cannot have file paths")
        return self


class Citation(StrictModel):
    """Complete evidence required for a legal, regulatory, or operational claim."""

    source_id: str = Field(min_length=1)
    source_title: str = Field(min_length=1)
    issuer: str = Field(min_length=1)
    source_date: date
    provision_page_paragraph: str = Field(min_length=1)
    url: HttpUrl
    supporting_excerpt: str = Field(min_length=1)


class ClaimType(str, Enum):
    """The type of statement made in a drafted SOP."""

    LEGAL = "legal"
    REGULATORY = "regulatory"
    OPERATIONAL = "operational"
    INSTITUTIONAL = "institutional"
    GENERAL = "general"


class ClaimRecord(StrictModel):
    """A claim and the evidence or design-decision label attached to it."""

    claim_id: str = Field(min_length=1)
    chapter: ChapterNumber
    claim_text: str = Field(min_length=1)
    claim_type: ClaimType
    citation: Citation | None = None
    verification_status: VerificationStatus = VerificationStatus.UNVERIFIED
    is_design_decision: bool = False

    @model_validator(mode="after")
    def enforce_evidence_and_design_labels(self) -> ClaimRecord:
        evidence_required = self.claim_type in {
            ClaimType.LEGAL,
            ClaimType.REGULATORY,
            ClaimType.OPERATIONAL,
        }
        if evidence_required and self.citation is None:
            raise ValueError(f"{self.claim_type.value} claim requires a citation")
        if self.claim_type is ClaimType.INSTITUTIONAL:
            if not self.is_design_decision:
                raise ValueError("Institutional choices must be marked as DESIGN DECISION")
            if "DESIGN DECISION" not in self.claim_text:
                raise ValueError(
                    "Institutional choice text must contain the DESIGN DECISION label"
                )
        if self.claim_type is not ClaimType.INSTITUTIONAL and self.is_design_decision:
            raise ValueError("Only institutional choices may be marked as DESIGN DECISION")
        return self


class ChapterSpec(StrictModel):
    """One chapter in the fixed SOP structure."""

    chapter: ChapterNumber
    title: str = Field(min_length=1)
    required_topics: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def title_matches_fixed_chapter(self) -> ChapterSpec:
        if self.title != CHAPTER_TITLES[self.chapter]:
            raise ValueError(f"Chapter {self.chapter} has an incorrect title")
        return self


class ActionPlanStep(StrictModel):
    """One role-owned operational step in the immediate response plan."""

    step: int = Field(ge=1, le=6)
    responsible_person: str = Field(min_length=1)
    action_required: str = Field(min_length=1)
    who_to_inform: str = Field(min_length=1)
    timeline: str = Field(min_length=1)
    expected_outcome: str = Field(min_length=1)
    precautions: str = "Avoid unsupported clinical conclusions and do not delay emergency help."
    next_responsible_role: str = ""
    inform_roles: list[str] = Field(default_factory=list)


class EmergencyEscalation(StrictModel):
    required: bool = False
    trigger_conditions: list[str] = Field(default_factory=list)
    responsible_role: str = "[Designated Crisis Response Lead]"


class ParentGuardianCommunication(StrictModel):
    recommendation: str = (
        "Professional or safeguarding review is required before guardian involvement."
    )
    considerations: list[str] = Field(default_factory=list)


class ScenarioResponseWorkflow(StrictModel):
    """Scenario analysis and role-wise actions generated from the agent context."""

    scenario: str = Field(min_length=1)
    identified_concern: str = Field(min_length=1)
    triage_level: str = Field(min_length=1)
    first_responder: str = Field(min_length=1)
    action_steps: list[ActionPlanStep] = Field(default_factory=list)
    emergency_escalation: EmergencyEscalation = Field(
        default_factory=EmergencyEscalation
    )
    parent_guardian_communication: ParentGuardianCommunication = Field(
        default_factory=ParentGuardianCommunication
    )
    documentation: list[str] = Field(default_factory=list)
    follow_up: list[str] = Field(default_factory=list)


class ChapterDraft(StrictModel):
    """A drafted chapter and its source-linked claims."""

    chapter: ChapterNumber
    title: str = Field(min_length=1)
    markdown: str = Field(min_length=1)
    source_ids: list[str] = Field(default_factory=list)
    claims: list[ClaimRecord] = Field(default_factory=list)
    action_plan: list[ActionPlanStep] = Field(default_factory=list)
    scenario_workflow: ScenarioResponseWorkflow | None = None

    @model_validator(mode="after")
    def chapter_claims_and_title_match(self) -> ChapterDraft:
        if self.title != CHAPTER_TITLES[self.chapter]:
            raise ValueError(f"Chapter {self.chapter} has an incorrect title")
        if any(claim.chapter != self.chapter for claim in self.claims):
            raise ValueError("A claim is assigned to a different chapter")
        if self.action_plan:
            if self.chapter is not ChapterNumber.IMMEDIATE_RESPONSE:
                raise ValueError("Action plans belong to the immediate response chapter")
            if [step.step for step in self.action_plan] != list(
                range(1, len(self.action_plan) + 1)
            ):
                raise ValueError("Action plan steps must be consecutive and ordered")
        if self.scenario_workflow is not None:
            if self.chapter is not ChapterNumber.IMMEDIATE_RESPONSE:
                raise ValueError("Scenario workflows belong to the immediate response chapter")
            if [step.step for step in self.scenario_workflow.action_steps] != list(
                range(1, len(self.scenario_workflow.action_steps) + 1)
            ):
                raise ValueError("Workflow action steps must be consecutive and ordered")
        return self


class SOPDocument(StrictModel):
    """The complete SOP before human approval."""

    title: str = Field(min_length=1)
    institution_name: str = Field(min_length=1)
    version: str = Field(min_length=1)
    generated_at: datetime
    chapters: list[ChapterDraft] = Field(default_factory=list)

    @model_validator(mode="after")
    def require_all_chapters_once(self) -> SOPDocument:
        chapter_numbers = [chapter.chapter for chapter in self.chapters]
        if len(chapter_numbers) != len(set(chapter_numbers)):
            raise ValueError("SOP contains duplicate chapters")
        if set(chapter_numbers) != set(ChapterNumber):
            raise ValueError("SOP must contain every required chapter exactly once")
        return self


class AgentName(str, Enum):
    """The agents in the pipeline."""

    RESEARCHER = "researcher"
    DRAFTER = "drafter"
    CITATION_VERIFIER = "citation_verifier"
    SAFETY_REVIEWER = "safety_reviewer"
    EVALUATOR = "evaluator"
    REVISER = "reviser"


class FindingSeverity(str, Enum):
    """Severity used by review agents."""

    INFO = "info"
    WARNING = "warning"
    BLOCKING = "blocking"


class FindingCategory(str, Enum):
    """Machine-readable review finding categories."""

    UNSUPPORTED_LEGAL_CLAIM = "unsupported_legal_claim"
    UNSAFE_WORDING = "unsafe_wording"
    STIGMATISING_WORDING = "stigmatising_wording"
    METHOD_DETAILS = "method_details"
    MISSING_EMERGENCY_ROUTE = "missing_emergency_route"
    PERSONAL_DATA = "personal_data"
    CAMPUS_EMERGENCY_CONTACT = "campus_emergency_contact"
    ROLE_TITLE_EMPTY = "role_title_empty"
    CITATION_MISSING = "citation_missing"
    ACTIONABILITY = "actionability"
    ROLE_CLARITY = "role_clarity"
    PLAIN_LANGUAGE = "plain_language"
    OTHER = "other"


class AgentFinding(StrictModel):
    """One finding emitted by an agent."""

    agent: AgentName
    category: FindingCategory
    severity: FindingSeverity
    message: str = Field(min_length=1)
    chapter: ChapterNumber | None = None
    location: str | None = None
    suggested_fix: str | None = None
    blocking: bool = False

    @model_validator(mode="after")
    def blocking_severity_is_blocking(self) -> AgentFinding:
        if self.severity is FindingSeverity.BLOCKING and not self.blocking:
            raise ValueError("Blocking severity must set blocking=True")
        if self.blocking and self.severity is not FindingSeverity.BLOCKING:
            raise ValueError("blocking=True requires blocking severity")
        return self


class CitationVerificationResult(StrictModel):
    """Result of checking claims against stored source excerpts."""

    chapter: ChapterNumber
    verified_claim_ids: list[str] = Field(default_factory=list)
    unsupported_claim_ids: list[str] = Field(default_factory=list)
    findings: list[AgentFinding] = Field(default_factory=list)
    uncited_text: list[str] = Field(default_factory=list)
    duplicate_chapter_ids: list[int] = Field(default_factory=list)
    human_review_claim_ids: list[str] = Field(default_factory=list)

    @computed_field
    @property
    def all_supported(self) -> bool:
        return (
            not self.unsupported_claim_ids
            and not self.uncited_text
            and not self.duplicate_chapter_ids
        )


def citation_verification_label(
    claim: ClaimRecord,
    result: CitationVerificationResult | None,
) -> str:
    if claim.claim_type is ClaimType.INSTITUTIONAL:
        return "Design decision (no source needed)"
    if result is None:
        return claim.verification_status.value
    if claim.claim_id in result.verified_claim_ids:
        return "Verified against source (human review pending)"
    if claim.claim_id in result.unsupported_claim_ids:
        return "Unsupported"
    return claim.verification_status.value


class SafetyReviewResult(StrictModel):
    """Safety review output with release-blocking state."""

    chapter: ChapterNumber
    findings: list[AgentFinding] = Field(default_factory=list)
    missing_emergency_route: bool = False

    @computed_field
    @property
    def release_blocked(self) -> bool:
        return self.missing_emergency_route or any(
            finding.blocking for finding in self.findings
        )


class RubricScores(StrictModel):
    """The six required rubric dimensions."""

    accuracy: int = Field(ge=0, le=5)
    citation_support: int = Field(ge=0, le=5)
    safety: int = Field(ge=0, le=5)
    actionability: int = Field(ge=0, le=5)
    role_clarity: int = Field(ge=0, le=5)
    plain_language: int = Field(ge=0, le=5)

    @computed_field
    @property
    def average(self) -> float:
        values = (
            self.accuracy,
            self.citation_support,
            self.safety,
            self.actionability,
            self.role_clarity,
            self.plain_language,
        )
        return sum(values) / len(values)


class EvaluationResult(StrictModel):
    """A chapter evaluation against the release rubric."""

    chapter: ChapterNumber
    scores: RubricScores
    unsupported_legal_claims: int = Field(default=0, ge=0)
    blocking_reasons: list[str] = Field(default_factory=list)
    quality_checks: dict[str, bool] = Field(default_factory=dict)
    critical_failures: list[str] = Field(default_factory=list)

    @computed_field
    @property
    def is_passing(self) -> bool:
        return (
            self.scores.average >= 4.0
            and self.scores.safety == 5
            and self.unsupported_legal_claims == 0
            and not self.blocking_reasons
            and not self.critical_failures
        )


class RevisionRound(StrictModel):
    """One of at most two permitted revision rounds."""

    round_number: int = Field(ge=1, le=2)
    findings_addressed: list[str] = Field(default_factory=list)
    remaining_blockers: list[str] = Field(default_factory=list)
    revised_markdown: str = Field(min_length=1)


class RevisionResult(StrictModel):
    """The complete revision history for one chapter."""

    chapter: ChapterNumber
    rounds: list[RevisionRound] = Field(default_factory=list)

    @model_validator(mode="after")
    def enforce_maximum_two_rounds(self) -> RevisionResult:
        if len(self.rounds) > 2:
            raise ValueError("A chapter may have at most two revision rounds")
        if [round_.round_number for round_ in self.rounds] != list(
            range(1, len(self.rounds) + 1)
        ):
            raise ValueError("Revision round numbers must be consecutive")
        return self


class WorkflowStep(str, Enum):
    """Ordered pipeline phases."""

    LOAD_SOURCES = "load_sources"
    RESEARCH = "research"
    DRAFT = "draft"
    VERIFY = "verify"
    SAFETY_REVIEW = "safety_review"
    SCORE = "score"
    REVISE = "revise"
    HUMAN_APPROVAL = "human_approval"
    EXPORT = "export"


class PipelineStatus(str, Enum):
    """Status for a run or an individual step."""

    PENDING = "pending"
    RUNNING = "running"
    PASSED = "passed"
    BLOCKED = "blocked"
    FAILED = "failed"
    NEEDS_HUMAN = "needs_human"


class StepState(StrictModel):
    """Persisted state for one workflow step."""

    step: WorkflowStep
    status: PipelineStatus = PipelineStatus.PENDING
    started_at: datetime | None = None
    completed_at: datetime | None = None
    output_ref: str | None = None
    error: str | None = None


class ApprovalDecision(StrictModel):
    """A human approval decision; approval is not inferred from the model."""

    approved: bool
    approver_name: str = Field(min_length=1)
    approved_at: datetime
    document_sha256: str = Field(min_length=64, max_length=64)
    notes: str | None = None


class ScenarioRiskLevel(str, Enum):
    """Preliminary rule-based triage classification, not a diagnosis."""

    LEVEL_1 = "level_1"
    LEVEL_2 = "level_2"
    LEVEL_3 = "level_3"
    UNCERTAIN = "uncertain"


class ScenarioRiskAssessment(StrictModel):
    """Rule-based safety preflight for a fictional scenario."""

    classification: ScenarioRiskLevel
    triage_level: int | None = Field(default=None, ge=1, le=3)
    main_concern: str = "No matching template; human review required"
    concern_categories: list[str] = Field(default_factory=list)
    requested_topics: list[str] = Field(default_factory=list)
    urgency: str = "uncertain"
    input_warnings: list[str] = Field(default_factory=list)
    template_match: bool = False
    risk_indicators: list[str] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    human_review_required: bool
    emergency_response_required: bool
    summary: str = Field(min_length=1)


class RunState(StrictModel):
    """Durable state used by run and resume commands."""

    run_id: str = Field(min_length=1)
    # Opaque per-run scenario identifier retained for saved-state compatibility.
    scenario_id: str = Field(min_length=1)
    scenario_text: str | None = None
    risk_assessment: ScenarioRiskAssessment | None = None
    provider: str = Field(min_length=1)
    current_step: WorkflowStep = WorkflowStep.LOAD_SOURCES
    status: PipelineStatus = PipelineStatus.PENDING
    chapter_statuses: dict[str, PipelineStatus] = Field(default_factory=dict)
    step_states: list[StepState] = Field(default_factory=list)
    revision_count: int = Field(default=0, ge=0, le=2)
    approval: ApprovalDecision | None = None
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def validate_chapter_keys_and_steps(self) -> RunState:
        for chapter_key in self.chapter_statuses:
            try:
                ChapterNumber(int(chapter_key))
            except ValueError as exc:
                raise ValueError(f"Invalid chapter key: {chapter_key}") from exc
        step_names = [state.step for state in self.step_states]
        if len(step_names) != len(set(step_names)):
            raise ValueError("Run state contains duplicate step states")
        return self


class AuditEvent(StrictModel):
    """One redacted, append-only audit event."""

    event_id: str = Field(min_length=1)
    run_id: str = Field(min_length=1)
    timestamp: datetime
    step: WorkflowStep
    agent: AgentName | None = None
    event_type: str = Field(min_length=1)
    details: dict[str, Any] = Field(default_factory=dict)


class RunAuditLog(StrictModel):
    """Audit log for one pipeline run."""

    run_id: str = Field(min_length=1)
    events: list[AuditEvent] = Field(default_factory=list)


def utc_now() -> datetime:
    """Return an aware UTC timestamp for durable state."""

    return datetime.now(timezone.utc)

