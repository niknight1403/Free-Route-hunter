"""Datenmodelle fuer Routen, Requests und Ergebnisse."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

KINDS: tuple[str, ...] = (
    "llm_api",
    "ollama_remote",
    "ollama_local",
    "mcp_stdio_or_http",
    "tool_runner",
    "gpu_worker",
)
COST_TIERS: tuple[str, ...] = ("free", "credits", "local")
TRUST_LEVELS: tuple[str, ...] = ("trusted", "untrusted_quarantine")
MODES: tuple[str, ...] = (
    "cascade",
    "fan_out_map_reduce",
    "ensemble_verify",
    "tool_mcp_mesh",
)


@dataclass(frozen=True, slots=True)
class Route:
    """Eine einzelne Route aus der Registry."""

    id: str
    kind: str
    endpoint_env: str | None = None
    capabilities: tuple[str, ...] = ()
    max_concurrency: int = 1
    timeout_ms: int = 60_000
    cost_tier: str = "free"
    trust_level: str = "untrusted_quarantine"
    priority: int = 100
    model: str | None = None
    api_key_env: str | None = None
    transport: str | None = None
    command: tuple[str, ...] = ()
    allowed_tools: tuple[str, ...] = ()
    read_only_tools: tuple[str, ...] = ()
    notes: str | None = None

    @property
    def is_trusted(self) -> bool:
        return self.trust_level == "trusted"

    @property
    def is_quarantined_trust(self) -> bool:
        return not self.is_trusted

    def supports(self, capability: str | None) -> bool:
        if capability is None:
            return True
        return capability in self.capabilities


@dataclass(slots=True)
class MeshRequest:
    """Ein logischer Auftrag an das Mesh."""

    task_id: str
    prompt: str = ""
    capability: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    max_tokens: int = 512
    chunk_index: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)

    def derive(self, **changes: Any) -> MeshRequest:
        data = {
            "task_id": self.task_id,
            "prompt": self.prompt,
            "capability": self.capability,
            "payload": dict(self.payload),
            "max_tokens": self.max_tokens,
            "chunk_index": self.chunk_index,
            "metadata": dict(self.metadata),
        }
        data.update(changes)
        return MeshRequest(**data)


@dataclass(slots=True)
class RawResponse:
    """Rohantwort eines Transports, vor jeder Sanitisierung."""

    status: int
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""
    latency_ms: float = 0.0
    url: str = ""

    def header(self, name: str) -> str | None:
        lowered = name.lower()
        for key, value in self.headers.items():
            if key.lower() == lowered:
                return value
        return None


@dataclass(slots=True)
class MeshResponse:
    """Validierte Antwort einer Route."""

    route_id: str
    status: int
    text: str
    data: dict[str, Any] | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: float = 0.0
    trust_level: str = "trusted"
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300


@dataclass(slots=True)
class Attempt:
    """Ein einzelner Zustellversuch, fuer Audit und Telemetrie."""

    route_id: str
    status: int | None
    ok: bool
    error: str | None = None
    latency_ms: float = 0.0
    retries: int = 0
    trust_level: str = "trusted"


@dataclass(slots=True)
class MeshResult:
    """Ergebnis eines Bundles."""

    task_id: str
    mode: str
    ok: bool
    output: str = ""
    data: dict[str, Any] | None = None
    route_ids: list[str] = field(default_factory=list)
    attempts: list[Attempt] = field(default_factory=list)
    verifier: dict[str, Any] | None = None
    warnings: list[str] = field(default_factory=list)
    dry_run: bool = False
    plan: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "mode": self.mode,
            "ok": self.ok,
            "output": self.output,
            "data": self.data,
            "route_ids": self.route_ids,
            "attempts": [
                {
                    "route_id": a.route_id,
                    "status": a.status,
                    "ok": a.ok,
                    "error": a.error,
                    "latency_ms": round(a.latency_ms, 3),
                    "retries": a.retries,
                    "trust_level": a.trust_level,
                }
                for a in self.attempts
            ],
            "verifier": self.verifier,
            "warnings": self.warnings,
            "dry_run": self.dry_run,
            "plan": self.plan,
            "error": self.error,
        }
