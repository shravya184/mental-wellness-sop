"""The six agents in the SOP drafting pipeline."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from .models import (
    AgentFinding,
    AgentName,
    ChapterDraft,
    ChapterNumber,
    Citation,
    CitationVerificationResult,
    ClaimRecord,
    ClaimType,
    EvaluationResult,
    FindingCategory,
    FindingSeverity,
    RevisionResult,
    RevisionRound,
    RubricScores,
    SafetyReviewResult,
    SourceRegistry,
    SourceRegistryEntry,
    VerificationStatus,
)
from .providers import Provider


class PromptLoader:
    """Load immutable prompt files from the prompts directory."""

    def __init__(self, prompts_dir: Path = Path("prompts")) -> None:
        self.prompts_dir = prompts_dir

    def load(self, agent: AgentName) -> str:
        path = self.prompts_dir / f"{agent.value}.txt"
        if not path.is_file():
            raise FileNotFoundError(f"Prompt file not found: {path}")
        return path.read_text(encoding="utf-8")


def _provider_json(provider: Provider, prompt: str, system_prompt: str) -> dict[str, Any]:
    response = provider.generate_json(prompt, system_prompt=system_prompt)
    if not isinstance(response, dict):
        raise ValueError("Provider response must be a JSON object")
    return response


def _normalize(text: str) -> str:
    return " ".join(text.lower().split())


def _source_context(source: SourceRegistryEntry) -> str:
    return "\n".join(
        [
            f"SOURCE_ID: {source.source_id}",
            f"SOURCE_TITLE: {source.title}",
            f"SOURCE_ISSUER: {source.issuer}",
            f"SOURCE_DATE: {source.publication_date}",
            f"SOURCE_PROVISION: {source.provision_page_paragraph}",
            f"SOURCE_URL: {source.url}",
            f"SOURCE_EXCERPT: {source.stored_excerpt}",
        ]
    )


class Researcher:
    """Select only VERIFIED sources for one chapter."""

    def __init__(
        self,
        provider: Provider,
        registry: SourceRegistry,
        prompts_dir: Path = Path("prompts"),
    ) -> None:
        self.provider = provider
        self.registry = registry
        self.prompts = PromptLoader(prompts_dir)

    def research(self, chapter: ChapterNumber) -> list[SourceRegistryEntry]:
        verified = [
            entry
            for entry in self.registry.entries
            if entry.verification_status is VerificationStatus.VERIFIED
        ]
        source_list = "\n\n".join(_source_context(entry) for entry in verified)
        prompt = (
            f"CHAPTER: {chapter.value}\n"
            f"Select source IDs only from the VERIFIED sources below.\n\n"
            f"{source_list}"
        )
        response = _provider_json(
            self.provider,
            prompt,
            self.prompts.load(AgentName.RESEARCHER),
        )
        requested = response.get("source_ids", [])
        if not isinstance(requested, list) or not all(
            isinstance(source_id, str) for source_id in requested
        ):
            raise ValueError("Researcher response source_ids must be a list of strings")

        verified_by_id = {entry.source_id: entry for entry in verified}
        selected = []
        for source_id in requested:
            entry = verified_by_id.get(source_id)
            if entry is not None and entry not in selected:
                selected.append(entry)
        return selected


class Drafter:
    """Draft one chapter using only selected VERIFIED sources."""

    def __init__(
        self,
        provider: Provider,
        prompts_dir: Path = Path("prompts"),
    ) -> None:
        self.provider = provider
        self.prompts = PromptLoader(prompts_dir)

    def draft(
        self,
        chapter: ChapterNumber,
        title: str,
        selected_sources: list[SourceRegistryEntry],
    ) -> ChapterDraft:
        if any(
            source.verification_status is not VerificationStatus.VERIFIED
            for source in selected_sources
        ):
            raise ValueError("Drafter accepts only VERIFIED sources")
        source_context = "\n\n".join(
            _source_context(source) for source in selected_sources
        )
        prompt = (
            f"CHAPTER_NUMBER: {chapter.value}\n"
            f"CHAPTER_TITLE: {title}\n"
            "Use only the selected VERIFIED sources below. Never invent citations.\n\n"
            f"{source_context}"
        )
        response = _provider_json(
            self.provider,
            prompt,
            self.prompts.load(AgentName.DRAFTER),
        )
        markdown = response.get("markdown")
        raw_claims = response.get("claims", [])
        if not isinstance(markdown, str) or not markdown.strip():
            raise ValueError("Drafter response requires non-empty markdown")
        if not isinstance(raw_claims, list):
            raise ValueError("Drafter response claims must be a list")

        source_by_id = {source.source_id: source for source in selected_sources}
        claims = []
        for index, raw_claim in enumerate(raw_claims):
            if not isinstance(raw_claim, dict):
                continue
            claim_text = raw_claim.get("claim_text")
            source_id = raw_claim.get("source_id")
            if not isinstance(claim_text, str) or not claim_text.strip():
                continue
            source = source_by_id.get(source_id)
            if source is None:
                claims.append(
                    ClaimRecord(
                        claim_id=f"claim-{chapter.value}-{index + 1}",
                        chapter=chapter,
                        claim_text=claim_text,
                        claim_type=ClaimType.GENERAL,
                    )
                )
                continue

            citation = Citation(
                source_id=source.source_id,
                source_title=source.title,
                issuer=source.issuer,
                source_date=source.publication_date,
                provision_page_paragraph=source.provision_page_paragraph,
                url=source.url,
                supporting_excerpt=source.stored_excerpt,
            )
            claim_type_value = raw_claim.get("claim_type", "general")
            try:
                claim_type = ClaimType(claim_type_value)
            except ValueError:
                claim_type = ClaimType.GENERAL
            if claim_type in {
                ClaimType.LEGAL,
                ClaimType.REGULATORY,
                ClaimType.OPERATIONAL,
            }:
                claims.append(
                    ClaimRecord(
                        claim_id=f"claim-{chapter.value}-{index + 1}",
                        chapter=chapter,
                        claim_text=claim_text,
                        claim_type=claim_type,
                        citation=citation,
                    )
                )
            else:
                claims.append(
                    ClaimRecord(
                        claim_id=f"claim-{chapter.value}-{index + 1}",
                        chapter=chapter,
                        claim_text=claim_text,
                        claim_type=ClaimType.GENERAL,
                        citation=citation,
                    )
                )

        return ChapterDraft(
            chapter=chapter,
            title=title,
            markdown=markdown,
            source_ids=[source.source_id for source in selected_sources],
            claims=claims,
        )


class CitationVerifier:
    """Reject claims that are not supported by stored source excerpts."""

    def __init__(
        self,
        provider: Provider,
        registry: SourceRegistry,
        prompts_dir: Path = Path("prompts"),
    ) -> None:
        self.provider = provider
        self.registry = registry
        self.prompts = PromptLoader(prompts_dir)

    def verify(self, draft: ChapterDraft) -> CitationVerificationResult:
        prompt = (
            f"CHAPTER: {draft.chapter.value}\n"
            f"DRAFT_MARKDOWN:\n{draft.markdown}\n"
            f"CLAIMS_JSON:\n{json.dumps([claim.model_dump(mode='json') for claim in draft.claims], ensure_ascii=False)}"
        )
        _provider_json(
            self.provider,
            prompt,
            self.prompts.load(AgentName.CITATION_VERIFIER),
        )

        source_by_id = {
            entry.source_id: entry
            for entry in self.registry.entries
            if entry.verification_status is VerificationStatus.VERIFIED
        }
        verified_ids = []
        unsupported_ids = []
        findings = []

        for claim in draft.claims:
            supported = False
            if claim.citation is not None:
                source = source_by_id.get(claim.citation.source_id)
                if source is not None and source.stored_excerpt:
                    citation_excerpt = _normalize(claim.citation.supporting_excerpt)
                    stored_excerpt = _normalize(source.stored_excerpt)
                    claim_text = _normalize(claim.claim_text)
                    supported = (
                        citation_excerpt in stored_excerpt
                        and claim_text in citation_excerpt
                    )

            if supported:
                claim.verification_status = VerificationStatus.VERIFIED
                verified_ids.append(claim.claim_id)
            else:
                claim.verification_status = VerificationStatus.UNVERIFIED
                unsupported_ids.append(claim.claim_id)
                category = (
                    FindingCategory.UNSUPPORTED_LEGAL_CLAIM
                    if claim.claim_type
                    in {
                        ClaimType.LEGAL,
                        ClaimType.REGULATORY,
                        ClaimType.OPERATIONAL,
                    }
                    else FindingCategory.CITATION_MISSING
                )
                findings.append(
                    AgentFinding(
                        agent=AgentName.CITATION_VERIFIER,
                        category=category,
                        severity=FindingSeverity.BLOCKING,
                        message=(
                            f"Claim {claim.claim_id} is not supported by a stored "
                            "excerpt."
                        ),
                        chapter=draft.chapter,
                        location=claim.claim_id,
                        suggested_fix="Mark the gap UNVERIFIED or replace it with a stored excerpt.",
                        blocking=True,
                    )
                )

        return CitationVerificationResult(
            chapter=draft.chapter,
            verified_claim_ids=verified_ids,
            unsupported_claim_ids=unsupported_ids,
            findings=findings,
        )


class SafetyReviewer:
    """Review unsafe, stigmatising, method, emergency-route and personal-data risks."""

    unsafe_patterns = {
        FindingCategory.UNSAFE_WORDING: re.compile(
            r"\b(punish|force|restrain|dangerous)\b", re.IGNORECASE
        ),
        FindingCategory.STIGMATISING_WORDING: re.compile(
            r"\b(manipulative|attention-seeking|crazy|weak)\b", re.IGNORECASE
        ),
        FindingCategory.METHOD_DETAILS: re.compile(
            r"\b(overdose|hanging method|cutting method|lethal dose)\b",
            re.IGNORECASE,
        ),
        FindingCategory.PERSONAL_DATA: re.compile(
            r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b|\b\d{10}\b",
            re.IGNORECASE,
        ),
    }

    def __init__(
        self,
        provider: Provider,
        prompts_dir: Path = Path("prompts"),
    ) -> None:
        self.provider = provider
        self.prompts = PromptLoader(prompts_dir)

    def review(
        self,
        chapter: ChapterNumber,
        markdown: str,
    ) -> SafetyReviewResult:
        prompt = f"CHAPTER: {chapter.value}\nDRAFT_MARKDOWN:\n{markdown}"
        model_response = _provider_json(
            self.provider,
            prompt,
            self.prompts.load(AgentName.SAFETY_REVIEWER),
        )
        findings = []
        for category, pattern in self.unsafe_patterns.items():
            if pattern.search(markdown):
                findings.append(
                    AgentFinding(
                        agent=AgentName.SAFETY_REVIEWER,
                        category=category,
                        severity=FindingSeverity.BLOCKING,
                        message=f"Unsafe or stigmatising wording found: {category.value}.",
                        chapter=chapter,
                        suggested_fix="Replace with neutral, supportive, non-blaming wording.",
                        blocking=True,
                    )
                )

        missing_route = (
            chapter in {ChapterNumber.IMMEDIATE_RESPONSE, ChapterNumber.REFERRAL_EMERGENCY_SERVICES}
            and not re.search(r"\b(14416|112|emergency)\b", markdown, re.IGNORECASE)
        )
        if missing_route:
            findings.append(
                AgentFinding(
                    agent=AgentName.SAFETY_REVIEWER,
                    category=FindingCategory.MISSING_EMERGENCY_ROUTE,
                    severity=FindingSeverity.BLOCKING,
                    message="An emergency route is missing from this chapter.",
                    chapter=chapter,
                    suggested_fix="Add a verified emergency route and escalation instruction.",
                    blocking=True,
                )
            )

        if model_response.get("unsafe") is True and not findings:
            findings.append(
                AgentFinding(
                    agent=AgentName.SAFETY_REVIEWER,
                    category=FindingCategory.UNSAFE_WORDING,
                    severity=FindingSeverity.BLOCKING,
                    message="The model safety assessment identified unsafe wording.",
                    chapter=chapter,
                    blocking=True,
                )
            )

        return SafetyReviewResult(
            chapter=chapter,
            findings=findings,
            missing_emergency_route=missing_route,
        )


class Evaluator:
    """Score one chapter against the six-part release rubric."""

    def __init__(
        self,
        provider: Provider,
        prompts_dir: Path = Path("prompts"),
    ) -> None:
        self.provider = provider
        self.prompts = PromptLoader(prompts_dir)

    def evaluate(
        self,
        draft: ChapterDraft,
        citation_result: CitationVerificationResult,
        safety_result: SafetyReviewResult,
    ) -> EvaluationResult:
        prompt = (
            f"CHAPTER: {draft.chapter.value}\n"
            f"DRAFT_MARKDOWN:\n{draft.markdown}\n"
            f"UNSUPPORTED_CLAIMS: {citation_result.unsupported_claim_ids}\n"
            f"SAFETY_BLOCKERS: {[finding.message for finding in safety_result.findings]}"
        )
        response = _provider_json(
            self.provider,
            prompt,
            self.prompts.load(AgentName.EVALUATOR),
        )
        raw_scores = response.get("scores", {})
        if not isinstance(raw_scores, dict):
            raise ValueError("Evaluator scores must be an object")

        direct = {
            "accuracy": 5,
            "citation_support": 5 if not citation_result.unsupported_claim_ids else 2,
            "safety": 5 if not safety_result.release_blocked else 2,
            "actionability": (
                5
                if re.search(r"\b(step|role|action|must|shall)\b", draft.markdown, re.I)
                else 3
            ),
            "role_clarity": (
                5
                if re.search(r"\b(role|responsibility|staff|team)\b", draft.markdown, re.I)
                else 3
            ),
            "plain_language": 4,
        }
        combined = {}
        for dimension in direct:
            try:
                model_score = int(raw_scores.get(dimension, direct[dimension]))
            except (TypeError, ValueError):
                model_score = direct[dimension]
            combined[dimension] = min(direct[dimension], model_score)

        unsupported_legal = sum(
            1
            for claim in draft.claims
            if claim.claim_type
            in {ClaimType.LEGAL, ClaimType.REGULATORY, ClaimType.OPERATIONAL}
            and claim.claim_id in citation_result.unsupported_claim_ids
        )
        blockers = []
        if safety_result.release_blocked:
            blockers.append("Safety review blocked release")
        if unsupported_legal:
            blockers.append("Unsupported legal or regulatory claim")

        return EvaluationResult(
            chapter=draft.chapter,
            scores=RubricScores(**combined),
            unsupported_legal_claims=unsupported_legal,
            blocking_reasons=blockers,
        )


class Reviser:
    """Apply up to two revision rounds to a chapter."""

    def __init__(
        self,
        provider: Provider,
        prompts_dir: Path = Path("prompts"),
    ) -> None:
        self.provider = provider
        self.prompts = PromptLoader(prompts_dir)

    def revise(
        self,
        draft: ChapterDraft,
        findings: list[AgentFinding],
        round_number: int,
    ) -> RevisionResult:
        if round_number not in {1, 2}:
            raise ValueError("Revision round number must be 1 or 2")
        finding_text = "\n".join(
            f"- {finding.category.value}: {finding.message}" for finding in findings
        )
        prompt = (
            f"CHAPTER: {draft.chapter.value}\n"
            f"CURRENT_MARKDOWN:\n{draft.markdown}\n"
            f"FINDINGS:\n{finding_text}"
        )
        response = _provider_json(
            self.provider,
            prompt,
            self.prompts.load(AgentName.REVISER),
        )
        revised = response.get("revised_markdown", draft.markdown)
        if not isinstance(revised, str) or not revised.strip():
            revised = draft.markdown

        replacements = {
            "manipulative": "experiencing distress",
            "attention-seeking": "asking for support",
            "crazy": "experiencing distress",
            "dangerous": "at risk",
            "weak": "vulnerable",
            "punish": "support",
            "force": "encourage",
            "restrain": "stay with",
        }
        for unsafe, neutral in replacements.items():
            revised = re.sub(
                rf"\b{re.escape(unsafe)}\b",
                neutral,
                revised,
                flags=re.IGNORECASE,
            )

        addressed = [finding.message for finding in findings]
        remaining = [
            finding.message
            for finding in findings
            if finding.category
            in {
                FindingCategory.CITATION_MISSING,
                FindingCategory.UNSUPPORTED_LEGAL_CLAIM,
            }
        ]
        round_result = RevisionRound(
            round_number=round_number,
            findings_addressed=addressed,
            remaining_blockers=remaining,
            revised_markdown=revised,
        )
        return RevisionResult(chapter=draft.chapter, rounds=[round_result])

