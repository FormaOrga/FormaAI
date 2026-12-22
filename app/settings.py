"""Application settings loaded from environment variables.

The service is provider-agnostic: it talks to an LLM through a small
adapter, and it never assumes any single vendor. Configure the active
provider with `AI_PROVIDER` and its credentials/endpoint via env vars or
a local `.env` file (see `.env.example`).
"""

from __future__ import annotations

from enum import Enum
from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class ProviderName(str, Enum):
    """Supported model providers.

    Add new vendors by implementing a `BaseProvider` (see app/providers).
    """

    OPENAI = "openai"
    OPENROUTER = "openrouter"
    GROQ = "groq"
    TOGETHER = "together"
    GEMINI = "gemini"
    MOCK = "mock"


class AIProviderSettings(BaseSettings):
    """Which model to call and over which transport."""

    model_config = SettingsConfigDict(env_prefix="AI_", env_file=".env", extra="ignore")

    provider: ProviderName = Field(default=ProviderName.MOCK)
    model: str = Field(default="gpt-4o-mini")
    base_url: str | None = Field(default=None)
    api_key: str | None = Field(default=None)
    temperature: float = Field(default=0.3)
    max_tokens: int = Field(default=1024)
    request_timeout: float = Field(default=30.0)
    max_retries: int = Field(default=2)
    # Set true when using an OpenAI-compatible vision-capable model.
    vision: bool = Field(default=False)


class FormaBackendSettings(BaseSettings):
    """How this service reaches the Forma ASP.NET Core backend."""

    model_config = SettingsConfigDict(env_prefix="FORMA_", env_file=".env", extra="ignore")

    # Base URL of the ASP.NET Core API, e.g. http://localhost:5106
    api_url: str = "http://localhost:5106"
    # Shared secret / service token used to call Forma on the user's behalf,
    # if such a channel exists. Empty means we forward the user's own JWT.
    service_token: str = ""
    request_timeout: float = Field(default=10.0)
    # DEV/DEMO ONLY: when the backend has no GET /api/workouts yet (KI-06),
    # seed clearly-labelled PREVIEW workout history (app/workouts.py) so
    # workout review and chat's workout scope can be shown end-to-end.
    # The data is synthetic — never enable this in a deployed environment.
    dev_sample_workouts: bool = Field(default=False)
    # Same idea for progress insights (app/progress.py): synthetic body
    # measurements behind FORMA_DEV_SAMPLE_PROGRESS=true. Dev/demo only.
    dev_sample_progress: bool = Field(default=False)
    # DEV/DEMO ONLY: umbrella stub for missing FormaBackend endpoints so the
    # app flow can be exercised end-to-end before the backend ships. Enables
    # in-memory simulated writes at /api/ai/dev/backend/* (InBody save/list/
    # delete, training-plan apply) and clearly labelled preview reads.
    # Process-local, no image bytes stored, resets on restart; never enable
    # in a deployed environment.
    dev_mock_backend: bool = Field(default=False)


class AuthSettings(BaseSettings):
    """JWT validation settings, mirroring the Forma backend's JwtSettings."""

    model_config = SettingsConfigDict(env_prefix="AUTH_", env_file=".env", extra="ignore")

    secret: str = ""
    issuer: str = "FormaApi"
    audience: str = "FormaClient"
    # Claims that carry the identity. The backend uses `sub` and
    # ClaimTypes.NameIdentifier (http://schemas.xmlsoap.org/ws/2005/05/identity/claims/nameidentifier).
    name_identifier_claim: str = (
        "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/nameidentifier"
    )
    # When True the service requires a valid Forma JWT on every request.
    # Set False only for local development with a mock backend.
    enforce_jwt: bool = Field(default=True)


class SafetySettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SAFETY_", env_file=".env", extra="ignore")

    # Rough hard cap on tokens the service may spend per single request.
    max_tokens_per_request: int = 4096
    # Enable refusal/redirect detection and safety post-processing.
    enabled: bool = Field(default=True)


@lru_cache
def get_settings() -> AIProviderSettings:
    return AIProviderSettings()


@lru_cache
def get_forma_settings() -> FormaBackendSettings:
    return FormaBackendSettings()


@lru_cache
def get_auth_settings() -> AuthSettings:
    return AuthSettings()


@lru_cache
def get_safety_settings() -> SafetySettings:
    return SafetySettings()
