"""Forma AI service — FastAPI application factory.

Run locally:
    uvicorn app.main:app --port 8111
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app import __version__
from app.api import router as ai_router
from app.auth import AuthenticationError
from app.utils.logging import get_logger

logger = get_logger(__name__)


def create_app() -> FastAPI:
    app = FastAPI(
        title="Forma AI",
        version=__version__,
        description=(
            "AI layer for the Forma fitness application: grounded assistant, "
            "exercise comparison, deterministic insights, optional coaching "
            "check-ins, and user-confirmed proposals. See docs/spec.md for "
            "the product & technical specification."
        ),
    )

    @app.exception_handler(AuthenticationError)
    async def _auth_handler(_: Request, exc: AuthenticationError) -> JSONResponse:
        return JSONResponse(status_code=401, content={"code": "auth_failed", "message": str(exc)})

    app.include_router(ai_router)

    @app.get("/")
    async def root() -> dict:
        return {
            "service": "Forma AI",
            "version": __version__,
            "docs": "/docs",
            "spec": "docs/spec.md",
        }

    return app


app = create_app()
