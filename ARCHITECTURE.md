# FormaAI Architecture

## Overview
FormaAI is a Python FastAPI service supporting **Forma** alongside the Flutter mobile client and the ASP.NET Core `FormaBackend` service. It provides grounded fitness assistance, exercise comparison, and a modular agentic skill foundation designed to grow step by step with your team.

## Core Principles
1. **Backend as source of truth:** `FormaBackend` owns core domain records (users, profiles, workouts, exercises, sets, meals, food items, hydration) and authentication. `FormaAI` reads context (using local seed/mock data when live backend endpoints are pending) and **proposes** guidance or suggestions rather than silently mutating core user data.
2. **Deterministic logic + LLM synthesis:** Repeatable comparisons, filtering, and math stay in deterministic Python code (`app/deterministic.py`), while LLM providers (`app/providers/`) handle natural-language explanation and synthesis.
3. **Placeholder skills first (`app/skills/__init__.py`):** Domain capabilities (`exercise_comparison`, `training_plan_suggestion`, `nutrition_guidance`) start as explicit `status="placeholder"` stubs (`wired: False`) until backend data and domain training/nutrition rules are wired incrementally.
4. **Safety and honest boundaries (`app/safety.py`):** Guardrails and safe fallbacks prevent ungrounded claims or out-of-scope medical/injury directives.

## Request Flow
1. **API & Schemas (`app/main.py`, `app/api/__init__.py`, `app/schemas/models.py`):** Validates incoming requests and serializes structured responses.
2. **Auth (`app/auth/__init__.py`):** Verifies caller credentials/tokens before running protected handlers.
3. **Context (`app/context/__init__.py`, `app/data/catalogue_seed.json`):** Assembles relevant context with safe fallbacks when upstream data is unavailable.
4. **Orchestration, Skills & Providers (`app/orchestrator/__init__.py`, `app/skills/__init__.py`, `app/deterministic.py`, `app/providers/`):** Routes requests through deterministic rules, placeholder/active skills, and configured model providers (`mock`, `gemini`, `openai_compatible`).
5. **Safety (`app/safety.py`):** Applies pre/post guardrails and fallback handling before returning the response.
