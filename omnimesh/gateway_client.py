"""Local client for the authenticated OmniMesh Node gateway."""
from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from .config import MeshConfig
from .errors import PolicyError
from .models import Route
from .transport import HttpTransport, RequestSpec

OPERATIONS = {
    "health": ("GET", "/health"),
    "routes": ("GET", "/v1/routes"),
    "discover": ("POST", "/v1/discover"),
    "run": ("POST", "/v1/run"),
}


async def call_gateway(
    operation: str,
    payload: dict[str, Any] | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    source = dict(os.environ if env is None else env)
    config = MeshConfig.from_env(source)
    if config.quarantine_all or not config.allow_local_endpoints:
        raise PolicyError("GATEWAY_DISABLED")
    url = source.get("OMNIMESH_GATEWAY_URL", "http://127.0.0.1:8765")
    token = source.get("OMNIMESH_GATEWAY_TOKEN", "")
    try:
        parts = urlsplit(url)
        valid = (
            parts.scheme in ("http", "https")
            and parts.hostname in ("127.0.0.1", "::1")
            and parts.username is None
            and parts.password is None
            and parts.path in ("", "/")
            and not parts.query
            and not parts.fragment
            and (parts.port is None or 0 < parts.port < 65536)
        )
    except ValueError:
        valid = False
    if not valid:
        raise PolicyError("GATEWAY_ENDPOINT_DENIED")
    if not re.fullmatch(r"[!-~]{32,256}", token):
        raise PolicyError("GATEWAY_TOKEN_REQUIRED")
    if operation not in OPERATIONS:
        raise PolicyError("GATEWAY_UNKNOWN_OPERATION")
    method, path = OPERATIONS[operation]
    body = json.dumps(payload or {}).encode() if method == "POST" else b""
    if len(body) > 65536:
        raise PolicyError("GATEWAY_REQUEST_LIMIT")
    config.max_response_bytes = 2_097_152
    try:
        response = await HttpTransport(config).execute(
            Route("gateway", "ollama_local"),
            RequestSpec(method, f"{parts.scheme}://{parts.netloc}{path}",
                        {"authorization": "Bearer " + token, "content-type": "application/json"}, body),
            120_000,
        )
        result = json.loads(response.body.decode())
        if not isinstance(result, dict):
            raise ValueError("invalid result")
    except Exception as exc:
        raise PolicyError("GATEWAY_UNAVAILABLE") from exc
    return response.status, result
