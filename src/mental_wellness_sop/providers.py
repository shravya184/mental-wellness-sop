"""Provider interface and deterministic/Groq implementations."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

import httpx

from .scenario_registry import assess_scenario_risk


class ProviderError(RuntimeError):
    """Base provider error with safe, non-secret messages."""


class MissingApiKeyError(ProviderError):
    """Raised when a real provider has no API key."""


class ProviderResponseError(ProviderError):
    """Raised when a provider response is invalid."""


class Provider(ABC):
    """Common interface for providers that return JSON objects."""

    @abstractmethod
    def generate_json(
        self,
        prompt: str,
        *,
        system_prompt: str = "",
    ) -> dict[str, Any]:
        """Generate and validate a JSON object for the supplied prompt."""


class MockProvider(Provider):
    """Deterministic, offline provider for fresh-clone and test runs."""

    def __init__(
        self,
        fixtures_dir: Path = Path("fixtures"),
        config_path: Path = Path("config/campus.json"),
    ) -> None:
        self.fixtures_dir = fixtures_dir
        self.config_path = config_path

    @staticmethod
    def _scenario_context(prompt: str) -> dict[str, Any]:
        match = re.search(
            r"(?m)^SCENARIO_CONTEXT_JSON:\s*(\{[^\r\n]*\})$",
            prompt,
        )
        if match is None:
            return {}
        try:
            context = json.loads(match.group(1))
        except json.JSONDecodeError as exc:
            raise ProviderResponseError(
                "Mock provider received invalid scenario context JSON"
            ) from exc
        if not isinstance(context, dict):
            raise ProviderResponseError(
                "Mock provider scenario context must be a JSON object"
            )
        return context

    @staticmethod
    def _scenario_application(
        chapter_number: str,
        context: dict[str, Any],
    ) -> str:
        scenario_text = context.get("scenario_text")
        if not isinstance(scenario_text, str) or not scenario_text:
            return ""
        assessment = context.get("risk_assessment")
        if not isinstance(assessment, dict):
            assessment = assess_scenario_risk(scenario_text).model_dump(mode="json")
        risk_indicators = assessment.get("risk_indicators", [])
        if not isinstance(risk_indicators, list):
            risk_indicators = []
        suicidal_risk_disclosed = any(
            indicator in {"current suicidal thoughts", "recent attempt"}
            for indicator in risk_indicators
        )
        emergency_required = bool(
            assessment.get("emergency_response_required")
        )

        topics = assessment.get("topics")
        if not isinstance(topics, list) or not topics:
            topics = ["reported wellbeing concern"]
        topic_summary = ", ".join(str(topic) for topic in topics)
        indicators = assessment.get("risk_indicators")
        if not isinstance(indicators, list) or not indicators:
            indicators = ["no explicit safety indicators were supplied"]
        indicator_summary = ", ".join(str(item) for item in indicators)
        missing = assessment.get("missing_information")
        if not isinstance(missing, list):
            missing = []
        missing_summary = (
            ", ".join(str(item) for item in missing)
            if missing
            else "none identified by the preflight rules"
        )
        classification = str(assessment.get("classification", "uncertain"))
        triage_level = assessment.get("triage_level")
        triage_summary = (
            f"Level {triage_level}"
            if triage_level in {1, 2, 3}
            else "unconfirmed"
        )
        if classification == "level_3" or emergency_required:
            follow_up_timeline = (
                "After emergency handover, at the time agreed with the receiving "
                "qualified professional."
            )
        elif classification == "level_2":
            follow_up_timeline = (
                "Set with the qualified professional after urgent assessment."
            )
        elif classification == "level_1":
            follow_up_timeline = (
                "Agree an individualized first contact with the student and counsellor."
            )
        else:
            follow_up_timeline = (
                "Set only after human safety review; shorten if concerns increase."
            )
        lower_scenario = scenario_text.lower()
        if emergency_required:
            topic_detail = f" ({topic_summary})" if assessment.get("topics") else ""
            scenario_focus = (
                f"high-urgency safety concern{topic_detail}; maintain continuous "
                "staff support, activate the verified emergency response route, "
                "and coordinate qualified assessment"
            )
        elif suicidal_risk_disclosed and "peer concern" in topics:
            scenario_focus = (
                "peer report of a recent attempt; treat the report as urgent, "
                "have an adult staff member support the student, and do not assign "
                "the peer responsibility for safety"
            )
        elif suicidal_risk_disclosed:
            scenario_focus = (
                "suicide-risk disclosure; keep the person supported, involve a "
                "qualified professional promptly, and use emergency escalation "
                "whenever immediate danger is present"
            )
        elif any(term in lower_scenario for term in ("bully", "harass", "discriminat")):
            scenario_focus = (
                "bullying or harassment report; protect the student's immediate "
                "wellbeing, preserve factual details, and use the institution's "
                "authorized reporting route without investigating in the moment"
            )
        elif any(term in lower_scenario for term in ("exam", "academic", "coursework", "grade")):
            scenario_focus = (
                "academic pressure; acknowledge the distress, offer counselling, "
                "and coordinate an appropriate academic-support contact"
            )
        elif any(term in lower_scenario for term in ("panic", "anxious", "anxiety")):
            scenario_focus = (
                "panic-like distress; offer a calm supervised space, check for "
                "medical danger, and arrange qualified assessment without diagnosing"
            )
        else:
            scenario_focus = (
                f"{topic_summary}; tailor support to the reported circumstances "
                "and reassess safety if information changes"
            )

        chapter_guidance = {
            "1": (
                f"Apply this chapter to {scenario_focus}. Treat the report as "
                "fictional context rather than a diagnosis."
            ),
            "2": (
                "Scenario details are not legal evidence. Keep factual and legal "
                "statements grounded in the verified excerpts, and have local "
                "counsel confirm any institution-specific interpretation."
            ),
            "3": (
                f"For {scenario_focus}, the first receiving staff member "
                "acknowledges and checks immediate safety; the designated crisis "
                "lead coordinates authorized staff; a qualified professional "
                "owns assessment; a follow-up coordinator owns continuity."
            ),
            "4": (
                f"For {scenario_focus}, record only observed changes and the "
                "student's own words; escalate immediate danger without waiting "
                "for routine approval."
            ),
            "5": (
                f"DESIGN DECISION — Preflight classification: {classification} "
                f"({triage_summary}). "
                f"Indicators: {indicator_summary}. Missing information: "
                f"{missing_summary}. Recheck the level when new facts emerge; "
                "uncertainty requires prompt human safety review."
            ),
            "6": (
                f"Scenario focus: {scenario_focus}. Preflight classification: "
                f"{classification} ({triage_summary}). "
                + (
                    "This Level 3 safety signal activates the verified 112 route now; "
                    "never leave the student alone while help is arranged."
                    if emergency_required
                    else "If immediate danger, inability to stay safe, a recent "
                    "attempt, or medical emergency is present, use the verified "
                    "emergency route now."
                )
            ),
            "7": (
                f"For {scenario_focus}, use urgent qualified assessment when "
                f"indicated by {classification}; "
                + (
                    "call verified 112 now and never leave the student alone; "
                    "complete a named-person handoff."
                    if emergency_required
                    else "use the verified emergency route for immediate danger "
                    "and complete a named-person handoff."
                )
            ),
            "8": (
                f"Document the facts and actions for {scenario_focus}; limit "
                "access to authorized personnel and record the reason for any "
                "disclosure."
            ),
            "9": (
                f"Have the designated welfare lead coordinate communication for "
                f"{scenario_focus}; contact a parent or guardian only when "
                "appropriate and legally permitted."
            ),
            "10": (
                f"Set the first follow-up for {scenario_focus} according to the "
                "assessed urgency and qualified professional's plan; escalate "
                "worsening safety concerns immediately and document case closure."
            ),
            "11": (
                f"Use {scenario_focus} as a fictional role-play; rehearse the "
                "first response, escalation handoff, documentation, and follow-up."
            ),
        }
        guidance = chapter_guidance.get(chapter_number)
        if guidance is None:
            raise ProviderResponseError(
                f"Mock drafter received unsupported chapter {chapter_number}"
            )
        if chapter_number == "7":
            guidance += (
                " After emergency handover, the assigned coordinator records "
                "the receiving service and confirms the next support contact."
            )
        if chapter_number == "8":
            return (
                "\n\n## Documentation and Reporting\n\n"
                "DESIGN DECISION — Use this minimum-necessary operational record; "
                "the institution must confirm the authorized record system and access list.\n\n"
                "- Date and time of the incident and each action.\n"
                "- Person receiving the report and the reporting route.\n"
                "- Factual observations and the student's own statements.\n"
                "- Initial risk assessment, its source, missing information, and reassessments.\n"
                "- Actions taken with timestamps; people and services contacted.\n"
                "- Referrals, escalation decisions, and the factual reason for each decision.\n"
                "- Follow-up owner and planned contact date; record the outcome and case closure.\n"
                f"\nScenario focus: {scenario_focus}. Restrict access to authorized "
                "personnel and omit unnecessary sensitive details."
            )
        if chapter_number == "10":
            return (
                "\n\n## Follow-up Plan\n\n"
                "DESIGN DECISION — The named support owner and qualified professional "
                "set the exact contact schedule for local services and the assessed urgency.\n\n"
                f"- **Who contacts:** [Counsellor / Follow-up Coordinator] contacts "
                f"the student about {scenario_focus}.\n"
                f"- **First contact:** {follow_up_timeline}\n"
                "- **Coordination:** [Follow-up Coordinator] confirms counselling or "
                "professional-support access and the student's agreed support plan.\n"
                "- **Monitoring:** Record agreed check-ins and any change in safety "
                "or support needs; the qualified professional reviews ongoing concerns.\n"
                "- **Worsening:** If immediate danger, inability to stay safe, a recent "
                "attempt, or medical emergency arises, call verified 112 without delay.\n"
                "- **Closure:** [Follow-up Coordinator] records the outcome and "
                "closes the case only after the handoff and planned follow-up are documented.\n"
                f"- **Open safety questions:** {missing_summary}."
            )
        if chapter_number == "7":
            emergency_instructions = (
                "The preflight identifies a Level 3 safety signal: the first "
                "available staff member calls verified 112 immediately; do not "
                "wait for routine approval or for the crisis lead to become "
                "available; never leave the student alone while help is arranged. "
                "One staff member stays with the student, and the "
                "[Designated Crisis Response Lead] assigns another staff member "
                "to coordinate the factual location and risk handoff to responders."
                if emergency_required
                else "If imminent danger, inability to stay safe, a recent attempt, "
                "or medical emergency is present, the first available staff member "
                "calls verified 112 immediately; do not wait for routine approval "
                "or for the crisis lead to become available. One staff member stays "
                "with the student. The [Designated Crisis Response Lead] assigns "
                "another staff member to coordinate the factual location and risk "
                "handoff to responders."
            )
            return (
                "\n\n## Emergency escalation and handoff\n\n"
                "DESIGN DECISION — "
                + emergency_instructions
                + " After handover, [Follow-up Coordinator] records the "
                "receiving service and confirms the next support contact.\n\n"
                f"Scenario-specific route: {guidance}"
            )
        return (
            "\n\n### Scenario-specific application\n"
            f"{guidance}"
        )

    @staticmethod
    def _scenario_action_plan(context: dict[str, Any]) -> list[dict[str, Any]]:
        scenario_text = context.get("scenario_text")
        if not isinstance(scenario_text, str) or not scenario_text:
            return []
        assessment = context.get("risk_assessment")
        if not isinstance(assessment, dict):
            assessment = assess_scenario_risk(scenario_text).model_dump(mode="json")
        classification = str(assessment.get("classification", "uncertain"))
        emergency_required = bool(
            assessment.get("emergency_response_required")
        )
        risk_indicators = assessment.get("risk_indicators", [])
        if not isinstance(risk_indicators, list):
            risk_indicators = []
        suicidal_risk_disclosed = any(
            indicator in {"current suicidal thoughts", "recent attempt"}
            for indicator in risk_indicators
        )
        topics = assessment.get("topics", [])
        if not isinstance(topics, list):
            topics = []
        lower_scenario = scenario_text.lower()
        if emergency_required:
            focus_action = (
                "Stay with the student and never leave them alone. Call verified "
                "112 now, maintain support until responders take over, and involve "
                "a qualified professional without delaying emergency assistance."
            )
        elif suicidal_risk_disclosed and "peer concern" in topics:
            focus_action = (
                "Treat the peer's report as urgent; the receiving staff member "
                "supports the student and promptly involves a qualified professional. "
                "Do not assign the reporting peer responsibility for safety."
            )
        elif suicidal_risk_disclosed:
            focus_action = (
                "Stay with the student and promptly involve a qualified mental "
                "health professional; do not treat missing safety facts as reassurance."
            )
        elif any(term in lower_scenario for term in ("bully", "harass", "discriminat")):
            focus_action = (
                "Move the conversation to a private, supervised setting; reduce "
                "contact with the reported source of harm when safe; preserve "
                "the student's words without investigating."
            )
        elif any(term in lower_scenario for term in ("exam", "academic", "coursework", "grade")):
            focus_action = (
                "Acknowledge exam-related distress, ask about immediate safety, "
                "and offer counselling plus an authorized academic-support contact."
            )
        elif any(term in lower_scenario for term in ("panic", "anxious", "anxiety")):
            focus_action = (
                "Offer a calm, supervised space; ask what support is wanted; "
                "check for medical danger and summon qualified medical help if indicated."
            )
        else:
            focus_action = (
                "Acknowledge the reported concern, establish immediate safety "
                "facts, and arrange support matched to the student's stated needs."
            )

        if classification == "level_3" or emergency_required:
            professional_timeline = "Immediately; emergency care takes priority."
            lead_timeline = "Now; do not wait for routine approval."
            follow_up_timeline = (
                "After emergency handover, at the time agreed with the receiving "
                "qualified professional."
            )
        elif classification == "level_2":
            professional_timeline = "Immediately under the urgent referral pathway."
            lead_timeline = "Immediately; maintain support until handoff."
            follow_up_timeline = (
                "Set with the qualified professional after urgent assessment."
            )
        elif classification == "level_1":
            professional_timeline = (
                "Same day or the locally approved non-emergency timeframe."
            )
            lead_timeline = "Promptly after the immediate safety check."
            follow_up_timeline = (
                "Agree an individualized first contact with the student and counsellor."
            )
        else:
            professional_timeline = (
                "Promptly; clarify safety before assigning a low-risk pathway."
            )
            lead_timeline = "Immediately while uncertainty is clarified."
            follow_up_timeline = (
                "Set only after human safety review; shorten if concerns increase."
            )

        return [
            {
                "step": 1,
                "responsible_person": "[Person Receiving the Report]",
                "action_required": (
                    "Acknowledge the concern, remain present, and check immediate "
                    "safety. " + focus_action
                ),
                "who_to_inform": (
                    "[Designated Crisis Response Lead] and [Qualified Counsellor]; "
                    + (
                        "call verified 112 immediately; do not wait for routine approval."
                        if emergency_required
                        else "call verified 112 immediately for imminent danger or "
                        "medical emergency."
                    )
                ),
                "timeline": "Immediately; emergency action never waits for routine approval.",
                "expected_outcome": (
                    "Concern acknowledged; immediate safety needs identified; "
                    "student not left unsupported."
                ),
            },
            {
                "step": 2,
                "responsible_person": "[Designated Crisis Response Lead]",
                "action_required": (
                    "Confirm the known facts, identify missing safety information, "
                    "assign one qualified assessor, and activate emergency response "
                    + (
                        "now based on the Level 3 preflight."
                        if emergency_required
                        else "if immediate danger is reported."
                    )
                ),
                "who_to_inform": (
                    "[Student Welfare Officer], [Qualified Mental Health Professional], "
                    "and emergency services when indicated."
                ),
                "timeline": lead_timeline,
                "expected_outcome": (
                    "A named lead, response level, and next action are established "
                    "without treating uncertainty as low risk."
                ),
            },
            {
                "step": 3,
                "responsible_person": "[Qualified Mental Health Professional]",
                "action_required": (
                    "Conduct an assessment within professional scope; identify "
                    "urgent support needs and arrange referral. Staff without "
                    "clinical qualifications do not diagnose. "
                    + (
                        "Emergency assistance via verified 112 is already required."
                        if emergency_required
                        else ""
                    )
                ),
                "who_to_inform": (
                    "[Designated Crisis Response Lead]; contact 112 for imminent "
                    "danger, inability to stay safe, recent attempt, or medical emergency."
                    + (
                        " The Level 3 preflight also activates the verified 112 route now."
                        if emergency_required
                        else ""
                    )
                ),
                "timeline": professional_timeline,
                "expected_outcome": "Appropriate professional assessment and referral plan.",
            },
            {
                "step": 4,
                "responsible_person": "[Designated Crisis Response Lead]",
                "action_required": (
                    "Coordinate the scenario-specific support and named handoff. "
                    "For emergencies, the first available staff member calls 112, "
                    "a second staff member stays with the student, and the lead "
                    "coordinates responder communication."
                ),
                "who_to_inform": (
                    "[Emergency Medical Services] when indicated; parent or "
                    "guardian only when appropriate and legally permitted."
                ),
                "timeline": "Immediately for emergency indicators; otherwise according to assessed urgency.",
                "expected_outcome": (
                    "Support and referral are coordinated; emergency responders "
                    "receive a concise factual handoff when called."
                ),
            },
            {
                "step": 5,
                "responsible_person": "[Assigned Case Coordinator]",
                "action_required": (
                    "Record date/time, reporter, factual observations and statements, "
                    "risk assessment source, timed actions, contacts, referral, "
                    "escalation decisions and rationale, and follow-up owner/date."
                ),
                "who_to_inform": "[Authorized Records Custodian] only.",
                "timeline": "As soon as practicable after immediate safety actions.",
                "expected_outcome": (
                    "Factual, time-stamped, minimum-necessary record stored for "
                    "authorized access."
                ),
            },
            {
                "step": 6,
                "responsible_person": "[Follow-up Coordinator]",
                "action_required": (
                    "Agree the first contact and ongoing support with the student "
                    "and qualified professional; monitor for worsening; escalate "
                    "immediate danger to 112; record outcome and case closure."
                ),
                "who_to_inform": (
                    "[Designated Crisis Response Lead] and authorized support "
                    "personnel on a need-to-know basis."
                ),
                "timeline": follow_up_timeline,
                "expected_outcome": (
                    "A named follow-up plan, escalation route, and documented outcome."
                ),
            },
        ]

    @staticmethod
    def _scenario_workflow(
        context: dict[str, Any],
        action_plan: list[dict[str, Any]],
    ) -> dict[str, Any]:
        scenario_text = str(context.get("scenario_text", "")).strip()
        assessment = context.get("risk_assessment")
        if not isinstance(assessment, dict):
            if scenario_text:
                assessment = assess_scenario_risk(
                    scenario_text
                ).model_dump(mode="json")
            else:
                assessment = {
                    "classification": "uncertain",
                    "triage_level": None,
                    "main_concern": "No matching template; human review required",
                    "emergency_response_required": False,
                }

        classification = str(assessment.get("classification", "uncertain"))
        concern = str(
            assessment.get(
                "main_concern",
                "No matching template; human review required",
            )
        )
        triage_level = (
            f"Level {assessment['triage_level']}"
            if assessment.get("triage_level") in {1, 2, 3}
            else "Unconfirmed — human review required"
        )
        first_responder = (
            action_plan[0]["responsible_person"]
            if action_plan
            else "[Person Receiving the Report]"
        )
        emergency_required = (
            bool(assessment.get("emergency_response_required"))
            or classification == "level_3"
        )
        trigger_conditions = [
            "Level 3 or high-urgency safety signal identified by the analyzer",
            "Call verified 112 immediately; do not wait for routine approval",
            "Never leave the student alone while emergency help is arranged",
        ] if emergency_required else [
            "New evidence of imminent danger",
            "Inability to stay safe",
            "A recent attempt or medical emergency",
        ]
        parent_recommended = bool(
            classification in {"level_2", "level_3"}
        )
        if parent_recommended:
            parent_recommendation = (
                "Consider guardian involvement only after professional and "
                "safeguarding review of age, consent, confidentiality and safety."
            )
        else:
            parent_recommendation = (
                "No automatic guardian involvement. Use the student's consent "
                "and institutional safeguarding advice before any communication."
            )

        rich_steps = []
        for index, step in enumerate(action_plan, start=1):
            role = str(step.get("responsible_person", "")).strip()
            next_role = (
                str(action_plan[index]["responsible_person"]).strip()
                if index < len(action_plan)
                else "[Follow-up Coordinator]"
            )
            rich_steps.append(
                {
                    "step": index,
                    "responsible_person": role,
                    "action_required": str(step.get("action_required", "")),
                    "who_to_inform": str(step.get("who_to_inform", "")),
                    "timeline": str(step.get("timeline", "")),
                    "expected_outcome": str(step.get("expected_outcome", "")),
                    "precautions": (
                        "Avoid diagnosing, promising confidentiality that cannot be kept, "
                        "or delaying emergency support for administrative approval."
                    ),
                    "next_responsible_role": next_role,
                    "inform_roles": [
                        item.strip()
                        for item in str(step.get("who_to_inform", "")).split(";")
                        if item.strip()
                    ],
                }
            )

        return {
            "scenario": scenario_text,
            "identified_concern": concern,
            "triage_level": triage_level,
            "first_responder": first_responder,
            "action_steps": rich_steps,
            "emergency_escalation": {
                "required": emergency_required,
                "trigger_conditions": trigger_conditions,
                "responsible_role": "[Designated Crisis Response Lead]",
            },
            "parent_guardian_communication": {
                "recommendation": parent_recommendation,
                "considerations": [
                    "Student age and legal status",
                    "Consent and confidentiality",
                    "Applicable safeguarding requirements",
                    "Potential additional safety risk",
                    "Professional and institutional advice",
                ],
            },
            "documentation": [
                "Record date and time, the person receiving the report and factual observations.",
                "Record the initial and reassessed risk level, actions and timestamps.",
                "Record referrals, escalation decisions and their reason.",
                "Restrict access to authorized personnel and document follow-up ownership.",
            ],
            "follow_up": [
                "Name one follow-up coordinator.",
                "Set the first contact according to the assessed urgency.",
                "Monitor for worsening concerns and escalate immediately if required.",
                "Record the outcome and close the case only after handoff and follow-up.",
            ],
        }

    @staticmethod
    def _rank_source_ids(prompt: str, scenario_text: str) -> list[str]:
        blocks = re.split(r"(?m)(?=^SOURCE_ID:\s*)", prompt)
        stop_words = {
            "about", "after", "because", "before", "being", "from",
            "have", "into", "that", "their", "there", "these", "they",
            "this", "through", "with", "without", "would",
        }
        keywords = {
            token
            for token in re.findall(r"[a-z]{4,}", scenario_text.lower())
            if token not in stop_words
        }
        ranked = []
        for order, block in enumerate(blocks):
            source_match = re.search(r"(?m)^SOURCE_ID:\s*(.+)$", block)
            if source_match is None:
                continue
            source_id = source_match.group(1).strip()
            source_text = block.lower()
            relevance = sum(keyword in source_text for keyword in keywords)
            ranked.append((-relevance, order, source_id))
        return [
            source_id
            for _, _, source_id in sorted(ranked)
        ]

    def _campus_emergency_contact(self) -> str:
        try:
            config = json.loads(self.config_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError) as exc:
            raise ProviderResponseError(
                f"Campus config could not be loaded: {self.config_path}"
            ) from exc
        value = config.get("campus_emergency_contact")
        if not isinstance(value, str):
            raise ProviderResponseError(
                "Campus config campus_emergency_contact must be a string"
            )
        return value.strip()

    def _role_titles(self) -> dict[str, str]:
        try:
            config = json.loads(self.config_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError) as exc:
            raise ProviderResponseError(
                f"Campus config could not be loaded: {self.config_path}"
            ) from exc
        roles = config.get("roles", {})
        if not isinstance(roles, dict):
            raise ProviderResponseError("Campus config roles must be an object")
        result = {}
        for role_id in (
            "student_well_being_lead",
            "gatekeeper",
            "mental_health_professional",
            "incident_lead",
            "referral_coordinator",
            "follow_up_lead",
            "records_custodian",
            "communications_lead",
        ):
            role = roles.get(role_id, {})
            if not isinstance(role, dict):
                role = {}
            for position in ("primary", "backup"):
                value = role.get(position, "")
                result[f"{role_id}_{position}"] = (
                    value.strip()
                    if isinstance(value, str)
                    else ""
                )
        return result

    def generate_json(
        self,
        prompt: str,
        *,
        system_prompt: str = "",
    ) -> dict[str, Any]:
        normalized_system = system_prompt.lower()
        scenario_context = self._scenario_context(prompt)
        scenario_text = scenario_context.get("scenario_text", "")
        if "researcher" in normalized_system:
            source_ids = self._rank_source_ids(
                prompt,
                scenario_text if isinstance(scenario_text, str) else "",
            )
            return {"source_ids": source_ids}

        if "drafter" in normalized_system:
            chapter_number = re.search(r"(?m)^CHAPTER_NUMBER:\s*(\d+)", prompt)
            if chapter_number is None:
                raise ProviderResponseError(
                    "Mock drafter prompt did not contain a chapter number"
                )
            fixture_path = self.fixtures_dir / "mock_drafts.json"
            try:
                fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
            except (FileNotFoundError, json.JSONDecodeError, OSError) as exc:
                raise ProviderResponseError(
                    f"Mock drafter fixture could not be loaded: {fixture_path}"
                ) from exc
            chapter = chapter_number.group(1)
            chapter_fixture = fixture.get(chapter)
            if not isinstance(chapter_fixture, dict):
                raise ProviderResponseError(
                    f"Mock drafter fixture did not contain chapter {chapter}"
                )
            campus_contact = self._campus_emergency_contact()
            if not campus_contact:
                campus_contact = "[TO BE FILLED — BLOCKS RELEASE]"
            rendered = json.dumps(chapter_fixture, ensure_ascii=False)
            rendered = rendered.replace(
                "{{CAMPUS_EMERGENCY_CONTACT}}",
                campus_contact,
            )
            for role_id, title in self._role_titles().items():
                rendered = rendered.replace(
                    "{{" + role_id.upper() + "}}",
                    title or "[TO BE FILLED — BLOCKS RELEASE]",
                )
            response = json.loads(rendered)
            if isinstance(scenario_text, str):
                response["markdown"] += self._scenario_application(
                    chapter,
                    scenario_context,
                )
            rich_action_plan = (
                self._scenario_action_plan(scenario_context)
                if chapter == "6"
                else []
            )
            if chapter == "6":
                workflow = self._scenario_workflow(
                    scenario_context,
                    rich_action_plan,
                )
                response["scenario_workflow"] = workflow
                response["action_plan"] = workflow["action_steps"]
            else:
                response["action_plan"] = []
            response["demonstration_output"] = True
            return response

        if "citation verifier" in normalized_system:
            return {"model_assessment": "authoritative"}

        if "safety reviewer" in normalized_system:
            unsafe_terms = (
                "manipulative",
                "dangerous",
                "crazy",
                "attention-seeking",
                "weak",
                "punish",
            )
            markdown_match = re.search(
                r"(?ms)^DRAFT_MARKDOWN:\s*(.*)$",
                prompt,
            )
            review_text = (
                markdown_match.group(1) if markdown_match is not None else prompt
            )
            return {
                "unsafe": any(term in review_text.lower() for term in unsafe_terms)
            }

        if "evaluator" in normalized_system:
            return {
                "scores": {
                    "accuracy": 5,
                    "citation_support": 5,
                    "safety": 5,
                    "actionability": 5,
                    "role_clarity": 5,
                    "plain_language": 5,
                }
            }

        if "reviser" in normalized_system:
            current_match = re.search(
                r"(?ms)^CURRENT_MARKDOWN:\s*(.+?)\nFINDINGS:",
                prompt,
            )
            current = current_match.group(1).strip() if current_match else prompt
            return {"revised_markdown": current}

        digest = hashlib.sha256(
            (system_prompt + "\0" + prompt).encode("utf-8")
        ).hexdigest()
        return {
            "provider": "mock",
            "request_digest": digest,
            "content": {
                "status": "deterministic",
            },
        }


def _parse_env_file(path: Path) -> dict[str, str]:
    """Read simple KEY=VALUE entries without importing a dotenv dependency."""

    values: dict[str, str] = {}
    if not path.is_file():
        return values

    for line_number, raw_line in enumerate(
        path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            raise ProviderError(f"Invalid environment entry on line {line_number}")
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key] = value
    return values


def load_provider_env(env_path: Path = Path(".env")) -> dict[str, str]:
    """Load provider settings from process environment and an optional .env file."""

    file_values = _parse_env_file(env_path)
    result = {
        "GROQ_API_KEY": os.environ.get(
            "GROQ_API_KEY", file_values.get("GROQ_API_KEY", "")
        ),
        "GROQ_MODEL": os.environ.get("GROQ_MODEL", file_values.get("GROQ_MODEL", "")),
    }
    return result


class GroqProvider(Provider):
    """Groq chat-completions provider using httpx."""

    endpoint = "https://api.groq.com/openai/v1/chat/completions"

    def __init__(
        self,
        api_key: str,
        model: str,
        *,
        timeout_seconds: float = 30.0,
        max_retries: int = 2,
        request_interval_seconds: float = 1.0,
        client: httpx.Client | None = None,
    ) -> None:
        if not api_key.strip():
            raise MissingApiKeyError(
                "GROQ_API_KEY is missing; set it in .env or the process environment"
            )
        if not model.strip():
            raise ProviderError(
                "GROQ_MODEL is missing; set it in .env or the process environment"
            )
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be greater than zero")
        if max_retries < 0:
            raise ValueError("max_retries cannot be negative")
        if request_interval_seconds < 0:
            raise ValueError("request_interval_seconds cannot be negative")

        self.api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.request_interval_seconds = request_interval_seconds
        self._client = client
        self._last_request_at: float | None = None

    def generate_json(
        self,
        prompt: str,
        *,
        system_prompt: str = "",
    ) -> dict[str, Any]:
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "max_tokens": 4096,
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        response = self._post_with_retries(payload, headers)
        try:
            body = response.json()
        except (json.JSONDecodeError, ValueError) as exc:
            raise ProviderResponseError("Groq returned invalid JSON") from exc

        try:
            content = body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderResponseError(
                "Groq response did not contain message content"
            ) from exc

        try:
            parsed = json.loads(content)
        except (json.JSONDecodeError, TypeError) as exc:
            raise ProviderResponseError(
                "Groq message content was not valid JSON"
            ) from exc
        if not isinstance(parsed, dict):
            raise ProviderResponseError("Groq JSON content must be an object")
        return parsed

    def _post_with_retries(
        self,
        payload: dict[str, Any],
        headers: dict[str, str],
    ) -> httpx.Response:
        client = self._client or httpx.Client(timeout=self.timeout_seconds)
        owns_client = self._client is None
        try:
            for attempt in range(self.max_retries + 1):
                try:
                    self._wait_for_request_slot()
                    response = client.post(
                        self.endpoint,
                        json=payload,
                        headers=headers,
                        timeout=self.timeout_seconds,
                    )
                    if response.status_code in {429, 500, 502, 503, 504}:
                        if attempt < self.max_retries:
                            retry_after = (
                                self._retry_after_seconds(response)
                                if response.status_code == 429
                                else None
                            )
                            time.sleep(
                                retry_after
                                if retry_after is not None
                                else 2**attempt
                            )
                            continue
                    response.raise_for_status()
                    return response
                except httpx.TimeoutException as exc:
                    if attempt < self.max_retries:
                        time.sleep(2**attempt)
                        continue
                    raise ProviderError("Groq request timed out") from exc
                except httpx.TransportError as exc:
                    if attempt < self.max_retries:
                        time.sleep(2**attempt)
                        continue
                    raise ProviderError("Groq transport request failed") from exc
                except httpx.HTTPStatusError as exc:
                    detail = exc.response.text.strip()
                    raise ProviderError(
                        f"Groq request failed with HTTP "
                        f"{exc.response.status_code}"
                        f"{': ' + detail if detail else ''}"
                    ) from exc
        finally:
            if owns_client:
                client.close()

        raise ProviderError("Groq request failed")

    def _wait_for_request_slot(self) -> None:
        if self.request_interval_seconds == 0:
            return
        now = time.monotonic()
        if self._last_request_at is not None:
            remaining = (
                self.request_interval_seconds - (now - self._last_request_at)
            )
            if remaining > 0:
                time.sleep(remaining)
                now = time.monotonic()
        self._last_request_at = now

    @staticmethod
    def _retry_after_seconds(response: httpx.Response) -> float | None:
        value = response.headers.get("Retry-After")
        if value is None:
            return None
        try:
            seconds = float(value)
        except ValueError:
            try:
                retry_at = parsedate_to_datetime(value)
            except (TypeError, ValueError):
                return None
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=timezone.utc)
            return max(
                0.0,
                (retry_at - datetime.now(timezone.utc)).total_seconds(),
            )
        return seconds if seconds >= 0 else None


def create_provider(
    provider_name: str,
    *,
    env_path: Path = Path(".env"),
) -> Provider:
    """Create a provider from a supported name."""

    normalized = provider_name.strip().lower()
    if normalized == "mock":
        return MockProvider()
    if normalized != "groq":
        raise ProviderError(f"Unsupported provider: {provider_name}")

    settings = load_provider_env(env_path)
    return GroqProvider(
        api_key=settings["GROQ_API_KEY"],
        model=settings["GROQ_MODEL"],
    )

