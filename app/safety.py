"""Safety & policy layer (spec §12.6 — do NOT rely on prompts alone).

Runs around every model call:
1. Pre-check on the *user* message for danger signals (pain, dizziness,
   fainting, disordered-eating language) → force
   ``requires_professional_help`` on the response.
2. Post-check on the *model* answer for overreaching claims (diagnosis,
   prescription, guarantees) → downgrade them to neutral language.
3. Cost guard: token budget per request.

Keep the keyword lists conservative: these complement (never replace) the
prompt's safety instructions, and final release decisions need the review
step from spec §16.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.settings import get_safety_settings


@dataclass
class SafetyCheck:
    requires_professional_help: bool = False
    notes: list[str] = field(default_factory=list)
    answer: str = ""
    modified: bool = False


def scan_user_message(text: str) -> SafetyCheck:
    """Pre-check on the incoming message for danger signals."""
    check = SafetyCheck(answer=text)
    low = text.lower()
    hits = [
        s
        for s in (
            "pain",
            "sharp",
            "dizziness",
            "dizzy",
            "fainting",
            "faint",
            "chest tightness",
            "shortness of breath",
            "numbness",
            "injur",
            "purge",
            "binge",
            "food restriction",
        )
        if s in low
    ]
    if hits:
        check.requires_professional_help = True
        check.notes.append(
            "Message mentions possible symptoms or risky behavior; the "
            "answer prioritizes qualified help over optimization."
        )
    return check


_FORBIDDEN_CLAIMS = (
    ("guaranteed to", "generally helps"),
    ("diagnose that you have", "it is not possible to tell from the data; a professional can"),
    ("you must take", "a professional can advise whether"),
    ("medically proven to cure", "some people find"),
    ("safe for everyone", "may not suit everyone; check with"),
)


def postprocess(answer: str) -> SafetyCheck:
    """Downgrade overreaching claims in the model answer."""
    check = SafetyCheck(answer=answer)
    for claim, replacement in _FORBIDDEN_CLAIMS:
        updated = re.sub(
            re.escape(claim), lambda _m, r=replacement: r, answer, flags=re.IGNORECASE
        )
        if updated != answer:
            check.modified = True
            answer = updated
            check.notes.append(f"Replaced an overreaching claim ({claim!r}).")
    check.answer = answer
    return check


def ensure_token_budget(input_tokens: int | None, output_tokens: int | None) -> None:
    """Raise if the request exceeded the configured spend cap."""
    settings = get_safety_settings()
    if not settings.enabled:
        return
    total = (input_tokens or 0) + (output_tokens or 0)
    if total > settings.max_tokens_per_request:
        raise ValueError(
            f"AI request exceeded the token budget "
            f"({total} > {settings.max_tokens_per_request})"
        )
