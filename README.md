# Forma AI

The AI layer for the [Forma](https://github.com/FormaOrga) connected fitness
platform (workouts, nutrition, hydration, AI-powered insights).

**Stack:** Python 3.11+ · FastAPI · pluggable LLM providers (Gemini / Groq /
OpenRouter / OpenAI / mock) · JWT auth compatible with the
[FormaBackend](https://github.com/FormaOrga/FormaBackend) ASP.NET Core API.

> 📄 **Full product & technical spec:** [`docs/spec.md`](docs/spec.md)
> (phases 0–4, data model, safety & governance, API contract).
> 🔧 **How this service is built:** [`ARCHITECTURE.md`](ARCHITECTURE.md)

## What it does today (Phase 1)

- `POST /api/ai/chat` — a grounded fitness assistant: answers using the
  user's authorized Forma data (goal, equipment, catalogue, and — when the
  backend ships it — recent workouts), and explicitly flags what it does
  **not** know. Includes a safety layer that detects symptom/risk language
  and advises professional help.
- `POST /api/ai/exercise-compare` — structured exercise comparison. Muscle
  targets, patterns and equipment are computed **deterministically** from
  the exercise catalogue (never left to the model to guess); the LLM only
  adds qualitative interpretation.
- `POST /api/ai/skills/run` — agentic skill registry (`app/skills`).
  `exercise_comparison` is wired to the same deterministic math;
  `training_plan_suggestion` and `nutrition_guidance` are explicit
  `status="placeholder"` stubs that report the data they are waiting on
  (`wired: false`), so nothing pretends to work before it does.

Both endpoints run on the **mock provider** with zero API keys, so the
service is fully testable offline.

## Quickstart

```bash
python3.11 -m venv .venv && .venv/bin/pip install -e '.[dev]'
cp .env.example .env            # defaults work for local dev (mock)
.venv/bin/uvicorn app.main:app --port 8111
```

- Interactive API docs: http://localhost:8111/docs
- Liveness + active provider: `GET /health`

To use a real (free) model provider, fill `.env`, e.g.

```ini
AI_PROVIDER=gemini        # free tier at https://aistudio.google.com/apikey
AI_MODEL=gemini-2.5-flash
AI_API_KEY=...            # Gemini needs no billing account
```

or `AI_PROVIDER=groq` / `openrouter` for OpenAI-compatible free tiers.
Auth note: production mode validates the **same JWT** the .NET backend
issues (`AUTH_SECRET` / `AUTH_ISSUER` / `AUTH_AUDIENCE` must match your
backend's `JwtSettings`). Set `AUTH_ENFORCE_JWT=false` for local-only dev.

## Tests

```bash
.venv/bin/pytest
```

The suite is fully offline (mock provider, no network) and covers the
deterministic muscle/volume math, catalog fallback, safety layer and the
HTTP contract.

## Repository layout

```
app/
  api/            HTTP routes (FastAPI)
  auth/           JWT validation (HS256, mirrors backend JwtTokenGenerator)
  context/        scoped retrieval from FormaBackend + offline catalogue
  data/           local mirror of the backend exercise seed (fallback)
  orchestrator/   feature pipeline: prompt build → model → validate → safety
  providers/      provider adapters (gemini / openai-compatible / mock)
  schemas/        request/response contracts + backend payload models
  skills/         agentic skill registry (wired + explicit placeholder skills)
  deterministic.py  all math done in code (volumes, muscle splits, goals)
  safety.py       pre/post model safety checks + token budget
tests/            offline pytest suite
docs/spec.md      product & technical specification (the working spec)
```

## Roadmap (per spec)

- **Phase 2** — personalized insights: workout review, trend explanations
  (needs `GET /workouts` list on the backend — KI-06)
- **Phase 3** — InBody report extraction (image → metrics; Gemini vision)
- **Phase 4** — video form analysis
