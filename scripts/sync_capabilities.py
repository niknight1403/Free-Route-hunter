#!/usr/bin/env python3
"""Pull and atomically cache a validated capability manifest; never install code."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def validate_manifest(data):
    fields = {"schema_version", "catalog_version", "policy", "live_verified",
              "model_discovery_endpoint", "inference_endpoint", "routes", "revision"}
    if not isinstance(data, dict) or set(data) != fields:
        raise ValueError("Invalid manifest fields")
    if type(data["schema_version"]) is not int or data["schema_version"] != 1 or data["policy"] != "STRICT_FREE_ONLY":
        raise ValueError("Unsupported manifest schema or policy")
    if data["live_verified"] is not False or data["model_discovery_endpoint"] != "/v1/models" or data["inference_endpoint"] != "/v1/chat/completions":
        raise ValueError("Unexpected manifest endpoints or verification claim")
    if not isinstance(data["catalog_version"], str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", data["catalog_version"]):
        raise ValueError("Invalid catalog version")
    if not isinstance(data["routes"], list) or len(data["routes"]) > 2000:
        raise ValueError("Invalid route list")
    ids = set()
    for row in data["routes"]:
        if not isinstance(row, dict) or set(row) != {"id", "kind", "label", "capabilities", "configured_status", "execution", "free_only", "cost"}:
            raise ValueError("Invalid route fields")
        if not isinstance(row["id"], str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,128}", row["id"]) or row["id"] in ids:
            raise ValueError("Invalid or duplicate route ID")
        ids.add(row["id"])
        if row["free_only"] is not True or type(row["cost"]) not in (int, float) or row["cost"] != 0:
            raise ValueError("Nonfree route")
        if row["kind"] not in ("llm", "api", "mcp", "plugins", "plugin") or row["execution"] != "cli_only":
            raise ValueError("Unknown route kind or execution mode")
        if not all(isinstance(row[k], str) and len(row[k]) <= 256 for k in ("label", "configured_status")):
            raise ValueError("Invalid route metadata")
        if not isinstance(row["capabilities"], list) or not all(isinstance(c, str) and len(c) <= 128 for c in row["capabilities"]):
            raise ValueError("Invalid capabilities")
    payload = {k: v for k, v in data.items() if k != "revision"}
    expected = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
    if data["revision"] != expected:
        raise ValueError("Manifest revision mismatch")
    return data


def synchronize(base_url, key, destination):
    base = urlsplit(base_url)
    if base.username or base.password or base.query or base.fragment or base.path not in ("", "/", "/v1", "/v1/"):
        raise ValueError("Invalid gateway base URL")
    if not base.hostname or not (base.scheme == "https" or (base.scheme == "http" and base.hostname in ("localhost", "127.0.0.1", "::1"))):
        raise ValueError("HTTPS required outside loopback")
    if not key and base.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError("Gateway key required")
    request = Request(f"{base.scheme}://{base.netloc}/v1/capabilities",
                      headers={"Authorization": "Bearer " + key, "X-Route-Hunter-Free-Only": "1"})
    with build_opener(NoRedirect()).open(request, timeout=15) as response:
        raw = response.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError("Manifest exceeds size limit")
    data = validate_manifest(json.loads(raw))
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=destination.parent, delete=False) as handle:
            tmp = Path(handle.name)
            json.dump(data, handle, indent=2)
            handle.write("\n")
        os.replace(tmp, destination)
    finally:
        if tmp is not None and tmp.exists():
            tmp.unlink()
    return data["revision"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("data/capabilities.json"))
    args = parser.parse_args()
    try:
        revision = synchronize(os.environ.get("FREE_ROUTE_HUNTER_BASE_URL", ""),
                               os.environ.get("FREE_ROUTE_HUNTER_API_KEY", ""), args.output)
        print("Synced capability revision:", revision)
    except (OSError, ValueError, TypeError):
        parser.exit(1, "Capability sync failed; previous cache not replaced.\n")


if __name__ == "__main__":
    main()
