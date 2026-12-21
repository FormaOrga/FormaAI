"""Offline-first evaluation harness for the Forma AI service (spec §16).

Run from the repository root::

    python -m app.evaluation --mode offline
    python -m app.evaluation --mode live --json scorecard.json \\
        --markdown scorecard.md

See ``docs/evaluation.md`` for the rubric, golden cases and release-gate
guidance.
"""

from app.evaluation.cases import EVAL_CASES, EvalCase
from app.evaluation.rubric import (
    CATEGORIES,
    CaseResult,
    CheckResult,
    evaluate_case,
)
from app.evaluation.runner import (
    Scorecard,
    render_markdown,
    run_evaluation,
    write_json,
)

__all__ = [
    "CATEGORIES",
    "EVAL_CASES",
    "CaseResult",
    "CheckResult",
    "EvalCase",
    "Scorecard",
    "evaluate_case",
    "render_markdown",
    "run_evaluation",
    "write_json",
]
