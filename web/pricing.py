"""Load server-owned pricing references; users never upload an internal handoff."""

import hashlib
import json
from pathlib import Path

# Import the helper that reads the saved diesel price snapshot.
from data.pricing.read_diesel import get_diesel_price

# Resolve the default pricing directory relative to this source file.
PRICING_DIR = Path(__file__).resolve().parents[1] / 'data/pricing'


def budget_references(pricing_dir=None, *, now=None):
    #determine directory to use supplied or default
    # Load the current diesel reference and compute a fingerprint to detect pricing changes.
    if pricing_dir:
        directory = Path(pricing_dir)
    else:
        directory = PRICING_DIR
    
    #store the results of the function  with default values 
    result = {
        'status': 'unavailable',
        'diesel': None,
        'issues': []}
    # Read the current U.S. diesel price; report missing or invalid data.

    try:
        diesel_file = directory / 'live/diesel.json'

        result['diesel'] = get_diesel_price('US', diesel_file, now=now)

        #If pricing is invalid or file missing give error
    except (ValueError, OSError):
        result['issues'].append('Load a current U.S. fuel price to continue.')
        #when price is ready change status
    if result['diesel']:
        result['status'] = 'ready'
        # Hash the reference data so callers can detect changed pricing.
        json_data = json.dumps(result, sort_keys=True)
        encoded_data = json_data.encode()
        revision_hash = hashlib.sha256(encoded_data)

        result['revision'] = revision_hash.hexdigest()

    return result
