from __future__ import annotations


def split_text(text: str, max_chars: int, overlap_chars: int = 0) -> list[str]:
    """Split text into bounded chunks, preferring paragraph and word boundaries."""
    if max_chars <= 0:
        raise ValueError("max_chars must be greater than zero")
    if not text:
        return []
    overlap = min(max(0, overlap_chars), max_chars - 1)
    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(len(text), start + max_chars)
        if end < len(text):
            boundary = max(text.rfind("\n\n", start, end), text.rfind(" ", start, end))
            if boundary > start + max_chars // 2:
                end = boundary
        chunks.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(start + 1, end - overlap)
    return [chunk for chunk in chunks if chunk]


def fit_context_window(text: str, target_context_tokens: int, chars_per_token: int = 4) -> dict[str, object]:
    """Bound a single prompt conservatively and report when content was truncated."""
    max_chars = max(1, target_context_tokens * chars_per_token)
    if len(text) <= max_chars:
        return {"text": text, "truncated": False, "original_chars": len(text)}
    marker = "\n...[prompt truncated]"
    if max_chars <= len(marker):
        truncated = marker[:max_chars]
    else:
        truncated = text[: max_chars - len(marker)] + marker
    return {"text": truncated, "truncated": True, "original_chars": len(text)}
