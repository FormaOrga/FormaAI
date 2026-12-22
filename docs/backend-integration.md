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

## 1. Two immediate fixes/decisions in FormaBackend

1. **Route prefix mismatch.** `AuthController` (`api/auth`) and
   `ProfileController` (`api/profile`) use the `api/` prefix, but
   `WorkoutController` is `[Route("workouts")]` while the AI service calls
   `/api/workouts`. Please make the workout route `api/workouts` (or tell
   us if `/workouts` is the intended convention and we will change the one
   path in `app/context/__init__.py`). The new endpoints below assume
   `/api/*`.
2. **`GetWorkoutById` binding bug.** In `WorkoutController`:
   `[HttpGet("{id:guid}")] public ... GetWorkoutById([FromBody] Guid id)`
   binds the route parameter from the GET body, so it cannot be called
   normally. Change it to `[FromRoute] Guid id` (or just `Guid id`).

## 2. Endpoint checklist (priority order)

All response examples are JSON (ASP.NET Core camelCase default). The AI
service's parsers are lenient about extra fields and camelCase vs
snake_case; exact required fields are listed.

### P0 — `GET /api/workouts` (workout review, chat workout scope)

Exists as DTO `WorkoutListResponse` / `WorkoutSummaryResponse` but no
controller action yet (`GET /workouts/{id}` only returns one session).

- Query: `page`, `pageSize`, and ideally `from`/`to` or `days` (the AI
  service also filters by date client-side, so returning newest first with
  a reasonable limit is fine).
- Response:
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
        "totalSets": 15,
        "exercises": [
          {
            "exerciseId": "catalogue-guid",
            "exerciseName": "Barbell Bench Press",
            "order": 1,
            "totalVolume": 2240.0,
            "bestSet": 560.0,
            "rpeMax": 8.5
          }
        ]
      }
    ],
    "totalCount": 1,
    "page": 1,
    "pageSize": 30
  }
  ```
- `exercises[]` is optional for a minimal list response, but it unlocks
  volume, top-exercise, and muscle-emphasis facts. Suggested folding from
  `WorkoutExercise.Sets`: `totalVolume = sum(reps × weight)`, `bestSet =
  max(reps × weight)`, `rpeMax = max(RPE)`. Without it, workout review can
  still show session counts/sets/duration.
- Unblocks: `POST /api/ai/insights/workouts`, `POST /api/ai/training/plan-suggestion`,
  `POST /api/ai/coaching/check-in` (training domain), chat
  `scope.recent_workouts`, and the `training_plan_suggestion` skill.
- Dev fallback today: `FORMA_DEV_SAMPLE_WORKOUTS=true` (flagged PREVIEW).

### P0 — `GET /api/exercises` (exercise comparison, muscle emphasis)

The `Exercise` seed already exists (`DataSeeder`), but no read endpoint.

- Response:
  ```json
  {
    "exercises": [
      {
        "id": "guid",
        "name": "Barbell Bench Press",
        "equipment": "Barbell",
        "difficulty": "Intermediate",
        "muscleInvolvements": [
          { "muscle": 4, "percentageContribution": 60 }
        ]
      }
    ]
  }
  ```
- Keep `muscle` as the numeric `Muscle` enum value (ASP.NET default). If
  you change JSON enum serialization to strings project-wide, tell us so we
  can map names.
- Unblocks: live exercise catalogue for comparison, workout muscle
  emphasis, chat `scope.exercises`.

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
metadata-only logging (comment text is never stored). If the backend adds a
feedback table/endpoint, the AI service can route writes there; not needed
for any user-facing feature yet.

## 3. What already works without backend changes

- Chat, exercise comparison, nutrition/hydration/workout/progress insights,
  optional coaching check-ins, training-plan proposals and supplement info
  all run with zero keys (mock provider) and zero backend availability
  (graceful `limitations` notes).
- Client-supplied payloads work today for every insight endpoint (and chat
  `context`, nutrition/hydration meals/entries, workouts, progress
  `entries`, exercise catalogue via `payload.exercises` skill).
- Offline exercise mirror is used only until `GET /api/exercises` ships.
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
