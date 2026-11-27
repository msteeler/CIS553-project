"""Source-linked calendar rows and recurring rules, separate from quote date windows."""

import copy
from datetime import date
import re

MONTHS = {name:index for index,name in enumerate('JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC'.split(),1)}
DATE_ROW = re.compile(r'^[ \t]*([A-Z]{3})[ \t]+(\d{1,2})[ \t]+(\d{4})[ \t]*$',re.M|re.I)
TIMING = re.compile(r'\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday|daily|weekly|monthly|within\s+\d+\s+(?:total\s+)?(?:calendar\s+|business\s+)?days?)\b',re.I)
WEEKDAYS = ['monday','tuesday','wednesday','thursday','friday','saturday','sunday']


def normalize_rule(fact):
    """Interpret legacy rule-valued date fields without inventing calendar dates."""
    result = copy.deepcopy(fact)
    if fact['field'] not in {'pickup_window','delivery_window'} or fact['status'] != 'found':
        return result
    value = fact['value']
    empty = isinstance(value,dict) and set(value)=={'start','end'} and not value['start'] and not value['end']
    if not isinstance(value,str) and not empty:
        return result
    quotes = [item['quote'] for item in fact['evidence']]
    def plain(text):
        return re.sub(r'pick[ -]+up','pickup',' '.join(text.lower().split()))
    if isinstance(value,str):
        if not TIMING.search(value) or plain(value) not in plain(' '.join(quotes)):
            return result
        rule = value
    else:
        matching = [quote for quote in quotes if TIMING.search(quote)]
        if not matching:
            return result
        rule = ' '.join(dict.fromkeys(matching))
    result.update(field=fact['field'].replace('_window','_rule'),value=rule)
    return result


def source_schedules(extraction):
    """Read explicitly dated rows. Bind pickup only when the printed weekday agrees."""
    schedules = []
    segments = [(chunk['id'],segment) for chunk in extraction['chunks'] if chunk['status']=='completed' for segment in chunk['segments']]
    for page in extraction['pages']:
        text=page['text'];rows=[];invalid=[]
        for match in DATE_ROW.finditer(text):
            if match[1].upper() not in MONTHS:
                continue
            try: value=date(int(match[3]),MONTHS[match[1].upper()],int(match[2]))
            except ValueError:
                invalid.append(match[0].strip());continue
            rows.append({'date':value.isoformat(),'quote':match[0].strip(),'start':match.start(),'end':match.end()})
        if len(rows)<2:
            continue
        prefix=text[:rows[0]['start']]
        pickup = re.search(r'\bpick\s*[- ]?\s*up\b[^.\n]*(?:\n[^.\n]*){0,2}?\bon\s+(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b',prefix,re.I)
        # Restrict the role binding to a clear pickup instruction, not a deadline or period.
        weekday=pickup[1].lower() if pickup else None
        verified=weekday is not None and all(date.fromisoformat(row['date']).weekday()==WEEKDAYS.index(weekday) for row in rows)
        referenced=[]
        for fact in extraction['facts']:
            if any(segment['page']==page['page'] and item['segment_id']==segment['id'] and fact.get('chunk_id')==chunk_id for item in fact.get('evidence',[]) for chunk_id,segment in segments):
                referenced.append(fact)
        scopes=sorted({fact['scope'] for fact in referenced if fact['field'] in {'origin','destination','pickup_window','pickup_rule'} and fact['scope'] not in {'package','solicitation'}})
        destinations=list(dict.fromkeys(str(fact['value']) for fact in referenced if fact['field']=='destination' and fact['status']=='found'))
        normalized = [normalize_rule(fact) for fact in referenced]
        rules={field:list(dict.fromkeys(fact['value'] for fact in normalized if fact['field']==field and isinstance(fact['value'],str))) for field in ['pickup_rule','delivery_rule']}
        schedules.append({'id':'schedule-page-'+str(page['page']),'scope':scopes[0] if len(scopes)==1 else None,
            'document':page.get('document',extraction.get('source','Document')),'page':page.get('document_page',page['page']),'source_page':page['page'],
            'destination':destinations[0] if len(destinations)==1 else None,'dates':rows,'rules':rules,
            'kind':'pickup_schedule' if verified else 'listed_dates','needs_review':not verified or bool(invalid) or len(scopes)!=1,'invalid_rows':invalid})
    return schedules


def schedule_facts(extraction,schedules):
    """Expose date lists to summarization with exact source excerpts and normal fact links."""
    facts=[]
    for schedule in schedules:
        if schedule['needs_review'] or not schedule['scope']:
            continue
        rows=schedule['dates']
        for chunk in extraction['chunks']:
            segment=next((item for item in chunk['segments'] if item['page']==schedule['source_page'] and item['start']<=rows[0]['start'] and item['end']>=rows[-1]['end']),None)
            if segment is None:
                continue
            page=next(page for page in extraction['pages'] if page['page']==schedule['source_page'])
            facts.append({'chunk_id':chunk['id'],'scope':schedule['scope'],'field':'pickup_schedule','status':'found',
                'value':', '.join(row['date'] for row in rows),'conditions':['Explicit source date rows match the printed pickup weekday.'],
                'evidence':[{'segment_id':segment['id'],'quote':page['text'][rows[0]['start']:rows[-1]['end']]}]})
            break
    return facts
