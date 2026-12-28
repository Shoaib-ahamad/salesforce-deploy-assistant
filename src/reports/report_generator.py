"""Multi-format deployment readiness report generator (JSON, HTML, CSV) + history index."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

import pandas as pd
from jinja2 import Environment, FileSystemLoader, select_autoescape

from src.core.models import DeploymentReport

DEFAULT_TEMPLATE_DIR = Path(__file__).resolve().parents[2] / "templates"


def generate_json_report(report: DeploymentReport, output_path: Path) -> Path:
    """Write the complete DeploymentReport as formatted JSON."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    return output_path


def generate_csv_report(report: DeploymentReport, output_path: Path) -> Path:
    """Export findings (or a clean summary row if zero findings) to CSV via pandas."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    rows = [
        {
            "run_id": report.run_id,
            "verdict": report.verdict.value,
            "readiness_score": report.readiness_score,
            "rule_id": f.rule_id,
            "category": f.category.value,
            "severity": f.severity.value,
            "blocker": f.blocker,
            "file_path": f.file_path or "",
            "line": f.line if f.line is not None else "",
            "message": f.message,
            "remediation": f.remediation or "",
        }
        for f in report.all_findings
    ]
    if not rows:
        rows.append(
            {
                "run_id": report.run_id,
                "verdict": report.verdict.value,
                "readiness_score": report.readiness_score,
                "rule_id": "NONE",
                "category": "SUMMARY",
                "severity": "INFO",
                "blocker": False,
                "file_path": report.project_path,
                "line": "",
                "message": "No issues detected.",
                "remediation": "",
            }
        )

    df = pd.DataFrame(rows)
    df.to_csv(output_path, index=False, encoding="utf-8")
    return output_path


def generate_html_report(
    report: DeploymentReport,
    output_path: Path,
    *,
    template_dir: Path | None = None,
) -> Path:
    """Render a standalone styled HTML deployment readiness report via Jinja2."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tpl_dir = template_dir or DEFAULT_TEMPLATE_DIR
    env = Environment(
        loader=FileSystemLoader(str(tpl_dir)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    template = env.get_template("report.html")

    severity_counts = {"CRITICAL": 0, "WARNING": 0, "INFO": 0}
    for f in report.all_findings:
        severity_counts[f.severity.value] = severity_counts.get(f.severity.value, 0) + 1

    html = template.render(
        report=report,
        severity_counts=severity_counts,
        generated_str=report.generated_at.strftime("%Y-%m-%d %H:%M:%S UTC"),
    )
    output_path.write_text(html, encoding="utf-8")
    return output_path


def generate_reports(
    report: DeploymentReport,
    *,
    output_dir: str | Path = "reports",
    formats: Iterable[str] = ("json", "html", "csv"),
    prefix: str | None = None,
) -> dict[str, Path]:
    """Generate requested report formats and return a mapping of format -> output path."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    base_name = prefix or f"report_{report.run_id}"
    generated: dict[str, Path] = {}

    for fmt in formats:
        fmt_l = fmt.strip().lower()
        if fmt_l == "json":
            generated["json"] = generate_json_report(report, out_dir / f"{base_name}.json")
        elif fmt_l == "html":
            generated["html"] = generate_html_report(report, out_dir / f"{base_name}.html")
        elif fmt_l == "csv":
            generated["csv"] = generate_csv_report(report, out_dir / f"{base_name}.csv")
        else:
            raise ValueError(f"Unsupported report format: '{fmt}'. Choose from json, html, csv.")

    return generated


def append_report_history(
    report: DeploymentReport,
    generated_files: dict[str, Path],
    *,
    history_path: str | Path = "reports/history.json",
    max_entries: int = 100,
) -> Path:
    """Append a lightweight index entry to history.json for the FastAPI dashboard."""
    hist_file = Path(history_path)
    hist_file.parent.mkdir(parents=True, exist_ok=True)

    entries: list[dict] = []
    if hist_file.exists():
        try:
            loaded = json.loads(hist_file.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                entries = loaded
        except (OSError, ValueError):
            entries = []

    severity_counts = {"CRITICAL": 0, "WARNING": 0, "INFO": 0}
    for f in report.all_findings:
        severity_counts[f.severity.value] = severity_counts.get(f.severity.value, 0) + 1

    entry = {
        "run_id": report.run_id,
        "generated_at": report.generated_at.isoformat(),
        "project_path": report.project_path,
        "source_type": report.source_type,
        "source_label": report.source_label or report.project_path,
        "mode": report.mode.value,
        "readiness_score": report.readiness_score,
        "verdict": report.verdict.value,
        "blocker_count": len(report.blockers),
        "finding_counts": severity_counts,
        "coverage_percent": report.tests.overall_coverage_percent if not report.tests.skipped else None,
        "tests_passed": report.tests.passed if not report.tests.skipped else None,
        "tests_total": report.tests.total_tests if not report.tests.skipped else None,
        "files": {k: str(v) for k, v in generated_files.items()},
    }
    entries.insert(0, entry)
    entries = entries[:max_entries]
    hist_file.write_text(json.dumps(entries, indent=2), encoding="utf-8")
    return hist_file
