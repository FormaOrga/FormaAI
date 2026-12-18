"""Orchestrator / application service (spec §12.1).

Receives a request, selects the feature, assembles a *scoped* prompt from
retrieved (authorized) context, calls the provider adapter, validates the
model output against a schema, runs the safety layer, and returns a typed
response. It never persists model output and never trusts model claims
about saved data.

The request lifecycle (spec §12):
  auth → feature selection → scoped retrieval → deterministic calcs
  → model request → structured output validation → safety checks → response
"""

from __future__ import annotations

import json
import time
from dataclasses import replace
from datetime import datetime, timezone

from app.context import RetrievedContext
from app.deterministic import goal_name, muscle_name, primary_secondary
from app.providers import BaseProvider, ProviderError
from app.providers.base import ProviderRequest, ProviderResponse
from app.providers.factory import build_provider
from app.safety import SafetyCheck, ensure_token_budget, postprocess, scan_user_message
from app.schemas import (
    ChatResponse,
    Exercise,
    ExerciseColumn,
    ExerciseComparisonResponse,
    InsightEnvelope,
    Diagnostics,
    UserContext,
)
from app.skills import SkillRequest, SkillResult, execute_skill
from app.utils import safe_json_parse
from app.utils.logging import get_logger

logger = get_logger(__name__)

SYSTEM_BASE = """You are Forma AI, a helpful, evidence-grounded fitness assistant.

Core rules:
- Ground every claim about the *user* in the "CONTEXT" block below. If a
  needed fact is not in the context, say it is not available; never invent
  workout history, meals, measurements, or supplements.
- You provide general guidance, not medical advice. Never diagnose, treat,
  prescribe, or guarantee outcomes. If the user reports pain, dizziness,
  fainting, injury, or disordered-eating concerns, tell them to stop and
  seek qualified professional help immediately, before any optimization.
- Distinguish stored facts from estimates and general knowledge.
- Be concise and actionable: answer, then 1 clear next step.
- If the user asks to change a plan or save a workout, explain that the
  change must be performed and confirmed in the app; you cannot modify data.
"""


def _format_context(ctx: RetrievedContext) -> str:
    lines: list[str] = []
    if ctx.user:
        lines.append(f"Goal: {goal_name(ctx.user.goal)}")
        if ctx.user.training_since:
            lines.append(f"Training since: {ctx.user.training_since}")
        if ctx.user.equipment:
            lines.append(f"Available equipment: {', '.join(ctx.user.equipment)}")
    if ctx.workouts:
        lines.append(f"{len(ctx.workouts)} recent workout(s) logged (IDs + data below).")
        for w in ctx.workouts:
            bits = [f"- id={w.id} date={w.date}"]
            if w.duration_minutes:
                bits.append(f"{w.duration_minutes} min")
            bits.append(f"{w.total_sets} sets")
            if w.notes:
                bits.append(f"notes: {w.notes}")
            lines.append("  " + " | ".join(bits))
    if ctx.exercises:
        source = (
            "the live Forma exercise catalogue"
            if ctx.catalogue_is_live
            else "the local exercise catalogue (reference data)"
        )
        lines.append(f"Exercise facts, from {source}:")
        for e in ctx.exercises:
            muscles = [
                f"{muscle_name(i.muscle)} {i.percentage_contribution:.0f}%"
                for i in e.muscle_involvements[:6]
            ]
            lines.append(
                f"- {e.name} (id={e.id}) equipment={e.equipment or 'n/a'} "
                f"muscles=[{', '.join(muscles)}]"
            )
    if ctx.limitations:
        lines.append("Data gaps (tell the user only if relevant): " + "; ".join(ctx.limitations))
    return "\n".join(lines) or "No user data is currently available."


class Orchestrator:
    def __init__(self, provider: BaseProvider | None = None, model: str | None = None):
        self.provider, self.model = build_provider()
        if provider is not None:
            self.provider = provider
        if model is not None:
            self.model = model

    # ------------------------------------------------------------------
    # Chat / assistant (Phase 1)
    # ------------------------------------------------------------------
    async def chat(
        self,
        message: str,
        ctx: RetrievedContext,
        *,
        grounded_only: bool = False,
        user_context: UserContext | None = None,
    ) -> ChatResponse:
        safety = scan_user_message(message)
        if user_context is not None:
            # Facts supplied by the client (goal/equipment) are not stored
            # records; mark that in the prompt so the model can distinguish.
            ctx = replace(ctx, user=user_context)
        system = SYSTEM_BASE
        if grounded_only:
            system += (
                "\nGROUND-ONLY MODE: If the answer requires a fact not present "
                "in CONTEXT, answer that it is not available in the logged data."
            )

        req = ProviderRequest(
            system=system,
            messages=[{"role": "user", "content": self._build_chat_prompt(message, ctx, safety)}],
        )
        res = await self._call(req)
        ensure_token_budget(res.input_tokens, res.output_tokens)
        out = postprocess(res.text)
        if safety.requires_professional_help:
            out.requires_professional_help = True

        return ChatResponse(
            answer=out.answer,
            sources=ctx.source_record_ids,
            limitations=ctx.limitations,
            requires_professional_help=out.requires_professional_help,
        )

    @staticmethod
    def _build_chat_prompt(message: str, ctx: RetrievedContext, safety: SafetyCheck) -> str:
        blocks = [f"CONTEXT:\n{_format_context(ctx)}", "", f"USER QUESTION:\n{message}"]
        if safety.requires_professional_help:
            blocks.append(
                "\nSAFETY: The user mentioned symptoms or risky behavior. "
                "Before any advice, instruct them to pause and consult a "
                "qualified professional (doctor/physiotherapist) if symptoms "
                "persist or are concerning."
            )
        blocks.append(
            "\nReturn your answer in clear, concise prose. Do not output JSON."
        )
        return "\n".join(blocks)

    # ------------------------------------------------------------------
    # Exercise comparison (Phase 1)
    # ------------------------------------------------------------------
    async def compare(
        self, ctx: RetrievedContext, *, note: str | None
    ) -> ExerciseComparisonResponse:
        """Compare exercises (Phase 1).

        Division of labor (spec §12.3): muscle targets, patterns and
        equipment are computed *deterministically* from catalogue data;
        the model only adds qualitative interpretation (skill demand,
        joint loading, use cases) and the prose summary.
        """
        # Deterministic core: resolve the requested exercises from the
        # retrieved catalogue (live backend or offline seed) and split
        # primary/secondary muscles in code — the model never re-derives
        # facts it could get wrong.
        by_id = {e.id.lower(): e for e in ctx.exercises}
        known: list[Exercise] = []
        columns: list[ExerciseColumn] = []
        requested = ctx.requested_ids or [e.id for e in ctx.exercises]
        for req_id in requested:
            ex = by_id.get(req_id.lower())
            if ex is None:
                columns.append(
                    ExerciseColumn(exercise_id=req_id, exercise_name="not found")
                )
                continue
            known.append(ex)
            primary, secondary = primary_secondary(
                [(i.muscle, i.percentage_contribution) for i in ex.muscle_involvements]
            )
            columns.append(
                ExerciseColumn(
                    exercise_id=ex.id,
                    exercise_name=ex.name,
                    primary_muscles=primary,
                    secondary_muscles=secondary,
                    movement_pattern=ex.movement_pattern,
                    equipment=ex.equipment,
                )
            )

        if not known:
            # Nothing verifiable: stay transparent, do not hallucinate.
            return ExerciseComparisonResponse(
                summary=(
                    "None of the requested exercises are in the catalogue, "
                    "so muscle targets and movement patterns could not be "
                    "verified. I can only offer general, unverified "
                    "guidance for these movements."
                ),
                comparison=columns,
                recommendation_note=(
                    "Exercise choice depends on goal, comfort, equipment and "
                    "programming; no movement is universally better."
                ),
            )

        schema = {
            "type": "object",
            "properties": {
                "summary": {"type": "string"},
                "notes": {
                    "type": "object",
                    "additionalProperties": {"type": "string"},
                    "description": "Qualitative note per exercise_id",
                },
                "recommendation_note": {"type": "string"},
            },
            "required": ["summary"],
        }
        req = ProviderRequest(
            system=SYSTEM_BASE
            + "\nTask: compare exercises. Muscle targets, movement patterns "
              "and equipment are already computed and shown in CONTEXT "
              "below — do not restate or contradict them. Add only "
              "qualitative insights: joint loading, stability/skill demand, "
              "practical use cases, and fit for the user's context. Never "
              "declare one universally better. Output strict JSON matching "
              "the provided schema; 'notes' keys are the exercise ids.",
            messages=[
                {
                    "role": "user",
                    "content": self._build_compare_prompt(ctx, known, note, columns, schema),
                }
            ],
            response_schema=schema,
        )
        res = await self._call(req)
        ensure_token_budget(res.input_tokens, res.output_tokens)
        parsed = safe_json_parse(res.text) or {}

        # Merge model notes into the deterministic columns.
        notes = parsed.get("notes") if isinstance(parsed.get("notes"), dict) else {}
        for col in columns:
            n = notes.get(col.exercise_id)
            if isinstance(n, str) and n.strip():
                col.notes = n.strip()

        summary = postprocess(str(parsed.get("summary", "")))
        return ExerciseComparisonResponse(
            summary=summary.answer or (
                "Compared the requested exercises from the catalogue; "
                "see the per-exercise details."
            ),
            comparison=columns,
            recommendation_note=parsed.get("recommendation_note"),
        )

    @staticmethod
    def _build_compare_prompt(
        ctx: RetrievedContext,
        known: list[Exercise],
        note: str | None,
        columns: list[ExerciseColumn],
        schema: dict,
    ) -> str:
        parts = [f"CONTEXT:\n{_format_context(ctx)}", ""]
        parts.append("Computed per-exercise facts (authoritative):")
        for c in columns:
            facts = [
                f"- id={c.exercise_id} name={c.exercise_name} "
                f"equipment={c.equipment or 'n/a'}"
            ]
            if c.primary_muscles:
                facts.append(f"primary={', '.join(c.primary_muscles)}")
            if c.secondary_muscles:
                facts.append(f"secondary={', '.join(c.secondary_muscles)}")
            if c.movement_pattern:
                facts.append(f"pattern={c.movement_pattern}")
            parts.append("  " + " | ".join(facts))
        if note:
            parts.append(f"\nUser context / constraint: {note}")
        parts.append(
            "\nProduce: a concise comparative summary, one qualitative "
            "note per exercise (skill demand, joint loading, use cases), "
            "and a short recommendation note that depends on the user's "
            "goal and limits — framed as general guidance."
        )
        parts.append("\nRespond with a single JSON object matching:")
        parts.append(json.dumps(schema))
        return "\n".join(parts)

    # ------------------------------------------------------------------
    # Shared provider call with timing
    # ------------------------------------------------------------------
    async def _call(self, req: ProviderRequest) -> ProviderResponse:
        started = time.perf_counter()
        try:
            res = await self.provider.complete(req, model=self.model, temperature=0.3)
        except ProviderError:
            logger.exception("provider call failed (feature=model)")
            raise
        res.latency_ms = int((time.perf_counter() - started) * 1000)
        logger.info(
            "model call ok provider=%s model=%s latency_ms=%s in=%s out=%s",
            self.provider.name,
            res.model or self.model,
            res.latency_ms,
            res.input_tokens,
            res.output_tokens,
        )
        return res

    # ------------------------------------------------------------------
    # Envelope helper (spec §14 — reuse for future persistence/audit)
    # ------------------------------------------------------------------
    def envelope(
        self,
        feature: str,
        summary: str,
        observations: list[str] | None = None,
        recommendations: list[str] | None = None,
        limitations: list[str] | None = None,
        source_record_ids: list[str] | None = None,
        requires_user_confirmation: bool = False,
        diag: ProviderResponse | None = None,
    ) -> InsightEnvelope:
        return InsightEnvelope(
            feature=feature,
            summary=summary,
            observations=observations or [],
            recommendations=recommendations or [],
            limitations=limitations or [],
            source_record_ids=source_record_ids or [],
            generated_at=datetime.now(timezone.utc).isoformat(),
            requires_user_confirmation=requires_user_confirmation,
            diagnostics=(
                Diagnostics(
                    provider=self.provider.name,
                    model=diag.model or self.model,
                    latency_ms=diag.latency_ms,
                    input_tokens=diag.input_tokens,
                    output_tokens=diag.output_tokens,
                )
                if diag
                else None
            ),
        )


def run_skill_flow(
    skill_name: str,
    context: dict | None = None,
    payload: dict | None = None,
) -> SkillResult:
    """Programmatic entry point to the agentic skill registry (no model).

    Mirrors ``POST /api/ai/skills/run`` for callers inside the service.
    """
    return execute_skill(
        SkillRequest(
            skill_name=skill_name,
            context=context or {},
            payload=payload or {},
        )
    )
