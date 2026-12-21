"""Deterministic progress/trend calculations (spec §8, §12.3).

Every number in a progress insight — first/latest readings, change,
least-squares trend per week, recent change, min/max — is computed here
in code. The model only interprets the returned facts under the §8
boundaries: neutral, health-supportive language; short-term fluctuation
distinguished from the longer-term trend; no cause attribution without
evidence; no body shaming or appearance ranking; progress metrics are
optional and never a measure of personal worth.

Data sources, in order:
1. ``GET /api/progress`` from the backend (no controllers or measurement
   entities exist yet — see ARCHITECTURE contract table);
2. entries supplied by the caller (same pattern as chat/meal insights);
3. **dev only** — ``sample_progress()`` below, enabled by
   ``FORMA_DEV_SAMPLE_PROGRESS=true`` and always flagged PREVIEW so
   synthetic measurements can never pass as the user's real data.

Entry shape (mirrors the proposed backend DTO): ``{id, date, metric,
value}`` where ``metric`` is a unit-suffixed key such as ``weight_kg``
or ``waist_cm``; dates are ISO strings (full datetime allowed — only the
date part is used).
"""

from __future__ import annotations

import math
from datetime import date, timedelta

from app.schemas import ProgressEntry


def _parse_day(raw: str) -> date | None:
    try:
        return date.fromisoformat(str(raw)[:10])
    except ValueError:
        return None


# --------------------------------------------------------------------------
# Preview dataset (dev only; NOT user data)
# --------------------------------------------------------------------------


def sample_progress() -> list[ProgressEntry]:
    """Four weeks of synthetic weight and waist readings with a gentle
    downward drift and natural fluctuation. Used only when
    FORMA_DEV_SAMPLE_PROGRESS=true (or in tests)."""
    today = date.today()
    d = lambda off: (today - timedelta(days=off)).isoformat()  # noqa: E731
    rows = [
        {"id": "sample-progress-w1", "date": d(28), "metric": "weight_kg", "value": 82.4},
        {"id": "sample-progress-w2", "date": d(24), "metric": "weight_kg", "value": 81.6},
        {"id": "sample-progress-w3", "date": d(21), "metric": "weight_kg", "value": 82.0},
        {"id": "sample-progress-w4", "date": d(14), "metric": "weight_kg", "value": 81.3},
        {"id": "sample-progress-w5", "date": d(7), "metric": "weight_kg", "value": 80.7},
        {"id": "sample-progress-w6", "date": d(1), "metric": "weight_kg", "value": 81.0},
        {"id": "sample-progress-m1", "date": d(28), "metric": "waist_cm", "value": 88.0},
        {"id": "sample-progress-m2", "date": d(14), "metric": "waist_cm", "value": 87.0},
        {"id": "sample-progress-m3", "date": d(1), "metric": "waist_cm", "value": 86.0},
    ]
    return [ProgressEntry.model_validate(r) for r in rows]


# --------------------------------------------------------------------------
# Date-window filtering
# --------------------------------------------------------------------------


def filter_recent_progress(days: int, entries: list[ProgressEntry]) -> list[ProgressEntry]:
    """Keep entries within the last `days` days (both inclusive).
    Entries with an unparseable date are kept (they are reported as
    dropped/invalid later if they cannot be used)."""
    oldest = date.today() - timedelta(days=days - 1)
    out: list[ProgressEntry] = []
    for e in entries:
        day = _parse_day(e.date)
        if day is None or day >= oldest:
            out.append(e)
    return out


# --------------------------------------------------------------------------
# Deterministic math
# --------------------------------------------------------------------------


def _slope_per_week(points: list[tuple[date, float]]) -> float | None:
    """Ordinary least-squares slope in value units per week (2 decimals).
    None when fewer than 2 distinct dates exist."""
    if len(points) < 2:
        return None
    d0 = points[0][0]
    xs = [(d - d0).days for d, _ in points]
    ys = [v for _, v in points]
    n = len(xs)
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    denom = sum((x - mean_x) ** 2 for x in xs)
    if denom == 0:
        return None
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / denom
    return round(slope * 7, 2)


def progress_facts(entries: list[ProgressEntry]) -> dict:
    """Code-computed trend facts per metric from progress entries.

    Rows with an invalid date or non-finite value (and empty metric names)
    are counted in ``dropped_entries`` rather than failing. When the same
    metric has more than one reading on one date, the later entry in the
    input wins and the clash is counted in ``duplicate_dates``.
    """
    dropped = 0
    duplicates = 0
    by_metric: dict[str, dict[date, float]] = {}
    for entry in entries:
        day = _parse_day(entry.date)
        value = entry.value
        metric = (entry.metric or "").strip().lower()
        if (
            day is None
            or not metric
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):
            dropped += 1
            continue
        series = by_metric.setdefault(metric, {})
        if day in series:
            duplicates += 1
        series[day] = float(value)

    metrics: dict[str, dict] = {}
    for metric, series in sorted(by_metric.items()):
        points = sorted(series.items())  # [(date, value)] oldest first
        dates = [d for d, _ in points]
        values = [v for _, v in points]
        first_d, last_d = dates[0], dates[-1]
        first_v, last_v = values[0], values[-1]
        change = last_v - first_v

        # Short-term vs longer-term: latest reading compared with the most
        # recent reading at least 7 days older (or None when none exists).
        week_ago = last_d - timedelta(days=7)
        prior = [p for p in points if p[0] <= week_ago]
        recent_change = round(last_v - prior[-1][1], 2) if prior else None

        metrics[metric] = {
            "readings": len(points),
            "first_date": first_d.isoformat(),
            "latest_date": last_d.isoformat(),
            "span_days": (last_d - first_d).days,
            "first_value": round(first_v, 2),
            "latest_value": round(last_v, 2),
            "change": round(change, 2),
            "change_pct": round(change / abs(first_v) * 100, 1) if first_v else None,
            "min_value": round(min(values), 2),
            "max_value": round(max(values), 2),
            "trend_per_week": _slope_per_week(points),
            "recent_change_7d": recent_change,
        }

    return {
        "metric_count": len(metrics),
        "reading_count": sum(m["readings"] for m in metrics.values()),
        "dropped_entries": dropped,
        "duplicate_dates": duplicates,
        "metrics": metrics,
    }
