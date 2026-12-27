"""Salesforce OAuth 2.0 authentication and retrying REST/Tooling API client.

Supports:
- ``client_credentials`` flow (default — simple for Connected Apps in Dev/Sandbox orgs)
- ``jwt_bearer`` flow (enterprise CI/CD; requires PyJWT + cryptography)
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from src.core.config import SalesforceCredentials


class SalesforceAuthError(RuntimeError):
    """Raised when OAuth authentication fails or credentials are invalid."""


class SalesforceAPIError(RuntimeError):
    """Raised when a Salesforce REST, Tooling, or Metadata API request fails."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        response_body: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.response_body = response_body


def _build_retrying_session(max_retries: int = 3) -> requests.Session:
    session = requests.Session()
    retry = Retry(
        total=max_retries,
        read=max_retries,
        connect=max_retries,
        backoff_factor=0.5,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset(["GET", "POST", "PUT", "PATCH", "DELETE"]),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


class SalesforceClient:
    """Authenticated Salesforce REST / Tooling API session wrapper."""

    def __init__(
        self,
        credentials: SalesforceCredentials,
        *,
        timeout_seconds: int = 30,
        max_retries: int = 3,
        session: requests.Session | None = None,
    ) -> None:
        self.credentials = credentials
        self.timeout_seconds = timeout_seconds
        self.session = session or _build_retrying_session(max_retries=max_retries)
        self.access_token: str | None = None
        self.instance_url: str | None = credentials.instance_url
        self.token_obtained_at: float | None = None

    @property
    def api_version(self) -> str:
        return self.credentials.api_version

    def authenticate(self) -> str:
        """Obtain an OAuth 2.0 access token and return it."""
        try:
            self.credentials.validate_for_auth()
        except ValueError as exc:
            raise SalesforceAuthError(str(exc)) from exc

        if self.credentials.auth_flow == "client_credentials":
            payload = self._authenticate_client_credentials()
        elif self.credentials.auth_flow == "jwt_bearer":
            payload = self._authenticate_jwt_bearer()
        else:
            raise SalesforceAuthError(
                f"Unsupported auth flow: {self.credentials.auth_flow}"
            )

        token = payload.get("access_token")
        instance_url = payload.get("instance_url") or self.credentials.instance_url
        if not token or not instance_url:
            raise SalesforceAuthError(
                "OAuth response did not include access_token and instance_url."
            )

        self.access_token = str(token)
        self.instance_url = str(instance_url).rstrip("/")
        self.token_obtained_at = time.time()
        return self.access_token

    def _authenticate_client_credentials(self) -> dict[str, Any]:
        token_url = f"{self.credentials.login_url}/services/oauth2/token"
        data = {
            "grant_type": "client_credentials",
            "client_id": self.credentials.client_id,
            "client_secret": self.credentials.client_secret,
        }
        return self._post_token(token_url, data)

    def _authenticate_jwt_bearer(self) -> dict[str, Any]:
        try:
            import jwt  # type: ignore[import-not-found]
        except ImportError as exc:
            raise SalesforceAuthError(
                "PyJWT and cryptography are required for SF_AUTH_FLOW=jwt_bearer. "
                "Install them via: pip install PyJWT cryptography"
            ) from exc

        key_path = Path(str(self.credentials.private_key_path))
        private_key = key_path.read_text(encoding="utf-8")
        now = int(time.time())
        assertion = jwt.encode(
            {
                "iss": self.credentials.client_id,
                "sub": self.credentials.username,
                "aud": self.credentials.login_url,
                "exp": now + 180,
            },
            private_key,
            algorithm="RS256",
        )
        token_url = f"{self.credentials.login_url}/services/oauth2/token"
        data = {
            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
            "assertion": assertion,
        }
        return self._post_token(token_url, data)

    def _post_token(self, token_url: str, data: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self.session.post(
                token_url, data=data, timeout=self.timeout_seconds
            )
        except requests.RequestException as exc:
            raise SalesforceAuthError(f"Network error contacting Salesforce OAuth: {exc}") from exc

        if response.status_code >= 400:
            raise SalesforceAuthError(
                f"Salesforce OAuth failed (HTTP {response.status_code}): {response.text}"
            )
        try:
            return response.json()
        except ValueError as exc:
            raise SalesforceAuthError("Invalid JSON returned by Salesforce OAuth endpoint.") from exc

    def _headers(self) -> dict[str, str]:
        if not self.access_token:
            self.authenticate()
        return {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        allow_retry_auth: bool = True,
    ) -> Any:
        """Execute an authenticated request against the connected Salesforce instance."""
        if not self.instance_url or not self.access_token:
            self.authenticate()

        url = path if path.startswith("http") else f"{self.instance_url}{path}"
        try:
            response = self.session.request(
                method=method.upper(),
                url=url,
                headers=self._headers(),
                params=params,
                json=json_body,
                timeout=self.timeout_seconds,
            )
        except requests.RequestException as exc:
            raise SalesforceAPIError(f"Salesforce API network error: {exc}") from exc

        if response.status_code == 401 and allow_retry_auth:
            # Token may have expired; refresh once and retry.
            self.access_token = None
            self.authenticate()
            return self.request(
                method,
                path,
                params=params,
                json_body=json_body,
                allow_retry_auth=False,
            )

        if response.status_code >= 400:
            raise SalesforceAPIError(
                f"Salesforce API error (HTTP {response.status_code}) on {method.upper()} {path}: {response.text}",
                status_code=response.status_code,
                response_body=response.text,
            )

        if not response.text.strip():
            return None
        try:
            return response.json()
        except ValueError:
            return response.text

    def tooling_query(self, soql: str) -> list[dict[str, Any]]:
        """Execute a SOQL query against the Salesforce Tooling API."""
        path = f"/services/data/{self.api_version}/tooling/query"
        data = self.request("GET", path, params={"q": soql})
        if isinstance(data, dict):
            return list(data.get("records", []))
        return []
