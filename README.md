# Forma AI

The AI layer for the [Forma](https://github.com/FormaOrga) connected fitness
platform (workouts, nutrition, hydration, AI-powered insights).

**Stack:** Python 3.11+ · FastAPI · pluggable LLM providers (Gemini / Groq /
OpenRouter / OpenAI / mock) · JWT auth compatible with the
[FormaBackend](https://github.com/FormaOrga/FormaBackend) ASP.NET Core API.

> 📄 **Full product & technical spec:** [`docs/spec.md`](docs/spec.md)
> (phases 0–4, data model, safety & governance, API contract).
> 🔧 **How this service is built:** [`ARCHITECTURE.md`](ARCHITECTURE.md)
>
> 🧪 **Evaluation harness & rubric (spec §16):** [`docs/evaluation.md`](docs/evaluation.md)
>
> 🔌 **Backend integration asks for the .NET side:** [`docs/backend-integration.md`](docs/backend-integration.md)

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
- `POST /api/ai/insights/nutrition` — grounded meal summary. All numbers
  (totals, macro energy split, kcal by meal type, delta vs a supplied
  target) are computed **deterministically** in `app/nutrition`; the LLM
  only interprets. Until the backend ships a meal endpoint, data comes
  from client-supplied logs or a clearly-flagged offline preview sample —
  never silently invented.
- `POST /api/ai/insights/hydration` — same pattern for water intake
  (total/average + delta vs a target; no universal "you must drink X"
  claims, per spec §7).
- `POST /api/ai/insights/workouts` — workout review over a date window
  (Phase 2 slice): code-computed volume, per-session breakdown, top
  exercises, muscle emphasis (via the catalogue) and latest-vs-earlier
  trend; the model interprets only. Uses the live paged backend
  `GET /api/workouts`, client-supplied workouts, or — with
  `FORMA_DEV_SAMPLE_WORKOUTS=true` (dev/demo only) — clearly-flagged
  preview history when the account has no workouts yet.
- `POST /api/ai/insights/progress` — body-measurement trend summary
  (spec §8, Phase 2 slice): code-computed first/latest, change, minimum,
  maximum, least-squares trend per week and 7-day recent change per
  metric; the model interprets under neutral-language boundaries (no
  cause attribution, no body shaming, no weight targets). Client-supplied
  entries, or — with `FORMA_DEV_SAMPLE_PROGRESS=true` (dev/demo only) —
  clearly-flagged preview measurements until a backend `GET /api/progress`
  exists.
- `POST /api/ai/coaching/check-in` — optional, opt-in cross-domain
  coaching check-in (Phase 2, spec §2/§17): returns only when the user has
  enabled check-ins (`opted_in: true`) and the code-computed evidence is
  sufficient. Facts reuse the workout/nutrition/hydration/progress math
  (`app/coaching.py`); omitted domains are read from the backend when
  available, missing endpoints reduce coverage instead of fabricating logs,
  and meal/water preview samples are never auto-filled. Dev preview
  workouts/progress remain flag-gated and always labelled PREVIEW. With
  `opted_in: false` or thin data, no model call is made.
- `POST /api/ai/supplements/info` — general, evidence-aware supplement
  information (spec §9) for user-stated names and an optional question:
  no doses, schedules, stacking advice, diagnosis, or personal medical
  recommendations (the prompt forbids them and every response carries an
  explicit educational-only disclaimer plus clinician/pharmacist referral
  for interactions, conditions, pregnancy, and medications). Nothing is
  stored; there is no backend supplement entity yet.
- `POST /api/ai/training/plan-suggestion` — typed, user-confirmed
  training-plan proposal (Phase 2, spec §4/§14): deterministic rules in
  `app/plans.py` draft optional changes (consistency, conservative
  progression, recovery caution, muscle balance) each with a stable
  content-addressed `change_id`, `rationale` and `grounded_on` provenance.
  `proposal.applied` is always `false` and nothing is persisted — the app
  must collect user confirmation and the backend owns any write. Uses
  client-supplied workouts, or dev-only `FORMA_DEV_SAMPLE_WORKOUTS=true`
  preview history (always flagged).
- `POST /api/ai/training/plan-confirmation` — stateless confirmation
  contract (Phase 2, spec §4/§14): accepts the proposal plus the user's
  selected `selected_change_ids`, verifies every stable id against its
  change content, rejects unknown/tampered selections (422) or already-
  applied proposals (409), and returns only the selected changes in a
  `execution_payload` ready for FormaBackend. It never calls a model,
  never applies or stores anything, and always returns `applied: false`.
- `POST /api/ai/inbody/analyze` — **Phase 3 prototype** (spec §10) for
  InBody report photos: requires explicit ownership/processing consent,
  validates JPEG/PNG base64 bytes in memory (magic bytes, dimensions,
  size), runs deterministic quality preflight (resolution/aspect), and —
  only with a vision-capable provider (`gemini` by default, or an
  OpenAI-compatible provider with `AI_VISION=true`) — asks the model to
  extract candidate fields preserving original label/raw value/raw unit,
  safe normalized value/unit, confidence and `extracted`/`uncertain`
  status. Low-confidence, unparseable, implausible, or severely
  image-degraded values are marked `uncertain`; missing fields are never
  guessed. With the default mock provider (zero keys) it returns an honest
  `vision_unavailable` response and extracts nothing. Image bytes are
  never logged, stored, or echoed; only a SHA-256 digest is returned.
- `POST /api/ai/inbody/confirm` — stateless confirmation contract: the app
  sends the reviewed draft, selected field ids and user corrections;
  content-addressed field/draft ids are verified (unknown/tampered/
  duplicate/empty selections → 422), corrections are re-normalized and
  range-checked deterministically, and the response returns only the
  confirmed fields in a backend-ready `execution_payload`
  (`action: save_inbody_report`, `image_data_included: false`). `saved` is
  always `false` — nothing is persisted until FormaBackend owns storage.
- `POST /api/ai/inbody/compare` — deterministic comparison of **confirmed,
  dated** report records supplied by the caller/backend: only
  user-confirmed numeric fields with equivalent normalized units and
  distinct dates are compared; unconfirmed, same-date, invalid-date and
  unit-mismatched rows are skipped and disclosed. No model call, no
  inference from unconfirmed OCR; includes estimate and not-medical-advice
  limitations.
- `POST /api/ai/video/analyze` — **Phase 4 prototype** (spec §11) for
  exercise-form videos: requires explicit consent and an
  exercise/camera-view pair from the supported allowlist (squat,
  bench_press, overhead_press), validates MP4/WebM bytes in memory
  (magic bytes, 48 MB size cap) via deterministic preflight, and — only
  with a video-capable provider (Gemini by default) — asks the model to
  extract candidate movement observations (reps, range of motion vs
  exercise-specific references, alignment/consistency, possible
  compensations) each with raw value/unit, confidence and
  `extracted`/`uncertain` status. No muscle-activation, joint-force,
  injury, body/appearance or identity claims are made, and unsupported
  exercises return an honest `unsupported_exercise` response. With the
  default mock provider (zero keys) it returns an honest
  `pose_unavailable` response and extracts nothing. Video bytes are
  never logged, stored, or echoed; only a SHA-256 digest is returned.
- `POST /api/ai/video/confirm` — stateless confirmation contract: the app
  sends the reviewed draft, selected observation ids and user
  corrections; content-addressed observation/draft ids are verified
  (unknown/tampered/duplicate/empty selections → 422), corrections are
  re-normalized and range-checked against the exercise-specific ROM
  reference, and the response returns only the confirmed observations in
  a backend-ready `execution_payload`
  (`action: save_video_analysis`, `video_data_included: false`). `saved`
  is always `false` — nothing is persisted until FormaBackend owns
  storage.
- **Dev-only simulated backend** (`FORMA_DEV_MOCK_BACKEND=true`) — an
  in-memory stand-in for missing FormaBackend endpoints so the app flow can
  be exercised end-to-end before the .NET side ships:
  - `POST /api/ai/dev/backend/inbody/reports` — mimic save of a confirmed
    InBody `execution_payload` (rejects unconfirmed/invalid payloads and
    image-data uploads, dedupes retries, `simulated: true`)
  - `GET /api/ai/dev/backend/inbody/reports` — list the current user's
    simulated confirmed reports (no image bytes stored)
  - `DELETE /api/ai/dev/backend/inbody/reports/{id}` — explicit removal
  - `POST /api/ai/dev/backend/video/analyses` — mimic save of a
    confirmed video `execution_payload` (rejects unconfirmed/invalid
    payloads and video-data uploads, dedupes retries, `simulated: true`)
  - `GET /api/ai/dev/backend/video/analyses` — list the current user's
    simulated confirmed analyses (no video bytes stored)
  - `DELETE /api/ai/dev/backend/video/analyses/{id}` — explicit removal
  - `POST /api/ai/dev/backend/training-plan/apply` — mimic plan apply with
    stable change-id integrity checks, `Idempotency-Key` replay and
    plan versions (`simulated: true`, `applied: true`)
  - Also enables the clearly flagged preview reads for missing endpoints
    (workouts, progress, meals, hydration, demo profile).
  - Disabled by default (endpoints return 404), process-local, resets on
    restart, scoped by the authenticated user (or dev fallback when JWT
    enforcement is off). Never enable in a deployed environment; the AI
    service's stateless confirmation endpoints are unchanged and still
    return `applied: false` / `saved: false`.
- `POST /api/ai/feedback` — records metadata-only user feedback (feature,
  helpfulness, optional `failure_category`; comment text never stored) in a
  bounded in-process store, reflected in `GET /health`.
- `GET /api/ai/feedback/review` — redacted aggregate review plus recurring-
  failure candidates (feature/category counts, case-id and endpoint hints)
  for the Phase 2 feedback → evaluation review loop; no comment text or
  user identifiers.
- `python -m app.evaluation` — spec §16 evaluation harness: 42 golden
  cases across every shipped feature scored against a documented rubric
  (contract, deterministic accuracy, provenance, missing-data honesty,
  safety, observability, live model quality). Offline mode uses the mock
  provider and no network; live mode scores the configured real provider.
  See [`docs/evaluation.md`](docs/evaluation.md).

Chat's `scope` flags select data minimization (spec §3): `recent_workouts`,
`exercises`, `nutrition`, `hydration` and `progress` load only that data
into context; `recent_workouts` and `exercises` read live from the
backend, `nutrition`/`hydration` add code-computed meal/water summaries
and `progress` adds code-computed measurement trends (the latter still
preview-labelled until its backend endpoint ships), and
`user_profile: false` skips the profile lookup. Chat also accepts
optional client-supplied `history` (up to 20 user/assistant turns,
oldest first) that is forwarded for that call only — the service stores
no conversation; client-sent `system` turns are ignored.
`POST /api/ai/insights/workouts` also accepts `workout_id` for a
single-session review.
- `POST /api/ai/skills/run` — agentic skill registry (`app/skills`).
  All registered skills are wired: `exercise_comparison`,
  `nutrition_guidance`, and `training_plan_suggestion` (same deterministic
  proposal builder as the plan-suggestion endpoint; never applies or
  persists a change).

All endpoints run on the **mock provider** with zero API keys, so the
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
InBody analysis requires vision: Gemini supports inline images out of the
box; for an OpenAI-compatible vision model set `AI_VISION=true`. With
mock (or any non-vision config) `/api/ai/inbody/analyze` returns an honest
`vision_unavailable` response instead of guessing values. Video analysis
requires a video-capable provider: Gemini accepts inline videos out of the
box; with mock (or any non-video config) `/api/ai/video/analyze` returns an
honest `pose_unavailable` response instead of guessing movement.
Auth note: production mode validates the **same JWT** the .NET backend
issues (`AUTH_SECRET` / `AUTH_ISSUER` / `AUTH_AUDIENCE` must match your
backend's `JwtSettings`). Set `AUTH_ENFORCE_JWT=false` for local-only dev.

While FormaBackend endpoints are still missing, set
`FORMA_DEV_MOCK_BACKEND=true` locally to enable the flagged in-memory
mimic endpoints (`/api/ai/dev/backend/*`) and preview reads. It is
disabled by default and must stay off in deployed environments.

## Tests

```bash
.venv/bin/pytest
```

The suite is fully offline (mock provider, no network) and covers the
deterministic muscle/volume and nutrition/hydration math, catalog
fallback, safety layer, skill registry and the HTTP contract.

Evaluation harness (spec §16 — golden cases + documented rubric):

```bash
python -m app.evaluation --mode offline                 # no keys/network
python -m app.evaluation --mode offline --markdown scorecard.md
AI_PROVIDER=groq AI_API_KEY="$GROQ_API_KEY" AI_MODEL=openai/gpt-oss-120b \
  python -m app.evaluation --mode live --delay 5 --json scorecard.json
```

Offline mode verifies deterministic math, provenance, preview flags, safety
plumbing and API contracts (live-only model-quality checks are marked
skipped, not passed). Live mode scores real model prose and must pass along
with a qualified human review of fitness claims before release. `--delay`
paces cases for free-tier rate limits and `--case <id>` (repeatable) reruns
individual cases. Full rubric and case list:
[`docs/evaluation.md`](docs/evaluation.md).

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
  skills/         agentic skill registry (all wired, no placeholders)
  deterministic.py  all training math done in code (volumes, muscle splits, goals)
  nutrition.py    all nutrition/hydration math + offline sample data
  workouts.py     workout review math + dev-only preview workout sample
  progress.py     measurement trend math + dev-only preview sample
  coaching.py     cross-domain check-in facts, coverage, evidence gating, signals
  plans.py        typed plan proposals, stable change ids, confirmation validation
  inbody.py       InBody image preflight, extraction normalization, confirmation, comparisons
  video.py        video preflight, movement-observation normalization, confirmation
  dev_backend.py  dev-only in-memory mimic of missing backend endpoints (opt-in)
  evaluation/     spec §16 golden cases, rubric, runner + CLI scorecard
  feedback.py     bounded in-process feedback store (Phase 2 eval input)
  safety.py       pre/post model safety checks + token budget
tests/            offline pytest suite
docs/spec.md      product & technical specification (the working spec)
docs/evaluation.md  rubric, golden cases, offline/live usage, release gate
docs/backend-integration.md  handoff checklist for the .NET backend
```

## Roadmap (per spec)

- **Phase 2** — personalized insights + user-confirmed suggestions:
  workout review, progress trends, optional opt-in coaching check-ins,
  typed training-plan proposals/confirmations.
  `GET /api/workouts` (KI-06) has shipped, so workout review and chat's
  workout scope run on real data; progress still has no backend endpoint
  (demo it with `FORMA_DEV_SAMPLE_PROGRESS=true`, dev only; the
  `FORMA_DEV_SAMPLE_WORKOUTS` flag remains for accounts with no logged
  workouts yet). Proposals are never applied
  by the AI service; the stateless plan-confirmation endpoint validates
  selected change ids and returns a backend-ready payload, while plan
  execution awaits the FormaBackend apply endpoint.
- **Phase 3** — InBody report extraction prototype shipped on the AI side:
  consent + image preflight, vision extraction (Gemini, or OpenAI-compatible
  with `AI_VISION=true`) into confidence-tagged candidate fields, stateless
  confirmation/correction payload for FormaBackend, and deterministic
  comparison of confirmed dated reports. Still pending: a real FormaBackend
  report entity/ingest/delete API with explicit retention/deletion, and
  live vision eval cases + qualified human review against real report
  photos. Until then, `FORMA_DEV_MOCK_BACKEND=true` provides an in-memory
  `simulated: true` stand-in for InBody save/list/delete and plan apply so
  the app can continue end-to-end development.
- **Phase 4** — video movement analysis prototype shipped on the AI side
  (spec §11/§17): consent + MP4/WebM preflight, exercise/camera-view
  allowlist, video-capable extraction (Gemini) into confidence-tagged
  movement observations, stateless confirmation/correction payload for
  FormaBackend. Still pending: real pose estimation with a video key, a
  real FormaBackend video-analysis save/list/delete API with retention
  policy, live video eval cases, and qualified human review against real
  clips. Until then `FORMA_DEV_MOCK_BACKEND=true` provides an in-memory
  `simulated: true` stand-in for video save/list/delete, and
  `/api/ai/video/analyze` degrades honestly to `pose_unavailable` on the
  mock provider.
