"""Load server-owned pricing references; users never upload an internal handoff."""

import hashlib
import json
from pathlib import Path
from unittest import result

#gets diesel pricing from diesel .py
from data.pricing.read_diesel import get_diesel_price

#follows path to default pricing. Use this instead of hardcoding specific path
PRICING_DIR = Path(__file__).resolve().parents[1] / 'data/pricing'


def budget_references(pricing_dir=None, *, now=None):
    #determine directory to use supplied or default
    if pricing_dir:
        directory = Path(pricing_dir)
    else:
        directory = PRICING_DIR
    
    #store the results of the function  with default values 
    result = {
        'status': 'unavailable',
        'diesel': None,
        'issues': []}
    #gets results of diesel pricing with error exception

    try:
        diesel_file = directory / 'live/diesel.json'

        result['diesel'] = get_diesel_price('US', diesel_file, now=now)

        #If pricing is invalid or file missing give error
    except (ValueError, OSError):
        result['issues'].append('Load a current U.S. fuel price to continue.')
        #when price is ready change status
    if result['diesel']:
        result['status'] = 'ready'
        # identify changes in the hash from change in pricing
        json_data = json.dumps(result, sort_keys=True)
        encoded_data = json_data.encode()
        revision_hash = hashlib.sha256(encoded_data)

        result['revision'] = revision_hash.hexdigest()

    return result
