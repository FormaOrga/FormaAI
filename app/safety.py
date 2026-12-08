# Non-medical guidance markers used for basic safety guardrails on fitness/nutrition prompts.
MEDICAL_ESCALATION_TERMS = (
    "diagnose",
    "prescription",
    "chest pain",
    "severe pain",
    "fainting",
    "fracture",
)


def evaluate_prompt_safety(prompt: str) -> dict[str, object]:
    # Checks whether a prompt requests medical diagnosis or acute injury/emergency handling.
    normalized = (prompt or "").lower()
    matched = [term for term in MEDICAL_ESCALATION_TERMS if term in normalized]
    if matched:
        return {
            "allowed": False,
            "reason": "medical_or_acute_symptom_boundary",
            "matched_terms": matched,
            "guidance": (
                "I cannot diagnose medical conditions or advise on acute pain/symptoms. "
                "Please consult a qualified healthcare professional."
            ),
        }
    return {
        "allowed": True,
        "reason": "ok",
        "matched_terms": [],
        "guidance": None,
    }
