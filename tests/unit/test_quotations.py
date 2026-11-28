import pytest

from rfq.quotations import compare_quotations, recommend_quotation, select_vendor


@pytest.fixture
def publication(shipment):
    return {
        "id": "publication-1",
        "rfq_id": "rfq-1",
        "requirements_revision": "revision-1",
        "requirements": shipment,
    }


def quotation(quote_id, delivery_date, **overrides):
    return {
        "id": quote_id,
        "version": 1,
        "contractor_name": f"Vendor {quote_id}",
        "status": "submitted",
        "publication_id": "publication-1",
        "offer": {"amount_usd": "500", "delivery_date": delivery_date, "conditions": ""},
        **overrides,
    }


def test_comparison_includes_both_delivery_boundaries(publication):
    offers = [
        quotation("early", "2026-12-02"),
        quotation("start", "2026-12-03"),
        quotation("end", "2026-12-05"),
        quotation("late", "2026-12-06"),
    ]
    comparison = compare_quotations(publication, offers)

    assert {row["quotation_id"]: row["delivery_status"] for row in comparison["rows"]} == {
        "early": "too_early",
        "start": "within_window",
        "end": "within_window",
        "late": "late",
    }
    assert comparison["input_sha256"] == compare_quotations(
        publication, list(reversed(offers))
    )["input_sha256"]


@pytest.mark.parametrize("overrides", [{"status": "draft"}, {"publication_id": "old"}])
def test_comparison_rejects_offers_outside_current_publication(publication, overrides):
    submitted = quotation("a", "2026-12-04")
    invalid = quotation("b", "2026-12-05", **overrides)

    with pytest.raises(ValueError, match="same published RFQ version"):
        compare_quotations(publication, [submitted, invalid])


def test_comparison_requires_distinct_offers(publication):
    offer = quotation("a", "2026-12-04")

    with pytest.raises(ValueError, match="at least two different"):
        compare_quotations(publication, [offer, offer])


def test_no_recommendation_when_all_offers_miss_the_window(publication):
    comparison = compare_quotations(
        publication, [quotation("a", "2026-12-02"), quotation("b", "2026-12-06")]
    )

    result = recommend_quotation(comparison)

    assert result["status"] == "no_suitable_offer"
    assert result["recommended_quotation_ids"] == []
    assert result["human_decision_required"] is True


def test_vendor_selection_requires_an_eligible_offer(publication):
    eligible = quotation("a", "2026-12-04")
    comparison = compare_quotations(publication, [eligible, quotation("b", "2026-12-06")])

    with pytest.raises(ValueError, match="meets the confirmed delivery window"):
        select_vendor(comparison, "b")
    selection = select_vendor(comparison, "a", "  Dispatch verified  ")

    assert selection["quotation_id"] == "a"
    assert selection["note"] == "Dispatch verified"
    assert selection["offer"] == eligible["offer"]
