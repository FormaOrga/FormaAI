"""Feedback sink + redacted eval-review loop tests (offline)."""

from __future__ import annotations

from app.feedback import FAILURE_CATEGORIES, FeedbackSink


def _seed_negative(sink: FeedbackSink, count: int = 2, *, feature: str = "chat"):
    for i in range(count):
        sink.record(
            feature=feature,
            helpful=False,
            comment=f"private user comment {i}",
            failure_category="accuracy",
        )


def test_feedback_sink_aggregates_without_storing_comment_text():
    sink = FeedbackSink()
    _seed_negative(sink, 2)
    sink.record(feature="chat", helpful=True)
    sink.record(feature="supplement_information", helpful=None)

    review = sink.redacted_review(min_occurrences=2)
    assert review["feature"] == "feedback_review"
    assert review["redacted"] is True
    assert review["comment_text_stored"] is False
    assert review["stats"] == {
        "stored": 4,
        "lifetime_total": 4,
        "helpful_rate": 0.333,
        "feature_count": 2,
        "candidate_count": 1,
        "min_occurrences": 2,
    }

    chat = next(row for row in review["by_feature"] if row["feature"] == "chat")
    assert chat["total"] == 3
    assert chat["helpful"] == 1
    assert chat["unhelpful"] == 2
    assert chat["neutral"] == 0
    assert chat["comments_received"] == 2
    assert chat["helpful_rate"] == 0.333
    assert chat["failure_categories"] == {"accuracy": 2}

    candidate = review["eval_candidates"][0]
    assert candidate["case_id_hint"] == "feedback_chat_accuracy"
    assert candidate["occurrences"] == 2
    assert candidate["suggested_method"] == "POST"
    assert candidate["suggested_path"] == "/api/ai/chat"
    assert candidate["status"] == "candidate"

    # Comment text never appears anywhere in the export.
    rendered = str(review)
    assert "private user comment" not in rendered
    assert "comment_text_present" not in rendered


def test_feedback_min_occurrences_threshold_filters_candidates():
    sink = FeedbackSink()
    _seed_negative(sink, 2)
    assert sink.redacted_review(min_occurrences=3)["eval_candidates"] == []
    assert len(sink.redacted_review(min_occurrences=2)["eval_candidates"]) == 1


def test_feedback_unknown_category_is_normalized_to_other():
    sink = FeedbackSink()
    sink.record(feature="chat", helpful=False, failure_category="Not A Category")
    row = sink.redacted_review()["by_feature"][0]
    assert row["failure_categories"] == {"other": 1}
    assert "other" in FAILURE_CATEGORIES


def test_feedback_bounded_ring_buffer_tracks_lifetime_total():
    sink = FeedbackSink(max_entries=3)
    for _ in range(5):
        sink.record(feature="chat", helpful=True)
    review = sink.redacted_review()
    assert review["stats"]["stored"] == 3
    assert review["stats"]["lifetime_total"] == 5


def test_feedback_review_endpoint_returns_redacted_candidates(client):
    secret = "SECRET do not export this comment"
    for _ in range(2):
        r = client.post(
            "/api/ai/feedback",
            json={
                "feature": "nutrition_insights",
                "helpful": False,
                "failure_category": "missing_data",
                "comment": secret,
            },
        )
        assert r.status_code == 200

    r = client.get("/api/ai/feedback/review?min_occurrences=2")
    assert r.status_code == 200
    body = r.json()
    assert body["feature"] == "feedback_review"
    assert body["redacted"] is True
    assert body["comment_text_stored"] is False
    assert body["stats"]["stored"] == 2
    assert body["stats"]["candidate_count"] == 1
    candidate = body["eval_candidates"][0]
    assert candidate["case_id_hint"] == "feedback_nutrition_insights_missing_data"
    assert candidate["suggested_path"] == "/api/ai/insights/nutrition"
    assert secret not in r.text
    assert any("comment text is never stored" in note for note in body["limitations"])


def test_feedback_review_endpoint_empty_is_honest(client):
    r = client.get("/api/ai/feedback/review")
    assert r.status_code == 200
    body = r.json()
    assert body["stats"]["stored"] == 0
    assert body["stats"]["helpful_rate"] is None
    assert body["eval_candidates"] == []
    assert body["summary"]


def test_feedback_review_endpoint_validates_min_occurrences(client):
    assert client.get("/api/ai/feedback/review?min_occurrences=0").status_code == 422
    assert client.get("/api/ai/feedback/review?min_occurrences=51").status_code == 422


def test_feedback_review_unknown_feature_has_no_path_hint(client):
    for _ in range(2):
        client.post(
            "/api/ai/feedback",
            json={"feature": "unmapped_feature", "helpful": False},
        )
    body = client.get("/api/ai/feedback/review").json()
    candidate = body["eval_candidates"][0]
    assert candidate["case_id_hint"] == "feedback_unmapped_feature_unhelpful"
    assert candidate["suggested_method"] is None
    assert candidate["suggested_path"] is None
