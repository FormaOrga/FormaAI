# Backend integration handoff (FormaAI ⇄ FormaBackend)

This is the concrete checklist for the ASP.NET Core side to connect the AI
service. The AI service already calls the endpoints below and degrades
gracefully while they are missing (client-supplied payloads or clearly
flagged dev preview samples), so every item can land independently.

## 0. Configuration the AI service needs

| Env (FormaAI) | Must match FormaBackend | Notes |
| --- | --- | --- |
| `FORMA_API_URL` | API base URL | e.g. `http://localhost:5106` |
| `AUTH_SECRET` | `JwtSettings:Secret` | Same HS256 signing key |
| `AUTH_ISSUER` | `JwtSettings:Issuer` (`FormaApi`) | default already matches |
| `AUTH_AUDIENCE` | `JwtSettings:Audience` (`FormaClient`) | default already matches |

The AI service validates the user's Bearer JWT with that shared key and
forwards the **same** Bearer token on every backend call, so all ownership
filtering stays in FormaBackend (every endpoint below must scope reads to
the authenticated `ClaimTypes.NameIdentifier`). The AI service never
writes user data.

Set `AUTH_ENFORCE_JWT=false` only for local dev; keep `FORMA_DEV_SAMPLE_*`
flags false in deployed environments (they serve synthetic PREVIEW data).
The same applies to `FORMA_DEV_MOCK_BACKEND=true`, which enables the
dev-only in-memory mimic endpoints described below so app development can
continue before the corresponding .NET endpoints ship.

## 1. Immediate fixes/decisions in FormaBackend — status

1. ~~**Route prefix mismatch.**~~ **DONE (FORMA-17, KI-13).** All
   controllers now use the `api/` prefix.
2. ~~**`GetWorkoutById` binding bug.**~~ **DONE (FORMA-21, KI-05).** The
   route parameter is bound from the route again; ownership is enforced
   server-side (404 for foreign ids, FORMA-25/KI-18). CI, Docker, CORS and
   a unified error shape also landed (FORMA-13/14/15/16, KI-12/KI-22).

## 2. Endpoint checklist (priority order)

All response examples are JSON (ASP.NET Core camelCase default). The AI
service's parsers are lenient about extra fields and camelCase vs
snake_case; exact required fields are listed.

### P0 — `GET /api/workouts` (workout review, chat workout scope) — SHIPPED (FORMA-22, KI-06/KI-16)

Shipped as paged `GET /api/workouts?page=N&pageSize=N` (max
`pageSize=50`). The AI service parses this shape directly (camelCase
`WorkoutSummaryResponse` rows), so workout review, chat `scope.
recent_workouts`, training-plan suggestions and coaching's training domain
now run on real data; the `FORMA_DEV_SAMPLE_WORKOUTS` preview kicks in
only when the account has no workouts / the backend is unreachable.

Shipped response shape (the AI service parses exactly this):

```json
{
  "workouts": [
    {
      "id": "guid",
      "date": "2026-12-21T18:00:00Z",
      "startTime": "2026-12-21T18:00:00Z",
      "endTime": "2026-12-21T19:00:00Z",
      "durationMinutes": 58,
      "notes": "felt strong",
      "totalExercises": 4,
      "totalSets": 15
    }
  ],
  "totalCount": 1,
  "page": 1,
  "pageSize": 20
}
```

- The summary rows do **not** include per-exercise detail yet; per-set /
  per-exercise rows are only on `GET /api/workouts/{id}`. Optionally, add
  an `exercises[]` array to the list response (fold from
  `WorkoutExercise.Sets`: `totalVolume = sum(reps × weight)`, `bestSet =
  max(reps × weight)`, `rpeMax = max(RPE)`) — that would unlock
  volume/top-exercise/muscle-emphasis facts without extra round-trips.
  Without it, review still shows session counts, sets and duration.
- Unblocks (now live): `POST /api/ai/insights/workouts`,
  `POST /api/ai/training/plan-suggestion`, `POST /api/ai/coaching/check-in`
  (training domain), chat `scope.recent_workouts`, and the
  `training_plan_suggestion` skill.
- Dev fallback (only when the account has no workouts / the backend is
  unreachable): `FORMA_DEV_SAMPLE_WORKOUTS=true` (flagged PREVIEW).

### P0 — `GET /api/exercises` (exercise comparison, muscle emphasis) — SHIPPED (FORMA-20, KI-04)

Optional query `?muscle=<Muscle enum>` filters by muscle. The AI service
parses the shipped shape directly, so the live catalogue is used for
comparison, muscle emphasis, and chat `scope.exercises`; the offline
seed mirror (same data as `DataSeeder.cs`) is only a fallback when the
endpoint is unreachable or malformed.

Shipped response shape — a **bare JSON array** (no wrapper object):

```json
[
  {
    "id": "guid",
    "name": "Barbell Bench Press",
    "equipment": "Barbell",
    "difficulty": "Intermediate",
    "muscles": [
      { "muscle": 1, "muscleName": "SternocostalHead", "percentageContribution": 60 }
    ]
  }
]
```

- Note the difference from the earlier proposal: the array is not wrapped
  in `{ "exercises": [...] }`, the muscle rows are `muscles[]` (not
  `muscleInvolvements[]`), and each row also carries a `muscleName` display
  label (currently the PascalCase `Muscle` enum member name, e.g.
  `SternocostalHead`), which the AI service keeps (useful for display; the
  numeric `muscle` enum value remains the source of truth).
- `muscle` is the numeric `Muscle` enum value (ASP.NET default), which is
  what the AI service matches against. If JSON enum serialization ever
  changes to strings project-wide, tell us so we can map names.
- Unblocks (now live): live exercise catalogue for comparison, workout
  muscle emphasis, chat `scope.exercises`.

### P1 — `GET /api/users/me` (chat profile context)

- Response:
  ```json
  {
    "userId": "guid",
    "email": "user@example.com",
    "goal": 3,
    "goalName": "BuildMuscle",
    "trainingSince": "2025-01-10T00:00:00Z",
    "equipment": []
  }
  ```
- Required: `userId` (or `id`) and `goal` numeric (`Goal` enum). Optional:
  `trainingSince`, `equipment` (not on the `User` entity today — an empty
  list is fine).
- Unblocks: chat `scope.user_profile` (goal-aware answers) and defaults in
  insight endpoints.

### P1 — `GET /api/meals` (nutrition insights, chat nutrition scope)

Entities `Meal` / `MealFoodItem` / `FoodItem` exist; no controller.

- Query: `from`/`to` or `days`; only the caller's meals.
- Response — either a proposed DTO or the entity shape; both are parsed:
  ```json
  {
    "meals": [
      {
        "id": "guid",
        "loggedAt": "2026-12-21T08:15:00Z",
        "type": 0,
        "notes": null,
        "mealFoodItems": [
          {
            "quantityGrams": 100,
            "foodItem": {
              "name": "Oats",
              "calories": 380,
              "protein": 13,
              "carbohydrates": 67,
              "fats": 7
            }
          }
        ]
      }
    ]
  }
  ```
- `FoodItem` values are per 100 g; `type` may be the numeric `MealType`
  enum (0–3) or a string (`"Breakfast"`, `"Lunch"`, `"Dinner"`, `"Snack"`).
- Unblocks: `POST /api/ai/insights/nutrition` live data, coaching check-in
  nutrition domain (no preview fallback there) + chat `scope.nutrition`.

### P1 — `GET /api/hydration` (hydration insights, chat hydration scope)

Entity `WaterIntake` exists; no controller.

- Response:
  ```json
  {
    "water": [
      { "id": "guid", "loggedAt": "2026-12-21T09:00:00Z", "amountMl": 250 }
    ]
  }
  ```
- Unblocks: `POST /api/ai/insights/hydration` live data, coaching check-in
  hydration domain (no preview fallback there) + chat `scope.hydration`.

### P2 — `GET /api/progress` (progress insights, chat progress scope)

No measurement entity exists in FormaBackend yet (`User.Weight` is a single
current value, not dated history). New entity + endpoint proposed:

- Suggested entity: `ProgressEntry { Id, UserId, Date (DateOnly/DateTime),
  Metric (string), Value (double) }`.
- `metric` is a unit-suffixed key so series stay comparable:
  `weight_kg`, `waist_cm`, `body_fat_pct`, etc.
- Response:
  ```json
  {
    "entries": [
      { "id": "guid", "date": "2026-12-21", "metric": "weight_kg", "value": 81.0 }
    ]
  }
  ```
- Unblocks: `POST /api/ai/insights/progress` live data, coaching check-in
  progress domain + chat `scope.progress`.
- Dev fallback today: `FORMA_DEV_SAMPLE_PROGRESS=true` (flagged PREVIEW).

### P3 — feedback sink (optional)

`POST /api/ai/feedback` is currently an in-process bounded ring buffer with
metadata-only logging (feature, helpfulness, optional `failure_category`,
comment-present boolean; comment text is never stored) and
`GET /api/ai/feedback/review` exposes a redacted aggregate review plus
recurring-failure candidates for manual golden-case review. If the backend
adds a feedback table/endpoint, the AI service can route writes there; not
needed for any user-facing feature yet. Feedback resets when the AI service
process restarts.

### P1 — training-plan apply endpoint (executes confirmed proposals)

The AI service now has the full agentic *propose → confirm* half:
`POST /api/ai/training/plan-suggestion` returns a typed proposal with
stable `change_id`s, and `POST /api/ai/training/plan-confirmation`
validates the user's selected ids and returns a backend-ready
`execution_payload` (still `applied: false`). The AI service never calls
the backend write itself; the app posts the payload after the user
confirms. FormaBackend needs to add the write/apply endpoint that owns
authorization, final validation, and persistence.

**Dev mimic available now:** with `FORMA_DEV_MOCK_BACKEND=true`, the AI
service exposes `POST /api/ai/dev/backend/training-plan/apply` as an
in-memory stand-in for this endpoint (same payload shape as
`execution_payload`, `Idempotency-Key` replay, stable change-id integrity
checks, `simulated: true`, `applied: true`, `plan_version`). It is
process-local and resets on restart; when the real endpoint below ships,
point the app at FormaBackend instead.

Proposed endpoint (path negotiable — this is the contract seam):

`POST /api/training-plan/apply` with the user's Bearer JWT.

Request body (the app forwards `execution_payload`; ASP.NET camelCase
shown, the AI response uses snake_case per its own API convention):

```json
{
  "action": "apply_training_plan_adjustment",
  "proposalType": "training_plan_adjustment",
  "selectedChangeIds": ["chg_5c75de9d66edfec0"],
  "changes": [
    {
      "changeId": "chg_5c75de9d66edfec0",
      "area": "progression",
      "current": "Latest session volume +13.3% vs earlier average",
      "proposed": "Keep the same exercise selection and progress conservatively ...",
      "rationale": "Latest session volume was +13.3% above the earlier average ...",
      "groundedOn": ["volume_trend.volume_change_pct"],
      "requiresUserConfirmation": true
    }
  ],
  "sourceRecordIds": ["guid-w1", "guid-w2"],
  "facts": { "window_days": 28, "workout_count": 2 },
  "userConfirmed": true
}
```

- Ownership: derive the user from the JWT `sub` claim; never accept a
  `userId` from the body. Verify any referenced workouts/plan belong to
  that user.
- Final validation: the AI service's `change_id` content check detects
  accidental/tampered ids, but it is **not** an authorization boundary
  (the algorithm is public and proposals are stateless). The backend must
  independently validate `action`, change areas, ownership, and any plan
  version/staleness rules before writing.
- Idempotency: accept an optional `Idempotency-Key`/selected change ids
  so retries do not apply the same adjustment twice; reject stale
  proposals with `409 Conflict`.
- Response on success (only after the write commits):
  ```json
  {
    "applied": true,
    "appliedChangeIds": ["chg_5c75de9d66edfec0"],
    "planVersion": 3,
    "appliedAt": "2026-12-22T09:00:00Z"
  }
  ```
- The AI service never sets `applied: true`; only this backend response
  may mark a change applied. `400`/`409`/`422` responses should carry a
  short machine-readable reason so the app can keep the proposal open.
- Until this endpoint exists, the app can display confirmed changes as
  pending and must not claim they were saved.

### P1 — InBody report storage, retention & deletion (Phase 3 prototype)

The AI service now ships the full *extract → review → confirm* contract for
InBody reports: `POST /api/ai/inbody/analyze` (consent + image preflight +
vision-extracted candidate fields), `POST /api/ai/inbody/confirm`
(stateless validation/correction returning a backend-ready
`execution_payload`, always `saved: false`), and `POST /api/ai/inbody/compare`
(deterministic comparison of caller-supplied **confirmed** dated reports).
The AI service never stores report images or confirmed records; there is
no backend InBody entity/endpoint yet. FormaBackend needs to own storage,
ownership checks, retention, and deletion (spec §10).

**Dev mimic available now:** with `FORMA_DEV_MOCK_BACKEND=true`, the AI
service exposes in-memory stand-ins so the full InBody flow can run
today:

- `POST /api/ai/dev/backend/inbody/reports` — accepts the confirmed
  execution payload (snake_case as returned by `/api/ai/inbody/confirm`),
  validates confirmed fields/normalized values/ISO date, rejects image
  data, dedupes identical retries, supports `Idempotency-Key`, and returns
  `simulated: true`, `saved: true`, `created`, and the stored report.
- `GET /api/ai/dev/backend/inbody/reports` — lists the current user's
  simulated confirmed reports (no image bytes).
- `DELETE /api/ai/dev/backend/inbody/reports/{id}` — explicit deletion
  scoped to the current user.
- The same flag also turns on flagged preview reads for still-missing
  GET endpoints (progress, meals, hydration) and a simulated user
  profile while `GET /api/users/me` is outstanding.

The mimic stores only confirmed fields + the SHA-256 digest in process
memory and resets on restart; it is not real retention/storage. When the
real endpoints below ship, the app switches to FormaBackend.

Proposed endpoint (paths negotiable — contract seam):

`POST /api/inbody/reports` with the user's Bearer JWT. The app forwards the
confirmed `execution_payload` (ASP.NET camelCase shown; the dev mimic
accepts the FormaAI snake_case execution payload as-is):

```json
{
  "action": "save_inbody_report",
  "imageSha256": "be8351a0...",
  "reportDate": "2026-12-20",
  "deviceModel": "InBody 270",
  "fields": [
    {
      "fieldId": "fld_91a8b8cca0c39a14",
      "field": "weight_kg",
      "region": null,
      "label": "Weight",
      "rawValue": "176.37",
      "rawUnit": "lb",
      "normalizedValue": 80.0,
      "normalizedUnit": "kg",
      "confidence": 0.96,
      "status": "extracted",
      "notes": [],
      "userConfirmed": true,
      "userCorrected": false
    }
  ],
  "userConfirmed": true,
  "imageDataIncluded": false
}
```

- Ownership: derive the user from the JWT `sub`/NameIdentifier claim; never
  accept a `userId` from the body. Reject unknown `action` or unconfirmed
  fields (`userConfirmed` must be true for stored values).
- Validation: keep raw value/unit alongside normalized value/unit and the
  user-correction audit note (`original_extracted:…`, `user_corrected`).
  Validate `reportDate` as ISO date (YYYY-MM-DD) when present; allow absent
  dates but flag the record as non-comparable until corrected. Validate
  field names against the supported whitelist and plausible ranges again
  server-side; the AI-side range checks are not an authorization/security
  boundary.
- Idempotency: accept an optional `Idempotency-Key` or dedupe by
  `(userId, imageSha256, reportDate)` so retries do not save duplicates.
  The app must not treat a confirmation response as saved until this
  endpoint commits and returns `saved: true` (or `created: true`).
- Image retention: the confirmation payload intentionally excludes image
  bytes (`imageDataIncluded: false`), only the SHA-256 digest. If the
  product keeps the original photo, the **backend** must own that upload/
  storage and expose explicit retention/deletion; the AI service does not
  persist images. Document retention period, encryption, and deletion
  propagation to any derived candidates.
- Read/delete endpoints: `GET /api/inbody/reports` (dated, confirmed
  records for comparison) and `DELETE /api/inbody/reports/{id}` (explicit
  user deletion, including any stored image/report artifacts). The app can
  pass returned confirmed records to `POST /api/ai/inbody/compare`; only
  fields with `userConfirmed: true` and compatible normalized units are
  compared.
- Safety copy: responses must present device readings as estimates, not
  diagnoses; no AI service comparison substitutes for medical advice.

### P1 — Video analysis storage, retention & deletion (Phase 4 prototype)

The AI service now ships the full *extract → review → confirm* contract for
exercise-form videos: `POST /api/ai/video/analyze` (consent + MP4/WebM
container preflight + exercise/camera-view allowlist + vision-extracted
candidate movement observations) and `POST /api/ai/video/confirm`
(stateless validation/correction returning a backend-ready
`execution_payload`, always `saved: false`). The AI service never stores
video bytes or confirmed observations; there is no backend video-analysis
entity/endpoint yet. FormaBackend needs to own storage, ownership checks,
retention (including raw-video retention), and deletion (spec §11).

**Dev mimic available now:** with `FORMA_DEV_MOCK_BACKEND=true`, the AI
service exposes in-memory stand-ins so the full video flow can run today:

- `POST /api/ai/dev/backend/video/analyses` — accepts the confirmed
  execution payload (snake_case as returned by `/api/ai/video/confirm`),
  validates confirmed observations/normalized values, rejects video data
  uploads, dedupes identical retries by digest, conflicts on differing
  observations for the same video + exercise + view (409), and supports
  `Idempotency-Key`.
- `GET /api/ai/dev/backend/video/analyses` — lists the current user's
  simulated confirmed analyses (no video bytes).
- `DELETE /api/ai/dev/backend/video/analyses/{id}` — explicit deletion
  scoped to the current user.

Proposed endpoint (paths negotiable — contract seam):

`POST /api/video/analyses` with the user's Bearer JWT. The app forwards the
confirmed `execution_payload` (ASP.NET camelCase shown; the dev mimic
accepts the FormaAI snake_case execution payload as-is):

```json
{
  "action": "save_video_analysis",
  "videoSha256": "f7cd6e13...",
  "exercise": "squat",
  "cameraView": "side",
  "observations": [
    {
      "observationId": "obs_001f9c1af8bfc348",
      "feature": "reps",
      "label": "Squat reps",
      "rawValue": "8",
      "rawUnit": "reps",
      "normalizedValue": 8,
      "normalizedUnit": "reps",
      "confidence": 0.82,
      "status": "extracted",
      "notes": [],
      "userConfirmed": true,
      "userCorrected": false
    }
  ],
  "userConfirmed": true,
  "videoDataIncluded": false
}
```

- Ownership: derive the user from the JWT `sub`/NameIdentifier claim; never
  accept a `userId` from the body. Reject unknown `action` or
  unconfirmed observations (`userConfirmed` must be true for stored
  values).
- Validation: keep raw value/unit alongside normalized value/unit and the
  user-correction audit note (`original_extracted:…`, `user_corrected`).
  Re-validate exercise/camera-view pairs and the feature set server-side
  against the same allowlist the AI side enforces; AI-side checks are not
  an authorization/security boundary.
- Idempotency: accept an optional `Idempotency-Key` or dedupe by
  `(userId, videoSha256, exercise, cameraView)` so retries do not save
  duplicates. The app must not treat a confirmation response as saved
  until this endpoint commits and returns `saved: true` (or
  `created: true`).
- Video retention: the confirmation payload intentionally excludes video
  bytes (`videoDataIncluded: false`), only the SHA-256 digest. If the
  product keeps the original clip, the **backend** must own that upload/
  storage and expose explicit retention/deletion; the AI service does not
  persist video. Document retention period, encryption, and deletion
  propagation to any derived observations.
- Read/delete endpoints: `GET /api/video/analyses` and
  `DELETE /api/video/analyses/{id}` (explicit user deletion, including any
  stored clip artifacts).
- Safety copy: responses must present movement observations as
  approximate, confidence-tagged estimates from a single camera view —
  never as biomechanics/injury risk, and ROM ranges as exercise-specific
  prototype references, not universal joint standards.

## 3. What already works without backend changes

- Chat, exercise comparison, nutrition/hydration/workout/progress insights,
  optional coaching check-ins, training-plan proposals/confirmations,
  InBody analyze/confirm/compare, video analyze/confirm and supplement
  info all run with zero keys (mock provider) and zero backend
  availability (graceful `limitations` notes). InBody analysis degrades
  honestly to `vision_unavailable` on the mock/non-vision provider (set
  `AI_VISION=true` for an OpenAI-compatible vision model; Gemini supports
  inline images by default). Video analysis degrades honestly to
  `pose_unavailable` on the mock/non-video provider (Gemini supports
  inline videos by default).
- With `FORMA_DEV_MOCK_BACKEND=true`, missing backend writes/reads can be
  exercised against the flagged in-memory mimic endpoints under
  `/api/ai/dev/backend/*` (InBody report save/list/delete, video analysis
  save/list/delete, plan apply) plus
  preview reads; all such responses carry `simulated: true` or PREVIEW
  limitations and reset on restart.
- Client-supplied payloads work today for every insight endpoint (and chat
  `context`, nutrition/hydration meals/entries, workouts, progress
  `entries`, exercise catalogue via `payload.exercises` skill).
- The offline exercise mirror is now only a fallback: the live
  `GET /api/exercises` catalogue is used whenever reachable (KI-04
  shipped), and the mirror is used with a transparency note when the
  endpoint is unreachable or malformed.
- Live paged `GET /api/workouts` is parsed directly (KI-06 shipped); the
  PREVIEW sample only kicks in when the account has no workouts or the
  backend is unreachable.
- The new endpoints above need **no request changes** on the AI side: paths
  and parsers are already in `app/context/__init__.py`.

## 4. Smoke-testing from the FormaAI repo

```bash
cd /workspace/FormaAI
PYTHONPATH=. uv run pytest -q          # fully offline suite
AI_PROVIDER=mock AUTH_ENFORCE_JWT=false AUTH_SECRET="" \
  PYTHONPATH=. uv run python -m uvicorn app.main:app --port 8111
```

Then `POST http://localhost:8111/api/ai/insights/workouts` etc. with
`FORMA_API_URL` pointing at a running FormaBackend and a real Bearer token
(`AUTH_ENFORCE_JWT=true`, `AUTH_SECRET` matching `JwtSettings:Secret`).
