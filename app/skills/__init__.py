from dataclasses import dataclass, field
from typing import Any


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
    # Explicit "placeholder" status keeps unfinished skills transparent while wiring the architecture.
    status: str
    # Concise summary of what the skill will do once backend data and domain heuristics are connected.
    summary: str
    # Structured slots for future deterministic or model-backed outputs.
    data: dict[str, Any] = field(default_factory=dict)


class BaseSkill:
    name: str = "base"

    def run(self, request: SkillRequest) -> SkillResult:
        raise NotImplementedError("Subclasses must implement run().")


class ExerciseComparisonSkill(BaseSkill):
    name = "exercise_comparison"

    def run(self, request: SkillRequest) -> SkillResult:
        # Placeholder: combine catalogue data and deterministic comparison rules here.
        exercises = request.payload.get("exercises", [])
        return SkillResult(
            skill_name=self.name,
            status="placeholder",
            summary="Placeholder skill for comparing exercises with deterministic rules and grounded context.",
            data={"exercises": exercises, "wired": False},
        )


class TrainingPlanSkill(BaseSkill):
    name = "training_plan_suggestion"

    def run(self, request: SkillRequest) -> SkillResult:
        # Placeholder: plug in backend workout history and teammate training heuristics here.
        return SkillResult(
            skill_name=self.name,
            status="placeholder",
            summary="Placeholder skill for suggesting training plan adjustments from user state and domain rules.",
            data={"proposal": None, "wired": False},
        )


class NutritionGuidanceSkill(BaseSkill):
    name = "nutrition_guidance"

    def run(self, request: SkillRequest) -> SkillResult:
        # Placeholder: plug in backend meal/hydration logs and teammate nutrition heuristics here.
        return SkillResult(
            skill_name=self.name,
            status="placeholder",
            summary="Placeholder skill for nutrition and hydration suggestions grounded in logged entries.",
            data={"suggestion": None, "wired": False},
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
