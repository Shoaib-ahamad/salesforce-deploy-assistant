"""Comment- and string-aware Apex static code quality analyzer.

Rules implemented:
- APEX001: SOQL query inside loop (governor-limit risk)
- APEX002: DML statement inside loop (governor-limit risk)
- APEX003: Hardcoded 15- or 18-character Salesforce record ID
- APEX004: High cyclomatic complexity in method/trigger
- APEX005: Missing sharing declaration on non-test Apex class
- APEX006: Missing matching @isTest class for production Apex class/trigger
- APEX007: Empty catch block
- APEX008: Business logic (SOQL/DML/loops) placed directly inside a trigger
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from src.core.config import ApexRuleConfig
from src.core.models import ApexSummary, Category, FileMetric, Finding, Severity

# Standard Salesforce 3-char key prefixes for common objects to reduce false positives
SF_ID_PREFIXES = (
    "001", "003", "005", "006", "00D", "00G", "00T", "00U", "00e", "012", "01t",
    "01u", "02s", "068", "069", "00Q", "500", "701", "800", "801", "a0", "a1",
    "a2", "a3",
)
HARDCODED_ID_RE = re.compile(r"^[a-zA-Z0-9]{15}(?:[a-zA-Z0-9]{3})?$")

IS_TEST_RE = re.compile(r"@\s*isTest\b", re.IGNORECASE)
CLASS_DECL_RE = re.compile(
    r"\b(?:public|private|global)\s+(?:(?:abstract|virtual|with\s+sharing|without\s+sharing|inherited\s+sharing)\s+)*class\s+(\w+)",
    re.IGNORECASE,
)
SHARING_RE = re.compile(
    r"\b(?:with\s+sharing|without\s+sharing|inherited\s+sharing)\b",
    re.IGNORECASE,
)
LOOP_START_RE = re.compile(r"\b(?:for|while)\s*\(|\bdo\s*\{", re.IGNORECASE)
SOQL_RE = re.compile(
    r"\[\s*SELECT\b[\s\S]*?\bFROM\b|\bDatabase\.query\s*\(",
    re.IGNORECASE,
)
DML_RE = re.compile(
    r"(?:^|[;{}])\s*(?P<kw>insert|update|upsert|delete|undelete|merge)\s+\w+"
    r"|(?P<db>\bDatabase\.(?:insert|update|upsert|delete|undelete|merge)\s*\()",
    re.IGNORECASE | re.MULTILINE,
)
EMPTY_CATCH_RE = re.compile(
    r"\bcatch\s*\([^)]*\)\s*\{\s*\}",
    re.IGNORECASE,
)
METHOD_DECL_RE = re.compile(
    r"\b(?:public|private|protected|global)\s+"
    r"(?:static\s+|override\s+|virtual\s+|abstract\s+|testMethod\s+)*"
    r"[\w<>\[\],\s]+\s+(\w+)\s*\([^)]*\)\s*\{",
    re.IGNORECASE,
)
DECISION_TOKEN_RE = re.compile(
    r"\b(?:if|for|while|catch|case)\b|&&|\|\||\?(?!=)",
    re.IGNORECASE,
)


@dataclass
class StringLiteral:
    value: str
    line: int


@dataclass
class PreprocessedApex:
    """Apex code with comments removed and string literals blanked (lines preserved)."""

    code_no_strings: str
    code_with_newlines_only: str
    strings: list[StringLiteral]
    lines: list[str]


def _rel(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def preprocess_apex(source: str) -> PreprocessedApex:
    """Strip // and /* */ comments and replace string literals with spaces.

    Preserves exact line numbers and captures string literal values separately
    so hardcoded-ID checks only inspect real strings, not comments or code.
    """
    out: list[str] = []
    strings: list[StringLiteral] = []
    i = 0
    n = len(source)
    line = 1

    while i < n:
        ch = source[i]
        nxt = source[i + 1] if i + 1 < n else ""

        # Line comment //
        if ch == "/" and nxt == "/":
            i += 2
            while i < n and source[i] != "\n":
                i += 1
            continue

        # Block comment /* ... */
        if ch == "/" and nxt == "*":
            i += 2
            while i < n:
                if source[i] == "\n":
                    out.append("\n")
                    line += 1
                elif source[i] == "*" and i + 1 < n and source[i + 1] == "/":
                    i += 2
                    break
                i += 1
            continue

        # Single-quoted Apex string literal
        if ch == "'":
            start_line = line
            buf: list[str] = []
            i += 1
            while i < n:
                c = source[i]
                if c == "\\" and i + 1 < n:
                    buf.append(source[i + 1])
                    i += 2
                    continue
                if c == "'":
                    i += 1
                    break
                if c == "\n":
                    line += 1
                    out.append("\n")
                buf.append(c)
                i += 1
            strings.append(StringLiteral(value="".join(buf), line=start_line))
            out.append("''")
            continue

        if ch == "\n":
            line += 1
        out.append(ch)
        i += 1

    cleaned = "".join(out)
    return PreprocessedApex(
        code_no_strings=cleaned,
        code_with_newlines_only=cleaned,
        strings=strings,
        lines=cleaned.splitlines(),
    )


def _line_number_at(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def _find_matching_brace(text: str, open_index: int) -> int:
    depth = 0
    for idx in range(open_index, len(text)):
        if text[idx] == "{":
            depth += 1
        elif text[idx] == "}":
            depth -= 1
            if depth == 0:
                return idx
    return len(text) - 1


def _is_likely_salesforce_id(value: str) -> bool:
    """Return True if a string literal looks like a 15- or 18-char Salesforce ID."""
    if not HARDCODED_ID_RE.match(value):
        return False
    # Must contain at least one digit (filters out ordinary 15-letter English words)
    if not any(ch.isdigit() for ch in value):
        return False
    # Strong match: starts with a recognized Salesforce key prefix
    if value.startswith(SF_ID_PREFIXES):
        return True
    # Secondary match: mixed uppercase, lowercase, and digits typical of 18-char IDs
    has_upper = any(ch.isupper() for ch in value)
    has_lower = any(ch.islower() for ch in value)
    return len(value) == 18 and has_upper and has_lower


def _loop_spans(code: str) -> list[tuple[int, int]]:
    """Return character (start, end) spans for loop bodies."""
    spans: list[tuple[int, int]] = []
    for match in LOOP_START_RE.finditer(code):
        start = match.start()
        token = match.group(0).lstrip().lower()
        if token.startswith("do"):
            open_brace = code.find("{", match.end() - 1)
            if open_brace != -1:
                spans.append((open_brace, _find_matching_brace(code, open_brace)))
            continue

        # Advance past matching parenthesis of for(...) / while(...)
        paren_idx = code.find("(", start)
        if paren_idx == -1:
            continue
        pdepth = 0
        end_paren = -1
        for idx in range(paren_idx, len(code)):
            if code[idx] == "(":
                pdepth += 1
            elif code[idx] == ")":
                pdepth -= 1
                if pdepth == 0:
                    end_paren = idx
                    break
        if end_paren == -1:
            continue

        # Check for braced body vs single-statement body
        j = end_paren + 1
        while j < len(code) and code[j].isspace():
            j += 1
        if j < len(code) and code[j] == "{":
            spans.append((j, _find_matching_brace(code, j)))
        else:
            semi = code.find(";", j)
            if semi != -1:
                spans.append((j, semi))
    return spans


def _in_any_span(index: int, spans: list[tuple[int, int]]) -> bool:
    return any(s < index < e for s, e in spans)


def _rule_enabled(
    rule_id: str,
    rules_cfg: dict[str, ApexRuleConfig],
    default_severity: Severity,
    default_blockers: set[str],
) -> tuple[bool, Severity, bool]:
    cfg = rules_cfg.get(rule_id)
    if cfg is not None:
        return cfg.enabled, cfg.severity, rule_id in default_blockers
    return True, default_severity, rule_id in default_blockers


def _compute_method_complexities(code: str) -> list[tuple[str, int, int]]:
    """Return list of (method_name, line_number, cyclomatic_complexity)."""
    results: list[tuple[str, int, int]] = []
    skip_names = {"if", "for", "while", "switch", "catch", "return", "class", "new"}
    for match in METHOD_DECL_RE.finditer(code):
        method_name = match.group(1)
        if method_name.lower() in skip_names:
            continue
        open_brace = match.end() - 1
        close_brace = _find_matching_brace(code, open_brace)
        body = code[open_brace + 1 : close_brace]
        complexity = 1 + len(DECISION_TOKEN_RE.findall(body))
        results.append((method_name, _line_number_at(code, match.start()), complexity))
    return results


def _find_apex_files(root: Path) -> list[tuple[Path, str]]:
    """Discover .cls and .trigger files under standard SFDX/classic layouts or root."""
    skip_dirs = {"node_modules", "__pycache__", "dist", "build", "venv"}
    files: list[tuple[Path, str]] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(root).parts
        if any(part.startswith(".") or part in skip_dirs for part in rel_parts):
            continue
        if path.suffix.lower() == ".cls":
            files.append((path, "class"))
        elif path.suffix.lower() == ".trigger":
            files.append((path, "trigger"))
    return files


def analyze_apex(
    project_path: str | Path,
    *,
    max_complexity: int = 10,
    rules_cfg: dict[str, ApexRuleConfig] | None = None,
    critical_blockers: list[str] | None = None,
) -> ApexSummary:
    """Analyze all Apex classes and triggers under ``project_path``."""
    root = Path(project_path).resolve()
    rules = rules_cfg or {}
    blocker_set = set(critical_blockers if critical_blockers is not None else ["APEX001", "APEX002"])
    findings: list[Finding] = []
    file_metrics: list[FileMetric] = []

    if not root.exists() or not root.is_dir():
        return ApexSummary(findings=findings)

    apex_files = _find_apex_files(root)
    parsed_cache: list[tuple[Path, str, str, PreprocessedApex, bool]] = []
    test_class_names: set[str] = set()

    for path, ftype in apex_files:
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError:
            continue
        pre = preprocess_apex(raw)
        is_test = ftype == "class" and bool(IS_TEST_RE.search(pre.code_no_strings))
        stem_lower = path.stem.lower()
        if is_test:
            test_class_names.add(stem_lower)
        parsed_cache.append((path, ftype, raw, pre, is_test))

    classes_scanned = 0
    test_classes_found = 0
    triggers_scanned = 0
    total_loc = 0
    all_complexities: list[int] = []

    for path, ftype, raw, pre, is_test in parsed_cache:
        rel_path = _rel(path, root)
        code = pre.code_no_strings
        loc = sum(1 for ln in raw.splitlines() if ln.strip() and not ln.strip().startswith("//"))
        total_loc += loc

        if ftype == "class":
            classes_scanned += 1
            if is_test:
                test_classes_found += 1
        else:
            triggers_scanned += 1

        spans = _loop_spans(code)

        # APEX001: SOQL inside loop
        enabled, sev, is_blocker = _rule_enabled("APEX001", rules, Severity.CRITICAL, blocker_set)
        if enabled and not is_test:
            for match in SOQL_RE.finditer(code):
                if _in_any_span(match.start(), spans):
                    findings.append(
                        Finding(
                            rule_id="APEX001",
                            category=Category.APEX,
                            severity=sev,
                            message="SOQL query detected inside a loop (governor-limit risk: 100 queries/transaction).",
                            file_path=rel_path,
                            line=_line_number_at(code, match.start()),
                            remediation="Bulkify by collecting IDs/keys in a Set and running one SOQL query before the loop.",
                            blocker=is_blocker and sev == Severity.CRITICAL,
                        )
                    )

        # APEX002: DML inside loop
        enabled, sev, is_blocker = _rule_enabled("APEX002", rules, Severity.CRITICAL, blocker_set)
        if enabled and not is_test:
            for match in DML_RE.finditer(code):
                kw_start = match.start("kw") if match.group("kw") is not None else match.start("db")
                if _in_any_span(kw_start, spans):
                    findings.append(
                        Finding(
                            rule_id="APEX002",
                            category=Category.APEX,
                            severity=sev,
                            message="DML operation detected inside a loop (governor-limit risk: 150 DML statements/transaction).",
                            file_path=rel_path,
                            line=_line_number_at(code, kw_start),
                            remediation="Accumulate sObjects in a List and execute a single DML statement after the loop.",
                            blocker=is_blocker and sev == Severity.CRITICAL,
                        )
                    )

        # APEX003: Hardcoded Salesforce IDs (inspected strictly on real string literals)
        enabled, sev, is_blocker = _rule_enabled("APEX003", rules, Severity.WARNING, blocker_set)
        if enabled and not is_test:
            for lit in pre.strings:
                if _is_likely_salesforce_id(lit.value):
                    findings.append(
                        Finding(
                            rule_id="APEX003",
                            category=Category.APEX,
                            severity=sev,
                            message=f"Hardcoded Salesforce ID '{lit.value}' found in string literal.",
                            file_path=rel_path,
                            line=lit.line,
                            remediation="Replace hardcoded IDs with Custom Metadata Types, Custom Labels, or dynamic SOQL queries.",
                            blocker=is_blocker and sev == Severity.CRITICAL,
                        )
                    )

        # APEX004: Cyclomatic complexity
        enabled, sev, is_blocker = _rule_enabled("APEX004", rules, Severity.WARNING, blocker_set)
        methods = _compute_method_complexities(code)
        file_max_complexity = max((c for _, _, c in methods), default=1)
        if ftype == "trigger":
            trigger_complexity = 1 + len(DECISION_TOKEN_RE.findall(code))
            file_max_complexity = max(file_max_complexity, trigger_complexity)
            if not is_test:
                all_complexities.append(trigger_complexity)
            if enabled and trigger_complexity > max_complexity:
                findings.append(
                    Finding(
                        rule_id="APEX004",
                        category=Category.APEX,
                        severity=sev,
                        message=f"Trigger '{path.stem}' has cyclomatic complexity {trigger_complexity} (threshold: {max_complexity}).",
                        file_path=rel_path,
                        line=1,
                        remediation="Move logic out of the trigger into a well-factored handler class.",
                        blocker=is_blocker and sev == Severity.CRITICAL,
                    )
                )
        else:
            for method_name, line_no, complexity in methods:
                if not is_test:
                    all_complexities.append(complexity)
                if enabled and not is_test and complexity > max_complexity:
                    findings.append(
                        Finding(
                            rule_id="APEX004",
                            category=Category.APEX,
                            severity=sev,
                            message=f"Method '{method_name}' has cyclomatic complexity {complexity} (threshold: {max_complexity}).",
                            file_path=rel_path,
                            line=line_no,
                            remediation="Decompose this method into smaller, single-responsibility helper methods.",
                            blocker=is_blocker and sev == Severity.CRITICAL,
                        )
                    )

        # APEX005: Missing sharing declaration on non-test classes
        has_sharing: bool | None = None
        if ftype == "class" and not is_test:
            has_sharing = bool(SHARING_RE.search(code))
            enabled, sev, is_blocker = _rule_enabled("APEX005", rules, Severity.WARNING, blocker_set)
            if enabled and not has_sharing:
                class_match = CLASS_DECL_RE.search(code)
                line_no = _line_number_at(code, class_match.start()) if class_match else 1
                findings.append(
                    Finding(
                        rule_id="APEX005",
                        category=Category.APEX,
                        severity=sev,
                        message=f"Class '{path.stem}' is missing an explicit sharing declaration.",
                        file_path=rel_path,
                        line=line_no,
                        remediation="Add 'with sharing', 'without sharing', or 'inherited sharing' to the class declaration.",
                        blocker=is_blocker and sev == Severity.CRITICAL,
                    )
                )

        # APEX006: Missing matching @isTest class for production classes/triggers
        has_matching_test: bool | None = None
        if not is_test:
            base = path.stem.lower()
            candidates = {
                f"{base}test",
                f"{base}_test",
                f"test{base}",
                f"test_{base}",
                f"{base}triggertest",
            }
            has_matching_test = any(c in test_class_names for c in candidates)
            enabled, sev, is_blocker = _rule_enabled("APEX006", rules, Severity.WARNING, blocker_set)
            if enabled and not has_matching_test:
                findings.append(
                    Finding(
                        rule_id="APEX006",
                        category=Category.APEX,
                        severity=sev,
                        message=f"No matching @isTest class found for {ftype} '{path.stem}'.",
                        file_path=rel_path,
                        line=1,
                        remediation=f"Create '{path.stem}Test.cls' annotated with @isTest to cover this {ftype}.",
                        blocker=is_blocker and sev == Severity.CRITICAL,
                    )
                )

        # APEX007: Empty catch block
        enabled, sev, is_blocker = _rule_enabled("APEX007", rules, Severity.WARNING, blocker_set)
        if enabled and not is_test:
            for match in EMPTY_CATCH_RE.finditer(code):
                findings.append(
                    Finding(
                        rule_id="APEX007",
                        category=Category.APEX,
                        severity=sev,
                        message="Empty catch block silently swallows exceptions.",
                        file_path=rel_path,
                        line=_line_number_at(code, match.start()),
                        remediation="Log the exception, handle it explicitly, or rethrow it.",
                        blocker=is_blocker and sev == Severity.CRITICAL,
                    )
                )

        # APEX008: Business logic inside trigger
        enabled, sev, is_blocker = _rule_enabled("APEX008", rules, Severity.INFO, blocker_set)
        if enabled and ftype == "trigger":
            if SOQL_RE.search(code) or DML_RE.search(code) or spans:
                findings.append(
                    Finding(
                        rule_id="APEX008",
                        category=Category.APEX,
                        severity=sev,
                        message=f"Trigger '{path.stem}' contains SOQL, DML, or loops directly in the trigger body.",
                        file_path=rel_path,
                        line=1,
                        remediation="Delegate trigger execution to a dedicated Trigger Handler class.",
                        blocker=is_blocker and sev == Severity.CRITICAL,
                    )
                )

        file_metrics.append(
            FileMetric(
                file_path=rel_path,
                file_name=path.name,
                file_type=ftype,  # type: ignore[arg-type]
                is_test=is_test,
                lines_of_code=loc,
                method_count=len(methods),
                max_cyclomatic_complexity=file_max_complexity,
                has_sharing_declaration=has_sharing,
                has_matching_test=has_matching_test,
            )
        )

    avg_complexity = (
        round(sum(all_complexities) / len(all_complexities), 2)
        if all_complexities
        else 0.0
    )
    overall_max = max(all_complexities, default=0)

    return ApexSummary(
        classes_scanned=classes_scanned,
        test_classes_found=test_classes_found,
        triggers_scanned=triggers_scanned,
        total_lines_of_code=total_loc,
        max_cyclomatic_complexity=overall_max,
        average_cyclomatic_complexity=avg_complexity,
        file_metrics=file_metrics,
        findings=findings,
    )
