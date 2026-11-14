"""Split PDF page text into bounded requests with source offsets."""

import json


MAX_INPUT_CHARS = 16000
SEGMENT_CHARS = 2000
OVERLAP_CHARS = 200


def chunk_payload(segments):
    return json.dumps({"segments": segments}, ensure_ascii=False)


def make_chunks(pages):
    segments = []
    for page in pages:
        text = page["text"]
        start, part = 0, 1
        while start < len(text):
            end = min(start + SEGMENT_CHARS, len(text))
            if end < len(text):
                boundary = text.rfind("\n", start + SEGMENT_CHARS // 2, end)
                if boundary == -1:
                    boundary = text.rfind(" ", start + SEGMENT_CHARS // 2, end)
                if boundary != -1:
                    end = boundary + 1
            segment_id = "page-" + str(page["page"])
            if len(text) > SEGMENT_CHARS:
                segment_id += "-part-" + str(part)
            segments.append({"id": segment_id, "page": page["page"],
                             "start": start, "end": end, "text": text[start:end]})
            if end == len(text):
                break
            start = end - OVERLAP_CHARS
            part += 1

    chunks, current = [], []
    for segment in segments:
        if len(chunk_payload([segment])) > MAX_INPUT_CHARS:
            raise ValueError("A source segment exceeds the request size limit.")
        if current and len(chunk_payload(current + [segment])) > MAX_INPUT_CHARS:
            chunks.append(current)
            # Reuse the preceding segment as context when it fits.
            context = [current[-1], segment]
            current = context if len(chunk_payload(context)) <= MAX_INPUT_CHARS else [segment]
        else:
            current.append(segment)
    if current:
        chunks.append(current)
    return chunks
