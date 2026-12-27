"""Unit tests for Salesforce Tooling API test runner (mock + mocked HTTP live mode)."""

from unittest.mock import MagicMock

import pytest

from src.auth.salesforce_auth import SalesforceAPIError
from src.core.models import ApexSummary, Category, FileMetric, Finding, RunMode, Severity
from src.sf_testing.test_runner import run_live_tests, run_mock_tests


def test_mock_tests_pass_for_clean_apex() -> None:
    apex = ApexSummary(
        file_metrics=[
            FileMetric(file_path="a.cls", file_name="AccountService.cls", file_type="class")
        ]
    )
    summary = run_mock_tests(apex)
    assert summary.mode == RunMode.MOCK
    assert summary.failed == 0
    assert summary.overall_coverage_percent >= 75.0
    assert summary.findings == []


def test_mock_tests_fail_for_critical_apex() -> None:
    apex = ApexSummary(
        file_metrics=[
            FileMetric(file_path="a.cls", file_name="OppProcessor.cls", file_type="class")
        ],
        findings=[
            Finding(
                rule_id="APEX001",
                category=Category.APEX,
                severity=Severity.CRITICAL,
                message="SOQL in loop",
                blocker=True,
            )
        ],
    )
    summary = run_mock_tests(apex)
    assert summary.failed >= 1
    assert summary.overall_coverage_percent < 75.0
    assert any(f.rule_id == "TEST001" for f in summary.findings)
    assert any(f.rule_id == "TEST002" for f in summary.findings)


def test_live_tests_polls_and_aggregates_results() -> None:
    client = MagicMock()
    client.api_version = "v60.0"
    client.request.return_value = "707JOBID0001AAA"
    client.tooling_query.side_effect = [
        [{"Id": "7091", "Status": "Completed", "ExtendedStatus": None}],
        [
            {
                "ApexClass": {"Name": "AccountServiceTest"},
                "MethodName": "testUpdate",
                "Outcome": "Pass",
                "RunTime": 310,
                "Message": None,
                "StackTrace": None,
            },
            {
                "ApexClass": {"Name": "AccountServiceTest"},
                "MethodName": "testBulkFail",
                "Outcome": "Fail",
                "RunTime": 900,
                "Message": "Assert failed",
                "StackTrace": "Class.AccountServiceTest.testBulkFail: line 12",
            },
        ],
        [
            {
                "ApexClassOrTrigger": {"Name": "AccountService"},
                "NumLinesCovered": 80,
                "NumLinesUncovered": 20,
            }
        ],
    ]

    summary = run_live_tests(client, test_suite="SmokeTests", poll_interval=0.01, poll_timeout=2.0)
    assert summary.mode == RunMode.LIVE
    assert summary.job_id == "707JOBID0001AAA"
    assert summary.total_tests == 2
    assert summary.passed == 1
    assert summary.failed == 1
    assert summary.overall_coverage_percent == 80.0
    assert any(f.rule_id == "TEST001" for f in summary.findings)


def test_live_tests_raises_when_missing_job_id() -> None:
    client = MagicMock()
    client.api_version = "v60.0"
    client.request.return_value = ""

    with pytest.raises(SalesforceAPIError):
        run_live_tests(client)
