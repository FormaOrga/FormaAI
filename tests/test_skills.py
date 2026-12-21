"""Agentic skill registry tests (offline, no model)."""

from __future__ import annotations

from app.orchestrator import run_skill_flow
from app.skills import SkillRequest, execute_skill


def test_placeholder_skills_return_explicit_status():
    # training_plan_suggestion is still placeholder (needs GET /workouts);
    # nutrition_guidance was wired in Phase 1 to the deterministic math.
    for skill_name in ["training_plan_suggestion"]:
        result = execute_skill(
            SkillRequest(skill_name=skill_name, payload={"sample": True})
        )
        assert result.skill_name == skill_name
        assert result.status == "placeholder"
        assert result.data["wired"] is False
        # Placeholders say what they are waiting on.
        assert result.data["needs"]


def test_nutrition_skill_computes_deterministic_facts():
    result = execute_skill(
        SkillRequest(
            skill_name="nutrition_guidance",
            payload={
                "meals": [
                    {
                        "id": "m1",
                        "logged_at": "2026-12-21T08:00",
                        "type": "breakfast",
                        "foods": [
                            {
                                "name": "Oats",
                                "quantity_grams": 60,
                                "calories_per_100g": 366,
                                "protein_per_100g": 13,
                                "carbs_per_100g": 59,
                                "fats_per_100g": 6.5,
                            }
                        ],
                    }
                ],
                "water": [
                    {"id": "w1", "logged_at": "2026-12-21T08:00", "amount_ml": 250},
                    {"id": "w2", "logged_at": "2026-12-21T12:00", "amount_ml": 500},
                ],
                "protein_target_g": 20,
            },
        )
    )
    assert result.status == "ok"
    assert result.data["wired"] is True
    n = result.data["nutrition"]
    # 60 g of 366 kcal/100g -> 219.6 kcal; protein 60/100*13 = 7.8 g,
    # delta vs 20 g target = -12.2.
    assert n["total_calories_kcal"] == 219.6
    assert n["protein_g"] == 7.8
    assert n["protein_delta_g"] == -12.2
    h = result.data["hydration"]
    assert h["total_ml"] == 750
    assert h["average_ml"] == 375.0


def test_nutrition_skill_requires_logs():
    result = execute_skill(
        SkillRequest(skill_name="nutrition_guidance", payload={})
    )
    assert result.status == "invalid_request"


def test_exercise_comparison_skill_is_wired_deterministically():
    result = execute_skill(
        SkillRequest(
            skill_name="exercise_comparison",
            payload={
                "exercises": [
                    {
                        "id": "seed-barbell-bench-press",
                        "name": "Barbell Bench Press",
                        "equipment": "Barbell",
                        "muscle_involvements": [
                            {"muscle": 1, "percentage_contribution": 60},
                            {"muscle": 0, "percentage_contribution": 15},
                            {"muscle": 2, "percentage_contribution": 15},
                            {"muscle": 9, "percentage_contribution": 10},
                        ],
                    },
                    {
                        "id": "seed-incline-dumbbell-press",
                        "name": "Incline Dumbbell Press",
                        "equipment": "Dumbbell",
                        "muscle_involvements": [
                            {"muscle": 0, "percentage_contribution": 45},
                            {"muscle": 1, "percentage_contribution": 30},
                            {"muscle": 2, "percentage_contribution": 15},
                            {"muscle": 9, "percentage_contribution": 10},
                        ],
                    },
                ]
            },
        )
    )
    assert result.status == "ok"
    assert result.data["wired"] is True
    bench, incline = result.data["comparison"]
    # Enum heads merge by display name before ranking (chest 60+15 = 75).
    assert bench["primary_muscles"] == ["chest"]
    assert bench["secondary_muscles"] == ["shoulders", "triceps"]
    assert incline["primary_muscles"] == ["chest"]
    assert incline["equipment"] == "Dumbbell"


def test_exercise_comparison_skill_requires_two_exercises():
    result = execute_skill(
        SkillRequest(skill_name="exercise_comparison", payload={"exercises": []})
    )
    assert result.status == "invalid_request"


def test_unknown_skill_is_handled_cleanly():
    result = execute_skill(SkillRequest(skill_name="non_existent_skill"))
    assert result.status == "unknown_skill"
    assert "exercise_comparison" in result.data["available_skills"]


def test_run_skill_flow_matches_registry():
    result = run_skill_flow("training_plan_suggestion", payload={"goal": 3})
    assert result.skill_name == "training_plan_suggestion"
    assert result.status == "placeholder"


def test_skills_endpoint_invokes_registry(client):
    r = client.post(
        "/api/ai/skills/run",
        json={"skill_name": "training_plan_suggestion", "payload": {"goal": 3}},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["skill_name"] == "training_plan_suggestion"
    assert body["status"] == "placeholder"
    assert body["data"]["wired"] is False
