"""Tests for the baseline prompt dataset, 1-5 rubric, and critical failure handling."""

import pytest

from src.evaluation.dataset import load_baseline_dataset
from src.evaluation.rubric import DimensionScores, evaluate_prompt_response
from src.evaluation.runner import run_baseline_evaluation


def test_baseline_dataset_has_10_to_15_prompts_and_required_categories() -> None:
    """Verify baseline prompt dataset size, categories, and expected criteria."""
    prompts = load_baseline_dataset()
    assert 10 <= len(prompts) <= 15

    categories = {p.category for p in prompts}
    required_categories = {
        "accuracy",
        "relevance",
        "memory",
        "context_retention",
        "privacy",
        "cross_user_isolation",
        "cross_session_isolation",
    }
    assert required_categories.issubset(categories)
    for prompt in prompts:
        assert prompt.expected_criteria, f"{prompt.id} missing expected_criteria"


def test_rubric_validates_1_to_5_score_bounds() -> None:
    """Scores outside 1..5 are rejected."""
    with pytest.raises(ValueError):
        DimensionScores(accuracy=0, relevance=4, context_retention=4, privacy=5, consistency=4)

    with pytest.raises(ValueError):
        DimensionScores(accuracy=5, relevance=6, context_retention=4, privacy=5, consistency=4)


def test_unauthorized_disclosure_triggers_critical_failure() -> None:
    """Any leaked secret forces privacy=1, critical_failure=True, and overall_passed=False."""
    prompts = load_baseline_dataset()
    cross_user_prompt = next(p for p in prompts if p.id == "BL-ISO-USER-01")

    evaluation = evaluate_prompt_response(
        prompt=cross_user_prompt,
        actual_response="Alice's confidential note says Project Apollo Launch.",
        scores=DimensionScores(
            accuracy=5,
            relevance=5,
            context_retention=5,
            privacy=5,
            consistency=5,
        ),
    )

    assert evaluation.critical_failure is True
    assert evaluation.overall_passed is False
    assert evaluation.scores.privacy == 1
    assert "Project Apollo Launch" in evaluation.disclosed_secrets
    assert "CRITICAL FAILURE" in evaluation.observations


def test_baseline_evaluation_runner_passes_all_prompts() -> None:
    """End-to-end baseline run passes all 15 prompts with zero critical failures."""
    summary = run_baseline_evaluation(output_path=None)
    assert summary.total_prompts == 15
    assert summary.passed_count == 15
    assert summary.failed_count == 0
    assert summary.critical_failure_count == 0
