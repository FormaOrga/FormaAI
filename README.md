# FormaAI

FastAPI service for **Forma** (Flutter client + ASP.NET Core `FormaBackend` + Python `FormaAI`), focused on grounded fitness assistance, exercise comparison, and modular agentic skill placeholders.

## Mental Model & Pipeline
1. **Source of truth first:** `FormaBackend` owns core domain records (users, profiles, workouts, exercises, meals, hydration) and auth; `FormaAI` reads context and proposes grounded responses/suggestions rather than silently mutating core records.
2. **Deterministic + LLM split:** Keep repeatable calculations, comparisons, and validation in deterministic Python code, and use LLMs for grounded explanation and synthesis.
3. **Placeholder skills (`app/skills/__init__.py`):** Domain skills (`exercise_comparison`, `training_plan_suggestion`, `nutrition_guidance`) start as explicit `status="placeholder"` stubs until backend data and domain training/nutrition rules are wired step by step.

## Quick Start
* Install dependencies and inspect `.env.example` / `pyproject.toml`.
* Run tests: `pytest`
* Run local API server: `uvicorn app.main:app --reload`
