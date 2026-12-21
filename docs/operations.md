# Paperdesk registration service

A reusable full-stack registration workflow for academic meetings and conferences.

## Run

From the repository root, install the API requirements in a Python 3.10+ virtual environment. Install the Tesseract binary through your system package manager (macOS: `brew install tesseract`; Debian/Ubuntu: `apt install tesseract-ocr tesseract-ocr-eng`).

```bash
pip install -r requirements-api.txt
export ADMIN_PASSWORD='your-long-unique-password'
python app.py
```

The server defaults to `127.0.0.1:8000`. See the [root README](../README.md) for Compose and CI.

### Organizer workflow

1. Sign in at `/admin` with the configured password.
2. Open **Events & fees** to edit the example event, or create a new event.
3. Choose a currency and fees for students/researchers, academics, industry participants, and attendees. Zero means free. Enter a payment page if applicable.
4. Optionally paste the accepted paper IDs from your review system, one per line. The whitelist is private and the backend enforces it. Leaving the list empty means paper eligibility is checked manually.
5. Move a draft event to **Open**. Attendees use the public Events page. Close, complete or archive events through the valid lifecycle transitions.
6. Review registrations in the organizer dashboard, download documents, manually confirm eligibility and actual payment with official records, save a payment verification decision (with a reason), then choose the registration decision. Paid registrations cannot be newly approved until verified.
7. Export the filtered table as CSV or, if configured, export individual records to Google.

### Participant workflow

Select an open event and category. Uploading a paper automatically fills paper and author fields on step one. Step two collects participant details. A positive registration fee requires a receipt, transaction ID and payment amount. Free categories skip payment. Check the extracted values and explicitly submit on the final review screen. The server checks the file type, required details, payment amount and duplicate paper/transaction identifiers. On success, the participant receives an ID and private tracking code. Both are needed on the tracking page. Keep the tracking code; the database stores only its hash. The organizer can mark a pending or resubmitted registration approved, needs changes, or rejected, with a participant-visible note. When changes are requested, the participant can track the same registration, open the correction form, retain or replace documents and resubmit. Final decisions can be reopened explicitly with a reason. The UI uses a private recovery key in session storage to recover an interrupted submission; save the tracking ID and code before closing the tab.

### Document tools

The independent extraction workspace at `/registration?view=tools` supports uploads and built-in synthetic samples. It calls the same API as the registration form, displays the extraction source, elapsed time, detected and missing fields, warnings, and JSON, and does not create a registration. Included samples cover text and scanned papers, PNG and JPEG receipts, and text and scanned PDF receipts. The synthetic receipts intentionally do not represent real payments. To regenerate all six files from the repository root, run `python scripts/generate_samples.py` with the API dependencies installed.

## Environment variables

| Variable | Purpose |
|---|---|
| `ADMIN_PASSWORD` | Organizer password, at least 12 characters; no fallback |
| `DATABASE_PATH` | Persistent SQLite database; default `instance/paperdesk.sqlite3` |
| `HOST`, `PORT` | Launcher bind address and port |
| `APP_ORIGIN` | Expected external origin; required behind HTTPS reverse proxy |
| `COOKIE_SECURE` | Set true for HTTPS installations |
| `TESSERACT_CMD` | Tesseract executable, default `tesseract` |
| `OCR_LANGUAGE` | Installed Tesseract language, default `eng` |
| `GROBID_URL` | Optional administrator-controlled GROBID API base URL |

No credentials, uploaded documents, or live databases belong in Git.

### GROBID

When an organizer sets `GROBID_URL`, Paperdesk validates each manuscript and sends it to that service by default. Use a trusted private instance for unpublished papers. The form and Document tools select the parser automatically. For local-only processing, leave the URL unset or send `allow_grobid=false` to the API.

If GROBID fails or returns incomplete metadata, the local PyMuPDF parser reads missing fields. It uses Tesseract on scanned pages within the first two pages. Without a configured service, extraction runs locally. Payment receipts always use local PDF text or OCR.

### Receipt parser

JPEG, PNG, text PDFs and scanned PDF receipts are supported. The receipt parser uses PyMuPDF text extraction or bounded Tesseract OCR, then extracts labelled transaction/reference IDs, UTR, currency, amount, date, method, UPI ID, bank, and apparent status. The registration form retains the information required for review. A detected successful status is **not evidence that a payment has cleared**. An organizer must reconcile payment with official bank/payment-system records; Paperdesk does not charge cards or verify payments through a payment provider.

Limits: 12 MB and 100 pages per paper, 8 MB and five pages per receipt PDF, 20 megapixels per receipt image. OCR runs with an execution timeout, two concurrent extraction requests, and a maximum of two scanned receipt pages per request.

### Optional Google Drive and Sheets export

Install `requirements-cloud.txt`. Set:

- `GOOGLE_DRIVE_FOLDER_ID`, `GOOGLE_SHEET_ID`.
- Either `GOOGLE_SERVICE_ACCOUNT_JSON`, or all of `GOOGLE_OAUTH_REFRESH_TOKEN`, `GOOGLE_OAUTH_CLIENT_ID`, and `GOOGLE_OAUTH_CLIENT_SECRET`.

Grant the configured identity write access to the relevant destination, including an appropriate Drive location for its storage/quota. For OAuth, enable Drive and Sheets APIs and grant the required scopes. The organizer explicitly triggers the export from the registration detail page. It creates or updates a folder named by registration ID, stores documents and the current JSON summary, and writes the row to the dedicated **Paperdesk** worksheet. It never changes file sharing permissions. If any step fails, the UI reports failure, and the authoritative SQLite registration remains intact. Retrying locates the existing folder/files and spreadsheet row. The persistent export state records progress, failure/partial completion, completed revision and out-of-sync revisions. Review permissions and data residency before enabling exports of participant documents. Live credentials and destination access must be tested by the organizer.

## API summary

| Method | Endpoint | Access |
|---|---|---|
| GET | `/api/health` | Public |
| GET | `/api/events` | Public (accepted IDs hidden) |
| POST | `/api/extract/paper` | Public, multipart file and `allow_grobid` (default true) |
| POST | `/api/extract/receipt` | Public, multipart file |
| POST | `/api/submissions` | Public, multipart JSON payload + documents |
| POST | `/api/status` | Tracking ID and code |
| POST | `/api/submissions/recover` | Private recovery key |
| POST | `/api/corrections/details` | Tracking ID/code; needs changes |
| POST | `/api/corrections` | Tracking ID/code; current version |
| POST | `/api/admin/login` | Password |
| GET/POST | `/api/admin/events` | Organizer |
| PUT | `/api/admin/events/{id}` | Organizer |
| GET | `/api/admin/submissions` | Organizer, filtered/paginated |
| GET/PATCH | `/api/admin/submissions/{id}` | Organizer; PATCH requires current version |
| PATCH | `/api/admin/submissions/{id}/payment` | Organizer; current version and reason |
| GET | `/api/admin/submissions/{id}/documents/{kind}` | Organizer |
| GET | `/api/admin/export` | Organizer, CSV |
| POST | `/api/admin/submissions/{id}/export-google` | Organizer, optional configuration |

## Non-functional requirements and boundaries

- **Security:** no default password, hashed random session and tracking tokens, HTTP-only same-site cookies, same-origin checks, sensitive endpoints require organizer sessions, response security headers, protected file downloads, content validation, size/processing limits, basic per-client throttling, parameterized SQL, CSV formula protection. TLS and secure cookies must be configured for public hosting. This is not a formal penetration test.
- **Reliability:** SQLite transactions commit documents and registration together. Unique indexes prevent duplicate event-specific paper IDs or transaction IDs. Registration fee and event name are preserved as submission snapshots. Google export is optional rather than a required persistence dependency.
- **Privacy:** configured GROBID services receive papers by default. Receipt processing is local. Organizer cloud export is a separate manual action. Tracking lookups reveal only status and the organizer's note, not the full registration. Deploy on a controlled host, restrict database access, and define retention, consent and deletion policies appropriate to your event.
- **Accessibility:** semantic HTML, form labels, focus states, step indications, accessible status messages, keyboard navigation and responsive layouts. Browser accessibility audit and real-device testing are still required before public launch.
- **Scalability:** suitable for a single application instance and small-to-medium conferences. For larger or multi-replica installations, use a shared relational database/object storage, a job queue for parsing, centralized authentication/rate limits, and monitored infrastructure.
- **Maintainability:** separated parsing, persistence, integration, API, and UI modules; regression tests; container configuration and CI.
- **External requirements:** no direct payment provider, CMT API, SMTP server, institutional identity provider, malware scanning service, or external production hosting is configured. Payment links and acceptance lists are configurable; manual reconciliation is intentional. The system does not send confirmation email automatically. Add provider-specific integrations only after choosing providers and establishing credentials.

## Parser CLI

```bash
python main.py /path/to/paper.pdf
python main.py /path/to/receipt.png --receipt
python main.py /path/to/paper.pdf --grobid-url http://localhost:8070 --output-dir ./output
```

The last example explicitly sends the uploaded PDF to the specified GROBID service. CLI JSON/CSV output is optional.

## Test suite

```bash
python -B -m unittest discover -s tests -v
```

The suite also includes explicit workflow transition tests, revision conflicts, idempotency, migration and cloud export recovery. See the [server rules](../src/registration/workflows.py) and [frontend transitions](../frontend/workflow.js). The suite covers synthetic paper metadata, TEI, emails, receipt regex, real image OCR, scanned PDF OCR, invalid documents, public/protected routes, paid and free registrations, acceptance lists, duplicate detection, tracking privacy, durable restart, organizer review, CSV and cloud-export failure handling. Google and GROBID live services are not contacted by tests. Run browser end-to-end checks on a machine that permits serving localhost, and test the container with the actual deployment dependencies before launching.
