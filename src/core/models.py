"""Unified Pydantic schemas shared across validators, runners, scorer, CLI, and API."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


class Severity(str, Enum):
    """Severity levels for static analysis and validation findings."""

    CRITICAL = "CRITICAL"
    WARNING = "WARNING"
    INFO = "INFO"


class Category(str, Enum):
    """Logical categories for findings and scoring."""

    METADATA = "METADATA"
    APEX = "APEX"
    TESTS = "TESTS"
    API = "API"


class Verdict(str, Enum):
    """Deployment readiness verdict emitted by the scoring engine."""

    READY = "READY"
    WARNING = "WARNING"
    BLOCKED = "BLOCKED"


class RunMode(str, Enum):
    """Execution mode for Salesforce-connected stages."""

    OFFLINE = "offline"
    MOCK = "mock"
    LIVE = "live"


class Finding(BaseModel):
    """A single validation, code quality, test, or API finding."""

    rule_id: str
    category: Category
    severity: Severity
    message: str
    file_path: str | None = None
    line: int | None = None
    remediation: str | None = None
    blocker: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)


class FileMetric(BaseModel):
    """Per-file Apex code metrics."""

    file_path: str
    file_name: str
    file_type: Literal["class", "trigger"]
    is_test: bool = False
    lines_of_code: int = 0
    method_count: int = 0
    max_cyclomatic_complexity: int = 0
    has_sharing_declaration: bool | None = None
    has_matching_test: bool | None = None


class MetadataSummary(BaseModel):
    """Summary statistics from the metadata validator."""

    project_format: Literal["sfdx", "metadata_api", "mixed", "unknown"] = "unknown"
    files_scanned: int = 0
    xml_files_parsed: int = 0
    package_xml_found: bool = False
    declared_members: int = 0
    valid: bool = True
    findings: list[Finding] = Field(default_factory=list)


class ApexSummary(BaseModel):
    """Summary statistics from the Apex code quality analyzer."""

    classes_scanned: int = 0
    test_classes_found: int = 0
    triggers_scanned: int = 0
    total_lines_of_code: int = 0
    max_cyclomatic_complexity: int = 0
    average_cyclomatic_complexity: float = 0.0
    file_metrics: list[FileMetric] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)


class TestCaseResult(BaseModel):
    """Outcome of a single Apex test method."""

    __test__ = False

    class_name: str
    method_name: str
    outcome: Literal["Pass", "Fail", "Skip", "CompileFail"]
    runtime_ms: int = 0
    message: str | None = None
    stack_trace: str | None = None


class CoverageRecord(BaseModel):
    """Line coverage details for a single Apex class or trigger."""

    apex_class_or_trigger: str
    lines_covered: int
    lines_uncovered: int
    coverage_percent: float


class TestRunSummary(BaseModel):
    """Aggregated Apex test execution and coverage summary."""

    __test__ = False

    mode: RunMode = RunMode.OFFLINE
    skipped: bool = False
    job_id: str | None = None
    status: str = "NotRun"
    total_tests: int = 0
    passed: int = 0
    failed: int = 0
    skipped_tests: int = 0
    pass_rate_percent: float = 0.0
    overall_coverage_percent: float = 0.0
    results: list[TestCaseResult] = Field(default_factory=list)
    coverage: list[CoverageRecord] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)


class CategoryScore(BaseModel):
    """Score breakdown for one readiness category."""

    category: Category
    score: float = Field(ge=0.0, le=100.0)
    weight: float = Field(ge=0.0, le=100.0)
    weighted_contribution: float = Field(ge=0.0, le=100.0)
    skipped: bool = False
    details: str = ""
    finding_counts: dict[str, int] = Field(default_factory=dict)


class DeploymentResult(BaseModel):
    """Outcome of an optional Metadata API validation or deployment."""

    check_only: bool = True
    deploy_id: str | None = None
    status: str = "NotRun"
    success: bool = False
    components_deployed: int = 0
    components_total: int = 0
    component_errors: list[dict[str, Any]] = Field(default_factory=list)
    message: str | None = None


class DeploymentReport(BaseModel):
    """Top-level report artifact emitted by the pipeline."""

    run_id: str
    generated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    project_path: str
    source_type: Literal["local", "github", "upload", "demo"] = "local"
    source_label: str | None = None
    mode: RunMode
    readiness_score: float = Field(ge=0.0, le=100.0)
    verdict: Verdict
    blockers: list[str] = Field(default_factory=list)
    category_scores: list[CategoryScore] = Field(default_factory=list)
    metadata: MetadataSummary = Field(default_factory=MetadataSummary)
    apex: ApexSummary = Field(default_factory=ApexSummary)
    tests: TestRunSummary = Field(default_factory=TestRunSummary)
    deployment: DeploymentResult | None = None
    all_findings: list[Finding] = Field(default_factory=list)
    api_errors: list[Finding] = Field(default_factory=list)
    duration_seconds: float = 0.0


RULE_NAMES: dict[str, str] = {
    "META000": "Missing Project Directory",
    "META001": "Unreadable Metadata File",
    "META002": "Malformed XML",
    "META003": "Missing Required XML Tag",
    "META004": "Invalid Metadata Value",
    "META005": "Missing Meta XML Pair",
    "META006": "Orphan Meta XML File",
    "META007": "Unexpected File in Folder",
    "META008": "Invalid package.xml Structure",
    "META009": "Missing Dependency in package.xml",
    "META010": "Missing Custom Object Reference",
    "META011": "Unrecognized Folder Structure",
    "APEX001": "SOQL Inside Loop",
    "APEX002": "DML Inside Loop",
    "APEX003": "Hardcoded Salesforce ID",
    "APEX004": "High Cyclomatic Complexity",
    "APEX005": "Missing Sharing Declaration",
    "APEX006": "Missing Test Class",
    "APEX007": "Empty Catch Block",
    "APEX008": "Business Logic in Trigger",
    "TEST001": "Apex Test Failure",
    "TEST002": "Low Apex Code Coverage",
    "API001": "Salesforce API / Auth Error",
}


def severity_display_label(severity: Severity | str) -> Literal["HIGH", "MEDIUM", "LOW"]:
    """Map internal severity enum to concise dashboard labels (HIGH / MEDIUM / LOW)."""
    val = severity.value if isinstance(severity, Severity) else str(severity).upper()
    if val in ("CRITICAL", "HIGH"):
        return "HIGH"
    if val in ("WARNING", "MEDIUM"):
        return "MEDIUM"
    return "LOW"
