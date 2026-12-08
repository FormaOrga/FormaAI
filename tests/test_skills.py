from app.skills import SkillRequest, execute_skill


def test_placeholder_skills_return_explicit_status():
    for skill_name in ["exercise_comparison", "training_plan_suggestion", "nutrition_guidance"]:
        result = execute_skill(SkillRequest(skill_name=skill_name, payload={"sample": True}))
        assert result.skill_name == skill_name
        assert result.status == "placeholder"
        assert result.data["wired"] is False


def test_unknown_skill_is_handled_cleanly():
    result = execute_skill(SkillRequest(skill_name="non_existent_skill"))
    assert result.status == "unknown_skill"
    assert "exercise_comparison" in result.data["available_skills"]
