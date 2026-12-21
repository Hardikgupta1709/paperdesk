# Paperdesk workflow state machines

The backend is authoritative. The frontend uses `frontend/workflow.js` and guards in `frontend/app.js`; persistent transitions live in `src/registration/workflows.py` and `storage.py`. Temporary parser stages live in `src/parser/workflow.py` and appear in extraction response JSON. UI request cancellation does not undo a server-side write; database version checks and submission recovery protect those operations.

## Business lifecycles

### 1. Registration review

| Current status | Ordinary decisions | Other guarded action |
|---|---|---|
| `pending` | `approved`, `needs_changes`, `rejected` | Update participant note |
| `resubmitted` | `approved`, `needs_changes`, `rejected` | Update participant note |
| `needs_changes` | None | Participant correction → `resubmitted`; organizer reopen → `pending` |
| `approved` | None | Organizer reopen → `pending` |
| `rejected` | None | Organizer reopen → `pending` |

Every review mutation requires the current `version`. Rejection, requested corrections, reopening and explicit note updates require a reason/note. Paid approval additionally requires a separately verified payment. Updating a note does not change the review state. Every accepted mutation updates the revision and appends review history in the same SQLite transaction.

Participant corrections are available from the tracking page only after the organizer requests changes. The participant uses the original registration ID and tracking code, cannot change event/category, retains the original fee/currency, may replace or retain documents, and resubmits to `resubmitted`. Existing accepted-paper rules are rechecked. A closed event does not prevent a requested correction. Payment verification resets when corrected documents/details are resubmitted. Corrections preserve the original tracking credentials. If a correction response is lost, track the registration before retrying; a stale/duplicate correction is rejected.

### 2. Payment

- Free registration: `not_required`.
- Paid registration with required receipt: `awaiting_receipt` (pre-submission) → `receipt_received` → `awaiting_verification`.
- `awaiting_verification` → `verified` or `verification_failed`.
- `verification_failed` → `awaiting_verification` or `verified`.
- `verified` → `awaiting_verification` (reset).

A payment-decision reason and current registration revision are mandatory. Finalized approved/rejected registrations must be reopened before changing payment verification. Receipts and OCR text are evidence for manual reconciliation, not proof of a successful transaction. Free registrations skip verification and reject new payment uploads.

### 3. Events

`draft` → `open` or `archived`; `open` → `closed`; `closed` → `open`, `completed` or `archived`; `completed` → `archived`. Archived events are immutable and hidden from public discovery. Drafts are private. The organizer UI defaults new events to draft (legacy API callers may still create an open event using `open: true`). Save settings using the current event `version`; every successful update increments it. `open` remains a compatibility projection of `status`. Registration requests from the current UI include the event revision reviewed by the participant. The transaction rechecks open state and version before commit.

### 4. Submission and recovery

The wizard follows paper → participants → review → submitting → complete (or error/uncertain). Save draft keeps the typed fields in this browser tab’s session storage. Attachments and final consent are excluded. During submission, back navigation and editable consent are blocked. A cryptographically random 256-bit submission recovery key is kept in browser session storage until the participant acknowledges the tracking credentials. The server stores only the hash of that key and a fingerprint of the original payload/files/event revision. Replaying the same key with the same payload returns the same registration ID and tracking code, even after event closure. A key reused with changed data is rejected; `/api/submissions/recover` recovers the committed result using the key. Treat the key like a private tracking credential. Session storage is not a permanent backup: save the tracking ID/code. If the server outcome is uncertain, retry unchanged data or refresh to check recovery before starting another registration.

For old API clients the key is optional; the one-attendee-per-event/email rule and existing event/paper/transaction uniqueness still prevent ordinary duplicates. API clients supplying a key must also supply `event_version`. Existing duplicate historical records are preserved. Legacy clients should be migrated to the recovery-key protocol.

### 5. Cloud export

`not_exported` → `exporting` → `exported`, `partially_exported`, `failed`, or `out_of_sync`. A local review/payment/correction revision after a successful export marks it `out_of_sync`. Failed/partial/out-of-sync exports can be retried. A durable lease and attempt token identify a running export. The lease expires after 15 minutes without phase progress; a subsequent retry reconciles remote objects. An older attempt may no longer update local workflow state. Folder/file creation or possible remote writes before a failure are classified conservatively as partial. Google calls are still synchronous, manually triggered and not atomic with SQLite; this is not a distributed exactly-once job queue. Use one app instance. The JSON manifest identifies the current exported documents; old remote attachments with different file names are not deleted automatically. Live Google credentials and permissions must be tested separately.

## UI and operational machines

| Workflow | State/controller |
|---|---|
| Registration steps | `wizard` transition table, visible step derived from named state |
| Category/payment requirements | Pure `requirements(category, fee, optional)` policy |
| Paper and receipt extraction | Separate extraction machines, stale file invalidation |
| Extracted fields | Per-field empty/automatic/manual ownership |
| Document Tools | Mode machine and extraction machine, explicit partial results |
| Submission | Wizard submitting/uncertain/complete; durable server idempotency |
| Registration approval | Persistent review table and revision guard |
| Event lifecycle | Persistent status/version; guarded event editor |
| Organizer authentication | Checking/anonymous/authenticating/authenticated/logging out; server-side session expiry |
| Tracking | Latest request controller, credentials changes invalidate results |
| Admin tabs | Named tab controller; refresh events on switch |
| Pagination/filtering | Latest request controller; applied filters separate from input changes |
| Detail viewer | Latest request controller; selected registration identity |
| Review/payment editor | Editing/dirty/saving/saved/closed, version conflicts |
| Event editor | Editing/dirty/saving/saved/closed; discard confirmation |
| Export | Durable phase/state and attempt lease; organizer display |
| Initialization | Request state/controller |
| Service health | Checking/online/offline; 30-second visible-page refresh |
| Parser stages | Request-local paper and receipt pipeline transitions |
| GROBID | Bounded retry/request/success/failure transitions, fallback |
| Rate limiter | Per-process sliding window and Retry-After |
| Extraction slots | Bounded permit acquisition/release |
| Notifications | Hidden/visible/timed dismissal |

## Migration and contract changes

SQLite migration is additive and runs on startup. It creates workflow columns, indexes, payment history and cloud export state without deleting registrations, documents, or tracking hashes. Old approved paid records remain approved, but are marked **awaiting verification**, rather than falsely asserting that verification occurred. Reopen and verify such registrations if needed. Back up the database before deploying a new version to production. API mutations for existing event/review/payment records now require the current `version`. `PATCH` review accepts `action=decide|reopen|note`.

New endpoints:
- `POST /api/submissions/recover` — private submission recovery key.
- `POST /api/corrections/details` — private registration ID + tracking code, only when corrections are requested.
- `POST /api/corrections` — multipart correction with `ident`, `tracking_code`, `version`, `payload`, optional replacement files.
- `PATCH /api/admin/submissions/{id}/payment` — administrator, `{status,note,version}`.

## Verification

Run `npm run build` and `npm test` from the root. The latter executes pure frontend transition tests and backend/parser tests against isolated SQLite databases, including an old-schema migration, duplicate request recovery, real OCR, transition guards, stale versions, participant corrections, interrupted export lease recovery and mocked Google outcomes. Use the built-in synthetic fixtures for additional browser tests. No external service credentials are needed for the regression suite.
