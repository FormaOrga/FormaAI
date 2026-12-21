"""Bounded, in-process feedback sink (spec Phase 1 — "and feedback").

Phase 1 rule: the service never *persists* user data at rest. Feedback is
kept in a bounded in-memory ring buffer, logged with metadata only
(feature, helpful — never the comment text, never the user), and reported
in `/health` so the eval loop (Phase 2, spec §17) has something to run on
without a new storage dependency. If feedback volume outgrows the buffer,
oldest entries are dropped (a counter keeps the lifetime total).

If/when the backend ships a feedback endpoint, this module is the single
place to route writes there — the public shape stays the same.
"""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, field

from app.utils.logging import get_logger

logger = get_logger(__name__)

_BUFFER_SIZE = 200


@dataclass
class FeedbackEntry:
    feature: str
    helpful: bool | None
    comment_present: bool = False  # metadata only — text is not stored
    extra: dict = field(default_factory=dict)


class FeedbackSink:
    """Thread-safe bounded ring buffer with a lifetime counter."""

    def __init__(self, max_entries: int = _BUFFER_SIZE):
        self._buffer: deque[FeedbackEntry] = deque(maxlen=max_entries)
        self._lifetime = 0
        self._lock = threading.Lock()

    def record(
        self,
        feature: str,
        helpful: bool | None = None,
        comment: str | None = None,
        **extra,
    ) -> int:
        """Store one feedback entry; returns the stored-buffer size."""
        meta_extra = {k: v for k, v in extra.items() if k != "comment"}
        with self._lock:
            self._lifetime += 1
            self._buffer.append(
                FeedbackEntry(
                    feature=feature,
                    helpful=helpful,
                    comment_present=bool(comment),
                    extra=meta_extra,
                )
            )
            size = len(self._buffer)
        # Metadata only, per spec §15: never the comment content.
        logger.info(
            "feedback feature=%s helpful=%s comment=%s stored=%d lifetime=%d",
            feature,
            helpful,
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


# Process-wide sink (single process in Phase 1; swap for a backend write
# when one exists).
sink = FeedbackSink()
