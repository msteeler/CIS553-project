"""Phase II acceptance scenario: one RFQ from reviewed facts to a vendor recommendation.

Use case IDs follow the traceability table in docs/System_Architecture.md:
UC04 review and confirmation, UC05 estimation, UC07-UC09 quotation comparison
and recommendation. Inputs are fixed synthetic records; no LLM, routing or
fuel-price service is called.

Ranking note: docs/System_Architecture.md (decision register) proposes the
lowest-priced eligible offer, while rfq/quotations.py implements earliest
delivery, then price. The quotations below are chosen so both policies select
the same offer. The divergent case is covered in tests/unit/test_quotations.py
and remains subject to a team decision.
"""

from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
import json

import pytest

from data.pricing.collect_route import ENDPOINT
from rfq.confirmation import save_confirmation, start_confirmation
from rfq.estimation import estimate_quotation
from rfq.quotations import compare_quotations, recommend_quotation, select_vendor


NOW = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
RFQ_ID = "rfq-acceptance-1"
SCOPE = "shipment-1"
SOURCE_TEXT = (
    "Pickup in Detroit, MI. Deliver to Chicago, IL. Service: full truckload."
)
SHIPMENT = {
    "origin": "Detroit, MI",
    "destination": "Chicago, IL",
    "cargo": "Machine parts",
    "transportation": "FTL",
    "weight": {"amount": "1200", "unit": "lb"},
    "dimensions": {
        "values": ["48", "40", "36"],
        "unit": "in",
        "axis_order": "length_width_height",
    },
    "pickup_window": {"start": "2026-12-01", "end": "2026-12-02"},
    "delivery_window": {"start": "2026-12-03", "end": "2026-12-05"},
    "special_requirements": [],
}
ORIGIN = {"lat": "42.3", "lng": "-83.0"}
DESTINATION = {"lat": "41.9", "lng": "-87.6"}


def write_json(path, record):
    path.write_text(json.dumps(record), encoding="utf-8")


@pytest.fixture(scope="module")
def confirmed(tmp_path_factory):
    """UC04 input: a reviewed extraction with three found facts and a summary."""
    directory = tmp_path_factory.mktemp("rfq")
    facts = [
        {
            "scope": SCOPE,
            "field": field,
            "status": "found",
            "value": value,
            "conditions": [],
            "evidence": [{"segment_id": "page-1", "quote": value}],
            "chunk_id": "chunk-1",
        }
        for field, value in [
            ("origin", "Detroit, MI"),
            ("destination", "Chicago, IL"),
            ("transportation", "full truckload"),
        ]
    ]
    extraction = {
        "status": "reviewed",
        "review": {"reviewer": "Fact reviewer"},
        "source": "rfq-acceptance-1.pdf",
        "pages": [{"page": 1, "text": SOURCE_TEXT}],
        "chunks": [{
            "id": "chunk-1",
            "status": "completed",
            "segments": [{
                "id": "page-1", "page": 1, "start": 0,
                "end": len(SOURCE_TEXT), "text": SOURCE_TEXT,
            }],
        }],
        "facts": facts,
        "issues": [],
    }
    facts_path = directory / "reviewed-facts.json"
    summary_path = directory / "summary.json"
    draft_path = directory / "confirmation.json"
    write_json(facts_path, extraction)
    write_json(summary_path, {
        "status": "needs_review",
        "source": extraction["source"],
        "source_facts_sha256": sha256(facts_path.read_bytes()).hexdigest(),
        "facts": [{**fact, "id": f"fact-{index}"} for index, fact in enumerate(facts, 1)],
        "claims": [{"text": SOURCE_TEXT, "fact_ids": ["fact-1", "fact-2", "fact-3"]}],
    })

    draft = start_confirmation(facts_path, summary_path, draft_path, RFQ_ID, SCOPE)
    draft.update(
        reviewer="Shipment analyst",
        requirements_complete=True,
        summary_complete=True,
        issue_notes="Compared the summary with the source and verified missing details with the shipper.",
    )
    for field, entry in draft["requirements"].items():
        if entry["value"] is None:
            entry.update(value=SHIPMENT[field], note="Verified with the shipper.")
    draft["claims"][0]["decision"] = "accept"
    write_json(draft_path, draft)

    return save_confirmation(draft_path)


@pytest.fixture(scope="module")
def estimate(confirmed):
    """UC05: dispatch-based FTL estimate from saved route and fuel references."""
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
            "source": {"document": "Pricing examples", "page": 1, "note": "Acceptance inputs"},
        },
        "diesel": {
            "source_id": "EIA_DIESEL",
            "unit": "USD/US_gal",
            "observation_date": "2026-11-24",
            "retrieved_at": "2026-11-25T12:00:00+00:00",
            "price_usd_per_us_gal": "4",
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
            "requested_on": "2026-11-30T12:00:00+00:00",
            "distance_m": "160934.4",
            "distance_mi": "100.000000",
            "duration_seconds": "7200",
            "origin": ORIGIN,
            "destination": DESTINATION,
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
        "pickup": {"location": SHIPMENT["origin"], **ORIGIN},
        "delivery": {"location": SHIPMENT["destination"], **DESTINATION},
        "truck_at_pickup": True,
        "additional_legs_required": False,
        "trip_fees_usd": "5",
        "shipment_fees_usd": "0",
    }
    return estimate_quotation(confirmed, pricing, dispatch, now=NOW)


@pytest.fixture(scope="module")
def comparison(confirmed):
    """UC07-UC08: three submitted vendor offers against the published revision."""
    publication = {
        "id": "publication-1",
        "rfq_id": confirmed["rfq_id"],
        "requirements_revision": confirmed["requirements_revision"],
        "requirements": confirmed["requirements"],
    }

    def offer(quote_id, vendor, amount, delivery_date):
        return {
            "id": quote_id,
            "version": 1,
            "contractor_name": vendor,
            "status": "submitted",
            "publication_id": publication["id"],
            "offer": {"amount_usd": amount, "delivery_date": delivery_date, "conditions": ""},
        }

    return compare_quotations(publication, [
        offer("q-alpha", "Alpha Freight", "1450", "2026-12-04"),
        offer("q-bravo", "Bravo Logistics", "1600", "2026-12-05"),
        offer("q-charlie", "Charlie Transport", "1200", "2026-12-06"),
    ])


def test_uc04_reviewed_rfq_is_confirmed_with_provenance(confirmed):
    assert confirmed["status"] == "confirmed"
    assert confirmed["rfq_id"] == RFQ_ID
    assert confirmed["requirements"] == SHIPMENT
    assert confirmed["confirmation"]["reviewer"] == "Shipment analyst"
    provenance = confirmed["confirmation"]["provenance"]
    assert provenance["origin"]["basis"] == "source_fact"
    assert provenance["transportation"]["basis"] == "source_derived"
    assert provenance["cargo"]["basis"] == "user_supplied"


def test_uc05_estimate_has_reproducible_cost_breakdown(confirmed, estimate):
    assert estimate["status"] == "estimated"
    assert estimate["requirements_revision"] == confirmed["requirements_revision"]
    assert Decimal(estimate["total_miles"]) == Decimal("100")
    # 100 mi / 8 mpg x $4 = $50 fuel; 100 mi x $1 = $100 operating; $5 trip fee;
    # 10% markup on the $155 base.
    assert estimate["breakdown_usd"] == {
        "fuel": "50.00",
        "non_fuel_operating": "100.00",
        "trip_fees": "5.00",
        "shipment_fees": "0.00",
        "base_cost": "155.00",
        "markup": "15.50",
        "total": "170.50",
    }
    assert estimate["quoted_usd_per_mile"] == "1.71"
    assert estimate["company_verified"] is False


def test_uc08_comparison_excludes_offers_outside_delivery_window(confirmed, comparison):
    assert comparison["inputs"]["requirements_revision"] == confirmed["requirements_revision"]
    statuses = {row["quotation_id"]: row["delivery_status"] for row in comparison["rows"]}
    assert statuses == {
        "q-alpha": "within_window",
        "q-bravo": "within_window",
        "q-charlie": "late",
    }
    assert comparison["rows"][-1]["quotation_id"] == "q-charlie"


def test_uc09_recommendation_requires_analyst_decision(comparison):
    recommendation = recommend_quotation(comparison)

    # Alpha is both the earliest and the lowest-priced eligible offer, so the
    # result holds under either candidate ranking policy. Charlie is cheaper
    # but late and must not be recommended.
    assert recommendation["status"] == "provisional"
    assert recommendation["recommended_quotation_ids"] == ["q-alpha"]
    assert recommendation["human_decision_required"] is True
    assert recommendation["comparison_sha256"] == comparison["input_sha256"]

    with pytest.raises(ValueError, match="meets the confirmed delivery window"):
        select_vendor(comparison, "q-charlie")
    selection = select_vendor(comparison, "q-alpha", "Capacity confirmed by phone.")
    assert selection["status"] == "vendor_confirmed"
    assert selection["rfq_id"] == RFQ_ID
    assert selection["offer"]["amount_usd"] == "1450"
