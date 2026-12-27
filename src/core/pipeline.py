"""End-to-end deployment readiness pipeline orchestrator."""

from __future__ import annotations

import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from src.apex.code_quality import analyze_apex
from src.auth.salesforce_auth import SalesforceAPIError, SalesforceAuthError, SalesforceClient
from src.core.config import AppSettings, load_credentials, load_settings
from src.core.models import (
    Category,
    DeploymentReport,
    Finding,
    RunMode,
    Severity,
    TestRunSummary,
)
from src.core.scoring import compute_readiness
from src.metadata.validator import validate_metadata
from src.reports.report_generator import append_report_history, generate_reports
from src.sf_testing.test_runner import run_live_tests, run_mock_tests, run_offline_tests


def _generate_run_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    short = uuid.uuid4().hex[:6]
    return f"{stamp}_{short}"


def run_pipeline(
    project_path: str | Path,
    *,
    mode: RunMode = RunMode.OFFLINE,
    formats: Iterable[str] | None = None,
    output_dir: str | Path | None = None,
    settings_path: str | Path | None = None,
    settings: AppSettings | None = None,
    test_suite: str | None = None,
    class_names: list[str] | None = None,
    save_reports: bool = True,
    record_history: bool = True,
    source_type: str = "local",
    source_label: str | None = None,
    display_path: str | None = None,
) -> tuple[DeploymentReport, dict[str, Path]]:
    """Run metadata validation, Apex analysis, Apex tests, scoring, and reporting.

    Returns ``(DeploymentReport, generated_file_map)``.
    """
    started = time.perf_counter()
    cfg = settings or load_settings(settings_path)
    target = Path(project_path).resolve()
    run_id = _generate_run_id()

    # 1. Local static validation
    metadata_summary = validate_metadata(target)
    apex_summary = analyze_apex(
        target,
        max_complexity=cfg.scoring.thresholds.max_cyclomatic_complexity,
        rules_cfg=cfg.apex_rules,
        critical_blockers=cfg.scoring.hard_blockers.block_on_critical_apex_rules,
    )

    # 2. Apex test execution (offline / mock / live)
    api_errors: list[Finding] = []
    if mode == RunMode.OFFLINE:
        test_summary = run_offline_tests()
    elif mode == RunMode.MOCK:
        test_summary = run_mock_tests(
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
            test_summary = run_live_tests(
                client,
                test_suite=test_suite,
                class_names=class_names,
                poll_interval=cfg.salesforce.test_poll_interval_seconds,
                poll_timeout=cfg.salesforce.test_poll_timeout_seconds,
                min_coverage=cfg.scoring.thresholds.min_code_coverage,
            )
        except (SalesforceAuthError, SalesforceAPIError, ValueError) as exc:
            err_finding = Finding(
                rule_id="API001",
                category=Category.API,
                severity=Severity.CRITICAL,
                message=str(exc),
                remediation="Verify Salesforce OAuth credentials in .env and org connectivity.",
                blocker=True,
            )
            api_errors.append(err_finding)
            test_summary = TestRunSummary(
                mode=RunMode.LIVE,
                skipped=False,
                status="Error",
                findings=[],
            )

    # 3. Compute readiness score & verdict
    score, verdict, blockers, category_scores = compute_readiness(
        metadata=metadata_summary,
        apex=apex_summary,
        tests=test_summary,
        api_errors=api_errors,
        settings=cfg.scoring,
    )

    all_findings = [
        *metadata_summary.findings,
        *apex_summary.findings,
        *test_summary.findings,
        *api_errors,
    ]
    severity_rank = {Severity.CRITICAL: 0, Severity.WARNING: 1, Severity.INFO: 2}
    all_findings.sort(key=lambda f: (severity_rank.get(f.severity, 9), f.rule_id, f.file_path or ""))

    duration = round(time.perf_counter() - started, 3)
    report = DeploymentReport(
        run_id=run_id,
        project_path=display_path or str(target),
        source_type=source_type,  # type: ignore[arg-type]
        source_label=source_label or display_path or target.name,
        mode=mode,
        readiness_score=score,
        verdict=verdict,
        blockers=blockers,
        category_scores=category_scores,
        metadata=metadata_summary,
        apex=apex_summary,
        tests=test_summary,
        all_findings=all_findings,
        api_errors=api_errors,
        duration_seconds=duration,
    )

    # 4. Generate reports & append history
    generated_files: dict[str, Path] = {}
    if save_reports:
        out_dir = Path(output_dir or cfg.reports.default_output_dir)
        selected_formats = list(formats) if formats else cfg.reports.default_formats
        generated_files = generate_reports(
            report,
            output_dir=out_dir,
            formats=selected_formats,
        )
        if record_history:
            hist_path = (
                out_dir / "history.json"
                if output_dir is not None
                else Path(cfg.reports.history_file)
            )
            append_report_history(report, generated_files, history_path=hist_path)

    return report, generated_files
