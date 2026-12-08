"""Stable, secret-free capability manifest for downstream project sync."""
import hashlib
import json

SCHEMA_VERSION = 1


def capability_manifest(config):
    groups = []
    for kind, entries in sorted(config.get("routes", {}).items()):
        for route in sorted(entries, key=lambda row: row["id"]):
            if route.get("free_only") is not True or type(route.get("cost")) not in (int, float) or route["cost"] != 0:
                continue
            groups.append({
                "id": route["id"], "kind": kind, "label": route.get("label", route["id"]),
                "capabilities": sorted(set(route.get("capabilities", []))),
                "configured_status": route.get("status", "unknown"),
                "execution": "cli_only",
                "free_only": True, "cost": 0,
            })
    payload = {
        "schema_version": SCHEMA_VERSION,
        "catalog_version": config.get("meta", {}).get("version", "unknown"),
        "policy": "STRICT_FREE_ONLY",
        "live_verified": False,
        "model_discovery_endpoint": "/v1/models",
        "inference_endpoint": "/v1/chat/completions",
        "routes": groups,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return {**payload, "revision": hashlib.sha256(canonical.encode()).hexdigest()}
