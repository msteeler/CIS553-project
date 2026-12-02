# ShipQuote

CIS 553 group project for shipping RFQ analysis and quotation management.

**PDF/text → OCR if needed → structured extraction → source checks → summary → analyst confirmation → contractor bids → vendor selection.**

Team: Michael Steele, Carter Korzenowski, Alex Forde and Malek Garrach.

## Build and run

Start Docker Desktop with Docker Compose 2.24 or newer, then:

```bash
git clone https://github.com/msteeler/CIS553-project.git
cd CIS553-project
cp -n .env.example .env
docker compose build app
docker compose up --no-build --pull never --detach app
```

Open **http://127.0.0.1:8000** and create an analyst or contractor account.
The database tables initialize automatically. Docker includes Python, Tesseract
and the application dependencies.

Edit `.env` before using the external services:

| Setting | Purpose |
|---|---|
| `OPENAI_API_KEY` | LLM provider key for extraction and summaries |
| `OPENAI_BASE_URL` | Provider endpoint; the example uses the U-M GPT Toolkit |
| `OPENAI_MODEL` | Model supporting the Responses API and JSON Schema output |
| `EIA_API_KEY` | Diesel-price references for optional budgets |
| `ORS_API_KEY` | Address lookup and truck road mileage for optional budgets |

Keep `.env` private. If you change it while Docker is running, apply the changes
with `docker compose up --no-build --detach --force-recreate app`.

Stop the app with `docker compose down`. Named volumes preserve accounts,
uploads and saved results; `docker compose down --volumes` deletes those data.

## Use the application

- **RFQ analyst:** upload PDFs or enter a description, analyze, review uncertain
  or missing fields, confirm requirements and publish. Compare at least two bids
  and confirm a vendor. Selection closes bidding.
- **Contractor:** read published requirements, optionally calculate a budget,
  then choose an offered price, delivery date and conditions. Save a private draft
  or submit the quotation. Submitted quotations are locked; each contractor sees
  their own selected/not-selected result.
- **Administrator:** inspect database records, manage account access, and
  archive/restore RFQs. Changes are logged. Admin is unavailable in public signup.

Create a Docker admin, then sign in through the normal login page:

```bash
docker compose exec app python -m web.admin --username your_admin
```

The command prompts for a password of 12–128 characters. Use different browser
profiles, or a normal and a private window, to demonstrate different roles.

## Data and examples

Original documents are included in [`data/raw/`](data/raw/), organized by RFQ
folder: 180 files, approximately 78 MB. Cloning the repository retrieves them
directly. The current application accepts **PDF uploads**; Word, spreadsheet,
email and other files remain reference material in the original collection.

For a small synthetic example, paste [`data/sample_rfq.txt`](data/sample_rfq.txt)
into an RFQ description. Automated tests use synthetic fixtures and temporary
databases, not the raw collection. Original documents remain unchanged; generated
outputs are saved separately. Upload a PDF from a chosen RFQ folder to analyze it.

## Development and testing

For development without Docker, use Python 3.12 and install Tesseract separately
(`brew install tesseract` on macOS):

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-test.txt
cp -n .env.example .env
python -m uvicorn web.app:app --host 127.0.0.1 --port 8000
```

In the activated environment, run:

```bash
python -m ruff check .
python -m pytest tests/unit tests/api
```

Ruff performs static analysis; pytest runs unit and API tests. External calls are
mocked or avoided. The automated checks require no real LLM or pricing keys.
CI also produces a coverage report. Execution evidence is available in
[GitHub Actions](https://github.com/msteeler/CIS553-project/actions).

## CI/CD and deployment

GitHub Actions checks pull requests targeting `main` and pushes to `main`. It runs
Ruff and automated tests, builds the Docker image, verifies OCR and checks
container startup. Successful main builds automatically publish Intel/AMD and
Apple Silicon images to GitHub Container Registry.

Authorized users can download and run the published image instead of building:

```bash
docker login ghcr.io -u YOUR_GITHUB_USERNAME
docker compose pull app
docker compose up --no-build --detach app
```

The image is `ghcr.io/msteeler/cis553-project:latest`. It is private: the package
owner must grant read access, and login uses a GitHub classic token with
`read:packages`. The public-source build above requires no private registry access.

**Hosted demo:** https://shipquote.onrender.com. It is a separate Render deployment;
publishing the Docker image does not automatically update that website. Render
Free local SQLite records and uploaded files are lost on restart, redeploy or
sleep. Use local Docker for persistent demo data, or configure durable storage
before relying on the hosted service for long-term use.

On a host without shell access, privately set `RFQ_ADMIN_USERNAME` and
`RFQ_ADMIN_PASSWORD`, then redeploy. Startup creates that admin if absent; it does
not promote or reset an existing account.

## Architecture and limits

| Location | Purpose |
|---|---|
| `ShipQuote/` | HTML, CSS and JavaScript role workspaces |
| `web/` | FastAPI endpoints, authentication and SQL persistence |
| `rfq/` | Reading/OCR, extraction, checks, summaries and business rules |
| `prompts/`, `schemas/` | LLM instructions and structured output definitions |
| `data/pricing/` | Fuel references, geocoding and truck route collection |
| `tests/` | Unit and API tests |
| `docs/` | Architecture and [Phase III report](docs/Phase_III_Report.pdf) |

Data-Oriented Programming keeps records as dictionaries/JSON and processing rules
as functions. SQLite defaults to `data/app/rfq.sqlite3`; original uploads and
versioned outputs live under `data/app/`. These runtime files are excluded from Git.
Docker stores them in named volumes. The raw collection is excluded from the
Docker image; select files from your checkout when uploading through the browser.

Source-support labels are not accuracy probabilities. Independent reference RFQs
are still needed to measure AI quality. Budgets use saved ORS mileage, EIA diesel
and contractor assumptions; unknown fees remain unknown. Ranking prioritizes
earliest delivery within the required window, then price. Technical compliance,
vehicle restrictions and shared LTL tariffs are not automatically verified.
The prototype runs as one server process.
