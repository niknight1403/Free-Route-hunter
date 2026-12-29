"""Asynchroner Health-Prober mit Rate-Limit- und Auth-Erkennung."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import Any

from .circuit import CircuitBreaker
from .config import MeshConfig
from .errors import PolicyError, TransportError
from .models import Route
from .registry import RouteRegistry
from .transport import HttpTransport, RequestSpec, Transport


@dataclass(slots=True)
class HealthResult:
    route_id: str
    ok: bool
    status: int | None = None
    latency_ms: float = 0.0
    error: str | None = None
    note: str | None = None
    retry_after_s: float | None = None
    checked_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "route_id": self.route_id,
            "ok": self.ok,
            "status": self.status,
            "latency_ms": round(self.latency_ms, 3),
            "error": self.error,
            "note": self.note,
            "retry_after_s": self.retry_after_s,
            "checked_at": round(self.checked_at, 3),
        }


class HealthProber:
    """Prueft Erreichbarkeit, Auth und Rate-Limit-Lage aller Routen parallel."""

    def __init__(
        self,
        registry: RouteRegistry,
        config: MeshConfig | None = None,
        transport: Transport | None = None,
        *,
        breaker: CircuitBreaker | None = None,
        max_concurrency: int = 8,
        probe_timeout_ms: int = 10_000,
    ) -> None:
        self.registry = registry
        self.config = config or MeshConfig()
        self.transport = transport or HttpTransport(self.config)
        self.breaker = breaker or CircuitBreaker()
        self.max_concurrency = max(1, max_concurrency)
        self.probe_timeout_ms = probe_timeout_ms
        self.results: dict[str, HealthResult] = {}

    def _spec(self, route: Route) -> RequestSpec:
        headers = {"accept": "application/json", "user-agent": "omnimesh-health/0.1"}
        api_key = self.config.secret(route.api_key_env)
        if api_key:
            headers["authorization"] = f"Bearer {api_key}"
        if route.kind == "mcp_stdio_or_http":
            body = json.dumps(
                {"jsonrpc": "2.0", "id": "health", "method": "tools/list", "params": {}},
                ensure_ascii=False,
            ).encode("utf-8")
            url = self.config.endpoint(route) or f"stdio://{route.id}"
            return RequestSpec("POST", url, headers, body)
        endpoint = self.config.endpoint(route)
        if not endpoint:
            raise PolicyError(
                f"route '{route.id}': endpoint env '{route.endpoint_env}' is not set"
            )
        return RequestSpec("GET", endpoint, headers, b"")

    async def probe(self, route: Route) -> HealthResult:
        try:
            spec = self._spec(route)
        except PolicyError as exc:
            return HealthResult(route.id, False, error=f"config: {exc}")
        timeout_ms = min(route.timeout_ms, self.probe_timeout_ms)
        started = time.perf_counter()
        try:
            raw = await self.transport.execute(route, spec, timeout_ms)
        except TransportError as exc:
            self.breaker.record_failure(route.id)
            return HealthResult(
                route.id,
                False,
                latency_ms=(time.perf_counter() - started) * 1000.0,
                error=f"transport: {exc}",
            )

        latency_ms = raw.latency_ms or (time.perf_counter() - started) * 1000.0
        status = raw.status
        if 200 <= status < 300:
            self.breaker.record_success(route.id)
            return HealthResult(route.id, True, status, latency_ms)
        if status == 405:
            self.breaker.record_success(route.id)
            return HealthResult(
                route.id, True, status, latency_ms, note="reachable_method_not_allowed"
            )
        if status in (401, 403):
            self.breaker.record_failure(route.id)
            return HealthResult(route.id, False, status, latency_ms, error="auth_error")
        if status == 429:
            retry_after = None
            for key, value in raw.headers.items():
                if key.lower() == "retry-after":
                    try:
                        retry_after = float(value)
                    except (TypeError, ValueError):
                        retry_after = None
            return HealthResult(
                route.id, False, status, latency_ms, error="rate_limited", retry_after_s=retry_after
            )
        self.breaker.record_failure(route.id)
        return HealthResult(route.id, False, status, latency_ms, error=f"http_{status}")

    async def probe_all(self) -> dict[str, HealthResult]:
        semaphore = asyncio.Semaphore(self.max_concurrency)

        async def _guarded(route: Route) -> HealthResult:
            async with semaphore:
                return await self.probe(route)

        results = await asyncio.gather(*(_guarded(route) for route in self.registry))
        self.results = {result.route_id: result for result in results}
        return self.results
