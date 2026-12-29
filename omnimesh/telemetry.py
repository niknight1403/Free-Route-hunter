"""Strukturierte Telemetrie und Audit-Log, immer redigiert."""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from typing import Any

from .models import Attempt, Route
from .scoring import RouteStats


@dataclass(slots=True)
class AuditEntry:
    route_id: str
    trust_level: str
    payload_sha256: str
    status: int | None
    latency_ms: float
    ok: bool
    verifier: str | None = None
    error: str | None = None
    ts: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "event": "mesh.audit",
            "ts": round(self.ts, 3),
            "route_id": self.route_id,
            "trust_level": self.trust_level,
            "payload_sha256": self.payload_sha256,
            "status": self.status,
            "latency_ms": round(self.latency_ms, 3),
            "ok": self.ok,
            "verifier": self.verifier,
            "error": self.error,
        }


class Telemetry:
    """Sammelt Metriken und Audit-Eintraege. Enthaelt nie Rohtexte oder Secrets."""

    def __init__(self) -> None:
        self.stats: dict[str, RouteStats] = {}
        self.audit_entries: list[AuditEntry] = []
        self.events: list[dict[str, Any]] = []

    def stats_for(self, route_id: str) -> RouteStats:
        return self.stats.setdefault(route_id, RouteStats())

    def observe_attempt(self, attempt: Attempt, *, tokens_in: int = 0, tokens_out: int = 0) -> None:
        self.stats_for(attempt.route_id).observe(
            ok=attempt.ok,
            latency_ms=attempt.latency_ms,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
        )

    def audit(
        self,
        route: Route,
        *,
        payload: bytes,
        status: int | None,
        latency_ms: float,
        ok: bool,
        verifier: str | None = None,
        error: str | None = None,
    ) -> AuditEntry:
        entry = AuditEntry(
            route_id=route.id,
            trust_level=route.trust_level,
            payload_sha256=hashlib.sha256(payload).hexdigest(),
            status=status,
            latency_ms=latency_ms,
            ok=ok,
            verifier=verifier,
            error=error,
        )
        self.audit_entries.append(entry)
        return entry

    def event(self, name: str, **fields: Any) -> None:
        self.events.append({"event": name, "ts": round(time.time(), 3), **fields})

    def metrics(self) -> dict[str, Any]:
        routes: dict[str, Any] = {}
        for route_id, stats in sorted(self.stats.items()):
            routes[route_id] = {
                "calls": stats.calls,
                "successes": stats.successes,
                "failures": stats.failures,
                "timeouts": stats.timeouts,
                "violations": stats.violations,
                "tokens_in": stats.tokens_in,
                "tokens_out": stats.tokens_out,
                "latency_ema_ms": None
                if stats.latency_ema_ms is None
                else round(stats.latency_ema_ms, 3),
                "reliability": round(stats.reliability, 4),
            }
        return {
            "routes": routes,
            "totals": {
                "calls": sum(s.calls for s in self.stats.values()),
                "tokens_in": sum(s.tokens_in for s in self.stats.values()),
                "tokens_out": sum(s.tokens_out for s in self.stats.values()),
            },
        }

    def jsonl(self) -> str:
        lines = [json.dumps(entry.to_dict(), ensure_ascii=False) for entry in self.audit_entries]
        lines.extend(json.dumps(event, ensure_ascii=False) for event in self.events)
        return "\n".join(lines)

    def reset(self) -> None:
        self.stats.clear()
        self.audit_entries.clear()
        self.events.clear()
