"""Read-only, bounded provider inventory; never activates cloud routes."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from .config import MeshConfig
from .errors import PolicyError
from .models import Route
from .registry import RouteRegistry
from .transport import HttpTransport, RequestSpec, Transport

PROVIDERS = (
    ("openrouter", "https://openrouter.ai/api/v1/models", "OPENROUTER_API_KEY"),
    ("groq", "https://api.groq.com/openai/v1/models", "GROQ_API_KEY"),
    ("cerebras", "https://api.cerebras.ai/v1/models", "CEREBRAS_API_KEY"),
    ("mistral", "https://api.mistral.ai/v1/models", "MISTRAL_API_KEY"),
    ("ollama", "", ""),
)
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}\Z")
LOCAL_CHAT_ENV = "OMNIMESH_DISCOVERY_LOCAL_CHAT_URL"
CAP = 2_097_152


def local_origin(env: Mapping[str, str]) -> str:
    url = env.get("OMNIMESH_OLLAMA_URL") or "http://127.0.0.1:11434"
    parsed = urlsplit(url)
    if (
        parsed.scheme not in ("https", "http")
        or parsed.hostname not in ("127.0.0.1", "::1")
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise PolicyError("DISCOVERY_LOCAL_ENDPOINT_DENIED")
    if parsed.port is not None and not 0 < parsed.port < 65536:
        raise PolicyError("DISCOVERY_LOCAL_ENDPOINT_DENIED")
    return f"{parsed.scheme}://{parsed.netloc}"


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _zero(value: Any) -> bool:
    return (type(value) in (int, float) and value == 0) or (
        isinstance(value, str) and re.fullmatch(r"0(?:\.0+)?", value) is not None
    )


def _classify(provider: str, data: Any, secrets: tuple[str, ...]) -> list[dict[str, Any]]:
    if provider == "mistral" and isinstance(data, list):
        rows = data
    elif isinstance(data, dict):
        rows = data.get("models" if provider == "ollama" else "data")
    else:
        rows = None
    if not isinstance(rows, list) or len(rows) > 10_000:
        raise ValueError("invalid catalog")
    models: dict[str, dict[str, Any]] = {}
    duplicates = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        model = (row.get("name") or row.get("model")) if provider == "ollama" else row.get("id")
        if not isinstance(model, str) or not MODEL_ID.fullmatch(model):
            continue
        if any(secret in model for secret in secrets):
            continue
        if re.search(r"(?:sk-|ghp_|github_pat_|AIza)[A-Za-z0-9_-]{12,}", model):
            continue
        if model in models:
            duplicates.add(model)
            continue
        pricing = "unknown"
        chat = False
        if provider == "ollama":
            size = row.get("size")
            digest = row.get("digest")
            if (
                isinstance(digest, str)
                and re.fullmatch(r"[a-fA-F0-9]{64}", digest)
                and type(size) is int
                and size > 0
                and not row.get("remote_host")
                and not row.get("remote_model")
                and not re.search(r"(?:^|[:/-])cloud(?:$|[:/-])", model, re.I)
            ):
                pricing = "local"
        elif provider == "openrouter" and isinstance(row.get("pricing"), dict):
            prices = row["pricing"]
            a = row.get("architecture")
            if isinstance(a, dict):
                inputs, outputs = a.get("input_modalities"), a.get("output_modalities")
                chat = isinstance(inputs, list) and isinstance(outputs, list) and "text" in inputs and "text" in outputs
            pricing = "catalog_free" if (
                model.endswith(":free")
                and _zero(prices.get("prompt"))
                and _zero(prices.get("completion"))
                and all(_zero(value) for value in prices.values())
            ) else "not_confirmed_free"
        elif provider == "mistral":
            caps = row.get("capabilities")
            chat = isinstance(caps, dict) and caps.get("completion_chat") is True
        models[model] = {"id": model, "pricing": pricing, "chat_candidate": chat}
    return [models[k] for k in sorted(models) if k not in duplicates]


async def discover_providers(
    env: Mapping[str, str] | None = None,
    *,
    transport: Transport | None = None,
    local_only: bool = False,
) -> dict[str, Any]:
    source = dict(os.environ if env is None else env)
    config = MeshConfig.from_env(source)
    if config.quarantine_all:
        raise PolicyError("DISCOVERY_DISABLED")
    # Keep fixed hosts and pinned TLS, even if execution policy permits private HTTP.
    config.require_tls = True
    config.block_private_networks = True
    config.max_response_bytes = CAP
    client = transport or HttpTransport(config)
    secrets = tuple(v for k, v in source.items() if v and re.search(
        r"SECRET|TOKEN|PASSWORD|PASSPHRASE|API_KEY|PRIVATE_KEY|CREDENTIAL", k, re.I
    ))

    async def one(provider: str, url: str, key: str) -> dict[str, Any]:
        base: dict[str, Any] = {"provider": provider, "models": []}
        auth = source.get(key)
        local = provider == "ollama"
        if not local and provider != "openrouter" and not auth:
            return {**base, "status": "missing_credentials"}
        if auth and (len(auth) > 4096 or not re.fullmatch(r"[!-~]+", auth)):
            return {**base, "status": "invalid_credentials"}
        try:
            if local:
                if not config.allow_local_endpoints:
                    return {**base, "status": "catalog_unavailable"}
                url = local_origin(source) + "/api/tags"
            headers = {"accept": "application/json"}
            if auth and provider != "openrouter":
                headers["authorization"] = "Bearer " + auth
            route = Route(provider, "ollama_local" if local else "llm_api")
            response = await asyncio.wait_for(
                client.execute(route, RequestSpec("GET", url, headers), 8000), timeout=9
            )
            if response.status != 200:
                return {**base, "status": "http_error", "http_status": response.status}
            if len(response.body) > CAP:
                raise ValueError("catalog too large")
            data = json.loads(response.body.decode("utf-8"), object_pairs_hook=_unique_pairs)
            models = _classify(provider, data, secrets)
        except Exception:
            return {**base, "status": "catalog_unavailable"}
        return {**base, "status": "catalog_ok", "credentials_configured": bool(auth), "models": models}

    reports = await asyncio.gather(*(one(*p) for p in PROVIDERS if not local_only or p[0] == "ollama"))
    return {"providers": reports, "cloud_execution": "manual_approval_required", "inference_verified": False}


def add_local_routes(registry: RouteRegistry, report: dict[str, Any], config: MeshConfig) -> RouteRegistry:
    """Add only explicitly approved local models to a new in-memory registry."""
    permitted = {v.strip() for v in config.environment.get("OMNIMESH_DISCOVERY_LOCAL_MODELS", "").split(",") if v.strip()}
    if not permitted or config.quarantine_all or not config.allow_local_endpoints:
        return registry
    models = next((p["models"] for p in report["providers"] if p["provider"] == "ollama" and p["status"] == "catalog_ok"), [])
    if not models:
        return registry
    origin = local_origin(config.environment)
    if config.environment.get(LOCAL_CHAT_ENV) not in (None, origin + "/api/chat"):
        raise PolicyError("DISCOVERY_RESERVED_ENV_CONFLICT")
    routes = list(registry)
    ids = set(registry.ids())
    existing = {r.model for r in registry if r.kind == "ollama_local" and config.endpoint(r) == origin + "/api/chat"}
    for m in models:
        model = m["id"]
        if len(routes) >= 64:
            break
        if m["pricing"] != "local" or model not in permitted or model in existing:
            continue
        rid = "discovered-local-" + hashlib.sha256(model.encode()).hexdigest()[:16]
        if rid in ids:
            continue
        ids.add(rid)
        existing.add(model)
        routes.append(Route(rid, "ollama_local", LOCAL_CHAT_ENV, ("text", "generate", "summarize", "map"),
                            1, 30_000, "local", "trusted", 100, model))
    if len(routes) != len(registry):
        config.environment[LOCAL_CHAT_ENV] = origin + "/api/chat"
    return RouteRegistry(routes)
