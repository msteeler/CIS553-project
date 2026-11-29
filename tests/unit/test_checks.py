import pytest

from rfq.checks import check_evidence


@pytest.fixture
def extraction():
    text = "Temperature-con-\n trolled transport"
    return {
        "status": "needs_review",
        "pages": [{"page": 1, "text": text}],
        "chunks": [{
            "id": "chunk-1", "status": "completed",
            "segments": [{"id": "segment-1", "page": 1, "text": text,
                          "start": 0, "end": len(text)}],
        }],
        "facts": [{
            "chunk_id": "chunk-1", "status": "found", "value": "Temperature-controlled",
            "evidence": [{"segment_id": "segment-1", "quote": "Temperature-con-trolled"}],
        }],
    }


def test_evidence_matches_across_line_wrap(extraction):
    report = check_evidence(extraction)

    assert report["status"] == "needs_review"
    assert report["quotes_checked"] == report["quotes_matched"] == 1
    assert report["facts_flagged"] == 0


def test_evidence_flags_wrong_offsets(extraction):
    extraction["chunks"][0]["segments"][0]["start"] = 1

    report = check_evidence(extraction)

    assert report["status"] == "issues_found"
    assert report["quotes_matched"] == 0
    assert "does not match its saved page text" in report["fact_checks"][0]["errors"][0]


def test_evidence_rejects_duplicate_chunks(extraction):
    extraction["chunks"].append(extraction["chunks"][0])

    with pytest.raises(ValueError, match="Duplicate chunk ID"):
        check_evidence(extraction)
