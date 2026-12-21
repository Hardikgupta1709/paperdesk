# Paperdesk

Paperdesk handles conference registration for authors with accepted papers and for attendees. Organizers can run several events from one installation, set fees by category, collect manuscripts and payment receipts, and follow each registration through review and corrections.

[Quick start](#quick-start) · [Try a sample](#try-a-sample) · [Organizer guide and API](docs/operations.md) · [Workflow rules](src/registration/workflows.py)

![University campus illustration from the Paperdesk events page](frontend/campus.webp)

## How registration works

1. **Choose an event.** Search the event list, select an open conference and choose a registration category. The conference panel shows dates, venue, organizer contact and the fee for that category.
2. **Upload the paper.** Authors enter their conference paper ID and upload a PDF. Paperdesk fills in the title, abstract, keywords, authors, affiliations and corresponding email where available. Authors can edit the results. Attendees skip this step.
3. **Add participant and payment details.** A free category skips payment. A paid category requires a receipt, a transaction ID or UTR, and an amount covering the fee.
4. **Review and submit.** Save the registration ID and private tracking code. Use both to check the decision, read organizer feedback or submit requested corrections.

The organizer can restrict an event to a private list of accepted paper IDs. Duplicate paper and transaction IDs are blocked within each event. The original fee is preserved if prices change after registration.

## Quick start

### Docker Compose

Docker includes Tesseract and the Python dependencies. Run these commands in a terminal with Git and Docker Compose installed.

```bash
git clone https://github.com/Hardikgupta1709/paperdesk.git
cd paperdesk
cp .env.example .env
```

Set `ADMIN_PASSWORD` in `.env` to a unique password of at least 12 characters. Then start the service.

```bash
docker compose up --build
```

Open [Paperdesk](http://localhost:8000/) and select the example conference. Compose binds to localhost and stores registrations and uploads in the `paperdesk-data` volume.

### Python

Use Python 3.10 or later. Install Tesseract for image receipts and scanned PDFs with `brew install tesseract` on macOS or `sudo apt install tesseract-ocr tesseract-ocr-eng tesseract-ocr-hin fonts-dejavu-core` on Ubuntu.

From the repository root in Bash or Zsh, run the following. The password prompt keeps the secret out of shell history.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-api.txt
export ADMIN_PASSWORD="$(python -c 'from getpass import getpass; print(getpass("Organizer password (12+ characters): "))')"
python app.py
```

The Python launcher reads environment variables from the shell. Compose reads `.env`. FastAPI serves the HTML, CSS and JavaScript directly, so the application can run without Node.js.

## Try a sample

Open [Document tools](http://localhost:8000/registration?view=tools), choose **Research paper** or **Payment receipt**, then select **Run sample extraction**. The [six synthetic examples](frontend/samples/) cover text PDFs, scanned PDFs, PNG and JPEG. Inspect the fields and structured JSON without creating a registration.

| Document | Processing | Upload limits |
| --- | --- | --- |
| Research paper | GROBID header extraction first when configured. PyMuPDF fills missing fields, with Tesseract for scanned pages. | PDF up to 12 MB and 100 pages |
| Payment receipt | Local PDF text extraction or Tesseract OCR for images and scans. Retries difficult amount/currency regions with additional bounded OCR passes, including Hindi OCR for rupee glyphs on Indian receipts. Detects payment references, amount, currency, date, time, method and other available details. | PDF up to 8 MB and 5 pages, or PNG/JPEG up to 8 MB and 20 megapixels |

To use GROBID, set `GROBID_URL` to a trusted service base URL reachable from the application. For example, use `http://localhost:8070` when both processes run directly on the same computer. Inside a container, use a hostname reachable from that container (for example, `http://grobid.railway.internal:8070` for a healthy GROBID service in the same Railway environment). A configured URL alone does not indicate the service is reachable. Transient connection failures are retried with a short backoff to accommodate sleeping services; processing timeouts fall back locally. Leave the setting empty for local extraction only. Configured GROBID services receive manuscript PDFs. Receipts are processed locally.

You can also run the parsers from the command line with the Python environment activated.

```bash
python main.py frontend/samples/sample-paper.pdf
python main.py frontend/samples/sample-receipt.png --receipt
```

Pass `--grobid-url` to enable GROBID for a CLI paper extraction or `--output-dir ./output` to save JSON and CSV results.

## Run a conference

| Page | What to do |
| --- | --- |
| [Organizer portal](http://localhost:8000/admin) | Sign in, edit or close the example event, then create your conference under **Events & fees**. Set the currency, category fees and payment instructions before opening registration. |
| [Events](http://localhost:8000/) | Check the published details and test each registration category before sharing the event link. |
| [Track submission](http://localhost:8000/status) | Participants use their ID and private code to view status or respond to a correction request. |

**Payment review is manual.** OCR reads what a receipt displays. Organizers must reconcile paid registrations with official payment records and record a verification decision before approval. Paperdesk does not collect funds.

Organizers can download protected documents, review change history and export filtered registrations as CSV. [Google Drive and Sheets export](docs/operations.md#optional-google-drive-and-sheets-export) is optional and organizer-initiated.

## Development and testing

With the Python environment active and Node.js 22 installed, run the checks from the repository root. No npm package installation is required.

```bash
npm run build
npm test
```

The build checks syntax and frontend assets. Tests exercise registration, corrections, payment rules, workflow transitions, SQLite recovery, PDF parsing and OCR with isolated data. Image tests require Tesseract and a supported TrueType font. CI also builds the Docker image.

| Code | Responsibility |
| --- | --- |
| [server.py](server.py) | FastAPI routes, upload validation, sessions and access control |
| [frontend/](frontend/) | Participant and organizer interfaces, client-side workflows and sample documents |
| [src/parser/](src/parser/) | GROBID client, PDF metadata, receipt recognition and OCR |
| [src/registration/](src/registration/) | SQLite storage, workflow rules and optional cloud export |
| [tests/](tests/) | API, frontend, parser and persistence tests |

## Deployment and upgrades

The default setup uses a single application instance and SQLite. Back up the database and uploaded documents before upgrades. Native Python runs store them in `instance/paperdesk.sqlite3` by default. Use `DATABASE_PATH` to choose another location. Removing the Compose volume deletes the stored registrations.

### Railway

Deploy from this repository's main branch using the root Dockerfile. Attach a Railway Volume at `/data` to retain registrations and documents across deployments. The Dockerfile leaves volume provisioning to the host; Docker Compose continues to mount its named volume locally.

Configure the service with `ADMIN_PASSWORD` (12+ characters), `DATABASE_PATH=/data/paperdesk.sqlite3`, `PORT=8000`, `COOKIE_SECURE=true`, and `APP_ORIGIN` equal to the generated HTTPS domain. Set the domain target port to 8000 and the health check path to `/api/health`. Leave custom build and start commands unset. Railway mounts volumes as root; if the service cannot write to the mounted volume, its documented permission workaround is `RAILWAY_RUN_UID=0`, which runs the service as root on Railway. See the [Railway volume documentation](https://docs.railway.com/volumes). Keep the volume attached during redeployment.

Before public deployment, configure HTTPS, set `APP_ORIGIN` to the public origin and enable `COOKIE_SECURE=true`. Keep credentials, databases, real receipts and participant exports out of version control.

If you are migrating from a CSV-based installation, back up the original records and uploads separately. Paperdesk does not import them automatically.

See the [operations guide](docs/operations.md) for environment variables, API routes and deployment limits, and the [workflow rules](src/registration/workflows.py) for the allowed event, review, payment and export transitions.
