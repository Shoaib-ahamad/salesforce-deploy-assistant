"""Unit tests for the weighted readiness scoring engine and hard-blocker gates."""

from src.core.config import ScoringSettings
from src.core.models import (
    ApexSummary,
    Category,
    Finding,
    MetadataSummary,
    RunMode,
    Severity,
    TestRunSummary,
    Verdict,
)
from src.core.scoring import compute_readiness


def test_perfect_run_scores_100_ready() -> None:
    score, verdict, blockers, breakdown = compute_readiness(
        metadata=MetadataSummary(valid=True, xml_files_parsed=5),
        apex=ApexSummary(classes_scanned=2, triggers_scanned=1),
        tests=TestRunSummary(
            mode=RunMode.MOCK,
            skipped=False,
            total_tests=4,
            passed=4,
            failed=0,
            pass_rate_percent=100.0,
            overall_coverage_percent=92.0,
        ),
        api_errors=[],
        settings=ScoringSettings(),
    )
    assert score == 100.0
    assert verdict == Verdict.READY
    assert blockers == []
    assert len(breakdown) == 4


def test_hard_blocker_overrides_high_score() -> None:
    score, verdict, blockers, _ = compute_readiness(
        metadata=MetadataSummary(
            valid=False,
            findings=[
                Finding(
                    rule_id="META002",
                    category=Category.METADATA,
                    severity=Severity.CRITICAL,
                    message="Malformed XML",
                    file_path="bad.xml",
                    blocker=True,
                )
            ],
        ),
        apex=ApexSummary(),
        tests=TestRunSummary(
            mode=RunMode.MOCK,
            total_tests=4,
            passed=4,
            failed=0,
            pass_rate_percent=100.0,
            overall_coverage_percent=95.0,
        ),
        api_errors=[],
        settings=ScoringSettings(),
    )
    assert score >= 85.0
    assert verdict == Verdict.BLOCKED
    assert any("META002" in b for b in blockers)


def test_low_coverage_blocks_deployment() -> None:
    _, verdict, blockers, _ = compute_readiness(
        metadata=MetadataSummary(),
        apex=ApexSummary(),
        tests=TestRunSummary(
            mode=RunMode.LIVE,
            total_tests=2,
            passed=2,
            failed=0,
            pass_rate_percent=100.0,
            overall_coverage_percent=62.5,
        ),
        api_errors=[],
        settings=ScoringSettings(),
    )
    assert verdict == Verdict.BLOCKED
    assert any("TEST002" in b for b in blockers)


def test_offline_mode_normalizes_active_weights() -> None:
    score, verdict, blockers, breakdown = compute_readiness(
        metadata=MetadataSummary(valid=True),
        apex=ApexSummary(),
        tests=TestRunSummary(mode=RunMode.OFFLINE, skipped=True),
        api_errors=[],
        settings=ScoringSettings(),
    )
    assert score == 100.0
    assert verdict == Verdict.READY
    assert blockers == []
    active_weights = sum(cs.weight for cs in breakdown if not cs.skipped)
    assert active_weights == 100.0
