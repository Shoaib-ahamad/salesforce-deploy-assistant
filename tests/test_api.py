"""Integration tests for the FastAPI dashboard and multi-source scan endpoints."""

from __future__ import annotations

import io
import zipfile
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from src.api import app as api_module
from src.sources.locator import SourceDescriptor

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_health_and_dashboard_and_scan(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(api_module, "REPORTS_DIR", tmp_path)
    monkeypatch.setattr(api_module, "HISTORY_FILE", tmp_path / "history.json")

    client = TestClient(api_module.app)

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    home = client.get("/")
    assert home.status_code == 200
    assert "GitHub Repo URL" in home.text
    assert "Upload ZIP" in home.text
    assert "Try Demo Project" in home.text

    scan = client.post(
        "/api/scan",
        json={
            "project_path": "sample_project/clean",
            "mode": "mock",
            "formats": ["json", "html", "csv"],
        },
    )
    assert scan.status_code == 200, scan.text
    payload = scan.json()
    assert payload["verdict"] == "READY"
    run_id = payload["scan_id"]

    listing = client.get("/api/scans")
    assert listing.status_code == 200
    assert any(item["run_id"] == run_id for item in listing.json())

    html_dl = client.get(f"/api/scans/{run_id}/report?format=html&download=true")
    assert html_dl.status_code == 200
    assert "attachment;" in html_dl.headers.get("content-disposition", "")
    assert "READY" in html_dl.text

    missing = client.get("/api/scans/nonexistent_run/report")
    assert missing.status_code == 404

    outside = client.post(
        "/api/scan",
        json={"project_path": str(tmp_path), "mode": "offline"},
    )
    assert outside.status_code == 403


def test_demo_scan_endpoint_detects_planted_issues(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(api_module, "REPORTS_DIR", tmp_path)
    monkeypatch.setattr(api_module, "HISTORY_FILE", tmp_path / "history.json")

    client = TestClient(api_module.app)
    resp = client.post("/api/scan/demo")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["source_type"] == "demo"
    assert data["verdict"] == "BLOCKED"
    findings = data["report"]["all_findings"]
    assert findings
    assert any(f["severity_label"] == "HIGH" for f in findings)
    assert any(f["rule_id"] == "APEX001" and f["rule_name"] == "SOQL Inside Loop" for f in findings)
    assert any(f["rule_id"] == "APEX003" for f in findings)
    assert any(f["rule_id"] == "META002" for f in findings)
    assert any(f["rule_id"] == "META009" for f in findings)


def test_upload_zip_scan_endpoint(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(api_module, "REPORTS_DIR", tmp_path)
    monkeypatch.setattr(api_module, "HISTORY_FILE", tmp_path / "history.json")

    clean_root = REPO_ROOT / "sample_project" / "clean"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for file_path in clean_root.rglob("*"):
            if file_path.is_file():
                zf.write(file_path, arcname=f"clean-main/{file_path.relative_to(clean_root).as_posix()}")

    client = TestClient(api_module.app)
    resp = client.post(
        "/api/scan/upload",
        files={"file": ("clean-main.zip", buf.getvalue(), "application/zip")},
        data={"mode": "mock"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["source_type"] == "upload"
    assert data["source_label"] == "clean-main.zip"
    assert data["verdict"] == "READY"

    bad = client.post(
        "/api/scan/upload",
        files={"file": ("notes.txt", b"hello", "text/plain")},
    )
    assert bad.status_code == 400


def test_github_scan_endpoint_with_mocked_clone(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(api_module, "REPORTS_DIR", tmp_path)
    monkeypatch.setattr(api_module, "HISTORY_FILE", tmp_path / "history.json")

    @contextmanager
    def fake_clone(repo_url, branch=None, github_token=None):
        yield SourceDescriptor(
            source_type="github",
            display_label="github.com/acme/clean-sf@main",
            root_path=REPO_ROOT / "sample_project" / "clean",
            repo_url=repo_url,
            branch=branch,
        )

    client = TestClient(api_module.app)
    with patch("src.api.app.clone_github_repo", side_effect=fake_clone):
        resp = client.post(
            "/api/scan/github",
            json={
                "repo_url": "https://github.com/acme/clean-sf",
                "branch": "main",
                "github_token": "ghp_never_leak_this_token",
                "mode": "mock",
            },
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["source_type"] == "github"
    assert body["verdict"] == "READY"
    assert "ghp_never_leak_this_token" not in resp.text
