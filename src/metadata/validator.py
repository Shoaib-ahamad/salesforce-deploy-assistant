"""Salesforce metadata XML, folder structure, and dependency validator.

Supports both:
- SFDX source format (e.g. ``force-app/main/default/classes/Foo.cls-meta.xml``)
- Classic Metadata API format (e.g. ``src/classes/Foo.cls-meta.xml`` + ``package.xml``)
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from xml.parsers.expat import ExpatError

import xmltodict

from src.core.models import Category, Finding, MetadataSummary, Severity
from src.sources.locator import discover_salesforce_roots

STANDARD_FOLDERS = {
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

METADATA_REQUIRED_TAGS: dict[str, tuple[str, ...]] = {
    "ApexClass": ("apiVersion", "status"),
    "ApexTrigger": ("apiVersion", "status"),
    "CustomObject": ("label", "pluralLabel"),
    "CustomField": ("label", "type"),
    "Layout": ("layoutSections",),
}

PACKAGE_TYPE_TO_FOLDER: dict[str, str] = {
    "ApexClass": "classes",
    "ApexTrigger": "triggers",
    "CustomObject": "objects",
    "CustomField": "objects",
    "Layout": "layouts",
    "Flow": "flows",
    "PermissionSet": "permissionsets",
    "Profile": "profiles",
}

PACKAGE_TYPE_TO_EXT: dict[str, tuple[str, ...]] = {
    "ApexClass": (".cls",),
    "ApexTrigger": (".trigger",),
    "CustomObject": (".object", ".object-meta.xml"),
    "CustomField": (".field-meta.xml",),
    "Layout": (".layout", ".layout-meta.xml"),
}

VALID_APEX_STATUSES = {"Active", "Inactive", "Deleted"}
API_VERSION_RE = re.compile(r"^\d+\.\d+$")


def _rel(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _detect_format(root: Path) -> tuple[str, list[Path]]:
    """Detect SFDX vs Classic Metadata API project layout and return source roots."""
    sfdx_roots: list[Path] = []
    if (root / "force-app" / "main" / "default").is_dir():
        sfdx_roots.append(root / "force-app" / "main" / "default")
    elif (root / "main" / "default").is_dir():
        sfdx_roots.append(root / "main" / "default")

    classic_root = root / "src" if (root / "src").is_dir() else None
    has_classic_folders = bool(
        classic_root
        and any((classic_root / name).is_dir() for name in STANDARD_FOLDERS)
    )

    if sfdx_roots and has_classic_folders:
        assert classic_root is not None
        return "mixed", [*sfdx_roots, classic_root]
    if sfdx_roots:
        return "sfdx", sfdx_roots
    if has_classic_folders and classic_root is not None:
        return "metadata_api", [classic_root]

    # Check if root itself holds Salesforce metadata folders directly
    if any((root / name).is_dir() for name in STANDARD_FOLDERS):
        return "metadata_api", [root]

    return "unknown", [root]


def _parse_xml_file(
    xml_path: Path, root: Path, findings: list[Finding]
) -> dict[str, Any] | None:
    """Parse an XML file with xmltodict and record structured findings on failure."""
    rel_path = _rel(xml_path, root)
    try:
        content = xml_path.read_text(encoding="utf-8")
    except OSError as exc:
        findings.append(
            Finding(
                rule_id="META001",
                category=Category.METADATA,
                severity=Severity.CRITICAL,
                message=f"Could not read XML file: {exc}",
                file_path=rel_path,
                remediation="Verify file permissions and UTF-8 encoding.",
                blocker=True,
            )
        )
        return None

    try:
        parsed = xmltodict.parse(content)
    except ExpatError as exc:
        findings.append(
            Finding(
                rule_id="META002",
                category=Category.METADATA,
                severity=Severity.CRITICAL,
                message=f"Malformed XML: {exc}",
                file_path=rel_path,
                line=exc.lineno,
                remediation="Fix XML syntax errors (closing tags, escaping, or encoding).",
                blocker=True,
            )
        )
        return None

    if not isinstance(parsed, dict) or not parsed:
        findings.append(
            Finding(
                rule_id="META002",
                category=Category.METADATA,
                severity=Severity.CRITICAL,
                message="XML file is empty or has no root element.",
                file_path=rel_path,
                remediation="Add a valid Salesforce metadata XML root element.",
                blocker=True,
            )
        )
        return None

    return parsed


def _validate_metadata_tags(
    parsed: dict[str, Any], xml_path: Path, root: Path, findings: list[Finding]
) -> None:
    """Check required tags and basic values for recognized Salesforce metadata types."""
    rel_path = _rel(xml_path, root)
    root_tag = next(iter(parsed.keys()))
    body = parsed[root_tag]
    if not isinstance(body, dict):
        return

    # Custom objects using only sharingModel/deploymentStatus in SFDX are sometimes minimal;
    # still check label & pluralLabel if it's a top-level CustomObject.
    required = METADATA_REQUIRED_TAGS.get(root_tag, ())
    for tag in required:
        if tag not in body or body[tag] in (None, ""):
            findings.append(
                Finding(
                    rule_id="META003",
                    category=Category.METADATA,
                    severity=Severity.CRITICAL,
                    message=f"<{root_tag}> is missing required tag <{tag}>.",
                    file_path=rel_path,
                    remediation=f"Add a non-empty <{tag}> element inside <{root_tag}>.",
                    blocker=False,
                )
            )

    if root_tag in ("ApexClass", "ApexTrigger"):
        api_ver = str(body.get("apiVersion", "")).strip()
        if api_ver and not API_VERSION_RE.match(api_ver):
            findings.append(
                Finding(
                    rule_id="META004",
                    category=Category.METADATA,
                    severity=Severity.WARNING,
                    message=f"Invalid <apiVersion> value '{api_ver}'. Expected format like '60.0'.",
                    file_path=rel_path,
                    remediation="Set <apiVersion> to a valid Salesforce API version (e.g., 60.0).",
                )
            )
        status = str(body.get("status", "")).strip()
        if status and status not in VALID_APEX_STATUSES:
            findings.append(
                Finding(
                    rule_id="META004",
                    category=Category.METADATA,
                    severity=Severity.WARNING,
                    message=f"Invalid <status> value '{status}'. Expected one of {sorted(VALID_APEX_STATUSES)}.",
                    file_path=rel_path,
                    remediation="Use 'Active', 'Inactive', or 'Deleted'.",
                )
            )


def _check_apex_meta_pairs(
    source_roots: list[Path], root: Path, findings: list[Finding]
) -> None:
    """Verify every .cls / .trigger has a matching -meta.xml file and vice versa."""
    pair_specs = (
        ("classes", ".cls", ".cls-meta.xml"),
        ("triggers", ".trigger", ".trigger-meta.xml"),
    )
    for src_root in source_roots:
        for folder_name, code_ext, meta_ext in pair_specs:
            folder = src_root / folder_name
            if not folder.is_dir():
                continue

            for item in sorted(folder.iterdir()):
                if not item.is_file():
                    continue
                if item.name.endswith(code_ext):
                    expected_meta = folder / f"{item.name}-meta.xml"
                    if not expected_meta.exists():
                        findings.append(
                            Finding(
                                rule_id="META005",
                                category=Category.METADATA,
                                severity=Severity.CRITICAL,
                                message=f"Missing companion metadata file '{expected_meta.name}'.",
                                file_path=_rel(item, root),
                                remediation=f"Create {expected_meta.name} with <apiVersion> and <status>.",
                                blocker=True,
                            )
                        )
                elif item.name.endswith(meta_ext):
                    base_name = item.name[: -len("-meta.xml")]
                    expected_code = folder / base_name
                    if not expected_code.exists():
                        findings.append(
                            Finding(
                                rule_id="META006",
                                category=Category.METADATA,
                                severity=Severity.WARNING,
                                message=f"Orphan metadata file with no matching '{base_name}'.",
                                file_path=_rel(item, root),
                                remediation=f"Restore '{base_name}' or remove the orphan meta XML file.",
                            )
                        )
                else:
                    findings.append(
                        Finding(
                            rule_id="META007",
                            category=Category.METADATA,
                            severity=Severity.INFO,
                            message=f"Unexpected file '{item.name}' inside '{folder_name}/' folder.",
                            file_path=_rel(item, root),
                            remediation=f"Only {code_ext} and {meta_ext} files belong in '{folder_name}/'.",
                        )
                    )


def _index_available_members(source_roots: list[Path]) -> dict[str, set[str]]:
    """Build an index of metadata component names found on disk."""
    index: dict[str, set[str]] = {
        "ApexClass": set(),
        "ApexTrigger": set(),
        "CustomObject": set(),
        "CustomField": set(),
        "Layout": set(),
    }

    for src_root in source_roots:
        classes_dir = src_root / "classes"
        if classes_dir.is_dir():
            for p in classes_dir.glob("*.cls"):
                index["ApexClass"].add(p.stem)

        triggers_dir = src_root / "triggers"
        if triggers_dir.is_dir():
            for p in triggers_dir.glob("*.trigger"):
                index["ApexTrigger"].add(p.stem)

        layouts_dir = src_root / "layouts"
        if layouts_dir.is_dir():
            for p in layouts_dir.iterdir():
                if p.name.endswith(".layout-meta.xml"):
                    index["Layout"].add(p.name[: -len(".layout-meta.xml")])
                elif p.name.endswith(".layout"):
                    index["Layout"].add(p.stem)

        objects_dir = src_root / "objects"
        if objects_dir.is_dir():
            for entry in objects_dir.iterdir():
                if entry.is_dir():
                    obj_name = entry.name
                    index["CustomObject"].add(obj_name)
                    fields_dir = entry / "fields"
                    if fields_dir.is_dir():
                        for fp in fields_dir.glob("*.field-meta.xml"):
                            field_name = fp.name[: -len(".field-meta.xml")]
                            index["CustomField"].add(f"{obj_name}.{field_name}")
                elif entry.name.endswith(".object-meta.xml"):
                    index["CustomObject"].add(
                        entry.name[: -len(".object-meta.xml")]
                    )
                elif entry.name.endswith(".object"):
                    index["CustomObject"].add(entry.stem)

    return index


def _validate_package_xml(
    package_xml: Path,
    root: Path,
    available_members: dict[str, set[str]],
    findings: list[Finding],
) -> int:
    """Validate package.xml structure and verify declared members exist on disk."""
    parsed = _parse_xml_file(package_xml, root, findings)
    if not parsed:
        return 0

    rel_pkg = _rel(package_xml, root)
    pkg = parsed.get("Package")
    if not isinstance(pkg, dict):
        findings.append(
            Finding(
                rule_id="META008",
                category=Category.METADATA,
                severity=Severity.CRITICAL,
                message="package.xml must contain a <Package> root element.",
                file_path=rel_pkg,
                remediation="Wrap <types> and <version> elements inside <Package>.",
                blocker=True,
            )
        )
        return 0

    if not pkg.get("version"):
        findings.append(
            Finding(
                rule_id="META003",
                category=Category.METADATA,
                severity=Severity.WARNING,
                message="package.xml is missing <version> element.",
                file_path=rel_pkg,
                remediation="Add <version>60.0</version> to package.xml.",
            )
        )

    declared_count = 0
    for type_block in _as_list(pkg.get("types")):
        if not isinstance(type_block, dict):
            continue
        type_name = str(type_block.get("name", "")).strip()
        members = [str(m).strip() for m in _as_list(type_block.get("members")) if m]
        if not type_name:
            findings.append(
                Finding(
                    rule_id="META008",
                    category=Category.METADATA,
                    severity=Severity.WARNING,
                    message="<types> block in package.xml is missing <name>.",
                    file_path=rel_pkg,
                    remediation="Specify a valid metadata type <name> (e.g., ApexClass).",
                )
            )
            continue

        for member in members:
            declared_count += 1
            if member == "*":
                continue
            known = available_members.get(type_name)
            if known is not None and member not in known:
                findings.append(
                    Finding(
                        rule_id="META009",
                        category=Category.METADATA,
                        severity=Severity.CRITICAL,
                        message=f"Missing dependency: {type_name} '{member}' declared in package.xml was not found on disk.",
                        file_path=rel_pkg,
                        remediation=f"Add the '{member}' {type_name} file or remove it from package.xml.",
                        blocker=True,
                        metadata={"metadata_type": type_name, "member": member},
                    )
                )

    return declared_count


def _validate_layout_object_refs(
    source_roots: list[Path],
    root: Path,
    available_members: dict[str, set[str]],
    findings: list[Finding],
) -> None:
    """Warn when a Layout references a custom object (__c) missing from the project."""
    for src_root in source_roots:
        layouts_dir = src_root / "layouts"
        if not layouts_dir.is_dir():
            continue
        for p in sorted(layouts_dir.iterdir()):
            if not p.is_file():
                continue
            if p.name.endswith(".layout-meta.xml"):
                layout_name = p.name[: -len(".layout-meta.xml")]
            elif p.name.endswith(".layout"):
                layout_name = p.stem
            else:
                continue
            if "-" not in layout_name:
                continue
            obj_name = layout_name.split("-", 1)[0]
            if obj_name.endswith("__c") and obj_name not in available_members["CustomObject"]:
                findings.append(
                    Finding(
                        rule_id="META010",
                        category=Category.METADATA,
                        severity=Severity.WARNING,
                        message=f"Layout '{layout_name}' references custom object '{obj_name}' which is not in this package.",
                        file_path=_rel(p, root),
                        remediation=f"Confirm '{obj_name}' exists in the target org or include it in the deployment.",
                    )
                )


def _find_package_xmls(root: Path) -> list[Path]:
    """Locate package.xml files (root, manifest/, or src/)."""
    candidates = [
        root / "package.xml",
        root / "manifest" / "package.xml",
        root / "src" / "package.xml",
    ]
    return [c for c in candidates if c.is_file()]


def validate_metadata(project_path: str | Path) -> MetadataSummary:
    """Validate a Salesforce project directory and return a MetadataSummary."""
    root = Path(project_path).resolve()
    findings: list[Finding] = []

    if not root.exists() or not root.is_dir():
        findings.append(
            Finding(
                rule_id="META000",
                category=Category.METADATA,
                severity=Severity.CRITICAL,
                message=f"Project path does not exist or is not a directory: {root}",
                file_path=str(root),
                remediation="Provide a valid Salesforce project directory path.",
                blocker=True,
            )
        )
        return MetadataSummary(valid=False, findings=findings)

    project_format, source_roots, package_xmls = discover_salesforce_roots(root)
    if project_format == "unknown":
        findings.append(
            Finding(
                rule_id="META011",
                category=Category.METADATA,
                severity=Severity.WARNING,
                message="Could not detect standard SFDX (force-app/main/default/) or Metadata API (src/) folder structure.",
                file_path=_rel(root, root),
                remediation="Organize files under force-app/main/default/ or src/ with standard folders (classes, triggers, objects, layouts).",
            )
        )

    files_scanned = 0
    xml_parsed = 0
    seen_xml: set[Path] = set()

    package_xml_set = {p.resolve() for p in package_xmls}

    for src_root in source_roots:
        for path in sorted(src_root.rglob("*")):
            if not path.is_file():
                continue
            rel_parts = path.relative_to(root).parts
            if any(
                part.startswith(".") or part in ("node_modules", "__pycache__", "dist", "build")
                for part in rel_parts
            ):
                continue
            files_scanned += 1
            if path.suffix.lower() == ".xml" and path.resolve() not in package_xml_set:
                seen_xml.add(path.resolve())
                parsed = _parse_xml_file(path, root, findings)
                if parsed is not None:
                    xml_parsed += 1
                    _validate_metadata_tags(parsed, path, root, findings)

    _check_apex_meta_pairs(source_roots, root, findings)
    available_members = _index_available_members(source_roots)

    declared_members = 0
    for pkg_xml in package_xmls:
        files_scanned += 1
        declared_members += _validate_package_xml(pkg_xml, root, available_members, findings)
        # Count it if parse succeeded (no META002/META001 for this file)
        pkg_rel = _rel(pkg_xml, root)
        if not any(f.file_path == pkg_rel and f.rule_id in ("META001", "META002") for f in findings):
            xml_parsed += 1

    _validate_layout_object_refs(source_roots, root, available_members, findings)

    has_critical = any(f.severity == Severity.CRITICAL for f in findings)
    return MetadataSummary(
        project_format=project_format,  # type: ignore[arg-type]
        files_scanned=files_scanned,
        xml_files_parsed=xml_parsed,
        package_xml_found=bool(package_xmls),
        declared_members=declared_members,
        valid=not has_critical,
        findings=findings,
    )
