# FormaAI Specification (Working Draft)

> **Status Note:** This document is a working reference being reconciled with the team's practical build order and domain training/nutrition heuristics. Treat `FormaBackend` as the source of truth for core fitness records and treat placeholder skills in `app/skills/__init__.py` as explicit stubs until wired step by step.

## Scope & Progression
* **Foundation & Core Slices:** Health check, auth compatibility, grounded chat, exercise comparison, and explicit placeholder skills (`exercise_comparison`, `training_plan_suggestion`, `nutrition_guidance`).
* **Environment-Aware Suggestions:** Proposing training plan adjustments and nutrition/hydration guidance using backend state and domain rules once endpoints and heuristics are agreed with the team.
* **Out of Scope for Early Iterations:** Heavy media/video pipelines, unverified biometric hardware integrations, and unprompted proactive coaching before core flows and backend read endpoints stabilize.
