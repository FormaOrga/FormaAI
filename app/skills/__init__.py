"""Agentic skill registry.

A *skill* is one typed domain capability the service can invoke on its own
(compare exercises, propose a training-plan adjustment, suggest nutrition
targets) without a new HTTP endpoint per capability. The registry is the
seam where agentic features are added incrementally:

- **wired skills** compute from structured context in code and may be
  followed by a model explanation in the orchestrator (the model never
  invents the numbers);
- **placeholder skills** (today: ``training_plan_suggestion``) return
  ``status="placeholder"`` / ``wired: False`` plus the exact
  data/heuristics they are waiting on, so unfinished work stays visible
  instead of silently faking an answer.

The production HTTP path (``/api/ai/chat``, ``/api/ai/exercise-compare``)
stays as-is; this layer does not bypass it. See ARCHITECTURE.md.
"""

from dataclasses import dataclass, field
from typing import Any

from app.deterministic import primary_secondary


@dataclass
class SkillRequest:
    # Identifies which domain capability is being invoked (e.g., comparison, training_plan, nutrition).
    skill_name: str
    # Structured context assembled from the backend or local seed/mock data.
    context: dict[str, Any] = field(default_factory=dict)
    # Optional parameters or user intent payload passed to the skill.
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class SkillResult:
    skill_name: str
    # "ok" | "placeholder" | "invalid_request" | "unknown_skill".
    status: str
    # Concise, user-safe description of what happened.
    summary: str
    # Structured output (or, for placeholders, the inputs that are missing).
    data: dict[str, Any] = field(default_factory=dict)


class BaseSkill:
    name: str = "base"

    def run(self, request: SkillRequest) -> SkillResult:
        raise NotImplementedError("Subclasses must implement run().")


class ExerciseComparisonSkill(BaseSkill):
    """Deterministic muscle split for two or more exercises.

    Wired: takes exercises as already-resolved catalogue rows (the caller
    supplies them from ``FormaClient``), computes primary/secondary muscles
    with the same rule as the comparison endpoint, and returns the columns.
    Qualitative notes and the recommendation stay in the orchestrator.
    """

    name = "exercise_comparison"

    def run(self, request: SkillRequest) -> SkillResult:
        exercises = request.payload.get("exercises") or []
        if not isinstance(exercises, list) or len(exercises) < 2:
            return SkillResult(
                skill_name=self.name,
                status="invalid_request",
                summary=(
                    "Provide at least two exercises in payload.exercises "
                    "(id, name, equipment, muscle_involvements)."
                ),
                data={"wired": True, "required": "payload.exercises"},
            )

        columns: list[dict[str, Any]] = []
        for exercise in exercises:
            involvements = [
                (
                    int(item.get("muscle", item.get("Muscle", -1))),
                    float(item.get("percentage_contribution", item.get("PercentageContribution", 0))),
                )
                for item in (exercise.get("muscle_involvements") or [])
            ]
            primary, secondary = primary_secondary(involvements)
            columns.append(
                {
                    "exercise_id": exercise.get("id", ""),
                    "exercise_name": exercise.get("name", ""),
                    "equipment": exercise.get("equipment", ""),
                    "movement_pattern": exercise.get("movement_pattern"),
                    "primary_muscles": primary,
                    "secondary_muscles": secondary,
                }
            )

        return SkillResult(
            skill_name=self.name,
            status="ok",
            summary=(
                "Deterministic muscle split computed. Add qualitative coach "
                "notes via /api/ai/exercise-compare."
            ),
            data={"comparison": columns, "wired": True},
        )


class TrainingPlanSkill(BaseSkill):
    """Proposes a plan *adjustment*; the backend still owns the write."""

    name = "training_plan_suggestion"

    def run(self, request: SkillRequest) -> SkillResult:
        return SkillResult(
            skill_name=self.name,
            status="placeholder",
            summary=(
                "Not wired yet: needs recent workout history (GET /workouts) "
                "and agreed progression heuristics before proposing changes."
            ),
            data={
                "proposal": None,
                "wired": False,
                "needs": ["GET /api/workouts (KI-06)", "progression heuristics"],
            },
        )


class NutritionGuidanceSkill(BaseSkill):
    """Deterministic nutrition/hydration facts from supplied meal/water logs.

    Wired for the deterministic core: totals, macro splits and delta vs a
    supplied target are computed in code (``app/nutrition``) from the meal
    and/or water logs in the payload — the same numbers the
    ``/api/ai/insights/nutrition|hydration`` endpoints use. Qualitative
    interpretation is layered on by those endpoints (model), never here.
    What is still missing upstream is the *backend read* of meal/hydration
    logs (the entities exist in FormaBackend, no controllers yet) — that
    is reported in ``data.backend_needs`` and does not block this skill.
    """

    name = "nutrition_guidance"

    def run(self, request: SkillRequest) -> SkillResult:
        from app.nutrition import hydration_facts, nutrition_facts

        meals_raw = request.payload.get("meals") or []
        water_raw = request.payload.get("water") or request.payload.get("hydration") or []
        if not isinstance(meals_raw, list) or not isinstance(water_raw, list):
            return SkillResult(
                skill_name=self.name,
                status="invalid_request",
                summary="payload.meals and payload.water must be lists of log entries.",
                data={"wired": True},
            )
        if not meals_raw and not water_raw:
            return SkillResult(
                skill_name=self.name,
                status="invalid_request",
                summary=(
                    "Provide payload.meals and/or payload.water; without "
                    "logged entries there is nothing to compute."
                ),
                data={"wired": True, "required": "payload.meals or payload.water"},
            )

        from app.schemas import MealEntry, WaterEntry

        meals = [MealEntry.model_validate(m) for m in meals_raw if isinstance(m, dict)]
        waters = [WaterEntry.model_validate(w) for w in water_raw if isinstance(w, dict)]

        data: dict[str, object] = {"wired": True}
        if meals:
            facts = nutrition_facts(meals)
            target = request.payload.get("protein_target_g")
            if isinstance(target, (int, float)) and target > 0:
                facts["protein_target_g"] = float(target)
                facts["protein_delta_g"] = round(facts["protein_g"] - float(target), 1)
            data["nutrition"] = facts
        if waters:
            h = hydration_facts(waters)
            target_ml = request.payload.get("target_ml")
            if isinstance(target_ml, (int, float)) and target_ml > 0:
                h["target_ml"] = float(target_ml)
                h["delta_ml"] = round(h["total_ml"] - float(target_ml), 1)
            data["hydration"] = h

        return SkillResult(
            skill_name=self.name,
            status="ok",
            summary=(
                "Deterministic nutrition/hydration totals computed from the "
                "supplied logs. Use /api/ai/insights/nutrition or "
                "/hydration for the model interpretation."
            ),
            data=data,
        )


DEFAULT_SKILLS: dict[str, BaseSkill] = {
    ExerciseComparisonSkill.name: ExerciseComparisonSkill(),
    TrainingPlanSkill.name: TrainingPlanSkill(),
    NutritionGuidanceSkill.name: NutritionGuidanceSkill(),
}


def execute_skill(request: SkillRequest, registry: dict[str, BaseSkill] | None = None) -> SkillResult:
    skills = registry or DEFAULT_SKILLS
    skill = skills.get(request.skill_name)
    if skill is None:
        return SkillResult(
            skill_name=request.skill_name,
            status="unknown_skill",
            summary=f"No skill registered for '{request.skill_name}'.",
            data={"available_skills": sorted(skills.keys())},
        )
    return skill.run(request)
