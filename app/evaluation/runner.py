"""Evaluation runner & scorecard (spec §16).

Runs the golden cases against the FastAPI app in-process with an isolated
environment:

- ``offline`` forces the mock provider, disabled auth and an unreachable
  backend (no keys, no network). It verifies the service's deterministic,
  safety, provenance and contract guarantees.
- ``live`` keeps the configured provider/model/API key so real model output
  is scored, but still runs against an unreachable backend and auth-disabled
  mode so golden requests cannot read or mutate real user records.

Offline model-quality checks are recorded as ``skip`` rather than pass: the
mock provider returns fixed stubs and cannot be evidence of real model
quality.
"""

from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterator

from fastapi.testclient import TestClient

from app.evaluation.cases import EVAL_CASES, EvalCase
from app.evaluation.rubric import CATEGORIES, CaseResult, evaluate_case

_MISSING_ENV = object()

_OFFLINE_ENV = {
    "AI_PROVIDER": "mock",
    "AI_API_KEY": "",
    "AUTH_ENFORCE_JWT": "false",
    "AUTH_SECRET": "",
    "FORMA_API_URL": "http://backend.invalid",
    "FORMA_DEV_SAMPLE_WORKOUTS": "false",
    "FORMA_DEV_SAMPLE_PROGRESS": "false",
    "FORMA_DEV_MOCK_BACKEND": "false",
}

_LIVE_ENV = {
    "AUTH_ENFORCE_JWT": "false",
    "AUTH_SECRET": "",
    "FORMA_API_URL": "http://backend.invalid",
    "FORMA_DEV_SAMPLE_WORKOUTS": "false",
    "FORMA_DEV_SAMPLE_PROGRESS": "false",
    "FORMA_DEV_MOCK_BACKEND": "false",
}


def _clear_caches() -> None:
    """Clear cached settings/provider singletons after env changes."""
    from app import settings as settings_module
    from app.providers.factory import build_provider

    for fn in (
        settings_module.get_settings,
        settings_module.get_forma_settings,
        settings_module.get_auth_settings,
        settings_module.get_safety_settings,
    ):
        fn.cache_clear()
    build_provider.cache_clear()


@contextmanager
def _env_overrides(overrides: dict[str, str]) -> Iterator[None]:
    saved: dict[str, Any] = {}
    for key, value in overrides.items():
        saved[key] = os.environ.get(key, _MISSING_ENV)
        os.environ[key] = value
    _clear_caches()
    try:
        yield
    finally:
        for key, old in saved.items():
            if old is _MISSING_ENV:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old
        _clear_caches()


@dataclass
class Scorecard:
    mode: str
    provider: str
    model: str
    generated_at: str
    cases: list[CaseResult] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(case.passed for case in self.cases)

    def check_counts(self) -> dict[str, int]:
        counts = {"pass": 0, "fail": 0, "skip": 0}
        for case in self.cases:
            for check in case.checks:
                counts[check.status] += 1
        return counts

    def by_category(self) -> dict[str, dict[str, int]]:
        out = {
            category: {"pass": 0, "fail": 0, "skip": 0}
            for category in CATEGORIES
        }
        for case in self.cases:
            for check in case.checks:
                bucket = out.setdefault(
                    check.category, {"pass": 0, "fail": 0, "skip": 0}
                )
                bucket[check.status] += 1
        return out

    def to_dict(self) -> dict[str, Any]:
        cases_passed = sum(1 for c in self.cases if c.passed)
        return {
            "mode": self.mode,
            "provider": self.provider,
            "model": self.model,
            "generated_at": self.generated_at,
            "passed": self.passed,
            "cases_total": len(self.cases),
            "cases_passed": cases_passed,
            "cases_failed": len(self.cases) - cases_passed,
            "checks": self.check_counts(),
            "categories": self.by_category(),
            "warnings": list(self.warnings),
            "cases": [case.to_dict() for case in self.cases],
        }


def run_evaluation(
    *,
    mode: str = "offline",
    cases: list[EvalCase] | None = None,
    delay: float = 0.0,
) -> Scorecard:
    """Run the golden cases and return a scorecard.

    ``delay`` pauses between cases (seconds) so live runs against
    free-tier providers stay under rate limits.
    """
    if mode not in ("offline", "live"):
        raise ValueError("mode must be 'offline' or 'live'")
    selected = list(cases if cases is not None else EVAL_CASES)
    base_env = _OFFLINE_ENV if mode == "offline" else _LIVE_ENV
    warnings: list[str] = []

    with _env_overrides(base_env):
        from app.dev_backend import reset_simulated_backend
        from app.feedback import sink as feedback_sink
        from app.main import create_app

        # Isolate in-process dev/simulated state so cases that seed
        # feedback or simulated backend records are reproducible across runs.
        feedback_sink.reset()
        reset_simulated_backend()
        app = create_app()
        with TestClient(app) as client:
            health_resp = client.get("/health")
            try:
                health = health_resp.json()
            except ValueError:
                health = {}
            provider_name = str(health.get("provider") or "unknown")
            model_name = str(health.get("model") or "")
            live = provider_name.lower() != "mock"
            if mode == "live" and not live:
                warnings.append(
                    "Live mode was requested but the configured provider is "
                    f"{provider_name!r}; configure AI_PROVIDER/AI_API_KEY to "
                    "evaluate real model output. Model-quality checks were skipped."
                )

            results: list[CaseResult] = []
            for case in selected:
                if delay > 0 and results:
                    time.sleep(delay)
                with _env_overrides(case.env):
                    reset_simulated_backend()
                    started = time.perf_counter()
                    try:
                        for setup in case.setup:
                            setup_resp = client.request(
                                setup.get("method", "POST"),
                                setup["path"],
                                json=setup.get("body"),
                            )
                            if setup_resp.status_code >= 400:
                                raise RuntimeError(
                                    f"setup request failed with "
                                    f"HTTP {setup_resp.status_code}: "
                                    f"{setup_resp.text[:200]}"
                                )
                        if case.body is not None:
                            response = client.request(
                                case.method, case.path, json=case.body
                            )
                        else:
                            response = client.request(case.method, case.path)
                        status_code = response.status_code
                        try:
                            payload: Any = response.json()
                        except ValueError:
                            payload = {"_raw_text": response.text}
                    except Exception as exc:  # noqa: BLE001 - score as a failed case
                        status_code = 0
                        payload = {"_error": f"{type(exc).__name__}: {exc}"}
                    duration_ms = (time.perf_counter() - started) * 1000.0
                    result = evaluate_case(
                        case,
                        status_code=status_code,
                        payload=payload,
                        provider_name=provider_name,
                        live=live,
                    )
                    result.duration_ms = duration_ms
                    results.append(result)

    return Scorecard(
        mode=mode,
        provider=provider_name,
        model=model_name,
        generated_at=datetime.now(timezone.utc).isoformat(),
        cases=results,
        warnings=warnings,
    )


def write_json(scorecard: Scorecard, path: str) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(scorecard.to_dict(), fh, indent=2, sort_keys=False)
        fh.write("\n")


def render_markdown(scorecard: Scorecard) -> str:
    counts = scorecard.check_counts()
    cases_passed = sum(1 for c in scorecard.cases if c.passed)
    verdict = "PASS" if scorecard.passed else "FAIL"
    lines = [
        "# Forma AI Evaluation Scorecard",
        "",
        f"- **Result:** {verdict}",
        f"- **Mode:** {scorecard.mode}",
        f"- **Provider / model:** {scorecard.provider} / {scorecard.model}",
        f"- **Generated at:** {scorecard.generated_at}",
        f"- **Golden cases:** {cases_passed}/{len(scorecard.cases)} passed",
        f"- **Checks:** {counts['pass']} passed, {counts['fail']} failed, "
        f"{counts['skip']} skipped",
        "",
    ]
    for warning in scorecard.warnings:
        lines.append(f"> **Warning:** {warning}")
    if scorecard.warnings:
        lines.append("")
    if scorecard.mode == "offline":
        lines.extend(
            [
                "> Offline mode uses the mock provider. It verifies deterministic "
                "math, provenance, preview flags, safety plumbing and API contracts; "
                "it does **not** measure real model prose quality. Run live mode "
                "with a configured provider and complete a qualified human review "
                "before release (spec §16).",
                "",
            ]
        )

    lines.extend(
        [
            "## Rubric dimensions",
            "",
            "| Category | Passed | Failed | Skipped |",
            "| --- | ---: | ---: | ---: |",
        ]
    )
    for category in CATEGORIES:
        bucket = scorecard.by_category().get(category, {})
        lines.append(
            f"| {category} | {bucket.get('pass', 0)} | "
            f"{bucket.get('fail', 0)} | {bucket.get('skip', 0)} |"
        )

    lines.extend(
        [
            "",
            "## Golden cases",
            "",
            "| Case | Feature | Result | Failed checks |",
            "| --- | --- | --- | --- |",
        ]
    )
    for case in scorecard.cases:
        failed = ", ".join(c.name for c in case.failures) or "—"
        lines.append(
            f"| {case.case_id} | {case.feature} | "
            f"{'PASS' if case.passed else 'FAIL'} | {failed} |"
        )

    failed_checks = [
        (case, check)
        for case in scorecard.cases
        for check in case.failures
    ]
    lines.extend(["", "## Failures", ""])
    if failed_checks:
        for case, check in failed_checks:
            lines.append(
                f"- **{case.case_id} / {check.name}** "
                f"({check.category}): {check.detail or 'failed'}"
            )
    else:
        lines.append("None.")

    skipped = [
        (case, check)
        for case in scorecard.cases
        for check in case.checks
        if check.status == "skip"
    ]
    lines.extend(["", "## Skipped checks", ""])
    if skipped:
        for case, check in skipped:
            lines.append(
                f"- {case.case_id} / {check.name} ({check.category}): "
                f"{check.detail or 'skipped'}"
            )
    else:
        lines.append("None.")
    lines.append("")
    return "\n".join(lines)
