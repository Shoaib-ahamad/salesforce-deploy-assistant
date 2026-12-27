"""CLI end-to-end tests verifying exit codes and report output."""

from pathlib import Path

from click.testing import CliRunner

from src.cli import cli

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_cli_run_clean_project_returns_zero(tmp_path: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(
        cli,
        [
            "run",
            "--path",
            str(REPO_ROOT / "sample_project" / "clean"),
            "--mock",
            "--format",
            "json",
            "--format",
            "html",
            "--out",
            str(tmp_path),
        ],
    )
    assert result.exit_code == 0, result.output
    assert "READY" in result.output
    assert list(tmp_path.glob("*.json"))
    assert list(tmp_path.glob("*.html"))


def test_cli_run_flawed_project_returns_one_blocked(tmp_path: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(
        cli,
        [
            "run",
            "--path",
            str(REPO_ROOT / "sample_project" / "flawed"),
            "--mock",
            "--format",
            "json",
            "--format",
            "csv",
            "--out",
            str(tmp_path),
        ],
    )
    assert result.exit_code == 1, result.output
    assert "BLOCKED" in result.output
    assert list(tmp_path.glob("*.csv"))


def test_cli_conflicting_flags_returns_two() -> None:
    runner = CliRunner()
    result = runner.invoke(
        cli,
        [
            "run",
            "--path",
            str(REPO_ROOT / "sample_project" / "clean"),
            "--mock",
            "--offline",
        ],
    )
    assert result.exit_code == 2


def test_cli_deploy_dry_package_succeeds() -> None:
    runner = CliRunner()
    result = runner.invoke(
        cli,
        [
            "deploy",
            "--path",
            str(REPO_ROOT / "sample_project" / "clean"),
            "--dry-package",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "Dry package succeeded" in result.output


def test_cli_scan_demo_returns_blocked(tmp_path: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(
        cli,
        ["scan", "--demo", "--format", "json,html", "--out", str(tmp_path)],
    )
    assert result.exit_code == 1, result.output
    assert "BLOCKED" in result.output
    assert "demo/sample-sf-app" in result.output
    assert list(tmp_path.glob("*.html"))


def test_cli_scan_local_clean_repo_returns_ready(tmp_path: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(
        cli,
        [
            "scan",
            "--repo",
            str(REPO_ROOT / "sample_project" / "clean"),
            "--mock",
            "--out",
            str(tmp_path),
        ],
    )
    assert result.exit_code == 0, result.output
    assert "READY" in result.output
