from pathlib import Path

from mental_wellness_sop.source_registry import load_registry


def test_erss_112_source_is_registered_from_official_pdf() -> None:
    registry = load_registry(Path("sources/registry.yaml"))
    source = next(
        entry for entry in registry.entries if entry.source_id == "erss-112"
    )

    assert source.publication_date.isoformat() == "2020-02-04"
    assert source.date_accessed.isoformat() == "2026-12-14"
    assert source.provision_page_paragraph == (
        "Release title and ERSS statement, PDF page 1"
    )
    assert "including police, medical and fire" in source.stored_excerpt
    assert str(source.url).startswith(
        "https://www.pib.gov.in/PressReleaseIframePage.aspx?PRID=1601844"
    )
