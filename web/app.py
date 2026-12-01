"""Authenticated local upload → analysis → review → confirmation → estimate API."""

from contextlib import asynccontextmanager
import hashlib
import json
import os
from pathlib import Path
from threading import BoundedSemaphore
from typing import List
from urllib.parse import urlsplit
from uuid import uuid4

from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from jsonschema import ValidationError
import pdfplumber
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from data.pricing.update_diesel import collect_diesel, save_snapshot
from rfq.review_priority import priorities
from rfq.confidence import review_profile
from rfq.automation import assisted_draft
from rfq.errors import extraction_failure, failure_details
from . import admin, auth, market, pricing, store, workflow


ROOT = Path(__file__).resolve().parents[1]
MAX_UPLOAD = 25 * 1024 * 1024


async def json_body(request):
    # Read the request in chunks and reject oversized or invalid JSON objects.
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 2 * 1024 * 1024:
            raise HTTPException(413, "JSON input exceeds 2 MB.")
    try:
        data = json.loads(body, parse_constant=lambda value: (_ for _ in ()).throw(ValueError("Non-finite JSON number.")))
    except (ValueError, UnicodeError):
        raise HTTPException(422, "Send a valid JSON object with finite numbers.") from None
    if not isinstance(data, dict):
        raise HTTPException(422, "Send a JSON object.")
    return data


def create_app(data_dir=None, database_url=None):
    # Configure storage, database, routes and the application lifecycle.
    load_dotenv(ROOT / ".env", override=False, interpolate=False)
    directory = Path(data_dir or os.environ.get("RFQ_APP_DATA", ROOT / "data/app")).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    db = store.open_database(database_url or os.environ.get("DATABASE_URL", "sqlite:///" + str(directory / "rfq.sqlite3")))
    slots = BoundedSemaphore(2)

    @asynccontextmanager
    async def lifespan(app):
        # Initialize tables and recover interrupted jobs at startup; dispose of the engine at shutdown.
        store.initialize_database(db)
        admin.bootstrap_admin(db)
        store.recover_interrupted_jobs(db)
        yield
        db.dispose()

    app = FastAPI(title="RFQ workflow", lifespan=lifespan)
    app.state.db = db
    app.state.data_dir = directory

    @app.middleware("http")
    async def browser_boundary(request, call_next):
        # Reject cross-site writes and attach browser security headers to responses.
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            if request.headers.get("sec-fetch-site") == "cross-site" or (origin and (urlsplit(origin).scheme, urlsplit(origin).netloc) != (request.url.scheme, request.url.netloc)):
                return JSONResponse({"detail": "Cross-site requests are not allowed."}, status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; frame-src 'self'; object-src 'none'; img-src 'self' data:; base-uri 'none'; form-action 'self'; frame-ancestors 'self'"
        return response

    @app.exception_handler(ValueError)
    async def bad_value(request, error):
        # Translate stale-record errors into conflicts and other value errors into validation responses.
        return JSONResponse({"detail": str(error)}, status_code=409 if str(error).startswith(("The RFQ changed", "The quotation changed")) else 422)

    @app.exception_handler(ValidationError)
    async def bad_schema(request, error):
        # Return the JSON schema location and validation message.
        return JSONResponse({"detail": error.json_path + ": " + error.message}, status_code=422)

    @app.exception_handler(IntegrityError)
    async def duplicate(request, error):
        # Report a database integrity conflict to the client.
        return JSONResponse({"detail": "That username or RFQ title already exists."}, status_code=409)

    @app.exception_handler(KeyError)
    async def missing_field(request, error):
        # Report missing required request fields.
        return JSONResponse({"detail": "Required input is missing. Complete the fields/template and try again."}, status_code=422)

    def analyst(request, rfq_id=None):
        # Require an analyst account and, when requested, load only an RFQ owned by that analyst.
        user = auth.require_role(request,'analyst')
        if rfq_id is None:
            return user
        record = store.get_record(db, rfq_id, user["id"])
        if record is None:
            raise HTTPException(404, "RFQ not found.")
        return user, record

    def editable(record, body=None):
        # Prevent edits during processing, after vendor selection, or from an outdated version.
        if record.get('vendor_selection'):
            raise HTTPException(409,'A vendor is already confirmed. This RFQ is read-only.')
        if record["processing"]["status"] == "running":
            raise HTTPException(409, "Processing is running; wait before editing.")
        if body is not None and (type(body.get("version")) is not int or body["version"] != record["version"]):
            raise HTTPException(409, "This view is stale. Reload the RFQ before saving.")

    def result(record, full=True):
        # Build the client-facing record, excluding internal paths and owner information.
        data = {key: value for key, value in record.items() if key not in {"owner", "artifacts", "documents"}}
        data["documents"] = [{"id": doc["id"], "name": doc["name"], "sha256": doc["sha256"]} for doc in record["documents"]]
        if full:
            base = directory / record["id"]
            data["results"] = {key: json.loads((base / value).read_text(encoding="utf-8"))
                               for key, value in record["artifacts"].items() if key in workflow.ARTIFACTS}
            if record['processing']['status'] == 'failed':
                failure = record['processing'].get('failure') or extraction_failure(data['results'].get('facts',{}))
                if failure:
                    data['processing'] = {**record['processing'],'error':failure['message'],'failure':failure}
            if 'summary' in record['artifacts'] and any(key in record['artifacts'] for key in ['checked','reviewed']):
                facts_file = record['artifacts'].get('checked') or record['artifacts']['reviewed']
                draft_file = base / record['artifacts'].get('confirmation_draft','preview.json')
                try:
                    data['results']['confirmation_draft'] = assisted_draft(base/facts_file,base/record['artifacts']['summary'],draft_file,record['id'],data['results'].get('confirmation_draft'))
                except ValueError:
                    pass  # Multiple distinct shipments require one explicit scope choice.
            data['review_priority'] = priorities(data['results'])
            data['extraction_review'] = review_profile(data['results'])
            reviewer = data['results'].get('reviewed', {}).get('review', {}).get('reviewer')
            data['review_label'] = 'Reviewed by ' + reviewer if reviewer else 'Awaiting review'
            if 'confirmed' in data['results']:
                data['review_label'] = 'Confirmed by ' + data['results']['confirmed']['confirmation']['reviewer']
            revision = data["results"].get("confirmed", {}).get("requirements_revision")
            saved_estimates = [json.loads((base / value).read_text(encoding="utf-8")) for value in record["estimates"]]
            data["estimates"] = [{**value, "is_current": False} for value in saved_estimates if value.get('estimate_kind') != 'demonstration']
            for estimate in data["estimates"]:
                estimate["is_current"] = estimate["requirements_revision"] == revision
            data.update(market.analyst_overview(db,record))
            comparison = data['results'].get('comparison')
            if comparison:
                comparison['is_current'] = market.comparison_current(db,record,comparison)
                for name in ['recommendation','selection']:
                    if name in data['results']:
                        data['results'][name]['is_current'] = comparison['is_current'] and data['results'][name]['comparison_sha256']==comparison['input_sha256']
        else:
            data = {key: data[key] for key in ["id", "title", "business_status", "processing", "version", "updated_at"]}
        return data

    def new_record(user, title, description=""):
        # Validate the title and description, then create a draft RFQ and its storage directory.
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 160:
            raise ValueError("Enter an RFQ title of 1–160 characters.")
        if not isinstance(description, str) or len(description) > 64000:
            raise ValueError("RFQ description must be text of at most 64,000 characters.")
        record = {"id": str(uuid4()), "owner": user["id"], "title": title.strip(), "description": description,
                  "business_status": "Draft", "processing": {"status": "idle", "stage": "draft", "error": None},
                  "documents": [], "artifacts": {}, "estimates": [], "history": [], "updated_at": store.timestamp()}
        record = store.insert_record(db, record)
        (directory / record["id"]).mkdir(exist_ok=True)
        return record

    def invalidate(record, keep_review=False):
        # Remove outdated derived artifacts when source information changes.
        for key in ["summary", "confirmation_draft", "confirmed", "comparison", "recommendation", "selection"] + ([] if keep_review else ["reading", "checked", "reviewed", "review_draft", "facts", "checks"]):
            record["artifacts"].pop(key, None)
        record["business_status"] = "Draft"
        if not keep_review:
            record.pop('review_inputs', None)

    def perform(rfq_id, owner, run, operation):
        # Run extraction or summarization and persist progress, results or failure details.
        base = directory / rfq_id
        def progress(stage):
            # Persist the current processing stage so the frontend can display progress.
            current = store.get_record(db, rfq_id, owner)
            current["processing"]["stage"] = stage
            store.save_record(db, current)
        try:
            current = store.get_record(db, rfq_id, owner)
            artifacts = operation(base / run, current, progress)
            current = store.get_record(db, rfq_id, owner)
            current["artifacts"].update(artifacts)
            current["processing"].update(status="succeeded", stage="summary_review" if 'summary' in artifacts else "fact_review")
            current["history"].append({"run": run, "operation": "summary" if operation == workflow.summarize else "extract", "status": "succeeded"})
            store.save_record(db, current)
        except Exception as error:
            current = store.get_record(db, rfq_id, owner)
            for name, filename in [("reading", "pages.json"), ("facts", "facts.json"),('checks','checks.json'),('checked','checked.json'),('review_draft','review-draft.json')]:
                if operation == workflow.extract and (base / run / filename).is_file():
                    current["artifacts"][name] = run + "/" + filename
            failure = failure_details(error)
            facts = base / run / 'facts.json'
            if operation == workflow.extract and facts.is_file():
                try:
                    failure = extraction_failure(json.loads(facts.read_text(encoding='utf-8'))) or failure
                except (ValueError,OSError):
                    pass
            current["processing"].update(status="failed", error=failure['message'], failure=failure)
            current["history"].append({"run": run, "status": "failed", "error_code":failure['code']})
            store.save_record(db, current)
        finally:
            slots.release()

    def launch(record, body, tasks, operation):
        # Check edit permissions, reserve a processing slot and schedule a background job.
        editable(record, body)
        if not slots.acquire(blocking=False):
            raise HTTPException(429, "Two processing jobs are already running. Try again shortly.")
        try:
            run = uuid4().hex
            (directory / record["id"] / run).mkdir()
            if operation == workflow.extract:
                invalidate(record)
            else:
                invalidate(record, keep_review=True)
            # Mark the job as running before handing it to the background worker.
            record["processing"] = {"status": "running", "stage": "queued", "error": None}
            record = store.save_record(db, record)
            tasks.add_task(perform, record["id"], record["owner"], run, operation)
            return result(record)
        except Exception:
            slots.release()
            raise

    @app.get("/api/rfqs")
    def list_rfqs(request: Request):
        # List RFQs belonging to the signed-in analyst.
        user = analyst(request)
        records = store.list_records(db, user["id"])
        summaries = []
        for record in records:
            summaries.append(result(record, full=False))
        return summaries

    @app.post("/api/rfqs", status_code=201)
    async def create_rfq(request: Request):
        # Create a new RFQ from the submitted title and description.
        user = analyst(request)
        body = await json_body(request)
        return result(new_record(user, body.get("title"), body.get("description", "")))

    @app.get("/api/rfqs/{rfq_id}")
    def get_rfq(rfq_id: str, request: Request):
        # Return the full record for an RFQ owned by the analyst.
        _, record = analyst(request, rfq_id)
        return result(record)

    @app.post("/api/rfqs/{rfq_id}/documents")
    async def upload(rfq_id: str, request: Request, files: List[UploadFile] = File(...)):
        # Validate PDF count, size, readability and uniqueness before saving documents.
        _, record = analyst(request, rfq_id)
        editable(record)
        if len(files) + len(record["documents"]) > 5:
            raise ValueError("Select up to five PDFs per RFQ.")
        base, additions, total = directory / rfq_id, [], 0
        try:
            for upload_file in files:
                name = Path((upload_file.filename or "").replace("\\", "/")).name
                if not name.lower().endswith(".pdf") or len(name) > 180:
                    raise ValueError("Upload PDF files with filenames of at most 180 characters.")
                target = base / (uuid4().hex + ".pdf")
                additions.append({"id": uuid4().hex, "name": name, "file": target.name})
                size, digest = 0, hashlib.sha256()
                with target.open("xb") as handle:
                    while True:
                        chunk = await upload_file.read(1024 * 1024)
                        if not chunk:
                            break
                        size += len(chunk)
                        total += len(chunk)
                        if size > MAX_UPLOAD or total > 2 * MAX_UPLOAD:
                            raise HTTPException(413, "Limit PDFs to 25 MB each and 50 MB per upload.")
                        digest.update(chunk)
                        handle.write(chunk)
                try:
                    with pdfplumber.open(target) as pdf:
                        if not 1 <= len(pdf.pages) <= 100:
                            raise ValueError("Page count is outside the supported range.")
                except Exception:
                    raise ValueError("Each upload must be a readable PDF containing 1–100 pages.") from None
                if digest.hexdigest() in {item.get("sha256") for item in record["documents"] + additions}:
                    raise ValueError("That PDF is already selected for this RFQ.")
                additions[-1]["sha256"] = digest.hexdigest()
            invalidate(record)
            record["documents"].extend(additions)
            record["processing"] = {"status": "idle", "stage": "draft", "error": None}
            return result(store.save_record(db, record))
        except Exception:
            for document in additions:
                (base / document["file"]).unlink(missing_ok=True)
            raise
        finally:
            for upload_file in files:
                await upload_file.close()

    @app.get("/api/rfqs/{rfq_id}/documents/{document_id}")
    def document(rfq_id: str, document_id: str, request: Request):
        # Return an authorized source PDF to the browser.
        _, record = analyst(request, rfq_id)
        document = next((item for item in record["documents"] if item["id"] == document_id), None)
        if document is None:
            raise HTTPException(404, "Document not found.")
        return FileResponse(directory / rfq_id / document["file"], media_type="application/pdf")

    @app.post("/api/rfqs/{rfq_id}/analyze", status_code=202)
    async def analyze(rfq_id: str, request: Request, tasks: BackgroundTasks):
        # Start background extraction after checking that source information exists.
        _, record = analyst(request, rfq_id)
        if not record["documents"] and not record["description"].strip():
            raise ValueError("Add a PDF or description first.")
        return launch(record, await json_body(request), tasks, workflow.extract)

    @app.post("/api/rfqs/{rfq_id}/review")
    async def review(rfq_id: str, request: Request):
        # Apply analyst corrections to extracted facts and invalidate downstream results.
        user, record = analyst(request, rfq_id)
        body = await json_body(request)
        editable(record, body)
        if "facts" not in record["artifacts"]:
            raise ValueError("Complete extraction first.")
        artifacts = workflow.repair_exceptions(directory/rfq_id,record,body['draft'],user['display_name'])
        invalidate(record,keep_review=True)
        record['artifacts'].pop('reviewed',None)
        record['artifacts'].update(artifacts)
        return result(store.save_record(db,record))

    @app.post("/api/rfqs/{rfq_id}/summarize", status_code=202)
    async def summarize(rfq_id: str, request: Request, tasks: BackgroundTasks):
        # Start summary generation using checked or reviewed facts.
        _, record = analyst(request, rfq_id)
        body = await json_body(request)
        editable(record, body)
        if not any(key in record['artifacts'] for key in ['reviewed','checked']):
            raise ValueError("Complete extraction first.")
        if body.get('draft') is not None:
            source = json.loads((directory/rfq_id/(record['artifacts'].get('checked') or record['artifacts']['reviewed'])).read_text())
            record['review_inputs'] = workflow.review_inputs(body['draft'], source)
        return launch(record, body, tasks, workflow.summarize)

    @app.post("/api/rfqs/{rfq_id}/confirmation")
    async def confirmation(rfq_id: str, request: Request):
        # Save confirmation edits and mark the RFQ confirmed only when finalized.
        user, record = analyst(request, rfq_id)
        body = await json_body(request)
        editable(record, body)
        if "summary" not in record["artifacts"]:
            raise ValueError("Generate a summary from reviewed facts first.")
        edits = body.get("draft", {"scope": body.get("scope")})
        artifacts = workflow.confirm_analysis(directory/rfq_id,record,edits,body.get('finalize') is True,user)
        record["artifacts"].pop("confirmed", None)
        record["artifacts"].update(artifacts)
        record["business_status"] = "Confirmed" if "confirmed" in artifacts else "Draft"
        record["processing"]["stage"] = "confirmed" if "confirmed" in artifacts else "confirmation"
        return result(store.save_record(db, record))

    @app.post('/api/pricing/refresh')
    async def refresh_pricing(request: Request):
        # Refresh the server-owned diesel price snapshot using the configured EIA key.
        auth.require_role(request,'vendor')
        key = os.environ.get('EIA_API_KEY', '')
        if not key:
            raise ValueError('The project administrator needs to configure the EIA fuel-price connection.')
        snapshot = await run_in_threadpool(collect_diesel, key)
        await run_in_threadpool(save_snapshot, snapshot, pricing.PRICING_DIR / 'live/diesel.json')
        return pricing.budget_references()

    @app.post('/api/rfqs/{rfq_id}/publish')
    async def publish_rfq(rfq_id: str, request: Request):
        # Publish a validated snapshot of the confirmed RFQ for vendors.
        user,record = analyst(request,rfq_id)
        editable(record,await json_body(request))
        publication = market.make_publication(directory/rfq_id,record,user)
        return result(store.set_publication(db,record,publication))

    @app.post('/api/rfqs/{rfq_id}/close')
    async def close_rfq(rfq_id: str, request: Request):
        # Close the current RFQ publication to bidding.
        _,record = analyst(request,rfq_id)
        editable(record,await json_body(request))
        return result(store.set_publication(db,record,None))

    auth.register_routes(app,db,json_body)
    admin.register_routes(app,db,json_body)
    market.register_routes(app,db,directory,json_body,analyst=analyst,editable=editable,result=result)

    @app.get("/index.html", include_in_schema=False)
    @app.get("/")
    def index():
        # Redirect the root page to the dashboard.
        return RedirectResponse("/dashboard.html")

    app.mount("/", StaticFiles(directory=ROOT / "ShipQuote", html=True), name="frontend")
    return app


app = create_app()
