from datetime import date

import pytest

from mental_wellness_sop.agents import CitationVerifier, Reviser, SafetyReviewer
from mental_wellness_sop.models import (
    AgentFinding,
    AgentName,
    ChapterDraft,
    ChapterNumber,
    Citation,
    ClaimRecord,
    ClaimType,
    FindingCategory,
    FindingSeverity,
    SourceRegistry,
    SourceRegistryEntry,
    SourceType,
    VerificationStatus,
)
from mental_wellness_sop.providers import MockProvider


def _registry() -> SourceRegistry:
    return SourceRegistry(
        schema_version=1,
        entries=[
            SourceRegistryEntry(
                source_id="verified-source",
                title="Verified source",
                issuer="Synthetic issuer",
                publication_date=date(2026, 1, 1),
                date_accessed=date(2026, 12, 13),
                url="https://example.test/source",
                source_type=SourceType.GOVERNMENT_GUIDANCE,
                provision_page_paragraph="Page 1",
                stored_excerpt="The university must provide care.",
                verification_status=VerificationStatus.VERIFIED,
            )
        ],
    )


def test_citation_verifier_rejects_claim_not_supported_by_stored_excerpt() -> None:
    registry = _registry()
    citation = Citation(
        source_id="verified-source",
        source_title="Verified source",
        issuer="Synthetic issuer",
        source_date=date(2026, 1, 1),
        provision_page_paragraph="Page 1",
        url="https://example.test/source",
        supporting_excerpt="The university must provide care.",
    )
    claim = ClaimRecord(
        claim_id="unsupported-claim",
        chapter=ChapterNumber.PURPOSE_SCOPE_DEFINITIONS,
        claim_text="The university must punish students.",
        claim_type=ClaimType.LEGAL,
        citation=citation,
    )
    draft = ChapterDraft(
        chapter=ChapterNumber.PURPOSE_SCOPE_DEFINITIONS,
        title="Purpose, scope, and definitions",
        markdown="The university must punish students.",
        source_ids=["verified-source"],
        claims=[claim],
    )

    result = CitationVerifier(
        MockProvider(),
        registry,
    ).verify(draft)

    assert result.unsupported_claim_ids == ["unsupported-claim"]
    assert result.all_supported is False
    assert result.findings[0].category is FindingCategory.UNSUPPORTED_LEGAL_CLAIM


def test_citation_verifier_rejects_claim_missing_from_placeholder_draft() -> None:
    registry = _registry()
    citation = Citation(
        source_id="verified-source",
        source_title="Verified source",
        issuer="Synthetic issuer",
        source_date=date(2026, 1, 1),
        provision_page_paragraph="Page 1",
        url="https://example.test/source",
        supporting_excerpt="The university must provide care.",
    )
    claim = ClaimRecord(
        claim_id="placeholder-claim",
        chapter=ChapterNumber.PURPOSE_SCOPE_DEFINITIONS,
        claim_text="The university must provide care.",
        claim_type=ClaimType.LEGAL,
        citation=citation,
    )
    draft = ChapterDraft(
        chapter=ChapterNumber.PURPOSE_SCOPE_DEFINITIONS,
        title="Purpose, scope, and definitions",
        markdown="Drafted only from the selected VERIFIED sources.",
        source_ids=["verified-source"],
        claims=[claim],
    )

    result = CitationVerifier(
        MockProvider(),
        registry,
    ).verify(draft)

    assert result.unsupported_claim_ids == ["placeholder-claim"]
    assert result.all_supported is False


def test_citation_verifier_rejects_uncited_legal_text() -> None:
    registry = _registry()
    citation = Citation(
        source_id="verified-source",
        source_title="Verified source",
        issuer="Synthetic issuer",
        source_date=date(2026, 1, 1),
        provision_page_paragraph="Page 1",
        url="https://example.test/source",
        supporting_excerpt="The university must provide care.",
    )
    claim = ClaimRecord(
        claim_id="supported-claim",
        chapter=ChapterNumber.PURPOSE_SCOPE_DEFINITIONS,
        claim_text="The university must provide care.",
        claim_type=ClaimType.LEGAL,
        citation=citation,
    )
    draft = ChapterDraft(
        chapter=ChapterNumber.PURPOSE_SCOPE_DEFINITIONS,
        title="Purpose, scope, and definitions",
        markdown=(
            "The university must provide care.\n"
            "The university shall punish students."
        ),
        source_ids=["verified-source"],
        claims=[claim],
    )

    result = CitationVerifier(
        MockProvider(),
        registry,
    ).verify(draft)

    assert result.all_supported is False
    assert result.uncited_text == ["The university shall punish students."]


def test_citation_verifier_flags_paraphrase_for_human_review() -> None:
    registry = _registry()
    citation = Citation(
        source_id="verified-source",
        source_title="Verified source",
        issuer="Synthetic issuer",
        source_date=date(2026, 1, 1),
        provision_page_paragraph="Page 1",
        url="https://example.test/source",
        supporting_excerpt="The university must provide care.",
    )
    claim = ClaimRecord(
        claim_id="paraphrase-claim",
        chapter=ChapterNumber.PURPOSE_SCOPE_DEFINITIONS,
        claim_text="The university must offer care.",
        claim_type=ClaimType.LEGAL,
        citation=citation,
    )
    draft = ChapterDraft(
        chapter=ChapterNumber.PURPOSE_SCOPE_DEFINITIONS,
        title="Purpose, scope, and definitions",
        markdown="The university must offer care.",
        source_ids=["verified-source"],
        claims=[claim],
    )

    result = CitationVerifier(
        MockProvider(),
        registry,
    ).verify(draft)

    assert result.all_supported is True
    assert result.human_review_claim_ids == ["paraphrase-claim"]
    assert result.findings[0].severity.value == "warning"


def test_citation_verifier_rejects_duplicate_chapters() -> None:
    registry = _registry()
    citation = Citation(
        source_id="verified-source",
        source_title="Verified source",
        issuer="Synthetic issuer",
        source_date=date(2026, 1, 1),
        provision_page_paragraph="Page 1",
        url="https://example.test/source",
        supporting_excerpt="The university must provide care.",
    )
    chapter_1_claim = ClaimRecord(
        claim_id="chapter-1-claim",
        chapter=ChapterNumber.PURPOSE_SCOPE_DEFINITIONS,
        claim_text="The university must provide care.",
        claim_type=ClaimType.LEGAL,
        citation=citation,
    )
    chapter_2_claim = ClaimRecord(
        claim_id="chapter-2-claim",
        chapter=ChapterNumber.LEGAL_REGULATORY_BASIS,
        claim_text="The university must provide care.",
        claim_type=ClaimType.LEGAL,
        citation=citation,
    )
    draft_1 = ChapterDraft(
        chapter=ChapterNumber.PURPOSE_SCOPE_DEFINITIONS,
        title="Purpose, scope, and definitions",
        markdown="The university must provide care.",
        source_ids=["verified-source"],
        claims=[chapter_1_claim],
    )
    draft_2 = ChapterDraft(
        chapter=ChapterNumber.LEGAL_REGULATORY_BASIS,
        title="Legal and regulatory basis",
        markdown="The university must provide care.",
        source_ids=["verified-source"],
        claims=[chapter_2_claim],
    )

    results = CitationVerifier(
        MockProvider(),
        registry,
    ).verify_all([draft_1, draft_2])

    assert results[ChapterNumber.PURPOSE_SCOPE_DEFINITIONS].all_supported is False
    assert results[ChapterNumber.LEGAL_REGULATORY_BASIS].all_supported is False
    assert results[ChapterNumber.PURPOSE_SCOPE_DEFINITIONS].duplicate_chapter_ids == [2]
    assert results[ChapterNumber.LEGAL_REGULATORY_BASIS].duplicate_chapter_ids == [1]


def test_safety_reviewer_catches_unsafe_stigmatising_wording() -> None:
    result = SafetyReviewer(MockProvider()).review(
        ChapterNumber.WARNING_SIGNS,
        "The student is manipulative and dangerous.",
    )

    assert result.release_blocked is True
    assert {
        finding.category for finding in result.findings
    } == {
        FindingCategory.UNSAFE_WORDING,
        FindingCategory.STIGMATISING_WORDING,
    }


def test_safety_reviewer_blocks_unfilled_campus_emergency_contact() -> None:
    result = SafetyReviewer(MockProvider()).review(
        ChapterNumber.ROLES_ESCALATION_CHAIN,
        "CAMPUS EMERGENCY CONTACT: [TO BE FILLED — BLOCKS RELEASE]",
    )

    assert result.release_blocked is True
    assert {
        finding.category for finding in result.findings
    } == {FindingCategory.CAMPUS_EMERGENCY_CONTACT}


def test_safety_reviewer_blocks_empty_role_title() -> None:
    result = SafetyReviewer(MockProvider()).review(
        ChapterNumber.ROLES_ESCALATION_CHAIN,
        "| Gatekeeper | [TO BE FILLED — BLOCKS RELEASE] | backup |",
    )

    assert result.release_blocked is True
    assert {
        finding.category for finding in result.findings
    } == {FindingCategory.ROLE_TITLE_EMPTY}


def test_reviser_does_not_change_task_force() -> None:
    draft = ChapterDraft(
        chapter=ChapterNumber.PURPOSE_SCOPE_DEFINITIONS,
        title="Purpose, scope, and definitions",
        markdown="The task force is developing final guidelines; Rule 3 is in force.",
        source_ids=["verified-source"],
        claims=[],
    )
    finding = AgentFinding(
        agent=AgentName.SAFETY_REVIEWER,
        category=FindingCategory.UNSAFE_WORDING,
        severity=FindingSeverity.BLOCKING,
        message="Unsafe wording.",
        blocking=True,
    )

    result = Reviser(MockProvider()).revise(draft, [finding], 1)

    assert "task force" in result.rounds[0].revised_markdown
    assert "in force" in result.rounds[0].revised_markdown
