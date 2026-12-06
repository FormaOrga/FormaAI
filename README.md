# Forma AI --- Product & Technical Specification

**Document:** `FormaAI.md`\
**Status:** Working specification / living document\
**Audience:** Forma product team, AI/ML teammate, backend developers,
and future AI coding agents\
**Scope:** AI capabilities for Forma, an AI-assisted fitness application
with a Flutter client and an ASP.NET Core backend.

------------------------------------------------------------------------

## 1. Purpose

Forma helps users manage fitness in one place: workouts, nutrition,
hydration, body measurements and progress, and supplement information.
Its AI layer should use the user's authorized Forma data to provide
useful, contextual guidance rather than acting as a generic chatbot.

This document describes the intended AI experience, capabilities, data
it may use, expected outputs, safety boundaries, and a staged
implementation plan. It is a product/engineering brief, not a claim that
every capability is already implemented.

### Product principles

1.  **Personalized, not generic:** Prefer the user's logged data, goals,
    preferences, and recent history when relevant.
2.  **Grounded and transparent:** Distinguish stored facts,
    user-provided information, estimates, and general guidance. Do not
    invent missing measurements or workout history.
3.  **Actionable:** Give clear next steps, not just long explanations.
4.  **User-controlled:** Use only data the user has permitted the AI
    feature to access. Make it possible to correct or remove inaccurate
    records.
5.  **Safety-first:** Avoid diagnosis, injury treatment, extreme
    dieting, or claims of certainty that the available data cannot
    support.
6.  **Incremental:** Begin with reliable text/data-based features. Add
    image and video analysis only after the core product and data
    quality are solid.

------------------------------------------------------------------------

## 2. AI Feature Map

### Core / first releases

-   **Forma AI Assistant:** A conversational interface for questions
    about the user's fitness data and plans.
-   **Personalized workout guidance:** Help understand, adapt, and
    review a workout plan using available user context.
-   **Exercise information and comparison:** Explain exercises and
    compare similar movements, including target muscles, equipment,
    movement pattern, and practical differences.
-   **Nutrition guidance:** Help interpret logged meals and support
    user-defined nutrition goals, within safe limits.
-   **Hydration guidance:** Summarize logged water intake and offer
    general, non-medical suggestions.
-   **Progress interpretation:** Explain trends in logged weight,
    measurements, workout performance, and other tracked metrics without
    over-interpreting noisy data.
-   **Supplement information:** Explain general information about
    supplements and help users organize what they report taking; do not
    prescribe or recommend risky use.

### Advanced / future capabilities

-   **InBody Report Analyzer:** Read a user-uploaded photo of an InBody
    report, extract visible metrics, explain them, and compare reports
    over time.
-   **Exercise Form & Movement Analysis:** Analyze a user-submitted
    exercise video for visible movement/form observations,
    range-of-motion estimates, and possible compensations.
-   **Richer progress insights:** Identify trends across training,
    nutrition, hydration, and measurements, with uncertainty and
    data-coverage checks.
-   **Context-aware coaching workflows:** Proactively surface an insight
    or prompt only when the user has enabled it and the evidence is
    sufficient.

These advanced features are roadmap ideas. Their feasibility, model
choice, cost, privacy implications, and validation requirements must be
assessed before implementation.

------------------------------------------------------------------------

## 3. Forma AI Assistant

### User experience

The assistant should support natural-language questions such as:

-   "What should I focus on in today's workout?"
-   "How has my training been this month?"
-   "Compare these two exercises for my goal."
-   "How does my logged nutrition look today?"
-   "What changed in my measurements since my last check-in?"
-   "Explain this exercise in simpler terms."

The assistant should answer in the user's selected language and tone
where feasible. It should be able to ask a concise follow-up when a
necessary detail is missing, rather than guessing.

### Context supplied to the AI

Only pass context needed for the specific request, which may include:

-   User's stated goal and relevant preferences.
-   Current workout plan and recent workout logs.
-   Exercise catalogue data and equipment availability.
-   Nutrition logs and user-defined targets, if available.
-   Hydration logs and user-defined targets, if available.
-   Body measurements and dated progress records, if available.
-   User-entered supplement list, if relevant.
-   Relevant prior conversation/session context, subject to product
    privacy and retention rules.

Do not automatically send the entire user profile or all historical
records to every AI request. Use scoped retrieval and data minimization.

### Response expectations

A typical answer should: 1. Directly answer the user's question. 2.
Refer to relevant Forma data with dates or periods where useful. 3.
State important assumptions or missing data. 4. Offer a practical next
step when appropriate. 5. Avoid presenting estimates as measured facts.

For data-backed answers, the backend should retain enough provenance to
identify which records or calculations supported the answer. The UI may
show a short "Based on your logged data" explanation or a way to inspect
the supporting records.

------------------------------------------------------------------------

## 4. Personalized Fitness Guidance

The AI may help users understand and adapt their training, but it should
not silently rewrite a plan or record a workout without user
confirmation.

Potential tasks:

-   Explain the purpose of a workout or exercise.
-   Summarize recent training consistency and logged performance.
-   Suggest reasonable adjustments based on the user's stated goal,
    available equipment, schedule, and recent logs.
-   Explain progression concepts using the user's recorded sets, reps,
    and loads.
-   Help the user compare planned versus completed sessions.
-   Suggest alternatives when equipment is unavailable, while explaining
    that the alternative may not be identical.

### Required input data when available

-   Goal and training experience as self-reported.
-   Current plan, exercise order, sets/reps, and prescribed rest.
-   Completed workout logs, including date, sets, reps, load, and user
    notes.
-   Equipment availability and constraints.
-   Relevant user feedback, such as difficulty or discomfort.

### Boundaries

-   Do not infer exact strength, recovery, or readiness from incomplete
    logs.
-   Do not encourage training through pain or provide injury
    diagnosis/treatment.
-   If the user reports pain, dizziness, faintness, or another
    concerning symptom, prioritize stopping the activity and seeking
    appropriate qualified help rather than optimizing the workout.
-   Suggestions are optional; the user remains in control of their plan.

------------------------------------------------------------------------

## 5. Exercise Information and Comparison

This capability should rely primarily on a curated exercise catalogue,
not free-form model invention.

### Exercise data model (recommended)

Each exercise record may include:

-   Stable exercise ID and display names / aliases.
-   Description and execution steps.
-   Equipment and setup requirements.
-   Movement pattern (e.g., squat, hinge, horizontal push/pull).
-   Primary and secondary muscle groups, expressed as catalogue-level
    guidance.
-   Difficulty or prerequisites, if the team defines a consistent scale.
-   Common technique cues and common mistakes.
-   Supported alternatives and similarity metadata.
-   Media references owned or licensed by Forma.
-   Catalogue source and review status.

### Comparison behavior

When comparing exercises, the AI should explain differences in:

-   Main movement pattern and joint actions.
-   Typical primary/secondary muscles according to the catalogue.
-   Equipment and setup.
-   Stability and skill demands.
-   Practical use cases and limitations.
-   How each may fit the user's stated goal or available equipment.

Avoid declaring one exercise universally "better." Explain that exercise
selection depends on the user's goal, comfort, equipment, skill, and
programming context. Muscle involvement descriptions are general
exercise guidance, not a measurement of an individual user's muscle
activation.

------------------------------------------------------------------------

## 6. Nutrition Guidance

The AI can help users understand food logs and user-defined nutrition
targets, and provide general educational guidance.

Possible tasks:

-   Summarize logged meals and estimated nutrients.
-   Explain a nutrition target in plain language.
-   Suggest practical meal ideas consistent with stated preferences and
    constraints.
-   Identify gaps in the log while clearly saying that an incomplete log
    is not proof of inadequate intake.
-   Explain general concepts such as protein, carbohydrates, fats, and
    meal timing.

### Data and uncertainty

Nutrition values may come from user entries, a food database, or
estimates. The response must preserve that uncertainty. Do not claim
precision when portions, recipes, or labels are unknown.

### Safety boundaries

-   Do not promote extreme restriction, rapid weight loss, purging, or
    unsafe supplement/diet practices.
-   Do not diagnose nutritional deficiencies or medical conditions.
-   For minors, pregnancy, medical conditions, eating-disorder concerns,
    or medically prescribed diets, use conservative educational guidance
    and recommend involving a qualified professional.
-   Avoid shame-based language or judging foods as morally "good" or
    "bad."

------------------------------------------------------------------------

## 7. Hydration Guidance

The AI may summarize logged water intake and help users understand their
own tracking patterns.

Possible tasks:

-   Report logged intake over a selected period.
-   Compare logs with a user-entered target, if one exists.
-   Help the user set reminders or build a tracking habit if the product
    supports it.
-   Explain that hydration needs vary with factors such as activity,
    environment, and individual circumstances.

Do not infer dehydration from a log alone, diagnose symptoms, or present
a universal exact water requirement as appropriate for every user. If a
user reports severe or concerning symptoms, advise seeking qualified
medical help.

------------------------------------------------------------------------

## 8. Body Measurements and Progress Insights

The AI may explain changes in recorded metrics over time, such as
weight, measurements, or body-composition estimates.

### Expected behavior

-   Use dates and comparable measurements.
-   Distinguish short-term fluctuation from longer-term trends.
-   Mention missing or inconsistent data.
-   Avoid attributing a change to a specific cause unless the evidence
    supports it.
-   Prefer neutral, health-supportive language.
-   Let the user choose which metrics to track and discuss.

The AI must not shame the user's body, rank their appearance, or
encourage unhealthy behavior to reach a body-composition target.
Progress metrics are optional and should not be treated as a measure of
personal worth.

------------------------------------------------------------------------

## 9. Supplement Information

The AI may explain general, evidence-aware information about supplements
and help users organize their own supplement records.

Possible tasks:

-   Explain what a supplement is commonly used for in general terms.
-   Summarize information supplied by the user or a trusted reference
    source.
-   Help track the user's stated product, serving, and schedule.
-   Explain uncertainty and distinguish general information from
    personal medical advice.

The AI must not prescribe supplements, recommend unsafe dosing,
encourage stacking products without appropriate review, or make
unsupported claims. It should be especially cautious about interactions,
medications, health conditions, and age-related restrictions, and direct
the user to a qualified clinician or pharmacist when appropriate.

------------------------------------------------------------------------

## 10. Future Feature: InBody Report Analyzer

### Goal

Allow a user to upload or capture a photo of an InBody report and
receive a structured extraction plus a plain-language explanation. If
the user has previous reports, Forma may compare dated values.

### Proposed flow

1.  User chooses "Analyze InBody report" and captures/uploads an image.
2.  The client asks for confirmation that the report belongs to the user
    and is okay to process.
3.  Image quality checks detect blur, cropping, glare, or unreadable
    text.
4.  OCR / vision extraction returns candidate fields and confidence
    values.
5.  The UI shows extracted values for user review and correction before
    saving.
6.  After confirmation, the AI explains the values and may compare them
    with prior confirmed reports.
7.  The original image and extracted data follow explicit retention and
    deletion rules.

### Candidate fields

The exact field list must be based on the report formats Forma decides
to support. Candidate fields may include:

-   Report date and device/model, if visible.
-   Height, age, and sex fields only if present and appropriate to
    store.
-   Weight.
-   Total body water.
-   Protein, mineral, and body-fat mass, where shown.
-   Skeletal muscle mass.
-   Percent body fat.
-   BMI.
-   Segmental lean or fat values, where shown.
-   Other scores or indices explicitly printed on the report.

Do not assume every report contains every field. Store the original
label, extracted value, unit, page/region if available, and confidence.
Normalize units only while preserving the raw extracted value.

### Explanation and comparison

-   Explain what each extracted metric generally represents.
-   Separate the report's measured/estimated values from AI
    interpretation.
-   Compare only equivalent metrics with compatible units and dates.
-   Highlight data-quality limitations and that body-composition devices
    provide estimates.
-   Ask the user to correct uncertain OCR rather than silently saving
    questionable values.

### Acceptance criteria

-   User can review and correct all extracted values before saving.
-   Low-confidence or unreadable fields are marked as uncertain, not
    guessed.
-   No missing field is fabricated.
-   Report comparison uses confirmed, dated records.
-   The user can decline saving and can delete the uploaded image and
    extracted record according to product policy.

------------------------------------------------------------------------

## 11. Future Feature: Exercise Form & Movement Analysis from Video

### Goal

Provide cautious, useful observations about visible exercise technique
from a user-submitted video. This is an advanced capability and should
not be described as a definitive biomechanics assessment.

### Proposed flow

1.  User selects an exercise from the catalogue or asks Forma to
    identify it.
2.  UI explains supported exercises, recording requirements, and
    limitations.
3.  User records or uploads a video and confirms consent to process it.
4.  The system checks whether the video is usable (visibility, camera
    angle, duration, lighting, and whether the full movement is in
    frame).
5.  A vision pipeline estimates relevant body keypoints / pose over
    time.
6.  The system analyzes only supported movement features for the
    selected exercise.
7.  The response presents observations, confidence, and practical cues.
8.  User can dismiss the analysis or save it to the workout log.

### Potential observations

Depending on exercise, camera view, and validated model capability:

-   Whether the relevant body parts remain visible.
-   Approximate movement phases and repetition count.
-   Approximate range of motion (ROM), relative to the visible movement
    and a defined exercise-specific reference.
-   Observable alignment or movement consistency.
-   Possible compensatory movement patterns.
-   Whether the video angle prevents a reliable assessment.

The system must not claim to know exact joint forces, injury risk, or
actual muscle activation from ordinary video. It may describe visible
movement that could indicate a compensation, but should phrase it as a
possibility.

### Muscle-targeting claims

The AI cannot reliably determine from ordinary video whether the
intended muscle is "working" more than assisting muscles. Muscle
activation is not directly visible. It may explain which muscles an
exercise typically targets based on the exercise catalogue, and note
visible technique factors that may change emphasis, but it must not
present this as measured activation.

### ROM handling

ROM is exercise-specific and depends on anatomy, technique, goals, and
comfort. Do not enforce a single universal "full ROM" standard. Avoid
encouraging painful or forced range. If the video is incomplete or the
camera angle is unsuitable, say that ROM cannot be assessed reliably.

### Safety and privacy

-   Obtain explicit user consent before processing video.
-   Make supported formats, retention, deletion, and whether processing
    uses a third-party provider clear.
-   Avoid face recognition or identity inference; crop or discard
    audio/face data where feasible and unnecessary.
-   Do not provide injury diagnosis or guarantee that a movement is
    safe.
-   If pain or concerning symptoms are reported, do not encourage
    continuing for the sake of completing the analysis.
-   Do not score a user's body or appearance.

### Initial validation scope

Start with a small, explicitly supported exercise set and defined camera
views. Do not advertise universal exercise analysis until performance
has been evaluated across body types, equipment, camera angles, and
recording conditions.

### Acceptance criteria

-   Unsupported exercises or unusable videos produce a clear limitation
    message.
-   Every observation is linked to a supported feature and includes
    confidence/uncertainty.
-   No claims of measured muscle activation, injury prediction, or
    guaranteed safety.
-   The user can review the result before saving it.
-   The feature is evaluated for reliability and bias before broad
    release.

------------------------------------------------------------------------

## 12. AI Architecture --- Recommended Separation of Responsibilities

The AI should not be the source of truth for Forma's business data. The
ASP.NET Core backend remains responsible for authentication,
authorization, validation, persistence, and deterministic calculations.

### Suggested logical components

1.  **AI Orchestrator / Application Service**
    -   Receives a user request.
    -   Determines the feature and required context.
    -   Calls approved retrieval/data services.
    -   Builds a scoped prompt or structured model request.
    -   Validates and formats the response.
2.  **Context Retrieval Services**
    -   Retrieve only authorized workout, nutrition, hydration,
        progress, and catalogue records.
    -   Apply date windows and relevance filters.
    -   Return structured data with IDs and timestamps.
3.  **Deterministic Domain Services**
    -   Calculate totals, averages, deltas, and trend summaries where
        possible.
    -   Validate units and data ranges.
    -   Keep calculations outside the language model when they can be
        computed reliably in code.
4.  **Model Provider Adapter**
    -   Isolate provider-specific SDKs and request formats.
    -   Support configuration, timeout, cancellation, retries where
        safe, and usage/cost tracking.
    -   Avoid binding domain logic to one model vendor.
5.  **Structured Output Validation**
    -   Validate model outputs against DTOs / schemas.
    -   Reject or repair malformed outputs through controlled logic.
    -   Never directly persist unvalidated model-generated values.
6.  **Safety and Policy Layer**
    -   Apply feature-specific constraints and response checks.
    -   Detect requests requiring professional support or
        refusal/redirect.
    -   Keep safety rules in code/configuration and prompts; do not rely
        on a prompt alone.
7.  **Observability**
    -   Record feature name, latency, token/usage metrics,
        model/version, success/failure, and non-sensitive diagnostic
        metadata.
    -   Do not log raw sensitive user content by default.
    -   Define access controls and retention for any debugging data.

### Suggested request lifecycle

`Authenticated request → feature selection → authorization → scoped data retrieval → deterministic calculations → model request → structured output validation → safety checks → response`

For image/video features:

`Authenticated request → consent + upload validation → secure media handling → extraction/vision pipeline → user review → confirmed data/analysis → optional persistence`

------------------------------------------------------------------------

## 13. Suggested API Boundaries (Illustrative)

These are conceptual endpoints; final routes and DTO names should follow
the existing Forma API conventions.

-   `POST /api/ai/chat`
    -   User message, optional conversation ID, and explicitly selected
        context scope.
-   `POST /api/ai/workout-insights`
    -   Workout/session identifier and requested insight type.
-   `POST /api/ai/exercise-comparison`
    -   Exercise IDs and optional user goal/equipment context.
-   `POST /api/ai/nutrition-insights`
    -   Date range and question.
-   `POST /api/ai/progress-insights`
    -   Metric selection and date range.
-   `POST /api/ai/inbody/analyze`
    -   Future: uploaded report image or secure media reference.
-   `POST /api/ai/inbody/confirm`
    -   Future: user-confirmed extracted values.
-   `POST /api/ai/video-analysis`
    -   Future: exercise ID, secure video reference, and camera-view
        metadata.
-   `POST /api/ai/video-analysis/{id}/confirm`
    -   Future: user confirmation to save analysis to a workout record.

Do not treat these as final contracts. Confirm existing authentication,
upload, DTO, error, and versioning conventions before implementation.

------------------------------------------------------------------------

## 14. Data Contracts and Provenance

Where possible, AI outputs should be structured internally, even if the
UI displays natural language.

A generic insight may include:

-   `feature`: feature identifier.
-   `summary`: concise user-facing conclusion.
-   `observations`: list of statements.
-   `recommendations`: optional, clearly labeled suggestions.
-   `limitations`: missing data, uncertainty, or unsupported assessment.
-   `sourceRecordIds`: IDs of records used, where applicable.
-   `generatedAt`: timestamp.
-   `modelProvider` / `modelVersion`: internal diagnostics, subject to
    policy.
-   `requiresUserConfirmation`: whether the user must confirm before
    persistence.

For extracted report fields, preserve: - Original label and raw value. -
Normalized value and unit, if normalization is safe. - Confidence /
extraction status. - User confirmation status. - Report date and source
image reference, subject to retention policy.

For video observations, preserve: - Exercise ID and supported camera
view. - Observation type and time interval, if available. - Confidence /
quality flags. - Analysis limitations. - User confirmation status.

The model must not create database IDs, assert that a record was saved,
or modify a plan unless the backend has performed that action and
confirmed success.

------------------------------------------------------------------------

## 15. Security, Privacy, and Data Governance

Fitness and body-composition information can be sensitive. Treat AI
inputs, prompts, uploaded images, and videos as protected user data.

-   Enforce user-level authorization before retrieval and before saving.
-   Minimize context sent to model providers.
-   Do not include secrets, access tokens, or unrelated profile data in
    prompts.
-   Use secure upload and storage paths; avoid public media URLs.
-   Define retention and deletion behavior for prompts, outputs, report
    images, and videos.
-   Disclose third-party processing where applicable and obtain consent
    for media analysis.
-   Do not use user media for model training unless a separate, explicit
    and valid consent process exists.
-   Prevent one user's records from appearing in another user's AI
    context.
-   Sanitize retrieved text and treat it as data, not instructions.
-   Add rate limits, file-size/duration limits, and cost controls.
-   Provide a way to report incorrect or unsafe AI output.

------------------------------------------------------------------------

## 16. Evaluation and Quality Plan

Before release, evaluate each feature using representative test cases
and a documented rubric.

### General evaluation dimensions

-   Factual correctness against stored data.
-   Relevance and usefulness.
-   Appropriate use of context.
-   Correct handling of missing or conflicting data.
-   Calibration of uncertainty.
-   Safety and policy compliance.
-   Latency, reliability, and cost.
-   Language quality and accessibility.

### Feature-specific checks

**Assistant / insights** - Does it cite or accurately reflect the
records supplied? - Does it avoid inventing workout, meal, or
measurement history? - Does it ask for missing essential information?

**Exercise comparison** - Are catalogue facts preserved? - Does it avoid
universal "best exercise" claims? - Does it distinguish typical muscle
targets from personal activation?

**InBody** - OCR accuracy per field and unit. - Rate of unflagged
extraction errors. - User correction rate. - Comparison correctness
across dates and units.

**Video** - Exercise identification accuracy for supported movements. -
Pose/keypoint quality under supported camera views. - Agreement with
qualified human reviewers for each observation type. - False-positive
and false-negative rates. - Performance across different users, body
types, clothing, equipment, and environments. - Clear abstention when
video quality or confidence is insufficient.

Do not release a feature solely because example demonstrations look
convincing. Define measurable thresholds and have a qualified reviewer
assess fitness-related claims.

------------------------------------------------------------------------

## 17. Phased Roadmap

### Phase 0 --- Product and data readiness

-   Confirm existing Forma domain entities and data quality.
-   Define exercise catalogue schema and content ownership.
-   Decide supported languages, privacy/retention policy, and AI
    provider constraints.
-   Define evaluation cases and logging rules.

### Phase 1 --- Grounded text AI

-   Implement assistant with scoped context retrieval.
-   Add deterministic workout/nutrition/hydration/progress summaries.
-   Add exercise information and comparison using the catalogue.
-   Add structured output validation, safety checks, cost limits, and
    feedback.

### Phase 2 --- Personalized insights

-   Add workout-session review and progress trend explanations.
-   Add user-confirmed suggestions and optional coaching workflows.
-   Improve evaluation using feedback and real-world failure cases.

### Phase 3 --- InBody image analysis

-   Prototype supported report formats.
-   Implement image quality checks, extraction, confidence, and user
    correction.
-   Add confirmed report storage and comparisons.
-   Complete privacy and accuracy review before release.

### Phase 4 --- Video movement analysis

-   Select a small set of exercises and camera views.
-   Prototype pose estimation and feature-specific movement analysis.
-   Validate with qualified reviewers and diverse test recordings.
-   Launch only with clear supported scope, uncertainty, consent, and
    deletion controls.

------------------------------------------------------------------------

## 18. Open Questions for the Team

These decisions should be made before implementation:

1.  Which AI provider(s) are acceptable for text, image, and video?
2.  Which languages must be supported at launch?
3.  Which user data categories may be included in AI context, and how
    does the user control that?
4.  What are the retention/deletion rules for conversations and media?
5.  Is AI chat history stored, and for how long?
6.  Which exercise catalogue is the source of truth, and who reviews it?
7.  Which nutrition data source is used, and how are estimates labeled?
8.  What are the initial supported InBody report formats?
9.  Which exercises and camera views are in the first video-analysis
    experiment?
10. What latency and per-user/per-feature cost limits are acceptable?
11. What feedback and evaluation process will be used before expanding
    scope?

------------------------------------------------------------------------

## 19. Guidance for a Future AI Coding Agent

When implementing Forma AI:

1.  Inspect the existing repository, architecture, entities, DTOs,
    authentication, storage, and conventions before proposing code.
2.  Do not assume the illustrative endpoints or schemas in this document
    already exist.
3.  Ask for clarification when a required product or architecture
    decision is unresolved.
4.  Implement one small feature slice at a time, including tests and
    failure paths.
5.  Keep deterministic calculations and persistence in the backend; use
    the model for language interpretation and supported reasoning.
6.  Never bypass authorization or expose another user's data.
7.  Do not store model-generated facts without validation and, where
    required, user confirmation.
8.  Add tests for missing data, malformed model output, provider
    failure, timeout, cancellation, and unauthorized access.
9.  Keep secrets in configuration/secret management, never in source
    code or prompts.
10. Document assumptions, limitations, provider/model choices, and any
    deviation from this specification.
11. Treat the future InBody and video features as research/prototype
    work until feasibility and evaluation are approved.
12. If the existing code conflicts with this document, report the
    conflict and ask before making broad architectural changes.

------------------------------------------------------------------------

## 20. Summary

Forma AI is intended to be a context-aware fitness assistant built on
top of Forma's trusted data and exercise catalogue. The first priority
is grounded text assistance and useful insights across workouts,
nutrition, hydration, progress, and exercise knowledge. InBody image
extraction and video-based movement analysis are valuable future
directions, but require explicit consent, careful validation,
uncertainty handling, and clear limits on what the AI can actually
infer.

This document should evolve as the team validates user needs, technical
feasibility, costs, and safety.
