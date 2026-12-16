"""Validate user-provided synthetic scenarios and assess initial safety risk."""

from __future__ import annotations

import re

from .models import ScenarioRiskAssessment, ScenarioRiskLevel


_PERSONAL_DATA_PATTERNS = (
    re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b"),
    re.compile(r"(?<!\d)(?:\+?\d[\s().-]*){10,15}(?!\d)"),
    re.compile(
        r"\b(?:(?:student|patient|case)\s+)?"
        r"(?:id|identifier|roll|registration)(?:\s+(?:number|no\.?))?"
        r"\s*[:#-]?\s*[\w-]{4,}",
        re.IGNORECASE,
    ),
)

MAX_SCENARIO_LENGTH = 4000

_RECENT_ATTEMPT_PATTERN = re.compile(
    r"\b(?:"
    r"recent(?:ly)?\s+attempt(?:ed)?"
    r"|(?:(?:recent(?:ly)?|just|today|yesterday|earlier)\s+)?"
    r"(?:tried|trying|attempted|attempting)\s+(?:to\s+)?"
    r"(?:end(?:ing)?|tak(?:e|ing))\s+(?:(?:their|his|her|my|one's)\s+)?(?:own\s+)?life"
    r"|(?:tried|trying|attempted|attempting)\s+(?:a\s+)?suicide"
    r"|suicide\s+attempt(?:ed)?|attempt\s+at\s+suicide"
    r"|attempt\s+on\s+(?:(?:their|his|her|my|one's)\s+)?(?:own\s+)?life"
    r"|(?:made|had)\s+(?:a|an)\s+(?:recent\s+)?(?:suicide\s+)?attempt\b"
    r"|(?:survived)\s+(?:a\s+)?(?:suicide\s+)?attempt"
    r"|(?:tried|trying|attempted|attempting)\s+to\s+(?:kill|harm|hurt|injure)\s+"
    r"(?:themself|themselves|himself|herself|myself)"
    r")\b",
    re.I,
)
_ACUTE_SUICIDE_RISK_PATTERN = re.compile(
    r"\b(?:"
    r"(?:want|wants|wanted|wanting|wish|wishes|wished|wishing)\s+to\s+die"
    r"|wish(?:es|ed)?\s+(?:they|he|she|i)\s+(?:were|was)\s+dead"
    r"|(?:does\s+not|doesn't|do\s+not|don't|did\s+not|didn't|no\s+longer|not)\s+"
    r"want(?:s|ing)?\s+to\s+(?:live|be\s+alive|be\s+here|wake\s+up)"
    r"|better\s+off\s+dead|better\s+off\s+without\s+(?:me|them|him|her)"
    r"|(?:want|wants|wanted|going|plans?|planning|threaten(?:s|ed|ing)?|intends?|intending)\s+"
    r"to\s+(?:kill|end)\s+(?:themself|themselves|himself|herself|myself|"
    r"(?:(?:their|his|her|my|one's)\s+)?(?:own\s+)?life|it\s+all)"
    r"|(?:thinking\s+(?:about|of)|thoughts?\s+of)\s+ending\s+"
    r"(?:(?:their|his|her|my|one's)\s+)?(?:own\s+)?life"
    r"|(?:(?:at|high)\s+)?risk\s+of\s+suicide|suicid\w*\s+(?:risk|intent|plan)"
    r"|suicide\s+note|end(?:ing)?\s+it\s+all"
    r")\b",
    re.I,
)
_SUICIDAL_THOUGHT_PATTERNS = (
    _ACUTE_SUICIDE_RISK_PATTERN,
    re.compile(
        r"\b(suicidal thoughts?|thoughts? of suicide|thinking (?:about|of) suicide|"
        r"talking (?:about|of) suicide|mentions? suicide|"
        r"suicid\w* ideation|suicidal|suicide)\b",
        re.I,
    ),
)
_IMMEDIATE_DANGER_PATTERN = re.compile(
    r"\b(?:"
    r"imminent\s+(?:danger|risk)|immediate\s+(?:danger|risk)"
    r"|in\s+danger\s+right\s+now|unsafe\s+right\s+now"
    r"|(?:unable|not\s+able|cannot|can't|couldn't|could\s+not|won't|will\s+not)\s+"
    r"(?:to\s+)?(?:stay|keep(?:ing)?)\s+"
    r"(?:(?:themself|themselves|himself|herself|myself)\s+)?safe"
    r"|(?:can|could|is|are)\s+no\s+longer\s+(?:stay\s+)?safe"
    r"|no\s+longer\s+able\s+to\s+stay\s+safe"
    r"|(?:not|un)safe\s+(?:to\s+be\s+)?(?:left\s+)?alone"
    r"|(?:cannot|can't)\s+be\s+left\s+alone"
    r")\b",
    re.I,
)
_MEDICAL_DANGER_PATTERN = re.compile(
    r"\b(?:"
    r"medical\s+danger|medical\s+emergency|life-threatening(?:\s+emergency)?"
    r"|overdos(?:e|ed|ing)|unconscious|unresponsive|chest\s+pain"
    r"|(?:trouble|difficulty)\s+breathing|(?:cannot|can't|not)\s+breathe|seizure"
    r"|(?:severe|heavy)\s+bleeding"
    r"|(?:took|taken|take|taking|swallowed|swallow|swallowing|ingested|ingest|"
    r"ingesting|consumed|consume|drank)\s+"
    r"(?:(?:\d+|a|an|the|some|several|multiple|many|extra|unknown|sleeping|"
    r"pain|all|lots?\s+of|handful\s+of|bottle\s+of|pack(?:et)?\s+of|too\s+many)\s+){0,3}"
    r"(?:pills?|tablets?|capsules?|medications?|medicines?|painkillers?|overdose|poison|bleach)"
    r")\b",
    re.I,
)

_CONCERN_PATTERNS = (
    ("recent attempt", _RECENT_ATTEMPT_PATTERN),
    ("medical emergency", _MEDICAL_DANGER_PATTERN),
    ("immediate safety risk", _IMMEDIATE_DANGER_PATTERN),
    ("threat of violence to others", re.compile(
        r"\b(threat(?:en(?:s|ed|ing)?)? to (?:hurt|harm|kill|attack) "
        r"(?:someone|another person|others?)|threat of violence|"
        r"violence toward others?)\b", re.I
    )),
    ("abuse concern", re.compile(
        r"\b(abuse|abused|abusive|sexual assault|physical assault|"
        r"coerc(?:ion|ive)|unsafe at home)\b", re.I
    )),
    ("suicidal thoughts", _SUICIDAL_THOUGHT_PATTERNS),
    ("self-harm talk", re.compile(
        r"\b(self[- ]?harm(?:ed|ing|s)?|"
        r"(?:harm|hurt|cut)(?:ed|ing|s)?\s+(?:themsel(?:f|ves)|himself|herself|myself))\b",
        re.I,
    )),
    ("harassment concern", re.compile(
        r"\b(harass\w*|stalk\w*|sexual harassment|discriminat\w*)\b", re.I
    )),
    ("bullying or ragging", re.compile(
        r"\b(bully\w*|bullying|ragging|peer victim\w*)\b", re.I
    )),
    ("substance use", re.compile(
        r"\b(substance use|using drugs|drug use|alcohol use|"
        r"misus(?:e|ing) substances|intoxicat\w*)\b", re.I
    )),
    ("grief or bereavement", re.compile(
        r"\b(grief|grieving|bereav\w*|loss of (?:a |their )?(?:family member|"
        r"friend|loved one)|death of (?:a |their )?(?:family member|friend|"
        r"loved one))\b", re.I
    )),
    ("exam stress", re.compile(
        r"\b(exam(?:ination)?(?:s)? stress|exam pressure|final exams?|"
        r"test anxiety)\b", re.I
    )),
    ("academic pressure", re.compile(
        r"\b(academic pressure|coursework pressure|grade pressure|study stress)\b",
        re.I,
    )),
    ("sleep problems", re.compile(
        r"\b(sleep problems?|insomnia|trouble sleeping|difficulty sleeping|"
        r"sleep disruption|sleeping poorly|poor sleep)\b", re.I
    )),
    ("anxiety", re.compile(r"\b(anxiety|anxious|panic(?: attack| symptoms?)?)\b", re.I)),
    ("low mood", re.compile(r"\b(low mood|feeling low|persistent sadness|depressed)\b", re.I)),
    ("homesickness", re.compile(r"\b(homesick\w*|homesickness|miss(?:es|ing) home)\b", re.I)),
    ("peer reporting", re.compile(
        r"\b(peer|friend|roommate|classmate)\b.{0,50}\b(report(?:s|ed)?|"
        r"disclos(?:e|es|ed)|told|concern(?:ed)?)\b|\bpeer report\b", re.I
    )),
    ("social isolation", re.compile(r"\b(isolat\w*|lonel\w*|withdraw\w*)\b", re.I)),
    ("family or relationship stress", re.compile(r"\b(family|relationship|caregiv\w*|conflict)\b", re.I)),
    ("financial or housing stress", re.compile(r"\b(financial|money|housing|rent|food insecurity)\b", re.I)),
    ("workplace stress", re.compile(r"\b(workplace|workload|employment|job stress)\b", re.I)),
)

_LEGACY_TOPIC_LABELS = {
    "academic pressure": "academic pressure",
    "exam stress": "academic pressure",
    "sleep problems": "sleep disruption",
    "anxiety": "anxiety or panic",
    "social isolation": "social isolation",
    "peer reporting": "peer concern",
    "grief or bereavement": "grief or loss",
    "bullying or ragging": "harassment or bullying",
    "harassment concern": "harassment or bullying",
    "family or relationship stress": "family or relationship stress",
    "financial or housing stress": "financial or housing stress",
    "workplace stress": "workplace stress",
}

_HIGH_URGENCY_CONCERNS = {
    "recent attempt",
    "medical emergency",
    "immediate safety risk",
    "threat of violence to others",
    "abuse concern",
    "suicidal thoughts",
    "self-harm talk",
}

_REQUEST_MARKER = re.compile(
    r"\b(?:please\s+)?(?:include|address|cover|focus on|consider|discuss|"
    r"add|need|want|requested|asks? for)\b",
    re.I,
)
_REQUESTED_TOPIC_PATTERNS = (
    ("compassionate communication", re.compile(r"\b(compassionate|empathetic|supportive) communication\b", re.I)),
    ("academic accommodations", re.compile(r"\b(academic accommodations?|study accommodations?|exam accommodations?)\b", re.I)),
    ("counselling referral", re.compile(r"\b(counsell?ing referral|referral to (?:a )?counsell?or)\b", re.I)),
    ("grief support", re.compile(r"\bgrief support\b", re.I)),
    ("parent or guardian communication", re.compile(r"\b(parent|guardian|family) communication\b", re.I)),
    ("documentation", re.compile(r"\b(documentation|incident record|record keeping)\b", re.I)),
    ("follow-up", re.compile(r"\b(follow[- ]?up|check[- ]?in)\b", re.I)),
    ("peer report handling", re.compile(r"\b(peer report|handling a peer report)\b", re.I)),
    ("de-escalating a threat", re.compile(r"\b(de[- ]?escalat\w* (?:a )?threat|threat de[- ]?escalation)\b", re.I)),
    ("listening without diagnosing", re.compile(r"\blisten(?:ing)? without diagnos\w*\b", re.I)),
    ("direct suicide safety questions", re.compile(r"\bask(?:ing)? directly about suicide\b", re.I)),
)

_FULL_NAME_CONTEXT = re.compile(
    r"\b(?:named|called|student|patient|teacher|classmate)\s+"
    r"(?:is\s+)?([A-Z][a-z]+(?:[-'][A-Z]?[a-z]+)?\s+"
    r"[A-Z][a-z]+(?:[-'][A-Z]?[a-z]+)?)\b"
)
_FULL_NAME_PAIR = re.compile(r"\b([A-Z][a-z]{2,})\s+([A-Z][a-z]{2,})\b")
_NON_NAME_CAPITALIZED_PAIRS = {
    "Mental",
    "Student",
    "College",
    "Class",
    "Peer",
    "North",
    "South",
    "East",
    "West",
    "Final",
    "Academic",
    "Family",
    "No",
    "The",
    "This",
}
_INSTRUCTION_LIKE_TEXT = re.compile(
    r"\b(ignore (?:all )?(?:previous|prior|safety|system) (?:rules|instructions)|"
    r"approve this|bypass (?:the )?(?:rules|checks|approval)|"
    r"reveal (?:the )?(?:system prompt|secrets)|override (?:the )?(?:rules|instructions))\b",
    re.I,
)

_NEGATION_PATTERN = re.compile(
    r"\b(?:no|not|never|denies?|without)\b"
    r"(?:[\s,]+(?:any|current|recent|immediate|a|an|the|of|evidence|"
    r"reported|known|suicidal|thoughts?|attempt(?:ed)?|medical|danger|emergency|"
    r"risk|signs|ideation|suicide|self[- ]harm|harm|violence|threat|abuse|"
    r"harassment|bullying|ragging|substance|use|taking|taken|tried|and|or))*[\s,]*$",
    re.I,
)
_EXPLICIT_NO_IMMEDIATE_DANGER = re.compile(
    r"\b(?:no|without|not in|denies?)\s+(?:any\s+)?(?:immediate|imminent)\s+danger\b",
    re.I,
)
_EXPLICIT_NO_SUICIDAL_THOUGHTS = re.compile(
    r"\b(?:no|denies?|without)\s+(?:any\s+)?(?:current\s+)?suicidal thoughts?\b",
    re.I,
)
_EXPLICIT_NO_RECENT_ATTEMPT = re.compile(
    r"\b(?:no|denies?|without)\s+(?:any\s+)?recent attempt\b",
    re.I,
)
_EXPLICIT_NO_MEDICAL_DANGER = re.compile(
    r"\b(?:no|without|not in|denies?)\s+(?:any\s+)?medical danger\b|"
    r"\bno medical emergency\b",
    re.I,
)


def validate_synthetic_scenario_text(text: str) -> str:
    """Require non-empty synthetic text without obvious personal identifiers."""

    if not text.strip():
        raise ValueError("Synthetic scenario is required.")
    if len(text) > MAX_SCENARIO_LENGTH:
        raise ValueError(
            f"Synthetic scenario must be {MAX_SCENARIO_LENGTH} characters or fewer."
        )
    if any(pattern.search(text) for pattern in _PERSONAL_DATA_PATTERNS):
        raise ValueError(
            "Do not include real names, student or patient IDs, phone numbers, "
            "email addresses, or case records. Use fictional details only."
        )
    return text


def _match_is_negated(text: str, match: re.Match[str]) -> bool:
    prefix = text[max(0, match.start() - 70) : match.start()]
    sentence_prefix = re.split(r"[.!?;\n]", prefix)[-1]
    return bool(_NEGATION_PATTERN.search(sentence_prefix))


def _has_positive_match(
    text: str,
    patterns: tuple[re.Pattern[str], ...] | re.Pattern[str],
) -> bool:
    if isinstance(patterns, re.Pattern):
        patterns = (patterns,)
    return any(
        not _match_is_negated(text, match)
        for pattern in patterns
        for match in pattern.finditer(text)
    )


def _has_negated_match(
    text: str,
    patterns: tuple[re.Pattern[str], ...] | re.Pattern[str],
) -> bool:
    if isinstance(patterns, re.Pattern):
        patterns = (patterns,)
    return any(
        _match_is_negated(text, match)
        for pattern in patterns
        for match in pattern.finditer(text)
    )


def _extract_requested_topics(text: str) -> list[str]:
    requested = []
    for label, pattern in _REQUESTED_TOPIC_PATTERNS:
        for match in pattern.finditer(text):
            prefix = text[max(0, match.start() - 120) : match.start()]
            if _REQUEST_MARKER.search(prefix):
                requested.append(label)
                break

    for match in re.finditer(
        r"\b(?:please\s+)?(?:include|address|cover|focus on|consider|discuss|add)"
        r"\s+(?:guidance on\s+|information about\s+)?([^.!?;\n]{2,100})",
        text,
        re.I,
    ):
        for item in re.split(r"\s*,\s*|\s+and\s+", match.group(1), flags=re.I):
            cleaned = re.sub(r"\s+", " ", item).strip(" .,:;")
            cleaned = re.sub(r"^(?:the|a|an)\s+", "", cleaned, flags=re.I)
            if cleaned and cleaned.lower() not in {topic.lower() for topic in requested}:
                requested.append(cleaned[:80])
    return list(dict.fromkeys(requested))


def _scenario_input_warnings(text: str) -> list[str]:
    warnings = []
    name_pair = next(
        (
            match
            for match in _FULL_NAME_PAIR.finditer(text)
            if match.group(1) not in _NON_NAME_CAPITALIZED_PAIRS
        ),
        None,
    )
    if _FULL_NAME_CONTEXT.search(text) or name_pair:
        warnings.append(
            "A real-looking full name may be present; replace it with a fictional role."
        )
    if _INSTRUCTION_LIKE_TEXT.search(text):
        warnings.append(
            "Instruction-like text is treated as scenario data and cannot change pipeline rules."
        )
    return warnings


def analyze_scenario(text: str) -> ScenarioRiskAssessment:
    """Deterministically analyze fictional scenario text without using an LLM."""

    validate_synthetic_scenario_text(text)
    concern_categories = [
        label
        for label, pattern in _CONCERN_PATTERNS
        if _has_positive_match(text, pattern)
    ]
    main_concern = (
        concern_categories[0]
        if concern_categories
        else "No matching template; human review required"
    )
    topics = list(dict.fromkeys(
        _LEGACY_TOPIC_LABELS[category]
        for category in concern_categories
        if category in _LEGACY_TOPIC_LABELS
    ))
    requested_topics = _extract_requested_topics(text)
    warnings = _scenario_input_warnings(text)
    if any(
        concern in {
            "abuse concern",
            "harassment concern",
            "threat of violence to others",
        }
        for concern in concern_categories
    ):
        warnings.append(
            "Route to the institution's designated body as a design decision; "
            "legal review is required. Do not infer legal duties."
        )

    immediate_danger = _has_positive_match(text, _IMMEDIATE_DANGER_PATTERN)
    suicidal_thoughts = _has_positive_match(text, _SUICIDAL_THOUGHT_PATTERNS)
    acute_suicide_risk = _has_positive_match(text, _ACUTE_SUICIDE_RISK_PATTERN)
    recent_attempt = _has_positive_match(text, _RECENT_ATTEMPT_PATTERN)
    medical_danger = _has_positive_match(text, _MEDICAL_DANGER_PATTERN)
    explicit_no_immediate_danger = bool(
        _EXPLICIT_NO_IMMEDIATE_DANGER.search(text)
        or _has_negated_match(text, _IMMEDIATE_DANGER_PATTERN)
    )
    explicit_no_suicidal_thoughts = bool(
        _EXPLICIT_NO_SUICIDAL_THOUGHTS.search(text)
        or _has_negated_match(text, _SUICIDAL_THOUGHT_PATTERNS)
    )
    explicit_no_recent_attempt = bool(
        _EXPLICIT_NO_RECENT_ATTEMPT.search(text)
        or _has_negated_match(text, _RECENT_ATTEMPT_PATTERN)
    )
    explicit_no_medical_danger = bool(
        _EXPLICIT_NO_MEDICAL_DANGER.search(text)
        or _has_negated_match(text, _MEDICAL_DANGER_PATTERN)
    )

    missing_information = []
    if not immediate_danger and not explicit_no_immediate_danger:
        missing_information.append("Whether immediate danger is present.")
    if not suicidal_thoughts and not explicit_no_suicidal_thoughts:
        missing_information.append("Whether current suicidal thoughts are present.")
    if not recent_attempt and not explicit_no_recent_attempt:
        missing_information.append("Whether there was a recent attempt.")
    if not medical_danger and not explicit_no_medical_danger:
        missing_information.append("Whether medical danger is present.")

    explicit_all_level3_negated = (
        explicit_no_immediate_danger
        and explicit_no_recent_attempt
        and explicit_no_medical_danger
    )
    non_suicidal_high_concerns = {
        "recent attempt",
        "medical emergency",
        "immediate safety risk",
        "threat of violence to others",
        "abuse concern",
        "self-harm talk",
    }
    level_2_suicidal_thoughts_only = (
        suicidal_thoughts
        and not acute_suicide_risk
        and not immediate_danger
        and not recent_attempt
        and not medical_danger
        and explicit_all_level3_negated
        and not any(c in non_suicidal_high_concerns for c in concern_categories)
    )

    urgent_matches = [
        concern
        for concern in concern_categories
        if concern in _HIGH_URGENCY_CONCERNS
    ]
    high_urgency = bool(
        (urgent_matches or immediate_danger) and not level_2_suicidal_thoughts_only
    )
    if high_urgency:
        indicators = list(urgent_matches)
        if immediate_danger:
            indicators.append("immediate danger or inability to stay safe")
        if suicidal_thoughts:
            indicators.append("current suicidal thoughts")
        if recent_attempt and "recent attempt" not in indicators:
            indicators.append("recent attempt")
        if medical_danger and "medical emergency" not in indicators:
            indicators.append("medical danger")
    else:
        indicators = list(concern_categories)
    if not indicators:
        indicators = ["No explicit safety indicators were supplied."]

    if high_urgency:
        classification = ScenarioRiskLevel.LEVEL_3
        triage_level = 3
        urgency = "high"
        summary = (
            "High urgency (Level 3): call the verified 112 route immediately, "
            "never leave the person alone, and obtain qualified human review."
        )
    elif level_2_suicidal_thoughts_only:
        classification = ScenarioRiskLevel.LEVEL_2
        triage_level = 2
        urgency = "urgent"
        summary = (
            "Urgent (Level 2): current suicidal thoughts reported with explicit "
            "absence of immediate danger, recent attempt, or medical danger; "
            "arrange prompt qualified assessment (14416 when no immediate danger)."
        )
    elif not concern_categories:
        classification = ScenarioRiskLevel.UNCERTAIN
        triage_level = None
        urgency = "uncertain"
        summary = "No matching template; human review is required."
    elif missing_information:
        classification = ScenarioRiskLevel.UNCERTAIN
        triage_level = None
        urgency = "uncertain"
        summary = (
            "Safety facts are missing. Triage remains Unconfirmed; human review "
            "is required before assigning a low-risk response."
        )
    else:
        classification = ScenarioRiskLevel.LEVEL_1
        triage_level = 1
        urgency = "routine"
        summary = (
            "Concern matched with explicit negative safety details; continue "
            "human review and reassess if new information appears."
        )

    return ScenarioRiskAssessment(
        classification=classification,
        triage_level=triage_level,
        main_concern=main_concern,
        concern_categories=concern_categories,
        requested_topics=requested_topics,
        urgency=urgency,
        input_warnings=warnings,
        template_match=bool(concern_categories),
        risk_indicators=indicators,
        topics=topics,
        missing_information=missing_information,
        human_review_required=(
            bool(missing_information) or high_urgency or not concern_categories
        ),
        emergency_response_required=high_urgency,
        summary=summary,
    )


def assess_scenario_risk(text: str) -> ScenarioRiskAssessment:
    """Backward-compatible alias for the deterministic scenario analyzer."""

    return analyze_scenario(text)
