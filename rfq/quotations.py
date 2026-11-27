"""Compare published offers as data; an LLM may flag conditions, never award a bid."""

import copy
from datetime import date
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path

from jsonschema import validate
from openai import OpenAI

from .confirmation import number, validate_requirements


MIN_RECOMMENDATION_QUOTES = 2
RANKING_POLICY = 'delivery_then_cost_v1'
ROOT = Path(__file__).resolve().parents[1]
CONDITION_SCHEMA = {
    'type':'object', 'additionalProperties':False, 'required':['notes'],
    'properties':{'notes':{'type':'array', 'items':{
        'type':'object', 'additionalProperties':False,
        'required':['quotation_id','condition_excerpt','requirement_excerpt','concern'],
        'properties':{key:{'type':'string'} for key in
                      ['quotation_id','condition_excerpt','requirement_excerpt','concern']}}}}}


def compare_quotations(publication, quotations):
    if len(quotations) < 2 or len({quote['id'] for quote in quotations}) != len(quotations):
        raise ValueError('Select at least two different submitted quotations.')
    requirements = publication['requirements']
    validate_requirements(requirements)
    inputs = {'rfq_id':publication['rfq_id'], 'publication_id':publication['id'],
              'ranking_policy':RANKING_POLICY,
              'requirements_revision':publication['requirements_revision'],
              'requirements':copy.deepcopy(requirements), 'quotations':[]}
    rows = []
    start, end = [date.fromisoformat(requirements['delivery_window'][key]) if requirements['delivery_window'][key] else None for key in ['start','end']]
    pickup = min(date.fromisoformat(value) for value in requirements['pickup_window'].values() if value)
    for quote in sorted(quotations, key=lambda item:item['id']):
        if quote['status'] != 'submitted' or quote['publication_id'] != publication['id']:
            raise ValueError('Compare submitted quotations for the same published RFQ version.')
        offer = quote['offer']
        amount = number(offer['amount_usd'], 'Offered price', positive=True)
        delivery = date.fromisoformat(offer['delivery_date'])
        status = 'too_early' if delivery < pickup or (start and delivery < start) else 'late' if end and delivery > end else 'within_window'
        inputs['quotations'].append({key:copy.deepcopy(quote[key]) for key in ['id','version','contractor_name','offer']})
        rows.append({'quotation_id':quote['id'], 'contractor_name':quote['contractor_name'],
                     'amount_usd':format(amount.quantize(Decimal('.01')),'.2f'), 'delivery_date':delivery.isoformat(),
                     'delivery_status':status, 'conditions':offer['conditions'], 'compliance_status':'unverified'})
    rows.sort(key=lambda row:(row['delivery_status']!='within_window', row['delivery_date'], Decimal(row['amount_usd']), row['quotation_id']))
    digest = hashlib.sha256(json.dumps(inputs,sort_keys=True).encode()).hexdigest()
    return {'inputs':inputs, 'input_sha256':digest, 'rows':rows,
            'minimum_recommendation_quotes':MIN_RECOMMENDATION_QUOTES,
            'policy':'Earliest delivery within the confirmed delivery window, then lowest price. Technical compliance remains unverified.'}


def recommend_quotation(comparison):
    rows = comparison['rows']
    if len(rows) < MIN_RECOMMENDATION_QUOTES:
        raise ValueError('Compare at least two quotations before generating a recommendation.')
    eligible = [row for row in rows if row['delivery_status']=='within_window']
    selected = []
    if eligible:
        best = min(eligible,key=lambda row:(row['delivery_date'],Decimal(row['amount_usd'])))
        selected = [row for row in eligible if (row['delivery_date'],Decimal(row['amount_usd'])) == (best['delivery_date'],Decimal(best['amount_usd']))]
        names = ', '.join(row['contractor_name'] for row in selected)
        explanation = f"{names}: earliest delivery within the confirmed window ({best['delivery_date']}), then lowest price among offers on that date (${best['amount_usd']})."
        if len(selected)>1:
            explanation += ' These offers tie on price and delivery; the analyst must resolve the tie.'
        explanation += ' Verify the route, equipment, capacity and special requirements before selecting a vendor.'
    else:
        explanation = 'None of the compared offers meets the confirmed delivery window. No vendor is recommended.'
    return {'comparison_sha256':comparison['input_sha256'],
            'status':'provisional' if selected else 'no_suitable_offer',
            'recommended_quotation_ids':[row['quotation_id'] for row in selected],
            'explanation':explanation, 'human_decision_required':True}


def select_vendor(comparison, quotation_id, note=''):
    chosen = next((row for row in comparison['rows'] if row['quotation_id']==quotation_id),None)
    if not chosen or chosen['delivery_status']!='within_window':
        raise ValueError('Choose a compared offer that meets the confirmed delivery window.')
    if not isinstance(note,str) or len(note.strip())>2000:
        raise ValueError('Keep the selection note within 2,000 characters.')
    source = next(quote for quote in comparison['inputs']['quotations'] if quote['id']==quotation_id)
    return {'comparison_sha256':comparison['input_sha256'],'quotation_id':chosen['quotation_id'],
            'rfq_id':comparison['inputs']['rfq_id'],'publication_id':comparison['inputs']['publication_id'],
            'contractor_name':chosen['contractor_name'],'note':note.strip(),'status':'vendor_confirmed',
            'offer':copy.deepcopy(source['offer'])}


def quotation_decision(selection, quote):
    if not selection or quote['status']!='submitted':
        return None
    return {'status':'selected' if quote['id']==selection['quotation_id'] else 'not_selected',
            'confirmed_at':selection['confirmed_at']}


def review_conditions(comparison, response_path):
    """Called only on an explicit recommendation request, with source-anchored notes."""
    if not any(row['conditions'].strip() for row in comparison['rows']):
        return {'status':'not_needed','notes':[]}
    if not os.environ.get('OPENAI_API_KEY') or not os.environ.get('OPENAI_MODEL'):
        raise ValueError('Configure the LLM connection for condition review.')
    requirements = json.dumps(comparison['inputs']['requirements'],ensure_ascii=False)
    payload = json.dumps({'requirements':requirements,'quotations':comparison['rows']},ensure_ascii=False)
    if len(payload)>64000:
        raise ValueError('Selected quotation conditions exceed the AI review input limit.')
    prompt = (ROOT/'prompts/review_quotation_conditions.txt').read_text()
    with OpenAI(max_retries=2,timeout=60) as client:
        response = client.responses.create(model=os.environ['OPENAI_MODEL'],instructions=prompt,input=payload,
            text={'format':{'type':'json_schema','name':'quotation_conditions','strict':True,'schema':CONDITION_SCHEMA}},store=False)
    with Path(response_path).open('x',encoding='utf-8') as handle:
        handle.write(response.model_dump_json(indent=2)+'\n')
    if response.status!='completed' or not response.output_text:
        raise ValueError('Quotation condition review was incomplete.')
    result = json.loads(response.output_text)
    validate(result,CONDITION_SCHEMA)
    offers = {row['quotation_id']:row for row in comparison['rows']}
    for note in result['notes']:
        offer = offers.get(note['quotation_id'])
        if (not offer or not note['condition_excerpt'].strip() or note['condition_excerpt'] not in offer['conditions']
                or not note['requirement_excerpt'].strip() or note['requirement_excerpt'] not in requirements
                or not note['concern'].strip()):
            raise ValueError('AI condition notes must cite exact offer and requirement excerpts.')
    return {'status':'needs_review','notes':result['notes'],'model':response.model,'response_id':response.id}
