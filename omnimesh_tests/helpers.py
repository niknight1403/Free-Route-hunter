"""Gemeinsame Test-Helfer: deterministische Routen, Config, Transport."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any, TypeVar

from omnimesh.config import MeshConfig
from omnimesh.registry import RouteRegistry

T = TypeVar("T")


def run(coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


def make_route(route_id: str, **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": route_id,
        "kind": "llm_api",
        "endpoint_env": f"{route_id.upper().replace('-', '_').replace('.', '_')}_URL",
        "capabilities": ["generate"],
        "max_concurrency": 1,
        "timeout_ms": 5_000,
        "cost_tier": "free",
        "trust_level": "trusted",
        "priority": 10,
    }
    base.update(overrides)
    return base


def make_registry(*routes: dict[str, Any]) -> RouteRegistry:
    return RouteRegistry.from_list(list(routes))


def make_env(registry: RouteRegistry) -> dict[str, str]:
    return {
        route.endpoint_env: f"https://{route.id}.example.com/v1/chat"
        for route in registry
        if route.endpoint_env
    }


def make_config(registry: RouteRegistry, **overrides: Any) -> MeshConfig:
    params: dict[str, Any] = {
        "environment": make_env(registry),
        "max_retries": 0,
        "max_parallel": 8,
        "max_response_bytes": 128_000,
        "max_chunk_chars": 1_000,
        "chunk_overlap_chars": 0,
    }
    params.update(overrides)
    return MeshConfig(**params)


class FakeClock:
    """Deterministische Uhr fuer Circuit- und Retry-Tests."""

    def __init__(self, start: float = 1_000.0) -> None:
        self.t = start

    def now(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        self.t += seconds

    def advance(self, seconds: float) -> None:
        self.t += seconds
