import pytest

from rfq.review_priority import relevance, requirement_priority


@pytest.mark.parametrize(
    ("field", "level"), [("weight", "critical"), ("background", "context"), ("deadline", "important")]
)
def test_relevance_levels(field, level):
    assert relevance(field)["level"] == level


@pytest.mark.parametrize(
    ("entry", "state"),
    [
        (None, "missing"),
        ({"value": "air", "fact_ids": [], "note": ""}, "clarify"),
        ({"value": "FTL", "fact_ids": ["unknown"], "note": ""}, "clarify"),
        ({"value": "FTL", "fact_ids": [], "note": ""}, "provenance"),
        ({"value": "FTL", "fact_ids": [], "note": "Confirmed with shipper"}, "ready"),
    ],
)
def test_transportation_priority_checks_value_and_provenance(entry, state):
    assert requirement_priority("transportation", entry, {})["state"] == state
