"""Deterministisches Chunking fuer Map-Reduce."""

from __future__ import annotations

from dataclasses import dataclass

from .errors import PolicyError

DEFAULT_MAX_CHARS = 2_000
DEFAULT_OVERLAP = 80
SEPARATORS = ("\n\n", "\n", ". ", " ")


@dataclass(frozen=True, slots=True)
class Chunk:
    index: int
    text: str
    start: int
    end: int


def _split_soft(text: str, limit: int, overlap: int) -> list[Chunk]:
    chunks: list[Chunk] = []
    start = 0
    length = len(text)
    while start < length:
        end = min(start + limit, length)
        if end < length:
            window = text[start:end]
            cut = -1
            for separator in SEPARATORS:
                position = window.rfind(separator)
                if position > limit // 2:
                    cut = position + len(separator)
                    break
            if cut > 0:
                end = start + cut
        chunks.append(Chunk(index=len(chunks), text=text[start:end], start=start, end=end))
        if end >= length:
            break
        start = max(end - overlap, start + 1)
    return chunks


def chunk_text(
    text: str,
    max_chars: int = DEFAULT_MAX_CHARS,
    overlap: int = DEFAULT_OVERLAP,
) -> list[Chunk]:
    if max_chars < 1:
        raise PolicyError("max_chars must be >= 1")
    if overlap < 0 or overlap >= max_chars:
        raise PolicyError("overlap must be >= 0 and smaller than max_chars")
    if not text:
        return []
    if len(text) <= max_chars:
        return [Chunk(index=0, text=text, start=0, end=len(text))]
    return _split_soft(text, max_chars, overlap)


def merge_partials(partials: list[str], header: str = "## Partial") -> str:
    """Deterministischer lokaler Merge, wenn kein Reducer-Route konfiguriert ist."""
    if len(partials) == 1:
        return partials[0]
    blocks = [f"{header} {index + 1}/{len(partials)}\n{part}" for index, part in enumerate(partials)]
    return "\n\n".join(blocks)
