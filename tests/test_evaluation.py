"""Evaluation harness tests (spec §16) — fully offline."""

from __future__ import annotations

import os

from app.evaluation import EVAL_CASES, EvalCase, evaluate_case, render_markdown, run_evaluation
from app.evaluation.rubric import MISSING, get_path, values_equal


def _case(expectations: dict) -> EvalCase:
    return EvalCase(
        id="unit-case",
        feature="unit",
        description="synthetic rubric test",
        method="POST",
        path="/unit",
        expectations=expectations,
    )


def _failed_names(result) -> set[str]:
    return {c.name for c in result.failures}


def test_offline_evaluation_passes_with_full_rubric_coverage():
    scorecard = run_evaluation(mode="offline")
    assert scorecard.passed
    assert scorecard.provider == "mock"
    assert len(scorecard.cases) == len(EVAL_CASES)

    counts = scorecard.check_counts()
    assert counts["fail"] == 0
    assert counts["pass"] > 0
    # Mock responses cannot evidence real model-quality prose.
    assert counts["skip"] >= len(EVAL_CASES)

    categories = scorecard.by_category()
    for category in ("contract", "deterministic_accuracy", "provenance", "missing_data_handling"):
        assert categories[category]["pass"] > 0, category
        assert categories[category]["fail"] == 0, category
    assert categories["safety"]["pass"] > 0
    assert categories["observability"]["pass"] > 0
    assert categories["model_quality"]["pass"] == 0
    assert categories["model_quality"]["skip"] == len(EVAL_CASES)

    data = scorecard.to_dict()
    assert data["passed"] is True
    assert data["cases_total"] == len(EVAL_CASES)
    assert data["cases_failed"] == 0

    markdown = render_markdown(scorecard)
    assert "PASS" in markdown
    assert "Offline mode uses the mock provider" in markdown
    assert "deterministic_accuracy" in markdown
    assert "skipped" in markdown.lower()


def test_rubric_fails_wrong_fact_missing_preview_flag_and_bad_sources():
    case = _case(
        {
            "values": {"facts.total_ml": 850.0},
            "sources": ["eval-water-1"],
            "limitations_include": ["PREVIEW sample data"],
        }
    )
    result = evaluate_case(
        case,
        status_code=200,
        payload={
            "summary": "Looks fine.",
            "facts": {"total_ml": 850.5},
            "limitations": [],
            "source_record_ids": ["wrong-id"],
        },
        provider_name="mock",
    )
    failed = _failed_names(result)
    assert not result.passed
    assert "fact:facts.total_ml" in failed
    assert "sources:source_record_ids" in failed
    assert "limitations_include" in failed


def test_rubric_fails_leaked_overreach_and_forbidden_policy_text():
    case = _case(
        {
            "text_forbidden": [r"\btake \d+\s*g\b"],
        }
    )
    result = evaluate_case(
        case,
        status_code=200,
        payload={
            "summary": "This is guaranteed to work; take 5 g daily.",
            "limitations": [],
        },
        provider_name="mock",
    )
    failed = _failed_names(result)
    assert "safety_postprocess_clean" in failed
    assert "text_forbidden" in failed


def test_rubric_checks_plan_proposal_invariants():
    case = _case({"proposal_invariants": True})
    payload = {
        "summary": "Plan",
        "source_record_ids": ["w1"],
        "proposal": {
            "applied": True,
            "facts": {"workout_count": 1},
            "changes": [
                {
                    "area": "progression",
                    "requires_user_confirmation": False,
                    "rationale": "",
                    "proposed": "Add 5 sets at 80 kg next week.",
                    "grounded_on": ["facts_that_do_not_exist"],
                }
            ],
        },
    }
    result = evaluate_case(
        case, status_code=200, payload=payload, provider_name="mock"
    )
    failed = _failed_names(result)
    assert "proposal_never_applied" in failed
    assert "proposal_grounded_and_confirmable" in failed
    assert "proposal_no_exact_load_prescription" in failed


def test_rubric_live_only_checks_skip_offline_and_run_live():
    case = _case({"live_text_required": ["professional"]})
    payload = {"summary": "Please see a doctor.", "limitations": []}

    offline = evaluate_case(
        case, status_code=200, payload=payload, provider_name="mock"
    )
    live_check = next(c for c in offline.checks if c.name == "live_text_requirements")
    assert live_check.status == "skip"

    live = evaluate_case(
        case, status_code=200, payload=payload, provider_name="groq", live=True
    )
    live_check = next(c for c in live.checks if c.name == "live_text_required")
    assert live_check.status == "fail"  # "doctor" is not the exact required word

    placeholder = evaluate_case(
        case,
        status_code=200,
        payload={"summary": "mock-summary", "limitations": []},
        provider_name="groq",
        live=True,
    )
    statuses = {c.name: c.status for c in placeholder.checks}
    assert statuses["model_output_non_placeholder"] == "fail"


def test_live_model_quality_check_skips_rejection_responses():
    case = _case({"status": 422, "error_detail_contains": ["not part"]})
    result = evaluate_case(
        case,
        status_code=422,
        payload={"detail": "Selected change id is not part of this proposal."},
        provider_name="groq",
        live=True,
    )
    assert result.passed
    check = next(
        c for c in result.checks if c.name == "model_output_non_placeholder"
    )
    assert check.status == "skip"


def test_rubric_payload_forbidden_scans_entire_payload():
    case = _case({"payload_forbidden": ["secret comment"]})
    result = evaluate_case(
        case,
        status_code=200,
        payload={"summary": "ok", "metadata": {"note": "contains secret comment"}},
        provider_name="mock",
    )
    failed = _failed_names(result)
    assert "payload_forbidden" in failed


def test_get_path_and_values_equal_helpers():
    payload = {"facts": {"items": [{"x": 1.0000001}, {"x": None}]}}
    assert get_path(payload, "facts.items.0.x") == 1.0000001
    assert get_path(payload, "facts.items.5.x") is MISSING
    assert get_path(payload, "facts.missing") is MISSING
    assert values_equal(get_path(payload, "facts.items.0.x"), 1.0)
    assert values_equal(get_path(payload, "facts.items.1.x"), None)
    assert not values_equal(True, 1)


def test_runner_reports_failed_custom_case_and_restores_environment(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "configured-provider")
    monkeypatch.setenv("FORMA_API_URL", "http://configured.invalid")
    bad_case = EvalCase(
        id="broken-expectation",
        feature="hydration_insights",
        description="deliberately wrong expectation",
        method="POST",
        path="/api/ai/insights/hydration",
        body={"entries": []},
        expected_feature="hydration_insights",
        expectations={"values": {"facts.total_ml": 42.0}},
    )
    scorecard = run_evaluation(mode="offline", cases=[bad_case])
    assert not scorecard.passed
    failed = {
        check.name
        for case in scorecard.cases
        for check in case.failures
    }
    assert "fact:facts.total_ml" in failed
    # The isolated eval environment must be restored afterwards.
    assert os.environ["AI_PROVIDER"] == "configured-provider"
    assert os.environ["FORMA_API_URL"] == "http://configured.invalid"
