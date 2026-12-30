"""Routen-Registry: Laden, Validieren, Auswaehlen."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from .errors import RouteConfigError
from .models import COST_TIERS, KINDS, TRUST_LEVELS, Route

REQUIRED_FIELDS = (
    "id",
    "kind",
    "capabilities",
    "max_concurrency",
    "timeout_ms",
    "cost_tier",
    "trust_level",
)
HTTP_KINDS = frozenset({"llm_api", "ollama_remote", "ollama_local", "tool_runner", "gpu_worker"})
TOOL_KINDS = frozenset({"mcp_stdio_or_http", "tool_runner"})
ROUTE_FIELDS = frozenset(
    {
        "id",
        "kind",
        "endpoint_env",
        "api_key_env",
        "capabilities",
        "max_concurrency",
        "timeout_ms",
        "cost_tier",
        "trust_level",
        "priority",
        "model",
        "transport",
        "command",
        "allowed_tools",
        "read_only_tools",
        "notes",
    }
)
SUPPORTED_SCHEMA_KEYWORDS = frozenset(
    {
        "$schema",
        "$id",
        "$defs",
        "$ref",
        "title",
        "description",
        "type",
        "required",
        "additionalProperties",
        "properties",
        "enum",
        "const",
        "minLength",
        "maxLength",
        "pattern",
        "minimum",
        "maximum",
        "minItems",
        "maxItems",
        "uniqueItems",
        "items",
        "allOf",
        "if",
        "then",
    }
)


def _require(condition: bool, message: str, errors: list[str]) -> None:
    if not condition:
        errors.append(message)


def _schema_target(root: Mapping[str, Any], ref: str) -> Mapping[str, Any]:
    if not ref.startswith("#/"):
        raise RouteConfigError(f"unsupported external JSON Schema reference: {ref}")
    target: Any = root
    for part in ref[2:].split("/"):
        key = part.replace("~1", "/").replace("~0", "~")
        if not isinstance(target, Mapping) or key not in target:
            raise RouteConfigError(f"invalid JSON Schema reference: {ref}")
        target = target[key]
    if not isinstance(target, Mapping):
        raise RouteConfigError(f"invalid JSON Schema reference target: {ref}")
    return target


def _schema_errors(
    value: Any,
    schema: Mapping[str, Any],
    root: Mapping[str, Any],
    path: str = "$",
) -> list[str]:
    """Validiert die im gebuendelten Routes-Schema verwendeten JSON-Schema-Keywords."""
    unsupported = set(schema) - SUPPORTED_SCHEMA_KEYWORDS
    if unsupported:
        raise RouteConfigError(f"unsupported JSON Schema keywords at {path}: {sorted(unsupported)}")
    if "$ref" in schema:
        return _schema_errors(value, _schema_target(root, str(schema["$ref"])), root, path)

    errors: list[str] = []
    expected = schema.get("type")
    if expected is not None and expected not in {"object", "array", "string", "integer"}:
        raise RouteConfigError(f"unsupported JSON Schema type at {path}: {expected!r}")
    type_ok = True
    if expected == "object":
        type_ok = isinstance(value, Mapping)
    elif expected == "array":
        type_ok = isinstance(value, list)
    elif expected == "string":
        type_ok = isinstance(value, str)
    elif expected == "integer":
        type_ok = isinstance(value, int) and not isinstance(value, bool)
    if expected is not None and not type_ok:
        return [f"{path}: expected {expected}"]

    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: value is not one of {schema['enum']}")
    if "const" in schema and value != schema["const"]:
        errors.append(f"{path}: value must be {schema['const']!r}")

    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            errors.append(f"{path}: string is shorter than minLength")
        if len(value) > schema.get("maxLength", len(value)):
            errors.append(f"{path}: string exceeds maxLength")
        pattern = schema.get("pattern")
        if pattern is not None and re.search(str(pattern), value) is None:
            errors.append(f"{path}: string does not match pattern {pattern!r}")

    if isinstance(value, int) and not isinstance(value, bool):
        if value < schema.get("minimum", value):
            errors.append(f"{path}: value is below minimum")
        if value > schema.get("maximum", value):
            errors.append(f"{path}: value exceeds maximum")

    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            errors.append(f"{path}: array has fewer than minItems")
        if len(value) > schema.get("maxItems", len(value)):
            errors.append(f"{path}: array exceeds maxItems")
        if schema.get("uniqueItems") and len(value) != len(
            {json.dumps(item, sort_keys=True, separators=(",", ":")) for item in value}
        ):
            errors.append(f"{path}: array items must be unique")
        item_schema = schema.get("items")
        if isinstance(item_schema, Mapping):
            for index, item in enumerate(value):
                errors.extend(_schema_errors(item, item_schema, root, f"{path}[{index}]"))

    if isinstance(value, Mapping):
        for field_name in schema.get("required", []):
            if field_name not in value:
                errors.append(f"{path}: missing required field {field_name!r}")
        properties = schema.get("properties", {})
        if isinstance(properties, Mapping):
            for field_name, field_schema in properties.items():
                if field_name in value and isinstance(field_schema, Mapping):
                    errors.extend(
                        _schema_errors(value[field_name], field_schema, root, f"{path}.{field_name}")
                    )
            if schema.get("additionalProperties") is False:
                for field_name in value:
                    if field_name not in properties:
                        errors.append(f"{path}: unknown field {field_name!r}")

    for subschema in schema.get("allOf", []):
        errors.extend(_schema_errors(value, subschema, root, path))

    condition = schema.get("if")
    consequence = schema.get("then")
    if (
        isinstance(condition, Mapping)
        and isinstance(consequence, Mapping)
        and not _schema_errors(value, condition, root, path)
    ):
        errors.extend(_schema_errors(value, consequence, root, path))

    return errors


def parse_route(raw: Mapping[str, Any], index: int = 0) -> Route:
    """Validiert ein einzelnes Routen-Objekt und liefert eine Route."""
    if not isinstance(raw, Mapping):
        raise RouteConfigError(f"route #{index}: route must be an object")
    errors: list[str] = []
    label = raw.get("id", f"#{index}")

    unknown_fields = set(raw) - ROUTE_FIELDS
    if unknown_fields:
        errors.append(f"route {label}: unknown fields {sorted(unknown_fields)}")

    for field_name in REQUIRED_FIELDS:
        _require(
            isinstance(raw.get(field_name), str)
            and bool(str(raw.get(field_name)).strip())
            if field_name in {"id", "kind", "cost_tier", "trust_level"}
            else field_name in raw,
            f"route {label}: field '{field_name}' is required",
            errors,
        )

    route_id = raw.get("id")
    _require(
        isinstance(route_id, str)
        and len(route_id) <= 64
        and re.fullmatch(r"[a-z0-9][a-z0-9._-]*", route_id) is not None,
        f"route {label}: id must match ^[a-z0-9][a-z0-9._-]*$ and be at most 64 characters",
        errors,
    )

    kind = raw.get("kind")
    _require(isinstance(kind, str) and kind in KINDS, f"route {label}: unknown kind {kind!r} (allowed: {', '.join(KINDS)})", errors)

    trust_level = raw.get("trust_level")
    _require(
        isinstance(trust_level, str) and trust_level in TRUST_LEVELS,
        f"route {label}: trust_level must be explicitly set to one of {TRUST_LEVELS}",
        errors,
    )

    cost_tier = raw.get("cost_tier")
    _require(
        isinstance(cost_tier, str) and cost_tier in COST_TIERS,
        f"route {label}: cost_tier must be one of {COST_TIERS}",
        errors,
    )

    capabilities = raw.get("capabilities", [])
    _require(
        isinstance(capabilities, list)
        and all(isinstance(cap, str) and 0 < len(cap) <= 32 for cap in capabilities)
        and len(set(capabilities)) == len(capabilities),
        f"route {label}: capabilities must be unique non-empty strings of at most 32 characters",
        errors,
    )

    max_concurrency = raw.get("max_concurrency", 1)
    _require(
        isinstance(max_concurrency, int)
        and not isinstance(max_concurrency, bool)
        and 1 <= max_concurrency <= 64,
        f"route {label}: max_concurrency must be an integer from 1 to 64",
        errors,
    )

    timeout_ms = raw.get("timeout_ms", 60_000)
    _require(
        isinstance(timeout_ms, int)
        and not isinstance(timeout_ms, bool)
        and 100 <= timeout_ms <= 600_000,
        f"route {label}: timeout_ms must be an integer from 100 to 600000",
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
        endpoint_env is None
        or (
            isinstance(endpoint_env, str)
            and re.fullmatch(r"[A-Z][A-Z0-9_]*", endpoint_env) is not None
        ),
        f"route {label}: endpoint_env must be a non-empty environment variable name",
        errors,
    )

    api_key_env = raw.get("api_key_env")
    _require(
        api_key_env is None
        or (
            isinstance(api_key_env, str)
            and re.fullmatch(r"[A-Z][A-Z0-9_]*", api_key_env) is not None
        ),
        f"route {label}: api_key_env must be an environment variable name",
        errors,
    )

    if isinstance(kind, str) and kind in HTTP_KINDS and not endpoint_env:
        errors.append(f"route {label}: kind '{kind}' requires endpoint_env")

    command = raw.get("command", [])
    transport = raw.get("transport")
    if transport is not None and transport not in ("http", "stdio"):
        errors.append(f"route {label}: transport must be 'http' or 'stdio'")
    if isinstance(kind, str) and kind == "mcp_stdio_or_http":
        if transport == "stdio":
            _require(
                isinstance(command, list)
                and bool(command)
                and all(isinstance(part, str) and part for part in command),
                f"route {label}: mcp stdio route requires a non-empty 'command' list",
                errors,
            )
        elif not endpoint_env:
            errors.append(f"route {label}: mcp http route requires endpoint_env")

    allowed_tools = raw.get("allowed_tools", [])
    _require(
        isinstance(allowed_tools, list)
        and all(isinstance(tool, str) and 0 < len(tool) <= 256 for tool in allowed_tools)
        and len(set(allowed_tools)) == len(allowed_tools),
        f"route {label}: allowed_tools must be a list of unique non-empty strings",
        errors,
    )
    is_tool_route = (isinstance(kind, str) and kind in TOOL_KINDS) or (
        isinstance(capabilities, list) and "tool" in capabilities
    )
    if is_tool_route and isinstance(allowed_tools, list):
        _require(
            bool(allowed_tools),
            f"route {label}: tool routes require a non-empty allowed_tools list",
            errors,
        )

    read_only_tools = raw.get("read_only_tools", [])
    _require(
        isinstance(read_only_tools, list)
        and all(isinstance(tool, str) and 0 < len(tool) <= 256 for tool in read_only_tools)
        and len(set(read_only_tools)) == len(read_only_tools),
        f"route {label}: read_only_tools must be a list of unique non-empty strings",
        errors,
    )
    if (
        isinstance(read_only_tools, list)
        and all(isinstance(tool, str) for tool in read_only_tools)
        and isinstance(allowed_tools, list)
        and all(isinstance(tool, str) for tool in allowed_tools)
    ):
        _require(
            set(read_only_tools).issubset(allowed_tools),
            f"route {label}: read_only_tools must be a subset of allowed_tools",
            errors,
        )

    model = raw.get("model")
    _require(
        model is None or (isinstance(model, str) and len(model) <= 120),
        f"route {label}: model must be a string of at most 120 characters",
        errors,
    )
    notes = raw.get("notes")
    _require(
        notes is None or (isinstance(notes, str) and len(notes) <= 280),
        f"route {label}: notes must be a string of at most 280 characters",
        errors,
    )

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
        model=model,
        api_key_env=api_key_env,
        transport=transport,
        command=tuple(command),
        allowed_tools=tuple(allowed_tools),
        read_only_tools=tuple(read_only_tools),
        notes=notes,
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
        except OSError as exc:
            raise RouteConfigError(f"cannot read routes file {file_path}: {exc}") from exc

        schema_path = Path(__file__).with_name("routes.schema.json")
        try:
            schema = json.loads(schema_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RouteConfigError(f"cannot load routes schema {schema_path}: {exc}") from exc
        if not isinstance(schema, Mapping):
            raise RouteConfigError(f"invalid routes schema {schema_path}: expected an object")
        errors = _schema_errors(document, schema, schema)
        if errors:
            details = "; ".join(errors[:8])
            raise RouteConfigError(f"routes file violates schema: {details}")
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
                "read_only_tools": list(route.read_only_tools),
            }
            for route in self._routes
        ]
