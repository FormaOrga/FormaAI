"""Backend payload parser tests (lenient mapping of FormaBackend shapes)."""

from __future__ import annotations

from app.context import _parse_meals, _parse_water
from app.nutrition import meal_type_name, nutrition_facts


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
