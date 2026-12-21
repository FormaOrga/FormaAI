"""Training-plan proposal tests (offline, deterministic, no model)."""

from __future__ import annotations

from datetime import date, timedelta

from app.plans import build_plan_proposal
from app.schemas import WorkoutSummary


def _day(offset: int) -> str:
    return (date.today() - timedelta(days=offset)).isoformat() + "T18:00:00"


def _w(
    wid: str,
    days_ago: int,
    *,
    exercises: list[dict] | None = None,
    duration: float = 50.0,
    sets: int = 9,
) -> WorkoutSummary:
    return WorkoutSummary.model_validate(
        {
            "id": wid,
            "date": _day(days_ago),
            "duration_minutes": duration,
            "total_exercises": len(exercises or []),
            "total_sets": sets,
            "exercises": exercises or [],
        }
    )


def _ex(
    eid: str,
    volume: float | None,
    *,
    name: str = "Bench",
    rpe: float | None = 8.0,
) -> dict:
    return {
        "exercise_id": eid,
        "exercise_name": name,
        "order": 1,
        "total_volume": volume,
        "best_set": None,
        "rpe_max": rpe,
    }


def test_plan_proposal_is_unapplied_and_grounded():
    workouts = [
        _w("w1", 6, exercises=[_ex("ex1", 1000.0)]),
        _w("w2", 1, exercises=[_ex("ex1", 1100.0)]),
    ]
    proposal = build_plan_proposal(workouts, days=14, goal=3)

    assert proposal["proposal_type"] == "training_plan_adjustment"
    assert proposal["applied"] is False
    assert proposal["requires_user_confirmation"] is True
    assert proposal["source_record_ids"] == ["w1", "w2"]
    assert proposal["facts"]["goal"] == "build muscle"
    assert proposal["facts"]["volume_trend"]["volume_change_pct"] == 10.0
    assert proposal["facts"]["sessions_per_week"] is not None

    progression = [c for c in proposal["changes"] if c["area"] == "progression"]
    assert progression, proposal["changes"]
    change = progression[0]
    assert change["rationale"]
    assert change["grounded_on"] == ["volume_trend.volume_change_pct"]
    assert change["requires_user_confirmation"] is True
    joined = " ".join(proposal["limitations"]).lower()
    assert "nothing has been applied" in joined
    assert "not medical advice" in joined


def test_plan_proposal_flags_sparse_consistency_and_high_rpe():
    workouts = [
        _w("w1", 30, exercises=[_ex("ex1", 1000.0, rpe=9.5)]),
        _w("w2", 1, exercises=[_ex("ex1", 1000.0, rpe=9.0)]),
    ]
    proposal = build_plan_proposal(workouts, days=60)
    areas = {c["area"] for c in proposal["changes"]}
    assert "consistency" in areas
    assert "recovery" in areas
    assert "progression" in areas
    assert proposal["facts"]["sessions_per_week"] < 1.0
    assert proposal["facts"]["max_rpe"] == 9.5
    # No goal supplied -> explicit limitation.
    assert any(
        "no training goal was supplied" in n.lower()
        for n in proposal["limitations"]
    )


def test_plan_proposal_muscle_imbalance_only_with_enough_coverage():
    workouts = [
        _w("w1", 6, exercises=[_ex("chest-ex", 800.0), _ex("quad-ex", 150.0)]),
        _w("w2", 1, exercises=[_ex("chest-ex", 1000.0), _ex("quad-ex", 150.0)]),
    ]
    volumes = {"chest-ex": {0: 100}, "quad-ex": {25: 100}}
    proposal = build_plan_proposal(
        workouts, days=14, exercise_muscle_volumes=volumes
    )
    assert proposal["facts"]["top_muscle"] == "chest"
    assert proposal["facts"]["top_muscle_share_pct"] > 65
    assert proposal["facts"]["muscle_attribution_coverage"] == 1.0
    assert any(c["area"] == "muscle_balance" for c in proposal["changes"])

    # A large unmapped exercise lowers coverage below 60%, so muscle-balance
    # guidance must be skipped and explained.
    low_coverage = [
        _w("w1", 6, exercises=[_ex("chest-ex", 500.0), _ex("unknown-ex", 1000.0)]),
        _w("w2", 1, exercises=[_ex("chest-ex", 500.0), _ex("unknown-ex", 1000.0)]),
    ]
    partial = build_plan_proposal(
        low_coverage, days=14, exercise_muscle_volumes={"chest-ex": {0: 100}}
    )
    assert partial["facts"]["muscle_attribution_coverage"] < 0.6
    assert not any(c["area"] == "muscle_balance" for c in partial["changes"])
    assert any(
        "muscle-balance guidance was skipped" in n.lower()
        for n in partial["limitations"]
    )


def test_plan_proposal_no_workouts_is_honest():
    proposal = build_plan_proposal([], days=28)
    assert proposal["changes"] == []
    assert proposal["applied"] is False
    assert proposal["requires_user_confirmation"] is False
    assert "no workouts were logged" in proposal["summary"].lower()
    assert any(
        "no workouts were logged" in n.lower() for n in proposal["limitations"]
    )


def test_plan_proposal_preview_and_extra_limitations_do_not_duplicate():
    workouts = [_w("w1", 1, exercises=[_ex("ex1", 1000.0)])]
    proposal = build_plan_proposal(
        workouts,
        days=14,
        used_preview=True,
        extra_limitations=["Workout history comes from PREVIEW sample data."],
    )
    preview = [n for n in proposal["limitations"] if "preview" in n.lower()]
    assert len(preview) == 1

    proposal2 = build_plan_proposal(workouts, days=14, used_preview=True)
    assert any("preview" in n.lower() for n in proposal2["limitations"])


# --------------------------------------------------------------------------
# HTTP endpoints
# --------------------------------------------------------------------------


def test_training_plan_suggestion_endpoint_with_client_workouts(client):
    r = client.post(
        "/api/ai/training/plan-suggestion",
        json={
            "days": 14,
            "workouts": [
                {
                    "id": "w1",
                    "date": _day(6),
                    "duration_minutes": 50,
                    "total_sets": 9,
                    "exercises": [_ex("seed-barbell-bench-press", 1000.0)],
                },
                {
                    "id": "w2",
                    "date": _day(1),
                    "duration_minutes": 55,
                    "total_sets": 10,
                    "exercises": [_ex("seed-barbell-bench-press", 1100.0)],
                },
            ],
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["feature"] == "training_plan_suggestion"
    assert body["proposal"]["applied"] is False
    assert body["requires_user_confirmation"] is True
    assert body["proposal"]["changes"]
    assert body["source_record_ids"] == ["w1", "w2"]
    assert body["diagnostics"] is None


def test_training_plan_suggestion_endpoint_without_data(client):
    r = client.post("/api/ai/training/plan-suggestion", json={})
    assert r.status_code == 200
    body = r.json()
    assert body["proposal"]["applied"] is False
    assert body["proposal"]["changes"] == []
    assert body["requires_user_confirmation"] is False
    assert any("no workouts were logged" in n.lower() for n in body["limitations"])


def test_training_plan_suggestion_preview_is_flagged(client, monkeypatch):
    monkeypatch.setenv("FORMA_DEV_SAMPLE_WORKOUTS", "true")
    from app import settings as settings_module

    settings_module.get_forma_settings.cache_clear()
    r = client.post("/api/ai/training/plan-suggestion", json={"days": 14})
    assert r.status_code == 200
    body = r.json()
    assert body["proposal"]["source_record_ids"]
    assert body["proposal"]["applied"] is False
    assert any("PREVIEW" in n.upper() for n in body["limitations"])


def test_training_plan_suggestion_validates_window(client):
    r = client.post(
        "/api/ai/training/plan-suggestion",
        json={"days": 2},
    )
    assert r.status_code == 422
