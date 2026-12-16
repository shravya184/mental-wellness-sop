from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from mental_wellness_sop.models import (
    AgentFinding,
    AgentName,
    ChapterNumber,
    ClaimRecord,
    ClaimType,
    CitationVerificationResult,
    FindingCategory,
    FindingSeverity,
    SafetyReviewResult,
    citation_verification_label,
)

APP_SPEC = spec_from_file_location(
    "mental_wellness_sop_streamlit_app",
    Path(__file__).resolve().parents[1] / "app.py",
)
assert APP_SPEC is not None and APP_SPEC.loader is not None
app = module_from_spec(APP_SPEC)
APP_SPEC.loader.exec_module(app)


def _claim(claim_id: str, claim_type: ClaimType = ClaimType.GENERAL) -> ClaimRecord:
    claim_text = (
        "DESIGN DECISION: use the campus response pathway."
        if claim_type is ClaimType.INSTITUTIONAL
        else "A sample statement."
    )
    return ClaimRecord(
        claim_id=claim_id,
        chapter=ChapterNumber.PURPOSE_SCOPE_DEFINITIONS,
        claim_text=claim_text,
        claim_type=claim_type,
        is_design_decision=claim_type is ClaimType.INSTITUTIONAL,
    )


def test_citation_table_uses_verifier_result_and_design_label() -> None:
    result = CitationVerificationResult(
        chapter=ChapterNumber.PURPOSE_SCOPE_DEFINITIONS,
        verified_claim_ids=["supported"],
        unsupported_claim_ids=["unsupported"],
    )

    assert citation_verification_label(_claim("supported"), result) == (
        "Verified against source (human review pending)"
    )
    assert citation_verification_label(_claim("unsupported"), result) == "Unsupported"
    assert citation_verification_label(
        _claim("institutional", ClaimType.INSTITUTIONAL),
        result,
    ) == "Design decision (no source needed)"


def test_safety_review_passes_only_when_unblocked_and_finding_free(
    monkeypatch,
) -> None:
    success_messages = []
    errors = []
    tables = []
    monkeypatch.setattr(app.st, "success", success_messages.append)
    monkeypatch.setattr(app.st, "error", errors.append)
    monkeypatch.setattr(app.st, "write", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(app.st, "dataframe", lambda rows, **_kwargs: tables.append(rows))
    monkeypatch.setattr(app.st, "caption", lambda *_args, **_kwargs: None)

    passed = SafetyReviewResult(
        chapter=ChapterNumber.PURPOSE_SCOPE_DEFINITIONS,
    )
    app._render_safety_review(
        passed.model_dump(mode="json", exclude={"release_blocked"})
    )
    assert success_messages == ["Safety review passed: no release blockers"]

    blocking_reason = "An emergency route is missing."
    blocked = SafetyReviewResult(
        chapter=ChapterNumber.PURPOSE_SCOPE_DEFINITIONS,
        findings=[
            AgentFinding(
                agent=AgentName.SAFETY_REVIEWER,
                category=FindingCategory.MISSING_EMERGENCY_ROUTE,
                severity=FindingSeverity.BLOCKING,
                message=blocking_reason,
                blocking=True,
            )
        ],
    )
    app._render_safety_review(
        blocked.model_dump(mode="json", exclude={"release_blocked"})
    )
    assert errors == ["Safety review is release-blocked."]
    assert tables[-1][0]["message"] == blocking_reason
    assert success_messages == ["Safety review passed: no release blockers"]


def test_rubric_average_shows_percentage_from_real_average(monkeypatch) -> None:
    metrics = []
    monkeypatch.setattr(app.st, "metric", lambda *args: metrics.append(args))
    monkeypatch.setattr(app.st, "success", lambda *_args: None)
    monkeypatch.setattr(app.st, "warning", lambda *_args: None)
    monkeypatch.setattr(app.st, "dataframe", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(app.st, "write", lambda *_args, **_kwargs: None)

    app._render_evaluation(
        {
            "chapter": 1,
            "scores": {
                "accuracy": 5,
                "citation_support": 5,
                "safety": 5,
                "actionability": 4,
                "role_clarity": 4,
                "plain_language": 4,
            },
        }
    )
    assert metrics[-1] == ("Rubric average", "4.50 / 5 (90 / 100)")

    app._render_evaluation(
        {
            "chapter": 1,
            "scores": {
                "accuracy": 4,
                "citation_support": 4,
                "safety": 4,
                "actionability": 3,
                "role_clarity": 3,
                "plain_language": 3,
            },
        }
    )
    assert metrics[-1] == ("Rubric average", "3.50 / 5 (70 / 100)")
