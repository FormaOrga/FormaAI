from app.schemas.models import SkillInvocationRequest
from app.skills import SkillRequest, execute_skill


def test_skill_invocation_models_and_execution():
    req = SkillInvocationRequest(
        skill_name="training_plan_suggestion",
        context={"source": "stub"},
        payload={"goal": "hypertrophy"},
    )
    result = execute_skill(
        SkillRequest(
            skill_name=req.skill_name,
            context=req.context,
            payload=req.payload,
        )
    )
    assert result.skill_name == "training_plan_suggestion"
    assert result.status == "placeholder"
    assert result.data["wired"] is False
