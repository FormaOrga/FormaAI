"""Workout review tests (offline: mock provider, no backend).

Covers the deterministic review math, the date window, the opt-in preview
mode (FORMA_DEV_SAMPLE_WORKOUTS), and the endpoint/chat integration.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app import settings as settings_module
from app.schemas import WorkoutExSummary, WorkoutSummary
from app.workouts import filter_recent_workouts, sample_workouts, workout_review_facts


# --------------------------------------------------------------------------
# Deterministic math
# --------------------------------------------------------------------------


def _w(wid, day, duration, sets, exercises):
    return WorkoutSummary(
        id=wid,
        date=f"{day}T18:00:00",
        duration_minutes=duration,
        total_sets=sets,
        total_exercises=len(exercises),
        exercises=exercises,
    )


def test_workout_review_facts_totals_muscles_and_trend():
    workouts = [
        _w(
            "w1",
            "2026-12-01",
            50.0,
            10,
            [
                WorkoutExSummary(
                    exercise_id="bench",
                    exercise_name="Bench",
                    total_volume=1000.0,
                    best_set=300.0,
                    rpe_max=8.0,
                ),
                WorkoutExSummary(exercise_id="fly", total_volume=200.0),
            ],
        ),
        _w(
            "w2",
            "2026-12-05",
            60.0,
            12,
            [
                WorkoutExSummary(
                    exercise_id="bench",
                    exercise_name="Bench",
                    total_volume=1500.0,
                    best_set=350.0,
                    rpe_max=8.5,
                )
            ],
        ),
    ]
    volumes = {
        "bench": {1: 60.0, 0: 15.0, 2: 15.0},  # chest 75%, shoulders 15%
        "fly": {1: 70.0, 2: 30.0},
    }
    facts = workout_review_facts(workouts, volumes)

    assert facts["workout_count"] == 2
    assert facts["total_minutes"] == 110.0
    assert facts["average_duration_minutes"] == 55.0
    assert facts["total_volume_kg"] == 2700.0
    assert facts["days_trained"] == 2
    assert facts["training_days"] == ["2026-12-01", "2026-12-05"]

    # Muscle emphasis attributed through catalogue percentages.
    # bench 75%/15% of 2500 -> chest 1875, shoulders 375
    # fly 70%/30% of 200     -> chest 140, shoulders 60
    assert facts["muscle_volume_kg"]["chest"] == 2015.0
    assert facts["muscle_volume_kg"]["shoulders"] == 435.0

    # Top exercises aggregate by total volume; best set / RPE keep the max.
    top = facts["top_exercises"]
    assert top[0]["exercise_id"] == "bench"
    assert top[0]["total_volume_kg"] == 2500.0
    assert top[0]["best_set"] == 350.0
    assert top[0]["rpe_max"] == 8.5
    assert top[0]["appearances"] == 2
    assert top[1]["exercise_id"] == "fly"

    # Per-session rows + latest vs earlier average.
    assert [s["id"] for s in facts["sessions"]] == ["w1", "w2"]
    assert facts["sessions"][1]["volume_kg"] == 1500.0
    trend = facts["trend"]
    assert trend["previous_avg_volume_kg"] == 1200.0
    assert trend["volume_change_pct"] == 25.0
    assert trend["previous_avg_duration_minutes"] == 50.0
    assert trend["duration_change_pct"] == 20.0


def test_workout_review_facts_tolerates_missing_detail():
    # Backend list DTO today carries only totals, no exercises/sets detail.
    workouts = [
        WorkoutSummary(id="a", date="2026-12-01T18:00:00", duration_minutes=40.0, total_sets=9),
        WorkoutSummary(id="b", date="2026-12-03T18:00:00", duration_minutes=45.0, total_sets=10),
    ]
    facts = workout_review_facts(workouts, {})
    assert facts["workout_count"] == 2
    assert facts["total_volume_kg"] == 0.0
    assert facts["muscle_volume_kg"] == {}
    assert facts["top_exercises"] == []
    # No volume to compare: only the duration change is reported.
    assert "volume_change_pct" not in facts["trend"]
    assert facts["trend"]["duration_change_pct"] == 12.5
    assert facts["sessions"][0]["total_exercises"] == 0


def test_filter_recent_workouts_window():
    d = lambda off: (date.today() - timedelta(days=off)).isoformat()  # noqa: E731
    workouts = [
        WorkoutSummary(id="today", date=f"{d(0)}T18:00:00"),
        WorkoutSummary(id="yesterday", date=f"{d(1)}T18:00:00"),
        WorkoutSummary(id="old", date=f"{d(10)}T18:00:00"),
        WorkoutSummary(id="bad-date", date="not-a-date"),
    ]
    kept = filter_recent_workouts(2, workouts)
    assert {w.id for w in kept} == {"today", "yesterday", "bad-date"}


def test_sample_workouts_resolve_against_offline_catalogue():
    from app.context import load_offline_catalogue

    ids = {e.id for e in load_offline_catalogue()}
    samples = sample_workouts()
    assert samples
    for w in samples:
        assert w.exercises, "sample sessions must include per-exercise detail"
        for ex in w.exercises:
            assert ex.exercise_id in ids
            assert ex.total_volume and ex.total_volume > 0

    facts = workout_review_facts(samples, {})
    assert facts["workout_count"] == 3
    assert facts["trend"] is not None
    # All sample sessions fall inside a 14-day window.
    assert len(filter_recent_workouts(14, samples)) == 3


# --------------------------------------------------------------------------
# HTTP endpoints (mock provider, unreachable backend)
# --------------------------------------------------------------------------


def _enable_dev_sample(monkeypatch):
    monkeypatch.setenv("FORMA_DEV_SAMPLE_WORKOUTS", "true")
    settings_module.get_forma_settings.cache_clear()


def test_workout_insight_default_is_honest_no_data(client):
    # Flag off (test default) and no backend: never fabricate history.
    r = client.post("/api/ai/insights/workouts", json={})
    assert r.status_code == 200
    body = r.json()
    assert body["feature"] == "workout_insights"
    facts = body["facts"]
    assert facts["workout_count"] == 0
    assert any("not available" in n.lower() for n in body["limitations"])
    assert not any("PREVIEW" in n.upper() for n in body["limitations"])
    assert body["summary"]
    assert body["recommendations"]


def test_workout_insight_dev_sample_mode(client, monkeypatch):
    _enable_dev_sample(monkeypatch)
    r = client.post("/api/ai/insights/workouts", json={"days": 7})
    assert r.status_code == 200
    body = r.json()
    # Default 7-day window holds the -5 and -2 day preview sessions.
    facts = body["facts"]
    assert facts["workout_count"] == 2
    assert facts["total_volume_kg"] > 0
    assert facts["muscle_volume_kg"]["chest"] > 0
    assert facts["top_exercises"][0]["exercise_id"] == "seed-barbell-bench-press"
    assert facts["trend"]["volume_change_pct"] >= 0
    assert any("PREVIEW" in n.upper() for n in body["limitations"])
    assert body["source_record_ids"]
    assert "mock" in body["summary"].lower()


def test_workout_insight_client_supplied_workouts(client):
    today = date.today().isoformat()
    r = client.post(
        "/api/ai/insights/workouts",
        json={
            "days": 7,
            "question": "how did my presses go?",
            "workouts": [
                {
                    "id": "client-w1",
                    "date": f"{today}T18:00:00",
                    "duration_minutes": 55.0,
                    "totalSets": 10,
                    "exercises": [
                        {
                            "exercise_id": "seed-barbell-bench-press",
                            "exercise_name": "Barbell Bench Press",
                            "total_volume": 1920.0,
                            "best_set": 480.0,
                            "rpe_max": 7.5,
                        }
                    ],
                }
            ],
        },
    )
    assert r.status_code == 200
    body = r.json()
    facts = body["facts"]
    assert facts["workout_count"] == 1
    assert facts["total_volume_kg"] == 1920.0
    # bench is 60+15 = 75% chest; 15% shoulders; 10% triceps
    assert facts["muscle_volume_kg"]["chest"] == 1440.0
    assert facts["muscle_volume_kg"]["triceps"] == 192.0
    assert facts["trend"] is None
    assert not any("PREVIEW" in n.upper() for n in body["limitations"])


def test_workout_insight_single_session_by_id(client):
    # An older session outside the days window is still reachable by id.
    r = client.post(
        "/api/ai/insights/workouts",
        json={
            "days": 7,
            "workout_id": "w-old",
            "workouts": [
                {
                    "id": "w-old",
                    "date": "2025-01-10T18:00:00",
                    "duration_minutes": 50.0,
                    "totalSets": 9,
                    "exercises": [
                        {
                            "exercise_id": "seed-barbell-bench-press",
                            "total_volume": 1000.0,
                        }
                    ],
                },
                {
                    "id": "w-new",
                    "date": f"{date.today().isoformat()}T18:00:00",
                    "duration_minutes": 55.0,
                    "totalSets": 10,
                    "exercises": [
                        {
                            "exercise_id": "seed-barbell-bench-press",
                            "total_volume": 2000.0,
                        }
                    ],
                },
            ],
        },
    )
    assert r.status_code == 200
    body = r.json()
    facts = body["facts"]
    assert facts["workout_count"] == 1
    assert facts["sessions"][0]["id"] == "w-old"
    assert facts["total_volume_kg"] == 1000.0
    assert facts["trend"] is None
    assert body["source_record_ids"] == ["w-old"]


def test_workout_insight_unknown_id_is_honest(client):
    today = date.today().isoformat()
    r = client.post(
        "/api/ai/insights/workouts",
        json={
            "workout_id": "does-not-exist",
            "workouts": [{"id": "w1", "date": f"{today}T18:00:00"}],
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["facts"]["workout_count"] == 0
    assert "not found" in body["summary"].lower()


def test_chat_workout_scope_uses_dev_sample(client, monkeypatch):
    _enable_dev_sample(monkeypatch)
    r = client.post(
        "/api/ai/chat",
        json={"message": "How was my last workout?", "scope": {"recent_workouts": True}},
    )
    assert r.status_code == 200
    body = r.json()
    # Sample workout ids become the cited sources, and the preview note is
    # surfaced so the client can label the answer honestly.
    assert "sample-workout-c" in body["sources"]
    assert any("PREVIEW" in n.upper() for n in body["limitations"])
