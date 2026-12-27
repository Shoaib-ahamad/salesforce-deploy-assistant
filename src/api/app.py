"""FastAPI backend and interactive web dashboard for the Salesforce Deployment Assistant."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from src.core.models import RULE_NAMES, DeploymentReport, RunMode, severity_display_label
from src.core.pipeline import run_pipeline
from src.sources import SourceError, clone_github_repo, extract_zip_safely, resolve_source

PROJECT_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = PROJECT_ROOT / "templates"
REPORTS_DIR = Path(os.getenv("SFDA_REPORTS_DIR", str(PROJECT_ROOT / "reports")))
HISTORY_FILE = REPORTS_DIR / "history.json"
DEMO_PROJECT_PATH = PROJECT_ROOT / "tests" / "fixtures" / "sample-sf-app"

_SAFE_SCAN_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,80}$")

# CORS configuration (set CORS_ORIGINS="https://your-app.vercel.app" in production)
_raw_origins = os.getenv("CORS_ORIGINS", "*").strip()
_cors_origins = [o.strip() for o in _raw_origins.split(",") if o.strip()] or ["*"]

app = FastAPI(
    title="Automated Salesforce Deployment Assistant",
    version="2.0.0",
    description=(
        "Multi-source pre-deployment quality gate API and dashboard for Salesforce "
        "(GitHub repos, ZIP uploads, local projects, and live org Tooling API tests)."
    ),
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials="*" not in _cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)

templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


class ScanRequest(BaseModel):
    """Legacy request payload for local-path scans."""

    project_path: str = Field(..., description="Absolute or repo-relative path to a Salesforce project.")
    mode: Literal["offline", "mock", "live"] = "mock"
    formats: list[Literal["json", "html", "csv"]] = Field(
        default_factory=lambda: ["json", "html", "csv"]
    )
    test_suite: str | None = None


class GitHubScanRequest(BaseModel):
    """Request payload for scanning a public or private GitHub repository."""

    repo_url: str = Field(..., description="HTTPS GitHub repository URL (e.g. https://github.com/org/repo).")
    branch: str | None = Field(default=None, description="Optional branch or tag name.")
    github_token: str | None = Field(
        default=None,
        description="Optional Personal Access Token for private repositories (never stored or logged).",
    )
    mode: Literal["offline", "mock", "live"] = "mock"


def _read_history() -> list[dict]:
    if not HISTORY_FILE.exists():
        return []
    try:
        data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _resolve_project_path(raw_path: str) -> Path:
    candidate = Path(raw_path)
    if not candidate.is_absolute():
        candidate = (PROJECT_ROOT / candidate).resolve()
    else:
        candidate = candidate.resolve()

    # On public deployments, restrict local-path scans to directories inside the repo
    # unless SFDA_ALLOW_LOCAL_PATHS=true is explicitly enabled.
    allow_any_local = os.getenv("SFDA_ALLOW_LOCAL_PATHS", "false").lower() == "true"
    if not allow_any_local:
        try:
            candidate.relative_to(PROJECT_ROOT.resolve())
        except ValueError as exc:
            raise HTTPException(
                status_code=403,
                detail="Local paths outside the workspace are disabled. Use GitHub URL or ZIP upload instead.",
            ) from exc

    if not candidate.exists() or not candidate.is_dir():
        raise HTTPException(
            status_code=400,
            detail=f"Project path does not exist or is not a directory: {raw_path}",
        )
    return candidate


def _validate_scan_id(scan_id: str) -> str:
    if not _SAFE_SCAN_ID_RE.match(scan_id):
        raise HTTPException(status_code=400, detail="Invalid scan_id format.")
    return scan_id


def _enrich_report_payload(report: DeploymentReport) -> dict:
    """Attach friendly rule names and HIGH/MEDIUM/LOW severity labels for the UI."""
    payload = report.model_dump(mode="json")
    for finding in payload.get("all_findings", []):
        rule_id = finding.get("rule_id", "")
        finding["rule_name"] = RULE_NAMES.get(rule_id, rule_id)
        finding["severity_label"] = severity_display_label(finding.get("severity", "INFO"))
    return payload


def _build_scan_response(report: DeploymentReport, files: dict[str, Path]) -> JSONResponse:
    enriched = _enrich_report_payload(report)
    return JSONResponse(
        content={
            "scan_id": report.run_id,
            "run_id": report.run_id,
            "source_type": report.source_type,
            "source_label": report.source_label or report.project_path,
            "verdict": report.verdict.value,
            "readiness_score": report.readiness_score,
            "blocker_count": len(report.blockers),
            "files": {k: f"/api/scans/{report.run_id}/report?format={k}" for k in files},
            "download_urls": {
                k: f"/api/scans/{report.run_id}/report?format={k}&download=true" for k in files
            },
            "report": enriched,
        }
    )


def _execute_scan(
    target_path: Path,
    *,
    mode: str,
    source_type: str,
    source_label: str,
    formats: list[str] | None = None,
    test_suite: str | None = None,
) -> tuple[DeploymentReport, dict[str, Path]]:
    try:
        run_mode = RunMode(mode)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid scan mode: {mode}") from exc

    return run_pipeline(
        target_path,
        mode=run_mode,
        formats=formats or ["json", "html", "csv"],
        output_dir=REPORTS_DIR,
        test_suite=test_suite,
        source_type=source_type,
        source_label=source_label,
        display_path=source_label,
    )


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness check endpoint."""
    return {"status": "ok", "version": "2.0.0"}


@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request) -> HTMLResponse:
    """Render the interactive dark-mode deployment readiness dashboard."""
    history = _read_history()
    total_runs = len(history)
    avg_score = (
        round(sum(float(item.get("readiness_score", 0)) for item in history) / total_runs, 1)
        if total_runs
        else 0.0
    )
    ready_runs = sum(1 for item in history if item.get("verdict") == "READY")
    blocked_runs = sum(1 for item in history if item.get("verdict") == "BLOCKED")

    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context={
            "history": history,
            "stats": {
                "total_runs": total_runs,
                "avg_score": avg_score,
                "ready_runs": ready_runs,
                "blocked_runs": blocked_runs,
            },
            "demo_available": DEMO_PROJECT_PATH.is_dir(),
        },
    )


@app.get("/api/scans")
@app.get("/api/reports")
def list_reports() -> JSONResponse:
    """Return the indexed list of historical deployment readiness scans."""
    return JSONResponse(content=_read_history())


@app.post("/api/scan/github")
def scan_github(payload: GitHubScanRequest) -> JSONResponse:
    """Shallow-clone a GitHub repository, scan it, and clean up temp storage."""
    token = payload.github_token or None
    try:
        with clone_github_repo(
            payload.repo_url,
            branch=payload.branch,
            github_token=token,
        ) as desc:
            report, files = _execute_scan(
                desc.root_path,
                mode=payload.mode,
                source_type="github",
                source_label=desc.display_label,
            )
    except SourceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _build_scan_response(report, files)


@app.post("/api/scan/upload")
async def scan_upload(
    file: UploadFile = File(...),
    mode: Literal["offline", "mock", "live"] = Form("mock"),
) -> JSONResponse:
    """Accept a .zip archive of a Salesforce project, extract safely, scan, and clean up."""
    filename = Path(file.filename or "upload.zip").name
    if not filename.lower().endswith(".zip"):
        raise HTTPException(status_code=400, detail="Only .zip archives are supported.")

    raw_bytes = await file.read()
    try:
        with extract_zip_safely(raw_bytes, display_name=filename) as desc:
            report, files = _execute_scan(
                desc.root_path,
                mode=mode,
                source_type="upload",
                source_label=desc.display_label,
            )
    except SourceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _build_scan_response(report, files)


@app.post("/api/scan/demo")
def scan_demo(mode: Literal["offline", "mock"] = Query(default="mock")) -> JSONResponse:
    """Run a one-click demo scan on the bundled flawed Salesforce sample project."""
    try:
        with resolve_source(demo=True) as desc:
            report, files = _execute_scan(
                desc.root_path,
                mode=mode,
                source_type="demo",
                source_label=desc.display_label,
            )
    except SourceError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return _build_scan_response(report, files)


@app.post("/api/scan")
def trigger_scan(payload: ScanRequest) -> JSONResponse:
    """Run a readiness scan on a local directory path (kept for backward compatibility)."""
    target = _resolve_project_path(payload.project_path)
    report, files = _execute_scan(
        target,
        mode=payload.mode,
        source_type="local",
        source_label=payload.project_path,
        formats=list(payload.formats),
        test_suite=payload.test_suite,
    )
    return _build_scan_response(report, files)


@app.get("/api/scans/{scan_id}/report")
def get_scan_report(
    scan_id: str,
    format: Literal["json", "html", "csv"] = Query(default="json"),
    download: bool = Query(default=False),
):
    """Return a stored scan report as JSON or a downloadable HTML/JSON/CSV artifact."""
    safe_id = _validate_scan_id(scan_id)
    target = (REPORTS_DIR / f"report_{safe_id}.{format}").resolve()
    if REPORTS_DIR.resolve() not in target.parents or not target.exists():
        raise HTTPException(
            status_code=404,
            detail=f"{format.upper()} report not found for scan_id={safe_id}",
        )

    if format == "json" and not download:
        raw = json.loads(target.read_text(encoding="utf-8"))
        # Enrich with friendly rule names / HIGH-MEDIUM-LOW labels
        for finding in raw.get("all_findings", []):
            rule_id = finding.get("rule_id", "")
            finding.setdefault("rule_name", RULE_NAMES.get(rule_id, rule_id))
            finding.setdefault(
                "severity_label", severity_display_label(finding.get("severity", "INFO"))
            )
        return JSONResponse(content=raw)

    media_types = {
        "json": "application/json",
        "html": "text/html; charset=utf-8",
        "csv": "text/csv; charset=utf-8",
    }
    filename = f"salesforce-report-{safe_id}.{format}" if download else None
    return FileResponse(
        path=target,
        media_type=media_types[format],
        filename=filename,
    )


@app.get("/api/reports/{run_id}")
def get_report(run_id: str) -> JSONResponse:
    """Fetch a single stored JSON report by run ID (backward-compatible alias)."""
    return get_scan_report(run_id, format="json", download=False)


@app.get("/api/reports/{run_id}/{fmt}")
def download_report(run_id: str, fmt: Literal["json", "html", "csv"]) -> FileResponse:
    """Download or view a generated report artifact (backward-compatible alias)."""
    safe_id = _validate_scan_id(run_id)
    target = (REPORTS_DIR / f"report_{safe_id}.{fmt}").resolve()
    if REPORTS_DIR.resolve() not in target.parents or not target.exists():
        raise HTTPException(
            status_code=404, detail=f"{fmt.upper()} report not found for run_id={safe_id}"
        )
    media_types = {
        "json": "application/json",
        "html": "text/html; charset=utf-8",
        "csv": "text/csv; charset=utf-8",
    }
    return FileResponse(path=target, media_type=media_types[fmt])
