from datetime import timedelta, timezone
from hashlib import sha256
import json

import pytest

from rfq.confirmation import requirements_revision, save_confirmation, start_confirmation


def write_json(path, record):
    path.write_text(json.dumps(record), encoding="utf-8")


@pytest.fixture
def confirmation_draft(tmp_path, shipment):
    text = "Pickup in Detroit, MI. Service: full truckload."
    facts = [
        {
            "scope": "shipment-1",
            "field": field,
            "status": "found",
            "value": value,
            "conditions": [],
            "evidence": [{"segment_id": "page-1", "quote": value}],
            "chunk_id": "chunk-1",
        }
        for field, value in [("origin", "Detroit, MI"), ("transportation", "full truckload")]
    ]
    extraction = {
        "status": "reviewed",
        "review": {"reviewer": "Fact reviewer"},
        "source": "rfq-1.pdf",
        "pages": [{"page": 1, "text": text}],
        "chunks": [{
            "id": "chunk-1",
            "status": "completed",
            "segments": [{
                "id": "page-1", "page": 1, "start": 0, "end": len(text), "text": text,
            }],
        }],
        "facts": facts,
        "issues": [],
    }
    facts_path = tmp_path / "reviewed-facts.json"
    summary_path = tmp_path / "summary.json"
    draft_path = tmp_path / "confirmation.json"
    write_json(facts_path, extraction)
    summary = {
        "status": "needs_review",
        "source": "rfq-1.pdf",
        "source_facts_sha256": sha256(facts_path.read_bytes()).hexdigest(),
        "facts": [{**fact, "id": f"fact-{index}"} for index, fact in enumerate(facts, 1)],
        "claims": [{"text": text, "fact_ids": ["fact-1", "fact-2"]}],
    }
    write_json(summary_path, summary)

    draft = start_confirmation(facts_path, summary_path, draft_path, "rfq-1", "shipment-1")
    return draft_path, facts_path, summary_path, draft


def complete_review(draft, shipment):
    draft.update(
        reviewer=" Shipment reviewer ",
        requirements_complete=True,
        summary_complete=True,
        issue_notes="Checked the summary and verified missing details with the shipper.",
    )
    for field, entry in draft["requirements"].items():
        if entry["value"] is None:
            entry.update(value=shipment[field], note="Verified with the shipper.")
    draft["claims"][0]["decision"] = "accept"


def test_reviewed_rfq_can_be_confirmed(confirmation_draft, shipment, monkeypatch):
    draft_path, facts_path, summary_path, draft = confirmation_draft
    assert draft["status"] == "draft"
    assert draft["claims"][0]["decision"] == "pending"
    assert draft["requirements"]["transportation"]["value"] == "FTL"
    complete_review(draft, shipment)
    write_json(draft_path, draft)
    # Isolate the platform time zone lookup from the confirmation rules.
    monkeypatch.setattr("rfq.confirmation.ZoneInfo", lambda _: timezone(timedelta(hours=-5)))
    source_records = {path: path.read_bytes() for path in (facts_path, summary_path)}

    confirmed = save_confirmation(draft_path)

    assert confirmed["status"] == "confirmed"
    assert confirmed["rfq_id"] == "rfq-1"
    assert confirmed["scope"] == "shipment-1"
    assert confirmed["requirements"] == shipment
    assert confirmed["requirements_revision"] == requirements_revision(
        "shipment-1", shipment, draft["source_requirements"]
    )
    assert confirmed["summary"]["claims"] == [draft["claims"][0]["original"]]
    review = confirmed["confirmation"]
    assert review["reviewer"] == "Shipment reviewer"
    assert review["facts_sha256"] == sha256(source_records[facts_path]).hexdigest()
    assert review["summary_sha256"] == sha256(source_records[summary_path]).hexdigest()
    assert review["provenance"]["origin"]["basis"] == "source_fact"
    assert review["provenance"]["transportation"]["basis"] == "source_derived"
    assert review["provenance"]["destination"]["basis"] == "user_supplied"
    assert {path: path.read_bytes() for path in source_records} == source_records


def test_changed_summary_requires_a_fresh_draft(confirmation_draft, shipment):
    draft_path, _, summary_path, draft = confirmation_draft
    complete_review(draft, shipment)
    write_json(draft_path, draft)
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    summary["claims"][0]["text"] = "Full truckload pickup in Detroit, MI."
    write_json(summary_path, summary)

    with pytest.raises(ValueError, match="Source files or context changed"):
        save_confirmation(draft_path)


@pytest.mark.parametrize(
    ("field", "message"),
    [
        ("reviewer", "Enter the actual reviewer's name"),
        ("requirements_complete", "Check requirements and summary completeness"),
        ("summary_complete", "Check requirements and summary completeness"),
        ("issue_notes", "Explain issue resolutions"),
    ],
)
def test_incomplete_review_cannot_be_confirmed(confirmation_draft, shipment, field, message):
    draft_path, _, _, draft = confirmation_draft
    complete_review(draft, shipment)
    del draft[field]
    write_json(draft_path, draft)

    with pytest.raises(ValueError, match=message):
        save_confirmation(draft_path)


def test_pending_claim_prevents_individual_confirmation(confirmation_draft, shipment):
    draft_path, _, _, draft = confirmation_draft
    complete_review(draft, shipment)
    draft["claims"][0]["decision"] = "pending"
    write_json(draft_path, draft)

    with pytest.raises(ValueError, match="claim-1: choose accept, correct or reject"):
        save_confirmation(draft_path)
