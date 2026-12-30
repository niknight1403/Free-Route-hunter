"""Fail-closed read-only Kilo catalog check for one fixed free Upstage model."""
from __future__ import annotations

import json
import math
import threading
import time
import urllib.error
import urllib.request
from decimal import Decimal, InvalidOperation

CATALOG_URL = "https://ai-gateway.kilo.ai/api/v1/models"
MODEL = "upstage/solar-mini-4-5-free"
PROVIDER = "upstage"
CONTEXT_LENGTH = 524288
MAX_CATALOG_BYTES = 2_000_000
POSITIVE_TTL = 300.0
NEGATIVE_TTL = 30.0

_lock = threading.Lock()
_checked_at = float("-inf")
_cached_available = False


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _is_zero(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return False
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return False
    return amount.is_finite() and amount == 0


def record_is_verified_free(record: object) -> bool:
    """Accept only the exact free model, upstream, text modalities and zero prices."""
    if not isinstance(record, dict) or record.get("id") != MODEL or record.get("isFree") is not True:
        return False
    pricing = record.get("pricing")
    if not isinstance(pricing, dict) or not all(
        _is_zero(pricing.get(key)) for key in ("prompt", "completion", "request")
    ):
        return False
    if not all(_is_zero(value) for value in pricing.values()):
        return False
    architecture = record.get("architecture")
    if not isinstance(architecture, dict):
        return False
    if architecture.get("input_modalities") != ["text"] or architecture.get("output_modalities") != ["text"]:
        return False
    if type(record.get("context_length")) is not int or record["context_length"] < CONTEXT_LENGTH:
        return False
    providers = record.get("inference_provider_ids")
    return isinstance(providers, list) and providers == [PROVIDER]


def _fetch_catalog(timeout: float) -> object:
    request = urllib.request.Request(
        CATALOG_URL,
        headers={"Accept": "application/json", "User-Agent": "Free-Route-Hunter/1.0 (zero-cost catalog check)"},
    )
    opener = urllib.request.build_opener(_NoRedirect)
    with opener.open(request, timeout=timeout) as response:
        raw = response.read(MAX_CATALOG_BYTES + 1)
    if len(raw) > MAX_CATALOG_BYTES:
        return None
    return json.loads(raw)


def is_zero_cost_available(model: str = MODEL, timeout: float = 4.0, *, refresh: bool = False) -> bool:
    """Check the official public catalog; never infer and never follow redirects."""
    global _checked_at, _cached_available
    if model != MODEL:
        return False
    now = time.monotonic()
    with _lock:
        ttl = POSITIVE_TTL if _cached_available else NEGATIVE_TTL
        if not refresh and 0 <= now - _checked_at < ttl:
            return _cached_available
        available = False
        try:
            data = _fetch_catalog(timeout)
            if isinstance(data, dict) and isinstance(data.get("data"), list):
                matches = [row for row in data["data"] if isinstance(row, dict) and row.get("id") == MODEL]
                available = len(matches) == 1 and record_is_verified_free(matches[0])
        except (OSError, ValueError, TypeError, urllib.error.URLError, urllib.error.HTTPError, TimeoutError):
            available = False
        _checked_at = time.monotonic()
        _cached_available = available
        return available
