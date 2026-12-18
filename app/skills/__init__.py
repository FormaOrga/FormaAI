"""Agentic skill registry.

A *skill* is one typed domain capability the service can invoke on its own
(compare exercises, propose a training-plan adjustment, suggest nutrition
targets) without a new HTTP endpoint per capability. The registry is the
seam where agentic features are added incrementally:

- **wired skills** compute from structured context in code and may be
  followed by a model explanation in the orchestrator (the model never
  invents the numbers);
- **placeholder skills** return ``status="placeholder"`` / ``wired: False``
  plus the exact data/heuristics they are waiting on, so unfinished work
  stays visible instead of silently faking an answer.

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
    """Grounded nutrition/hydration guidance once meal logs are available."""

    name = "nutrition_guidance"

    def run(self, request: SkillRequest) -> SkillResult:
        return SkillResult(
            skill_name=self.name,
            status="placeholder",
            summary=(
                "Not wired yet: needs meal/hydration logs and user targets "
                "before making grounded suggestions."
            ),
            data={
                "suggestion": None,
                "wired": False,
                "needs": ["nutrition/hydration read endpoints", "target heuristics"],
            },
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
