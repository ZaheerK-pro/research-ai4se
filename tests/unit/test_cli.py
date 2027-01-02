"""Tests for the CACI command-line entry point."""

from caci.cli import main


def test_cli_reports_missing_repository(capsys, tmp_path):
    missing = tmp_path / "missing"

    assert main(["scan", str(missing)]) == 2
    assert "does not exist" in capsys.readouterr().err
