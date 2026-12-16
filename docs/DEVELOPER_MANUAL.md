# Developer manual

## Project structure

- `src/mental_wellness_sop/`: pipeline, models, providers and registry loaders.
- `prompts/`: immutable agent instructions.
- `fixtures/mock_drafts.json`: deterministic mock drafter content.
- `config/campus.json`: campus emergency contact configuration.
- `scenario_registry.py`: custom-text validation and rule-based risk preflight.
- `sources/registry.yaml`: verified source metadata and exact excerpts.
- `tests/`: focused unit and pipeline tests.
- `runs/`: durable run state and generated artifacts.

## Development commands

```powershell
python -m pip install -e ".[dev]"
python -m pytest -q
python -m mental_wellness_sop --help
```

## Provider behavior

`MockProvider` reads fixture files and configuration. It is deterministic and
offline, and adapts its drafting guidance and source ranking to the exact
user-provided scenario. `GroqProvider` uses `GROQ_API_KEY` and `GROQ_MODEL`,
with JSON response format and bounded retries. Run state and audit exports
retain the scenario text and its preliminary risk assessment.

`analyze_scenario()` is a deterministic, rule-based preflight with a 4,000
character input limit. It extracts matched concern categories in severity
order, requested topics, risk indicators, missing safety facts and warnings.
Unknown text remains unmatched and is flagged for human review; no nearest
template is selected. Name detection is heuristic and warns rather than proving
identity. Phone, email and ID-like input is rejected. Agent system prompts
explicitly treat embedded scenario instructions as untrusted data.

Chapter 6 carries a structured six-step `action_plan` alongside its Markdown
table. The safety reviewer checks emergency escalation, continuous support,
documentation and follow-up; the evaluator persists per-check results and
critical failures. The Reviser receives these failures, and citation, safety
and evaluation checks run again after revisions. Any unresolved critical
failure keeps the run blocked before human approval and export.

## Adding source evidence

1. Open the supplied PDF or official saved page.
2. Record the exact page and provision.
3. Store the exact excerpt in `sources/registry.yaml`.
4. Add a focused test for the source identity and page.
5. Run all tests.

Do not infer support from a source title or URL.

## Release checks

The verifier rejects:

- claims missing from chapter text;
- claims not matched to a stored excerpt;
- uncited legal or mandatory text;
- duplicate chapter text;
- unresolved campus emergency contact placeholders.

Paraphrases are accepted for source support but flagged for human review.
The rubric and release blockers are not weakened by this flag.
