"""Tests fuer Transport-Dispatch und MCP-stdio (echte Subprozesse, kein Netz)."""

from __future__ import annotations

import json
import sys
import unittest

from omnimesh.config import MeshConfig
from omnimesh.engine import Engine
from omnimesh.errors import TransportError
from omnimesh.models import RawResponse, Route
from omnimesh.registry import RouteRegistry
from omnimesh.transport import (
    DefaultTransport,
    McpStdioTransport,
    RequestSpec,
    ScriptedTransport,
)

from .helpers import make_config, make_registry, make_route, run

ECHO_SERVER = (
    "import sys, json\n"
    "req = json.loads(sys.stdin.readline())\n"
    "print(json.dumps({'jsonrpc': '2.0', 'id': req['id'], "
    "'result': {'echo': req['params']['arguments']}}))\n"
)

SLEEPER = "import time; time.sleep(5)"


def _stdio_route(**overrides) -> Route:
    base = {
        "id": "mcp-echo",
        "kind": "mcp_stdio_or_http",
        "transport": "stdio",
        "endpoint_env": "MCP_ECHO_URL",
        "command": [sys.executable, "-c", ECHO_SERVER],
        "capabilities": ["tool"],
        "allowed_tools": ["echo"],
        "max_concurrency": 1,
        "timeout_ms": 5000,
        "cost_tier": "local",
        "trust_level": "trusted",
        "priority": 10,
    }
    base.update(overrides)
    return RouteRegistry.from_list([base])["mcp-echo"]


def _spec(tool: str = "echo", arguments: dict | None = None) -> RequestSpec:
    body = {
        "jsonrpc": "2.0",
        "id": "task-1",
        "method": "tools/call",
        "params": {"name": tool, "arguments": arguments or {"x": 1}},
    }
    return RequestSpec(
        "POST", "stdio://mcp-echo", {"content-type": "application/json"},
        json.dumps(body).encode("utf-8"),
    )


class TestMcpStdioTransport(unittest.TestCase):
    def test_roundtrip_against_real_subprocess(self) -> None:
        raw = run(McpStdioTransport().execute(_stdio_route(), _spec(), 5_000))
        self.assertEqual(raw.status, 200)
        payload = json.loads(raw.body)
        self.assertEqual(payload["result"]["echo"], {"x": 1})

    def test_timeout_kills_process(self) -> None:
        route = _stdio_route(command=[sys.executable, "-c", SLEEPER])
        with self.assertRaises(TransportError) as ctx:
            run(McpStdioTransport().execute(route, _spec(), 200))
        self.assertIn("timeout", str(ctx.exception).lower())

    def test_missing_command(self) -> None:
        route = Route(id="mcp-echo", kind="mcp_stdio_or_http", transport="stdio", command=())
        with self.assertRaises(TransportError):
            run(McpStdioTransport().execute(route, _spec(), 1_000))


class _Recorder:
    def __init__(self, label: str) -> None:
        self.label = label
        self.routes: list[str] = []

    async def execute(self, route: Route, spec: RequestSpec, timeout_ms: int) -> RawResponse:
        self.routes.append(route.id)
        return RawResponse(status=200, body=b'{"text": "ok"}', latency_ms=1.0, url=spec.url)


class TestDefaultTransport(unittest.TestCase):
    def test_dispatch_by_route_kind(self) -> None:
        transport = DefaultTransport(MeshConfig(environment={}))
        http_recorder = _Recorder("http")
        stdio_recorder = _Recorder("stdio")
        transport.http = http_recorder  # type: ignore[assignment]
        transport.stdio = stdio_recorder  # type: ignore[assignment]

        stdio_route = _stdio_route()
        http_route = RouteRegistry.from_list([make_route("http-route")])["http-route"]
        run(transport.execute(stdio_route, _spec(), 1_000))
        run(transport.execute(http_route, RequestSpec("POST", "https://x.example.com", {}, b"{}"), 1_000))
        self.assertEqual(stdio_recorder.routes, ["mcp-echo"])
        self.assertEqual(http_recorder.routes, ["http-route"])


class TestToolMeshIntegration(unittest.TestCase):
    def test_engine_runs_stdio_tool(self) -> None:
        registry = RouteRegistry.from_list(
            [
                {
                    "id": "mcp-echo",
                    "kind": "mcp_stdio_or_http",
                    "transport": "stdio",
                    "command": [sys.executable, "-c", ECHO_SERVER],
                    "capabilities": ["tool"],
                    "allowed_tools": ["echo"],
                    "max_concurrency": 1,
                    "timeout_ms": 5_000,
                    "cost_tier": "local",
                    "trust_level": "trusted",
                    "priority": 10,
                }
            ]
        )
        engine = Engine(registry, make_config(registry), ScriptedTransport({}))
        engine.transport = DefaultTransport(MeshConfig(environment={}))
        result = run(engine.run_tool_mesh([{"tool": "echo", "arguments": {"x": 1}}]))
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.data["results"][0]["result"]["echo"], {"x": 1})


class TestRegistryWithStdio(unittest.TestCase):
    def test_example_registry_is_constructible(self) -> None:
        registry = make_registry(
            make_route("r1"),
            make_route(
                "mcp",
                kind="mcp_stdio_or_http",
                transport="stdio",
                command=[sys.executable, "-c", "pass"],
                capabilities=["tool"],
                allowed_tools=["echo"],
            ),
        )
        self.assertEqual(len(registry), 2)


if __name__ == "__main__":
    unittest.main()
