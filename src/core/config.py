"""Configuration and environment loader for settings.json and .env credentials."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from pydantic import BaseModel, Field

from src.core.models import Severity

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SETTINGS_PATH = PROJECT_ROOT / "config" / "settings.json"


class SalesforceSettings(BaseModel):
    """Non-secret Salesforce API client settings."""

    api_version: str = "v60.0"
    default_auth_flow: Literal["client_credentials", "jwt_bearer"] = "client_credentials"
    timeout_seconds: int = 30
    max_retries: int = 3
    test_poll_interval_seconds: float = 5.0
    test_poll_timeout_seconds: float = 300.0
    deploy_poll_interval_seconds: float = 5.0
    deploy_poll_timeout_seconds: float = 600.0


class ScoringWeights(BaseModel):
    metadata: float = 25.0
    apex: float = 25.0
    tests: float = 40.0
    api_health: float = 10.0


class ScoringThresholds(BaseModel):
    ready_min: float = 85.0
    warning_min: float = 65.0
    min_code_coverage: float = 75.0
    max_cyclomatic_complexity: int = 10


class ScoringPenalties(BaseModel):
    critical: float = 20.0
    warning: float = 7.0
    info: float = 1.0


class HardBlockersConfig(BaseModel):
    block_on_malformed_xml: bool = True
    block_on_missing_dependency: bool = True
    block_on_test_failure: bool = True
    block_on_low_coverage: bool = True
    block_on_api_failure: bool = True
    block_on_critical_apex_rules: list[str] = Field(
        default_factory=lambda: ["APEX001", "APEX002"]
    )


class ScoringSettings(BaseModel):
    weights: ScoringWeights = Field(default_factory=ScoringWeights)
    thresholds: ScoringThresholds = Field(default_factory=ScoringThresholds)
    penalties: ScoringPenalties = Field(default_factory=ScoringPenalties)
    hard_blockers: HardBlockersConfig = Field(default_factory=HardBlockersConfig)


class ApexRuleConfig(BaseModel):
    name: str
    severity: Severity
    enabled: bool = True


class ReportSettings(BaseModel):
    default_output_dir: str = "reports"
    default_formats: list[str] = Field(default_factory=lambda: ["json", "html", "csv"])
    history_file: str = "reports/history.json"


class AppSettings(BaseModel):
    """Top-level validated application configuration."""

    salesforce: SalesforceSettings = Field(default_factory=SalesforceSettings)
    scoring: ScoringSettings = Field(default_factory=ScoringSettings)
    apex_rules: dict[str, ApexRuleConfig] = Field(default_factory=dict)
    reports: ReportSettings = Field(default_factory=ReportSettings)


class SalesforceCredentials(BaseModel):
    """Environment-provided OAuth 2.0 credentials for live Salesforce access."""

    login_url: str = "https://login.salesforce.com"
    api_version: str = "v60.0"
    auth_flow: Literal["client_credentials", "jwt_bearer"] = "client_credentials"
    client_id: str | None = None
    client_secret: str | None = None
    username: str | None = None
    private_key_path: str | None = None
    instance_url: str | None = None

    def validate_for_auth(self) -> None:
        """Raise ValueError with a helpful message if required credentials are missing."""
        if not self.client_id:
            raise ValueError("Missing SF_CLIENT_ID environment variable.")

        if self.auth_flow == "client_credentials":
            if not self.client_secret:
                raise ValueError(
                    "SF_CLIENT_SECRET is required when SF_AUTH_FLOW=client_credentials."
                )
        elif self.auth_flow == "jwt_bearer":
            missing = []
            if not self.username:
                missing.append("SF_USERNAME")
            if not self.private_key_path:
                missing.append("SF_PRIVATE_KEY_PATH")
            if missing:
                raise ValueError(
                    f"Missing required variables for jwt_bearer flow: {', '.join(missing)}."
                )
            if not Path(self.private_key_path).exists():
                raise ValueError(
                    f"SF_PRIVATE_KEY_PATH file does not exist: {self.private_key_path}"
                )
        else:
            raise ValueError(f"Unsupported SF_AUTH_FLOW: {self.auth_flow}")


def load_settings(settings_path: str | Path | None = None) -> AppSettings:
    """Load and validate non-secret settings from config/settings.json."""
    target = Path(settings_path) if settings_path else DEFAULT_SETTINGS_PATH
    if not target.exists():
        return AppSettings()

    with target.open("r", encoding="utf-8") as handle:
        raw = json.load(handle)
    return AppSettings.model_validate(raw)


def load_credentials(
    env_path: str | Path | None = None,
    settings: AppSettings | None = None,
) -> SalesforceCredentials:
    """Load Salesforce OAuth credentials from environment variables / .env file."""
    load_dotenv(dotenv_path=env_path, override=False)

    default_version = settings.salesforce.api_version if settings else "v60.0"
    default_flow = (
        settings.salesforce.default_auth_flow if settings else "client_credentials"
    )
    flow_raw = os.getenv("SF_AUTH_FLOW", default_flow).strip().lower()
    if flow_raw not in ("client_credentials", "jwt_bearer"):
        flow_raw = default_flow

    return SalesforceCredentials(
        login_url=os.getenv("SF_LOGIN_URL", "https://login.salesforce.com").rstrip("/"),
        api_version=os.getenv("SF_API_VERSION", default_version).strip(),
        auth_flow=flow_raw,  # type: ignore[arg-type]
        client_id=os.getenv("SF_CLIENT_ID") or None,
        client_secret=os.getenv("SF_CLIENT_SECRET") or None,
        username=os.getenv("SF_USERNAME") or None,
        private_key_path=os.getenv("SF_PRIVATE_KEY_PATH") or None,
        instance_url=(os.getenv("SF_INSTANCE_URL") or "").rstrip("/") or None,
    )
