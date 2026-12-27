"""Salesforce Tooling API Apex test runner with live, mock, and offline modes."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from src.auth.salesforce_auth import SalesforceAPIError, SalesforceClient
from src.core.models import (
    ApexSummary,
    Category,
    CoverageRecord,
    Finding,
    RunMode,
    Severity,
    TestCaseResult,
    TestRunSummary,
)

TERMINAL_QUEUE_STATUSES = {"Completed", "Failed", "Aborted"}


def run_offline_tests() -> TestRunSummary:
    """Return a clean skipped summary when running in --offline mode."""
    return TestRunSummary(
        mode=RunMode.OFFLINE,
        skipped=True,
        status="Skipped",
    )


def run_mock_tests(
    apex_summary: ApexSummary,
    *,
    min_coverage: float = 75.0,
) -> TestRunSummary:
    """Simulate realistic Tooling API Apex test results based on scanned Apex files.

    - If the scanned project has zero critical Apex findings, simulates a clean passing run
      with strong coverage (>= 88%) so clean demo projects score ``READY``.
    - If the scanned project has critical Apex findings, simulates a realistic test failure
      and lower coverage so flawed demo projects showcase stack traces and hard blockers.
    """
    has_critical_apex = any(
        f.severity == Severity.CRITICAL for f in apex_summary.findings
    )
    prod_classes = [
        m.file_name.rsplit(".", 1)[0]
        for m in apex_summary.file_metrics
        if not m.is_test
    ]
    if not prod_classes:
        prod_classes = ["AccountService"]

    results: list[TestCaseResult] = []
    coverage_records: list[CoverageRecord] = []
    findings: list[Finding] = []

    if has_critical_apex:
        total_covered = 0
        total_uncovered = 0
        for idx, cls_name in enumerate(prod_classes):
            test_cls = f"{cls_name}Test"
            if idx == 0:
                results.append(
                    TestCaseResult(
                        class_name=test_cls,
                        method_name="testBulkProcessRecords",
                        outcome="Fail",
                        runtime_ms=1482,
                        message="System.LimitException: Too many SOQL queries: 101",
                        stack_trace=(
                            f"Class.{cls_name}.processRecords: line 14, column 1\n"
                            f"Class.{test_cls}.testBulkProcessRecords: line 22, column 1"
                        ),
                    )
                )
                covered, uncovered = 34, 28
            else:
                results.append(
                    TestCaseResult(
                        class_name=test_cls,
                        method_name=f"test{cls_name}HappyPath",
                        outcome="Pass",
                        runtime_ms=420 + idx * 95,
                    )
                )
                covered, uncovered = 22, 16

            total_covered += covered
            total_uncovered += uncovered
            pct = round((covered / (covered + uncovered)) * 100.0, 2)
            coverage_records.append(
                CoverageRecord(
                    apex_class_or_trigger=cls_name,
                    lines_covered=covered,
                    lines_uncovered=uncovered,
                    coverage_percent=pct,
                )
            )
        overall_cov = round(
            (total_covered / max(total_covered + total_uncovered, 1)) * 100.0, 2
        )
    else:
        total_covered = 0
        total_uncovered = 0
        for idx, cls_name in enumerate(prod_classes):
            test_cls = f"{cls_name}Test"
            results.append(
                TestCaseResult(
                    class_name=test_cls,
                    method_name=f"test{cls_name}HappyPath",
                    outcome="Pass",
                    runtime_ms=260 + idx * 70,
                )
            )
            results.append(
                TestCaseResult(
                    class_name=test_cls,
                    method_name=f"test{cls_name}BulkRecords",
                    outcome="Pass",
                    runtime_ms=510 + idx * 80,
                )
            )
            covered, uncovered = 46, 5
            total_covered += covered
            total_uncovered += uncovered
            pct = round((covered / (covered + uncovered)) * 100.0, 2)
            coverage_records.append(
                CoverageRecord(
                    apex_class_or_trigger=cls_name,
                    lines_covered=covered,
                    lines_uncovered=uncovered,
                    coverage_percent=pct,
                )
            )
        overall_cov = round(
            (total_covered / max(total_covered + total_uncovered, 1)) * 100.0, 2
        )

    passed = sum(1 for r in results if r.outcome == "Pass")
    failed = sum(1 for r in results if r.outcome in ("Fail", "CompileFail"))
    skipped_cnt = sum(1 for r in results if r.outcome == "Skip")
    total = len(results)
    pass_rate = round((passed / total) * 100.0, 2) if total else 0.0

    for res in results:
        if res.outcome in ("Fail", "CompileFail"):
            findings.append(
                Finding(
                    rule_id="TEST001",
                    category=Category.TESTS,
                    severity=Severity.CRITICAL,
                    message=(
                        f"Apex test failed: {res.class_name}.{res.method_name} — "
                        f"{res.message or res.outcome}"
                    ),
                    remediation="Review the stack trace and fix the failing assertion or governor limit issue.",
                    blocker=True,
                    metadata={"stack_trace": res.stack_trace},
                )
            )

    if overall_cov < min_coverage:
        findings.append(
            Finding(
                rule_id="TEST002",
                category=Category.TESTS,
                severity=Severity.CRITICAL,
                message=(
                    f"Aggregate Apex code coverage is {overall_cov:.1f}%, "
                    f"below the Salesforce minimum of {min_coverage:.0f}%."
                ),
                remediation="Add unit tests covering uncovered branches before deploying.",
                blocker=True,
            )
        )

    return TestRunSummary(
        mode=RunMode.MOCK,
        skipped=False,
        job_id="707MOCK00000001AAA",
        status="Completed",
        total_tests=total,
        passed=passed,
        failed=failed,
        skipped_tests=skipped_cnt,
        pass_rate_percent=pass_rate,
        overall_coverage_percent=overall_cov,
        results=results,
        coverage=coverage_records,
        findings=findings,
    )


def run_live_tests(
    client: SalesforceClient,
    *,
    test_suite: str | None = None,
    class_names: list[str] | None = None,
    poll_interval: float = 5.0,
    poll_timeout: float = 300.0,
    min_coverage: float = 75.0,
) -> TestRunSummary:
    """Trigger asynchronous Apex tests via Salesforce Tooling API and collect results."""
    payload: dict[str, Any] = {}
    if test_suite:
        payload["suiteNames"] = test_suite
    elif class_names:
        payload["tests"] = [{"className": name} for name in class_names]
    else:
        payload["testLevel"] = "RunLocalTests"

    run_url = f"/services/data/{client.api_version}/tooling/runTestsAsynchronous/"
    raw_job_id = client.request("POST", run_url, json_body=payload)
    job_id = str(raw_job_id).strip('"') if raw_job_id is not None else ""
    if not job_id:
        raise SalesforceAPIError("Tooling API did not return an Apex test run job ID.")

    # Poll ApexTestQueueItem until all queued items reach a terminal state.
    deadline = time.monotonic() + poll_timeout
    final_status = "Queued"
    while True:
        queue_records = client.tooling_query(
            f"SELECT Id, Status, ExtendedStatus FROM ApexTestQueueItem "
            f"WHERE ParentJobId = '{job_id}'"
        )
        statuses = {str(r.get("Status", "")) for r in queue_records}
        if queue_records and statuses.issubset(TERMINAL_QUEUE_STATUSES):
            if "Failed" in statuses:
                final_status = "Failed"
            elif "Aborted" in statuses:
                final_status = "Aborted"
            else:
                final_status = "Completed"
            break

        if time.monotonic() >= deadline:
            raise SalesforceAPIError(
                f"Timed out after {poll_timeout:.0f}s waiting for Apex test job {job_id}."
            )
        time.sleep(poll_interval)

    # Fetch individual ApexTestResult rows
    raw_results = client.tooling_query(
        "SELECT ApexClass.Name, MethodName, Outcome, RunTime, Message, StackTrace "
        f"FROM ApexTestResult WHERE AsyncApexJobId = '{job_id}'"
    )
    results: list[TestCaseResult] = []
    for row in raw_results:
        cls_obj = row.get("ApexClass") or {}
        cls_name = cls_obj.get("Name", "UnknownClass") if isinstance(cls_obj, dict) else "UnknownClass"
        outcome_raw = str(row.get("Outcome", "Fail"))
        if outcome_raw not in ("Pass", "Fail", "Skip", "CompileFail"):
            outcome_raw = "Fail"
        results.append(
            TestCaseResult(
                class_name=cls_name,
                method_name=str(row.get("MethodName", "unknown")),
                outcome=outcome_raw,  # type: ignore[arg-type]
                runtime_ms=int(row.get("RunTime") or 0),
                message=row.get("Message"),
                stack_trace=row.get("StackTrace"),
            )
        )

    # Fetch ApexCodeCoverageAggregate
    raw_cov = client.tooling_query(
        "SELECT ApexClassOrTrigger.Name, NumLinesCovered, NumLinesUncovered "
        "FROM ApexCodeCoverageAggregate"
    )
    coverage_records: list[CoverageRecord] = []
    total_covered = 0
    total_uncovered = 0
    for row in raw_cov:
        obj = row.get("ApexClassOrTrigger") or {}
        name = obj.get("Name", "Unknown") if isinstance(obj, dict) else "Unknown"
        covered = int(row.get("NumLinesCovered") or 0)
        uncovered = int(row.get("NumLinesUncovered") or 0)
        denom = covered + uncovered
        pct = round((covered / denom) * 100.0, 2) if denom > 0 else 100.0
        total_covered += covered
        total_uncovered += uncovered
        coverage_records.append(
            CoverageRecord(
                apex_class_or_trigger=name,
                lines_covered=covered,
                lines_uncovered=uncovered,
                coverage_percent=pct,
            )
        )

    overall_cov = (
        round((total_covered / (total_covered + total_uncovered)) * 100.0, 2)
        if (total_covered + total_uncovered) > 0
        else 0.0
    )

    passed = sum(1 for r in results if r.outcome == "Pass")
    failed = sum(1 for r in results if r.outcome in ("Fail", "CompileFail"))
    skipped_cnt = sum(1 for r in results if r.outcome == "Skip")
    total = len(results)
    pass_rate = round((passed / total) * 100.0, 2) if total else 0.0

    findings: list[Finding] = []
    for res in results:
        if res.outcome in ("Fail", "CompileFail"):
            findings.append(
                Finding(
                    rule_id="TEST001",
                    category=Category.TESTS,
                    severity=Severity.CRITICAL,
                    message=(
                        f"Apex test failed: {res.class_name}.{res.method_name} — "
                        f"{res.message or res.outcome}"
                    ),
                    remediation="Inspect the stack trace and resolve the failure before deploying.",
                    blocker=True,
                    metadata={"stack_trace": res.stack_trace},
                )
            )
    if total > 0 and overall_cov < min_coverage:
        findings.append(
            Finding(
                rule_id="TEST002",
                category=Category.TESTS,
                severity=Severity.CRITICAL,
                message=(
                    f"Aggregate Apex code coverage is {overall_cov:.1f}%, "
                    f"below the Salesforce minimum of {min_coverage:.0f}%."
                ),
                remediation="Increase unit test coverage to at least 75% across Apex classes/triggers.",
                blocker=True,
            )
        )

    return TestRunSummary(
        mode=RunMode.LIVE,
        skipped=False,
        job_id=job_id,
        status=final_status,
        total_tests=total,
        passed=passed,
        failed=failed,
        skipped_tests=skipped_cnt,
        pass_rate_percent=pass_rate,
        overall_coverage_percent=overall_cov,
        results=results,
        coverage=coverage_records,
        findings=findings,
    )
