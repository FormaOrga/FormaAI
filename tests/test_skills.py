"""Agentic skill registry tests (offline, no model)."""

from __future__ import annotations

from app.orchestrator import run_skill_flow
from app.skills import SkillRequest, execute_skill


def test_placeholder_skills_return_explicit_status():
    for skill_name in ["training_plan_suggestion", "nutrition_guidance"]:
        result = execute_skill(
            SkillRequest(skill_name=skill_name, payload={"sample": True})
        )
        assert result.skill_name == skill_name
        assert result.status == "placeholder"
        assert result.data["wired"] is False
        # Placeholders say what they are waiting on.
        assert result.data["needs"]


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
