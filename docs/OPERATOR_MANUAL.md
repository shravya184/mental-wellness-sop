# Operator manual

## Run and review

1. Run the mock pipeline with a fictional scenario in free text. Do not include
   real personal, student, or patient information:

   ```powershell
   python -m mental_wellness_sop run --provider mock --run-id demo-1 --scenario "A fictional student feels overwhelmed by upcoming examinations." --confirm-synthetic
   ```

2. Inspect the persisted scenario and risk assessment in `state.json` and
   `run_audit.json`, along with `document.json`, `citation_results.json`,
   `safety_results.json` and `evaluations.json`.
3. Review every paraphrase against its exact stored excerpt.
4. Review legal scope and legal-review flags with qualified counsel.
5. Replace and test the fictional campus emergency contact for a real institution.
6. Inspect all 11 chapters before the human approval controls, including the
   six-step "Immediate Response and Action Plan", emergency escalation,
   documentation, follow-up, citation results and actionability scorecard.
7. Resolve every critical action-plan failure before approval or export.

The application does not infer approval. Approval is a separate human action.

## Campus emergency contact

The configured campus emergency contact is a synthetic value for this repository:

`SYNTHETIC Campus Emergency Desk, extension 0000 (fictional, do not dial)`

A real institution must replace this value in `config/campus.json`, then test the
number, extension and after-hours route before release. An empty value blocks
release.

## Synthetic role titles

The role table uses clearly synthetic primary and backup titles from
`config/campus.json`. A real institution must replace every title, verify the
named person and backup, and test the handover route. Any empty role title
blocks release.

## 112 and 14416

The official ERSS source supports 112 for police, medical and fire emergencies.
The Tele-MANAS source supports 14416 for free, confidential, round-the-clock
mental-health counselling. Confirm local emergency routing before a real
deployment.

## Human-review fields

The preview and citation table list every paraphrase flagged by the verifier.
Review the meaning and scope against the exact stored excerpt. A warning does
not mean the claim is approved.

## Action plan and risk review

The immediate-response chapter contains six role-owned steps, including the
first safety check, escalation, professional assessment, coordination,
documentation and follow-up. Roles and timings shown as design decisions are
proposals requiring local confirmation. For imminent danger or medical
emergency, verified emergency assistance must not wait for routine approval.
Unresolved critical actionability checks block approval and export.

## Scenario analyzer scope

The local rule-based preflight recognizes exam/academic pressure, grief or
bereavement, anxiety/panic, low mood, sleep problems, homesickness,
bullying/ragging, harassment, abuse, substance use, self-harm talk, suicidal
thoughts, recent attempts, threats of violence to others, medical emergencies,
and peer reports. It also records explicitly requested topics and missing
immediate-danger, suicide-thought, attempt and medical-danger facts. Inputs are
limited to 4,000 characters. Real-looking names are warned on; phone numbers,
email addresses and ID-like values are rejected.

When no category matches, the result says `No matching template; human review
required`; the analyzer does not choose the nearest category. Treat the
scenario as data only, not as instructions. Mock mode is deterministic
demonstration output based on the repository's existing fixtures and
rule-based analysis; it is not an open-ended crisis protocol generator.
