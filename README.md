# ShipQuote

Shipping RFQ analysis and quotation management with separate analyst and vendor workspaces.

**Upload → text/OCR → extraction → checks → summary → human confirmation → bids → vendor selection.**

## Run locally

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp -n .env.example .env
python -m uvicorn web.app:app --host 127.0.0.1 --port 8000
```

Configure `OPENAI_API_KEY`, `OPENAI_BASE_URL` and `OPENAI_MODEL` in `.env` before
analysis. The endpoint must support the Responses API and structured JSON output.
`EIA_API_KEY` enables fuel-price updates; `ORS_API_KEY` enables address lookup and
truck road mileage. Install Tesseract for scanned PDFs (`brew install tesseract`
on macOS). Open **http://127.0.0.1:8000** and create an account.

## Docker and CI

With Docker Desktop running, use Docker Compose 2.24 or newer. Copy `.env.example`
to `.env` and configure the API credentials described above.

After the first successful publishing run on `main`, the private image is available
at `ghcr.io/msteeler/cis553-project:latest` for Intel/AMD and Apple Silicon machines.
The professor needs read access to the repository/package. Sign in with his GitHub
username and enter a **classic personal access token with `read:packages`** at the
password prompt, then pull and run:

```bash
docker login ghcr.io -u YOUR_GITHUB_USERNAME
docker compose pull
docker compose up --no-build --detach
```

To build from source instead, run `docker compose up --build --detach`.
Stop with `docker compose down`. To pin a submission version, set `SHIPQUOTE_IMAGE`
in `.env` to the same image address with the full published commit SHA as its tag.

Open **http://127.0.0.1:8000**. Compose reads your optional `.env` at runtime;
credentials and existing RFQ data are excluded from the image. Docker starts with
its own database. Named volumes preserve users, uploads and fuel snapshots across
restarts; `down --volumes` deletes those Docker data. Create an admin with
`docker compose exec app python -m web.admin --username your_admin`.

GitHub Actions checks pull requests to `main` and pushes to `main`: Ruff, startup,
unit tests and coverage, then Docker build, synthetic OCR and isolated startup
checks. Successful `main` runs then publish `latest` and commit-SHA image tags using
GitHub's built-in token; PRs never publish. The image stays private by default.
These checks do not call the AI or pricing providers. Image publishing delivers
the application for local use; it does not host a public website.

## Use the app

**Analyst:** upload an RFQ, analyze it, resolve flagged or missing information,
confirm the shipment and publish it. Compare at least two submitted offers,
optionally generate a recommendation, then **Confirm vendor**. This closes bidding
and locks the RFQ. The selection note is optional.

Extracted fields show High/Medium/Low source support, not accuracy percentages.
Review fields as needed; flagged proposals do not block a summary of supported
facts. Missing shipment inputs still need completion before confirmation.

**Vendor:** review published RFQs. To estimate costs, locate the addresses, confirm
the matches and calculate road miles. Enter MPG, non-fuel cost/mile, markup and
extra costs, then choose your actual bid. Submitted bids are locked. Each vendor receives only its
own Selected/Not selected notification, refreshed every 15 seconds while visible.
Use separate browser profiles to try both roles.

**Admin:** browse database tables/JSON, enable or disable accounts, and archive or
restore RFQs. Actions are logged; passwords and session secrets are hidden. Create
an admin locally, then sign in normally (admin is unavailable in signup):

```bash
python -m web.admin --username your_admin
```

Comparisons prioritize earliest delivery inside the required window, then lowest
price. When requested, the LLM can
review written vendor conditions against the RFQ. Technical compliance still needs
human review. New document versions and previously published bids stay separate.

## Code map

| Location | Purpose |
|---|---|
| `ShipQuote/` | HTML/CSS and JavaScript views; `quotations.js` renders bid decisions |
| `web/app.py` | RFQ upload and background analysis endpoints |
| `web/auth.py` | Authentication, roles and expiring sessions |
| `web/admin.py` | Database browsing, account controls, RFQ archiving and admin bootstrap |
| `web/market.py` | Publication, vendor bids, comparison and vendor-confirmation endpoints |
| `web/store.py` | SQL records, ownership, versions and atomic vendor selection |
| `web/workflow.py` | Connect the AI functions to saved run files |
| `rfq/` | PDF/OCR, extraction, evidence checks, summaries, confirmation and pricing rules |
| `prompts/`, `schemas/` | LLM instructions and structured-data contracts |
| `data/pricing/` | Fuel collection, geocoding and truck-route collection |
| `docs/` | Reference architecture and project PDFs |

Data are plain dictionaries/JSON; processing rules are functions (Data-Oriented
Programming). The optional CLI is documented by `python extract_rfq.py --help`.
Pricing commands are in [data/pricing/README.md](data/pricing/README.md).
Dataset download instructions are in [DATA_WORKFLOW.md](DATA_WORKFLOW.md).

## Storage and current limits

SQLite defaults to `data/app/rfq.sqlite3`. PDFs, original AI responses, derived
checks, summaries and decisions are separate files under `data/app/<rfq_id>/`.
The database references those files. New outputs preserve previous results.
Credentials, databases, generated runs and local backups are excluded from Git.

Web estimates use saved ORS road miles and contractor inputs; unknown fees stay
unknown. Routes include travel to pickup and an optional return. Generic truck
routing does not validate actual vehicle restrictions or live traffic. Shared LTL tariffs are not implemented.
Evidence matching is not a factuality score. Independent labeled RFQs are still
needed for summary-quality evaluation. Automated tests and CI are included;
hosted deployment is pending. This prototype uses one server process and local file storage.
