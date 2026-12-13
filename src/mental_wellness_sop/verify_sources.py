"""Phase 2 source-verification command."""

from __future__ import annotations

from pathlib import Path

import typer

from .models import VerificationStatus
from .source_registry import load_registry, registry_summary

app = typer.Typer(add_completion=False)


@app.command("verify-sources")
def verify_sources(
    registry_path: Path = typer.Option(
        Path("sources/registry.yaml"),
        "--registry",
        help="Path to the source registry YAML.",
    ),
) -> None:
    """Validate the registry and report sources requiring manual review."""

    try:
        registry = load_registry(registry_path)
    except (FileNotFoundError, ValueError) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=2) from exc

    counts = registry_summary(registry)
    typer.echo(f"Registry: {registry_path}")
    typer.echo(
        "Counts: "
        f"verified={counts[VerificationStatus.VERIFIED.value]} "
        f"unverified={counts[VerificationStatus.UNVERIFIED.value]} "
        f"blocked={counts[VerificationStatus.BLOCKED.value]}"
    )

    for entry in registry.entries:
        status = entry.verification_status.value.upper()
        provision = entry.provision_page_paragraph or "provision not recorded"
        typer.echo(f"- [{status}] {entry.source_id}: {entry.title} | {provision}")
        if entry.verification_note:
            typer.echo(f"  Note: {entry.verification_note}")

    manual_checks = [
        entry
        for entry in registry.entries
        if entry.verification_status is not VerificationStatus.VERIFIED
    ]
    helpline_blocked = False
    if registry.helpline_search is not None:
        search = registry.helpline_search
        typer.echo(
            "Helpline PDF search: "
            f"{search.number} found={str(search.found).lower()}, "
            f"Tele-MANAS found={str(search.tele_manas_found).lower()}"
        )
        typer.echo(
            "  Files containing 14416: "
            + (", ".join(search.files_with_number) if search.files_with_number else "none")
        )
        typer.echo(
            "  Files containing Tele-MANAS: "
            + (
                ", ".join(search.files_with_tele_manas)
                if search.files_with_tele_manas
                else "none"
            )
        )
        typer.echo(f"  Note: {search.note}")
        if not search.found:
            helpline_blocked = True
            typer.echo(
                f"RELEASE BLOCKED: {search.number} not found in any supplied PDF."
            )

    if manual_checks:
        typer.echo(
            f"RELEASE BLOCKED: {len(manual_checks)} source(s) require manual verification."
        )
        typer.echo("Manual checks:")
        for entry in manual_checks:
            typer.echo(f"- {entry.source_id}: {entry.url}")
    if manual_checks or helpline_blocked:
        raise typer.Exit(code=1)

    typer.echo("All sources verified.")


if __name__ == "__main__":
    app()

