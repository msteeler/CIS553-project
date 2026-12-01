from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from data.pricing.collect_route import ENDPOINT
from rfq.confirmation import requirements_revision
from rfq.estimation import calculate_cost, estimate_budget, estimate_quotation


NOW = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)


def test_cost_rounds_each_component_before_markup():
    costs = calculate_cost("100", "3.50", "8", "0.10", "1.005", "0.005", "0.1")

    assert costs == {
        "fuel": Decimal("43.75"),
        "non_fuel_operating": Decimal("10.00"),
        "trip_fees": Decimal("1.01"),
        "shipment_fees": Decimal("0.01"),
        "base_cost": Decimal("54.77"),
        "markup": Decimal("5.48"),
        "total": Decimal("60.25"),
    }


@pytest.mark.parametrize(
    ("index", "value", "label"),
    [(0, 0, "Total miles"), (1, "NaN", "Diesel"), (2, 0, "MPG"), (3, -1, "Operating rate")],
)
def test_cost_rejects_invalid_numeric_inputs(index, value, label):
    inputs = [100, 4, 8, 1, 0, 0, 0]
    inputs[index] = value

    with pytest.raises(ValueError, match=label):
        calculate_cost(*inputs)


@pytest.fixture
def budget_inputs(shipment):
    confirmed = {
        "rfq_id": "rfq-1",
        "scope": "shipment-1",
        "status": "confirmed",
        "confirmation": {"reviewer": "Analyst"},
        "requirements": shipment,
        "source_requirements": [],
        "requirements_revision": requirements_revision("shipment-1", shipment, []),
    }
    references = {
        "status": "ready",
        "diesel": {
            "source_id": "EIA_DIESEL",
            "unit": "USD/US_gal",
            "observation_date": (NOW.date() - timedelta(days=14)).isoformat(),
            "retrieved_at": NOW.isoformat(),
            "price_usd_per_us_gal": "4",
        },
    }
    inputs = {
        "truck_mpg": "8",
        "non_fuel_usd_per_mile": "1",
        "markup_percent": "10",
        "extra_costs_usd": "5",
    }
    route = {"id": "route-1", "miles_by_leg": {"loaded": "100"}}
    return confirmed, references, inputs, route


@pytest.mark.parametrize(
    ("fees", "status", "total", "missing"),
    [("5", "budget", "170.50", []),
     (None, "incomplete_budget", None, ["extra_costs_usd"])],
)
def test_budget_distinguishes_known_and_missing_fees(
    budget_inputs, monkeypatch, fees, status, total, missing
):
    confirmed, references, inputs, route = budget_inputs
    inputs["extra_costs_usd"] = fees

    def validate_saved_route(saved, requirements, revision, now):
        assert saved == route
        assert requirements == confirmed["requirements"]
        assert revision == confirmed["requirements_revision"]
        assert now == NOW
        return "100"

    monkeypatch.setattr("rfq.estimation.validate_distance", validate_saved_route)
    estimate = estimate_budget(confirmed, references, inputs, "Analyst", route=route, now=NOW)

    assert estimate["status"] == status
    assert estimate["breakdown_usd"]["total"] == total
    assert estimate["breakdown_usd"]["subtotal_before_extra_costs"] == "165.00"
    assert estimate["missing_inputs"] == missing
    assert estimate["usable_as_quotation"] is False


@pytest.mark.parametrize("age", [15, -1])
def test_budget_rejects_stale_or_future_fuel_observation(budget_inputs, age):
    confirmed, references, inputs, route = budget_inputs
    references["diesel"]["observation_date"] = (NOW.date() - timedelta(days=age)).isoformat()

    with pytest.raises(ValueError, match="Refresh the saved fuel price"):
        estimate_budget(confirmed, references, inputs, "Analyst", route=route, now=NOW)


def test_budget_rejects_edited_confirmation(budget_inputs):
    confirmed, references, inputs, route = budget_inputs
    confirmed["requirements"]["cargo"] = "Tools"

    with pytest.raises(ValueError, match="Confirmed inputs changed"):
        estimate_budget(confirmed, references, inputs, "Analyst", route=route, now=NOW)


@pytest.fixture
def dispatch_inputs(budget_inputs):
    confirmed, references, _, _ = budget_inputs
    origin = {"lat": "42.3", "lng": "-83.0"}
    destination = {"lat": "41.9", "lng": "-87.6"}
    pricing = {
        "record_id": "pricing-1",
        "purpose": "prototype_pricing_reference_handoff",
        "status": "needs_review",
        "settings": {
            "truck_mpg": "8",
            "non_fuel_usd_per_mile": "1",
            "usable_payload_lb": "40000",
            "markup_fraction": "0.1",
            "minimum_shared_ltl_usd": "100",
            "status": "prototype_assumptions",
            "company_verified": False,
            "currency": "USD",
            "source": {"document": "Pricing examples", "page": 1, "note": "Test inputs"},
        },
        "diesel": {
            **references["diesel"],
            "region": "US",
            "role": "retail_fuel_benchmark",
            "snapshot_id": "diesel-1",
        },
        "routes": [{
            "snapshot_id": "route-1",
            "source_id": "ORS_ROUTING",
            "source_url": ENDPOINT,
            "status": "needs_review",
            "input_basis": "shipment_supplied",
            "leg_type": "loaded",
            "requested_on": NOW.isoformat(),
            "distance_m": "160934.4",
            "distance_mi": "100.000000",
            "duration_seconds": "7200",
            "origin": origin,
            "destination": destination,
            "vehicle_profile": {"current_weight_kg": "10000"},
        }],
        "miles_by_leg_type": {"empty": None, "loaded": "100.000000", "additional": None},
    }
    dispatch = {
        "requirements_revision": confirmed["requirements_revision"],
        "pricing_record_id": "pricing-1",
        "reviewer": "Dispatcher",
        "fee_notes": "One trip fee",
        "dispatch_notes": "Truck at pickup",
        "route_warnings_reviewed": True,
        "prototype_pricing_accepted": True,
        "eligibility": {
            "route_and_dates": True,
            "weight_and_space": True,
            "cargo_and_equipment": True,
            "non_hazardous": True,
        },
        "pickup": {"location": confirmed["requirements"]["origin"], **origin},
        "delivery": {"location": confirmed["requirements"]["destination"], **destination},
        "truck_at_pickup": True,
        "additional_legs_required": False,
        "trip_fees_usd": "5",
        "shipment_fees_usd": "0",
    }
    return confirmed, pricing, dispatch


def test_ftl_estimate_prices_loaded_miles_and_fees(dispatch_inputs):
    estimate = estimate_quotation(*dispatch_inputs, now=NOW)

    assert estimate["status"] == "estimated"
    assert Decimal(estimate["total_miles"]) == Decimal("100")
    assert estimate["breakdown_usd"]["total"] == "170.50"
    assert estimate["quoted_usd_per_mile"] == "1.71"


def test_ftl_estimate_requires_dispatch_eligibility(dispatch_inputs):
    _, _, dispatch = dispatch_inputs
    dispatch["eligibility"]["weight_and_space"] = False

    with pytest.raises(ValueError, match="eligibility check remains unconfirmed: weight_and_space"):
        estimate_quotation(*dispatch_inputs, now=NOW)


def test_ftl_estimate_rejects_inconsistent_route_distance(dispatch_inputs):
    _, pricing, _ = dispatch_inputs
    pricing["routes"][0]["distance_mi"] = "110"

    with pytest.raises(ValueError, match="Route miles disagree with meter distance"):
        estimate_quotation(*dispatch_inputs, now=NOW)


def test_ftl_estimate_rejects_dispatch_bound_to_old_revision(dispatch_inputs):
    _, _, dispatch = dispatch_inputs
    dispatch["requirements_revision"] = "stale"

    with pytest.raises(ValueError, match="current confirmed requirements_revision"):
        estimate_quotation(*dispatch_inputs, now=NOW)


@pytest.fixture
def payload_limit_inputs(dispatch_inputs):
    _, pricing, _ = dispatch_inputs
    pricing["routes"][0]["vehicle_profile"]["current_weight_kg"] = "30000"
    return dispatch_inputs


def set_shipment_weight(dispatch_inputs, amount, unit):
    confirmed, _, dispatch = dispatch_inputs
    confirmed["requirements"]["weight"] = {"amount": amount, "unit": unit}
    revision = requirements_revision(
        confirmed["scope"], confirmed["requirements"], confirmed["source_requirements"]
    )
    confirmed["requirements_revision"] = revision
    dispatch["requirements_revision"] = revision


# The configured 40,000 lb limit is exactly 18,143.6948 kg.
@pytest.mark.parametrize(
    ("amount", "unit"),
    [("39999", "lb"), ("40000", "lb"), ("18143.6947", "kg"), ("18143.6948", "kg")],
    ids=["below-lb", "at-lb", "below-kg", "at-kg"],
)
def test_ftl_estimate_accepts_weight_at_or_below_payload_limit(payload_limit_inputs, amount, unit):
    set_shipment_weight(payload_limit_inputs, amount, unit)

    estimate = estimate_quotation(*payload_limit_inputs, now=NOW)

    assert estimate["status"] == "estimated"


@pytest.mark.parametrize(
    ("amount", "unit"),
    [("40001", "lb"), ("18143.6949", "kg")],
    ids=["above-lb", "above-kg"],
)
def test_ftl_estimate_rejects_weight_above_payload_limit(payload_limit_inputs, amount, unit):
    set_shipment_weight(payload_limit_inputs, amount, unit)

    with pytest.raises(ValueError, match="Shipment weight exceeds the configured usable payload"):
        estimate_quotation(*payload_limit_inputs, now=NOW)
