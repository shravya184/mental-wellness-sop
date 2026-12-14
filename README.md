# Mental Wellness Crisis Response SOP

This project produces a fictional university mental-wellness crisis-response
SOP through a durable, multi-step pipeline. It is not a clinical or legal
product and must not be used for real emergency response without review.

## Important limitations

- Legal review is pending, especially MHCA s.115 / IPC 309 to BNS and the
  scope of MHCA ss.18, 23 and 24.
- Source claims are paraphrased in the SOP. The verifier flags them for human
  review; exact stored excerpts remain in the citation table.
- UGC material is draft guidance, not final policy.
- The campus emergency contact is fictional:
  `SYNTHETIC Campus Emergency Desk, extension 0000 (fictional, do not dial)`.
  A real institution must replace and test it before use.
- No run is approved by the software. Human approval is a separate action.

## Setup

Requires Python 3.11 or newer.

```powershell
python -m pip install -e ".[dev]"
```

Run tests:

```powershell
python -m pytest -q
```

## Run the Streamlit frontend

Install the project and frontend dependency from the repository root:

```powershell
python -m pip install -e .
```

Start the dashboard:

```powershell
python -m streamlit run app.py
```

The frontend uses the existing Python orchestrator and the same mock or Groq
provider configuration as the CLI. Groq credentials must be provided through
`GROQ_API_KEY` and `GROQ_MODEL` in the process environment or `.env`; they are
never stored in the frontend.

## Run the mock pipeline

```powershell
python -m mental_wellness_sop run --provider mock --run-id demo-1 --scenario synthetic-exam-stress
```

The three synthetic scenarios are:

- `synthetic-exam-stress`
- `synthetic-suicidal-thoughts`
- `synthetic-peer-report`

The mock provider reads `fixtures/mock_drafts.json`. Its campus contact comes
from `config/campus.json`. An empty value blocks release.

## Groq

Set `GROQ_API_KEY` and `GROQ_MODEL` in the environment or `.env`, then run:

```powershell
python -m mental_wellness_sop run --run-id groq-example --scenario synthetic-exam-stress --provider groq
```

Groq runs are not automatically approved. The pipeline may stop at a source,
citation, safety or rubric blocker.

## Limitations

- On 2026-12-14, the all-11 Groq run
  `groq-all-11-20261214-172300` failed at the research step with HTTP 429.
  Groq reported an 8,000 TPM limit, 4,507 tokens already used, 7,055 requested,
  and a 26.715-second retry recommendation. The response did not include a
  `Retry-After` header, so the provider used its bounded exponential retry
  schedule and stopped. No chapter checks completed for that run.
- A chapter 6 Groq diagnostic completed, but its citation, safety and evaluation
  checks did not pass. It was not approved or exported.

## Documents

- [Operator manual](docs/OPERATOR_MANUAL.md)
- [Developer manual](docs/DEVELOPER_MANUAL.md)
- [Design decisions](docs/DESIGN_DECISIONS.md)
- [AI interaction log template](ai_interaction_log/README.md)
