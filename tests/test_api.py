"""End-to-end API tests (offline: mock provider, unreachable backend).

With AUTH_ENFORCE_JWT=false and no backend, the service must still:
- answer chat with the mock provider and transparent data-gap notes
- produce a deterministic exercise comparison from the offline catalogue
- reject invalid JSON with a 4xx
"""

from __future__ import annotations

import pytest


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["provider"] == "mock"


def test_chat_returns_mock_answer(client):
    r = client.post(
        "/api/ai/chat",
        json={"message": "Help me pick a chest exercise for the week."},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["answer"]
    assert "mock" in body["answer"].lower()
    # The backend is down in tests, so a data-gap note must be surfaced.
    assert body["limitations"]


def test_chat_rejects_empty_message(client):
    r = client.post("/api/ai/chat", json={"message": ""})
    assert r.status_code == 422


def test_chat_with_client_supplied_user_context(client):
    r = client.post(
        "/api/ai/chat",
        json={
            "message": "I train 4x per week.",
            "context": {
                "id": "11111111-1111-1111-1111-111111111111",
                "goal": 3,
                "goal_name": "build muscle",
                "equipment": ["Barbell", "Dumbbell"],
            },
        },
    )
    assert r.status_code == 200


def test_exercise_compare_deterministic_columns(client):
    r = client.post(
        "/api/ai/exercise-compare",
        json={
            "exercise_ids": [
                "seed-barbell-bench-press",
                "seed-incline-dumbbell-press",
            ],
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert len(body["comparison"]) == 2

    by_id = {c["exercise_id"]: c for c in body["comparison"]}
    bench = by_id["seed-barbell-bench-press"]
    # Catalogue: sternocostal 60 + clavicular 15 -> merged "chest" (75)
    # is the only primary; delts (15) + triceps (10) are secondary.
    assert bench["exercise_name"] == "Barbell Bench Press"
    assert bench["equipment"] == "Barbell"
    assert bench["primary_muscles"] == ["chest"]
    assert bench["secondary_muscles"] == ["shoulders", "triceps"]

    incline = by_id["seed-incline-dumbbell-press"]
    assert incline["exercise_name"] == "Incline Dumbbell Press"


def test_exercise_compare_unknown_id_is_flagged(client):
    r = client.post(
        "/api/ai/exercise-compare",
        json={
            "exercise_ids": [
                "seed-barbell-bench-press",
                "totally-made-up-exercise",
            ],
        },
    )
    assert r.status_code == 200
    body = r.json()
    unknown = [
        c for c in body["comparison"] if c["exercise_id"] == "totally-made-up-exercise"
    ]
    assert unknown and unknown[0]["exercise_name"] == "not found"


def test_exercise_compare_requires_pairs(client):
    r = client.post(
        "/api/ai/exercise-compare",
        json={"exercise_ids": ["seed-barbell-bench-press"]},
    )
    assert r.status_code == 422
