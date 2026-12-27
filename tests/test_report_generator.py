"""Unit tests for JSON, HTML, and CSV report generators + history index."""

import json
from pathlib import Path

from src.core.models import (
    Category,
    DeploymentReport,
    Finding,
    RunMode,
    Severity,
    Verdict,
)
from src.reports.report_generator import append_report_history, generate_reports


def test_generate_all_report_formats_and_history(tmp_path: Path) -> None:
    report = DeploymentReport(
        run_id="test_run_01",
        project_path="sample_project/flawed",
        mode=RunMode.MOCK,
        readiness_score=42.5,
        verdict=Verdict.BLOCKED,
        blockers=["APEX001: SOQL inside loop"],
        all_findings=[
            Finding(
                rule_id="APEX001",
                category=Category.APEX,
                severity=Severity.CRITICAL,
                message="SOQL query detected inside a loop.",
                file_path="classes/Opp.cls",
                line=10,
                blocker=True,
            )
        ],
    )

    files = generate_reports(report, output_dir=tmp_path, formats=("json", "html", "csv"))
    assert set(files.keys()) == {"json", "html", "csv"}

    json_data = json.loads(files["json"].read_text(encoding="utf-8"))
    assert json_data["verdict"] == "BLOCKED"
    assert json_data["readiness_score"] == 42.5

    html_text = files["html"].read_text(encoding="utf-8")
    assert "BLOCKED" in html_text
    assert "APEX001" in html_text
    assert "SOQL query detected inside a loop." in html_text

    csv_text = files["csv"].read_text(encoding="utf-8")
    assert "APEX001" in csv_text
    assert "CRITICAL" in csv_text

    hist_path = append_report_history(report, files, history_path=tmp_path / "history.json")
    hist = json.loads(hist_path.read_text(encoding="utf-8"))
    assert len(hist) == 1
    assert hist[0]["run_id"] == "test_run_01"
