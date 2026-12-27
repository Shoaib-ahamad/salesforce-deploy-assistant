"""Shared source metadata models and smart Salesforce folder discovery."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

SourceType = Literal["local", "github", "upload", "demo"]

SF_STANDARD_FOLDERS = {
    "classes",
    "triggers",
    "objects",
    "layouts",
    "flows",
    "permissionsets",
    "profiles",
    "lwc",
    "aura",
    "tabs",
    "applications",
    "labels",
    "staticresources",
    "customMetadata",
    "flexipages",
    "components",
    "pages",
}

SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".sfdx",
    ".sf",
    "dist",
    "build",
    "reports",
}


class SourceError(RuntimeError):
    """Raised when an external project source cannot be validated, fetched, or extracted."""


@dataclass
class SourceDescriptor:
    """Metadata describing where a scanned Salesforce project came from."""

    source_type: SourceType
    display_label: str
    root_path: Path
    repo_url: str | None = None
    branch: str | None = None
    detected_roots: list[Path] = field(default_factory=list)


def _should_skip_dir(name: str) -> bool:
    return name in SKIP_DIRS or (name.startswith(".") and name not in {".forceignore"})


def _read_sfdx_package_dirs(sfdx_json: Path) -> list[Path]:
    """Read packageDirectories paths from sfdx-project.json if present and valid."""
    try:
        data = json.loads(sfdx_json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    pkg_dirs = data.get("packageDirectories")
    if not isinstance(pkg_dirs, list):
        return []
    found: list[Path] = []
    base = sfdx_json.parent
    for entry in pkg_dirs:
        if not isinstance(entry, dict):
            continue
        raw = entry.get("path")
        if not isinstance(raw, str) or not raw.strip():
            continue
        candidate = (base / raw).resolve()
        # Guard against escaping the repo root via ..
        try:
            candidate.relative_to(base.resolve())
        except ValueError:
            continue
        if not candidate.is_dir():
            continue
        default_dir = candidate / "main" / "default"
        if default_dir.is_dir():
            found.append(default_dir)
        else:
            found.append(candidate)
    return found


def _contains_salesforce_files(folder: Path) -> bool:
    """Return True if a folder holds direct Salesforce metadata/code files."""
    if not folder.is_dir():
        return False
    name = folder.name
    if name in ("classes", "triggers"):
        return any(
            p.is_file() and p.suffix.lower() in (".cls", ".trigger", ".xml")
            for p in folder.iterdir()
        )
    if name in ("objects", "layouts"):
        return any(True for _ in folder.iterdir())
    if name in SF_STANDARD_FOLDERS:
        return any(
            p.is_file() and p.suffix.lower() in (".xml", ".cls", ".trigger", ".object", ".layout")
            for p in folder.rglob("*")
            if p.is_file()
        )
    return False


def discover_salesforce_roots(root: Path) -> tuple[str, list[Path], list[Path]]:
    """Discover Salesforce source roots and package.xml files anywhere inside ``root``.

    Handles:
    - Root-level SFDX projects (``sfdx-project.json`` or ``force-app/main/default/``)
    - Classic Metadata API projects (``src/classes/``, ``src/package.xml``)
    - Monorepos or ZIP archives with one wrapper folder containing the SF project
    - Arbitrary directories holding ``classes/``, ``triggers/``, ``objects/``, or ``layouts/``

    Returns ``(project_format, source_roots, package_xmls)``.
    """
    resolved = root.resolve()
    sfdx_roots: list[Path] = []
    classic_roots: list[Path] = []
    fallback_roots: list[Path] = []
    package_xmls: list[Path] = []
    seen_roots: set[Path] = set()
    seen_pkgs: set[Path] = set()

    def _add_unique(target: list[Path], path: Path) -> None:
        rp = path.resolve()
        if rp not in seen_roots and rp.is_dir():
            seen_roots.add(rp)
            target.append(rp)

    def _add_pkg(path: Path) -> None:
        rp = path.resolve()
        if rp not in seen_pkgs and rp.is_file():
            seen_pkgs.add(rp)
            package_xmls.append(rp)

    # 1. Check direct standard layouts first for speed and accuracy
    direct_sfdx = resolved / "sfdx-project.json"
    if direct_sfdx.is_file():
        for pdir in _read_sfdx_package_dirs(direct_sfdx):
            _add_unique(sfdx_roots, pdir)

    if (resolved / "force-app" / "main" / "default").is_dir():
        _add_unique(sfdx_roots, resolved / "force-app" / "main" / "default")
    elif (resolved / "main" / "default").is_dir():
        _add_unique(sfdx_roots, resolved / "main" / "default")

    if (resolved / "src").is_dir():
        src_dir = resolved / "src"
        if any((src_dir / name).is_dir() for name in SF_STANDARD_FOLDERS):
            _add_unique(classic_roots, src_dir)

    if any((resolved / name).is_dir() for name in SF_STANDARD_FOLDERS):
        _add_unique(classic_roots, resolved)

    for pkg_candidate in (
        resolved / "package.xml",
        resolved / "manifest" / "package.xml",
        resolved / "src" / "package.xml",
    ):
        if pkg_candidate.is_file():
            _add_pkg(pkg_candidate)

    # 2. If nothing matched directly (e.g. monorepo or wrapped ZIP), walk up to depth 5
    if not sfdx_roots and not classic_roots:
        for current_path in _walk_bounded(resolved, max_depth=5):
            sfdx_file = current_path / "sfdx-project.json"
            if sfdx_file.is_file():
                for pdir in _read_sfdx_package_dirs(sfdx_file):
                    _add_unique(sfdx_roots, pdir)

            if current_path.name == "default" and current_path.parent.name == "main":
                if any((current_path / name).is_dir() for name in SF_STANDARD_FOLDERS):
                    _add_unique(sfdx_roots, current_path)
                    continue

            if current_path.name in ("classes", "triggers", "objects", "layouts"):
                if _contains_salesforce_files(current_path):
                    parent = current_path.parent
                    if parent.name == "default" and parent.parent.name == "main":
                        _add_unique(sfdx_roots, parent)
                    else:
                        _add_unique(fallback_roots, parent)

            for pkg_name in ("package.xml",):
                cand = current_path / pkg_name
                if cand.is_file():
                    _add_pkg(cand)

    # Always pick up nested package.xml files when scanning wrapper directories
    if not package_xmls:
        for current_path in _walk_bounded(resolved, max_depth=4):
            cand = current_path / "package.xml"
            if cand.is_file():
                _add_pkg(cand)

    # Deduplicate nested roots: if /repo/a contains /repo/a/classes, keep /repo/a only
    if sfdx_roots and classic_roots:
        combined = _prune_nested_roots([*sfdx_roots, *classic_roots])
        return "mixed", combined, package_xmls
    if sfdx_roots:
        return "sfdx", _prune_nested_roots(sfdx_roots), package_xmls
    if classic_roots:
        return "metadata_api", _prune_nested_roots(classic_roots), package_xmls
    if fallback_roots:
        return "metadata_api", _prune_nested_roots(fallback_roots), package_xmls

    return "unknown", [resolved], package_xmls


def _walk_bounded(root: Path, *, max_depth: int) -> list[Path]:
    """Breadth-first directory walk skipping build/VCS/virtualenv folders."""
    results: list[Path] = []
    stack: list[tuple[Path, int]] = [(root, 0)]
    while stack:
        current, depth = stack.pop(0)
        results.append(current)
        if depth >= max_depth:
            continue
        try:
            children = sorted(current.iterdir())
        except OSError:
            continue
        for child in children:
            if child.is_dir() and not _should_skip_dir(child.name):
                stack.append((child, depth + 1))
    return results


def _prune_nested_roots(roots: list[Path]) -> list[Path]:
    """Drop child roots that are already contained inside another selected root."""
    ordered = sorted(set(r.resolve() for r in roots), key=lambda p: len(p.parts))
    kept: list[Path] = []
    for candidate in ordered:
        if any(parent in candidate.parents for parent in kept):
            continue
        kept.append(candidate)
    return kept
