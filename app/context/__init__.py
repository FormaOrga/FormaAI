from pathlib import Path
import json
from typing import Any


def load_catalogue_seed() -> list[dict[str, Any]]:
    # Loads local seed exercises so development and tests work before live backend read endpoints exist.
    seed_path = Path(__file__).resolve().parent.parent / "data" / "catalogue_seed.json"
    if not seed_path.exists():
        return []
    return json.loads(seed_path.read_text(encoding="utf-8"))


def build_agent_context(
    user_id: str | None = None,
    backend_context: dict[str, Any] | None = None,
    include_catalogue_seed: bool = True,
) -> dict[str, Any]:
    # Combines explicit backend/caller context with optional local seed fallback without inventing user data.
    context: dict[str, Any] = {
        "user_id": user_id,
        "backend_provided": bool(backend_context),
        "user_state": backend_context or {},
    }
    if include_catalogue_seed:
        context["catalogue_seed"] = load_catalogue_seed()
    return context
