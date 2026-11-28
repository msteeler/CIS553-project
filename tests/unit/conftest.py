import pytest


@pytest.fixture
def shipment():
    return {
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
