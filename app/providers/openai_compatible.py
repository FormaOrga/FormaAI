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


class OpenAICompatibleProvider(BaseProvider):
    name = "openai-compatible"

    def __init__(
        self,
        api_key: str | None,
        base_url: str | None = None,
        timeout: float = 30.0,
        max_retries: int = 2,
    ):
        super().__init__(api_key, base_url or "https://api.openai.com/v1")
        self.timeout = timeout
        self.max_retries = max_retries

    async def complete(
        self,
        req: ProviderRequest,
        *,
        model: str,
        temperature: float,
    ) -> ProviderResponse:
        url = f"{self.base_url}/chat/completions"
        payload: dict = {
            "model": model,
            "messages": [{"role": "system", "content": req.system}]
            + req.messages,
            "temperature": temperature,
        }
        if req.response_schema is not None:
            payload["response_format"] = {"type": "json_schema", "json_schema": req.response_schema}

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
                    resp.raise_for_status()
                    data = resp.json()
                    choice = data["choices"][0]["message"]["content"]
                    usage = data.get("usage") or {}
                    return ProviderResponse(
                        text=choice,
                        input_tokens=usage.get("prompt_tokens"),
                        output_tokens=usage.get("completion_tokens"),
                        model=model,
                        latency_ms=0,  # filled by caller via timing wrapper
                    )
            except (httpx.TimeoutException, httpx.HTTPError) as exc:
                last_err = ProviderError(f"provider call failed: {exc}")
                await asyncio.sleep(1.5 * (attempt + 1))

        logger.error("openai-compatible provider failed after retries: %s", last_err)
        raise ProviderError(str(last_err)) from last_err
