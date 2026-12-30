"""Laufzeit-Politik des Meshes, vollstaendig aus Env ableitbar."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field

from .errors import PolicyError
from .models import TRUST_LEVELS, Route

TRUTHY = {"1", "true", "yes", "on", "ja"}


def _flag(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in TRUTHY


def _int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


@dataclass(slots=True)
class MeshConfig:
    """Sicherheits- und Ausfuehrungsgrenzen.

    Default-Deny: untrusted Runner sind aus, private Netze und lokale Endpoints sind
    gesperrt, Klartext-HTTP ist aus und HTTP-Ziele brauchen eine Host-Allowlist.
    """

    allow_untrusted_runners: bool = False
    quarantine_all: bool = False
    allow_credit_routes: bool = False
    max_parallel: int = 8
    default_timeout_ms: int = 60_000
    max_outbound_bytes: int = 64_000
    max_response_bytes: int = 128_000
    block_private_networks: bool = True
    require_tls: bool = True
    allowed_hosts: tuple[str, ...] = ()
    max_retries: int = 1
    retry_backoff_ms: int = 50
    allow_local_endpoints: bool = False
    allow_missing_endpoints: bool = False
    max_chunk_chars: int = 2_000
    chunk_overlap_chars: int = 80
    environment: dict[str, str] = field(default_factory=dict, repr=False)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> MeshConfig:
        source = dict(os.environ if env is None else env)
        hosts = tuple(
            h.strip().lower()
            for h in source.get("OMNIMESH_ALLOWED_HOSTS", "").split(",")
            if h.strip()
        )
        return cls(
            allow_untrusted_runners=_flag(source, "ALLOW_UNTRUSTED_RUNNERS", False),
            quarantine_all=_flag(source, "MESH_QUARANTINE_ALL", False),
            allow_credit_routes=_flag(source, "ALLOW_CREDIT_ROUTES", False),
            max_parallel=_int(source, "OMNIMESH_MAX_PARALLEL", 8),
            default_timeout_ms=_int(source, "OMNIMESH_TIMEOUT_MS", 60_000),
            max_outbound_bytes=_int(source, "OMNIMESH_MAX_OUTBOUND_BYTES", 64_000),
            max_response_bytes=_int(source, "OMNIMESH_MAX_RESPONSE_BYTES", 128_000),
            block_private_networks=_flag(source, "OMNIMESH_BLOCK_PRIVATE_NETS", True),
            require_tls=_flag(source, "OMNIMESH_REQUIRE_TLS", True),
            allowed_hosts=hosts,
            max_retries=_int(source, "OMNIMESH_MAX_RETRIES", 1),
            retry_backoff_ms=_int(source, "OMNIMESH_RETRY_BACKOFF_MS", 50),
            allow_local_endpoints=_flag(source, "OMNIMESH_ALLOW_LOCAL_ENDPOINTS", False),
            allow_missing_endpoints=_flag(source, "OMNIMESH_ALLOW_MISSING_ENDPOINTS", False),
            max_chunk_chars=_int(source, "OMNIMESH_CHUNK_CHARS", 2_000),
            chunk_overlap_chars=_int(source, "OMNIMESH_CHUNK_OVERLAP", 80),
            environment=source,
        )

    def secret(self, env_name: str | None) -> str | None:
        """Liest ein Secret aus der Umgebung. Nie loggen, nie serialisieren."""
        if not env_name:
            return None
        value = self.environment.get(env_name)
        return value or None

    def endpoint(self, route: Route) -> str | None:
        return self.secret(route.endpoint_env)

    def assert_route_allowed(self, route: Route) -> None:
        """Zentrale Trust-Gate-Pruefung, Default-Deny."""
        if route.trust_level not in TRUST_LEVELS:
            raise PolicyError(
                f"Route '{route.id}' has an unknown trust_level; route is denied."
            )
        if self.quarantine_all:
            raise PolicyError(
                f"Globaler Kill-Switch MESH_QUARANTINE_ALL aktiv, Route '{route.id}' gesperrt."
            )
        if route.cost_tier == "credits" and not self.allow_credit_routes:
            raise PolicyError("Credit route requires ALLOW_CREDIT_ROUTES=true")
        if route.is_quarantined_trust and not self.allow_untrusted_runners:
            raise PolicyError(
                f"Route '{route.id}' ist untrusted_quarantine. Opt-in fehlt "
                "(ALLOW_UNTRUSTED_RUNNERS=false)."
            )

    def assert_capability_allowed(self, route: Route, capability: str | None) -> None:
        """Untrusted Runner duerfen keine schreibenden oder mutierenden Aufgaben bekommen."""
        if route.is_trusted or capability is None:
            return
        if capability in WRITE_CAPABILITIES:
            raise PolicyError(
                f"Route '{route.id}' ist untrusted und darf Capability '{capability}' "
                "nicht ausfuehren (nur lesende, isolierte Teilaufgaben)."
            )


WRITE_CAPABILITIES: frozenset[str] = frozenset(
    {
        "write",
        "commit",
        "deploy",
        "mutate",
        "shell",
        "auth",
        "secrets",
        "git_push",
        "tool_write",
    }
)
