import pytest

from rfq.chunking import chunk_payload, make_chunks


def test_single_page_preserves_text_and_offsets():
    text = "Pickup in Detroit"

    assert make_chunks([{"page": 1, "text": text}]) == [[{
        "id": "page-1", "page": 1, "start": 0, "end": len(text), "text": text,
    }]]


def test_long_page_preserves_offsets_and_overlaps():
    text = "A" * 2100

    chunks = make_chunks([{"page": 3, "text": text}])

    first, second = chunks[0]
    assert (first["start"], first["end"]) == (0, 2000)
    assert (second["start"], second["end"]) == (1800, len(text))
    assert first["text"] == text[:2000]
    assert second["text"] == text[1800:]


def test_chunk_payloads_fit_request_limit():
    pages = [{"page": page, "text": "A" * 2000} for page in range(1, 11)]

    chunks = make_chunks(pages)

    assert len(chunks) > 1
    assert all(len(chunk_payload(chunk)) <= 16000 for chunk in chunks)
    assert {segment["page"] for chunk in chunks for segment in chunk} == set(range(1, 11))


@pytest.mark.parametrize("pages", [[], [{"page": 1, "text": ""}]])
def test_empty_source_returns_no_chunks(pages):
    assert make_chunks(pages) == []
