import pytest

from rfq.quotations import (
    compare_quotations,
    quotation_decision,
    recommend_quotation,
    review_conditions,
    select_vendor,
)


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


# Ranking assertions below follow the implemented policy RANKING_POLICY =
# 'delivery_then_cost_v1' (rfq/quotations.py, merged in PR #18): offers within
# the confirmed delivery window first, then earliest delivery, then lowest price.
# Update these tests if the team ratifies a different policy.


def priced(quote_id, delivery_date, amount):
    quote = quotation(quote_id, delivery_date)
    quote["offer"] = {**quote["offer"], "amount_usd": amount}
    return quote


def test_rows_rank_eligible_offers_by_delivery_then_price(publication):
    comparison = compare_quotations(
        publication,
        [
            priced("late-cheap", "2026-12-06", "100"),
            priced("end-cheap", "2026-12-05", "200"),
            priced("start-costly", "2026-12-03", "900"),
            priced("start-cheaper", "2026-12-03", "800"),
        ],
    )

    assert [row["quotation_id"] for row in comparison["rows"]] == [
        "start-cheaper",
        "start-costly",
        "end-cheap",
        "late-cheap",
    ]
    assert comparison["inputs"]["ranking_policy"] == "delivery_then_cost_v1"


def test_recommendation_prefers_earlier_delivery_over_lower_price(publication):
    comparison = compare_quotations(
        publication, [priced("fast", "2026-12-03", "900"), priced("cheap", "2026-12-05", "100")]
    )

    result = recommend_quotation(comparison)

    assert result["status"] == "provisional"
    assert result["recommended_quotation_ids"] == ["fast"]
    assert result["human_decision_required"] is True
    assert "tie" not in result["explanation"]


def test_recommendation_breaks_same_day_delivery_by_price(publication):
    comparison = compare_quotations(
        publication, [priced("a", "2026-12-04", "650.00"), priced("b", "2026-12-04", "649.99")]
    )

    assert recommend_quotation(comparison)["recommended_quotation_ids"] == ["b"]


def test_recommendation_flags_full_tie_for_analyst(publication):
    comparison = compare_quotations(
        publication, [priced("a", "2026-12-04", "500"), priced("b", "2026-12-04", "500.00")]
    )

    result = recommend_quotation(comparison)

    assert result["recommended_quotation_ids"] == ["a", "b"]
    assert "analyst must resolve the tie" in result["explanation"]


def test_recommendation_requires_two_rows(publication):
    comparison = compare_quotations(
        publication, [quotation("a", "2026-12-04"), quotation("b", "2026-12-05")]
    )
    comparison["rows"] = comparison["rows"][:1]

    with pytest.raises(ValueError, match="at least two quotations"):
        recommend_quotation(comparison)


def test_vendor_selection_rejects_overlong_note(publication):
    comparison = compare_quotations(
        publication, [quotation("a", "2026-12-04"), quotation("b", "2026-12-05")]
    )

    with pytest.raises(ValueError, match="2,000 characters"):
        select_vendor(comparison, "a", "x" * 2001)


def test_quotation_decision_marks_selected_and_others():
    selection = {"quotation_id": "a", "confirmed_at": "2026-12-01T09:00:00-05:00"}

    assert quotation_decision(selection, {"id": "a", "status": "submitted"}) == {
        "status": "selected",
        "confirmed_at": selection["confirmed_at"],
    }
    assert quotation_decision(selection, {"id": "b", "status": "submitted"})["status"] == "not_selected"
    assert quotation_decision(selection, {"id": "c", "status": "draft"}) is None
    assert quotation_decision(None, {"id": "a", "status": "submitted"}) is None


def test_condition_review_skips_llm_when_no_conditions(publication, tmp_path):
    comparison = compare_quotations(
        publication, [quotation("a", "2026-12-04"), quotation("b", "2026-12-05")]
    )

    assert review_conditions(comparison, tmp_path / "response.json") == {
        "status": "not_needed",
        "notes": [],
    }
    assert not (tmp_path / "response.json").exists()


def test_condition_review_requires_llm_configuration(publication, tmp_path, monkeypatch):
    offer = quotation("a", "2026-12-04")
    offer["offer"] = {**offer["offer"], "conditions": "Liftgate extra"}
    comparison = compare_quotations(publication, [offer, quotation("b", "2026-12-05")])
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_MODEL", raising=False)

    with pytest.raises(ValueError, match="Configure the LLM connection"):
        review_conditions(comparison, tmp_path / "response.json")
