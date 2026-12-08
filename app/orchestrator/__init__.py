from app.skills import SkillRequest, SkillResult, execute_skill


def run_skill_flow(
    skill_name: str,
    context: dict | None = None,
    payload: dict | None = None,
) -> SkillResult:
    # Central entry point for routing agentic skill requests through the placeholder skill registry.
    request = SkillRequest(
        skill_name=skill_name,
        context=context or {},
        payload=payload or {},
    )
    return execute_skill(request)
