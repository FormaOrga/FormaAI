"""Nutrition/hydration endpoint tests (offline: mock provider, no backend).

Verifies the Phase 1 rule end-to-end: all numbers come from
``app/nutrition`` (code), the model (mock here) only interprets, and the
response always carries honest ``limitations`` about the data source.
"""

from __future__ import annotations

from app.nutrition import (
    filter_recent,
    filter_recent_water,
    hydration_facts,
    meal_type_name,
    nutrition_facts,
    sample_hydration,
    sample_meals,
)
from app.schemas import MealEntry, WaterEntry


# --------------------------------------------------------------------------
# Deterministic math
# --------------------------------------------------------------------------


def _meal(foods, meal_id="m1", day="2026-12-21T09:00", mtype="lunch"):
    return MealEntry(id=meal_id, logged_at=day, type=mtype, foods=foods)


def _food(name="Item", qty=100, cal=100, prot=10, carbs=10, fats=10):
    return {
        "name": name,
        "quantity_grams": qty,
        "calories_per_100g": cal,
        "protein_per_100g": prot,
        "carbs_per_100g": carbs,
        "fats_per_100g": fats,
    }


def test_nutrition_facts_scales_by_quantity():
    # 60 g of a 100 kcal/100g food with 10 g protein/100g:
    facts = nutrition_facts([_meal([_food(qty=60, cal=100, prot=10, carbs=0, fats=0)])])
    assert facts["total_calories_kcal"] == 60.0
    assert facts["protein_g"] == 6.0
    assert facts["meal_count"] == 1
    assert facts["food_entry_count"] == 1
    # Energy split: protein 6*4=24 kcal of 60 = 40%
    assert facts["kcal_share_pct"]["protein"] == 40.0


def test_nutrition_facts_empty_is_zero_not_error():
    facts = nutrition_facts([])
    assert facts["meal_count"] == 0
    assert facts["total_calories_kcal"] == 0
    assert facts["kcal_share_pct"] is None
    assert facts["top_protein_source"] is None


def test_nutrition_facts_calories_by_meal_type_and_top_protein():
    meals = [
        _meal([_food("rice", qty=200, cal=130, prot=2.7)], meal_id="a", mtype="lunch"),
        _meal([_food("chicken", qty=150, cal=165, prot=31)], meal_id="b", mtype="dinner"),
    ]
    facts = nutrition_facts(meals)
    assert facts["calories_by_meal_type"]["lunch"] == 260.0
    assert facts["calories_by_meal_type"]["dinner"] == 247.5
    # chicken 150 g * 31%/100g = 46.5 g protein vs rice 200*2.7/100 = 5.4 g
    assert facts["top_protein_source"] == "chicken"


def test_hydration_facts():
    facts = hydration_facts(
        [
            WaterEntry(id="1", logged_at="2026-12-21T08:00", amount_ml=250),
            WaterEntry(id="2", logged_at="2026-12-21T12:00", amount_ml=500),
            WaterEntry(id="3", logged_at="2026-12-21T16:00", amount_ml=0),
        ]
    )
    assert facts["entry_count"] == 2  # 0 ml excluded
    assert facts["total_ml"] == 750
    assert facts["average_ml"] == 375.0
    assert hydration_facts([])["average_ml"] is None


def test_meal_type_normalization():
    assert meal_type_name(0) == "breakfast"
    assert meal_type_name(3) == "snack"
    assert meal_type_name("Dinner") == "dinner"
    assert meal_type_name(None) == "unspecified meal"


def test_date_filter_keeps_only_recent_window():
    today = "2026-12-21"
    from datetime import date, timedelta

    # Build entries relative to the real today so the test is date-blind.
    d = lambda off: (date.today() - timedelta(days=off)).isoformat()  # noqa: E731

    meals = [
        _meal([_food()], meal_id="t", day=f"{d(0)}T09:00"),
        _meal([_food()], meal_id="y", day=f"{d(1)}T09:00"),
        _meal([_food()], meal_id="old", day=f"{d(4)}T09:00"),
    ]
    kept = filter_recent(2, meals)
    assert {m.id for m in kept} == {"t", "y"}

    water = [
        WaterEntry(id="t", logged_at=f"{d(0)}T09:00", amount_ml=100),
        WaterEntry(id="old", logged_at=f"{d(9)}T09:00", amount_ml=100),
    ]
    assert {w.id for w in filter_recent_water(1, water)} == {"t"}


def test_sample_datasets_are_recent_and_valid():
    meals = filter_recent(1, sample_meals())
    assert any(m.id.startswith("sample-meal-") for m in meals)
    assert all(f.quantity_grams for m in meals for f in m.foods)

    water = filter_recent(1, sample_hydration())
    assert len(water) >= 3
    assert all(w.amount_ml and w.amount_ml > 0 for w in water)


def test_context_parsers_accept_backend_shapes():
    from app.context import _parse_meals, _parse_water

    meals = _parse_meals(
        {
            "meals": [
                {
                    "id": "m1",
                    "loggedAt": "2026-12-21T08:00",
                    "type": "breakfast",
                    "items": [
                        {
                            "quantityGrams": 60,
                            "food": {
                                "name": "Oats",
                                "caloriesPer100g": 366,
                                "proteinPer100g": 13,
                                "carbsPer100g": 59,
                                "fatsPer100g": 6.5,
                            },
                        }
                    ],
                }
            ]
        }
    )
    assert meals[0].foods[0].name == "Oats"
    assert meals[0].foods[0].calories_per_100g == 366

    # One bad row must not kill the list.
    mixed = _parse_meals({"meals": ["garbage", {"not": "a meal without id?"}]})
    assert isinstance(mixed, list)

    water = _parse_water({"water": [{"id": "w1", "loggedAt": "x", "amountMl": 250}]})
    assert water[0].amount_ml == 250
    assert _parse_water(None) == []


# --------------------------------------------------------------------------
# HTTP endpoints (mock provider, unreachable backend)
# --------------------------------------------------------------------------


def test_nutrition_insight_endpoint_uses_preview_and_flags_it(client):
    r = client.post("/api/ai/insights/nutrition", json={})
    assert r.status_code == 200
    body = r.json()
    assert body["feature"] == "nutrition_insights"
    # Preview sample data must be explicitly labelled.
    assert any("PREVIEW" in note.upper() for note in body["limitations"])
    # Facts are the authoritative part: they exist and add up.
    facts = body["facts"]
    assert facts["meal_count"] >= 1
    assert facts["total_calories_kcal"] > 0
    assert facts["kcal_share_pct"]
    assert facts["top_protein_source"]


def test_nutrition_insight_with_targets(client):
    from datetime import date

    meals = [
        {
            "id": "m1",
            "logged_at": f"{date.today().isoformat()}T19:00",
            "type": "dinner",
            "foods": [
                {
                    "name": "Salmon",
                    "quantity_grams": 150,
                    "calories_per_100g": 208,
                    "protein_per_100g": 20,
                    "carbs_per_100g": 0,
                    "fats_per_100g": 13,
                }
            ],
        }
    ]
    r = client.post(
        "/api/ai/insights/nutrition",
        json={"meals": meals, "protein_target_g": 100, "date_range_days": 7},
    )
    assert r.status_code == 200
    body = r.json()
    # Client-supplied data is not preview -> no PREVIEW note, no data gap.
    assert not any("PREVIEW" in n.upper() for n in body["limitations"])
    facts = body["facts"]
    # 150 g * 20/100 g protein = 30 g; delta vs 100 g = -70 g.
    assert facts["protein_g"] == 30.0
    assert facts["protein_delta_g"] == -70.0
    assert facts["total_calories_kcal"] == 312


def test_hydration_insight_endpoint(client):
    r = client.post("/api/ai/insights/hydration", json={"target_ml": 2500})
    assert r.status_code == 200
    body = r.json()
    assert body["feature"] == "hydration_insights"
    assert any("PREVIEW" in note.upper() for note in body["limitations"])
    facts = body["facts"]
    assert facts["entry_count"] >= 1
    assert facts["target_ml"] == 2500
    assert facts["delta_ml"] == round(facts["total_ml"] - 2500, 1)


def test_hydration_insight_no_data_is_honest(client):
    r = client.post(
        "/api/ai/insights/hydration",
        json={"entries": [], "date_range_days": 7},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["facts"]["entry_count"] == 0
    assert body["summary"]
    assert body["recommendations"]


def test_feedback_endpoint_records_and_reports(client):
    r = client.post(
        "/api/ai/feedback",
        json={"feature": "nutrition_insights", "helpful": True, "comment": "nice"},
    )
    assert r.status_code == 200
    assert r.json()["ok"] is True

    # /health reflects the stored feedback (metadata only).
    h = client.get("/health").json()
    assert h["feedback"]["stored"] >= 1
    assert h["feedback"]["lifetime_total"] >= 1


def test_feedback_requires_feature(client):
    r = client.post("/api/ai/feedback", json={"helpful": True})
    assert r.status_code == 422
