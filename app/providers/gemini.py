"""Native Google Gemini provider (REST, no SDK dependency).

Why Gemini: it is the strongest *free* tier available at launch —
generous requests-per-minute, and the only free option with **vision**,
which Phase 3 (InBody report extraction) will need.

Endpoint (stable v1beta):
    POST https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent

Free-tier models are typically `gemini-2.5-flash` / `gemini-2.5-flash-lite`;
override with `AI_MODEL`. Keys come from https://aistudio.google.com/apikey
(there is a free quota — no billing account required).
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

DEFAULT_BASE = "https://generativelanguage.googleapis.com/v1beta"


class GeminiProvider(BaseProvider):
    """Gemini native API adapter (text + inline image/video parts).

    Gemini's ``inlineData`` part accepts video mime types (``video/mp4``,
    ``video/webm``) — the same mechanism used for images, so Phase 4
    movement analysis attaches the clip as an extra inline part.
    """

    name = "gemini"
    supports_vision = True
    supports_video = True

    def __init__(
        self,
        api_key: str | None,
        base_url: str | None = None,
        timeout: float = 60.0,
        max_retries: int = 2,
    ):
        super().__init__(api_key=api_key, base_url=base_url or DEFAULT_BASE)
        self.timeout = timeout
        self.max_retries = max_retries

    async def complete(
        self,
        req: ProviderRequest,
        *,
        model: str,
        temperature: float,
    ) -> ProviderResponse:
        if not self.api_key:
            raise ProviderError("GEMINI_API_KEY (AI_API_KEY) is not set")

        url = f"{self.base_url}/models/{model}:generateContent"

        contents = [
            {
                "role": "model" if m["role"] == "assistant" else "user",
                "parts": [{"text": "\n\n".join(
                    [m["content"]] if m["role"] != "system" else [req.system, m["content"]]
                )}],
            }
            for m in req.messages
        ]
        # Prepend a real system instruction (Gemini-native field).
        if (req.images or req.videos) and contents:
            for image in req.images:
                contents[-1]["parts"].append(
                    {
                        "inlineData": {
                            "mimeType": image.mime_type,
                            "data": image.data_base64,
                        }
                    }
                )
            for video in req.videos:
                contents[-1]["parts"].append(
                    {
                        "inlineData": {
                            "mimeType": video.mime_type,
                            "data": video.data_base64,
                        }
                    }
                )
        if req.system:
            generation_config: dict = {
                "temperature": temperature,
            }
            body: dict = {
                "contents": contents,
                "systemInstruction": {"parts": [{"text": req.system}]},
                "generationConfig": generation_config,
            }
            if req.response_schema is not None:
                generation_config["responseMimeType"] = "application/json"
                generation_config["responseSchema"] = req.response_schema
        else:
            body = {"contents": contents}

        params = {"key": self.api_key}

        last_err: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    resp = await client.post(url, json=body, params=params)
                    if resp.status_code in (429, 500, 502, 503, 504):
                        last_err = ProviderError(
                            f"gemini returned {resp.status_code}", status_code=resp.status_code
                        )
                        await asyncio.sleep(2 * (attempt + 1))
                        continue
                    if resp.status_code != 200:
                        raise ProviderError(
                            f"gemini returned {resp.status_code}: "
                            f"{resp.text[:300]}",
                            status_code=resp.status_code,
                        )
                    data = resp.json()
                    part = data["candidates"][0]["content"]["parts"][0]["text"]
                    usage = data.get("usageMetadata") or {}
                    return ProviderResponse(
                        text=part,
                        input_tokens=usage.get("promptTokenCount"),
                        output_tokens=usage.get("candidatesTokenCount"),
                        model=model,
                    )
            except (httpx.TimeoutException, httpx.HTTPError) as exc:
                last_err = ProviderError(f"gemini call failed: {exc}")
                await asyncio.sleep(2 * (attempt + 1))

        raise ProviderError(str(last_err)) from last_err
