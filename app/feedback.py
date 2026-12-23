"""Bounded, in-process feedback sink + redacted evaluation-loop export.

Phase 1 rule: the service never *persists* user data at rest. Feedback is
kept in a bounded metadata-only in-memory ring buffer (feature, helpful,
optional failure category — never the comment text, never the user) and
reported in `/health`. This module also builds the redacted Phase 2
review/export used to triage recurring failures into golden evaluation
cases: aggregate counts per feature/category plus candidate case hints.
No comment text, user id, or free-form content is ever stored, logged, or
exported. If/when the backend ships a feedback endpoint, this module is the
single place to route writes there — the public shape stays the same.
"""

from __future__ import annotations

import re
import threading
from collections import Counter, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone

from app.utils.logging import get_logger

logger = get_logger(__name__)

_BUFFER_SIZE = 200

FAILURE_CATEGORIES = frozenset(
    {"accuracy", "safety", "missing_data", "relevance", "format", "other"}
)

# Public feature name -> existing golden-case endpoint hints (for reviewers).
_FEATURE_ENDPOINTS: dict[str, tuple[str, str]] = {
    "chat": ("POST", "/api/ai/chat"),
    "exercise_comparison": ("POST", "/api/ai/exercise-compare"),
    "nutrition_insights": ("POST", "/api/ai/insights/nutrition"),
    "hydration_insights": ("POST", "/api/ai/insights/hydration"),
    "workout_insights": ("POST", "/api/ai/insights/workouts"),
    "progress_insights": ("POST", "/api/ai/insights/progress"),
    "coaching_check_in": ("POST", "/api/ai/coaching/check-in"),
    "training_plan_suggestion": ("POST", "/api/ai/training/plan-suggestion"),
    "training_plan_confirmation": (
        "POST",
        "/api/ai/training/plan-confirmation",
    ),
    "supplement_information": ("POST", "/api/ai/supplements/info"),
    "inbody_analysis": ("POST", "/api/ai/inbody/analyze"),
    "inbody_confirmation": ("POST", "/api/ai/inbody/confirm"),
    "inbody_comparison": ("POST", "/api/ai/inbody/compare"),
    "video_analysis": ("POST", "/api/ai/video/analyze"),
    "video_confirmation": ("POST", "/api/ai/video/confirm"),
}


def _normalize_category(value: str | None) -> str | None:
    if value is None:
        return None
    clean = str(value).strip().lower()
    if not clean:
        return None
    return clean if clean in FAILURE_CATEGORIES else "other"


def _slug(value: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")
    return cleaned or "unknown"


@dataclass
class FeedbackEntry:
    feature: str
    helpful: bool | None
    failure_category: str | None = None
    comment_present: bool = False  # metadata only — text is not stored
    recorded_at: str = ""
    extra: dict = field(default_factory=dict)


class FeedbackSink:
    """Thread-safe bounded ring buffer with redacted review export."""

    def __init__(self, max_entries: int = _BUFFER_SIZE):
        self._buffer: deque[FeedbackEntry] = deque(maxlen=max_entries)
        self._lifetime = 0
        self._lock = threading.Lock()

    def reset(self) -> None:
        """Clear the buffer and lifetime counter (tests / dev only)."""
        with self._lock:
            self._buffer.clear()
            self._lifetime = 0

    def record(
        self,
        feature: str,
        helpful: bool | None = None,
        comment: str | None = None,
        failure_category: str | None = None,
        **extra,
    ) -> int:
        """Store one metadata-only feedback entry; returns buffer size."""
        meta_extra = {k: v for k, v in extra.items() if k != "comment"}
        category = _normalize_category(failure_category)
        with self._lock:
            self._lifetime += 1
            self._buffer.append(
                FeedbackEntry(
                    feature=feature,
                    helpful=helpful,
                    failure_category=category,
                    comment_present=bool(comment),
                    recorded_at=datetime.now(timezone.utc).isoformat(),
                    extra=meta_extra,
                )
            )
            size = len(self._buffer)
        # Metadata only, per spec §15: never the comment content.
        logger.info(
            "feedback feature=%s helpful=%s category=%s comment=%s stored=%d lifetime=%d",
            feature,
            helpful,
            category,
            bool(comment),
            size,
            self._lifetime,
        )
        return size

    def stats(self) -> dict:
        with self._lock:
            helpful = [e.helpful for e in self._buffer if e.helpful is not None]
            return {
                "stored": len(self._buffer),
                "lifetime_total": self._lifetime,
                "helpful_rate": (
                    round(sum(helpful) / len(helpful), 3) if helpful else None
                ),
            }

    def redacted_review(self, *, min_occurrences: int = 2) -> dict:
        """Return aggregate feedback review + recurring-failure candidates.

        Never includes comment text, user identifiers, or free-form user
        content. Only conservative metadata is aggregated; candidates are
        review hints for adding golden cases, not auto-generated assertions.
        """
        threshold = max(1, int(min_occurrences))
        with self._lock:
            entries = list(self._buffer)
            lifetime = self._lifetime

        by_feature: dict[str, dict] = {}
        candidate_counts: Counter[tuple[str, str]] = Counter()
        for entry in entries:
            row = by_feature.setdefault(
                entry.feature,
                {
                    "feature": entry.feature,
                    "total": 0,
                    "helpful": 0,
                    "unhelpful": 0,
                    "neutral": 0,
                    "comments_received": 0,
                    "failure_categories": {},
                },
            )
            row["total"] += 1
            if entry.helpful is True:
                row["helpful"] += 1
            elif entry.helpful is False:
                row["unhelpful"] += 1
            else:
                row["neutral"] += 1
            if entry.comment_present:
                row["comments_received"] += 1
            if entry.failure_category:
                cats = row["failure_categories"]
                cats[entry.failure_category] = cats.get(entry.failure_category, 0) + 1
            if entry.helpful is False or entry.failure_category:
                category = entry.failure_category or "unhelpful"
                candidate_counts[(entry.feature, category)] += 1

        feature_rows: list[dict] = []
        for feature in sorted(by_feature):
            row = by_feature[feature]
            judged = row["helpful"] + row["unhelpful"]
            row["helpful_rate"] = (
                round(row["helpful"] / judged, 3) if judged else None
            )
            feature_rows.append(row)

        candidates: list[dict] = []
        for (feature, category), occurrences in sorted(
            candidate_counts.items(),
            key=lambda item: (-item[1], item[0][0], item[0][1]),
        ):
            if occurrences < threshold:
                continue
            endpoint = _FEATURE_ENDPOINTS.get(feature)
            method = endpoint[0] if endpoint else None
            path = endpoint[1] if endpoint else None
            case_id_hint = f"feedback_{_slug(feature)}_{_slug(category)}"
            candidates.append(
                {
                    "case_id_hint": case_id_hint,
                    "feature": feature,
                    "failure_category": category,
                    "occurrences": occurrences,
                    "helpful_rate": next(
                        row["helpful_rate"]
                        for row in feature_rows
                        if row["feature"] == feature
                    ),
                    "suggested_method": method,
                    "suggested_path": path,
                    "status": "candidate",
                    "description": (
                        f"Recurring negative feedback for {feature} "
                        f"({category}): {occurrences} report(s). Create a "
                        "minimized golden case with hard-coded expectations "
                        f"for {path or 'this feature'} before release."
                    ),
                }
            )

        helpful_values = [
            e.helpful for e in entries if e.helpful is not None
        ]
        stats = {
            "stored": len(entries),
            "lifetime_total": lifetime,
            "helpful_rate": (
                round(sum(helpful_values) / len(helpful_values), 3)
                if helpful_values
                else None
            ),
            "feature_count": len(feature_rows),
            "candidate_count": len(candidates),
            "min_occurrences": threshold,
        }
        summary = (
            f"Reviewed {len(entries)} redacted feedback entr"
            f"{'y' if len(entries) == 1 else 'ies'}; "
            f"{len(candidates)} recurring failure candidate(s) require "
            "golden-case review."
        )
        return {
            "feature": "feedback_review",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "summary": summary,
            "redacted": True,
            "comment_text_stored": False,
            "stats": stats,
            "by_feature": feature_rows,
            "eval_candidates": candidates,
            "limitations": [
                "Feedback is metadata-only in a bounded in-process buffer; "
                "comment text is never stored, logged, or exported.",
                "Feedback resets when the service process restarts; route "
                "writes to FormaBackend when a feedback endpoint exists.",
                "Recurring-failure candidates are human-review hints only and "
                "contain no user text; add reviewed golden cases with "
                "hard-coded expectations (spec §16).",
            ],
        }


# Process-wide sink (single process in Phase 1; swap for a backend write
# when one exists).
sink = FeedbackSink()
