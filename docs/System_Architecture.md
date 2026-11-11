# ShipQuote System Architecture

**CIS 553 | Group 1 | Version 1.0 | October 20, 2026**

**Status: Proposed baseline for team review.** This document consolidates the Phase 2 requirements and the architecture decisions developed during planning. Proposed resolutions require team agreement; they do not establish instructor approval or completed implementation. The Markdown is the working source. The complementary PDF presents the same content with rendered diagrams.

## 1. Purpose, scope, and business rules

ShipQuote supports shipping RFQ intake, AI-assisted extraction and summarization, human confirmation, cost estimation, vendor quotation submission, comparison, and an explained recommendation. The initial scope is NAICS 484121: point-to-point, full-truckload general freight with firm-fixed pricing. Hazardous or sensitive cargo, subcontracting, amendments, blanket purchase agreements, and NAICS 484210 are excluded from this baseline. [1, 2]

### Actors and ownership

| Actor | Responsibility and access |
| --- | --- |
| RFQ Analyst | Represents the requesting organization in the prototype. Owns RFQ records; creates, reviews, confirms, publishes, and closes them; compares quotations and records a selection. |
| Transportation Vendor | Provides transportation directly. Views published RFQs, generates private planning estimates, and submits and views its own quotations. |
| Administrator | Manages accounts, configuration, and processing failures. Administrative status alone does not authorize business approval or selection. |

Each RFQ has one owning analyst account. Ownership controls the ShipQuote record, not the original federal solicitation. Preserve the original document and source identifier. Shared organizational ownership is deferred. Role names replace inconsistent uses of Contractor and Contractor User in the source use cases.

The business lifecycle is **Draft -> Confirmed -> Published -> Closed**. Requirements can be corrected before publication. A correction returns a confirmed RFQ to Draft and makes previous estimates stale. Publication freezes requirements. Vendor submissions require Published status and a deadline that has not passed. Analysts may close an RFQ; passing its deadline also blocks new submissions even before its displayed status is updated.

### Comparison and recommendation

Compare quotations for the same RFQ and shipment scope, in USD. First classify each quotation as Meets requirements, Does not meet requirements, or Needs review against explicitly modeled mandatory conditions. Missing or ambiguous information requires review. This is not a comprehensive legal compliance determination.

Recommend the lowest total price among eligible quotations. Ties remain ties; no eligible quotations produce no recommendation. One eligible quotation is identified as the sole eligible offer. Application code determines eligibility and ranking. An LLM may explain recorded results but cannot alter the ranking. The analyst makes the selection. Internal selection does not execute a federal contract award.

Automated SAM.gov ingestion, future-opportunity recommendations, weighted ranking, and external bid submission are deferred. The buyer/analyst interpretation and recommendation rule are proposed resolutions of conflicting source descriptions. [1, 2]

<!-- pagebreak -->

## 2. Logical architecture and responsibilities

Use a **three-tier web architecture with a modular monolithic backend**. React provides presentation, FastAPI hosts application operations, and PostgreSQL plus document storage provide persistence. Logical modules share one backend deployment. The external LLM is accessed through a backend integration interface. This applies the lecture's functional decomposition, layering, and separation of responsibilities. [3, slides 2-5, 55-59, 64-78, 95]

### Figure 1. Component view

```mermaid
flowchart TD
    UI["React presentation"] -->|"HTTPS / JSON"| API["API handlers and access checks"]
    subgraph Backend["FastAPI backend"]
        API --> APP["RFQ, review, estimation, quotation and comparison modules"]
        APP --> INF["Persistence and integration interfaces"]
    end
    INF --> DB[("PostgreSQL")]
    INF --> FILES[("Document storage")]
    INF --> LLM["External LLM API"]
```

| Module | Responsibility | Traceability |
| --- | --- | --- |
| Identity and access | Authentication, roles, and record ownership checks | FR01-02; UC01 |
| RFQ management | Creation, uploads, publication, retrieval, closure | FR03-04, FR10, FR12; UC02, UC06 |
| Document analysis | Text extraction, LLM calls, structured-output validation | FR05-07; UC03 |
| Review and confirmation | Corrections, required-field validation, confirmation | FR08; UC04 |
| Estimation | Reproducible calculation and storage of cost breakdowns | FR09, FR12; UC05 |
| Quotation management | Validate, submit, store, and retrieve vendor offers | FR11-12; UC07 |
| Comparison and recommendation | Eligibility, price ranking, supporting explanation | FR13-14; UC08-09 |
| Dashboard | Present authorized records and operation status | FR15 |

API handlers translate requests and responses. Application modules enforce business rules. Infrastructure components encapsulate SQL, files, PDF tools, and external calls. The browser has no database or LLM credentials. Modules use explicit operations rather than editing each other's records directly.

Keep authoritative pricing, permissions, and workflow rules on the backend. Client validation improves usability but does not replace server checks. Use LLM and pricing interfaces so providers or data sources can change without changing the RFQ workflow. Microservices are deferred because independent deployment is not an established requirement.

<!-- pagebreak -->

## 3. Data model and authoritative records

The domain model distinguishes source evidence, AI proposals, reviewed requirements, calculated estimates, and vendor offers. The following conceptual entities guide detailed schema design; they are not a complete database specification.

| Entity | Principal information |
| --- | --- |
| User | Identifier, role, account status, credential reference |
| RFQ | Owner, title, source identifier, submission deadline, business status |
| RFQDocument | RFQ reference, original filename, persistent file reference |
| AnalysisRun | RFQ, status, extracted values, summary, model and prompt identifiers, timestamps, error |
| ShipmentRequirements | RFQ, origin, destination, cargo, weight, dimensions, dates, conditions, revision, confirmation details |
| Estimate | RFQ, requesting user, requirements revision and input snapshot, pricing version, assumptions, cost breakdown, total |
| VendorQuotation | RFQ, vendor, total price, delivery commitment, conditions, submission time |
| Recommendation | RFQ, evaluated quotation IDs, eligibility results, rule version, recommended ID or tie, explanation, creation time |

### Associations and lifecycle

- One User owns zero or more RFQs; every RFQ has exactly one owner.
- One RFQ has zero or more documents, analysis runs, estimates, and quotations. Manual entry permits an RFQ without an uploaded document.
- Each RFQ has one current ShipmentRequirements record, initially incomplete if necessary. Each edit increments its revision.
- Each Estimate references one RFQ and one requirements revision. Preserve the actual calculation inputs so an old estimate remains explainable after corrections.
- Each VendorQuotation belongs to exactly one RFQ and one submitting vendor. Submitted quotations are fixed in the initial version; allow at most one submitted quotation per vendor per RFQ.
- Each Recommendation records the quotation set evaluated. A later submission makes an earlier recommendation stale and requires recomputation before selection.

AI output never overwrites human-confirmed requirements automatically. Retain analysis results separately. Revised requirements make associated estimates stale. Published RFQs remain immutable in this version. Preserve published RFQs and submitted quotations; archive rather than hard-delete them.

### Data and pricing conventions

Use explicit measurement units, USD currency, and decimal monetary arithmetic or integer cents. Store submission deadlines with timezone information. Missing extracted values remain null. Record source page references where extraction supports them; otherwise identify the source document and relevant excerpt.

An estimate is private to its requesting user. Vendors cannot see competing quotations or other users' estimates. The owning analyst can compare all submitted quotations for its RFQ.

The initial pricing model uses recorded distance, rate, fuel surcharge, and additional charges: **total = distance x rate + fuel surcharge + additional charges**. These are configurable inputs, not LLM-invented values. The actual distance/rate source and required pricing fields remain team decisions. Block estimation when required inputs are unavailable. Label assumed inputs and demonstration pricing explicitly.

<!-- pagebreak -->

## 4. Processing and interaction design

The analysis module uses a staged pipeline: PDF extraction produces text; preparation organizes it; LLM analysis proposes fields and a summary; validation checks structure; persistence saves a result awaiting review. Stages have explicit input/output contracts and can be tested independently. They can remain functions within one application. Human confirmation follows the pipeline as a separate business gate. [3, slides 101-105]

### Figure 2. Analyze, confirm, and estimate

```mermaid
sequenceDiagram
    actor Analyst
    participant UI as Web interface
    participant App as Backend
    participant LLM as LLM API
    participant Store as Persistent storage
    Analyst->>UI: Upload RFQ
    UI->>App: Submit document
    App->>Store: Save document and RFQ
    UI->>App: Request analysis
    App->>Store: Create AnalysisRun
    App-->>UI: Analysis ID and status
    App->>LLM: Analyze prepared text
    LLM-->>App: Proposed fields and summary
    App->>Store: Save validated result or failure
    UI->>App: Retrieve analysis status and result
    App-->>UI: Result for review
    Analyst->>UI: Correct and confirm
    UI->>App: Save corrections and confirm
    App->>Store: Save confirmed requirements
    UI->>App: Request estimate
    App->>App: Check confirmation and pricing inputs
    App->>Store: Save estimate and input snapshot
    App-->>UI: Cost breakdown or validation error
```

The early analysis acknowledgement is the target interface. The diagram does not promise restart-safe execution; the feasibility test selects in-process execution or a durable worker behind that interface. Analysis status is independent of RFQ business status: Pending, Running, Succeeded, or Failed.

### Submission and comparison behavior

The vendor opens a published RFQ, prepares an offer, and submits it. The backend checks identity, RFQ status, deadline, required fields, and duplicate submission before saving. Enforce duplicate prevention in the database transaction. The analyst requests comparison; the backend evaluates the recorded conditions and prices, then stores a recommendation with the evaluated quotation IDs. Final selection requires a current recommendation and an eligible quotation.

### Failure paths

Unreadable documents produce a clear error or a manual-entry path. Missing AI fields remain visible for correction. Invalid LLM output cannot confirm an RFQ. Record provider timeouts as failed analysis attempts and allow an authorized retry. Reject estimation before confirmation or with missing pricing inputs. Reject unauthorized or late quotations. Bound automated retries to avoid repeated API cost.

<!-- pagebreak -->

## 5. Deployment and principal interfaces

Use Docker Compose for local development. Serve the compiled React application through a web server that also routes API requests to FastAPI. Run PostgreSQL separately and attach persistent volumes for database and document data. One application host is sufficient for the proposed initial deployment; tiers do not require separate machines. Hosting provider and operational ownership remain open.

### Figure 3. Initial deployment view

```mermaid
flowchart TD
    B["User browser: React application"] -->|"HTTPS"| W
    subgraph H["Application host / Docker Compose"]
        W["Web server: static files and API proxy"] -->|"API requests"| A["FastAPI process"]
        A -->|"SQL"| D["PostgreSQL process"]
        A --> F[("Document volume")]
        D --> V[("Database volume")]
    end
    A -->|"HTTPS"| L["External LLM provider"]
```

Persistent volumes survive container replacement but are not backups. Configure backup and restoration of database and document data for the final environment. Keep credentials in deployment configuration, outside source control. Expose the web entry point; restrict database access to the application environment.

### Illustrative API contracts

| Operation | Endpoint | Principal rule |
| --- | --- | --- |
| Create / upload RFQ | POST /rfqs; POST /rfqs/{id}/documents | Analyst owner; editable RFQ |
| Analyze / retrieve result | POST /rfqs/{id}/analyses; GET /analyses/{id} | Return ID and status; enforce RFQ access |
| Correct / confirm | PATCH /rfqs/{id}/requirements; POST /rfqs/{id}/confirm | Owner; validate fields; track revision |
| Publish / close | POST /rfqs/{id}/publish; POST /rfqs/{id}/close | Owner; enforce lifecycle guards |
| Generate estimate | POST /rfqs/{id}/estimates | Authorized user; confirmed inputs |
| Submit quotation | POST /rfqs/{id}/quotations | Vendor; published RFQ; before deadline |
| Compare / recommend | GET /rfqs/{id}/comparison; POST /rfqs/{id}/recommendations | Owning analyst only |
| Record selection | POST /rfqs/{id}/selection | Owner; current comparison; eligible offer |

Use JSON with stable identifiers, explicit units, and consistent error codes/messages. Do not trust ownership or role values supplied by the client. Enforce object-level access on every record operation. The full authentication and read/list endpoint specification belongs to detailed API design.

<!-- pagebreak -->

## 6. Quality, decisions, and implementation handoff

### Verification and quality targets

Adopt the report's approximately 2-3-second normal interaction target provisionally, with status feedback for longer analysis, and its 95% availability target during final testing. Define workload and measurement window before acceptance testing. The presentation's CPU/bandwidth limits and shipping-classification precision metric require reconciliation; classification precision does not measure summary quality. [1, section 6.2; 2, slide 7]

Evaluate summary factual accuracy, critical-field coverage, omissions, and unsupported claims against human-checked RFQs. Record baseline and revised prompt/model versions. Keep evaluation separate from normal user requests. Use Pytest for business and API behavior, Ruff and ESLint for static checks, and GitHub Actions for continuous integration. Test access isolation, lifecycle guards, pricing arithmetic, duplicate submission, and stale recommendations. [1, section 4e]

### Decision register

| Decision | Proposed position / remaining action |
| --- | --- |
| Structure | Three tiers; one layered, modular backend. Team to adopt. |
| Actors and ownership | Buyer-side analyst; direct vendor; one analyst owner. Team to confirm business interpretation. |
| Recommendation | Lowest-priced eligible offer; no future-RFQ matching. Team to resolve UC09 wording. |
| Data intake and scope | Manual/PDF intake; NAICS 484121; no amendments. Team to confirm. |
| Pricing | Deterministic calculation from recorded inputs. Select rate and distance sources. |
| Analysis execution | Stable job/status interface. Select in-process execution or durable worker after testing. |
| Service and deployment choices | Confirm LLM provider, PDF/OCR support, authentication mechanism, hosting, budget, and owners. |
| Acceptance baseline | Reconcile nonfunctional requirements and define measurable workloads and summary-quality thresholds. |

### Remaining work

1. Review the decision register with the team and update conflicting use cases.
2. Assign module owners and agree on field types, permissions, and interface contracts.
3. Refine the conceptual data model into UML classes and a database schema; add quotation-comparison sequence and state diagrams.
4. Process approximately six varied RFQs, including long, tabular, incomplete, and scanned examples. Measure extraction quality, latency, cost, and failure/restart behavior. This is a feasibility test, not a statistically reliable accuracy study.
5. Choose the execution model and document its recovery behavior. A worker is warranted if analysis must survive backend restarts or exceeds acceptable request/process constraints.
6. Implement one complete upload-to-confirmed-estimate workflow, then vendor submission and comparison. Review model consistency before declaring the architecture baseline agreed.

**Architecture completion:** Each core requirement has a responsible module; interfaces, data ownership, execution locations, and critical failure paths are defined; blocking decisions are resolved or assigned with a clear temporary assumption. No implementation or feasibility testing is claimed by this document.

### Sources and maintenance

[1] CIS 553 Group 1. *CIS_553_Group_1_Project-Ph2(1).pdf*, Phase 2 project specification, supplied October 19, 2026. Sections 4-6.

[2] CIS 553 Group 1. *CIS 553 Phase 2 Presentation.pdf*, supplied October 19, 2026. Slides 3-7 and 9-19.

[3] Foyzul Hassan. *Design and Architectural Engineering*, CIS 553 lecture. Slides 2-6, 23-30, 40-52, 55-59, 64-78, 79-88, 95, and 101-105.

