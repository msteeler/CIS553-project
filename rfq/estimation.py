"""Calculate shipment budgets and dispatch-based FTL estimates from plain data."""

import copy
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from data.pricing.collect_route import ENDPOINT, coordinates
from data.pricing.prepare_pricing_inputs import summarize_route_miles
from data.pricing.read_pricing_settings import validate_pricing_settings
from data.pricing.route_addresses import validate_distance

from .confirmation import number, requirements_revision, validate_requirements


def money(value):
    try:
        return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except InvalidOperation:
        raise ValueError('Amount is too large to calculate.') from None


def calculate_cost(miles, diesel, mpg, operating_rate, trip_fees, shipment_fees, markup_rate):
    """Calculate dedicated-truck costs with decimal arithmetic."""
    miles = number(miles, 'Total miles', positive=True)
    fuel = money(miles / number(mpg,'MPG',positive=True) * number(diesel,'Diesel',positive=True))
    operating = money(miles * number(operating_rate,'Operating rate'))
    trip = money(number(trip_fees,'Trip fees'))
    shipment = money(number(shipment_fees,'Shipment fees'))
    base = fuel + operating + trip + shipment
    markup = money(base * number(markup_rate,'Markup'))
    return {'fuel':fuel,'non_fuel_operating':operating,'trip_fees':trip,
            'shipment_fees':shipment,'base_cost':base,'markup':markup,'total':base+markup}


def estimate_budget(confirmed, references, inputs, reviewer, *, route, now=None):
    """Price saved road mileage with explicit contractor assumptions."""
    now = now or datetime.now(ZoneInfo('America/Detroit'))
    if now.tzinfo is None:
        raise ValueError('Estimate time must include a timezone.')
    if confirmed.get('status') != 'confirmed' or not confirmed.get('confirmation', {}).get('reviewer'):
        raise ValueError('Confirm the shipment before calculating its budget.')
    requirements = confirmed['requirements']
    validate_requirements(requirements)
    revision = requirements_revision(confirmed['scope'], requirements, confirmed['source_requirements'])
    if revision != confirmed.get('requirements_revision'):
        raise ValueError('Confirmed inputs changed; confirm the current revision first.')
    if not isinstance(reviewer, str) or not reviewer.strip():
        raise ValueError('Record who supplied the pricing inputs.')
    if references.get('status') != 'ready':
        raise ValueError('Load a current fuel price before estimating.')
    diesel = references['diesel']
    observed, retrieved = date.fromisoformat(diesel['observation_date']), datetime.fromisoformat(diesel['retrieved_at'])
    if (diesel.get('source_id') != 'EIA_DIESEL' or diesel.get('unit') != 'USD/US_gal'
            or retrieved.tzinfo is None or retrieved > now
            or not 0 <= (now.date() - observed).days <= 14
            or not 0 <= (now.date() - retrieved.astimezone(now.tzinfo).date()).days <= 14):
        raise ValueError('Refresh the saved fuel price before estimating.')
    if not isinstance(inputs, dict) or set(inputs) != {'truck_mpg', 'non_fuel_usd_per_mile', 'markup_percent', 'extra_costs_usd'}:
        raise ValueError('Supply MPG, operating cost, markup percentage and extra costs (null when unknown).')
    miles = number(validate_distance(route, requirements, revision, now), 'Total truck miles', positive=True)
    mpg = number(inputs['truck_mpg'], 'Fuel efficiency (MPG)', positive=True)
    operating = number(inputs['non_fuel_usd_per_mile'], 'Non-fuel operating cost')
    markup = number(inputs['markup_percent'], 'Markup percentage') / 100
    assumptions = {'truck_mpg':format(mpg, 'f'), 'non_fuel_usd_per_mile':format(operating, 'f'),
                   'markup_percent':format(markup * 100, 'f')}
    fees = inputs['extra_costs_usd']
    known_fees = fees is not None
    costs = calculate_cost(miles, diesel['price_usd_per_us_gal'], mpg, operating, 0,
                           fees if known_fees else 0, markup)
    breakdown = {key: format(costs[key], '.2f') for key in ['fuel', 'non_fuel_operating', 'base_cost', 'markup', 'total']}
    breakdown['extra_costs'] = format(costs['shipment_fees'], '.2f') if known_fees else None
    if not known_fees:
        breakdown['base_cost'] = breakdown['markup'] = breakdown['total'] = None
    before_fees = calculate_cost(miles, diesel['price_usd_per_us_gal'], mpg, operating, 0, 0, markup)
    breakdown['subtotal_before_extra_costs'] = format(before_fees['total'], '.2f')
    breakdown['markup_before_extra_costs'] = format(before_fees['markup'], '.2f')
    return {
        'status': 'budget' if known_fees else 'incomplete_budget', 'estimate_kind': 'budget',
        'rfq_id': confirmed['rfq_id'], 'scope': confirmed['scope'], 'requirements_revision': revision,
        'estimator_version': 'dedicated-budget-v2', 'created_at': now.isoformat(), 'currency': 'USD',
        'pricing_basis': 'contractor_supplied_assumptions', 'company_verified': False,
        'input_basis': 'saved_ors_road_mileage', 'source_overrides': copy.deepcopy(confirmed.get('source_overrides', [])),
        'modeled_service': 'dedicated_truck', 'shipment_mode': requirements['transportation'],
        'dispatch_eligibility': 'not_checked', 'usable_as_quotation': False,
        'total_miles': format(miles, 'f'), 'breakdown_usd': breakdown, 'assumptions': assumptions,
        'route_snapshot_id': route['id'], 'miles_by_leg': copy.deepcopy(route['miles_by_leg']),
        'missing_inputs': [] if known_fees else ['extra_costs_usd'], 'prepared_by': reviewer,
        'inputs': copy.deepcopy({'confirmed': confirmed, 'references': references, 'budget': inputs, 'route': route}),
        'notes': ['Dedicated-truck budget using saved ORS road mileage and contractor assumptions.',
                  'Generic truck routing does not check actual truck dimensions, load, permits or live traffic.',
                  'Shared LTL rates, equipment suitability and availability are not established.',
                  'Blank extra costs remain unknown. The subtotal includes markup but excludes those costs.'],
    }


def estimate_quotation(confirmed, pricing, dispatch, *, now=None):
    """Pure calculation: no LLM, route API, file writes or automatic approval."""
    now = now or datetime.now(ZoneInfo("America/Detroit"))
    if now.tzinfo is None:
        raise ValueError("Estimate time must include a timezone.")
    if (confirmed.get("status") != "confirmed" or not confirmed.get("rfq_id")
            or not confirmed.get("confirmation", {}).get("reviewer")):
        raise ValueError("Confirm the reviewed analysis before generating an estimate.")
    requirements = confirmed["requirements"]
    validate_requirements(requirements)
    revision = requirements_revision(confirmed["scope"], requirements, confirmed["source_requirements"])
    if confirmed.get("requirements_revision") != revision:
        raise ValueError("Confirmed requirements changed; create and review a new confirmation.")
    if requirements["transportation"] != "FTL":
        raise ValueError("This estimator implements point-to-point FTL. Shared/dedicated LTL is not implemented.")
    if dispatch.get("requirements_revision") != confirmed.get("requirements_revision"):
        raise ValueError("Dispatch inputs must reference the current confirmed requirements_revision.")
    if not pricing.get("record_id") or dispatch.get("pricing_record_id") != pricing["record_id"]:
        raise ValueError("Dispatch inputs must reference the prepared pricing_record_id.")
    for field in ["reviewer", "fee_notes", "dispatch_notes"]:
        if not isinstance(dispatch.get(field), str) or not dispatch[field].strip():
            raise ValueError("Record dispatch " + field + ".")
    for field in ["route_warnings_reviewed", "prototype_pricing_accepted"]:
        if dispatch.get(field) is not True:
            raise ValueError("Review and acknowledge " + field + " before estimating.")
    eligibility = dispatch.get("eligibility", {})
    for field in ["route_and_dates", "weight_and_space", "cargo_and_equipment", "non_hazardous"]:
        if eligibility.get(field) is not True:
            raise ValueError("Dispatch eligibility check remains unconfirmed: " + field)
    if pricing.get("purpose") != "prototype_pricing_reference_handoff" or pricing.get("status") != "needs_review":
        raise ValueError("Use a pricing record produced by prepare_pricing_inputs.py.")
    settings = validate_pricing_settings(pricing["settings"])
    weight_kg = number(requirements["weight"]["amount"], "Weight", positive=True)
    if requirements["weight"]["unit"] == "lb":
        weight_kg *= Decimal("0.45359237")
    if weight_kg > Decimal(settings["usable_payload_lb"]) * Decimal("0.45359237"):
        raise ValueError("Shipment weight exceeds the configured usable payload.")

    diesel = pricing["diesel"]
    if (diesel.get("source_id") != "EIA_DIESEL" or diesel.get("unit") != "USD/US_gal"
            or diesel.get("region") not in {"US", "MIDWEST_PADD2"}
            or diesel.get("role") != "retail_fuel_benchmark" or not diesel.get("snapshot_id")):
        raise ValueError("Supply a prepared EIA diesel benchmark with provenance and units.")
    observed = date.fromisoformat(diesel["observation_date"])
    retrieved = datetime.fromisoformat(diesel["retrieved_at"])
    if (retrieved.tzinfo is None or retrieved > now or observed > retrieved.astimezone(now.tzinfo).date()
            or not 0 <= (now.date() - observed).days <= 14
            or not 0 <= (now.date() - retrieved.astimezone(now.tzinfo).date()).days <= 14):
        raise ValueError("Diesel benchmark is stale or future-dated; refresh and prepare pricing again.")
    diesel_price = number(diesel["price_usd_per_us_gal"], "Diesel price", positive=True)

    routes = pricing["routes"]
    for route in routes:
        if (route.get("source_id") != "ORS_ROUTING" or route.get("source_url") != ENDPOINT
                or route.get("status") != "needs_review" or not route.get("snapshot_id")
                or route.get("input_basis") not in {"shipment_supplied", "illustrative_only"}
                or route.get("leg_type") not in {"empty", "loaded", "additional"}):
            raise ValueError("Use saved ORS route references prepared for this shipment.")
        requested = datetime.fromisoformat(route["requested_on"])
        if requested.tzinfo is None or requested > now:
            raise ValueError("Route request time is missing a timezone or is in the future.")
        meters = number(route["distance_m"], "Route distance", positive=True)
        miles = number(route["distance_mi"], "Route miles", positive=True)
        if miles != (meters / Decimal("1609.344")).quantize(Decimal("0.000001")):
            raise ValueError("Route miles disagree with meter distance.")
        number(route["duration_seconds"], "Route duration")
        coordinates(route["origin"])
        coordinates(route["destination"])
    miles_by_leg = summarize_route_miles(routes)
    if miles_by_leg != pricing["miles_by_leg_type"] or miles_by_leg["loaded"] is None:
        raise ValueError("Supply a loaded route and consistent saved mileage totals.")
    loaded = next(route for route in routes if route["leg_type"] == "loaded")
    for endpoint, field in [("pickup", "origin"), ("delivery", "destination")]:
        binding = dispatch[endpoint]
        if binding.get("location") != requirements[field]:
            raise ValueError(endpoint + " must identify the confirmed " + field + " exactly.")
        if coordinates({name: binding[name] for name in ["lat", "lng"]}) != coordinates(loaded[field]):
            raise ValueError(endpoint + " coordinates disagree with the loaded route.")
    if number(loaded["vehicle_profile"]["current_weight_kg"], "Loaded vehicle weight", positive=True) <= weight_kg:
        raise ValueError("Loaded vehicle weight must include both truck and cargo.")
    for field, leg in [("truck_at_pickup", "empty"), ("additional_legs_required", "additional")]:
        if type(dispatch.get(field)) is not bool:
            raise ValueError("Explicitly set " + field + " to true or false.")
        present = miles_by_leg[leg] is not None
        expected = not dispatch[field] if leg == "empty" else dispatch[field]
        if present != expected:
            raise ValueError("Saved " + leg + " routes disagree with " + field + ".")
    last_stop = loaded["destination"]
    for route in [item for item in routes if item["leg_type"] == "additional"]:
        if coordinates(route["origin"]) != coordinates(last_stop):
            raise ValueError("Additional legs must form a continuous route after delivery.")
        last_stop = route["destination"]

    miles = sum(Decimal(value) for value in miles_by_leg.values() if value is not None)
    breakdown = calculate_cost(miles,diesel_price,settings['truck_mpg'],settings['non_fuel_usd_per_mile'],
                               dispatch.get('trip_fees_usd'),dispatch.get('shipment_fees_usd'),settings['markup_fraction'])
    return {
        "status": "estimated", "rfq_id": confirmed["rfq_id"], "scope": confirmed["scope"],
        "requirements_revision": confirmed["requirements_revision"], "estimator_version": "ftl-v1",
        "input_basis": confirmed.get('input_basis','source_with_user_details'),
        "source_overrides": copy.deepcopy(confirmed.get('source_overrides',[])),
        "created_at": now.isoformat(), "currency": "USD", "pricing_basis": "prototype_assumptions",
        "company_verified": False, "total_miles": format(miles, "f"),
        "breakdown_usd": {key: format(value, ".2f") for key, value in breakdown.items()},
        "quoted_usd_per_mile": format(money(breakdown['total'] / miles), ".2f"),
        "rounding": "Round each cost component and markup to cents using ROUND_HALF_UP; sum the rounded components.",
        "inputs": copy.deepcopy({"confirmed": confirmed, "pricing": pricing, "dispatch": dispatch}),
        "notes": ["Prototype estimate, not a vendor quotation or dispatch approval.",
                  "Eligibility, coordinate/address matching, fees and additional-leg policy were supplied by the named reviewer."],
    }
