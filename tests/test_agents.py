from datetime import date

import pytest

from mental_wellness_sop.agents import CitationVerifier, SafetyReviewer
from mental_wellness_sop.models import (
    ChapterDraft,
    ChapterNumber,
    Citation,
    ClaimRecord,
    ClaimType,
    FindingCategory,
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
