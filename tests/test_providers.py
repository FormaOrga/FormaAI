"""Provider adapter unit tests (offline)."""

from __future__ import annotations

import asyncio

from app.providers.base import ImageInput, ProviderRequest
from app.providers.openai_compatible import (
    OpenAICompatibleProvider,
    _normalized_prompt_tokens,
)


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


class _FakeResponse:
    def __init__(self, payload: dict):
        self.status_code = 200
        self._payload = payload
        self.text = ""

    def json(self) -> dict:
        return self._payload


def _patch_httpx(monkeypatch, module, response_payload: dict):
    calls = []

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, **kwargs):
            calls.append((url, kwargs))
            return _FakeResponse(response_payload)

    monkeypatch.setattr(module.httpx, "AsyncClient", FakeClient)
    return calls


def test_gemini_sends_inline_image_data(monkeypatch):
    import app.providers.gemini as gemini_module

    calls = _patch_httpx(
        monkeypatch,
        gemini_module,
        {
            "candidates": [
                {"content": {"parts": [{"text": '{"summary":"ok","fields":[]}'}]}}
            ],
            "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5},
        },
    )
    provider = gemini_module.GeminiProvider(api_key="test-key")
    res = asyncio.run(
        provider.complete(
            ProviderRequest(
                system="sys",
                messages=[{"role": "user", "content": "extract"}],
                images=[
                    ImageInput(mime_type="image/png", data_base64="QUJD")
                ],
            ),
            model="gemini-2.5-flash",
            temperature=0.2,
        )
    )
    assert res.text.startswith("{")
    body = calls[0][1]["json"]
    parts = body["contents"][-1]["parts"]
    assert parts[0] == {"text": "extract"}
    assert parts[1]["inlineData"] == {
        "mimeType": "image/png",
        "data": "QUJD",
    }


def test_openai_compatible_sends_image_url_when_vision_enabled(monkeypatch):
    import app.providers.openai_compatible as oc_module

    calls = _patch_httpx(
        monkeypatch,
        oc_module,
        {
            "choices": [{"message": {"content": "{}"}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        },
    )
    provider = OpenAICompatibleProvider(
        api_key="test-key",
        base_url="https://example.invalid/v1",
        supports_vision=True,
    )
    asyncio.run(
        provider.complete(
            ProviderRequest(
                system="sys",
                messages=[{"role": "user", "content": "extract"}],
                images=[
                    ImageInput(mime_type="image/png", data_base64="QUJD")
                ],
            ),
            model="vision-model",
            temperature=0.2,
        )
    )
    messages = calls[0][1]["json"]["messages"]
    user_content = messages[-1]["content"]
    assert user_content[0] == {"type": "text", "text": "extract"}
    assert user_content[1]["image_url"]["url"] == "data:image/png;base64,QUJD"
