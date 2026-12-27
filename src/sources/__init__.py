"""Multi-source Salesforce project loaders (GitHub, ZIP upload, local path, demo)."""

from src.sources.github import clone_github_repo, parse_github_url
from src.sources.locator import SourceDescriptor, SourceError, discover_salesforce_roots
from src.sources.resolver import is_github_url, resolve_source
from src.sources.zip_loader import extract_zip_safely

__all__ = [
    "SourceDescriptor",
    "SourceError",
    "clone_github_repo",
    "discover_salesforce_roots",
    "extract_zip_safely",
    "is_github_url",
    "parse_github_url",
    "resolve_source",
]
