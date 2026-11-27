"""Address candidates and dated road-mileage snapshots; no LLM or straight-line fallback."""

from datetime import datetime
from decimal import Decimal
import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4
from zoneinfo import ZoneInfo

from .collect_route import ENDPOINT, coordinates, fetch_route_response, parse_route_response


GEOCODER = 'https://api.heigit.org/pelias/v1/search'


def api_key():
    key = os.environ.get('ORS_API_KEY', '').strip()
    if not key:
        raise ValueError('Add ORS_API_KEY to .env to enable address lookup and road mileage.')
    return key


def geocode(address, key):
    params = {'text': address, 'boundary.country': 'USA', 'layers': 'address,venue', 'size': 5}
    request = Request(GEOCODER + '?' + urlencode(params), headers={'Authorization': key, 'Accept': 'application/json'})
    try:
        with urlopen(request, timeout=30) as response:
            content = response.read(1024 * 1024 + 1)
        if len(content) > 1024 * 1024:
            raise ValueError('The address service returned too much data.')
        data = json.loads(content)
    except HTTPError as error:
        hint = 'check key activation and geocoding access' if error.code in {401, 403} else 'check quota and try again'
        raise ValueError(f'Address lookup returned HTTP {error.code}; {hint}.') from None
    except (URLError, OSError):
        raise ValueError('Cannot reach the address service. Try again later.') from None
    except (ValueError, UnicodeError):
        raise ValueError('The address service did not return valid JSON.') from None
    if not isinstance(data, dict) or 'error' in data or not isinstance(data.get('features'), list):
        raise ValueError('The address service returned an invalid result.')
    candidates = []
    for feature in data['features'][:5]:
        try:
            point, properties = feature['geometry']['coordinates'], feature['properties']
            location = {'lng': point[0], 'lat': point[1]}
            coordinates(location)
            label = properties['label']
            if not isinstance(label, str) or not label.strip() or properties.get('layer') not in {'address', 'venue'}:
                raise ValueError()
        except (KeyError, TypeError, IndexError, ValueError):
            raise ValueError('The address service returned an invalid location.') from None
        candidates.append({'id': str(uuid4()), 'label': label, **location, 'layer': properties['layer']})
    return candidates


def locate(requirements, revision, inputs):
    expected = {'pickup', 'delivery', 'truck_start', 'truck_at_pickup', 'return_to_start'}
    if not isinstance(inputs, dict) or set(inputs) != expected:
        raise ValueError('Supply the route addresses, truck starting point and return choice.')
    if any(type(inputs[key]) is not bool for key in ['truck_at_pickup', 'return_to_start']):
        raise ValueError('Choose whether the truck starts at pickup and whether a return is included.')
    addresses = {key: inputs[key] for key in ['pickup', 'delivery', 'truck_start']}
    if inputs['truck_at_pickup']:
        addresses.pop('truck_start')
    for key, value in addresses.items():
        if not isinstance(value, str) or not 3 <= len(value.strip()) <= 1000:
            raise ValueError('Supply a complete address for ' + key.replace('_', ' ') + '.')
        addresses[key] = value.strip()
    key = api_key()
    return {'id': str(uuid4()), 'requirements_revision': revision,
            'source_url': GEOCODER, 'created_at': datetime.now(ZoneInfo('America/Detroit')).isoformat(),
            'requirements_locations': {name: requirements[name] for name in ['origin', 'destination']},
            'truck_at_pickup': inputs['truck_at_pickup'], 'return_to_start': inputs['return_to_start'],
            'addresses': addresses, 'candidates': {name: geocode(address, key) for name, address in addresses.items()}}


def collect_distance(locations, choices):
    """Route only saved provider candidates explicitly chosen by this contractor."""
    if not isinstance(choices, dict) or set(choices) != set(locations['candidates']):
        raise ValueError('Choose an address match for each route location.')
    selected = {}
    for name, candidates in locations['candidates'].items():
        match = next((item for item in candidates if item['id'] == choices[name]), None)
        if not match:
            raise ValueError('Choose a saved address match for ' + name.replace('_', ' ') + '.')
        selected[name] = match
    stops = ['pickup', 'delivery']
    legs = ['loaded']
    if not locations['truck_at_pickup']:
        stops.insert(0, 'truck_start')
        legs.insert(0, 'empty')
    if locations['return_to_start']:
        stops.append(stops[0])
        legs.append('return')
    points = [coordinates({key: selected[name][key] for key in ['lat', 'lng']}) for name in stops]
    if any(a == b for a, b in zip(points, points[1:])):
        raise ValueError('Adjacent stops match. If the truck is at pickup, choose that starting option.')
    params = {'coordinates': points, 'units': 'm', 'instructions': True,
              'options': {'vehicle_type': 'hgv', 'avoid_features': ['ferries']}}
    route = parse_route_response(fetch_route_response(params, api_key()))
    if len(route['sections']) != len(legs):
        raise ValueError('The routing service did not return each requested leg. No distance was saved.')
    distances = {kind: format(Decimal(str(section['distance_m'])) / Decimal('1609.344'), '.6f')
                 for kind, section in zip(legs, route['sections'])}
    if Decimal(distances['loaded']) <= 0:
        raise ValueError('The pickup-to-delivery route must have a positive distance.')
    # Sum rounded leg miles so the displayed breakdown agrees with the calculation.
    route['distance_mi'] = format(sum(Decimal(value) for value in distances.values()), '.6f')
    return {**route, 'id': str(uuid4()), 'source_id': 'ORS_ROUTING', 'source_url': ENDPOINT,
            'routing_profile': 'driving-hgv', 'location_snapshot_id': locations['id'],
            'requirements_revision': locations['requirements_revision'],
            'requirements_locations': locations['requirements_locations'],
            'created_at': datetime.now(ZoneInfo('America/Detroit')).isoformat(),
            'selected_locations': selected, 'addresses': locations['addresses'],
            'truck_at_pickup': locations['truck_at_pickup'], 'return_to_start': locations['return_to_start'],
            'miles_by_leg': distances, 'routing_parameters': params,
            'vehicle_restrictions': 'generic_hgv_profile', 'dispatch_eligibility': 'not_checked',
            'tolls_usd': None}


def validate_distance(route, requirements, revision, now):
    if not isinstance(route, dict) or route.get('source_id') != 'ORS_ROUTING' or route.get('source_url') != ENDPOINT:
        raise ValueError('Calculate and save road mileage before estimating.')
    expected = {name: requirements[name] for name in ['origin', 'destination']}
    if route.get('requirements_revision') != revision or route.get('requirements_locations') != expected:
        raise ValueError('The route belongs to different shipment requirements. Calculate it again.')
    created = datetime.fromisoformat(route['created_at'])
    if created.tzinfo is None or not 0 <= (now - created).total_seconds() <= 30 * 86400:
        raise ValueError('The route is more than 30 days old. Calculate the distance again.')
    return route['distance_mi']
