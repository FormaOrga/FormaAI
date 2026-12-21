"""Deterministic nutrition & hydration calculations (spec §12.3, §6, §7).

Same rule as ``app/deterministic``: every number the answer shows is
computed here in code — totals, per-meal-type splits, macro percentages,
deltas vs a target. The model may only *interpret* the returned facts;
it must never re-derive or invent them.

Data source (spec §6: user entries, food database, or estimates — always
labelled):
- live: ``GET /meals`` / ``GET /hydration`` (not shipped yet; DTO shapes
  below mirror the backend's ``Meal`` / ``MealFoodItem`` / ``FoodItem`` /
  ``WaterIntake`` entities, per-100 g food values);
- preview: an offline sample dataset (below) used for demos and tests,
  clearly flagged in ``limitations`` as preview data.
Food values in the sample are generic reference nutrition facts, rounded;
they are preview data, not the user's real logs.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Iterable

from app.schemas import MealEntry, WaterEntry

MEAL_TYPE_NAMES: dict[int, str] = {
    0: "breakfast",
    1: "lunch",
    2: "dinner",
    3: "snack",
}


def meal_type_name(value: object) -> str:
    """Normalize a meal type (enum value or string) to a display name."""
    if value is None:
        return "unspecified meal"
    if isinstance(value, str):
        return value.strip().lower()
    if isinstance(value, int):
        return MEAL_TYPE_NAMES.get(value, f"type {value}")
    return str(value).lower()


# --------------------------------------------------------------------------
# Preview dataset (offline sample; NOT user data)
# --------------------------------------------------------------------------


def sample_meals() -> list[MealEntry]:
    """Two realistic sample days, dated relative to today so the default
    1-day window has content. Used only when no logs are supplied and the
    backend has no meal endpoint yet — always flagged as preview."""
    today = date.today()
    d = lambda offset: (today - timedelta(days=offset)).isoformat()  # noqa: E731

    def food(name, qty, cal, protein, carbs, fats):
        return {
            "name": name,
            "quantity_grams": qty,
            "calories_per_100g": cal,
            "protein_per_100g": protein,
            "carbs_per_100g": carbs,
            "fats_per_100g": fats,
        }

    raw: list[dict] = [
        # --- today ---
        {"id": "sample-meal-b0", "logged_at": f"{d(0)}T08:10", "type": "breakfast",
         "foods": [
             food("Oat flakes", 60, 366, 13, 59, 6.5),
             food("Whole eggs (cooked)", 110, 155, 13, 1.1, 11),
             food("Banana", 120, 89, 1.3, 23, 0.4),
         ]},
        {"id": "sample-meal-l0", "logged_at": f"{d(0)}T13:20", "type": "lunch",
         "foods": [
             food("Chicken breast (cooked)", 150, 165, 31, 0, 3.6),
             food("White rice (cooked)", 200, 130, 2.7, 28, 0.3),
             food("Broccoli (steamed)", 150, 35, 2.4, 7, 0.4),
             food("Olive oil (dressing)", 10, 884, 0, 0, 100),
         ]},
        {"id": "sample-meal-s0", "logged_at": f"{d(0)}T16:30", "type": "snack",
         "foods": [
             food("Almonds", 30, 579, 21, 22, 49),
             food("Greek yogurt (plain, 10%)", 150, 97, 9, 3.8, 5),
         ]},
        {"id": "sample-meal-d0", "logged_at": f"{d(0)}T19:45", "type": "dinner",
         "foods": [
             food("Salmon (cooked)", 150, 208, 20, 0, 13),
             food("Brown bread (2 slices)", 60, 250, 10, 46, 3),
             food("Broccoli (steamed)", 150, 35, 2.4, 7, 0.4),
         ]},
        # --- yesterday (partial day: dinner not logged) ---
        {"id": "sample-meal-b1", "logged_at": f"{d(1)}T08:30", "type": "breakfast",
         "foods": [
             food("Brown bread (2 slices)", 60, 250, 10, 46, 3),
             food("Whole eggs (cooked)", 110, 155, 13, 1.1, 11),
         ]},
        {"id": "sample-meal-l1", "logged_at": f"{d(1)}T13:00", "type": "lunch",
         "foods": [
             food("Chicken breast (cooked)", 150, 165, 31, 0, 3.6),
             food("White rice (cooked)", 200, 130, 2.7, 28, 0.3),
             food("Broccoli (steamed)", 150, 35, 2.4, 7, 0.4),
         ]},
        {"id": "sample-meal-s1", "logged_at": f"{d(1)}T17:00", "type": "snack",
         "foods": [
             food("Greek yogurt (plain, 10%)", 150, 97, 9, 3.8, 5),
             food("Banana", 120, 89, 1.3, 23, 0.4),
         ]},
    ]
    return [MealEntry.model_validate(m) for m in raw]


def sample_hydration() -> list[WaterEntry]:
    today = date.today()
    d = lambda offset: (today - timedelta(days=offset)).isoformat()  # noqa: E731
    raw = [
        {"id": "sample-h0", "logged_at": f"{d(0)}T08:00", "amount_ml": 250},
        {"id": "sample-h1", "logged_at": f"{d(0)}T12:30", "amount_ml": 500},
        {"id": "sample-h2", "logged_at": f"{d(0)}T16:00", "amount_ml": 300},
        {"id": "sample-h3", "logged_at": f"{d(0)}T20:30", "amount_ml": 500},
        {"id": "sample-h4", "logged_at": f"{d(0)}T21:30", "amount_ml": 250},
        {"id": "sample-h5", "logged_at": f"{d(1)}T09:00", "amount_ml": 330},
        {"id": "sample-h6", "logged_at": f"{d(1)}T15:00", "amount_ml": 350},
        {"id": "sample-h7", "logged_at": f"{d(1)}T21:00", "amount_ml": 320},
    ]
    return [WaterEntry.model_validate(w) for w in raw]


# --------------------------------------------------------------------------
# Date-window filtering
# --------------------------------------------------------------------------


def _entry_day(entry_date: str) -> date | None:
    try:
        return date.fromisoformat(str(entry_date)[:10])
    except ValueError:
        return None


def filter_recent(days: int, meals: Iterable[MealEntry]) -> list[MealEntry]:
    """Keep meals logged within the last `days` days (both inclusive).
    Entries with an unparseable date are kept (cannot verify)."""
    oldest = date.today() - timedelta(days=days - 1)
    out = []
    for m in meals:
        day = _entry_day(m.logged_at)
        if day is None or day >= oldest:
            out.append(m)
    return out


def filter_recent_water(days: int, entries: Iterable[WaterEntry]) -> list[WaterEntry]:
    oldest = date.today() - timedelta(days=days - 1)
    out = []
    for w in entries:
        day = _entry_day(w.logged_at)
        if day is None or day >= oldest:
            out.append(w)
    return out


# --------------------------------------------------------------------------
# Deterministic math — the model never sees raw logs, only this dict
# --------------------------------------------------------------------------


def nutrition_facts(meals: Iterable[MealEntry]) -> dict:
    """Totals and splits for a (date-filtered) set of logged meals.

    Food values are per-100 g (matching the backend ``FoodItem`` entity);
    each is scaled by ``quantity_grams``. Energy percentages use the
    standard 4/4/9 kcal/g factors.
    """
    meals = list(meals)
    total_kcal = total_prot = total_carbs = total_fats = 0.0
    food_entries = 0
    meal_count = 0
    protein_items: list[tuple[float, str]] = []

    for meal in meals:
        if not meal.foods:
            continue
        meal_count += 1
        for f in meal.foods:
            qty = f.quantity_grams or 0
            if qty <= 0:
                continue
            factor = qty / 100.0
            total_kcal += (f.calories_per_100g or 0) * factor
            prot = (f.protein_per_100g or 0) * factor
            total_prot += prot
            total_carbs += (f.carbs_per_100g or 0) * factor
            total_fats += (f.fats_per_100g or 0) * factor
            food_entries += 1
            if prot:
                protein_items.append((prot, f.name or "unnamed item"))

    kcal_by_meal_type = _kcal_by_meal_type(meals)

    top = max(protein_items, key=lambda t: t[0])[1] if protein_items else None

    kcal_pct = p_pct = c_pct = f_pct = None
    if total_kcal > 0:
        p_pct = round(100 * 4 * total_prot / total_kcal, 1)
        c_pct = round(100 * 4 * total_carbs / total_kcal, 1)
        f_pct = round(100 * 9 * total_fats / total_kcal, 1)
        kcal_pct = {"protein": p_pct, "carbs": c_pct, "fats": f_pct}

    return {
        "meal_count": meal_count,
        "food_entry_count": food_entries,
        "total_calories_kcal": round(total_kcal, 1),
        "protein_g": round(total_prot, 1),
        "carbs_g": round(total_carbs, 1),
        "fats_g": round(total_fats, 1),
        "kcal_share_pct": kcal_pct,
        "calories_by_meal_type": kcal_by_meal_type,
        "top_protein_source": top,
    }


def _kcal_by_meal_type(meals: Iterable[MealEntry]) -> dict[str, float]:
    out: dict[str, float] = {}
    for meal in meals:
        kcal = 0.0
        for f in meal.foods:
            qty = f.quantity_grams or 0
            if qty > 0:
                kcal += (f.calories_per_100g or 0) * qty / 100.0
        if kcal:
            key = meal_type_name(meal.type)
            out[key] = round(out.get(key, 0.0) + kcal, 1)
    return out


def hydration_facts(entries: Iterable[WaterEntry]) -> dict:
    vals = sorted((w.amount_ml or 0) for w in entries if (w.amount_ml or 0) > 0)
    total = sum(vals)
    return {
        "entry_count": len(vals),
        "total_ml": round(total, 1),
        "average_ml": round(total / len(vals), 1) if vals else None,
    }
