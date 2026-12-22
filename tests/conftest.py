"""Shared test fixtures.

Everything here must work OFFLINE: mock provider, no network access to the
Forma backend, no API keys. This mirrors how CI runs the suite.
"""

from __future__ import annotations

import os
from typing import Iterator

import pytest
from fastapi.testclient import TestClient

from app import settings as settings_module
from app.dev_backend import reset_simulated_backend
from app.feedback import sink as feedback_sink


@pytest.fixture()
def env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Reset settings caches and force a known-offline configuration."""
    monkeypatch.setenv("AI_PROVIDER", "mock")
    monkeypatch.setenv("AUTH_ENFORCE_JWT", "false")
    monkeypatch.setenv("AUTH_SECRET", "")
    monkeypatch.setenv("FORMA_API_URL", "http://backend.invalid")
    monkeypatch.setenv("FORMA_DEV_SAMPLE_WORKOUTS", "false")
    monkeypatch.setenv("FORMA_DEV_SAMPLE_PROGRESS", "false")
    monkeypatch.setenv("FORMA_DEV_MOCK_BACKEND", "false")
    feedback_sink.reset()
    reset_simulated_backend()
    for fn in (
        settings_module.get_settings,
        settings_module.get_forma_settings,
        settings_module.get_auth_settings,
        settings_module.get_safety_settings,
    ):
        fn.cache_clear()
    yield
    feedback_sink.reset()
    reset_simulated_backend()
    for fn in (
        settings_module.get_settings,
        settings_module.get_forma_settings,
        settings_module.get_auth_settings,
        settings_module.get_safety_settings,
    ):
        fn.cache_clear()


@pytest.fixture()
def client(env) -> TestClient:
    from app.main import create_app

    return TestClient(create_app())


def make_token(secret: str = "test-secret", user_id: str = "11111111-1111-1111-1111-111111111111") -> str:
    """Mint a Forma-shaped HS256 token (claims mirror JwtTokenGenerator)."""
    import jwt as pyjwt
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "email": "tester@forma.app",
        "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/nameidentifier": user_id,
        "iss": "FormaApi",
        "aud": "FormaClient",
        "nbf": now,
        "exp": now + timedelta(hours=1),
    }
    return "Bearer " + pyjwt.encode(payload, secret, algorithm="HS256")
