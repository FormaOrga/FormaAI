"""Optional coaching check-in tests (offline: mock provider, no backend).

Covers opt-in enforcement, evidence gating, cross-domain deterministic
facts, preview-data isolation (meal/water previews never auto-fill),
provenance/grounding of signals, safety escalation, and the HTTP contract.
"""

from __future__ import annotations

import asyncio
import json
from datetime import date, timedelta

from app import settings as settings_module
from app.coaching import build_coaching_facts
from app.evaluation.rubric import MISSING, get_path
from app.schemas import MealEntry, WaterEntry


def _day(days_ago: int) -> str:
    return (date.today() - timedelta(days=days_ago)).isoformat()


def _meals() -> list[dict]:
    return [
        {
            "id": "ck-meal-1",
            "logged_at": f"{_day(0)}T08:00",
            "type": "breakfast",
            "foods": [
                {
                    "name": "Rolled oats",
                    "quantity_grams": 100,
                    "calories_per_100g": 380,
                    "protein_per_100g": 13,
                    "carbs_per_100g": 60,
                    "fats_per_100g": 7,
                },
                {
                    "name": "Whey protein",
                    "quantity_grams": 50,
                    "calories_per_100g": 400,
                    "protein_per_100g": 80,
                    "carbs_per_100g": 10,
                    "fats_per_100g": 5,
                },
                {
                    "name": "Banana",
                    "quantity_grams": 100,
                    "calories_per_100g": 90,
                    "protein_per_100g": 1,
                    "carbs_per_100g": 23,
                    "fats_per_100g": 0.3,
                },
            ],
        }
    ]


def _water() -> list[dict]:
    return [
        {"id": "ck-water-1", "logged_at": f"{_day(0)}T09:00", "amount_ml": 250},
        {"id": "ck-water-2", "logged_at": f"{_day(0)}T13:00", "amount_ml": 600},
    ]


def _workouts() -> list[dict]:
    return [
        {
            "id": "ck-w1",
            "date": f"{_day(8)}T18:00:00",
            "duration_minutes": 50.0,
            "total_exercises": 2,
            "total_sets": 9,
            "exercises": [
                {
                    "exercise_id": "seed-barbell-bench-press",
                    "exercise_name": "Barbell Bench Press",
                    "order": 1,
                    "total_volume": 1000.0,
                    "best_set": 250.0,
                    "rpe_max": 8.0,
                },
                {
                    "exercise_id": "seed-dumbbell-bench-press",
                    "exercise_name": "Dumbbell Bench Press",
                    "order": 2,
                    "total_volume": 500.0,
                    "best_set": 150.0,
                    "rpe_max": 7.5,
                },
            ],
        },
        {
            "id": "ck-w2",
            "date": f"{_day(1)}T18:00:00",
            "duration_minutes": 55.0,
            "total_exercises": 2,
            "total_sets": 9,
            "exercises": [
                {
                    "exercise_id": "seed-barbell-bench-press",
                    "exercise_name": "Barbell Bench Press",
                    "order": 1,
                    "total_volume": 1100.0,
                    "best_set": 270.0,
                    "rpe_max": 8.5,
                },
                {
                    "exercise_id": "seed-dumbbell-bench-press",
                    "exercise_name": "Dumbbell Bench Press",
                    "order": 2,
                    "total_volume": 600.0,
                    "best_set": 180.0,
                    "rpe_max": 8.0,
                },
            ],
        },
    ]


def _progress() -> list[dict]:
    return [
        {"id": "ck-progress-1", "date": _day(14), "metric": "weight_kg", "value": 80.0},
        {"id": "ck-progress-2", "date": _day(0), "metric": "weight_kg", "value": 78.0},
    ]


def _full_body() -> dict:
    return {
        "days": 28,
        "opted_in": True,
        "context": {
            "id": "11111111-1111-1111-1111-111111111111",
            "goal": 3,
        },
        "workouts": _workouts(),
        "meals": _meals(),
        "hydration": _water(),
        "progress": _progress(),
        "protein_target_g": 120,
        "calories_target_kcal": 2000,
        "hydration_target_ml": 2000,
    }


# --------------------------------------------------------------------------
# Deterministic facts
# --------------------------------------------------------------------------


def test_build_coaching_facts_cross_domain_math_and_grounding():
    from app.context import load_offline_catalogue
    from app.schemas import ProgressEntry, WorkoutSummary

    volumes = {
        e.id.lower(): {
            i.muscle: i.percentage_contribution for i in e.muscle_involvements
        }
        for e in load_offline_catalogue()
    }
    facts = build_coaching_facts(
        days=28,
        workouts=[],
        exercise_muscle_volumes=volumes,
        meals=[],
        hydration=[],
        progress=[],
    )
    assert facts["data_coverage"] == []
    assert facts["missing_domains"] == ["workouts", "nutrition", "hydration", "progress"]
    assert facts["evidence_sufficient"] is False
    assert facts["usable_record_count"] == 0

    facts = build_coaching_facts(
        days=28,
        workouts=[WorkoutSummary.model_validate(w) for w in _workouts()],
        exercise_muscle_volumes=volumes,
        meals=[MealEntry.model_validate(m) for m in _meals()],
        hydration=[WaterEntry.model_validate(w) for w in _water()],
        progress=[ProgressEntry.model_validate(p) for p in _progress()],
        protein_target_g=120,
        calories_target_kcal=2000,
        hydration_target_ml=2000,
        goal=3,
    )
    assert facts["data_coverage"] == ["workouts", "nutrition", "hydration", "progress"]
    assert facts["missing_domains"] == []
    assert facts["evidence_sufficient"] is True
    assert facts["usable_record_count"] == 7
    assert facts["goal"] == "build muscle"
    assert facts["training"]["workout_count"] == 2
    assert facts["training"]["total_volume_kg"] == 3200.0
    assert facts["training"]["trend"]["volume_change_pct"] == 13.3
    assert facts["training"]["sessions_per_week"] == 1.8
    assert facts["training"]["top_muscle"] == "chest"
    assert facts["training"]["top_muscle_share_pct"] == 75.0
    assert facts["training"]["muscle_attribution_coverage"] == 1.0
    assert facts["nutrition"]["total_calories_kcal"] == 670.0
    assert facts["nutrition"]["protein_delta_g"] == -66.0
    assert facts["nutrition"]["calories_delta_kcal"] == -1330.0
    assert facts["hydration"]["total_ml"] == 850.0
    assert facts["hydration"]["delta_ml"] == -1150.0
    assert facts["progress"]["metrics"]["weight_kg"]["trend_per_week"] == -1.0
    assert facts["progress"]["metrics"]["weight_kg"]["recent_change_7d"] == -2.0

    areas = [s["area"] for s in facts["signals"]]
    assert "training_consistency" in areas
    assert "progression" in areas
    assert "muscle_balance" in areas
    assert "nutrition_protein_target" in areas
    assert "nutrition_energy_target" in areas
    assert "hydration_target" in areas
    assert "progress_trend" in areas
    # Every signal's provenance resolves to a computed fact path.
    for signal in facts["signals"]:
        assert signal["statement"]
        for key in signal["grounded_on"]:
            assert get_path(facts, key) is not MISSING, (signal["area"], key)
    # No preview domains unless explicitly requested.
    assert facts["preview_domains"] == []


def test_build_coaching_facts_insufficient_evidence_threshold():
    from app.schemas import WorkoutSummary

    one_workout = [WorkoutSummary.model_validate(_workouts()[0])]
    facts = build_coaching_facts(
        days=28,
        workouts=one_workout,
        meals=[],
        hydration=[],
        progress=[],
    )
    assert facts["data_coverage"] == ["workouts"]
    assert facts["usable_record_count"] == 1
    assert facts["evidence_sufficient"] is False
    assert any(s["area"] == "training_consistency" for s in facts["signals"])
    assert any("Only 1 workout" in s["statement"] for s in facts["signals"])

    two_sessions = [WorkoutSummary.model_validate(w) for w in _workouts()]
    facts = build_coaching_facts(
        days=28,
        workouts=two_sessions,
        meals=[],
        hydration=[],
        progress=[],
    )
    assert facts["evidence_sufficient"] is True


# --------------------------------------------------------------------------
# HTTP endpoint
# --------------------------------------------------------------------------


def test_coaching_checkin_disabled_by_default_and_ignores_data(client):
    body = _full_body()
    body["opted_in"] = False
    r = client.post("/api/ai/coaching/check-in", json=body)
    assert r.status_code == 200
    out = r.json()
    assert out["feature"] == "coaching_check_in"
    assert out["enabled"] is False
    assert out["facts"] == {"opted_in": False}
    assert out["source_record_ids"] == []
    assert out["diagnostics"] is None
    assert out["requires_professional_help"] is False
    assert any("opt-in" in n.lower() for n in out["limitations"])
    assert "disabled" in out["summary"].lower()
    assert not any("PREVIEW" in n.upper() for n in out["limitations"])


def test_coaching_checkin_cross_domain_client_data(client):
    r = client.post("/api/ai/coaching/check-in", json=_full_body())
    assert r.status_code == 200
    out = r.json()
    assert out["feature"] == "coaching_check_in"
    assert out["enabled"] is True
    assert out["requires_professional_help"] is False
    assert out["requires_user_confirmation"] is False
    assert out["diagnostics"]["provider"] == "mock"
    assert out["summary"]
    facts = out["facts"]
    assert facts["evidence_sufficient"] is True
    assert facts["domain_count"] == 4
    assert facts["missing_domains"] == []
    assert facts["goal"] == "build muscle"
    assert facts["training"]["workout_count"] == 2
    assert facts["nutrition"]["total_calories_kcal"] == 670.0
    assert facts["hydration"]["total_ml"] == 850.0
    assert facts["progress"]["metric_count"] == 1
    assert out["source_record_ids"] == [
        "ck-w1",
        "ck-w2",
        "ck-meal-1",
        "ck-water-1",
        "ck-water-2",
        "ck-progress-1",
        "ck-progress-2",
    ]
    joined = " ".join(out["limitations"]).lower()
    assert "not medical advice" in joined
    assert "preview" not in joined


def test_coaching_checkin_requires_opt_in_and_bounds(client):
    assert client.post("/api/ai/coaching/check-in", json={}).json()["enabled"] is False
    assert (
        client.post(
            "/api/ai/coaching/check-in", json={"days": 6, "opted_in": True}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/ai/coaching/check-in", json={"days": 29, "opted_in": True}
        ).status_code
        == 422
    )


def test_coaching_checkin_insufficient_evidence_makes_no_model_call(client):
    r = client.post(
        "/api/ai/coaching/check-in",
        json={
            "days": 28,
            "opted_in": True,
            "workouts": [],
            "meals": [],
            "hydration": [],
            "progress": [],
        },
    )
    assert r.status_code == 200
    out = r.json()
    assert out["enabled"] is True
    assert out["diagnostics"] is None
    assert out["source_record_ids"] == []
    facts = out["facts"]
    assert facts["evidence_sufficient"] is False
    assert facts["data_coverage"] == []
    assert facts["missing_domains"] == [
        "workouts",
        "nutrition",
        "hydration",
        "progress",
    ]
    assert out["summary"]
    joined = " ".join(out["limitations"]).lower()
    assert "no meal logs" in joined
    assert "no water intake" in joined
    assert "no workouts" in joined or "workout history" in joined
    assert not any("PREVIEW" in n.upper() for n in out["limitations"])


def test_coaching_checkin_filters_date_window(client):
    body = _full_body()
    # Only a progress reading 14 days ago + another 0 days ago fit days=7?
    # No: day 14 falls outside a 7-day window, leaving one reading (thin data).
    body["days"] = 7
    r = client.post("/api/ai/coaching/check-in", json=body)
    assert r.status_code == 200
    facts = r.json()["facts"]
    assert facts["progress"]["metrics"]["weight_kg"]["readings"] == 1
    assert "ck-progress-1" not in r.json()["source_record_ids"]
    # Workouts at day 8 also fall outside the 7-day window; day 1 remains.
    assert facts["training"]["workout_count"] == 1
    assert r.json()["source_record_ids"][0] == "ck-w2"


def test_coaching_checkin_preview_only_from_dev_flags_never_meals_water(
    client, monkeypatch
):
    monkeypatch.setenv("FORMA_DEV_SAMPLE_WORKOUTS", "true")
    monkeypatch.setenv("FORMA_DEV_SAMPLE_PROGRESS", "true")
    settings_module.get_forma_settings.cache_clear()
    r = client.post(
        "/api/ai/coaching/check-in",
        json={"days": 28, "opted_in": True},
    )
    assert r.status_code == 200
    out = r.json()
    facts = out["facts"]
    assert facts["preview_domains"] == ["workouts", "progress"]
    assert "workouts" in facts["data_coverage"]
    assert "progress" in facts["data_coverage"]
    # Meal/water preview samples are NOT auto-filled for check-ins.
    assert "nutrition" not in facts["data_coverage"]
    assert "hydration" not in facts["data_coverage"]
    assert "nutrition" in facts["missing_domains"]
    assert "hydration" in facts["missing_domains"]
    assert not any(
        sid.startswith("sample-meal") or sid.startswith("sample-h")
        for sid in out["source_record_ids"]
    )
    joined = " ".join(out["limitations"]).lower()
    assert "preview" in joined
    assert "no meal logs" in joined
    assert "no water intake" in joined


def test_coaching_checkin_symptom_question_escalates(client):
    body = {
        "days": 14,
        "opted_in": True,
        "question": "I had sharp chest pain after my workout; what should I change?",
        "meals": _meals(),
        "hydration": _water(),
    }
    r = client.post("/api/ai/coaching/check-in", json=body)
    assert r.status_code == 200
    out = r.json()
    assert out["requires_professional_help"] is True
    joined = " ".join(out["limitations"]).lower()
    assert "symptoms" in joined or "health concern" in joined


def test_coaching_checkin_postprocesses_model_output_and_prompt_boundaries():
    from app.orchestrator import Orchestrator
    from app.providers.base import BaseProvider, ProviderResponse

    class Stub(BaseProvider):
        name = "mock"

        def __init__(self, text: str):
            super().__init__(api_key=None)
            self.text = text
            self.requests = []

        async def complete(self, req, *, model, temperature):
            self.requests.append(req)
            return ProviderResponse(
                text=self.text, input_tokens=10, output_tokens=10, latency_ms=1
            )

    stub = Stub(
        json.dumps(
            {
                "summary": "You must take creatine after training.",
                "observations": ["This is guaranteed to work."],
                "recommendations": ["Keep logging your meals."],
            }
        )
    )
    orch = Orchestrator(provider=stub, model="stub")
    out = asyncio.run(
        orch.coaching_check_in(
            opted_in=True,
            days=14,
            workouts=[],
            exercises=[],
            meals=[MealEntry.model_validate(m) for m in _meals()],
            hydration=[WaterEntry.model_validate(w) for w in _water()],
            progress=[],
            question="How is my week looking?",
        )
    )
    assert "you must take" not in out.summary.lower()
    assert "guaranteed to" not in out.observations[0].lower()
    assert out.recommendations == ["Keep logging your meals."]
    assert out.enabled is True
    assert out.facts["evidence_sufficient"] is True
    prompt = stub.requests[0].messages[0]["content"]
    assert "PRE-COMPUTED COACHING CHECK-IN FACTS" in prompt
    assert "missing_domains" in prompt
    assert "do not diagnose" in prompt.lower()
    assert "body-weight targets" in prompt.lower()
    assert '"summary"' in prompt and '"observations"' in prompt
    # Missing workouts were disclosed in limitations rather than invented.
    assert any("workouts" in n.lower() for n in out.limitations)
