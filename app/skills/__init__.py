from dataclasses import dataclass, field
from typing import Any


@dataclass
class SkillRequest:
    # Identifies which domain capability is being invoked (e.g., training, nutrition, comparison).
    skill_name: str
    # Structured context gathered from the backend or local/mock fixtures.
    context: dict[str, Any] = field(default_factory=dict)
    # Optional user prompt or specific parameters for the skill.
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class SkillResult:
    skill_name: str
    # Explicit "placeholder" status makes unfinished skills obvious during development.
    status: str
    # Human-readable summary or next step for the caller.
    summary: str
    # Structured data slots to populate once domain rules and backend data are wired.
    data: dict[str, Any] = field(default_factory=dict)


class BaseSkill:
    name: str = "base"

    def run(self, request: SkillRequest) -> SkillResult:
        raise NotImplementedError("Subclasses must implement run().")


class ExerciseComparisonSkill(BaseSkill):
    name = "exercise_comparison"

    def run(self, request: SkillRequest) -> SkillResult:
        # Placeholder: connect deterministic exercise comparison and catalogue context here.
        exercises = request.payload.get("exercises", [])
        return SkillResult(
            skill_name=self.name,
            status="placeholder",
            summary="Placeholder skill for comparing exercises using structured catalogue and deterministic rules.",
            data={"exercises": exercises, "wired": False},
        )


class TrainingPlanSkill(BaseSkill):
    name = "training_plan_suggestion"

    def run(self, request: SkillRequest) -> SkillResult:
        # Placeholder: add backend workout history + teammate training heuristics here.
        return SkillResult(
            skill_name=self.name,
            status="placeholder",
            summary="Placeholder skill for proposing training plan adjustments based on user history and training rules.",
            data={"proposal": None, "wired": False},
        )


class NutritionGuidanceSkill(BaseSkill):
    name = "nutrition_guidance"

    def run(self, request: SkillRequest) -> SkillResult:
        # Placeholder: add backend meal/hydration context + nutrition guidelines here.
        return SkillResult(
            skill_name=self.name,
            status="placeholder",
            summary="Placeholder skill for nutrition and hydration suggestions grounded in logged data.",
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
