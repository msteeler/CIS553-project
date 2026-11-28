import pytest
from jsonschema import ValidationError

from rfq.confirmation import (
    requirements_revision,
    transportation_mode,
    validate_requirements,
)


def test_valid_shipment_accepts_open_ended_window(shipment):
    shipment["delivery_window"]["end"] = None

    validate_requirements(shipment)


@pytest.mark.parametrize(
    ("field", "key", "value", "message"),
    [
        ("weight", "amount", "0", "Shipment weight must be finite and positive"),
        ("dimensions", "values", ["48", "-1", "36"], "Shipment dimension"),
        ("pickup_window", "start", "2026-12-03", "start is later than end"),
        ("delivery_window", "start", "2026-11-30", "Delivery cannot precede pickup"),
    ],
)
def test_rejects_invalid_shipment_values(shipment, field, key, value, message):
    shipment[field][key] = value
    if message == "Delivery cannot precede pickup":
        shipment[field]["end"] = value

    with pytest.raises(ValueError, match=message):
        validate_requirements(shipment)


def test_rejects_missing_cargo(shipment):
    del shipment["cargo"]

    with pytest.raises(ValidationError, match="cargo"):
        validate_requirements(shipment)


@pytest.mark.parametrize(
    ("label", "expected"),
    [(" Full Truck-load ", "FTL"), ("less than truckload (ltl)", "LTL"),
     ("53-foot trailer", None), (None, None)],
)
def test_transportation_normalizes_explicit_service_only(label, expected):
    assert transportation_mode(label) == expected


def test_revision_tracks_scope_values_and_source_evidence(shipment):
    source = [{"id": "fact-1", "value": "Machine parts"}]
    revision = requirements_revision("shipment-1", shipment, source)

    assert requirements_revision(
        "shipment-1", dict(reversed(list(shipment.items()))), source
    ) == revision
    assert requirements_revision("shipment-2", shipment, source) != revision
    assert requirements_revision("shipment-1", {**shipment, "cargo": "Tools"}, source) != revision
    assert requirements_revision("shipment-1", shipment, []) != revision
