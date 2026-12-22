"""Training-plan proposal tests (offline, deterministic, no model)."""

from __future__ import annotations

import copy
from datetime import date, timedelta

import pytest

from app.plans import (
    PlanConfirmationError,
    build_plan_confirmation,
    build_plan_proposal,
    compute_change_id,
)
from app.schemas import ProposedChange, TrainingPlanProposal, WorkoutSummary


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


def _two_change_proposal() -> dict:
    workouts = [
        _w("w1", 6, exercises=[_ex("chest-ex", 800.0), _ex("quad-ex", 150.0)]),
        _w("w2", 1, exercises=[_ex("chest-ex", 1000.0), _ex("quad-ex", 150.0)]),
    ]
    return build_plan_proposal(
        workouts,
        days=14,
        goal=3,
        exercise_muscle_volumes={"chest-ex": {0: 100}, "quad-ex": {25: 100}},
    )


def test_plan_change_ids_are_stable_and_content_addressed():
    first = _two_change_proposal()
    second = _two_change_proposal()
    ids = [c["change_id"] for c in first["changes"]]
    assert len(ids) == 2
    assert len(set(ids)) == 2
    assert all(i.startswith("chg_") and len(i) == 20 for i in ids)
    assert ids == [c["change_id"] for c in second["changes"]]

    change = ProposedChange.model_validate(first["changes"][0])
    tampered = change.model_copy(update={"proposed": change.proposed + " extra"})
    assert compute_change_id(tampered) != change.change_id


def test_plan_confirmation_includes_only_selected_changes():
    proposal = _two_change_proposal()
    progression = [c for c in proposal["changes"] if c["area"] == "progression"][0]
    selected_id = progression["change_id"]

    confirmation = build_plan_confirmation(proposal, [selected_id])
    assert confirmation["feature"] == "training_plan_confirmation"
    assert confirmation["applied"] is False
    assert confirmation["requires_user_confirmation"] is False
    assert confirmation["selected_change_ids"] == [selected_id]
    assert [c["change_id"] for c in confirmation["confirmed_changes"]] == [
        selected_id
    ]
    assert confirmation["confirmed_changes"][0]["area"] == "progression"
    assert confirmation["source_record_ids"] == ["w1", "w2"]
    assert confirmation["execution_payload"] == {
        "action": "apply_training_plan_adjustment",
        "proposal_type": "training_plan_adjustment",
        "selected_change_ids": [selected_id],
        "changes": confirmation["confirmed_changes"],
        "source_record_ids": ["w1", "w2"],
        "facts": proposal["facts"],
        "user_confirmed": True,
    }
    joined = " ".join(confirmation["limitations"]).lower()
    assert "stateless" in joined
    assert "unselected suggestions remain unapplied" in joined
    assert "not medical advice" in joined
    # The proposal itself is never mutated or marked applied.
    assert proposal["applied"] is False
    assert len(proposal["changes"]) == 2


def test_plan_confirmation_rejects_bad_selections():
    proposal = _two_change_proposal()
    first_id = proposal["changes"][0]["change_id"]

    with pytest.raises(PlanConfirmationError) as unknown:
        build_plan_confirmation(proposal, ["chg_doesnotexist0000"])
    assert unknown.value.status_code == 422
    assert "not part of this proposal" in str(unknown.value)

    with pytest.raises(PlanConfirmationError) as duplicate:
        build_plan_confirmation(proposal, [first_id, first_id])
    assert "duplicate" in str(duplicate.value)

    with pytest.raises(PlanConfirmationError):
        build_plan_confirmation(proposal, [])


def test_plan_confirmation_rejects_tampered_proposals():
    proposal = _two_change_proposal()
    first_id = proposal["changes"][0]["change_id"]

    missing = copy.deepcopy(proposal)
    missing["changes"][0]["change_id"] = ""
    with pytest.raises(PlanConfirmationError) as error:
        build_plan_confirmation(missing, [first_id])
    assert "missing a stable change_id" in str(error.value)

    tampered_text = copy.deepcopy(proposal)
    tampered_text["changes"][0]["proposed"] += " Add 50 kg next week."
    with pytest.raises(PlanConfirmationError) as integrity:
        build_plan_confirmation(tampered_text, [first_id])
    assert "integrity check" in str(integrity.value)

    forged_id = copy.deepcopy(proposal)
    forged_id["changes"][0]["change_id"] = "chg_0000000000000000"
    with pytest.raises(PlanConfirmationError) as forged:
        build_plan_confirmation(forged_id, [forged_id["changes"][0]["change_id"]])
    assert "integrity check" in str(forged.value)

    not_confirmable = copy.deepcopy(proposal)
    not_confirmable["changes"][0]["requires_user_confirmation"] = False
    recomputed = compute_change_id(
        ProposedChange.model_validate(not_confirmable["changes"][0])
    )
    not_confirmable["changes"][0]["change_id"] = recomputed
    with pytest.raises(PlanConfirmationError) as confirmable:
        build_plan_confirmation(not_confirmable, [recomputed])
    assert "not marked for user confirmation" in str(confirmable.value)

    duplicate_change = copy.deepcopy(proposal)
    duplicate_change["changes"][1] = copy.deepcopy(duplicate_change["changes"][0])
    with pytest.raises(PlanConfirmationError) as duplicate:
        build_plan_confirmation(
            duplicate_change, [duplicate_change["changes"][0]["change_id"]]
        )
    assert "duplicate change_id" in str(duplicate.value)


def test_plan_confirmation_rejects_applied_or_empty_proposals():
    proposal = _two_change_proposal()
    proposal["applied"] = True
    with pytest.raises(PlanConfirmationError) as applied:
        build_plan_confirmation(proposal, [proposal["changes"][0]["change_id"]])
    assert applied.value.status_code == 409

    empty = TrainingPlanProposal.model_validate(
        {
            "summary": "No changes",
            "applied": False,
            "requires_user_confirmation": False,
            "changes": [],
        }
    )
    with pytest.raises(PlanConfirmationError) as no_changes:
        build_plan_confirmation(empty, ["chg_anything"])
    assert "no changes" in str(no_changes.value)


def test_training_plan_confirmation_endpoint_selects_only_approved(client):
    suggestion = client.post(
        "/api/ai/training/plan-suggestion",
        json={
            "days": 14,
            "workouts": [
                {
                    "id": "w1",
                    "date": _day(6),
                    "duration_minutes": 50,
                    "total_sets": 9,
                    "exercises": [
                        _ex("seed-barbell-bench-press", 1000.0),
                        _ex("seed-dumbbell-bench-press", 200.0),
                    ],
                },
                {
                    "id": "w2",
                    "date": _day(1),
                    "duration_minutes": 55,
                    "total_sets": 10,
                    "exercises": [
                        _ex("seed-barbell-bench-press", 1100.0),
                        _ex("seed-dumbbell-bench-press", 200.0),
                    ],
                },
            ],
        },
    )
    assert suggestion.status_code == 200
    proposal = suggestion.json()["proposal"]
    assert len(proposal["changes"]) >= 2
    selected = proposal["changes"][0]

    r = client.post(
        "/api/ai/training/plan-confirmation",
        json={
            "proposal": proposal,
            "selected_change_ids": [selected["change_id"]],
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["feature"] == "training_plan_confirmation"
    assert body["applied"] is False
    assert body["requires_user_confirmation"] is False
    assert body["diagnostics"] is None
    assert body["selected_change_ids"] == [selected["change_id"]]
    assert len(body["confirmed_changes"]) == 1
    assert body["confirmed_changes"][0]["change_id"] == selected["change_id"]
    payload = body["execution_payload"]
    assert payload["action"] == "apply_training_plan_adjustment"
    assert payload["user_confirmed"] is True
    assert payload["selected_change_ids"] == [selected["change_id"]]
    assert [c["change_id"] for c in payload["changes"]] == [
        selected["change_id"]
    ]
    assert payload["source_record_ids"] == ["w1", "w2"]
    assert payload["facts"] == proposal["facts"]
    joined = " ".join(body["limitations"]).lower()
    assert "stateless" in joined
    assert "nothing has been applied" in joined


def test_training_plan_confirmation_endpoint_rejects_invalid_selection(client):
    proposal = _two_change_proposal()

    unknown = client.post(
        "/api/ai/training/plan-confirmation",
        json={"proposal": proposal, "selected_change_ids": ["chg_unknown"]},
    )
    assert unknown.status_code == 422
    assert "not part of this proposal" in unknown.json()["detail"]

    tampered = copy.deepcopy(proposal)
    tampered["changes"][0]["proposed"] += " Do 100 kg squats."
    bad = client.post(
        "/api/ai/training/plan-confirmation",
        json={
            "proposal": tampered,
            "selected_change_ids": [proposal["changes"][0]["change_id"]],
        },
    )
    assert bad.status_code == 422
    assert "integrity check" in bad.json()["detail"]

    applied = copy.deepcopy(proposal)
    applied["applied"] = True
    already = client.post(
        "/api/ai/training/plan-confirmation",
        json={
            "proposal": applied,
            "selected_change_ids": [proposal["changes"][0]["change_id"]],
        },
    )
    assert already.status_code == 409

    empty_selection = client.post(
        "/api/ai/training/plan-confirmation",
        json={"proposal": proposal, "selected_change_ids": []},
    )
    assert empty_selection.status_code == 422


def test_training_plan_suggestion_validates_window(client):
    r = client.post(
        "/api/ai/training/plan-suggestion",
        json={"days": 2},
    )
    assert r.status_code == 422
