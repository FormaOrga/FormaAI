"""Authn/authz helpers.

Forma's Flutter app authenticates against the ASP.NET Core backend and
receives an HS256 JWT whose claims include `sub` and
ClaimTypes.NameIdentifier, both equal to the user Guid (Forma.md §6.1).

This service supports two integration modes so we can start before the
backend exposes AI endpoints:

1. ``jwt`` (default, spec-compliant): the user's Forma Bearer token is
   validated here (same secret/issuer/audience) and the user id is read
   from the claims. Nothing is trusted from the body.

2. ``proxy`` (when the .NET backend later calls us server-to-server):
   the backend re-issues a short-lived internal token that the app layer
   trusts. The same JWT verification is used, but the issuer is allowed
   to differ (``AUTH_PROXY_ISSUER``).

For local-only development, set ``AUTH_ENFORCE_JWT=false``.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Annotated

import jwt
from fastapi import Header

from app.settings import AuthSettings, get_auth_settings

_TOKEN_PREFIX = "Bearer "


class AuthenticationError(Exception):
    def __init__(self, message: str = "Invalid or expired token"):
        super().__init__(message)


@dataclass(frozen=True)
class Identity:
    user_id: str
    email: str | None
    token: str  # original bearer token, forwarded to the Forma backend


def verify_bearer_token(token: str) -> Identity:
    """Validate a Forma-issued JWT and extract the user identity."""
    settings: AuthSettings = get_auth_settings()
    if not token.startswith(_TOKEN_PREFIX):
        raise AuthenticationError("Authorization header must use the Bearer scheme")
    raw = token[len(_TOKEN_PREFIX):].strip()
    if not raw:
        raise AuthenticationError("Missing bearer token")

    if not settings.secret:
        raise AuthenticationError("Server is not configured with AUTH_SECRET")

    try:
        payload = jwt.decode(
            raw,
            settings.secret,
            algorithms=["HS256"],
            issuer=settings.issuer,
            audience=settings.audience,
            options={"require": ["exp", "sub"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthenticationError("Token has expired") from exc
    except jwt.InvalidTokenError as exc:
        raise AuthenticationError("Token is invalid") from exc

    user_id = payload.get("sub") or payload.get(settings.name_identifier_claim)
    if not user_id or not isinstance(user_id, str):
        raise AuthenticationError("Token is missing a subject claim")

    return Identity(user_id=str(user_id), email=payload.get("email"), token=token)


def get_identity(
    auth: Annotated[str | None, Header(alias="Authorization")] = None,
) -> Identity | None:
    """FastAPI dependency: identity from the Authorization header,
    None when JWT enforcement is off (development mode)."""
    if not auth:
        settings = get_auth_settings()
        if settings.enforce_jwt:
            raise AuthenticationError("Missing Authorization header")
        return None
    if not get_auth_settings().enforce_jwt:
        return None
    return verify_bearer_token(auth)


def dev_user_id() -> str:
    """Fallback identity for AUTH_ENFORCE_JWT=false (dev only)."""
    return os.environ.get("FORMA_DEV_USER_ID", "00000000-0000-0000-0000-000000000001")
