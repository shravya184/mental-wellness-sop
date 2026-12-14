# Operator manual

## Run and review

1. Run the mock pipeline with a synthetic scenario:

   ```powershell
   python -m mental_wellness_sop run --provider mock --run-id demo-1 --scenario synthetic-exam-stress
   ```

2. Inspect the run's `document.json`, `citation_results.json`,
   `safety_results.json`, `evaluations.json` and `state.json`.
3. Review every paraphrase against its exact stored excerpt.
4. Review legal scope and legal-review flags with qualified counsel.
5. Replace and test the fictional campus emergency contact for a real institution.
6. Do not approve or export until all release blockers are resolved.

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
