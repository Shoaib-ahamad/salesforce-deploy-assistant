"""Weighted deployment readiness scoring engine with hard-blocker gates."""

from __future__ import annotations

from src.core.config import ScoringSettings
from src.core.models import (
    ApexSummary,
    Category,
    CategoryScore,
    Finding,
    MetadataSummary,
    Severity,
    TestRunSummary,
    Verdict,
)


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, round(value, 2)))


def _count_severities(findings: list[Finding]) -> dict[str, int]:
    counts = {"CRITICAL": 0, "WARNING": 0, "INFO": 0}
    for f in findings:
        counts[f.severity.value] = counts.get(f.severity.value, 0) + 1
    return counts


def _penalty_score(findings: list[Finding], settings: ScoringSettings) -> float:
    penalty = 0.0
    for f in findings:
        if f.severity == Severity.CRITICAL:
            penalty += settings.penalties.critical
        elif f.severity == Severity.WARNING:
            penalty += settings.penalties.warning
        else:
            penalty += settings.penalties.info
    return _clamp(100.0 - penalty)


def compute_readiness(
    metadata: MetadataSummary,
    apex: ApexSummary,
    tests: TestRunSummary,
    api_errors: list[Finding],
    settings: ScoringSettings,
) -> tuple[float, Verdict, list[str], list[CategoryScore]]:
    """Calculate the overall Deployment Readiness Score, verdict, blockers, and breakdown."""
    blockers: list[str] = []
    weights = settings.weights
    thresholds = settings.thresholds
    hb = settings.hard_blockers

    # 1. Metadata score
    meta_score = _penalty_score(metadata.findings, settings)
    meta_counts = _count_severities(metadata.findings)
    meta_details = (
        f"{metadata.xml_files_parsed} XML parsed, "
        f"{meta_counts['CRITICAL']} critical, {meta_counts['WARNING']} warning"
    )
    if hb.block_on_malformed_xml:
        for f in metadata.findings:
            if f.rule_id in ("META000", "META001", "META002", "META005", "META008"):
                blockers.append(f"{f.rule_id}: {f.message} ({f.file_path or 'metadata'})")
    if hb.block_on_missing_dependency:
        for f in metadata.findings:
            if f.rule_id == "META009":
                blockers.append(f"{f.rule_id}: {f.message}")

    # 2. Apex score
    apex_score = _penalty_score(apex.findings, settings)
    apex_counts = _count_severities(apex.findings)
    apex_details = (
        f"{apex.classes_scanned} classes, {apex.triggers_scanned} triggers, "
        f"max complexity {apex.max_cyclomatic_complexity}"
    )
    blocked_apex_rules = set(hb.block_on_critical_apex_rules)
    for f in apex.findings:
        if f.rule_id in blocked_apex_rules and f.severity == Severity.CRITICAL:
            loc = f"{f.file_path}:{f.line}" if f.file_path and f.line else (f.file_path or "apex")
            blockers.append(f"{f.rule_id}: {f.message} ({loc})")

    # 3. Tests & Coverage score (60% pass rate + 40% coverage)
    if tests.skipped:
        test_score = 100.0
        test_details = "Skipped (offline mode)"
    else:
        coverage_component = min(tests.overall_coverage_percent / max(thresholds.min_code_coverage, 1.0), 1.0) * 100.0
        if tests.total_tests == 0:
            test_score = 0.0
            test_details = "No Apex tests executed"
        else:
            test_score = _clamp(0.6 * tests.pass_rate_percent + 0.4 * coverage_component)
            test_details = (
                f"{tests.passed}/{tests.total_tests} passed "
                f"({tests.pass_rate_percent:.1f}%), "
                f"coverage {tests.overall_coverage_percent:.1f}%"
            )
        if hb.block_on_test_failure and tests.failed > 0:
            blockers.append(f"TEST001: {tests.failed} Apex test(s) failed.")
        if (
            hb.block_on_low_coverage
            and tests.total_tests > 0
            and tests.overall_coverage_percent < thresholds.min_code_coverage
        ):
            blockers.append(
                f"TEST002: Code coverage {tests.overall_coverage_percent:.1f}% is below "
                f"the required {thresholds.min_code_coverage:.0f}%."
            )

    # 4. API health score
    api_skipped = tests.skipped and not api_errors
    if api_skipped:
        api_score = 100.0
        api_details = "Skipped (offline mode)"
    elif api_errors:
        api_score = 0.0
        api_details = f"{len(api_errors)} API/auth error(s)"
        if hb.block_on_api_failure:
            for err in api_errors:
                blockers.append(f"{err.rule_id}: {err.message}")
    else:
        api_score = 100.0
        api_details = "Healthy (no API/auth errors)"

    raw_categories: list[tuple[Category, float, float, bool, str, dict[str, int]]] = [
        (Category.METADATA, meta_score, weights.metadata, False, meta_details, meta_counts),
        (Category.APEX, apex_score, weights.apex, False, apex_details, apex_counts),
        (
            Category.TESTS,
            test_score,
            weights.tests,
            tests.skipped,
            test_details,
            _count_severities(tests.findings),
        ),
        (
            Category.API,
            api_score,
            weights.api_health,
            api_skipped,
            api_details,
            _count_severities(api_errors),
        ),
    ]

    # Normalize weights across non-skipped categories so offline runs remain fair (0-100)
    active_weight_sum = sum(w for _, _, w, skipped, _, _ in raw_categories if not skipped)
    category_scores: list[CategoryScore] = []
    total_score = 0.0

    for cat, score, weight, skipped, details, counts in raw_categories:
        if skipped or active_weight_sum <= 0:
            contribution = 0.0
            eff_weight = 0.0 if skipped else weight
        else:
            eff_weight = round((weight / active_weight_sum) * 100.0, 2)
            contribution = round(score * (weight / active_weight_sum), 2)
            total_score += score * (weight / active_weight_sum)
        category_scores.append(
            CategoryScore(
                category=cat,
                score=score,
                weight=eff_weight,
                weighted_contribution=contribution,
                skipped=skipped,
                details=details,
                finding_counts=counts,
            )
        )

    final_score = _clamp(total_score)

    # Deduplicate blockers while preserving order
    unique_blockers = list(dict.fromkeys(blockers))

    if unique_blockers or final_score < thresholds.warning_min:
        verdict = Verdict.BLOCKED
    elif final_score >= thresholds.ready_min:
        verdict = Verdict.READY
    else:
        verdict = Verdict.WARNING

    return final_score, verdict, unique_blockers, category_scores
