"""Published RFQ snapshots and private contractor quotations; shared AI stays in rfq/."""

import copy
from datetime import date
from decimal import Decimal
import hashlib
import json
from uuid import uuid4

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool

from data.pricing.route_addresses import locate, collect_distance
from rfq.confirmation import number, read_record, requirements_revision, validate_requirements
from rfq.estimation import estimate_budget, money
from rfq.errors import failure_details
from rfq.quotations import compare_quotations, quotation_decision, select_vendor, recommend_quotation, review_conditions
from . import auth, pricing, store, workflow


def make_publication(base, record, user):
    # Validate confirmed requirements and source hashes before creating a published snapshot.
    if record['business_status'] != 'Confirmed' or 'confirmed' not in record['artifacts']:
        raise ValueError('Confirm the shipment before publishing it.')
    confirmed, digest = read_record(base / record['artifacts']['confirmed'])
    validate_requirements(confirmed['requirements'])
    revision = requirements_revision(confirmed['scope'], confirmed['requirements'], confirmed['source_requirements'])
    if confirmed.get('status') != 'confirmed' or revision != confirmed['requirements_revision']:
        raise ValueError('Confirm the current shipment revision before publishing.')
    for document in record['documents']:
        if hashlib.sha256((base/document['file']).read_bytes()).hexdigest() != document['sha256']:
            raise ValueError('A source document changed. Analyze and confirm it again.')
    payload = {'rfq_id':record['id'], 'title':record['title'], 'requirements_revision':revision,
        'requirements':confirmed['requirements'], 'summary':confirmed.get('shipment_summary',''),
        'input_basis':confirmed.get('input_basis','source_with_user_details'),
        'confirmed_file':record['artifacts']['confirmed'], 'confirmed_sha256':digest,
        'documents':copy.deepcopy(record['documents'])}
    fingerprint = hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()
    return {**payload, 'id':str(uuid4()), 'fingerprint':fingerprint, 'published_at':store.timestamp(), 'published_by':user['display_name']}


def public_view(publication):
    # Expose only the publication fields intended for the client.
    return {**{key:publication[key] for key in ['id','rfq_id','title','status','requirements_revision','requirements','summary','input_basis','published_at','published_by']},
            'documents':[{key:doc[key] for key in ['id','name','sha256']} for doc in publication['documents']]}


def analyst_overview(db, record):
    # Collect the current publication and submitted quotations for the analyst.
    publications = store.publication_rows(db,rfq_id=record['id'],owner=record['owner'])
    current = next((pub for pub in publications if pub['status']=='open'),None)
    quotations = store.quotation_rows(db,rfq_id=record['id'],submitted_only=True)
    return {'publication':public_view(current) if current else None,
            'comparison_publication':public_view(publications[0]) if publications else None,
            'quotations':sorted([{key:quote.get(key) for key in ['id','publication_id','contractor_name','offer','submitted_at']} for quote in quotations],
                                key=lambda quote:(quote['offer']['delivery_date'],Decimal(quote['offer']['amount_usd'])))}


def build_comparison(db, record, quotation_ids):
    # Require distinct submitted quotations from the latest publication and invoke comparison logic.
    if (not isinstance(quotation_ids,list) or any(not isinstance(item,str) for item in quotation_ids)
            or len(quotation_ids)!=len(set(quotation_ids)) or len(quotation_ids)<2):
        raise ValueError('Select at least two different submitted quotations.')
    publications = store.publication_rows(db,rfq_id=record['id'],owner=record['owner'])
    if not publications:
        raise ValueError('Publish the RFQ and collect vendor quotations first.')
    publication = publications[0]
    available = {quote['id']:quote for quote in store.quotation_rows(db,publication_id=publication['id'],submitted_only=True)}
    if not set(quotation_ids)<=set(available):
        raise ValueError('Select submitted quotations for the latest published RFQ version.')
    selected_quotations = []
    for quotation_id in quotation_ids:
        selected_quotations.append(available[quotation_id])
    return compare_quotations(publication, selected_quotations)


def comparison_current(db, record, comparison):
    # Rebuild the comparison and check its input fingerprint for changes.
    try:
        fresh = build_comparison(db,record,[quote['id'] for quote in comparison['inputs']['quotations']])
        return fresh['input_sha256']==comparison['input_sha256']
    except (ValueError,KeyError):
        return False


def valid_offer(value, finalize):
    # Validate price, delivery date and conditions; final submission requires price and date.
    if not isinstance(value,dict) or set(value) != {'amount_usd','delivery_date','conditions'}:
        raise ValueError('Supply an offered price, delivery date and conditions.')
    amount = value['amount_usd']
    # Empty prices are allowed in drafts, but submitted offers require a price.
    if amount in [None, '']:
        amount = None
    else:
        amount = format(money(number(amount, 'Offered price', positive=True)), '.2f')
    if amount is not None and Decimal(amount) <= 0:
        raise ValueError('Offered price must be at least $0.01.')
    delivery = value['delivery_date'] or None
    if delivery is not None:
        try:
            delivery = date.fromisoformat(delivery).isoformat()
        except (ValueError,TypeError):
            raise ValueError('Supply a valid delivery date.') from None
    conditions = value['conditions']
    if not isinstance(conditions,str) or len(conditions)>5000:
        raise ValueError('Conditions must contain at most 5,000 characters.')
    if finalize and (amount is None or delivery is None):
        raise ValueError('An offered price and delivery date are required to submit a quotation.')
    return {'amount_usd':amount,'delivery_date':delivery,'conditions':conditions.strip()}


def register_routes(app, db, directory, json_body, *, analyst, editable, result):
    # Register vendor and analyst marketplace endpoints using shared dependencies.
    def opportunity(request, publication_id):
        # Authorize a vendor and retrieve the publication and that vendor’s own quotation.
        user = auth.require_role(request,'vendor')
        publication = store.get_publication(db,publication_id)
        quotes = store.quotation_rows(db,publication_id=publication_id,contractor=user['id'])
        if not publication or (publication['status']!='open' and not quotes):
            raise HTTPException(404,'Published RFQ not found.')
        return user, publication, quotes[0] if quotes else None

    def quote_view(quote, publication):
        # Build the vendor-facing quotation, omitting internal artifact details.
        if quote is None:
            return {'version':0,'status':'draft','offer':{},'estimates':[]}
        data = {key:quote.get(key) for key in ['id','version','status','offer','submitted_at']}
        data['decision'] = quotation_decision(publication.get('vendor_selection'),quote)
        for kind in ['locations', 'route']:
            if quote.get(kind):
                snapshot = json.loads((directory/'quotations'/quote['id']/quote[kind]).read_text())
                data[kind] = {key:value for key,value in snapshot.items() if key not in {'geometry', 'routing_parameters'}}
        data['estimates'] = []
        for filename in quote.get('estimates',[]):
            estimate = json.loads((directory/'quotations'/quote['id']/filename).read_text())
            # Internal paths and the analyst's confirmation metadata stay server-side.
            estimate.pop('inputs',None)
            estimate['is_current'] = (estimate['requirements_revision']==publication['requirements_revision']
                                      and estimate.get('route_snapshot_id')==data.get('route',{}).get('id'))
            data['estimates'].append(estimate)
        return data

    def detail(publication, quote):
        # Combine publication, quotation and pricing information for the opportunity page.
        return {'rfq':public_view(publication),'quotation':quote_view(quote,publication),'pricing_reference':pricing.budget_references()}

    def writable(publication, quote, body):
        # Reject closed publications, finalized quotations and stale version numbers.
        if publication['status'] != 'open':
            raise ValueError('This RFQ version is closed.')
        if quote and quote['status']=='submitted':
            raise ValueError('This quotation has already been submitted.')
        if type(body.get('version')) is not int or body['version'] != (quote['version'] if quote else 0):
            raise ValueError('The quotation changed. Reload before saving.')

    def draft(quote):
        # Copy editable quotation fields or initialize a new draft.
        if quote:
            return {key:copy.deepcopy(quote[key]) for key in ['id','status','offer','estimates','locations','route'] if key in quote}
        return {'id':str(uuid4()),'status':'draft','offer':{},'estimates':[]}

    def save_snapshot(publication, quote, user, version, kind, snapshot):
        # Save a route or location artifact and associate it with the quotation.
        data = draft(quote)
        base = directory/'quotations'/data['id']
        base.mkdir(parents=True,exist_ok=True)
        path = workflow.artifact_path(base,kind)
        workflow.save_json(path,snapshot)
        data[kind] = path.name
        if kind == 'locations':
            data.pop('route',None)
        try:
            store.save_quotation(db,publication['id'],user['id'],data,version)
        except Exception:
            path.unlink(missing_ok=True)
            raise
        saved = store.quotation_rows(db,publication_id=publication['id'],contractor=user['id'])[0]
        return detail(publication,saved)

    @app.post('/api/opportunities/{publication_id}/locations')
    async def find_locations(publication_id: str, request: Request):
        # Resolve submitted shipment addresses and save the location snapshot.
        user,publication,quote = opportunity(request,publication_id)
        body = await json_body(request)
        writable(publication,quote,body)
        if set(body) != {'version','addresses'}:
            raise ValueError('Supply the route address form.')
        snapshot = await run_in_threadpool(locate,publication['requirements'],publication['requirements_revision'],body['addresses'])
        return save_snapshot(publication,quote,user,body['version'],'locations',snapshot)

    @app.post('/api/opportunities/{publication_id}/route')
    async def calculate_distance(publication_id: str, request: Request):
        # Validate the location snapshot and calculate road distance for selected matches.
        user,publication,quote = opportunity(request,publication_id)
        body = await json_body(request)
        writable(publication,quote,body)
        if set(body) != {'version','location_snapshot_id','choices'} or not quote or not quote.get('locations'):
            raise ValueError('Find the address matches before calculating distance.')
        locations = json.loads((directory/'quotations'/quote['id']/quote['locations']).read_text())
        if body['location_snapshot_id'] != locations['id'] or locations['requirements_revision'] != publication['requirements_revision']:
            raise ValueError('The address matches changed. Reload before calculating distance.')
        snapshot = await run_in_threadpool(collect_distance,locations,body['choices'])
        return save_snapshot(publication,quote,user,body['version'],'route',snapshot)

    @app.get('/api/opportunities')
    def opportunities(request: Request):
        # List open published RFQs available to vendors.
        auth.require_role(request,'vendor')
        return [{key:pub[key] for key in ['id','title','published_at','requirements_revision']} for pub in store.publication_rows(db,open_only=True)]

    @app.get('/api/contractor/quotations')
    def own_quotations(request: Request):
        # List only the signed-in vendor’s quotations and selection decisions.
        user = auth.require_role(request,'vendor')
        result = []
        for quote in store.quotation_rows(db,contractor=user['id']):
            pub = store.get_publication(db,quote['publication_id'])
            if pub is None:
                continue
            result.append({'publication_id':pub['id'],'rfq_id':pub['rfq_id'],'title':pub['title'],
                           'status':quote['status'],'rfq_status':pub['status'],
                           'decision':quotation_decision(pub.get('vendor_selection'),quote)})
        return result

    @app.get('/api/opportunities/{publication_id}')
    def get_opportunity(publication_id: str, request: Request):
        # Return the requested opportunity and the vendor’s private quotation.
        _,publication,quote = opportunity(request,publication_id)
        return detail(publication,quote)

    @app.get('/api/opportunities/{publication_id}/documents/{document_id}')
    def published_document(publication_id: str, document_id: str, request: Request):
        # Serve a published PDF only if its content still matches the recorded hash.
        _,publication,_ = opportunity(request,publication_id)
        document = next((doc for doc in publication['documents'] if doc['id']==document_id),None)
        if document is None:
            raise HTTPException(404,'Published document not found.')
        path = directory/publication['rfq_id']/document['file']
        if hashlib.sha256(path.read_bytes()).hexdigest() != document['sha256']:
            raise HTTPException(409,'The published source changed. Ask the analyst to republish it.')
        return FileResponse(path,media_type='application/pdf',filename=document['name'],content_disposition_type='inline')

    @app.post('/api/opportunities/{publication_id}/estimates',status_code=201)
    async def contractor_estimate(publication_id: str, request: Request):
        # Validate current route and pricing references, calculate an estimate and save it.
        user,publication,quote = opportunity(request,publication_id)
        body = await json_body(request)
        writable(publication,quote,body)
        if set(body) != {'version','reference_revision','route_snapshot_id','budget'}:
            raise ValueError('Use the current route and contractor cost inputs.')
        references = pricing.budget_references()
        if body['reference_revision'] != references['revision']:
            raise ValueError('Fuel prices changed. Reload this RFQ before calculating.')
        if not quote or not quote.get('route'):
            raise ValueError('Calculate road mileage before estimating.')
        route = json.loads((directory/'quotations'/quote['id']/quote['route']).read_text())
        if body['route_snapshot_id'] != route['id']:
            raise ValueError('The saved route changed. Reload before calculating.')
        confirmed,digest = read_record(directory/publication['rfq_id']/publication['confirmed_file'])
        if digest != publication['confirmed_sha256']:
            raise ValueError('The published confirmation changed. Ask the analyst to republish it.')
        estimate = estimate_budget(confirmed,references,body['budget'],user['display_name'],route=route)
        estimate['input_sha256'] = {'confirmed':digest,'references':references['revision']}
        data = draft(quote)
        base = directory/'quotations'/data['id']
        base.mkdir(parents=True,exist_ok=True)
        path = workflow.artifact_path(base,'estimate')
        workflow.save_json(path,estimate)
        data['estimates'].append(path.name)
        try:
            store.save_quotation(db,publication_id,user['id'],data,body['version'])
        except Exception:
            path.unlink(missing_ok=True)
            raise
        saved = store.quotation_rows(db,publication_id=publication_id,contractor=user['id'])[0]
        return detail(publication,saved)

    @app.post('/api/opportunities/{publication_id}/quotation')
    async def save_quotation(publication_id: str, request: Request):
        # Validate and save a draft offer or finalize it as a submitted quotation.
        user,publication,quote = opportunity(request,publication_id)
        body = await json_body(request)
        writable(publication,quote,body)
        if set(body) != {'version','offer','finalize'} or type(body['finalize']) is not bool:
            raise ValueError('Supply the quotation form and submission choice.')
        data = draft(quote)
        data['offer'] = valid_offer(body['offer'],body['finalize'])
        if body['finalize']:
            data.update(status='submitted',submitted_at=store.timestamp())
        store.save_quotation(db,publication_id,user['id'],data,body['version'])
        saved = store.quotation_rows(db,publication_id=publication_id,contractor=user['id'])[0]
        return detail(publication,saved)


    def save_comparison_result(record, name, payload, user):
        # Save a comparison or recommendation artifact and append an operation history entry.
        path = workflow.artifact_path(directory/record['id'],name)
        workflow.save_json(path,{**payload,'created_at':store.timestamp(),'created_by':user['display_name']})
        if name=='comparison':
            for key in ['recommendation','selection']:
                record['artifacts'].pop(key,None)
        record['artifacts'][name] = path.name
        record['history'].append({'operation':name,'at':store.timestamp(),'actor_user_id':user['id']})
        return result(store.save_record(db,record))

    def current_comparison(record):
        # Rebuild a saved comparison and reject it if its inputs have changed.
        name = record['artifacts'].get('comparison')
        if not name:
            raise ValueError('Compare quotations first.')
        saved = json.loads((directory/record['id']/name).read_text())
        fresh = build_comparison(db,record,[quote['id'] for quote in saved['inputs']['quotations']])
        if fresh['input_sha256']!=saved['input_sha256']:
            raise ValueError('The comparison changed. Compare quotations again before continuing.')
        return fresh

    @app.post('/api/rfqs/{rfq_id}/compare')
    async def compare(rfq_id: str, request: Request):
        # Compare selected submitted quotations and persist the result.
        user,record = analyst(request,rfq_id)
        body = await json_body(request)
        editable(record,body)
        comparison = build_comparison(db,record,body.get('quotation_ids'))
        return save_comparison_result(record,'comparison',comparison,user)

    @app.post('/api/rfqs/{rfq_id}/recommend')
    async def recommend(rfq_id: str, request: Request):
        # Generate a recommendation and optionally review quotation conditions using AI.
        user,record = analyst(request,rfq_id)
        editable(record,await json_body(request))
        comparison = current_comparison(record)
        recommendation = recommend_quotation(comparison)
        recommendation['ai_review'] = {'status':'not_needed','notes':[]}
        if recommendation['recommended_quotation_ids']:
            try:
                response = workflow.artifact_path(directory/rfq_id,'recommendation-response')
                recommendation['ai_review'] = await run_in_threadpool(review_conditions,comparison,response)
                if response.exists():
                    recommendation['ai_review']['response_file'] = response.name
            except Exception as error:
                recommendation['ai_review'] = {'status':'unavailable','notes':[],
                    'message':'AI condition review is unavailable; the price/date comparison remains provisional.',
                    'error_code':failure_details(error)['code']}
        # Do not save an assessment if a new publication or RFQ edit replaced its inputs.
        if not comparison_current(db,record,comparison):
            raise ValueError('The RFQ changed during recommendation. Compare quotations again.')
        return save_comparison_result(record,'recommendation',recommendation,user)

    @app.post('/api/rfqs/{rfq_id}/confirm-vendor')
    async def confirm_vendor_for_rfq(rfq_id: str, request: Request):
        # Record the analyst’s final vendor selection using a current comparison.
        user,record = analyst(request,rfq_id)
        body = await json_body(request)
        editable(record,body)
        comparison = current_comparison(record)
        selection = select_vendor(comparison,body.get('quotation_id'),body.get('note',''))
        selection.update(confirmed_at=store.timestamp(),confirmed_by={'id':user['id'],'name':user['display_name']})
        path = workflow.artifact_path(directory/rfq_id,'selection')
        workflow.save_json(path,selection)
        try:
            saved = store.confirm_vendor(db,record,selection,path.name)
        except Exception:
            path.unlink(missing_ok=True)
            raise
        return result(saved)
