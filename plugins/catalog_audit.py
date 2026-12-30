"""Read-only, fail-closed OpenRouter catalog audit (no credentials or inference)."""
from decimal import Decimal, InvalidOperation
import json
from urllib.request import HTTPRedirectHandler, Request, build_opener

CATALOG_URL = "https://openrouter.ai/api/v1/models?endpoints=%2Fapi%2Fv1%2Fchat%2Fcompletions&max_price=0"
MAX_BYTES = 8 * 1024 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch_catalog():
    request = Request(CATALOG_URL, headers={"Accept": "application/json", "User-Agent": "Free-Route-Hunter/catalog-audit"})
    with build_opener(NoRedirect()).open(request, timeout=15) as response:
        if response.geturl().split("/")[2] != "openrouter.ai":
            raise ValueError("Unexpected catalog host")
        raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Catalog exceeds size limit")
    return json.loads(raw)


def eligible(model):
    """Only explicit free variants with text output and zero listed charges."""
    if not isinstance(model, dict):
        return False
    model_id = model.get("id")
    if not isinstance(model_id, str) or not (model_id.endswith(":free") or model_id == "openrouter/free"):
        return False
    pricing = model.get("pricing")
    if not isinstance(pricing, dict) or not {"prompt", "completion"} <= pricing.keys():
        return False
    try:
        # Unknown or non-zero pricing fields fail closed.
        if any(Decimal(str(value)) != 0 for value in pricing.values()):
            return False
    except (InvalidOperation, ValueError, TypeError):
        return False
    architecture = model.get("architecture")
    if not isinstance(architecture, dict):
        return False
    outputs = architecture.get("output_modalities")
    return isinstance(outputs, list) and "text" in outputs


def audit_catalog(config, catalog):
    if not isinstance(catalog, dict) or not isinstance(catalog.get("data"), list) or not catalog["data"]:
        raise ValueError("Missing or empty provider catalog")
    listed = {}
    seen = set()
    for model in catalog["data"]:
        if not isinstance(model, dict) or not isinstance(model.get("id"), str):
            raise ValueError("Malformed catalog entry")
        model_id = model["id"]
        if model_id in seen:
            raise ValueError("Duplicate catalog model ID")
        seen.add(model_id)
        if eligible(model):
            listed[model_id] = model
    configured = {r["model"] for r in config["routes"]["llm"] if r.get("provider") == "openrouter"}
    configured_aliases = configured & {"openrouter/free"}
    configured_models = configured - configured_aliases
    return {
        "source": CATALOG_URL,
        "catalog_only": True,
        "inference_verified": False,
        "configured_eligible": sorted(configured_models & listed.keys()),
        "configured_not_verified": sorted(configured_models - listed.keys()),
        "configured_aliases": sorted(configured_aliases),
        "new_candidates": sorted(listed.keys() - configured_models),
        "configured_route_counts": {kind: len(routes) for kind, routes in config["routes"].items()},
    }
