"""Model provider adapters (spec §12.4 — Model Provider Adapter).

Rules:
- Domain code never talks to a vendor directly; it calls `Provider.complete()`.
- Switching provider/model is a configuration change, not a code change.
- Each adapter isolates SDK/request shapes and reports usage (tokens,
  latency) so the service can track cost (spec §15).
- `MockProvider` is the safe default: it lets local development and the
  test suite run with **no API key and no network access**.
"""

from __future__ import annotations

import abc
import json
import time
from typing import Any

from pydantic import BaseModel, Field

from app.utils.logging import get_logger

logger = get_logger(__name__)


class ImageInput(BaseModel):
    """Inline image bytes for vision-capable providers (never logged)."""

    mime_type: str
    data_base64: str


class VideoInput(BaseModel):
    """Inline video bytes for video-capable providers (never logged)."""

    mime_type: str
    data_base64: str


class ProviderRequest(BaseModel):
    system: str
    messages: list[dict[str, str]]  # [{"role": "user"|"assistant", "content": ...}]
    # Optional JSON schema the provider should return (structured output).
    response_schema: dict[str, Any] | None = None
    # Optional inline images attached to the final user turn (vision).
    images: list[ImageInput] = Field(default_factory=list)
    # Optional inline video attached to the final user turn (spec §11
    # movement analysis). Providers without video support ignore this — the
    # orchestrator gates on `BaseProvider.supports_video` first.
    videos: list[VideoInput] = Field(default_factory=list)


class ProviderResponse(BaseModel):
    text: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: int = 0
    model: str | None = None


class ProviderError(RuntimeError):
    """Raised when a model call ultimately fails (timeout, HTTP error)."""

    def __init__(self, message: str, *, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class BaseProvider(abc.ABC):
    """Interface every provider adapter implements."""

    name: str = "base"
    supports_vision: bool = False
    # Video input support (spec §11 movement analysis). Distinct from vision:
    # only providers that actually accept video attachments opt in, so the
    # orchestrator can degrade to `pose_unavailable` with zero surprise.
    supports_video: bool = False

    def __init__(self, api_key: str | None, base_url: str | None = None):
        self.api_key = api_key
        self.base_url = (base_url or "").rstrip("/")

    @abc.abstractmethod
    async def complete(self, req: ProviderRequest, *, model: str, temperature: float) -> ProviderResponse: ...

    def healthy(self) -> bool:
        return True


# --------------------------------------------------------------------------
# Mock provider (development / tests / offline)
# --------------------------------------------------------------------------


class MockProvider(BaseProvider):
    """Returns deterministic, schema-aware canned answers.

    Never calls the network. Useful for: local dev without keys, unit
    tests, and exercising end-to-end flows of the orchestrator.
    """

    name = "mock"

    async def complete(self, req: ProviderRequest, *, model: str, temperature: float) -> ProviderResponse:
        start = time.perf_counter()
        last = req.messages[-1]["content"] if req.messages else ""
        if req.response_schema is not None:
            # Return a minimal valid object for the expected shape.
            text = json.dumps(self._minimal_for_schema(req.response_schema))
        else:
            text = (
                "[mock] This is a canned response. Configure a real provider "
                "(e.g. AI_PROVIDER=gemini with a free API key) to get actual "
                f"answers. You asked: {last[:120]!r}"
            )
        return ProviderResponse(
            text=text,
            model=f"{self.name}/{model}",
            latency_ms=int((time.perf_counter() - start) * 1000),
        )

    @staticmethod
    def _minimal_for_schema(schema: dict[str, Any]) -> dict[str, Any]:
        """Build a bare-bones object matching a JSON schema (top level only)."""
        out: dict[str, Any] = {}
        props = (schema.get("properties") or {}) if isinstance(schema, dict) else {}
        for key, prop in props.items():
            if not isinstance(prop, dict):
                continue
            ptype = prop.get("type", "string")
            if ptype == "array":
                out[key] = prop.get("default", [])
            elif ptype == "boolean":
                out[key] = prop.get("default", False)
            elif ptype in ("integer", "number"):
                out[key] = prop.get("default", 0)
            else:
                out[key] = prop.get("default") or f"mock-{key}"
        return out
