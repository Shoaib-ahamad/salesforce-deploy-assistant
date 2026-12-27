"""Secure shallow GitHub repository cloner with guaranteed temp-dir cleanup."""

from __future__ import annotations

import base64
import os
import re
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from typing import Iterator
from urllib.parse import urlparse

from src.sources.locator import SourceDescriptor, SourceError, discover_salesforce_roots

# Strict safe GitHub repo path pattern: /owner/repo (optional .git)
_OWNER_REPO_RE = re.compile(r"^/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")
# Safe branch/tag/ref name (disallow option injection, spaces, control chars, ..)
_BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/\-]{0,127}$")
_ALLOWED_HOSTS = {"github.com", "www.github.com"}


def is_github_url(value: str) -> bool:
    """Return True if ``value`` looks like an HTTP(S) GitHub repository URL."""
    stripped = (value or "").strip()
    if not stripped.lower().startswith(("https://", "http://")):
        return False
    parsed = urlparse(stripped)
    return (parsed.hostname or "").lower() in _ALLOWED_HOSTS


def parse_github_url(repo_url: str) -> tuple[str, str, str]:
    """Validate and normalize a GitHub repository URL.

    Returns ``(normalized_clone_url, owner, repo)``.
    Raises ``SourceError`` for non-GitHub hosts, non-HTTPS schemes, or malformed paths.
    """
    raw = (repo_url or "").strip()
    if not raw:
        raise SourceError("GitHub repository URL is required.")

    parsed = urlparse(raw)
    if parsed.scheme.lower() != "https":
        raise SourceError("Only https:// GitHub repository URLs are supported.")

    host = (parsed.hostname or "").lower()
    if host not in _ALLOWED_HOSTS:
        raise SourceError(
            f"Unsupported repository host '{host or raw}'. Only github.com URLs are allowed."
        )

    if parsed.username or parsed.password:
        raise SourceError(
            "Do not embed credentials directly in the repository URL. "
            "Use the optional github_token field instead."
        )

    match = _OWNER_REPO_RE.match(parsed.path)
    if not match:
        raise SourceError(
            "Invalid GitHub repository URL. Expected format: https://github.com/<owner>/<repo>"
        )

    owner, repo = match.group(1), match.group(2)
    if owner in (".", "..") or repo in (".", ".."):
        raise SourceError("Invalid owner or repository name in GitHub URL.")

    normalized = f"https://github.com/{owner}/{repo}.git"
    return normalized, owner, repo


def _validate_branch(branch: str | None) -> str | None:
    if branch is None:
        return None
    cleaned = branch.strip()
    if not cleaned:
        return None
    if cleaned.startswith("-") or ".." in cleaned or not _BRANCH_RE.match(cleaned):
        raise SourceError(f"Invalid branch name: '{cleaned}'.")
    return cleaned


def _scrub_secret(text: str, secret: str | None) -> str:
    if not text or not secret:
        return text
    return text.replace(secret, "***")


def _build_git_env(github_token: str | None) -> dict[str, str]:
    """Build subprocess environment for git without exposing tokens in argv or disk."""
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_ASKPASS"] = "echo"
    if github_token:
        basic = base64.b64encode(f"x-access-token:{github_token}".encode("utf-8")).decode("ascii")
        env["GIT_CONFIG_COUNT"] = "1"
        env["GIT_CONFIG_KEY_0"] = "http.https://github.com/.extraheader"
        env["GIT_CONFIG_VALUE_0"] = f"AUTHORIZATION: basic {basic}"
    return env


@contextmanager
def clone_github_repo(
    repo_url: str,
    *,
    branch: str | None = None,
    github_token: str | None = None,
    timeout_seconds: int = 90,
) -> Iterator[SourceDescriptor]:
    """Shallow-clone a GitHub repository into a temporary directory.

    The temporary directory is ALWAYS removed when the context exits (even on failure).
    """
    if shutil.which("git") is None:
        raise SourceError(
            "git is not installed or not available on PATH. Install git to scan GitHub repositories."
        )

    clone_url, owner, repo = parse_github_url(repo_url)
    clean_branch = _validate_branch(branch)
    token = (github_token or "").strip() or None

    cmd = ["git", "clone", "--depth", "1", "--single-branch", "--no-tags"]
    if clean_branch:
        cmd.extend(["--branch", clean_branch])

    with tempfile.TemporaryDirectory(prefix="sfda_gh_") as tmp:
        dest = os.path.join(tmp, repo)
        cmd.extend(["--", clone_url, dest])

        try:
            proc = subprocess.run(
                cmd,
                env=_build_git_env(token),
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise SourceError(
                f"Timed out after {timeout_seconds}s while cloning {owner}/{repo}."
            ) from exc
        except OSError as exc:
            raise SourceError(f"Failed to execute git clone: {exc}") from exc

        if proc.returncode != 0:
            err_msg = _scrub_secret((proc.stderr or proc.stdout or "").strip(), token)
            lower = err_msg.lower()
            if "could not read username" in lower or "authentication failed" in lower:
                raise SourceError(
                    f"Authentication failed for {owner}/{repo}. "
                    "If this is a private repo, provide a valid GitHub Personal Access Token."
                )
            if "not found" in lower and ("branch" in lower or "remote branch" in lower):
                raise SourceError(
                    f"Branch '{clean_branch}' was not found in {owner}/{repo}."
                )
            if "repository not found" in lower:
                raise SourceError(
                    f"Repository '{owner}/{repo}' not found or access denied."
                )
            raise SourceError(
                f"Failed to clone {owner}/{repo}: {err_msg or f'git exited with code {proc.returncode}'}"
            )

        from pathlib import Path

        dest_path = Path(dest).resolve()
        _, detected_roots, _ = discover_salesforce_roots(dest_path)
        ref_label = f"@{clean_branch}" if clean_branch else ""
        yield SourceDescriptor(
            source_type="github",
            display_label=f"github.com/{owner}/{repo}{ref_label}",
            root_path=dest_path,
            repo_url=f"https://github.com/{owner}/{repo}",
            branch=clean_branch,
            detected_roots=detected_roots,
        )
