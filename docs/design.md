# MedGuard AI | Hospital, branch clinic, and lab integration

**Group D · DBU MSITM 6341 · Locked design baseline 1.0**  
Christopher Pakkia Raj Devasirvatham · Siyuan Yu · Zhan Shi

This revision expands the original design around one central hospital database, one branch clinic, a hospital Patient Records Management team, and one external specimen-processing lab. The MVP adds branch encounter and order creation and one authenticated lab read endpoint. All patients, users, orders, and specimens are synthetic. The MVP includes a security Review Queue and LLM explanations of audited facts. Lab result submission and general-purpose manager approvals remain stretch work. Changes to this baseline go through a reviewed GitHub pull request.

## 1. System architecture

```mermaid
flowchart LR
  R["Hospital records team"] --> W["Internal Flask screens"]
  B["Branch clinic"] --> W
  L["External lab client"] --> A["Lab API"]
  W --> S["MedGuard policy and request service"]
  A --> S
  S --> D["Central SQLite database"]
  S --> M["Risk scorer"]
```

The branch and records teams use the same internal Flask application under distinct roles. The lab runs a separate local Python client. Only the MedGuard service opens SQLite. The browser and lab client receive server-filtered responses.

## 2. Workflow and permissions

| Role | Record scope | Allowed operations | Identifier handling |
|---|---|---|---|
| Records specialist | Patients explicitly assigned to that staff member | View demographics, encounter history and lab orders | View approved contact fields. Display SSN as Restricted in the UI and omit its value from the response. |
| Records new hire | Patients explicitly assigned to that staff member | View basic demographics and encounter summaries | Omit full birth date, address, SSN and full clinical notes. |
| Branch clinician | Patients with an active assignment to the clinician's branch | View the treatment record, create an encounter and place a lab order | Include treatment fields from the branch allowlist. Omit SSN. |
| Lab vendor | Active orders explicitly assigned to the authenticated vendor application | Retrieve order and specimen instructions | Return opaque order and specimen references, requested tests, and specimen type. Omit demographics and clinical notes. |
| Authorized reporting staff | All patients within the reporting assignment | Run the approved broad report with a capacity check | Use an explicit field allowlist that excludes SSN. |
| Audit reviewer | Internal decision metadata | View audit decisions and manage active security holds | Omit patient identifiers, specimen references and clinical payloads. |

For the MVP, **SSN reads and unrestricted exports are denied. Authorized reporting staff may run the approved wildcard report within their assigned scope**. A synthetic SSN can exist in the central fixture for redaction testing. It is never serialized into a browser or vendor response. Staff work assignments and branch assignments are separate authorization checks.

### Locked demo scenarios

| Scenario | Participating actors | Trigger and result |
|---|---|---|
| New-hire impersonation | Intruder and MedGuard. Security reviewer for a suspicious valid session. | Use seeded synthetic sessions. Invalid session or unassigned patient → DENIED. A valid session with an unfamiliar device and unusual network context in the seeded scenario → FLAGGED, with no patient data and one review case. A changed IP alone is insufficient. |
| Registered lab lookup burst | Lab application, MedGuard and security reviewer | The branch first creates and collects assigned CBC orders. The lab can retrieve them at a normal pace. The 6th eligible lookup in 30 seconds or 11th in 60 seconds triggers FLAGGED, withholds order data, and opens one vendor hold. |
| Authorized wildcard report under load | Reporting employee and MedGuard | The same authorized report returns DEFERRED / SERVER_BUSY while the broad-report slot is occupied. The user retries when capacity is available and receives a bounded result page. |

The branch clinician sets up the lab scenario by recording an encounter, placing an order and marking its specimen collected. The records specialist and new-hire views demonstrate field-level permissions. The new hire's SSN export is a separate denial test.

### Decision handling

- Validate the caller and scope before any patient payload query. Resolve staff role from the server-side session and vendor identity from its credential. Use server-observed or seeded network context. The policy engine evaluates assignment and field permissions first.
- Count eligible lab attempts by authenticated vendor across sessions and IPs. Include the current attempt in rolling windows defined as (now − window, now]. Serialize count, triggering audit, and hold creation to prevent concurrent requests from passing the threshold together. Keep at most one active hold for the vendor. Subsequent eligible lookups stay withheld until an authorized reviewer clears the hold. Review actions are audited and a retry goes through the checks again.
- Interpret the UI's wildcard as all rows within the authorized report scope. Execute a fixed query with explicit projected fields, optional date bounds, pagination and an enforced query deadline. Reserve one broad-report slot atomically across server workers before the query starts. On busy capacity, return a retry-later response without starting the query or queueing background work. On timeout or error, terminate execution, discard incomplete output and release the slot after execution stops. The demo uses slot occupancy as the load signal.
- Use Isolation Forest to score policy-eligible requests using synthetic role-specific activity, request frequency and derived session signals. The deterministic lab thresholds and report admission checks apply independently of the model. Train on earlier routine events, calibrate on later labeled fixtures and test on a held-out chronological set.
- Give the reviewer an **Explain decision** action. A pre-trained LLM summarizes allowlisted recorded facts such as device familiarity, network change, lookup count, threshold and report-slot occupancy. Pass derived signals and reason codes. Exclude raw IPs, credentials, notes and patient payloads. Display the stored evidence if the explanation service fails. The LLM has no query, release or review authority.

## 3. Central data schema

Proposed SQLite data dictionary. IDs and external references are opaque text values. Store timestamps in UTC. Enable foreign keys on each connection. Unique constraints and indexes below are part of the implementation contract.

| Table | Fields and keys | Rules |
|---|---|---|
| `branches` | `branch_id` PK, `name`, `is_active` | Seed one active clinic. |
| `staff_users` | `user_id` PK, `display_name`, `role`, `branch_id` FK nullable, `is_active` | Require a branch for branch clinicians. Resolve role and branch on the server. |
| `patients` | `patient_id` PK, `first_name`, `last_name`, `birth_date`, `address` nullable | Import a normalized subset of Synthea patients. |
| `patient_identifiers` | `patient_id` PK/FK, `encrypted_ssn` nullable | Optional synthetic test fixtures. Keep encryption keys outside SQLite and Git. Exclude from routine patient queries. |
| `patient_branch_assignments` | `patient_id` FK, `branch_id` FK, `assigned_at_utc`, `ended_at_utc` nullable | Composite PK on patient, branch and assignment time. At most one active assignment per patient/branch pair. |
| `records_assignments` | `user_id` FK, `patient_id` FK, `assigned_at_utc`, `ended_at_utc` nullable | Composite PK on user, patient and assignment time. At most one active assignment per pair. |
| `encounters` | `encounter_id` PK, `patient_id` FK, `branch_id` FK, `clinician_id` FK, `occurred_at_utc`, `encounter_type`, `summary`, `clinical_notes` nullable | Branch clinician may create only for an actively assigned patient. |
| `vendor_apps` | `app_id` PK, `name`, `credential_digest`, `is_active` | Seed one active vendor and a second synthetic vendor identity for isolation tests. Store only a digest of the high-entropy demo credential. |
| `lab_orders` | `order_id` PK, `encounter_id` FK, `vendor_app_id` FK, `vendor_order_ref`, `specimen_ref`, `specimen_type`, `status`, `created_at_utc` | Use `ORDERED`, `COLLECTED`, `CANCELLED` states. MVP vendor reads require `COLLECTED`. Unique vendor/order-ref pair and unique specimen reference. |
| `lab_order_tests` | `order_id` FK, `test_code`, `test_name` | Composite PK on order and test code. An order requires at least one test. |
| `reference_map` | `app_id` FK, `patient_lookup_token`, `external_patient_ref` unique, `encrypted_patient_id`, `created_at_utc` | Composite PK on app and keyed lookup token. Retain this capability from the original design for a policy that explicitly permits a stable patient reference. The lab order response uses order and specimen references only. |
| `staff_sessions` | `session_id_digest` PK, `user_id` FK, `expires_at_utc`, `revoked_at_utc` nullable | Use server-resolved identity and seeded device/network signals for the demo. |
| `vendor_lookup_events` | `request_id` PK, `app_id` FK, `occurred_at_utc` | Index by app and timestamp for rolling counts. Store eligible attempts without order data. |
| `review_cases` | `case_id` PK, `trigger_request_id`, `subject_kind`, `subject_id`, `reason_code`, `evidence_json`, `opened_at_utc`, `reviewer_id` FK nullable, `closed_at_utc` nullable | Enforce one open case per subject. Use vendor identity or staff session as the hold subject. Store only approved evidence. |
| `report_slot` | One slot, `owner_request_id` nullable, `reserved_at_utc` nullable | Atomically reserve and release. Recover a stale slot only after confirming the previous worker stopped. |
| `audit_events` | `request_id` PK, `occurred_at_utc`, `actor_kind`, `actor_id` nullable, `action`, `decision`, `reason_code`, `risk_score` nullable, `policy_version`, `model_version` nullable, `safe_evidence_json` nullable | Index timestamp, plus decision and timestamp. Store server-resolved actor IDs. Exclude raw request bodies, patient IDs, SSNs, order refs, specimen refs and credentials. |

Index encounters by patient and timestamp and lab orders by encounter. Enforce role, order status and decision values with database checks. Decisions are ALLOWED, DENIED, FLAGGED, DEFERRED, or ERROR. Create an encounter or order and its success audit in the same transaction. Commit an allowed read audit before returning its payload. On a storage or scorer failure, withhold data and use a sanitized operational log if the audit database is unavailable.

### Seed and evaluation files

| File | Contents / owner |
|---|---|
| `patients.csv` | Normalize at least 1,000 Synthea records. Keep import and seed instructions reproducible. Siyuan. |
| `access_events.csv` | Event ID, timestamp, synthetic actor, action, branch or vendor context, request volume and resource category. Siyuan. |
| `access_event_labels.csv` | Event ID, scenario and anomaly label for evaluation. Keep labels out of features. Siyuan. |
| `masking_cases.csv` | Synthetic positive and negative cases with expected omission or safe output by role. Christopher. |
| `evaluation_metrics.json` | Model and dataset versions, threshold, held-out confusion matrix, precision, recall, F1 and supported identifier recall. Siyuan produces it and Zhan displays it. |

Train and calibrate using chronological partitions. Compute each event's history features using only earlier activity. Use routine, burst, and unusual-volume fixtures. Keep hard policy denials as a separate test category. Report the proposal's 95% masking recall target and actual per-type results.

## 4. Lab API contract

Proposed demo endpoint: `POST /api/v1/lab/order-lookup`. The lab client sends a bearer credential and JSON containing only `order_ref`. For the local demo, seed that reference as if it had been handed off with the specimen. Resolve the vendor identity from the credential. Scope the lookup to that vendor, verify the order is collected, apply risk scoring, and audit the outcome.

```json
{
  "decision": "ALLOWED",
  "request_id": "req-demo-013",
  "order_ref": "ord-demo-042",
  "specimen_ref": "spec-demo-042",
  "specimen_type": "Whole blood",
  "tests": [{"code": "CBC", "name": "Complete blood count"}]
}
```

| Outcome | External response |
|---|---|
| Valid, assigned, eligible order | HTTP 200 with the allowlisted fields above. |
| Missing or invalid credential | HTTP 401 with an opaque request ID. |
| Unknown, unassigned, ineligible, or flagged order | HTTP 403 with a generic decision and request ID. The internal audit distinguishes the reasons. |
| Invalid input | HTTP 400 with a generic validation error and request ID. |
| Required dependency unavailable | HTTP 503 with a generic error and request ID. |

Use the same policy, audit, and scoring service for the simulator and lab client. Treat the order reference as a lookup value and require authentication for every call.

## 5. Screens

| Screen | Main actions and states |
|---|---|
| Branch Patient List and Record | Select an assigned patient, review treatment history, and record a synthetic encounter. Show an empty state and a denied state where appropriate. |
| Lab Order | Choose a test and vendor, save the order, mark the specimen collected, and display the vendor order and specimen references for handoff. |
| Internal Patient Record | Show specialist and new-hire views using seeded demo personas. Render Restricted for the specialist SSN row without putting the value in HTML. |
| Reporting | Run the approved wildcard report. Show a bounded result, a busy retry message, a timeout message or a policy denial. |
| Security Review Queue | Show session and vendor holds, their triggering evidence and audit links. An authorized reviewer can clear or retain a hold and record the action. |
| External Lab Request Simulator | Enter an opaque order reference, see the safe response or denial, and open internal audit details. Use the separate Python client to demonstrate the actual API call. |
| Dashboard and Audit Log | Show counts and filter by role, action, decision and date. Open decision detail with reason, evidence, score and the optional LLM explanation. |
| Model Evaluation | Show held-out metrics, sample counts, threshold and masking results. |

Demo persona switching belongs to the local internal simulator. The API uses the vendor's own credential.

## 6. GitHub implementation plan

Keep this revision in `docs/design.md` after team review. Use one private `medguard-ai` repository with issues, short-lived branches, teammate review and pytest CI. Keep secrets, local databases and generated model files outside Git. The issue keys below are proposed.

| Issue | Owner | Deliverable and acceptance |
|---|---|---|
| MG-01 | Christopher | Initialize repo, CI, configuration and shared request/audit types. Teammates review the policy matrix and API contract. |
| MG-02 | Christopher | Build SQLite tables, migrations and seed hooks. Verify FK enforcement and atomic order/audit writes. |
| MG-03 | Christopher | Implement records and branch policies. Test assigned/unassigned cases, field omission, and full-export denial before query/scoring. |
| MG-04 | Christopher | Implement lab lookup API, credential binding and safe output. Test valid, cross-vendor, cancelled, flagged and storage-error requests. |
| MG-05 | Siyuan | Import synthetic patients and seed encounter, specimen, order and access-event fixtures. Provide reproducible demo inputs. |
| MG-06 | Siyuan | Implement risk features, scoring and held-out evaluation report. Demonstrate an eligible request being flagged with no payload. |
| MG-07 | Zhan | Build branch record, lab order and internal records screens. Verify each role receives its correct field set. |
| MG-08 | Zhan | Build reporting, lab request simulator, dashboard, audit and evaluation screens. Use shared fixtures before service integration. |
| MG-09 | Christopher + Zhan | Build a separate local vendor client and demonstrate the authenticated lookup against the Flask service. |
| MG-11 | Christopher | Implement authenticated staff sessions, suspicious-session/vendor holds, atomic sliding-window counts and review-case persistence. |
| MG-12 | Christopher | Implement report admission, bounded queries and busy/timeout auditing. |
| MG-13 | Zhan + Christopher | Build the Review Queue and explain-decision action against sanitized evidence. |
| MG-10 | All | Run clean-clone rehearsal, confirm the scenario acceptance checks and record contribution evidence. |

**Week 1** settles the schema, policies and fixtures. **Week 2** builds governance, data and screens in parallel. **Week 3** connects the Flask workflows, lab client and scorer. **Week 4** verifies failure handling, privacy checks and the presentation.

## 7. Release checks

- Branch clinicians can treat assigned patients, write encounters and create orders. Unassigned patient access releases no records.
- A specialist and new hire see different field sets for the same assigned patient. Response bodies and rendered HTML contain no raw SSN.
- New-hire full export is denied before any patient-row query. The Audit Log shows the actor, action and denial reason.
- The lab fetches only an assigned, collected order. An unknown order and another vendor's order yield the same external denial shape.
- A high-risk eligible lookup is flagged without releasing data. The audit store and dashboard agree on the outcome.
- Repeat runs use the same documented seed. Clean-clone setup runs the tests and demo without real data or credentials in Git.

- Impersonation fixtures prove invalid sessions are blocked and suspicious valid sessions produce one review case with zero released rows.
- Lab tests cover five allowed requests followed by a sixth within 30 seconds, plus a separate 60-second burst that crosses the 11-attempt threshold without already crossing the short window. Verify simultaneous attempts cannot bypass the hold.
- Report tests show busy requests never invoke the query, an authorized retry succeeds, only one concurrent request obtains the slot, and a timeout stops execution and releases the slot.
- Reference mapping tests show that one eligible external app receives a stable synthetic patient reference in the mapping fixture and a different approved app receives a different one. The specimen endpoint retains its order-scoped contract.
- Explanation tests cover denied, flagged, deferred and allowed cases. Verify the LLM receives only approved evidence and its failure leaves the enforcement outcome intact.
