# Forma AI service — architecture

How this service is built, and the parts that your future self (or an AI
coding agent) must keep aligned with [`docs/spec.md`](docs/spec.md).

## Request lifecycle (spec §12)

```
Flutter → (JWT) → POST /api/ai/chat | /api/ai/exercise-compare
                       | /api/ai/insights/nutrition | /api/ai/insights/hydration
                       | /api/ai/insights/workouts | /api/ai/insights/progress
                       | /api/ai/coaching/check-in
                       | /api/ai/training/plan-suggestion
                       | /api/ai/training/plan-confirmation
                       | /api/ai/inbody/analyze | /api/ai/inbody/confirm | /api/ai/inbody/compare
                        | /api/ai/video/analyze | /api/ai/video/confirm
                       | /api/ai/supplements/info
   │
   ├─ 1. AUTH            app/auth — validate the SAME HS256 JWT the
   │                      backend issues (shared secret/issuer/audience);
   │                      identity = `sub` claim. 401 on bad/missing.
   ├─ 2. CONTEXT         app/context — scoped retrieval from FormaBackend:
   │                      catalog (live GET /api/exercises when it ships,
   │                      else offline mirror), workouts, meals, hydration,
   │                      progress, profile — only the parts the request's
   │                      scope asks for (data minimization, spec §3).
   │                      Missing endpoints → `limitations` notes, never a
   │                      500. The user's JWT is forwarded so ownership
   │                      checks stay server-side in the .NET API.
   ├─ 3. PRE-CALC        app/deterministic + app/nutrition + app/workouts +
   │                      app/progress + app/coaching — all math in code: muscle splits
   │                      (primary/secondary by ≥40% share, display-name
   │                      merging), weighted muscle volume, session totals,
   │                      nutrition totals (per-100 g scaling, 4/4/9 kcal
   │                      g⁻¹ energy split, kcal by meal type, delta vs
   │                      target), hydration totals/averages, workout
   │                      review (per-session volumes, top exercises, muscle
   │                      emphasis, latest-vs-earlier trend), progress
   │                      trends (change, least-squares slope per week,
   │                      7-day recent change, min/max per metric) and
   │                      cross-domain check-in coverage/evidence/signals.
   │                      The model never does arithmetic.
   ├─ 4. MODEL           app/providers — vendor-agnostic adapter.
   │                      Provider+model is pure configuration
   │                      (AI_PROVIDER / AI_MODEL / AI_API_KEY):
   │                      mock (offline) · gemini (native REST, free tier,
   │                      inline image vision for InBody) ·
   │                      openai-compatible (groq/cerebras/openrouter/openai;
   │                      vision enabled with AI_VISION=true).
   ├─ 5. VALIDATE        structured-JSON schema on provider output;
   │                      tolerant parser (safe_json_parse) + re-grounding
   │                      of model claims against catalogue facts.
   ├─ 6. SAFETY          app/safety — pre-scan (symptom/risk language →
   │                      `requires_professional_help`), post-scan
   │                      (overreaching-claim downgrades), token budget.
   └─ 7. RESPONSE        typed pydantic models; every answer carries
                          `limitations`/`sources` so the client can show
                          "what this was based on".
```

## Key invariants (do not break)

1. **The model never computes.** Volumes, averages, muscle splits live in
   `app/deterministic.py`; nutrition/hydration totals in
   `app/nutrition.py`. Both are tested.
2. **No invented data.** If a fact is not in scoped context, the answer
   says so — enforced by prompt *and* by the limitations plumbing.
3. **Catalog fallback is a feature, not a bug.** `app/data/
   catalogue_seed.json` mirrors `FormaBackend` `DataSeeder.cs`; the
   backend's `GET /api/exercises` (KI-04) has shipped, so live data wins
   whenever reachable and the mirror is used only with a transparency
   note when the endpoint is unreachable or malformed.
4. **Auth matches the backend byte-for-byte.** Claims, algorithm (HS256),
   issuer/audience — if `JwtTokenGenerator.cs` changes, `app/auth`
   changes with it.
5. **Provider = config.** Any new vendor goes in `app/providers/` as a
   `BaseProvider` subclass + one entry in `factory.py`, nothing else.
6. **Safety runs always**, even in mock mode.
7. **Every shipped feature is covered by the spec §16 eval harness**
   (`app/evaluation`, `python -m app.evaluation`). Add a golden case with
   hard-coded expected facts when adding/changing a deterministic rule or a
   new endpoint; run offline before merging and live + human review before
   release.

## Agentic skills layer (`app/skills`)

Domain capabilities are registered as named **skills** behind
`POST /api/ai/skills/run` (and `orchestrator.run_skill_flow`), so new
agentic behaviour is added without a new HTTP endpoint per capability:

- **Wired skills** compute from structured payload in code. Today
  `exercise_comparison` uses the same `primary_secondary` math as the
  comparison endpoint, `nutrition_guidance` uses the `app/nutrition`
  meal/hydration math, and `training_plan_suggestion` uses
  `app/plans.build_plan_proposal` to draft a typed
  `TrainingPlanProposal` (per-change `rationale` + `grounded_on`,
  `applied: false`). The LLM only adds qualitative notes in the
  orchestrator, never the numbers; the plan proposal endpoint is fully
  deterministic and makes no model call.
- There are no placeholder skills left. `POST /api/ai/skills/run` returns
  `invalid_request` with the required payload key when inputs are missing.
- `nutrition_guidance` is wired (Phase 1): it computes the same
  deterministic meal/hydration totals as the insight endpoints from
  logs supplied in the payload, and adds target deltas when a target is
  given. The backend *read* of meal/hydration logs is still open (see
  contract table) — the skill itself does not block on it.

The skills layer never persists anything. It is the seam where proposed
actions become typed results, under the propose → user approves → backend
executes rule below.

Optional coaching check-ins (`POST /api/ai/coaching/check-in`, spec §2/§17
Phase 2) are strictly opt-in: `opted_in: false` returns `enabled: false`
without retrieving or evaluating user data. When enabled, omitted domains
are read from the backend if available; missing endpoints reduce coverage.
Meal/water preview samples are never auto-filled for check-ins, and
workout/progress previews remain dev-flag gated and PREVIEW-labelled. The
deterministic `app/coaching.py` computes facts, domain coverage and a
grounded focus-signal list; the model only interprets them. Evidence is
sufficient only with at least two domains or two usable records in one
domain — otherwise the endpoint returns an honest gap report without a
model call. Safety scanning still sets `requires_professional_help`.

Supplement information (`POST /api/ai/supplements/info`, spec §9) is an
education-only path with no user records: names are user-stated labels,
the prompt forbids doses/schedules/stacking/personal medical advice and
every response carries the educational-only disclaimer. Its structured
fields also go through the deterministic safety post-processor.

## Contract points with FormaBackend (needs from the .NET side)

| Endpoint (desired)      | Status | Used by            |
| ----------------------- | ------ | ------------------ |
| `GET /api/exercises`    | shipped (KI-04, FORMA-20) — bare JSON array of rows with `id`, `name`, `equipment`, `difficulty`, `muscles[]` (numeric enum + `muscleName`); offline seed mirror is fallback only | comparison, chat(exercises) |
| `GET /api/workouts`     | shipped (KI-06, FORMA-22) — paged `?page=N&pageSize=N`; summary rows without per-exercise detail (fold `exercises[]` optional enhancement proposed); client-supplied or `FORMA_DEV_SAMPLE_WORKOUTS=true` (dev only) preview kick in only without history / backend | chat(workouts), insights/workouts |
| `GET /api/users/me`     | missing (profile has no read endpoint) → client may send `context` in the chat body until then | chat |
| `GET /api/meals`        | missing (entities `Meal`/`MealFoodItem`/`FoodItem` exist) → client-supplied logs / flagged preview sample until it ships | insights/nutrition |
| `GET /api/hydration`    | missing (entity `WaterIntake` exists) → client-supplied / flagged preview until it ships | insights/hydration |
| `GET /api/progress`     | missing (no measurement entity exists yet) → client-supplied entries, or `FORMA_DEV_SAMPLE_PROGRESS=true` (dev only) for clearly-flagged preview measurements | insights/progress |
| `JwtSettings`           | present — same secret/issuer/audience must be shared via env | auth |

Proposed `GET /api/meals` shape (mirrors the entities; per-100 g food
values from `FoodItem`):
`{"meals": [{"id", "loggedAt", "type": "Breakfast|Lunch|Dinner|Snack",
"notes", "items": [{"quantityGrams", "food": {"name",
"caloriesPer100g", "proteinPer100g", "carbsPer100g", "fatsPer100g"}}]}]}`
— the context layer (`app/context._parse_meals`) is already written to
that contract, leniently (camelCase or snake_case, nested `food` or
flattened, bare list or wrapped). `GET /api/hydration` proposes
`{"water": [{"id", "loggedAt", "amountMl"}]}` (`_parse_water`).
`GET /api/progress` proposes
`{"entries": [{"id", "date", "metric": "weight_kg|waist_cm|...", "value"}]}`
(`_parse_progress`); metric keys are unit-suffixed so series stay
comparable. `GET /api/workouts` (shipped, paged) returns the
`WorkoutListResponse` shape (`{workouts: [{id, date, startTime, endTime,
durationMinutes, notes, totalExercises, totalSets}], totalCount, page,
pageSize}`); an optional per-exercise detail
(`exercises: [{exerciseId, exerciseName, order, totalVolume,
bestSet, rpeMax}]`) on list rows would unlock muscle emphasis and
top-exercise facts. `GET /api/exercises` (shipped) returns a **bare
JSON array** of rows (`id`, `name`, `equipment`, `difficulty`,
`muscles: [{muscle, muscleName, percentageContribution}]`), parsed by
`_parse_exercises`; the offline seed file remains as a flagged fallback.

`POST /api/ai/feedback` — feedback lives in a bounded in-process ring
buffer (`app/feedback`) with metadata-only logs (feature, helpfulness,
optional failure category, comment-present boolean — never comment text
or user ids) and a `/health` counter. `GET /api/ai/feedback/review`
returns a redacted aggregate review with recurring-failure candidates for
manual promotion into golden eval cases; feedback resets on restart and
writes can route to a backend endpoint when one exists (spec §21).

## Agentic actions: propose → confirm → backend executes

The platform is agentic in the sense that the AI *proposes structured
actions* — plan adjustments, profile updates, nutrition targets — shaped
as typed JSON with a `rationale` and `grounded_on` provenance per field.
The **user approves** in the app; the **backend executes the write** and
owns the business rules/ownership checks. The AI service never persists
user data.

First concrete action type shipped: **`TrainingPlanProposal`**
(`POST /api/ai/training/plan-suggestion` and the
`training_plan_suggestion` skill, `app/plans.py`). It is deterministic
(no model call), conservative (no exact loads/percentages or exercise
replacements), always `applied: false`, and every change is optional and
`requires_user_confirmation: true`. Each change carries a stable
content-addressed `change_id` (SHA-256 of canonical change fields).
Suggested change areas: consistency, progression, recovery (RPE
caution), muscle balance (only when catalogue attribution covers ≥60%
of logged volume).

**Confirmation contract** (`POST /api/ai/training/plan-confirmation`,
`app/plans.build_plan_confirmation`): the app sends the proposal back
along with the user's `selected_change_ids`. The AI service is stateless
and never calls a model: it verifies every `change_id` matches its
change content (tampering/unknown ids → 422), rejects proposals already
marked applied (409), preserves source ids and facts, and returns only
the selected changes in an `execution_payload`
(`action: apply_training_plan_adjustment`, `user_confirmed: true`).
`applied` is always `false` — the app forwards the payload to the
backend, which owns authorization, final validation, and persistence.

Still open for other action types: profile updates and nutrition
targets. The backend apply endpoint and its ingest contract are
specified in [`docs/backend-integration.md`](docs/backend-integration.md).

## InBody report analyzer prototype (spec §10, Phase 3)

`app/inbody.py` holds the deterministic parts; the vision prompt is in
`Orchestrator.analyze_inbody`. Flow:

1. **Consent** — `InBodyAnalyzeRequest` rejects the request (422) unless
   `consent: true` (user confirms the report is theirs and consents to
   processing).
2. **Preflight** — base64 JPEG/PNG is decoded in memory, magic bytes and
   dimensions are verified without external imaging packages, and
   size/resolution/aspect limits produce deterministic quality issues.
   Low-quality uploads return `quality_insufficient` with zero fields and
   no model call. Only a SHA-256 digest is kept for provenance; image
   bytes are never logged, stored, or echoed back.
3. **Extraction** — requires a vision-capable provider (`gemini` or
   OpenAI-compatible with `AI_VISION=true`). The model returns strict JSON
   candidate rows; the mock provider / no-vision config degrades honestly
   to `vision_unavailable`. Every row is re-normalized in code:
   original `label`/`raw_value`/`raw_unit` preserved, safe unit conversion
   (kg/lb/g, L/mL, % etc.) and plausible ranges checked, segmental fields
   require a valid region. Low confidence (`<0.75`), unparseable/
   unsupported-unit values, out-of-range values, and severe quality flags
   mark the field `uncertain`; unknown or empty rows are ignored, never
   invented. Field ids (`fld_…`) and draft ids (`inb_…`) are
   content-addressed.
4. **Review & correction** — `POST /api/ai/inbody/confirm` is stateless
   and never calls a model or persists: it verifies draft/field integrity
   ids, rejects unknown/duplicate/tampered/empty selections (422),
   re-normalizes user corrections deterministically, requires a valid
   normalized value for every selected field, and returns only confirmed
   fields in a backend-ready `execution_payload`
   (`action: save_inbody_report`, `image_data_included: false`). `saved`
   is always `false`; the app forwards the payload to FormaBackend only
   after the user approves the save.
5. **Comparison** — `POST /api/ai/inbody/compare` is deterministic (no
   model) over caller/backend-supplied **confirmed** reports. Only
   `user_confirmed` numeric fields with equivalent normalized units and
   at least two distinct report dates are compared; unconfirmed,
   same-date, invalid-date and unit-mismatched rows are listed in
   `facts.skipped` and disclosed. Responses always state that
   body-composition devices provide estimates, not diagnoses.

Limitations: no confirmed-report storage/retention/deletion endpoint
exists in FormaBackend yet, so confirmation returns an unapplied payload
and comparison trusts caller-supplied confirmed records. Live vision
extraction accuracy is not covered by offline golden cases (no vision
provider in mock mode); it needs real report fixtures, a vision provider,
and qualified human review before release.

## Video movement analysis prototype (spec §11, Phase 4)

`app/video.py` holds the deterministic parts; the vision prompt is in
`Orchestrator.analyze_video`. Flow:

1. **Consent** — `VideoAnalyzeRequest` rejects the request (422) unless
   `consent: true` and the exercise/camera-view pair is on the supported
   allowlist (squat = side/front; bench_press = front/top;
   overhead_press = side/front).
2. **Preflight** — base64 MP4/WebM is decoded in memory, container magic
   bytes are verified at the documented offsets (ISO `ftyp` at offset 4
   for MP4, EBML head for WebM), and a 48 MB size cap is enforced (413).
   Container/decoding failures return a 422 `VideoError` before any model
   call. Quality issues (`unstable_camera`, `low_light`, `too_short`, …)
   are recorded on a deterministic quality dict. Video bytes are never
   logged, stored, or echoed; only a SHA-256 digest is kept.
3. **Extraction** — requires a video-capable provider (Gemini accepts
   inline data by default). The model returns strict JSON candidate rows;
   the mock / non-video config degrades honestly to
   `pose_unavailable` with zero observations. Every row is re-normalized
   in code: reps are bounded 1–200, ROM compares against the
   exercise/view-specific reference in `_REFERENCE_RANGES` (there is no
   universal ROM standard), compensation rows are labelled "Possible: "
   and treated as possibilities only. Confidence ≤ 0, low confidence
   (`<0.75`), severe quality flags, out-of-range ROM and unparseable
   values mark the observation `uncertain`; unknown features/units are
   dropped with a note, never invented. Observation ids (`obs_…`) and
   draft ids (`vid_…`) are content-addressed over the canonical row and
   sorted deterministically.
4. **Review & correction** — `POST /api/ai/video/confirm` is stateless
   and never calls a model or persists: it verifies draft/observation
   integrity ids, rejects unknown/duplicate/tampered/empty selections
   (422), re-normalizes user corrections (including the ROM reference
   check), and returns only confirmed observations in a backend-ready
   `execution_payload` (`action: save_video_analysis`,
   `video_data_included: false`). `saved` is always `false`; the app
   forwards the payload to FormaBackend only after the user approves the
   save.

Limitations: no video analysis save/list/retention endpoint exists in
FormaBackend yet, so confirmation returns an unapplied payload. Live
extraction accuracy is not covered by offline golden cases (no
video-capable provider in mock mode); it needs real clips, a video
provider, and qualified human review before release.

## Simulated backend for missing endpoints (dev/demo only)

`app/dev_backend.py` is a deliberately small, process-local, in-memory
mimic of the FormaBackend endpoints that are still missing. It exists so
app development can continue end-to-end without waiting for the .NET
side. It is **disabled unless `FORMA_DEV_MOCK_BACKEND=true`**; endpoints
return 404 otherwise, and every simulated response carries
`simulated: true`. It is not production storage and resets on restart.

Mimic endpoints (all require the same auth dependency as other `/api/ai`
routes; state is keyed by the authenticated user id or the dev fallback
when JWT enforcement is off):

- `POST /api/ai/dev/backend/inbody/reports` — accepts the confirmed
  `InBodyExecutionPayload`; rejects unconfirmed fields, missing
  normalized values, invalid dates, and any claim that image bytes are
  included; never stores image bytes (only the SHA-256 digest); dedupes
  identical retries and conflicts on differing fields for the same image
  + date (409); supports `Idempotency-Key` replay.
- `GET /api/ai/dev/backend/inbody/reports` — lists the current user's
  simulated reports (fields + digest + metadata only).
- `DELETE /api/ai/dev/backend/inbody/reports/{id}` — explicit deletion
  scoped to the current user.
- `POST /api/ai/dev/backend/video/analyses` — accepts the confirmed
  video `execution_payload` (save/list mirror for the InBody mimic):
  rejects unconfirmed analyses, empty digests and any claim that video
  bytes are included; never stores video bytes (only the SHA-256
  digest); dedupes identical retries by digest, 409 on different
  observations for the same video + exercise + view; supports
  `Idempotency-Key` replay.
- `GET /api/ai/dev/backend/video/analyses` — lists the current user's
  simulated confirmed analyses (observations + digest + metadata only).
- `DELETE /api/ai/dev/backend/video/analyses/{id}` — explicit deletion
  scoped to the current user.
- `POST /api/ai/dev/backend/training-plan/apply` — accepts the plan
  confirmation `execution_payload`, re-checks stable `change_id` content
  integrity, rejects duplicate/unknown changes and already-applied
  changes (409), supports `Idempotency-Key` replay, and returns an
  applied simulated response with `plan_version`.

The same flag umbrellas the flagged preview reads for still-missing
endpoints (progress, meals, hydration; workouts preview only when the
backend has none), and adds a clearly labelled simulated demo profile
while `GET /api/users/me` is outstanding. The stateless
AI endpoints (`/api/ai/inbody/confirm`, `/api/ai/video/confirm`,
`/api/ai/training/plan-confirmation`)
are unchanged: they still return `saved: false` / `applied: false` and
never call the mimic themselves. When real FormaBackend endpoints land,
the app switches its base URL for those calls; no AI business logic
depends on the mimic.

## Evaluation harness (spec §16)

`app/evaluation` is an offline-first harness with 42 golden cases covering
every Phase 1/2 feature plus Phase 3 deterministic InBody contracts,
Phase 4 deterministic video movement-analysis contracts and the dev
simulated-backend guardrails
(`app/evaluation/cases.py`) and a documented
rubric (`app/evaluation/rubric.py`, [`docs/evaluation.md`](docs/evaluation.md)):

- **Offline mode** (`python -m app.evaluation --mode offline`) forces the
  mock provider, auth off and an unreachable backend; it verifies contract
  shape, hard-coded deterministic facts, provenance/source IDs, preview
  and no-data disclosures, safety post-processing/disclaimers/policy
  patterns, and diagnostics. Live-only model-quality checks are recorded
  as `skip`, never `pass`.
- **Live mode** (`--mode live`) keeps the configured provider/model/key,
  still isolates auth/backend, and additionally requires non-placeholder
  model prose (and qualified-help language in the chat symptom case).
- **Scorecard**: JSON/Markdown output with per-case and per-category
  pass/fail/skip counts, exit code `0` only when every case passes.
  Spec §16 still requires a qualified human reviewer for fitness claims.

The runner applies/restores environment overrides (including preview and
simulated-backend flags for their dedicated cases), clears
settings/provider caches, and resets feedback + simulated-backend state
around each case, so it can run safely next to the normal pytest suite.

## Cost & observability

- Per-request token budget: `SAFETY_MAX_TOKENS_PER_REQUEST`
- Every model call logs `provider / model / latency_ms / in / out`
  (metadata only — never user content, per spec §15).
- `Diagnostics` (in `app/schemas`) is the shape for future persisted
  traces of every generated insight (spec §14 envelope).

## Dev environment notes

- Python 3.11, deps in `pyproject.toml` (FastAPI, pydantic v2, httpx,
  PyJWT). No LLM SDK is pinned — providers are thin REST clients.
- `AUTH_ENFORCE_JWT=false` + `FORMA_DEV_USER_ID` for local-only work.
- `FORMA_DEV_SAMPLE_WORKOUTS=true` seeds a 3-session preview history
  (`app/workouts.py`) for workout review and chat's `recent_workouts`
  scope when the backend account has no logged workouts yet (`GET
  /api/workouts` has shipped). The data is
  synthetic and always flagged PREVIEW in `limitations`; never enable it
  in a deployed environment.
- `FORMA_DEV_SAMPLE_PROGRESS=true` does the same for progress insights
  (`app/progress.py`, 4 weeks of synthetic weight/waist readings).
- Coaching check-ins are opt-in per request (`opted_in: true`); the dev
  preview flags above only supply training/measurement domains, never
  meal/water preview data, and missing domains are disclosed instead of
  filled.
- The service never writes; it is stateless. Chat accepts optional
  client-supplied `history` (`AIMessage` turns, bounded, role-filtered)
  for multi-turn context; conversation storage/retention remains an open
  product decision (spec §18).
