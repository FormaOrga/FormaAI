"""OpenAI-compatible chat provider.

Works with any `/v1/chat/completions` endpoint: OpenAI, OpenRouter, Groq,
Cerebras, Together, self-hosted vLLM/Ollama, etc. Free-tier friendly:
Groq and Cerebras have generous free quotas, OpenRouter has free models.
"""

from __future__ import annotations

import asyncio

import httpx

from app.providers.base import (
    BaseProvider,
    ProviderError,
    ProviderRequest,
    ProviderResponse,
)
from app.utils.logging import get_logger

logger = get_logger(__name__)


def _normalized_prompt_tokens(usage: dict, base_url: str) -> int | None:
    """Extract prompt token usage, correcting a Groq cache double-count.

    Groq's gpt-oss endpoints have been observed to report a cache-hit prompt
    as ``prompt_tokens = actual + cached_tokens`` (e.g. 4614 with
    ``cached_tokens=2304`` for a ~2310-token prompt), which inflates the
    spend-budget check. OpenAI-compatible providers normally include cached
    tokens inside ``prompt_tokens`` already, so only normalize for Groq.
    """
    raw = usage.get("prompt_tokens")
    if not isinstance(raw, int) or isinstance(raw, bool):
        return None
    if "groq.com" in base_url.lower():
        details = usage.get("prompt_tokens_details")
        cached = details.get("cached_tokens") if isinstance(details, dict) else None
        if isinstance(cached, int) and not isinstance(cached, bool) and cached > 0:
            return max(0, raw - cached)
    return raw


class OpenAICompatibleProvider(BaseProvider):
    """Chat-completions adapter (OpenAI, OpenRouter, Groq, Cerebras, Together).

    Video: ``/v1/chat/completions`` has no portable inline-video part type
    (the OpenAI spec only defines text/image/audio inputs), so this adapter
    never attaches video and stays on ``supports_video = False``. The
    orchestrator degrades movement analysis to ``pose_unavailable`` before
    calling here; if a video ever reaches ``complete()`` anyway (e.g. a
    hand-built adapter request), it fails loudly instead of letting the
    model answer as if it had seen a clip it never received.
    """

    name = "openai-compatible"

    def __init__(
        self,
        api_key: str | None,
        base_url: str | None = None,
        timeout: float = 30.0,
        max_retries: int = 2,
        supports_vision: bool = False,
    ):
        super().__init__(api_key, base_url or "https://api.openai.com/v1")
        self.timeout = timeout
        self.max_retries = max_retries
        self.supports_vision = supports_vision

    async def complete(
        self,
        req: ProviderRequest,
        *,
        model: str,
        temperature: float,
    ) -> ProviderResponse:
        url = f"{self.base_url}/chat/completions"
        if req.videos:
            raise ProviderError(
                "This OpenAI-compatible adapter cannot attach video inputs; "
                "configure a video-capable provider for movement analysis."
            )
        messages: list[dict] = [
            {"role": "system", "content": req.system}
        ] + [dict(m) for m in req.messages]
        if req.images:
            for message in reversed(messages):
                if message.get("role") != "user":
                    continue
                text = str(message.get("content") or "")
                parts: list[dict] = [{"type": "text", "text": text}]
                for image in req.images:
                    parts.append(
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": (
                                    f"data:{image.mime_type};base64,"
                                    f"{image.data_base64}"
                                )
                            },
                        }
                    )
                message["content"] = parts
                break
        payload: dict = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
        }
        if req.response_schema is not None:
            # `json_object` is the portable structured-output mode (Groq,
            # OpenRouter, OpenAI, most vLLM deployments); the stricter
            # `json_schema` variant is rejected by several vendors.
            # The schema itself lives in the prompt (already enforced text),
            # and app.orchestrator post-parses with a tolerant parser.
            payload["response_format"] = {"type": "json_object"}

        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        last_err: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    resp = await client.post(url, json=payload, headers=headers)
                    if resp.status_code in (408, 429, 500, 502, 503):
                        last_err = ProviderError(
                            f"provider returned {resp.status_code}", status_code=resp.status_code
                        )
                        await asyncio.sleep(1.5 * (attempt + 1))
                        continue
                    if resp.status_code >= 400:
                        # Surface the provider's error body; bare
                        # raise_for_status logs no clue about *why*.
                        detail = resp.text[:300]
                        raise ProviderError(
                            f"provider returned {resp.status_code}: {detail}"
                        )
                    data = resp.json()
                    choice = data["choices"][0]["message"]["content"]
                    usage = data.get("usage") or {}
                    return ProviderResponse(
                        text=choice,
                        input_tokens=_normalized_prompt_tokens(usage, self.base_url),
                        output_tokens=usage.get("completion_tokens"),
                        model=model,
                        latency_ms=0,  # filled by caller via timing wrapper
                    )
            except (httpx.TimeoutException, httpx.HTTPError) as exc:
                last_err = ProviderError(f"provider call failed: {exc}")
                await asyncio.sleep(1.5 * (attempt + 1))

        logger.error("openai-compatible provider failed after retries: %s", last_err)
        raise ProviderError(str(last_err)) from last_err
