"""Provider adapter unit tests (offline)."""

from __future__ import annotations

from app.providers.openai_compatible import _normalized_prompt_tokens


def test_groq_cached_prompt_tokens_are_not_double_counted():
    usage = {
        "prompt_tokens": 4614,
        "completion_tokens": 479,
        "prompt_tokens_details": {"cached_tokens": 2304},
    }
    assert _normalized_prompt_tokens(usage, "https://api.groq.com/openai/v1") == 2310


def test_groq_uncached_usage_is_unchanged():
    usage = {"prompt_tokens": 2310, "completion_tokens": 457}
    assert _normalized_prompt_tokens(usage, "https://api.groq.com/openai/v1") == 2310


def test_non_groq_openai_usage_keeps_standard_cached_semantics():
    usage = {
        "prompt_tokens": 4614,
        "completion_tokens": 479,
        "prompt_tokens_details": {"cached_tokens": 2304},
    }
    assert _normalized_prompt_tokens(usage, "https://api.openai.com/v1") == 4614


def test_missing_prompt_tokens_returns_none():
    assert _normalized_prompt_tokens({}, "https://api.groq.com/openai/v1") is None
    assert (
        _normalized_prompt_tokens(
            {"prompt_tokens": True}, "https://api.groq.com/openai/v1"
        )
        is None
    )
