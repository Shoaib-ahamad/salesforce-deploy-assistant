"""Optional Salesforce Metadata API deployer (checkOnly dry-run or full deploy).

Uses the REST Metadata Deploy endpoint (multipart ZIP upload) and polls deploy status.
Also supports a safe dry-run packaging preview without touching a live org.
"""

from __future__ import annotations

import io
import time
import zipfile
from pathlib import Path
from typing import Any

import requests

from src.auth.salesforce_auth import SalesforceAPIError, SalesforceClient
from src.core.models import DeploymentResult


def build_metadata_zip(project_path: str | Path) -> tuple[bytes, int]:
    """Package Salesforce metadata files from ``project_path`` into an in-memory ZIP.

    Returns ``(zip_bytes, file_count)``.
    """
    root = Path(project_path).resolve()
    if not root.exists():
        raise FileNotFoundError(f"Project path does not exist: {root}")

    source_dir = root
    if (root / "src").is_dir():
        source_dir = root / "src"
    elif (root / "force-app" / "main" / "default").is_dir():
        source_dir = root / "force-app" / "main" / "default"

    buffer = io.BytesIO()
    count = 0
    with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for item in sorted(source_dir.rglob("*")):
            if not item.is_file():
                continue
            rel = item.relative_to(source_dir)
            if any(part.startswith(".") for part in rel.parts):
                continue
            zf.write(item, arcname=rel.as_posix())
            count += 1

        # Include manifest/package.xml or root package.xml if not already inside source_dir
        for candidate in (root / "package.xml", root / "manifest" / "package.xml"):
            if candidate.is_file() and source_dir not in candidate.parents:
                zf.write(candidate, arcname="package.xml")
                count += 1
                break

    return buffer.getvalue(), count


def deploy_metadata(
    client: SalesforceClient,
    project_path: str | Path,
    *,
    check_only: bool = True,
    test_level: str = "RunLocalTests",
    poll_interval: float = 5.0,
    poll_timeout: float = 600.0,
) -> DeploymentResult:
    """Upload a metadata ZIP via Salesforce Metadata REST deploy endpoint and poll result."""
    zip_bytes, file_count = build_metadata_zip(project_path)
    if file_count == 0:
        raise ValueError(f"No metadata files found to package in: {project_path}")

    if not client.access_token or not client.instance_url:
        client.authenticate()

    url = f"{client.instance_url}/services/data/{client.api_version}/metadata/deployRequest"
    headers = {"Authorization": f"Bearer {client.access_token}"}
    entity_content = {
        "deployOptions": {
            "allowMissingFiles": False,
            "autoUpdatePackage": False,
            "checkOnly": check_only,
            "ignoreWarnings": False,
            "performRetrieve": False,
            "purgeOnDelete": False,
            "rollbackOnError": True,
            "singlePackage": True,
            "testLevel": test_level,
        }
    }

    try:
        import json

        resp = client.session.post(
            url,
            headers=headers,
            files={
                "entity_content": (None, json.dumps(entity_content), "application/json"),
                "file": ("package.zip", zip_bytes, "application/zip"),
            },
            timeout=client.timeout_seconds,
        )
    except requests.RequestException as exc:
        raise SalesforceAPIError(f"Metadata deploy upload failed: {exc}") from exc

    if resp.status_code >= 400:
        raise SalesforceAPIError(
            f"Metadata deploy rejected (HTTP {resp.status_code}): {resp.text}",
            status_code=resp.status_code,
            response_body=resp.text,
        )

    data: dict[str, Any] = resp.json()
    deploy_id = str(data.get("id", ""))
    if not deploy_id:
        raise SalesforceAPIError("Metadata deploy response did not contain a deploy ID.")

    deadline = time.monotonic() + poll_timeout
    status_path = (
        f"/services/data/{client.api_version}/metadata/deployRequest/{deploy_id}"
        "?includeDetails=true"
    )
    while True:
        status_payload = client.request("GET", status_path)
        deploy_result = status_payload.get("deployResult", {}) if isinstance(status_payload, dict) else {}
        if deploy_result.get("done"):
            details = deploy_result.get("details") or {}
            failures = details.get("componentFailures") or []
            if isinstance(failures, dict):
                failures = [failures]
            return DeploymentResult(
                check_only=check_only,
                deploy_id=deploy_id,
                status=str(deploy_result.get("status", "Completed")),
                success=bool(deploy_result.get("success", False)),
                components_deployed=int(deploy_result.get("numberComponentsDeployed") or 0),
                components_total=int(deploy_result.get("numberComponentsTotal") or 0),
                component_errors=list(failures),
                message=deploy_result.get("errorMessage"),
            )

        if time.monotonic() >= deadline:
            raise SalesforceAPIError(
                f"Timed out after {poll_timeout:.0f}s waiting for deploy {deploy_id}."
            )
        time.sleep(poll_interval)
