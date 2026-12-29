"""Transporte: gepinntes HTTP(S), Scripted-Fixtures, MCP-stdio."""

from __future__ import annotations

import asyncio
import http.client
import json
import socket
import ssl
import time
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from .config import MeshConfig
from .errors import TransportError
from .models import RawResponse, Route
from .netguard import Resolver, assert_safe_url


@dataclass(slots=True)
class RequestSpec:
    method: str
    url: str
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""

    def json_body(self) -> dict[str, Any]:
        return json.loads(self.body.decode("utf-8") or "{}")


@runtime_checkable
class Transport(Protocol):
    async def execute(self, route: Route, spec: RequestSpec, timeout_ms: int) -> RawResponse:
        ...


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS-Verbindung auf eine vorab gepruefte IP, SNI bleibt der Hostname.

    Damit greift der SSRF-/DNS-Rebinding-Schutz auch zwischen Aufloesung und Verbindung.
    """

    def __init__(self, host: str, port: int, *, pinned_ip: str, context: ssl.SSLContext, timeout: float):
        super().__init__(host, port, timeout=timeout, context=context)
        self._pinned_ip = pinned_ip

    def connect(self) -> None:  # pragma: no cover - Netzwerk
        self.sock = socket.create_connection((self._pinned_ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(self.sock, server_hostname=self.host)


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host: str, port: int, *, pinned_ip: str, timeout: float):
        super().__init__(host, port, timeout=timeout)
        self._pinned_ip = pinned_ip

    def connect(self) -> None:  # pragma: no cover - Netzwerk
        self.sock = socket.create_connection((self._pinned_ip, self.port), self.timeout)


class HttpTransport:
    """HTTP(S)-Transport mit TLS-Pruefung, IP-Pinning, Body-Cap und harten Timeouts."""

    def __init__(
        self,
        config: MeshConfig | None = None,
        *,
        resolver: Resolver | None = None,
        ssl_context: ssl.SSLContext | None = None,
    ) -> None:
        self.config = config or MeshConfig()
        self.resolver = resolver
        self.ssl_context = ssl_context or ssl.create_default_context()
        self.ssl_context.check_hostname = True
        self.ssl_context.verify_mode = ssl.CERT_REQUIRED

    async def execute(self, route: Route, spec: RequestSpec, timeout_ms: int) -> RawResponse:
        local_route = route.kind == "ollama_local" and self.config.allow_local_endpoints
        target = assert_safe_url(
            spec.url,
            allowed_hosts=self.config.allowed_hosts,
            require_tls=self.config.require_tls and not local_route,
            block_private=self.config.block_private_networks and not local_route,
            resolver=self.resolver,
        )
        return await asyncio.to_thread(self._execute_sync, target, spec, timeout_ms)

    def _execute_sync(self, target, spec: RequestSpec, timeout_ms: int) -> RawResponse:
        timeout_s = max(0.001, timeout_ms / 1000.0)
        if target.scheme == "https":
            connection: http.client.HTTPConnection = _PinnedHTTPSConnection(
                target.host,
                target.port,
                pinned_ip=target.ip,
                context=self.ssl_context,
                timeout=timeout_s,
            )
        else:
            connection = _PinnedHTTPConnection(
                target.host, target.port, pinned_ip=target.ip, timeout=timeout_s
            )

        headers = {"Host": target.host, **spec.headers}
        started = time.perf_counter()
        try:
            connection.request(spec.method, target.path, body=spec.body or None, headers=headers)
            response = connection.getresponse()
            declared = response.getheader("Content-Length")
            if declared is not None:
                try:
                    if int(declared) > self.config.max_response_bytes:
                        raise TransportError(
                            f"declared response size {declared} exceeds cap "
                            f"{self.config.max_response_bytes}"
                        )
                except ValueError:
                    pass
            body = response.read(self.config.max_response_bytes + 1)
            if len(body) > self.config.max_response_bytes:
                raise TransportError(
                    f"response body exceeds cap {self.config.max_response_bytes} bytes"
                )
            latency_ms = (time.perf_counter() - started) * 1000.0
            return RawResponse(
                status=response.status,
                headers=dict(response.getheaders()),
                body=body,
                latency_ms=latency_ms,
                url=spec.url,
            )
        except TimeoutError as exc:
            raise TransportError(f"timeout after {timeout_ms} ms") from exc
        except ssl.SSLError as exc:
            raise TransportError(f"TLS error: {exc}") from exc
        except OSError as exc:
            raise TransportError(f"connection error: {exc}") from exc
        finally:
            connection.close()


@dataclass(slots=True)
class ScriptedReply:
    """Eine vorab definierte Antwort fuer Offline-Tests und Replays."""

    status: int = 200
    body: Any = None
    headers: dict[str, str] = field(default_factory=dict)
    delay_ms: float = 0.0
    error: str | None = None
    latency_ms: float | None = None

    def as_raw(self, url: str = "") -> RawResponse:
        if isinstance(self.body, bytes):
            payload = self.body
        elif isinstance(self.body, str):
            payload = self.body.encode("utf-8")
        elif self.body is None:
            payload = b""
        else:
            payload = json.dumps(self.body, ensure_ascii=False).encode("utf-8")
        return RawResponse(
            status=self.status,
            headers=dict(self.headers),
            body=payload,
            latency_ms=self.latency_ms if self.latency_ms is not None else self.delay_ms,
            url=url,
        )


class ScriptedTransport:
    """Deterministischer Transport: liefert Replies in Reihenfolge pro Route."""

    def __init__(self, script: dict[str, list[ScriptedReply]] | None = None) -> None:
        self.script: dict[str, list[ScriptedReply]] = {
            route_id: list(replies) for route_id, replies in (script or {}).items()
        }
        self.calls: list[tuple[str, RequestSpec]] = []
        self.exhausted: list[str] = []

    def remaining(self, route_id: str) -> int:
        return len(self.script.get(route_id, []))

    async def execute(self, route: Route, spec: RequestSpec, timeout_ms: int) -> RawResponse:
        self.calls.append((route.id, spec))
        queue = self.script.get(route.id)
        if not queue:
            self.exhausted.append(route.id)
            raise TransportError(f"no scripted reply left for route '{route.id}'")
        reply = queue.pop(0)
        if reply.delay_ms:
            await asyncio.sleep(reply.delay_ms / 1000.0)
        if reply.error:
            raise TransportError(reply.error)
        return reply.as_raw(url=spec.url)

    def calls_for(self, route_id: str) -> int:
        return sum(1 for call_route, _ in self.calls if call_route == route_id)


class McpStdioTransport:
    """MCP-stdio: ein JSON-RPC-Aufruf pro Prozess, mit hartem Timeout und Kill.

    Bewusste Grenze: keine Session-Wiederverwendung, kein Zustand zwischen Aufrufen.
    """

    async def execute(self, route: Route, spec: RequestSpec, timeout_ms: int) -> RawResponse:
        if not route.command:
            raise TransportError(f"route '{route.id}' has no stdio command")
        started = time.perf_counter()
        process = await asyncio.create_subprocess_exec(
            *route.command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, _stderr = await asyncio.wait_for(
                process.communicate(spec.body + b"\n"), timeout=max(0.001, timeout_ms / 1000.0)
            )
        except TimeoutError as exc:
            process.kill()
            await process.wait()
            raise TransportError(f"MCP stdio timeout after {timeout_ms} ms") from exc

        latency_ms = (time.perf_counter() - started) * 1000.0
        line = b""
        for candidate in stdout.splitlines():
            if candidate.strip():
                line = candidate
                break
        if process.returncode != 0 and not line:
            raise TransportError(f"MCP process exited with code {process.returncode}")
        return RawResponse(
            status=200 if line else 502,
            headers={"content-type": "application/json"},
            body=line,
            latency_ms=latency_ms,
            url="stdio://" + route.id,
        )


class DefaultTransport:
    """Dispatch: stdio-MCP-Routen an den Prozess-Transport, alles andere an HTTP(S)."""

    def __init__(self, config: MeshConfig | None = None, *, resolver: Resolver | None = None) -> None:
        self.config = config or MeshConfig()
        self.http = HttpTransport(self.config, resolver=resolver)
        self.stdio = McpStdioTransport()

    async def execute(self, route: Route, spec: RequestSpec, timeout_ms: int) -> RawResponse:
        if route.kind == "mcp_stdio_or_http" and route.transport == "stdio":
            return await self.stdio.execute(route, spec, timeout_ms)
        return await self.http.execute(route, spec, timeout_ms)
