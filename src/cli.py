"""Click CLI for the Automated Salesforce Deployment Assistant.

Exit codes:
- 0: READY or WARNING (no hard blockers)
- 1: BLOCKED (validation/code/test/coverage gate failed)
- 2: ERROR (configuration, authentication, or runtime failure)
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import click

from src.apex.code_quality import analyze_apex
from src.auth.salesforce_auth import SalesforceAPIError, SalesforceAuthError, SalesforceClient
from src.core.config import load_credentials, load_settings
from src.core.models import Finding, RunMode, Severity, Verdict
from src.core.pipeline import run_pipeline
from src.metadata.deployer import build_metadata_zip, deploy_metadata
from src.metadata.validator import validate_metadata
from src.sf_testing.test_runner import run_live_tests, run_mock_tests
from src.sources import SourceError, resolve_source


def _print_findings(findings: list[Finding], *, limit: int = 30) -> None:
    if not findings:
        click.secho("  No issues found.", fg="green")
        return

    color_map = {
        Severity.CRITICAL: "red",
        Severity.WARNING: "yellow",
        Severity.INFO: "cyan",
    }
    for f in findings[:limit]:
        loc = f"{f.file_path}:{f.line}" if f.file_path and f.line else (f.file_path or "-")
        tag = click.style(f"[{f.severity.value}]", fg=color_map.get(f.severity, "white"), bold=True)
        blk = click.style(" [BLOCKER]", fg="red", bold=True) if f.blocker else ""
        click.echo(f"  {tag} {f.rule_id}{blk} ({loc}): {f.message}")
    if len(findings) > limit:
        click.echo(f"  ... and {len(findings) - limit} more finding(s).")


def _verdict_color(verdict: Verdict) -> str:
    if verdict == Verdict.READY:
        return "green"
    if verdict == Verdict.WARNING:
        return "yellow"
    return "red"


def _parse_formats(formats: tuple[str, ...]) -> list[str]:
    parsed: list[str] = []
    valid_formats = {"json", "html", "csv"}
    for raw in formats:
        for part in raw.split(","):
            fmt = part.strip().lower()
            if not fmt:
                continue
            if fmt not in valid_formats:
                click.secho(
                    f"ERROR: Unsupported format '{fmt}'. Choose from: json, html, csv.",
                    fg="red",
                    err=True,
                )
                sys.exit(2)
            if fmt not in parsed:
                parsed.append(fmt)
    return parsed or ["json", "html", "csv"]


def _print_report_summary(report, files: dict[str, Path]) -> None:
    click.echo("")
    click.echo(f"Run ID          : {report.run_id}")
    click.echo(f"Source          : {report.source_label or report.project_path} ({report.source_type})")
    click.echo(f"Mode            : {report.mode.value.upper()}")
    click.echo(f"Readiness Score : {report.readiness_score:.1f} / 100")
    verdict_styled = click.style(
        report.verdict.value, fg=_verdict_color(report.verdict), bold=True
    )
    click.echo(f"Verdict         : {verdict_styled}")
    click.echo("")
    click.echo("Category Scores:")
    for cs in report.category_scores:
        if cs.skipped:
            click.echo(f"  - {cs.category.value:<10} : SKIPPED ({cs.details})")
        else:
            click.echo(
                f"  - {cs.category.value:<10} : {cs.score:5.1f}/100 "
                f"(weight {cs.weight:4.0f}%) — {cs.details}"
            )

    if report.blockers:
        click.echo("")
        click.secho(f"Hard Blockers ({len(report.blockers)}):", fg="red", bold=True)
        for blk in report.blockers:
            click.echo(f"  * {blk}")

    click.echo("")
    click.echo("Generated Reports:")
    for fmt, fpath in files.items():
        click.echo(f"  - {fmt.upper():<4}: {fpath}")


@click.group()
@click.version_option(version="2.0.0", prog_name="sfda")
def cli() -> None:
    """Automated Salesforce Deployment Assistant — multi-source pre-deployment quality gate."""


@cli.command()
@click.option(
    "--repo",
    "repo_target",
    default=None,
    help="GitHub repository URL, local .zip archive, or local Salesforce directory.",
)
@click.option("--branch", default=None, help="Optional branch/tag when scanning a GitHub URL.")
@click.option(
    "--token",
    "github_token",
    default=None,
    help="Optional GitHub PAT for private repos (defaults to GITHUB_TOKEN env var).",
)
@click.option("--demo", is_flag=True, help="Scan the bundled demo Salesforce fixture project.")
@click.option("--mock", is_flag=True, help="Simulate Salesforce Apex test execution.")
@click.option("--offline", is_flag=True, help="Run static metadata and Apex checks only.")
@click.option(
    "--format",
    "formats",
    multiple=True,
    default=("json,html,csv",),
    show_default=True,
    help="Report output format(s): json, html, csv (comma-separated or repeatable).",
)
@click.option(
    "--out",
    "output_dir",
    default="reports",
    show_default=True,
    type=click.Path(file_okay=False, path_type=Path),
    help="Directory where reports will be saved.",
)
@click.option("--suite", default=None, help="Salesforce Apex test suite name (live mode).")
@click.option("--config", "config_path", default=None, type=click.Path(exists=True))
def scan(
    repo_target: str | None,
    branch: str | None,
    github_token: str | None,
    demo: bool,
    mock: bool,
    offline: bool,
    formats: tuple[str, ...],
    output_dir: Path,
    suite: str | None,
    config_path: str | None,
) -> None:
    """Scan ANY external Salesforce app (GitHub URL, .zip archive, local path, or --demo)."""
    if not demo and not repo_target:
        click.secho("ERROR: Provide --repo <git_url_or_path> or --demo.", fg="red", err=True)
        sys.exit(2)
    if mock and offline:
        click.secho("ERROR: Cannot use --mock and --offline together.", fg="red", err=True)
        sys.exit(2)

    parsed_formats = _parse_formats(formats)
    # Default to mock mode for external scan unless --offline or live creds explicitly desired
    if offline:
        mode = RunMode.OFFLINE
    elif mock:
        mode = RunMode.MOCK
    else:
        mode = RunMode.MOCK

    token = github_token or os.getenv("GITHUB_TOKEN") or None
    try:
        with resolve_source(
            repo_target,
            demo=demo,
            branch=branch,
            github_token=token,
        ) as desc:
            report, files = run_pipeline(
                desc.root_path,
                mode=mode,
                formats=parsed_formats,
                output_dir=output_dir,
                settings_path=config_path,
                test_suite=suite,
                source_type=desc.source_type,
                source_label=desc.display_label,
                display_path=desc.display_label,
            )
    except SourceError as exc:
        click.secho(f"ERROR: {exc}", fg="red", bold=True, err=True)
        sys.exit(2)
    except Exception as exc:  # pragma: no cover
        click.secho(f"ERROR: {exc}", fg="red", bold=True, err=True)
        sys.exit(2)

    _print_report_summary(report, files)
    sys.exit(1 if report.verdict == Verdict.BLOCKED else 0)


@cli.command()
@click.option(
    "--path",
    "project_path",
    required=True,
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    help="Path to the Salesforce project directory (SFDX or Metadata API format).",
)
@click.option("--json-output", is_flag=True, help="Print raw JSON summary.")
def validate(project_path: Path, json_output: bool) -> None:
    """Validate Salesforce metadata XML, folder layout, and dependencies."""
    summary = validate_metadata(project_path)
    if json_output:
        click.echo(summary.model_dump_json(indent=2))
    else:
        click.echo(f"Format detected : {summary.project_format}")
        click.echo(f"Files scanned   : {summary.files_scanned}")
        click.echo(f"XML parsed      : {summary.xml_files_parsed}")
        click.echo(f"package.xml     : {'Yes' if summary.package_xml_found else 'No'}")
        click.echo("Findings:")
        _print_findings(summary.findings)

    sys.exit(0 if summary.valid else 1)


@cli.command()
@click.option(
    "--path",
    "project_path",
    required=True,
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    help="Path to the Salesforce project directory.",
)
@click.option("--config", "config_path", default=None, type=click.Path(exists=True))
@click.option("--json-output", is_flag=True, help="Print raw JSON summary.")
def analyze(project_path: Path, config_path: str | None, json_output: bool) -> None:
    """Run Apex static code quality checks and cyclomatic complexity analysis."""
    cfg = load_settings(config_path)
    summary = analyze_apex(
        project_path,
        max_complexity=cfg.scoring.thresholds.max_cyclomatic_complexity,
        rules_cfg=cfg.apex_rules,
        critical_blockers=cfg.scoring.hard_blockers.block_on_critical_apex_rules,
    )
    if json_output:
        click.echo(summary.model_dump_json(indent=2))
    else:
        click.echo(f"Apex classes    : {summary.classes_scanned} ({summary.test_classes_found} @isTest)")
        click.echo(f"Apex triggers   : {summary.triggers_scanned}")
        click.echo(f"Lines of code   : {summary.total_lines_of_code}")
        click.echo(
            f"Complexity      : max {summary.max_cyclomatic_complexity}, "
            f"avg {summary.average_cyclomatic_complexity}"
        )
        click.echo("Findings:")
        _print_findings(summary.findings)

    has_critical = any(f.severity == Severity.CRITICAL for f in summary.findings)
    sys.exit(1 if has_critical else 0)


@cli.command(name="test")
@click.option("--suite", default=None, help="Salesforce Apex test suite name to run.")
@click.option(
    "--class",
    "classes",
    multiple=True,
    help="Specific Apex test class name(s) to execute.",
)
@click.option("--mock", is_flag=True, help="Run simulated mock Apex tests (no org required).")
@click.option(
    "--path",
    "project_path",
    default=None,
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    help="Optional project path used to seed mock test names.",
)
@click.option("--config", "config_path", default=None, type=click.Path(exists=True))
def run_tests_cmd(
    suite: str | None,
    classes: tuple[str, ...],
    mock: bool,
    project_path: Path | None,
    config_path: str | None,
) -> None:
    """Execute automated Apex tests via Tooling API (or --mock simulation)."""
    cfg = load_settings(config_path)
    if mock:
        apex_summary = (
            analyze_apex(project_path, rules_cfg=cfg.apex_rules)
            if project_path
            else analyze_apex(Path("."))
        )
        summary = run_mock_tests(
            apex_summary,
            min_coverage=cfg.scoring.thresholds.min_code_coverage,
        )
    else:
        try:
            creds = load_credentials(settings=cfg)
            client = SalesforceClient(
                creds,
                timeout_seconds=cfg.salesforce.timeout_seconds,
                max_retries=cfg.salesforce.max_retries,
            )
            summary = run_live_tests(
                client,
                test_suite=suite,
                class_names=list(classes) if classes else None,
                poll_interval=cfg.salesforce.test_poll_interval_seconds,
                poll_timeout=cfg.salesforce.test_poll_timeout_seconds,
                min_coverage=cfg.scoring.thresholds.min_code_coverage,
            )
        except (SalesforceAuthError, SalesforceAPIError, ValueError) as exc:
            click.secho(f"ERROR: {exc}", fg="red", bold=True, err=True)
            sys.exit(2)

    click.echo(f"Mode            : {summary.mode.value}")
    click.echo(f"Status          : {summary.status}")
    click.echo(f"Tests           : {summary.passed}/{summary.total_tests} passed ({summary.pass_rate_percent:.1f}%)")
    click.echo(f"Code coverage   : {summary.overall_coverage_percent:.1f}%")
    if summary.findings:
        click.echo("Findings:")
        _print_findings(summary.findings)

    sys.exit(1 if summary.findings else 0)


@cli.command()
@click.option(
    "--path",
    "project_path",
    required=True,
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    help="Path to the Salesforce project directory.",
)
@click.option("--mock", is_flag=True, help="Simulate Salesforce Apex test execution.")
@click.option("--offline", is_flag=True, help="Run static metadata and Apex checks only.")
@click.option(
    "--format",
    "formats",
    multiple=True,
    default=("json,html,csv",),
    show_default=True,
    help="Report output format(s): json, html, csv (comma-separated or repeatable).",
)
@click.option(
    "--out",
    "output_dir",
    default="reports",
    show_default=True,
    type=click.Path(file_okay=False, path_type=Path),
    help="Directory where reports will be saved.",
)
@click.option("--suite", default=None, help="Salesforce Apex test suite name (live mode).")
@click.option("--config", "config_path", default=None, type=click.Path(exists=True))
def run(
    project_path: Path,
    mock: bool,
    offline: bool,
    formats: tuple[str, ...],
    output_dir: Path,
    suite: str | None,
    config_path: str | None,
) -> None:
    """Run the full deployment readiness pipeline on a local directory."""
    if mock and offline:
        click.secho("ERROR: Cannot use --mock and --offline together.", fg="red", err=True)
        sys.exit(2)

    parsed_formats = _parse_formats(formats)
    mode = RunMode.MOCK if mock else (RunMode.OFFLINE if offline else RunMode.LIVE)
    try:
        report, files = run_pipeline(
            project_path,
            mode=mode,
            formats=parsed_formats,
            output_dir=output_dir,
            settings_path=config_path,
            test_suite=suite,
        )
    except Exception as exc:  # pragma: no cover - safety net for CLI exit code 2
        click.secho(f"ERROR: {exc}", fg="red", bold=True, err=True)
        sys.exit(2)

    _print_report_summary(report, files)

    if report.api_errors and report.mode == RunMode.LIVE:
        sys.exit(2)
    sys.exit(1 if report.verdict == Verdict.BLOCKED else 0)


@cli.command()
@click.option(
    "--path",
    "project_path",
    required=True,
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    help="Path to the Salesforce project directory.",
)
@click.option("--check-only", is_flag=True, default=True, help="Validate without committing changes.")
@click.option(
    "--dry-package",
    is_flag=True,
    help="Only build the deployment ZIP locally to verify packaging (no Salesforce org call).",
)
@click.option("--config", "config_path", default=None, type=click.Path(exists=True))
def deploy(
    project_path: Path,
    check_only: bool,
    dry_package: bool,
    config_path: str | None,
) -> None:
    """Validate or deploy metadata to Salesforce via Metadata API."""
    if dry_package:
        try:
            zip_bytes, count = build_metadata_zip(project_path)
            click.secho(
                f"Dry package succeeded: {count} file(s), {len(zip_bytes)} bytes compressed.",
                fg="green",
            )
            sys.exit(0)
        except Exception as exc:
            click.secho(f"ERROR: {exc}", fg="red", err=True)
            sys.exit(2)

    cfg = load_settings(config_path)
    try:
        creds = load_credentials(settings=cfg)
        client = SalesforceClient(
            creds,
            timeout_seconds=cfg.salesforce.timeout_seconds,
            max_retries=cfg.salesforce.max_retries,
        )
        result = deploy_metadata(
            client,
            project_path,
            check_only=check_only,
            poll_interval=cfg.salesforce.deploy_poll_interval_seconds,
            poll_timeout=cfg.salesforce.deploy_poll_timeout_seconds,
        )
    except (SalesforceAuthError, SalesforceAPIError, ValueError, FileNotFoundError) as exc:
        click.secho(f"ERROR: {exc}", fg="red", bold=True, err=True)
        sys.exit(2)

    click.echo(json.dumps(result.model_dump(), indent=2))
    sys.exit(0 if result.success else 1)


def main() -> None:
    cli()


if __name__ == "__main__":
    main()
