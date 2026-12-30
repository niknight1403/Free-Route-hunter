"""Fail-closed live catalog checks for exact anonymous zero-cost OVH models."""
from __future__ import annotations

import json
import math
import urllib.error
import urllib.request

CATALOG_URL = "https://catalog.endpoints.ai.ovh.net/rest/v1/models_v2"
API_BASE_URL = "https://oai.endpoints.kepler.ai.cloud.ovh.net/v1"
API_MODEL = "Olala-v1.0-mini-7A1B"
CATALOG_ID = "olala-v1-0-mini-7a1b"
ANONYMOUS_RPM = 2
MAX_CATALOG_BYTES = 2_000_000

# These IDs and their direct OpenAI-compatible hosts come from OVH's public
# catalog/model pages. The mini route keeps its previously tested shared host.
MODEL_DETAILS = {
    "Olala-v1.0-mini-7A1B": {
        "catalog_id": "olala-v1-0-mini-7a1b",
        "route_base_url": API_BASE_URL,
        "accepted_catalog_bases": frozenset({
            API_BASE_URL,
            "https://olala-v1-0-mini-7a1b.endpoints.kepler.ai.cloud.ovh.net/api/openai_compat/v1",
        }),
    },
    "Olala-v1.0-summarise": {
        "catalog_id": "olala-v1-0-summarise",
        "route_base_url": "https://olala-v1-0-summarise.endpoints.kepler.ai.cloud.ovh.net/api/openai_compat/v1",
        "accepted_catalog_bases": frozenset({
            API_BASE_URL,
            "https://olala-v1-0-summarise.endpoints.kepler.ai.cloud.ovh.net/api/openai_compat/v1",
        }),
    },
    "Olala-v1.0-translate": {
        "catalog_id": "olala-v1-0-translate",
        "route_base_url": "https://olala-v1-0-translate.endpoints.kepler.ai.cloud.ovh.net/api/openai_compat/v1",
        "accepted_catalog_bases": frozenset({
            API_BASE_URL,
            "https://olala-v1-0-translate.endpoints.kepler.ai.cloud.ovh.net/api/openai_compat/v1",
        }),
    },
}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _zero(value: object) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and value == 0


def record_is_verified_free(record: object, model: str | None = None) -> bool:
    """Accept an exact live model, allowlisted endpoint, zero prices and anonymous cap."""
    if not isinstance(record, dict):
        return False
    name = model if isinstance(model, str) else record.get("name")
    details = MODEL_DETAILS.get(name)
    if details is None or record.get("id") != details["catalog_id"] or record.get("name") != name:
        return False
    if record.get("available") is not True:
        return False
    metadata = record.get("metadata")
    if not isinstance(metadata, dict):
        return False
    base = metadata.get("model_base_url")
    if not isinstance(base, str) or base.rstrip("/") not in details["accepted_catalog_bases"]:
        return False
    usage = metadata.get("usage_information")
    if not isinstance(usage, dict) or usage.get("status") != "live":
        return False
    statuses = usage.get("statuses")
    if not isinstance(statuses, list) or "live" not in statuses:
        return False

    pricing = usage.get("pricing")
    if not isinstance(pricing, list) or len(pricing) != 2:
        return False
    units = set()
    for row in pricing:
        if not isinstance(row, dict):
            return False
        unit = row.get("price_unit")
        if unit not in {"million_input_tokens", "million_output_tokens"}:
            return False
        units.add(unit)
        values = [value for key, value in row.items()
                  if key == "price" or key.startswith("price_") and key != "price_unit"]
        if not values or any(not _zero(value) for value in values):
            return False
    if units != {"million_input_tokens", "million_output_tokens"}:
        return False

    rate_limit = usage.get("rate_limit")
    anonymous = rate_limit.get("rate_limit_api_anonymous") if isinstance(rate_limit, dict) else None
    return (isinstance(anonymous, list) and len(anonymous) == 1 and
            isinstance(anonymous[0], dict) and
            anonymous[0].get("rate_limit_unit") == "req/m" and
            type(anonymous[0].get("rate_limit_value")) is int and
            anonymous[0].get("rate_limit_value") == ANONYMOUS_RPM)


def available_free_models(timeout: float = 4.0) -> dict[str, str]:
    """Fetch once; return only exact free catalog rows with allowlisted endpoint hosts."""
    request = urllib.request.Request(
        CATALOG_URL,
        headers={"Accept": "application/json", "User-Agent": "Free-Route-Hunter/1.0 (zero-cost catalog check)"},
    )
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(MAX_CATALOG_BYTES + 1)
        if len(raw) > MAX_CATALOG_BYTES:
            return {}
        data = json.loads(raw)
    except (OSError, ValueError, TypeError, urllib.error.URLError, urllib.error.HTTPError, TimeoutError):
        return {}
    if not isinstance(data, list):
        return {}
    seen: set[str] = set()
    duplicates: set[str] = set()
    verified: dict[str, str] = {}
    for row in data:
        if not isinstance(row, dict):
            continue
        model = row.get("name")
        if model not in MODEL_DETAILS:
            continue
        if model in seen:
            duplicates.add(model)
            verified.pop(model, None)
            continue
        seen.add(model)
        if record_is_verified_free(row, model):
            verified[model] = MODEL_DETAILS[model]["route_base_url"]
    for model in duplicates:
        verified.pop(model, None)
    return verified


def is_zero_cost_available(model: str = API_MODEL, timeout: float = 4.0) -> bool:
    """Compatibility helper used by the one-shot probe; no inference is performed."""
    return model in available_free_models(timeout=timeout)


def base_url_for(model: str) -> str | None:
    details = MODEL_DETAILS.get(model)
    return details["route_base_url"] if details else None
