"""Deterministic calculation tests (spec §12.3 — math stays in code)."""

from __future__ import annotations

from app.deterministic import (
    goal_name,
    muscle_emphasis,
    muscle_name,
    primary_secondary,
    session_summary,
)
from app.schemas import WorkoutExSummary, WorkoutSummary


def test_muscle_names_cover_backend_enum():
    # Every value of the Forma `Muscle` enum (0-48) must resolve to a name.
    for value in range(49):
        assert muscle_name(value)


def test_goal_names_cover_backend_enum():
    for value in range(8):
        assert goal_name(value)


def test_primary_secondary_merges_shown_names():
    # Both chest heads (1 and 0) display as "chest" and must be merged:
    # no "chest" twice, and merged contribution keeps chest on top.
    primary, secondary = primary_secondary(
        [(1, 55.0), (0, 35.0), (2, 10.0), (9, 5.0)]
    )
    assert primary == ["chest"]
    assert secondary == ["shoulders", "triceps"]


def test_primary_secondary_no_duplicates_across_lists():
    primary, secondary = primary_secondary(
        [(1, 60.0), (0, 15.0), (2, 15.0), (10, 10.0)]
    )
    assert not set(primary) & set(secondary)
    assert "chest" in primary


def test_session_summary_math():
    ws = [
        WorkoutSummary(
            id="a",
            date="2026-12-01T10:00:00Z",
            duration_minutes=50.0,
            total_sets=18,
            exercises=[
                WorkoutExSummary(exercise_id="e1", total_volume=2000.0),
            ],
        ),
        WorkoutSummary(
            id="b",
            date="2026-12-05T10:00:00Z",
            duration_minutes=70.0,
            total_sets=22,
            exercises=[
                WorkoutExSummary(exercise_id="e2", total_volume=500.0),
            ],
        ),
    ]
    s = session_summary(ws)
    assert s["workout_count"] == 2
    assert s["total_minutes"] == 120
    assert s["average_duration_minutes"] == 60.0
    assert s["total_volume_kg"] == 2500.0


def test_muscle_emphasis_apportions_by_percentage():
    ws = [
        WorkoutSummary(
            id="a",
            date="2026-12-01T10:00:00Z",
            exercises=[WorkoutExSummary(exercise_id="bench", total_volume=1000.0)],
        )
    ]
    volumes = {"bench": {1: 60.0, 0: 15.0, 2: 15.0}}
    out = muscle_emphasis(ws, volumes)
    # 60% + 15% of 1000 -> chest (muscles 0 and 1 both display as chest);
    # 15% -> shoulders (muscle 2, anterior deltoid).
    assert out["chest"] == 750.0
    assert out["shoulders"] == 150.0
