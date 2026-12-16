"""Command-line interface for the SOP pipeline."""

from __future__ import annotations

from enum import Enum
from pathlib import Path

import typer

from .models import ChapterNumber
from .orchestrator import (
    ApprovalRequiredError,
    Orchestrator,
    PipelineBlockedError,
    RunNotFoundError,
)
from .providers import MockProvider, ProviderError, create_provider
from .source_registry import load_registry


app = typer.Typer(
    name="mental-wellness-sop",
    help="Draft, verify, score, approve and export a crisis-response SOP.",
    add_completion=False,
)


class ProviderChoice(str, Enum):
    """Supported provider names."""

    MOCK = "mock"
    GROQ = "groq"


def _orchestrator(provider_name: ProviderChoice) -> Orchestrator:
    provider = create_provider(provider_name.value)
    return Orchestrator(
        provider,
        registry_path=Path("sources/registry.yaml"),
        runs_dir=Path("runs"),
        prompts_dir=Path("prompts"),
    )


def _echo_blockers(orchestrator: Orchestrator, run_id: str) -> None:
    blockers = orchestrator.blocked_chapter_reasons(run_id)
    if not blockers:
        return
    typer.echo("RELEASE BLOCKED:")
    for chapter_key, reasons in blockers.items():
        typer.echo(f"- Chapter {chapter_key}: {', '.join(reasons)}")


@app.command()
def run(
    run_id: str = typer.Option(..., "--run-id", help="Unique run identifier."),
    scenario_text: str = typer.Option(
        ...,
        "--scenario",
        help="Fictional synthetic scenario in free text.",
    ),
    synthetic_confirmed: bool = typer.Option(
        False,
        "--confirm-synthetic",
        help="Confirm the scenario is fictional and contains no real personal data.",
    ),
    provider: ProviderChoice = typer.Option(
        ProviderChoice.MOCK,
        "--provider",
        help="Provider to use.",
    ),
) -> None:
    """Run the mock or Groq pipeline through human approval."""

    try:
        orchestrator = _orchestrator(provider)
        state = orchestrator.run(
            run_id=run_id,
            scenario_text=scenario_text,
            synthetic_confirmed=synthetic_confirmed,
            provider_name=provider.value,
        )
    except (ProviderError, ValueError, FileNotFoundError) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=2) from exc

    typer.echo(f"Run {run_id}: {state.status.value}")
    _echo_blockers(orchestrator, run_id)
    if state.status.value == "needs_human":
        typer.echo("Human approval is required before export.")
    elif state.status.value == "blocked":
        typer.echo("No export is allowed until every gap chapter is resolved.")


@app.command()
def resume(
    run_id: str = typer.Option(..., "--run-id", help="Existing run identifier."),
    provider: ProviderChoice = typer.Option(
        ProviderChoice.MOCK,
        "--provider",
        help="Provider to use for resumed work.",
    ),
) -> None:
    """Resume a durable run from its saved state."""

    try:
        orchestrator = _orchestrator(provider)
        state = orchestrator.resume(
            run_id=run_id,
            provider_name=provider.value,
        )
    except (ProviderError, RunNotFoundError, ValueError) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=2) from exc

    typer.echo(f"Run {run_id}: {state.status.value}")
    _echo_blockers(orchestrator, run_id)
    if state.status.value == "needs_human":
        typer.echo("Human approval is required before export.")


@app.command()
def validate(
    run_id: str = typer.Option(..., "--run-id", help="Existing run identifier."),
    chapter: int | None = typer.Option(
        None,
        "--chapter",
        min=1,
        max=11,
        help="Validate one chapter (1-11).",
    ),
) -> None:
    """Validate saved state and document structure."""

    try:
        orchestrator = Orchestrator(
            MockProvider(),
            registry_path=Path("sources/registry.yaml"),
            runs_dir=Path("runs"),
            prompts_dir=Path("prompts"),
        )
        result = orchestrator.validate_run(run_id=run_id, chapter=chapter)
    except (RunNotFoundError, ValueError) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=2) from exc

    typer.echo(f"Run {run_id}: {result['run_status']}")
    for key, item in result["chapters"].items():
        typer.echo(
            f"- Chapter {key} {item['title']}: {item['status']}"
        )
        for reason in item["reasons"]:
            typer.echo(f"  Reason: {reason}")
    if result["approval"]:
        typer.echo("Approval: present")
    else:
        typer.echo("Approval: absent")


@app.command("verify-sources")
def verify_sources(
    registry: Path = typer.Option(
        Path("sources/registry.yaml"),
        "--registry",
        help="Source registry YAML.",
    ),
) -> None:
    """Validate the source registry and release-blocking source status."""

    try:
        source_registry = load_registry(registry)
    except (FileNotFoundError, ValueError) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=2) from exc

    verified = [
        entry
        for entry in source_registry.entries
        if entry.verification_status.value == "verified"
    ]
    unverified = [
        entry
        for entry in source_registry.entries
        if entry.verification_status.value != "verified"
    ]
    typer.echo(
        f"Registry: verified={len(verified)} "
        f"unverified={len(unverified)}"
    )
    for entry in source_registry.entries:
        typer.echo(
            f"- [{entry.verification_status.value.upper()}] "
            f"{entry.source_id}: {entry.title}"
        )
    if source_registry.helpline_search is not None:
        search = source_registry.helpline_search
        typer.echo(
            f"Helpline {search.number}: "
            f"found={str(search.found).lower()}"
        )
        if not search.found:
            typer.echo(
                f"RELEASE BLOCKED: {search.number} not found in a supplied source."
            )
            raise typer.Exit(code=1)
    if unverified:
        typer.echo(
            f"RELEASE BLOCKED: {len(unverified)} source(s) require manual verification."
        )
        raise typer.Exit(code=1)
    typer.echo("All sources verified.")


@app.command()
def approve(
    run_id: str = typer.Option(..., "--run-id", help="Existing run identifier."),
    approver_name: str = typer.Option(
        ...,
        "--approver",
        help="Human approver name.",
    ),
    notes: str | None = typer.Option(
        None,
        "--notes",
        help="Optional approval notes.",
    ),
) -> None:
    """Record human approval for the exact current document content."""

    try:
        orchestrator = Orchestrator(
            MockProvider(),
            registry_path=Path("sources/registry.yaml"),
            runs_dir=Path("runs"),
            prompts_dir=Path("prompts"),
        )
        decision = orchestrator.approve(
            run_id=run_id,
            approver_name=approver_name,
            notes=notes,
        )
    except (ApprovalRequiredError, RunNotFoundError, ValueError) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=2) from exc

    typer.echo(
        f"Approved run {run_id} by {approver_name}; "
        f"document SHA-256 {decision.document_sha256}"
    )


@app.command()
def export(
    run_id: str = typer.Option(..., "--run-id", help="Existing run identifier."),
    out: Path = typer.Option(
        Path("outputs"),
        "--out",
        help="Export directory.",
    ),
) -> None:
    """Export SOP, citation table, scorecard and run audit log."""

    try:
        orchestrator = Orchestrator(
            MockProvider(),
            registry_path=Path("sources/registry.yaml"),
            runs_dir=Path("runs"),
            prompts_dir=Path("prompts"),
        )
        sop_path = orchestrator.export(run_id=run_id, out=out)
    except (
        ApprovalRequiredError,
        PipelineBlockedError,
        RunNotFoundError,
        ValueError,
    ) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        if isinstance(exc, PipelineBlockedError):
            _echo_blockers(orchestrator, run_id)
        raise typer.Exit(code=2) from exc

    typer.echo(f"Exported SOP: {sop_path}")
    typer.echo(f"Exported citation table: {out / 'citation_table.json'}")
    typer.echo(f"Exported scorecard: {out / 'scorecard.json'}")
    typer.echo(f"Exported run audit log: {out / 'run_audit.json'}")


if __name__ == "__main__":
    app()

