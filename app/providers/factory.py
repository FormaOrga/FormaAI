"""Provider factory — the only place that knows *which* adapter to build."""

from __future__ import annotations

from functools import lru_cache

from app.providers.base import BaseProvider, MockProvider
from app.providers.gemini import GeminiProvider
from app.providers.openai_compatible import OpenAICompatibleProvider
from app.settings import ProviderName, get_settings

# Default endpoints per provider (overridable via AI_BASE_URL).
DEFAULT_BASE_URLS = {
    ProviderName.OPENAI: "https://api.openai.com/v1",
    ProviderName.OPENROUTER: "https://openrouter.ai/api/v1",
    ProviderName.GROQ: "https://api.groq.com/openai/v1",
    ProviderName.TOGETHER: "https://api.together.xyz/v1",
}

# Sane free-tier defaults; override with AI_MODEL.
DEFAULT_MODELS = {
    ProviderName.OPENAI: "gpt-4o-mini",
    ProviderName.OPENROUTER: "meta-llama/llama-3.3-70b-instruct",
    ProviderName.GROQ: "llama-3.3-70b-versatile",
    ProviderName.TOGETHER: "meta-llama/Llama-3.3-70B-Instruct-Turbo",
    ProviderName.GEMINI: "gemini-2.5-flash",
    ProviderName.MOCK: "mock-1",
}


@lru_cache
def build_provider() -> tuple[BaseProvider, str]:
    """Returns (provider, default_model_name)."""
    cfg = get_settings()
    default_model = DEFAULT_MODELS.get(cfg.provider, "gpt-4o-mini")
    model = cfg.model or default_model

    if cfg.provider is ProviderName.MOCK:
        return MockProvider(api_key=None), model
    if cfg.provider is ProviderName.GEMINI:
        return (
            GeminiProvider(
                api_key=cfg.api_key,
                base_url=cfg.base_url,
                timeout=cfg.request_timeout,
                max_retries=cfg.max_retries,
            ),
            model,
        )
    return (
        OpenAICompatibleProvider(
            api_key=cfg.api_key,
            base_url=cfg.base_url or DEFAULT_BASE_URLS.get(cfg.provider),
            timeout=cfg.request_timeout,
            max_retries=cfg.max_retries,
            supports_vision=cfg.vision,
        ),
        model,
    )
