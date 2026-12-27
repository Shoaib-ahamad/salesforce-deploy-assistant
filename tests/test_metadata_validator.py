"""Unit tests for the Salesforce metadata validator."""

from pathlib import Path

from src.metadata.validator import validate_metadata

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_clean_sample_project_is_valid() -> None:
    summary = validate_metadata(REPO_ROOT / "sample_project" / "clean")
    assert summary.valid is True
    assert summary.project_format == "sfdx"
    assert summary.package_xml_found is True
    assert summary.declared_members == 4
    assert summary.findings == []


def test_flawed_sample_project_catches_xml_and_missing_dep() -> None:
    summary = validate_metadata(REPO_ROOT / "sample_project" / "flawed")
    assert summary.valid is False
    rule_ids = {f.rule_id for f in summary.findings}
    assert "META002" in rule_ids  # Malformed layout XML
    assert "META009" in rule_ids  # MissingHelperClass in package.xml
    assert "META010" in rule_ids  # Invoice__c layout references missing custom object


def test_missing_meta_xml_pair_flagged(tmp_path: Path) -> None:
    classes_dir = tmp_path / "src" / "classes"
    classes_dir.mkdir(parents=True)
    (classes_dir / "Orphaned.cls").write_text("public with sharing class Orphaned {}", encoding="utf-8")

    summary = validate_metadata(tmp_path)
    assert summary.project_format == "metadata_api"
    assert summary.valid is False
    assert any(f.rule_id == "META005" for f in summary.findings)


def test_nonexistent_project_path_returns_meta000(tmp_path: Path) -> None:
    summary = validate_metadata(tmp_path / "does-not-exist")
    assert summary.valid is False
    assert any(f.rule_id == "META000" for f in summary.findings)


def test_missing_required_apex_tags_flagged(tmp_path: Path) -> None:
    classes_dir = tmp_path / "force-app" / "main" / "default" / "classes"
    classes_dir.mkdir(parents=True)
    (classes_dir / "Demo.cls").write_text("public with sharing class Demo {}", encoding="utf-8")
    (classes_dir / "Demo.cls-meta.xml").write_text(
        '<ApexClass xmlns="http://soap.sforce.com/2006/04/metadata"><apiVersion>60.0</apiVersion></ApexClass>',
        encoding="utf-8",
    )

    summary = validate_metadata(tmp_path)
    assert summary.valid is False
    assert any(f.rule_id == "META003" and "status" in f.message for f in summary.findings)
