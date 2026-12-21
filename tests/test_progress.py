"""Progress insight tests (offline: mock provider, no backend).

Covers the deterministic trend math (spec §8 / §12.3), the date window,
the flag-gated preview mode, client-supplied data, and the HTTP contract.
"""

from __future__ import annotations

from datetime import date, timedelta

from app import settings as settings_module
from app.progress import (
    filter_recent_progress,
    progress_facts,
    sample_progress,
)
from app.schemas import ProgressEntry


def _p(day: str, value: float, metric: str = "weight_kg", pid: str = ""):
    return ProgressEntry(id=pid, date=day, metric=metric, value=value)


# --------------------------------------------------------------------------
# Deterministic math
# --------------------------------------------------------------------------


def test_progress_facts_change_trend_and_recent_change():
    entries = [
        _p("2026-12-01", 80.0, pid="a"),
        _p("2026-12-08", 79.5, pid="b"),
        _p("2026-12-15", 79.6, pid="c"),
    ]
    facts = progress_facts(entries)
    assert facts["metric_count"] == 1
    assert facts["reading_count"] == 3
    m = facts["metrics"]["weight_kg"]
    assert m["readings"] == 3
    assert m["first_date"] == "2026-12-01"
    assert m["latest_date"] == "2026-12-15"
    assert m["span_days"] == 14
    assert m["first_value"] == 80.0
    assert m["latest_value"] == 79.6
    assert m["change"] == -0.4
    assert m["change_pct"] == -0.5
    assert m["min_value"] == 79.5
    assert m["max_value"] == 80.0
    # Least-squares slope: -2.8 / 98 per day * 7 days = -0.2 per week.
    assert m["trend_per_week"] == -0.2
    # Latest vs the most recent reading at least 7 days older (79.5).
    assert m["recent_change_7d"] == 0.1


def test_progress_facts_multiple_metrics_sorted():
    entries = [
        _p("2026-12-01", 88.0, metric="waist_cm"),
        _p("2026-12-15", 87.0, metric="waist_cm"),
        _p("2026-12-01", 80.0, metric="Weight_KG"),  # case-insensitive
        _p("2026-12-15", 79.0, metric="weight_kg"),
    ]
    facts = progress_facts(entries)
    assert sorted(facts["metrics"].keys()) == ["waist_cm", "weight_kg"]
    assert facts["metrics"]["waist_cm"]["change"] == -1.0
    assert facts["metrics"]["weight_kg"]["change"] == -1.0
    assert facts["metrics"]["weight_kg"]["readings"] == 2  # merged by key


def test_progress_facts_single_reading_has_no_trend():
    facts = progress_facts([_p("2026-12-15", 80.0)])
    m = facts["metrics"]["weight_kg"]
    assert m["readings"] == 1
    assert m["change"] == 0.0
    assert m["trend_per_week"] is None
    assert m["recent_change_7d"] is None


def test_progress_facts_drops_invalid_and_dedupes_dates():
    entries = [
        _p("not-a-date", 80.0),
        _p("2026-12-01", 80.0, metric="   "),  # empty after strip
        _p("2026-12-01", float("nan")),
        _p("2026-12-01", 80.0, pid="first"),
        _p("2026-12-01", 81.0, pid="second"),  # same date -> later wins
        _p("2026-12-08", 80.5),
    ]
    facts = progress_facts(entries)
    assert facts["dropped_entries"] == 3
    assert facts["duplicate_dates"] == 1
    m = facts["metrics"]["weight_kg"]
    assert m["readings"] == 2
    assert m["first_value"] == 81.0
    assert m["latest_value"] == 80.5


def test_progress_facts_empty():
    facts = progress_facts([])
    assert facts["metric_count"] == 0
    assert facts["reading_count"] == 0
    assert facts["metrics"] == {}


def test_filter_recent_progress_window():
    d = lambda off: (date.today() - timedelta(days=off)).isoformat()  # noqa: E731
    entries = [
        _p(d(0), 80.0),
        _p(d(10), 81.0),
        _p(d(40), 82.0),
        _p("bad-date", 80.0),
    ]
    kept = filter_recent_progress(30, entries)
    assert [e.value for e in kept] == [80.0, 81.0, 80.0]  # bad-date kept as-is


def test_sample_progress_is_valid_and_recent():
    entries = sample_progress()
    assert entries
    metrics = {e.metric for e in entries}
    assert metrics == {"weight_kg", "waist_cm"}
    assert len(filter_recent_progress(30, entries)) == len(entries)
    facts = progress_facts(entries)
    assert facts["metric_count"] == 2
    weight = facts["metrics"]["weight_kg"]
    assert weight["readings"] == 6
    assert weight["change"] == -1.4  # 82.4 -> 81.0 (with a bounce to 82.0)
    assert weight["trend_per_week"] < 0


def test_context_parser_accepts_progress_shapes():
    from app.context import FormaClient, _parse_progress

    # Profile mapping must stay attached to FormaClient.
    user = FormaClient._map_user(
        {"userId": "u1", "goal": 2, "goalName": "BuildMuscle", "equipment": ["dumbbell"]}
    )
    assert user is not None and user.id == "u1" and user.goal == 2
    rows = _parse_progress(
        {
            "entries": [
                {"id": "p1", "date": "2026-12-01", "metric": "weight_kg", "value": 80.1},
                {"id": "p2", "date": "2026-12-02", "metric": "waist_cm", "value": 88},
            ]
        }
    )
    assert [r.metric for r in rows] == ["weight_kg", "waist_cm"]
    assert _parse_progress([{"date": "2026-12-01", "metric": "weight_kg", "value": 80}])
    # Bad rows (missing value) are skipped, not fatal.
    assert _parse_progress({"entries": [{"date": "2026-12-01", "metric": "weight_kg"}]}) == []
    assert _parse_progress(None) == []


# --------------------------------------------------------------------------
# HTTP endpoint
# --------------------------------------------------------------------------


def _enable_preview(monkeypatch):
    monkeypatch.setenv("FORMA_DEV_SAMPLE_PROGRESS", "true")
    settings_module.get_forma_settings.cache_clear()


def test_progress_insight_default_is_honest_no_data(client):
    r = client.post("/api/ai/insights/progress", json={})
    assert r.status_code == 200
    body = r.json()
    assert body["feature"] == "progress_insights"
    assert body["facts"]["metric_count"] == 0
    assert body["summary"]
    assert any("no progress measurements" in n.lower() for n in body["limitations"])
    assert not any("PREVIEW" in n.upper() for n in body["limitations"])


def test_progress_insight_preview_mode(client, monkeypatch):
    _enable_preview(monkeypatch)
    r = client.post("/api/ai/insights/progress", json={})
    assert r.status_code == 200
    body = r.json()
    facts = body["facts"]
    assert facts["metric_count"] == 2
    assert facts["metrics"]["weight_kg"]["readings"] == 6
    assert any("PREVIEW" in n.upper() for n in body["limitations"])
    assert body["source_record_ids"]
    assert "mock" in body["summary"].lower()


def test_progress_insight_client_supplied_entries(client):
    today = date.today().isoformat()
    week_ago = (date.today() - timedelta(days=7)).isoformat()
    r = client.post(
        "/api/ai/insights/progress",
        json={
            "entries": [
                {"id": "e1", "date": week_ago, "metric": "weight_kg", "value": 80.0},
                {"id": "e2", "date": today, "metric": "weight_kg", "value": 79.2},
            ],
        },
    )
    assert r.status_code == 200
    body = r.json()
    m = body["facts"]["metrics"]["weight_kg"]
    assert m["change"] == -0.8
    assert m["trend_per_week"] == -0.8
    assert not any("PREVIEW" in n.upper() for n in body["limitations"])
    assert body["source_record_ids"] == ["e1", "e2"]


def test_progress_insight_reports_inconsistent_rows(client):
    today = date.today().isoformat()
    r = client.post(
        "/api/ai/insights/progress",
        json={
            "entries": [
                {"id": "ok", "date": today, "metric": "weight_kg", "value": 80.0},
                {"id": "bad", "date": "not-a-date", "metric": "weight_kg", "value": 80.0},
            ],
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["facts"]["dropped_entries"] == 1
    assert any("ignored" in n.lower() for n in body["limitations"])
    # Single remaining reading -> no trend note too.
    assert any("only one reading" in n.lower() for n in body["limitations"])


def test_progress_insight_preview_does_not_leak_into_default(client, monkeypatch):
    # With flag on but entries supplied by the caller, the caller's data wins.
    _enable_preview(monkeypatch)
    today = date.today().isoformat()
    r = client.post(
        "/api/ai/insights/progress",
        json={"entries": [{"id": "x", "date": today, "metric": "waist_cm", "value": 85.0}]},
    )
    assert r.status_code == 200
    body = r.json()
    assert list(body["facts"]["metrics"].keys()) == ["waist_cm"]
    assert not any("PREVIEW" in n.upper() for n in body["limitations"])
