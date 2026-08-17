# MDS Clinical Assessment System — Technical Deep Dive

This document expands on the architecture in the main case study. The project is an incomplete, non-production prototype. Examples are conceptual pseudocode: they do not reproduce private source, database names, identifiers, patient data, or integration configuration.

## 1. Assessment Identity and Lifecycle

### Current model — implemented, under refactor

The prototype separates two levels of identity:

- a resident-level assessment container, used to group longitudinal work; and
- an assessment detail, representing one assessment category, type, item set, reference date, status, and workflow instance.

Section values, completion records, signatures, validation findings, care-area reviews, and submission attempts are intended to attach to the assessment detail. The backend assembles all details into an assessment context, and the UI selects one detail as its working scope.

This supports parallel or historical assessment paths without duplicating resident context. It also creates a sharp failure mode: accepting either identifier in downstream functions makes it possible to choose a recent detail implicitly or apply work at the wrong level.

### Target invariant — proposed

```text
open resident workspace using resident_id
load resident container and all assessment_details

when the user selects a detail:
    working_id = assessment_detail_id

for every later operation:
    require working_id
    reject container_id as an assessment-detail substitute
```

The current refactor is moving toward that invariant. Typed request schemas, foreign-key constraints, and integration tests should enforce it at the API and data layers rather than relying on naming conventions.

### Read-side mutation tradeoff

Context assembly currently creates a resident-level container when one does not exist. That simplifies the frontend’s empty-state path but means a read-like operation can write data. A cleaner next version would either:

- return a non-persisted empty context and create records only on an explicit command; or
- make the “ensure workspace” command explicit and idempotent.

## 2. Configuration-Driven Hydration

### Implemented prototype

The hydration layer uses mapping records that describe:

- the source resource and source key;
- how to extract the value;
- the internal assessment-context path;
- an optional transformation rule; and
- whether the mapping is active and its priority.

Source resources are fetched through an adapter and cached within one hydration operation so several mapped fields can reuse the same resource. Values are normalized before being placed into the assessment context.

Sanitized pseudocode:

```text
context = empty_assessment_context()
resource_cache = {}

for mapping in active_mappings_in_priority_order:
    cache_key = mapping.resource + mapping.source_key

    if cache_key is not loaded:
        resource_cache[cache_key] = adapter.fetch_resource(
            mapping.resource,
            mapping.source_key,
            resident_id
        )

    raw_value = extract(resource_cache[cache_key], mapping.selector)
    value = transform(raw_value, mapping.transform_rule)
    set_path(context, mapping.destination_path, value)
```

### Source precedence

Section loading merges two sources:

1. an imported value from the assessment context; and
2. a value explicitly saved for this assessment detail.

The saved assessment value wins, including when it differs from the source record. This prevents a later hydration pass from silently undoing clinical review.

```text
for item in section_items:
    if saved_answer_exists(item):
        display saved_answer(item)
        provenance = "assessment"
    else if imported_value_exists(item):
        display imported_value(item)
        provenance = "source prefill"
    else:
        display empty
```

### What remains incomplete

The direct data path contains substantial working code. A second EHR adapter implements some resource retrieval and mapping but also contains explicit mock responses, placeholders, and unknown vendor operations. The case study therefore treats multi-EHR support as an architectural direction, not a completed capability.

Mapping configuration is executable behavior and needs validation. A malformed path or transformation can produce a clinically misleading prefill even if the code runs successfully. Future controls should include mapping schemas, provenance visible to users, fixture-based adapter contracts, review/approval metadata, and versioned rollout.

## 3. Section Persistence, Audit, and Locking

### Section write boundary — implemented prototype

A generic section update performs several related operations:

1. reject edits to a locked section;
2. resolve the selected assessment detail and item set;
3. calculate whether required section items are complete;
4. upsert section-level completion metadata;
5. normalize and upsert individual answers;
6. record field changes and their reason; and
7. invalidate cached context for the affected resident.

Selected writes run in a database transaction so completion metadata and answer values move together.

```text
begin transaction

assert section is editable
required_items = load_required_items(item_set, section)
normalized_answers = normalize_supported_items(payload)
is_complete = every_visible_required_item_has_value(normalized_answers)

upsert section_status(is_complete, modified_by, modified_at)
upsert each normalized_answer
append audit records for meaningful changes

commit
invalidate resident_context_cache
```

The current completion calculation is not uniformly visibility-aware across all paths, and some sections retain fallback rules. Consolidating completion and validation around one shared rule context would reduce contradictory results.

### Locks and signatures — implemented prototype

The prototype stores primary attestations separately from additional section signatures. A section-specific signature can lock that section. Workflow progress compares modification timestamps with signature timestamps and marks a signature stale when later edits occur.

Unlock, correction, void, and return paths exist, but their data ownership is not fully consistent between the resident container and detail record. This is another reason the identity refactor is foundational.

### Audit approach — implemented concept, not compliance claim

The backend has separate concepts for read access, field changes, and workflow events. This is directionally stronger than relying only on frontend event tracking, because service-layer operations can emit evidence alongside the data change.

Before real clinical use, audit storage would need tamper resistance, consistent authenticated actor identity, clock and retention policy, redaction rules, export controls, monitoring, and independent review.

## 4. Validation and Readiness

### Layered validation — implemented prototype

The validation flow combines:

- item-set membership and visibility rules;
- required-answer checks;
- section-scoped and cross-section business rules;
- selected clinical consistency checks;
- payment and quality-related findings;
- a punch list of unanswered visible items; and
- an optional mock external edit-engine pass.

Findings are normalized and persisted so the UI can display, count, and acknowledge them. Persisting findings makes validation state inspectable, but deleting and rebuilding the result set means acknowledgment and history semantics require careful design.

### Readiness calculation — implemented prototype

Readiness is derived rather than stored as a single source-of-truth flag.

```text
required_sections = sections_for(item_set)
missing_sections = required_sections - completed_sections
missing_signatures = required_sections - signed_sections
stale_signatures = signed_sections_modified_after_signature
date_errors = evaluate_reference_date_windows()

submission_ready = (
    setup_is_complete
    and blocking_validation_count == 0
    and missing_signatures is empty
    and primary_attestation_exists
    and stale_signatures is empty
    and date_errors is empty
)

return checklist + progress_percentage + workflow_stage
```

The checklist is valuable because two assessments with the same completion percentage can require completely different next actions.

### Known weakness

Some helper functions fail soft and return an empty or null result after logging. That keeps the prototype UI moving, but it can make an unavailable calculation look like “no problem found.” A production design should distinguish valid empty results from failed or stale calculations and block downstream transitions when required evidence is unavailable.

## 5. Care-Area Trigger and Stale-Review Handling

### Trigger engine — implemented prototype

The care-area engine flattens normalized section answers and evaluates a table of rules. Supported operators include equality, containment, range comparison, and existence. Trigger results are persisted across the full care-area checklist, not only for positive matches, so the review UI can represent explicit review of every area.

```text
answers = flatten(all_assessment_sections)

for rule in versioned_care_area_rules:
    if evaluate(rule.operator, answers[rule.items], rule.expected_value):
        add trigger(
            care_area = rule.care_area,
            reason = rule.description,
            evaluated_logic = sanitized_rule_summary
        )
```

The review workflow records whether a triggered area requires care-plan work and retains rationale/documentation references.

### Stale-data detection — implemented prototype

When a review is completed, the prototype hashes selected source answers. Later validation can flag a reviewed area as stale when contributing clinical data changes. The idea is important: a signed decision should not remain silently valid after its inputs change.

The current hashing coverage is selective and uses a simplified source set. A future engine should derive dependencies from the actual rules, record the rule/data version, and explain exactly which input invalidated the review.

## 6. Payment Classification and Reference Data

### Table-driven calculation — implemented prototype

The payment-classification path loads annual reference data from spreadsheet files into an in-process cache. The calculation layer receives normalized tables for diagnosis categories, function-score groupings, comorbidities, component groupings, logic triggers, and category overrides.

This separates algorithm structure from annual lookup data and makes fiscal-year selection explicit. Variable-per-diem adjustments are implemented as pure calculations.

### Tradeoffs and risks

- Spreadsheet files are approachable during development but weak as an uncontrolled production configuration format.
- “Latest file” discovery is convenient but can make runtime behavior change unintentionally.
- An in-process cache must be invalidated deliberately and is not shared between instances.
- A calculated code is not authoritative without exact official source provenance and conformance tests.

A future implementation should transform approved source artifacts into an immutable, checksummed release package and run golden test vectors for each effective version.

## 7. Scheduling and Workflow Projections

### Implemented prototype

The scheduling layer generates assessment windows from resident dates, payer context, prior assessments, and configurable rules. Existing signed or accepted assessments can satisfy projected windows, while unmet windows remain open for the schedule board.

Additional trigger rules can create future windows when selected assessment answers meet configured conditions. Duplicate checks reduce repeated schedule inserts.

### Known inconsistency

The codebase still mixes older and newer field names in some schedule paths and, in at least one path, queries section values through the wrong level of assessment identity. This is a concrete example of why the master/detail refactor and contract tests must precede claims of scheduling correctness.

## 8. Submission and Reconciliation Boundary

### What is implemented

The repository contains code paths to:

- collect assessment answers and calculated classifications;
- build a structured XML payload;
- store submission attempts and tracking state;
- poll a gateway client;
- upload and parse a validation/reconciliation response file; and
- apply accepted/rejected results to local submission history.

### What is not claimed

The gateway defaults to stub mode and produces simulated tracking and acceptance responses. A placeholder response-file parser is also present. Live submission, sandbox certification, official validation, and regulatory acceptance are not claimed.

This boundary was still useful for learning because it forced a distinction between:

- local validation;
- package generation;
- transport acceptance;
- external validation; and
- final reconciliation.

A robust implementation would make submission an idempotent asynchronous state machine:

```text
DRAFT
  -> VALIDATED
  -> PACKAGED
  -> QUEUED
  -> SENT
  -> ACKNOWLEDGED
  -> ACCEPTED | REJECTED | NEEDS_RETRY
```

Every transition should be durable, attributable, retry-safe, and separate from the browser request that initiated it.

## 9. Frontend and API State Boundaries

### Implemented prototype

The React application uses a session context for the authenticated user, an assessment context for the current workspace, and component state for forms, filters, dialogs, and drawers. Axios sends credentialed REST requests; the server remains authoritative for saved answers and calculated workflow state.

The assessment page currently coordinates many concerns: selection, setup, section navigation, validation, care-area review, signatures, exports, and submission. This made cross-workflow behavior visible during learning, but it has also produced a very large component and tight API coupling.

### Contract gaps found during the audit

Static comparison found two frontend calls without matching registered API routes and one duplicate route registration. The project also includes both generic and section-specific APIs, which can produce two ways to perform the same work.

The next iteration should define schemas first, consolidate equivalent operations, validate all requests and responses, and add a contract test that compares the frontend client surface with the registered server surface.

## 10. Authentication, Tenant Context, and Security

### Implemented prototype

Prototype authentication paths converge on a server-side application session stored in the database. The frontend validates that session during startup and sends cookies on API requests. Database helpers support tenant/facility context for policy evaluation, and several controllers emit access-audit data.

### Incomplete security boundary

Authentication, authorization, actor identity, and tenant scoping are not yet expressed through one consistently enforced policy layer. Error responses and debug logs are also development-oriented.

Before real data is considered, the application needs deny-by-default authorization, consistent resource scoping, hardened cookies and CSRF protections, secret rotation, safe errors, PHI-aware logging, validated uploads, immutable audit evidence, dependency scanning, backup/recovery controls, and a formal threat model.

No compliance certification is asserted.

## 11. Background Work and Scaling Boundaries

The repository contains queue and Redis-named modules, but they explicitly implement local stubs. Socket-related dependencies are present without an evidenced real-time browser architecture. They are therefore excluded from the implemented system diagram.

Expensive or failure-prone work currently remains in the application process. A future worker design should move validation, report generation, external submission, and reconciliation behind durable jobs with:

- stable idempotency keys;
- retry classification and backoff;
- lease-based ownership;
- progress and cancellation state;
- dead-letter inspection; and
- metrics correlated to one assessment detail.

Scaling the current API horizontally would also require replacing process-local context/reference caches or defining safe per-instance behavior and invalidation.

## 12. Verification Status and Next Architecture Iteration

### Verification performed for this case study

- inspected the tracked frontend and backend source boundaries;
- traced registered REST routes and frontend API usage;
- reviewed assessment, hydration, section, validation, trigger, schedule, signature, audit, report, and submission paths;
- distinguished explicit stubs/placeholders from substantive implementations; and
- ran syntax checks on the principal backend modules.

The frontend build could not be reproduced from the inspected checkout because dependencies were not installed. No dependencies were installed and no source repository files were changed for this audit.

### Recommended sequence — proposed

1. Finish the assessment-detail identity migration and enforce it with schemas and constraints.
2. Add pure-engine fixtures for validation, trigger, schedule, and payment calculations.
3. Add database integration tests for section saves, locks, signatures, audit, and lifecycle transitions.
4. Consolidate and protect the API surface with centralized authorization.
5. Decompose the controller and adapter into bounded workflow services.
6. Formalize reference-data provenance and effective-version handling.
7. Convert submission and large exports to durable asynchronous state machines.
8. Establish repeatable builds, migrations, CI, observability, security review, and clinical conformance review.

That sequence prioritizes correctness and explainability before deployment architecture or scale claims.
