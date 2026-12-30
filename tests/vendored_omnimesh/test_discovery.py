import asyncio
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from omnimesh.config import MeshConfig
from omnimesh.discovery import add_local_routes, discover_providers
from omnimesh.engine import Engine
from omnimesh.errors import PolicyError
from omnimesh.gateway_client import call_gateway
from omnimesh.models import MeshRequest, Route
from omnimesh.registry import RouteRegistry
from omnimesh.transport import HttpTransport, ScriptedReply, ScriptedTransport


def free(model, prices=None):
    return {"id": model, "pricing": prices if prices is not None else {"prompt": "0", "completion": "0"},
            "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]}}


def stored(name):
    return {"name": name, "size": 12345, "digest": "a" * 64}


class DiscoveryTests(unittest.TestCase):
    def test_inventory_cost_filter_and_isolation(self):
        transport = ScriptedTransport({
            "openrouter": [ScriptedReply(body={"data": [
                free("vendor/free:free"), free("vendor/paid:free", {"prompt": "0", "completion": "1"}),
                free("vendor/uncertain:free", {}), free("vendor/duplicate:free"), free("vendor/duplicate:free")
            ]})],
            "groq": [ScriptedReply(body={"data": [{"id": "groq-model"}, {"id": "marker-groq"}]})],
            "cerebras": [ScriptedReply(status=429)],
            "mistral": [ScriptedReply(body=[{"id": "mistral-model", "capabilities": {"completion_chat": True}}])],
            "ollama": [ScriptedReply(body={"models": [stored("local:latest"), stored("remote:cloud")]})],
        })
        report = asyncio.run(discover_providers({"OMNIMESH_ALLOW_LOCAL_ENDPOINTS": "true",
                                                 "GROQ_API_KEY": "marker-groq",
                                                 "CEREBRAS_API_KEY": "marker-cerebras",
                                                 "MISTRAL_API_KEY": "marker-mistral"}, transport=transport))
        rows = {p["provider"]: p for p in report["providers"]}
        self.assertEqual([m["id"] for m in rows["openrouter"]["models"] if m["pricing"] == "catalog_free"], ["vendor/free:free"])
        self.assertEqual(rows["groq"]["models"], [{"id": "groq-model", "pricing": "unknown", "chat_candidate": False}])
        self.assertEqual(rows["cerebras"]["http_status"], 429)
        self.assertTrue(rows["mistral"]["models"][0]["chat_candidate"])
        self.assertEqual([m["id"] for m in rows["ollama"]["models"] if m["pricing"] == "local"], ["local:latest"])
        self.assertFalse(report["inference_verified"])

    def test_kill_switch_local_host_and_credentials_missing(self):
        transport = ScriptedTransport({})
        with self.assertRaises(PolicyError):
            asyncio.run(discover_providers({"MESH_QUARANTINE_ALL": "true"}, transport=transport))
        report = asyncio.run(discover_providers({"OMNIMESH_OLLAMA_URL": "https://example.com"}, local_only=True, transport=transport))
        self.assertEqual(report["providers"][0]["status"], "catalog_unavailable")
        report = asyncio.run(discover_providers({}, transport=transport))
        self.assertEqual(report["providers"][1]["status"], "missing_credentials")

    def test_duplicate_keys_and_large_response(self):
        for body in ('{"models":[],"models":[]}', " " * 2_097_153):
            transport = ScriptedTransport({"ollama": [ScriptedReply(body=body)]})
            report = asyncio.run(discover_providers({}, transport=transport, local_only=True))
            self.assertEqual(report["providers"][0]["status"], "catalog_unavailable")

    def test_credit_routes_are_opt_in(self):
        route = Route("paid", "llm_api", cost_tier="credits", trust_level="trusted")
        with self.assertRaises(PolicyError):
            MeshConfig.from_env({}).assert_route_allowed(route)
        MeshConfig.from_env({"ALLOW_CREDIT_ROUTES": "true"}).assert_route_allowed(route)
        transport = ScriptedTransport({})
        result = asyncio.run(Engine(RouteRegistry([route]), MeshConfig.from_env({}), transport).run(
            MeshRequest("blocked", prompt="Hello"), mode="cascade"
        ))
        self.assertFalse(result.ok)
        self.assertEqual(transport.calls, [])

    def test_local_end_to_end_and_allowlist(self):
        paths = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                paths.append(self.path)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"models": [stored("local:latest"), stored("denied:latest")]}).encode())

            def do_POST(self):
                paths.append(self.path)
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                self.server.actual_model = body["model"]
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"message":{"content":"fixture"},"done":true}')

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            env = {"OMNIMESH_OLLAMA_URL": f"http://127.0.0.1:{server.server_port}",
                   "OMNIMESH_DISCOVERY_LOCAL_MODELS": "local:latest",
                   "OMNIMESH_ALLOW_LOCAL_ENDPOINTS": "true",
                   "OMNIMESH_ALLOWED_HOSTS": "127.0.0.1"}
            config = MeshConfig.from_env(env)
            report = asyncio.run(discover_providers(env, local_only=True))
            registry = add_local_routes(RouteRegistry([]), report, config)
            self.assertEqual(len(registry), 1)
            self.assertEqual(len(add_local_routes(registry, report, config)), 1)
            self.assertEqual(len(add_local_routes(RouteRegistry([]), report, MeshConfig.from_env({}))), 0)
            result = asyncio.run(Engine(registry, config, HttpTransport(config)).run(
                MeshRequest("test", prompt="Hello", capability="generate"), mode="cascade"
            ))
            self.assertTrue(result.ok, result.error)
            self.assertEqual(result.output, "fixture")
            self.assertEqual(server.actual_model, "local:latest")
            self.assertEqual(paths, ["/api/tags", "/api/chat"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


class GatewayClientTests(unittest.TestCase):
    def test_gateway_client_rejects_nonlocal_and_missing_token(self):
        with self.assertRaises(PolicyError):
            asyncio.run(call_gateway("health", env={"OMNIMESH_GATEWAY_URL": "https://example.com"}))
        with self.assertRaises(PolicyError):
            asyncio.run(call_gateway("health", env={}))

    def test_gateway_client_real_http_and_authentication(self):
        token = "local-fixture-" * 3

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                self.server.received = (self.path, self.headers["authorization"],
                                        json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"result":{"text":"gateway fixture"}}')

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            env = {"OMNIMESH_GATEWAY_URL": f"http://127.0.0.1:{server.server_port}",
                   "OMNIMESH_GATEWAY_TOKEN": token,
                   "OMNIMESH_ALLOW_LOCAL_ENDPOINTS": "true",
                   "OMNIMESH_ALLOWED_HOSTS": "127.0.0.1"}
            payload = {"mode": "cascade", "prompt": "Hello"}
            status, result = asyncio.run(call_gateway("run", payload, env))
            self.assertEqual(status, 200)
            self.assertEqual(result["result"]["text"], "gateway fixture")
            self.assertEqual(server.received, ("/v1/run", "Bearer " + token, payload))
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
