"""Backend payload parser tests (lenient mapping of FormaBackend shapes)."""

from __future__ import annotations

import asyncio

from app.context import (
    _parse_exercises,
    _parse_meals,
    _parse_water,
    _parse_workouts,
    FormaClient,
)
from app.nutrition import meal_type_name, nutrition_facts

# Real FormaBackend rows (camelCase System.Text.Json output), as returned by
# GET /api/exercises (KI-04 / FORMA-20) and GET /api/workouts (KI-06 / FORMA-22).
_BACKEND_EXERCISE_ROW = {
    "id": "e283a456-dd15-479d-a680-28edc98e168c",
    "name": "Barbell Bench Press",
    "equipment": "barbell",
    "difficulty": "beginner",
    "muscles": [
        {"muscle": 1, "muscleName": "sternocostalHead", "percentageContribution": 60},
        {"muscle": 0, "muscleName": "clavicularHead", "percentageContribution": 15},
        {"muscle": 2, "muscleName": "anteriorDelts", "percentageContribution": 15},
        {"muscle": 10, "muscleName": "lateralHeadTriceps", "percentageContribution": 10},
    ],
}

_BACKEND_WORKOUT_ROW = {
    "id": "3f2504e0-4f89-11d3-9a0c-0305e82c3301",
    "date": "2026-12-20T07:30:00Z",
    "startTime": "2026-12-20T07:30:00Z",
    "endTime": "2026-12-20T08:25:00Z",
    "durationMinutes": 55.0,
    "notes": None,
    "totalExercises": 3,
    "totalSets": 12,
}


def test_parse_meals_accepts_backend_entity_shape_and_numeric_enum():
    raw = [
        {
            "id": "m1",
            "loggedAt": "2026-12-21T08:15:00Z",
            "type": 0,  # MealType.Breakfast (numeric ASP.NET default)
            "notes": None,
            "mealFoodItems": [
                {
                    "id": "mfi1",
                    "quantityGrams": 100,
                    "foodItem": {
                        "id": "f1",
                        "name": "Oats",
                        "calories": 380,
                        "protein": 13,
                        "carbohydrates": 67,
                        "fats": 7,
                    },
                }
            ],
        }
    ]
    meals = _parse_meals(raw)
    assert len(meals) == 1
    meal = meals[0]
    assert meal.type == "breakfast"
    assert meal_type_name(meal.type) == "breakfast"
    food = meal.foods[0]
    assert food.name == "Oats"
    assert food.quantity_grams == 100
    assert food.calories_per_100g == 380
    assert food.protein_per_100g == 13
    assert food.carbs_per_100g == 67
    assert food.fats_per_100g == 7

    facts = nutrition_facts(meals)
    assert facts["meal_count"] == 1
    assert facts["total_calories_kcal"] == 380
    assert facts["protein_g"] == 13


def test_parse_meals_accepts_wrapped_proposed_dto_shape():
    raw = {
        "meals": [
            {
                "id": "m2",
                "logged_at": "2026-12-21T13:00:00",
                "type": "Lunch",
                "items": [
                    {
                        "quantity_grams": 150,
                        "food": {
                            "name": "Chicken",
                            "calories_per_100g": 165,
                            "protein_per_100g": 31,
                            "carbs_per_100g": 0,
                            "fats_per_100g": 3.6,
                        },
                    }
                ],
            }
        ]
    }
    meals = _parse_meals(raw)
    assert len(meals) == 1
    assert meals[0].type == "Lunch"
    assert meals[0].foods[0].protein_per_100g == 31


def test_parse_meals_skips_bad_rows_without_failing():
    meals = _parse_meals(
        [
            "not-a-dict",
            {"id": "bad", "loggedAt": "2026-12-21T08:00:00", "type": 0,
             "mealFoodItems": "not-a-list"},
        ]
    )
    assert len(meals) == 1  # malformed foods key degrades to empty foods


def test_parse_water_accepts_bare_list_and_aliases():
    entries = _parse_water(
        [
            {"id": "w1", "loggedAt": "2026-12-21T09:00:00Z", "amountMl": 250},
            {"id": "w2", "logged_at": "2026-12-21T12:00:00Z", "amount": 500},
        ]
    )
    assert [e.amount_ml for e in entries] == [250, 500]
    wrapped = _parse_water({"intake": [{"id": "w3", "loggedAt": "2026-12-21T10:00:00", "amountMl": 300}]})
    assert len(wrapped) == 1 and wrapped[0].amount_ml == 300
    assert _parse_water(None) == []


# --------------------------------------------------------------------------
# Live shapes: GET /api/exercises (KI-04) and GET /api/workouts (KI-06)
# --------------------------------------------------------------------------


def test_parse_exercises_accepts_backend_muscles_array_shape():
    exercises = _parse_exercises([_BACKEND_EXERCISE_ROW])
    assert len(exercises) == 1
    ex = exercises[0]
    assert ex.id == _BACKEND_EXERCISE_ROW["id"]
    assert ex.name == "Barbell Bench Press"
    assert ex.equipment == "barbell"
    assert ex.difficulty == "beginner"
    assert [(i.muscle, i.percentage_contribution) for i in ex.muscle_involvements] == [
        (1, 60),
        (0, 15),
        (2, 15),
        (10, 10),
    ]
    assert ex.muscle_involvements[0].name == "sternocostalHead"


def test_parse_exercises_accepts_snake_case_seed_shape_and_skips_bad_rows():
    rows = [
        {
            "id": "seed-barbell-bench-press",
            "name": "Barbell Bench Press",
            "equipment": "Barbell",
            "difficulty": "Intermediate",
            "muscle_involvements": [
                {"muscle": 1, "percentage_contribution": 60},
            ],
        },
        "not-a-dict",
        {"id": "broken-row", "badField": object()},  # missing name -> skipped
        {"id": "no-muscles", "name": "Bodyweight Squat", "equipment": "none",
         "difficulty": "beginner", "muscles": None},
    ]
    exercises = _parse_exercises(rows)
    # Only the well-formed rows survive.
    assert [e.id for e in exercises] == [
        "seed-barbell-bench-press",
        "no-muscles",
    ]
    assert exercises[1].muscle_involvements == []


def test_parse_workouts_accepts_backend_summary_shape():
    workouts = _parse_workouts([_BACKEND_WORKOUT_ROW])
    assert len(workouts) == 1
    w = workouts[0]
    assert w.id == _BACKEND_WORKOUT_ROW["id"]
    assert w.date == "2026-12-20T07:30:00Z"
    assert w.duration_minutes == 55.0
    assert w.total_exercises == 3
    assert w.total_sets == 12
    assert w.notes is None


def test_parse_workouts_skips_bad_rows():
    assert _parse_workouts(["not-a-dict", {"noId": True}]) == []


def test_gather_maps_real_exercises_array(monkeypatch, env):
    seen_paths: list[str] = []

    async def fake_get(self, client, path, token):
        seen_paths.append(path)
        return [_BACKEND_EXERCISE_ROW] if path == "/api/exercises" else None

    monkeypatch.setattr(FormaClient, "_get", fake_get)
    ctx = asyncio.run(FormaClient().gather(token="Bearer test", exercises=True))
    assert ctx.catalogue_is_live is True
    assert len(ctx.exercises) == 1
    assert ctx.exercises[0].id == _BACKEND_EXERCISE_ROW["id"]
    assert not any("local catalogue mirror" in n for n in ctx.limitations)


def test_gather_maps_real_workouts_page(monkeypatch, env):
    seen_paths: list[str] = []

    async def fake_get(self, client, path, token):
        seen_paths.append(path)
        return {
            "workouts": [_BACKEND_WORKOUT_ROW],
            "totalCount": 1,
            "page": 1,
            "pageSize": 20,
            "totalPages": 1,
        }

    monkeypatch.setattr(FormaClient, "_get", fake_get)
    ctx = asyncio.run(
        FormaClient().gather(token="Bearer test", recent_workouts=True, exercises=False)
    )
    assert "/api/workouts" in seen_paths
    assert len(ctx.workouts) == 1
    assert ctx.workouts[0].id == _BACKEND_WORKOUT_ROW["id"]
    assert ctx.source_record_ids == [_BACKEND_WORKOUT_ROW["id"]]
    assert not ctx.workouts_is_preview
    assert not ctx.limitations


def test_headers_uses_given_bearer_token_verbatim():
    """Identity.token is the original `Authorization` header; forwarding it
    must not produce `Bearer Bearer <jwt>` (caused 401s against the live
    backend)."""
    c = FormaClient()
    assert c._headers("Bearer abc")["Authorization"] == "Bearer abc"
    assert c._headers("Bearer  abc ")["Authorization"] == "Bearer abc"
    assert c._headers("BEARER abc")["Authorization"] == "Bearer abc"
    assert c._headers("abc")["Authorization"] == "Bearer abc"
    assert c._headers(None) == {}
    assert c._headers("") == {}


def test_gather_empty_backend_workouts_list_is_no_history_not_missing(monkeypatch, env):
    async def fake_get(self, client, path, token):
        if path == "/api/workouts":
            return {"workouts": [], "totalCount": 0, "page": 1, "pageSize": 20, "totalPages": 0}
        return None

    monkeypatch.setattr(FormaClient, "_get", fake_get)
    ctx = asyncio.run(
        FormaClient().gather(token="Bearer test", recent_workouts=True, exercises=False)
    )
    assert ctx.workouts == []
    assert not ctx.workouts_is_preview
    assert "No workouts are logged" in " ".join(ctx.limitations)
