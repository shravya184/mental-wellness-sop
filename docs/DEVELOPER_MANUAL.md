# Developer manual

## Project structure

- `src/mental_wellness_sop/`: pipeline, models, providers and registry loaders.
- `prompts/`: immutable agent instructions.
- `fixtures/mock_drafts.json`: deterministic mock drafter content.
- `config/campus.json`: campus emergency contact configuration.
- `scenarios/`: three synthetic scenario YAML files.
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
offline. `GroqProvider` uses `GROQ_API_KEY` and `GROQ_MODEL`, with JSON response
format and bounded retries.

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
