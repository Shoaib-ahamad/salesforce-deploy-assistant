"""Unit tests for the comment- and string-aware Apex code quality analyzer."""

from pathlib import Path

from src.apex.code_quality import analyze_apex, preprocess_apex

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_preprocess_strips_comments_and_captures_strings() -> None:
    code = """
    // Comment with [SELECT Id FROM Account] and '0015g00000ZZZ999AA'
    /* Block comment
       with '0015g00000YYY888BB' */
    String s = '0015g00000abcDEFGH';
    """
    pre = preprocess_apex(code)
    assert "SELECT" not in pre.code_no_strings
    assert len(pre.strings) == 1
    assert pre.strings[0].value == "0015g00000abcDEFGH"
    assert pre.strings[0].line == 5


def test_clean_sample_project_has_no_apex_findings() -> None:
    summary = analyze_apex(REPO_ROOT / "sample_project" / "clean")
    assert summary.classes_scanned == 3
    assert summary.test_classes_found == 2
    assert summary.triggers_scanned == 1
    assert summary.findings == []


def test_flawed_sample_project_triggers_expected_rules() -> None:
    summary = analyze_apex(REPO_ROOT / "sample_project" / "flawed")
    rules = {f.rule_id for f in summary.findings}
    assert "APEX001" in rules  # SOQL in loop
    assert "APEX002" in rules  # DML in loop
    assert "APEX003" in rules  # Hardcoded Salesforce ID
    assert "APEX004" in rules  # High cyclomatic complexity
    assert "APEX005" in rules  # Missing sharing declaration
    assert "APEX006" in rules  # Missing test class
    assert "APEX007" in rules  # Empty catch block
    assert "APEX008" in rules  # Business logic in trigger

    # Comment-only ID must NOT be flagged
    apex003 = [f for f in summary.findings if f.rule_id == "APEX003"]
    assert len(apex003) == 1
    assert "0015g00000abcDEFGH" in apex003[0].message


def test_bulkified_class_not_flagged_for_soql_in_loop(tmp_path: Path) -> None:
    classes = tmp_path / "classes"
    classes.mkdir()
    (classes / "BulkSvc.cls").write_text(
        """
        public with sharing class BulkSvc {
            public static void run(Set<Id> ids) {
                List<Account> accts = [SELECT Id, Name FROM Account WHERE Id IN :ids];
                for (Account a : accts) {
                    a.Name = a.Name.trim();
                }
                update accts;
            }
        }
        """,
        encoding="utf-8",
    )
    (classes / "BulkSvcTest.cls").write_text(
        "@isTest private class BulkSvcTest {}", encoding="utf-8"
    )
    summary = analyze_apex(tmp_path)
    assert summary.findings == []
