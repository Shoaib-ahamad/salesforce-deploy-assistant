"""Unified resolver turning a GitHub URL, ZIP file, local path, or demo flag into a scannable root."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from src.sources.github import clone_github_repo, is_github_url
from src.sources.locator import SourceDescriptor, SourceError, discover_salesforce_roots
from src.sources.zip_loader import extract_zip_safely

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEMO_FIXTURE_DIR = PROJECT_ROOT / "tests" / "fixtures" / "sample-sf-app"


@contextmanager
def resolve_source(
    target: str | Path | None = None,
    *,
    demo: bool = False,
    branch: str | None = None,
    github_token: str | None = None,
) -> Iterator[SourceDescriptor]:
    """Yield a ``SourceDescriptor`` ready for scanning, guaranteeing temp cleanup."""
    if demo:
        if not DEMO_FIXTURE_DIR.is_dir():
            raise SourceError(f"Bundled demo fixture directory is missing: {DEMO_FIXTURE_DIR}")
        _, detected_roots, _ = discover_salesforce_roots(DEMO_FIXTURE_DIR)
        yield SourceDescriptor(
            source_type="demo",
            display_label="demo/sample-sf-app",
            root_path=DEMO_FIXTURE_DIR.resolve(),
            detected_roots=detected_roots,
        )
        return

    if target is None:
        raise SourceError("Provide a GitHub URL, local directory, ZIP file, or demo=True.")

    raw = str(target).strip()
    if is_github_url(raw):
        with clone_github_repo(raw, branch=branch, github_token=github_token) as desc:
            yield desc
        return

    path = Path(raw).resolve()
    if not path.exists():
        raise SourceError(f"Path does not exist: {raw}")

    if path.is_file() and path.suffix.lower() == ".zip":
        with extract_zip_safely(path, display_name=path.name) as desc:
            yield desc
        return

    if not path.is_dir():
        raise SourceError(f"Expected a directory, .zip file, or GitHub URL, got: {raw}")

    _, detected_roots, _ = discover_salesforce_roots(path)
    yield SourceDescriptor(
        source_type="local",
        display_label=path.name or str(path),
        root_path=path,
        detected_roots=detected_roots,
    )
