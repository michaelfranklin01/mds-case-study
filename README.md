# MDS: Modeling a Workflow Where Everything Invalidates Everything Else

**A Case Study — MDS Clinical Assessment System**
**Role:** Software Engineer · **Timeline:** 2026–Present

## The Engineering Problem

Minimum Data Set (MDS) software looks, at first glance, like a large-form problem: hundreds of clinical items grouped into sections, filled in and submitted. Most of the interesting engineering in this project came from discovering how wrong that framing is.

An MDS assessment is a time-bound clinical process in which nearly every piece of state depends on another. A resident accumulates multiple assessments over time, so identity has more than one level. Imported clinical data can propose answers that no clinician has accepted yet, while saved answers represent reviewed judgment and must survive a source refresh. The assessment type selects an item set, which changes which sections and questions exist at all. Validation rules read answers across sections. Signatures attest to a section as of a moment, so a later edit can quietly make that attestation false. Answers drive care-area triggers whose completed reviews can become stale when their inputs change. Reference dates drive scheduling windows and payment classification. And "ready to submit" is not a field anyone sets — it is a conclusion derived from all of the above.

The design question at the center of this project was therefore not "how do I render this form?" but: **how do you model a workflow where identity, imported data, reviewed answers, validation, signatures, derived rules, and dates all invalidate one another?**

This case study is a design retrospective on that question. The system it describes is a substantial but non-production engineering prototype: it has not been deployed for clinical use, clinically validated, certified, or connected to a live submission authority. With that stated once, the rest of this document focuses on the design decisions themselves.

## The Lifecycle Is the Domain Model

```mermaid
flowchart TD
    Open[Open resident workspace] --> Context[Assemble assessment context]
    Context --> Import[Hydrate eligible source data]
    Import --> Select{Select or create assessment detail}
    Select --> Sections[Load item set and required sections]
    Sections --> Edit[Enter or review section answers]
    Edit --> Save[Persist normalized answers and audit changes]
    Save --> Validate[Evaluate visibility, required fields, and rules]
    Validate --> Trigger[Calculate care-area and payment-related derivations]
    Trigger --> Review[Review findings and care-area decisions]
    Review --> Sign[Sign and lock sections]
    Sign --> Ready{Readiness checks pass?}
    Ready -->|No| Edit
    Ready -->|Yes| Package[Build submission package]
    Package --> Stub[Simulated gateway and reconciliation path]
```

*(Editable source: [`diagrams/assessment-lifecycle.mmd`](diagrams/assessment-lifecycle.mmd).)*

The diagram looks linear. The system is not, and the backward edge from readiness to editing understates how much of the graph can run in reverse. The transitions that shaped the design are the invalidating ones:

- **Editing a signed section stales its signature.** The signature attested to the section's content at signing time; the content has moved.
- **Changing one answer can alter care-area triggers** — and a care-area review completed against the old answer is now a decision about data that no longer exists.
- **Changing the assessment type changes the item set**, which changes which sections are required, which changes what "complete" even means for this assessment.
- **Changing a reference date shifts scheduling windows** and can change an assessment's compliance position without any answer changing.

A form-centric design treats each section as an independent page with a saved/unsaved bit. That model cannot represent any of the transitions above, because each of them is a relationship *between* pieces of state, not a property of one page. The conclusion that organized everything else: the assessment must be modeled as a stateful aggregate whose derived properties — validity, signature currency, trigger state, readiness — are recomputed from evidence, with invalidation as a first-class transition rather than an accident to be patched around.

The five sections below walk through the modeling decisions that followed.

## 1. Identity: What Exactly Is an Assessment?

The first modeling question sounds trivial and is not. When a clinician "opens an assessment," what record are they actually working on?

One resident has a longitudinal history: admission assessments, periodic reviews, reassessments after significant changes, corrections of prior submissions. Several of these can be open concurrently. So the model separates two levels of identity:

- a **resident-level container**, which groups a resident's related assessment work; and
- an **assessment detail**, which represents one concrete workflow instance — a category, type, item set, reference date, status, and lifecycle position.

Everything stateful belongs to the detail. Section answers, completion records, validation findings, signatures, care-area reviews, and submission attempts are all facts about *one specific assessment*, not about the resident. The backend assembles all of a resident's details into an assessment context; once the user selects one, the UI works against that detail alone.

The project's most instructive weakness lives exactly here. Some older code paths were written when container and detail were less distinct, and they accept either identifier — inferring, when handed a container, which detail was probably meant. That inference is usually right, which is what makes it dangerous: "usually right" identity resolution means that occasionally an answer, a signature, or a schedule lookup applies to the wrong assessment, and nothing fails loudly. A refactor is underway to make the detail identifier the only valid identity after selection, enforced by typed request contracts and database constraints rather than by convention.

The lesson generalizes well beyond MDS: **model identity before building screens.** Every screen built on an ambiguous identifier inherits the ambiguity, and retrofitting a canonical identity under a working UI is far more expensive than choosing it first. Identity is not plumbing; it is the aggregate boundary, and the aggregate boundary is the design.

## 2. Provenance: Imported Data Is Not Clinical Truth

The prototype hydrates its assessment context from source clinical records through a configuration-driven mapping layer: each mapping names a source resource, an extraction method, an internal destination, a priority, and an optional transformation. That much is ordinary data integration.

The design decision that matters is what happens when imported data meets an answer a clinician has already saved:

```text
for each applicable item:
    if a saved assessment answer exists:
        use the saved answer
        mark provenance as assessment data
    else if a mapped source value exists:
        use it as prefill
        mark provenance as imported context
    else:
        leave the item unanswered
```

Imported values are *candidates*. Saved assessment answers are *reviewed clinical state*. The precedence is absolute and deliberately asymmetric: a source refresh can fill an empty item but can never overwrite a saved one. A clinician who looked at a prefilled value and changed it has made a clinical judgment, and no background synchronization is entitled to undo it silently.

That single rule reframed provenance from an ETL detail into domain state. The system does not merely hold a value for a clinical item — it holds the value *and where it stands in the review lifecycle*: unanswered, machine-proposed, or clinician-established. The UI can render the difference, the audit trail can explain it, and downstream rules can decide whether a machine-proposed value is sufficient evidence for a given calculation.

The engineering insight I carry forward: in any system that merges automated input with human judgment, **"where did this value come from?" can matter as much as "what is the value?"** — and if provenance is not modeled explicitly, precedence gets decided implicitly by whichever code path ran last.

## 3. Metadata vs. Explicit Logic

MDS item sets change which questions exist, which sections are required, and which answers are valid. Hard-coding hundreds of items per form variant would be unmaintainable, so the prototype drives forms from layered metadata: item definitions and choice lists, item-set membership, required-section rules, source-to-context mappings, visibility and skip rules, and validation rules. The backend can assemble a section stencil from these layers, and the React workspace uses generic rendering and persistence paths wherever the interaction fits the common shape.

The more interesting decision was where to *stop*. Some sections are not generic form pages in any honest sense — they embed calculations, interactions between items, and clinically specific behavior. The tempting move is to keep enriching the metadata schema until everything fits: add conditional expressions, then computed fields, then hooks. Each step is locally reasonable, and the sum is a proprietary programming language interpreted at runtime — with worse tooling, no tests, and clinical behavior hidden in configuration where no reviewer will read it.

So the boundary is intentional and hybrid. Stable, declarative structure — what items exist, what choices they allow, when they are visible, what set they belong to — lives in metadata, where it can be inspected and versioned as data. Genuinely specialized behavior stays in explicit components and functions, where it is visible in code review, debuggable, and testable. Complex sections keep their own components; the generic renderer handles the rest.

The takeaway is a critique of abstraction as much as a use of it: **a universal renderer is an optimization for the boring cases, not a goal.** Metadata earns its place by describing stable structure; the moment it starts encoding *behavior*, the abstraction is hiding logic rather than organizing it — and in a clinical domain, hidden behavior is the failure mode that matters most.

## 4. Readiness Is Derived State

"Is this assessment done?" turned out to be at least six different questions, and collapsing them is where form-centric designs quietly lose correctness:

- an answer **exists** for an item;
- a section is **complete** — every visible required item is answered;
- a section is **signed** — someone attested to its content;
- that signature is **current** — nothing was edited after signing;
- validation is **clear** — no blocking findings across sections;
- date constraints are **satisfied** — the work falls inside its windows.

Each is established by different evidence, invalidated by different events, and owned by a different part of the workflow. The progress service therefore never stores a "ready" flag; it derives readiness from the evidence every time:

```text
required_sections = sections_for(selected_item_set)
missing_sections = required_sections - completed_sections
missing_signatures = required_sections - signed_sections
stale_signatures = signatures_older_than_later_section_edits
date_findings = evaluate_reference_date_windows()

ready = setup_complete
    and no_blocking_findings
    and no_missing_signatures
    and primary_attestation_present
    and no_stale_signatures
    and no_date_findings
```

Just as important as the boolean is what the service returns alongside it: a checklist of what is missing, the workflow stage, and a completion percentage. A bare `ready = false` — or an `83% complete` — is nearly useless to a clinician, because two assessments at 83% can require entirely different next actions: one needs a signature refreshed, the other has a validation finding blocking submission. An explainable result names the rule and the missing evidence, which turns the readiness calculation from a gate into a work queue.

Deriving rather than storing also means readiness can never drift from reality: there is no flag to forget to clear when an edit stales a signature. The invalidation problem from the lifecycle section is solved structurally — stale state is *detected* at evaluation time, not *remembered* by whichever code path performed the edit. One sharp edge remains and is worth naming: a few helper calculations currently fail soft after logging, which risks presenting "calculation unavailable" as "no problem found." A production version must keep those outcomes distinct, because in a readiness check, absence of evidence and evidence of absence are different answers.

## 5. Rules Are Versioned Inputs

Four rule families run against normalized answers: validation rules (visibility, required items, cross-section consistency, and a punch list of unanswered visible items), care-area trigger rules evaluated as a table over flattened answers, payment classification driven by annual reference tables loaded from versioned spreadsheet files, and scheduling logic that projects required work from dates, assessment type, and configurable windows.

The details differ; the design stance is the same. None of these rules are timeless. Clinical and payment rules carry effective dates and change on regulatory cycles, so the system treats rule sets and reference tables as **versioned inputs** — data loaded by effective version — rather than logic baked into application code. Classification consumes normalized lookup structures and does not know which fiscal year it is serving. The care-area engine records the full evaluation matrix, not just positive triggers, so a review can attest "evaluated and not triggered" as an explicit fact. And when a care-area review is completed, the system fingerprints the contributing answers, so later edits can mark the review stale — the same invalidation principle from readiness, applied to rule outputs.

Externalizing rules makes change visible, but it also relocates correctness: **the reference file is now executable behavior, and must be governed like code.** A spreadsheet labeled with an effective year says nothing about where it came from, who approved it, or whether it loaded intact. The full discipline this implies — recorded provenance and approvals, checksums on release artifacts, golden fixtures pinning each effective version's expected outputs, and rule-version attribution on every derived result so a classification can say *which* rules produced it — is designed but only partially realized in the prototype. No claim of regulatory conformance is made; the point is the architecture that would make such a claim testable.

## What I Would Redesign Next

Five changes, in the order I would make them.

**Finish canonical assessment-detail identity.** Complete the migration so the detail identifier is the only accepted identity after selection, enforced by typed request schemas, database constraints, and integration tests. Every other correctness property sits on top of this one.

**Split the oversized modules.** The core controller, primary adapter, and main assessment page each coordinate too many concerns. I would decompose them along the domain's own seams — resident context, assessment lifecycle, sections, rules, scheduling, attestation, submission — so that each invalidation pathway lives in one place instead of being re-implemented across a large file.

**Formalize rule governance.** Promote reference data and rule sets to immutable, checksummed releases with recorded provenance and golden fixtures per effective version, and stamp derived results with the rule version that produced them.

**Move expensive workflows onto durable execution.** Validation sweeps, exports, and the submission path currently run inside request handling. Submission especially wants to be an idempotent asynchronous state machine with explicit retry and failure states, since it involves an external authority that can reject a locally valid package.

**Build the test and contract layer.** Start with pure fixtures for the rule engines — they are deterministic functions over normalized answers, ideal test subjects — then add database integration tests for lifecycle transitions and schema-checked API contracts between the workspace and the service.

## Implementation Context

The prototype is a React/TypeScript workspace backed by a Node.js/Express service and PostgreSQL. The browser owns interaction state; the service owns assessment identity, persistence, hydration, rule evaluation, audit evidence, and derived workflow state. Source-system access is isolated behind adapters, and the external submission gateway is a deliberately simulated edge.

Core stack: TypeScript, React, Node.js, Express, PostgreSQL.

## Technical Deep Dive

[`docs/technical-deep-dive.md`](docs/technical-deep-dive.md) traces the implementation behind this retrospective: the identity model and active refactor, hydration and precedence mechanics, section persistence and locking, the validation, care-area, payment, and scheduling engines, the simulated submission boundary, and a proposed next architecture iteration. A component view is in [`diagrams/system-architecture.mmd`](diagrams/system-architecture.mmd).

---

*Scope note: this repository is documentation only. It contains no clinical source code, patient data, identifiers, endpoints, credentials, or proprietary integration details. The prototype is not presented as HIPAA compliant, clinically certified, or suitable for real patient care.*
