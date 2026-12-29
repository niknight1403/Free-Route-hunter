"""Routen-Registry: Laden, Validieren, Auswaehlen."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from .errors import RouteConfigError
from .models import COST_TIERS, KINDS, TRUST_LEVELS, Route

REQUIRED_FIELDS = ("id", "kind")
HTTP_KINDS = frozenset({"llm_api", "ollama_remote", "ollama_local", "tool_runner", "gpu_worker"})


def _require(condition: bool, message: str, errors: list[str]) -> None:
    if not condition:
        errors.append(message)


def parse_route(raw: Mapping[str, Any], index: int = 0) -> Route:
    """Validiert ein einzelnes Routen-Objekt und liefert eine Route."""
    errors: list[str] = []
    label = raw.get("id", f"#{index}")

    for field_name in REQUIRED_FIELDS:
        _require(
            isinstance(raw.get(field_name), str) and bool(str(raw.get(field_name)).strip()),
            f"route {label}: field '{field_name}' is required and must be a non-empty string",
            errors,
        )

    kind = raw.get("kind")
    _require(kind in KINDS, f"route {label}: unknown kind {kind!r} (allowed: {', '.join(KINDS)})", errors)

    trust_level = raw.get("trust_level", "trusted")
    _require(
        trust_level in TRUST_LEVELS,
        f"route {label}: trust_level must be one of {TRUST_LEVELS}",
        errors,
    )

    cost_tier = raw.get("cost_tier", "free")
    _require(
        cost_tier in COST_TIERS,
        f"route {label}: cost_tier must be one of {COST_TIERS}",
        errors,
    )

    capabilities = raw.get("capabilities", [])
    _require(isinstance(capabilities, list), f"route {label}: capabilities must be a list", errors)
    if isinstance(capabilities, list):
        _require(
            all(isinstance(cap, str) and cap for cap in capabilities),
            f"route {label}: capabilities must be non-empty strings",
            errors,
        )

    max_concurrency = raw.get("max_concurrency", 1)
    _require(
        isinstance(max_concurrency, int) and not isinstance(max_concurrency, bool) and max_concurrency >= 1,
        f"route {label}: max_concurrency must be an integer >= 1",
        errors,
    )

    timeout_ms = raw.get("timeout_ms", 60_000)
    _require(
        isinstance(timeout_ms, int) and not isinstance(timeout_ms, bool) and timeout_ms >= 1,
        f"route {label}: timeout_ms must be an integer >= 1",
        errors,
    )

    priority = raw.get("priority", 100)
    _require(
        isinstance(priority, int) and not isinstance(priority, bool),
        f"route {label}: priority must be an integer",
        errors,
    )

    endpoint_env = raw.get("endpoint_env")
    _require(
        endpoint_env is None or (isinstance(endpoint_env, str) and endpoint_env),
        f"route {label}: endpoint_env must be a non-empty string",
        errors,
    )

    if kind in HTTP_KINDS and not endpoint_env:
        errors.append(f"route {label}: kind '{kind}' requires endpoint_env")

    command = raw.get("command", [])
    if kind == "mcp_stdio_or_http":
        if raw.get("transport") == "stdio":
            _require(
                isinstance(command, list) and bool(command),
                f"route {label}: mcp stdio route requires a non-empty 'command' list",
                errors,
            )
        elif not endpoint_env:
            errors.append(f"route {label}: mcp http route requires endpoint_env")

    allowed_tools = raw.get("allowed_tools", [])
    _require(isinstance(allowed_tools, list), f"route {label}: allowed_tools must be a list", errors)

    if errors:
        raise RouteConfigError("; ".join(errors))

    return Route(
        id=str(raw["id"]).strip(),
        kind=str(kind),
        endpoint_env=endpoint_env,
        capabilities=tuple(capabilities),
        max_concurrency=int(max_concurrency),
        timeout_ms=int(timeout_ms),
        cost_tier=str(cost_tier),
        trust_level=str(trust_level),
        priority=int(priority),
        model=raw.get("model"),
        api_key_env=raw.get("api_key_env"),
        transport=raw.get("transport"),
        command=tuple(str(part) for part in command),
        allowed_tools=tuple(str(tool) for tool in allowed_tools),
        notes=raw.get("notes"),
    )


class RouteRegistry:
    """Unveraenderliche, validierte Routen-Sammlung."""

    def __init__(self, routes: Iterable[Route]) -> None:
        ordered = sorted(routes, key=lambda route: (route.priority, route.id))
        seen: set[str] = set()
        for route in ordered:
            if route.id in seen:
                raise RouteConfigError(f"duplicate route id: {route.id}")
            seen.add(route.id)
        self._routes: tuple[Route, ...] = tuple(ordered)

    def __len__(self) -> int:
        return len(self._routes)

    def __iter__(self):
        return iter(self._routes)

    def __getitem__(self, route_id: str) -> Route:
        for route in self._routes:
            if route.id == route_id:
                return route
        raise KeyError(route_id)

    def get(self, route_id: str) -> Route | None:
        try:
            return self[route_id]
        except KeyError:
            return None

    def ids(self) -> list[str]:
        return [route.id for route in self._routes]

    def select(self, capability: str | None = None) -> list[Route]:
        return [route for route in self._routes if route.supports(capability)]

    @classmethod
    def from_list(cls, raw_routes: Iterable[Mapping[str, Any]]) -> RouteRegistry:
        if not isinstance(raw_routes, (list, tuple)):
            raise RouteConfigError("routes must be a JSON array")
        return cls(parse_route(raw, index) for index, raw in enumerate(raw_routes))

    @classmethod
    def from_dict(cls, document: Mapping[str, Any]) -> RouteRegistry:
        if isinstance(document, Mapping) and "routes" in document:
            return cls.from_list(document["routes"])  # type: ignore[arg-type]
        if isinstance(document, list):
            return cls.from_list(document)
        raise RouteConfigError("routes document must be a list or an object with 'routes'")

    @classmethod
    def load(cls, path: str | Path) -> RouteRegistry:
        file_path = Path(path)
        if not file_path.is_file():
            raise RouteConfigError(f"routes file not found: {file_path}")
        try:
            document = json.loads(file_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise RouteConfigError(f"invalid JSON in {file_path}: {exc}") from exc
        return cls.from_dict(document)

    def to_list(self) -> list[dict[str, Any]]:
        return [
            {
                "id": route.id,
                "kind": route.kind,
                "endpoint_env": route.endpoint_env,
                "capabilities": list(route.capabilities),
                "max_concurrency": route.max_concurrency,
                "timeout_ms": route.timeout_ms,
                "cost_tier": route.cost_tier,
                "trust_level": route.trust_level,
                "priority": route.priority,
                "model": route.model,
                "api_key_env": route.api_key_env,
                "transport": route.transport,
                "command": list(route.command),
                "allowed_tools": list(route.allowed_tools),
            }
            for route in self._routes
        ]
