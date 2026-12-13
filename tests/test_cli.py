from typer.testing import CliRunner

from mental_wellness_sop.cli import app


runner = CliRunner()


def test_module_cli_lists_required_commands() -> None:
    result = runner.invoke(app, ["--help"])

    assert result.exit_code == 0
    assert "run" in result.stdout
    assert "resume" in result.stdout
    assert "validate" in result.stdout
    assert "verify-sources" in result.stdout
    assert "approve" in result.stdout
    assert "export" in result.stdout


def test_validate_chapter_option_is_bounded() -> None:
    result = runner.invoke(
        app,
        ["validate", "--run-id", "missing", "--chapter", "12"],
    )

    assert result.exit_code != 0
