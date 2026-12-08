from typing import Any

from pydantic import BaseModel, Field


class SkillInvocationRequest(BaseModel):
    # Target skill identifier (e.g., exercise_comparison, training_plan_suggestion, nutrition_guidance).
    skill_name: str = Field(..., min_length=1)
    # Optional context dictionary passed in by caller or merged from context/mock providers.
    context: dict[str, Any] = Field(default_factory=dict)
    # Skill-specific input parameters.
    payload: dict[str, Any] = Field(default_factory=dict)


class SkillInvocationResponse(BaseModel):
    skill_name: str
    # Explicit status such as "placeholder" or "unknown_skill" while wiring skills incrementally.
    status: str
    summary: str
    data: dict[str, Any] = Field(default_factory=dict)
