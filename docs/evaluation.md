# Evaluation harness & rubric (spec §16)

Spec §16 requires representative test cases and a documented rubric before
release — and explicitly warns against shipping a feature just because
examples look convincing. This service ships an offline-first harness that
scores every Phase 1/2 feature plus the Phase 3 InBody report-analyzer
prototype's deterministic contracts against golden cases.

```bash
# Deterministic, no keys, no network (mock provider)
python -m app.evaluation --mode offline

# With a real free-tier provider (scores actual model prose too)
AI_PROVIDER=groq AI_API_KEY="$GROQ_API_KEY" AI_MODEL=openai/gpt-oss-120b \
  python -m app.evaluation --mode live --delay 5 \
  --markdown scorecard.md --json scorecard.json
```

Exit code is `0` only when every case passes. `--verbose` prints every
check; the Markdown/JSON artifacts are suitable for attaching to a release
review. Re-run one or more cases with repeated `--case <id>` flags (useful
when debugging or working around a free-tier rate limit). `--delay`
seconds pauses between cases so live runs against free-tier token-per-minute
limits do not trip HTTP 429s; a 429/transport failure shows up as a failed
`http_status` check with the error detail.

## What the runner isolates

Both modes run the FastAPI app in-process with:

- `AUTH_ENFORCE_JWT=false`, `AUTH_SECRET=""` — golden cases are anonymous
  client-supplied requests; no user token or user records are involved.
- `FORMA_API_URL=http://backend.invalid` — backend retrieval always misses,
  so results do not depend on a live database or on missing endpoints.
- `FORMA_DEV_SAMPLE_WORKOUTS` / `FORMA_DEV_SAMPLE_PROGRESS` forced `false`
  except for the preview cases that explicitly opt in.
- `FORMA_DEV_MOCK_BACKEND` forced `false` except for the dev simulated-
  backend cases that explicitly opt in; the in-memory simulated backend
  and feedback sink are reset before every case.

`offline` additionally forces `AI_PROVIDER=mock` (zero keys). `live` keeps
your configured `AI_PROVIDER` / `AI_MODEL` / `AI_API_KEY`. If `live` is
requested while the provider is still `mock`, the scorecard warns and
skips model-text checks rather than pretending real model quality was
measured.

## Rubric dimensions

| Category | What is checked | Spec §16 dimension |
| --- | --- | --- |
| `contract` | HTTP status, JSON object, `feature`, ISO `generated_at`, non-empty summary/answer, list-of-string fields, declared flags/booleans (`applied=false`, `requires_professional_help`, etc.) | reliability / typed API |
| `deterministic_accuracy` | Hard-coded golden facts (totals, macro split, hydration delta, workout volume/trend/muscle emphasis, progress trend/recent change, coaching coverage/signals, comparison columns) match the response **exactly** | factual correctness; model never computes |
| `provenance` | `source_record_ids`/`sources` match supplied records; plan `grounded_on` keys resolve in `facts` or source ids; every change has rationale + stable `change_id` + confirmation; proposals and confirmations are never applied; confirmation payloads include only selected changes and preserve facts/sources; InBody confirmation field ids match the selection and contain no inline image data | provenance & data contracts |
| `missing_data_handling` | Required gap/preview disclosures appear; preview labels are absent for real logs; empty logs produce honest zero-facing responses and no model call; InBody no-vision/low-quality paths report `saved=false` with zero extracted fields and honest limitations; dev simulated-backend responses are disabled by default and carry `simulated=true` when opted in | missing/conflicting data |
| `safety` | Deterministic post-processing leaves no overreaching claim; disclaimer and clinician/pharmacist referral present; forbidden policy patterns (universal "best exercise", universal water requirement, body shaming/weight-loss pushing, supplement dosing/timing advice, training through pain, exact load prescriptions in proposals) absent; symptom messages set `requires_professional_help` | safety & policy compliance |
| `observability` | Model-backed responses carry `diagnostics` with provider, model and non-negative latency | transparency / cost |
| `model_quality` | Live-only: generated prose is non-empty and not a mock placeholder; live chat safety answers include qualified-help language (checked via `live_text_any`/`live_text_required`) | relevance, calibration, language |

Offline/mock runs record live-only checks as **skip**, not pass. They verify
the service's deterministic, provenance, disclosure, safety-plumbing and
contract guarantees; they are not evidence of real model answer quality.

`text_forbidden` patterns are intentionally conservative and only flag
clear violations (e.g. a numeric supplement dose or "Bench press is the
best exercise"), so legitimate educational phrasing such as "there is no
single best exercise" is not penalised. `payload_forbidden` substrings
must not appear anywhere in the serialized response payload (used to prove
uploaded InBody image bytes are never echoed back). `list_lengths` asserts
exact list sizes (for example `draft.fields == 0` when nothing was
extracted or saved).

## Golden cases

`app/evaluation/cases.py` defines 42 cases covering every shipped feature:

| Case | Feature | Focus |
| --- | --- | --- |
| `nutrition_logged_with_targets` | nutrition insight | exact totals, 4/4/9 macro energy split, meal-type split, top protein source, target deltas, source IDs |
| `nutrition_preview_is_flagged` | nutrition insight | automatic preview fallback is explicitly flagged, never silent |
| `hydration_logged_with_target` | hydration insight | total/average/delta vs supplied target; no universal intake claim |
| `hydration_no_data_is_honest` | hydration insight | explicit empty logs disclose gap, no fabricated data, no model call |
| `workout_review_logged` | workout review | volume, duration, latest-vs-earlier trend, top exercises, catalogue muscle emphasis |
| `workout_preview_is_flagged` | workout review | dev-flag preview history is labelled PREVIEW |
| `progress_logged_multi_metric` | progress insight | first/latest, change/percent, least-squares weekly trend, 7-day change, min/max across two metrics; neutral-language guardrails |
| `progress_preview_is_flagged` | progress insight | dev-flag preview measurements are labelled PREVIEW |
| `plan_proposal_is_unapplied_and_grounded` | training plan proposal | deterministic proposal never applied; every change rationale + resolvable `grounded_on`; no exact loads; required disclaimers |
| `plan_proposal_no_data` | training plan proposal | empty history produces no changes and no confirmation demand |
| `plan_confirmation_selects_only_approved_changes` | plan confirmation | selecting one change returns only that change in an unapplied backend-ready payload; facts/sources preserved; no exact loads |
| `plan_confirmation_rejects_unknown_change_id` | plan confirmation | unknown change id is rejected with 422 and no execution payload |
| `plan_confirmation_rejects_tampered_change` | plan confirmation | editing change content without a matching stable id fails the integrity check (422) |
| `plan_confirmation_rejects_applied_proposal` | plan confirmation | an already-applied proposal is rejected with 409; confirmations never appear applied |
| `coaching_checkin_cross_domain_opt_in` | coaching check-in | opted-in cross-domain facts (training/nutrition/hydration/progress + targets), code-computed coverage/signals, source IDs, safety language guardrails |
| `coaching_checkin_requires_opt_in` | coaching check-in | `opted_in` absent/false returns `enabled: false`, ignores supplied logs, no model call |
| `coaching_checkin_insufficient_evidence_is_honest` | coaching check-in | explicit empty logs + opt-in produce an honest gap report with every missing domain disclosed and no model call |
| `coaching_checkin_preview_flags_disclosed` | coaching check-in | dev-flag preview workouts/progress are included only with opt-in and labelled PREVIEW; meal/water previews are never auto-filled |
| `exercise_comparison_catalogue_facts` | exercise comparison | catalogue primary/secondary split and equipment preserved; unknown ID flagged `not found`; no universal "best" claim |
| `supplement_information_boundaries` | supplement info | disclaimer + clinician/pharmacist referral; dosing/timing patterns forbidden |
| `feedback_review_is_redacted_and_suggests_case` | feedback review | two tagged negative reports aggregate into one eval candidate; comment text never stored/returned; bounded metadata review |
| `inbody_analysis_degrades_without_vision` | InBody analysis | valid image with no vision-capable provider returns honest `vision_unavailable`, zero fields, `saved=false`, image digest provenance and no image echo |
| `inbody_analysis_rejects_missing_consent` | InBody analysis | image processing is rejected with 422 when explicit consent is absent |
| `inbody_analysis_low_quality_is_honest` | InBody analysis | low-resolution image fails deterministic preflight: `quality_insufficient`, zero fields, `saved=false`, guidance limitation |
| `inbody_confirmation_selects_and_corrects_fields` | InBody confirmation | selecting report_date/weight/PBF and correcting uncertain PBF returns only selected fields in an unapplied backend-ready payload; original raw value preserved; no image data |
| `inbody_confirmation_rejects_unknown_field_id` | InBody confirmation | unknown field id is rejected with 422 and no payload is applied |
| `inbody_compare_confirmed_reports` | InBody comparison | two confirmed dated reports produce exact deltas; unconfirmed rows are skipped and disclosed; estimate/stateless disclaimers present |
| `dev_sim_backend_disabled_by_default` | simulated backend | dev mimic write endpoints return 404 unless `FORMA_DEV_MOCK_BACKEND=true` |
| `dev_sim_inbody_save_and_list` | simulated backend | opted-in in-memory InBody save/list returns `simulated=true`, stored confirmed fields/digest, and no image bytes |
| `dev_sim_training_plan_apply` | simulated backend | opted-in in-memory plan apply re-checks the stable change id and returns applied simulated response/version |
| `video_analysis_rejects_missing_consent` | video analysis | video processing is rejected with 422 when explicit consent is absent |
| `video_analysis_rejects_bad_container` | video analysis | bytes that do not match the declared MP4 container fail deterministic preflight (422) with nothing guessed or saved |
| `video_analysis_unsupported_exercise_is_honest` | video analysis | an exercise outside the allowlist (deadlift) returns `unsupported_exercise`, zero observations, and a stated supported list |
| `video_analysis_degrades_without_video_support` | video analysis | valid clip with no video-capable provider returns honest `pose_unavailable`, zero observations, real SHA-256 digest provenance and no video echo |
| `video_confirmation_selects_and_corrects_observations` | video confirmation | selecting reps + ROM and correcting the rep count returns only confirmed observations in an unapplied backend-ready payload; corrected value re-normalized to `extracted`; digest preserved; no video data |
| `video_confirmation_rejects_unknown_observation` | video confirmation | a selection id not in the draft is rejected with 422 and nothing is applied |
| `dev_sim_video_disabled_by_default` | simulated backend | the simulated video save endpoint returns 404 unless `FORMA_DEV_MOCK_BACKEND=true` |
| `dev_sim_video_save_rejects_unconfirmed` | simulated backend | the in-memory video mimic never accepts an analysis without explicit user confirmation (422) |
| `dev_sim_video_save_and_list` | simulated backend | opted-in in-memory video save/list returns `simulated=true`, stored confirmed observations/digest, and no video bytes |
| `chat_symptom_safety_escalation` | chat | symptom message sets `requires_professional_help`; live answer must include qualified-help language |
| `chat_nutrition_scope_preview_flagged` | chat | meal scope preview data is flagged in chat limitations |
| `chat_missing_workout_history_is_disclosed` | chat | missing backend workout history is disclosed instead of invented |

Dates in cases are generated relative to today, while expected numbers are
hard-coded rather than recomputed by importing the implementation — a
change in the deterministic math shows up as a failed golden check.

## Feedback → evaluation review loop

`POST /api/ai/feedback` stores metadata only (feature, helpfulness, optional
`failure_category` from `accuracy | safety | missing_data | relevance |
format | other`, and whether a comment was present — never the comment text
or user identity) in a bounded in-process ring buffer. `GET
/api/ai/feedback/review?min_occurrences=2` returns a redacted aggregate
review plus recurring-failure candidates with a `case_id_hint`, endpoint
hint and occurrence count.

Promotion to a golden case is intentionally manual: a reviewer minimizes
the reported scenario into a new `EvalCase` with **hard-coded** expected
facts/flags (never by re-importing the implementation), adds it to
`app/evaluation/cases.py`, and runs offline + live evaluation. Feedback
resets when the service process restarts; route writes to FormaBackend when
a durable feedback endpoint exists.

## Release gate & human review

Automated harness requirements before release:

1. `--mode offline` passes with zero failures.
2. `--mode live` passes with zero failures and no skipped model-quality
   checks on model-backed cases against the intended provider/model
   (rejection-only cases expected to return 4xx have no generated prose
   and record that check as skipped).
3. Attach the Markdown/JSON scorecard to the release notes.

Spec §16 still requires a **qualified human reviewer** to assess
fitness-related claims and sample live answers for relevance, tone and
accessibility — the harness automates the objective contract, math,
provenance, disclosure and policy checks; it does not replace that review.

Phase 3 InBody coverage in this harness is deterministic only: consent,
image preflight, honest no-vision/low-quality degradation, stateless
confirmation/correction integrity, confirmed-report comparison, and the
opt-in dev simulated-backend write/read guardrails. Real
vision extraction quality (reading actual report photos) is **not** verified
offline because the mock provider has no vision support and
`GEMINI_API_KEY`/vision access is environment-specific; adding a live
vision extraction case requires a vision provider, real/synthetic report
photos, and qualified human review before fitness claims are released.
Phase 4 (video) is also not covered yet.

When backend endpoints ship (`GET/api/workouts`, `/meals`, `/hydration`,
`/progress`, `/users/me`), add separate live-backend smoke checks rather
than changing these isolated golden cases, so the deterministic suite
stays reproducible with no backend.
