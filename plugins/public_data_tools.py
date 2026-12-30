"""Bounded read-only lookups against fixed public Wikidata and arXiv endpoints."""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

WIKIDATA_ENDPOINT = "https://www.wikidata.org/w/api.php"
ARXIV_ENDPOINT = "https://export.arxiv.org/api/query"
MAX_RESPONSE_BYTES = 512_000
MAX_QUERY_CHARS = 160
USER_AGENT = "Free-Route-Hunter/1.0 (public data lookup)"
_ATOM = "{http://www.w3.org/2005/Atom}"

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

_PACE_LOCK = threading.Lock()
_NEXT_ALLOWED = {"wikidata": 0.0, "arxiv": 0.0}
_INTERVALS = {"wikidata": 1.0, "arxiv": 3.0}


def _public_query(query: object, public_only: object) -> str:
    if public_only is not True:
        raise ValueError("public_only_attestation_required")
    if not isinstance(query, str):
        raise ValueError("invalid_public_query")
    query = query.strip()
    if not query or len(query) > MAX_QUERY_CHARS or any(ord(char) < 32 for char in query):
        raise ValueError("invalid_public_query")
    return query


def _pace(provider: str) -> None:
    """Limit request start times in this process; arXiv requires >=3 seconds."""
    interval = _INTERVALS[provider]
    with _PACE_LOCK:
        now = time.monotonic()
        wait = max(0.0, _NEXT_ALLOWED[provider] - now)
        if wait:
            time.sleep(wait)
        _NEXT_ALLOWED[provider] = time.monotonic() + interval


def _request_bytes(url: str, accept: str, timeout: float = 8.0) -> bytes:
    request = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": USER_AGENT})
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
    except (OSError, TimeoutError, urllib.error.URLError, urllib.error.HTTPError):
        raise ValueError("public_lookup_unavailable") from None
    if len(raw) > MAX_RESPONSE_BYTES:
        raise ValueError("public_lookup_response_too_large")
    return raw


def wikidata_search(query: object, *, public_only: object, language: str = "en") -> dict:
    query = _public_query(query, public_only)
    if not isinstance(language, str) or language not in {"en", "de"}:
        raise ValueError("unsupported_public_query_language")
    _pace("wikidata")
    params = urllib.parse.urlencode({
        "action": "wbsearchentities", "format": "json", "language": language,
        "uselang": language, "search": query, "limit": "5",
    })
    raw = _request_bytes(WIKIDATA_ENDPOINT + "?" + params, "application/json")
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise ValueError("public_lookup_unavailable") from None
    rows = data.get("search") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise ValueError("public_lookup_unavailable")
    results = []
    for row in rows[:5]:
        if not isinstance(row, dict):
            continue
        item_id = row.get("id")
        label = row.get("label")
        if not isinstance(item_id, str) or not re.fullmatch(r"Q[1-9][0-9]{0,11}", item_id):
            continue
        if not isinstance(label, str):
            continue
        description = row.get("description")
        results.append({
            "id": item_id,
            "label": label[:200],
            "description": description[:500] if isinstance(description, str) else "",
            "url": "https://www.wikidata.org/wiki/" + item_id,
        })
    return {"source": "Wikidata", "results": results}


def arxiv_search(query: object, *, public_only: object) -> dict:
    query = _public_query(query, public_only)
    _pace("arxiv")
    params = urllib.parse.urlencode({
        "search_query": "all:" + query, "start": "0", "max_results": "5",
        "sortBy": "relevance", "sortOrder": "descending",
    })
    raw = _request_bytes(ARXIV_ENDPOINT + "?" + params, "application/atom+xml")
    upper = raw.upper()
    if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
        raise ValueError("public_lookup_unavailable")
    try:
        root = ET.fromstring(raw)
    except (ET.ParseError, ValueError):
        raise ValueError("public_lookup_unavailable") from None
    entries = root.findall(_ATOM + "entry")
    results = []
    for entry in entries[:5]:
        identifier = entry.findtext(_ATOM + "id", default="").strip()
        parsed = urllib.parse.urlsplit(identifier)
        if parsed.scheme != "https" or parsed.hostname != "arxiv.org" or not parsed.path.startswith("/abs/"):
            continue
        title = " ".join(entry.findtext(_ATOM + "title", default="").split())
        summary = " ".join(entry.findtext(_ATOM + "summary", default="").split())
        published = entry.findtext(_ATOM + "published", default="").strip()
        if not title:
            continue
        results.append({"title": title[:300], "summary": summary[:1200],
                        "published": published[:40], "url": identifier[:300]})
    return {"source": "arXiv", "results": results}
