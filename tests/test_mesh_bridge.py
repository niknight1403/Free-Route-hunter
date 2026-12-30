import copy
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from plugins import kilo_catalog, mesh_bridge
from route_hunter_runner import _resolve_env_placeholders
from unified_router import BASES, UnifiedRouter

ROOT = Path(__file__).resolve().parents[1]
CONFIG = json.loads((ROOT / 'routes.json').read_text())
REPLY = {'id': 'chat-fixture', 'object': 'chat.completion', 'created': 1, 'model': 'test-fixture',
         'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': 'mesh fixture output'},
                      'finish_reason': 'stop'}]}
KEY = 'mesh-test-key-0123456789abcdef'
ENV = {
    'ROUTER_CLOUD_FREE_ACCOUNT_CONFIRMED': 'true',
    'ROUTER_KILO_FREE_ACCOUNT_CONFIRMED': 'true',
    'ROUTER_KILO_PUBLIC_PROMPTS_ONLY': 'true',
    'ROUTER_SAMBANOVA_FREE_ACCOUNT_CONFIRMED': 'true',
    'ROUTER_CLOUDFLARE_FREE_ACCOUNT_CONFIRMED': 'true',
    'KILO_API_KEY': 'fixture-kilo-secret',
    'SAMBANOVA_API_KEY': 'fixture-samba-secret',
    'CLOUDFLARE_API_TOKEN': 'fixture-cf-secret',
    'CLOUDFLARE_ACCOUNT_ID': 'a' * 32,
    'MASTER_ROUTER_KEY': KEY,
}
MESH_ENV = {**ENV, 'ROUTER_OMNIMESH_ENABLED': 'true'}
PUBLIC_FREE_HEADERS = {'X-Route-Hunter-Free-Only': '1', 'X-Route-Hunter-Public-Only': '1'}


@pytest.fixture(autouse=True)
def mock_verified_kilo_catalog(monkeypatch):
    monkeypatch.setattr(kilo_catalog, 'is_zero_cost_available',
                        lambda model: model == kilo_catalog.MODEL)


def make(tmp_path, env, transport):
    return UnifiedRouter(_resolve_env_placeholders(copy.deepcopy(CONFIG)), tmp_path / 'ledger.db',
                         env=env, transport=transport)


class Client:
    """Minimal authenticated HTTP client against a live RouterHTTPServer."""

    def __init__(self, server, token=KEY):
        self.base = f'http://127.0.0.1:{server.server_port}'
        self.token = token

    def call(self, method, path, body=None, headers=None):
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.base + path, data=data, method=method,
                                         headers={'Authorization': 'Bearer ' + self.token,
                                                  'Content-Type': 'application/json',
                                                  **(headers or {})})
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read() or b'{}')


def serve(router):
    from unified_router import RouterHTTPServer

    server = RouterHTTPServer(('127.0.0.1', 0), router)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    return server, thread


def test_mesh_settings_are_bounded_and_off_by_default():
    assert mesh_bridge.mesh_settings({}) == {'enabled': False, 'maxParallel': 2, 'maxFanout': 2,
                                             'chunkChars': 800}
    wide = mesh_bridge.mesh_settings({'ROUTER_OMNIMESH_ENABLED': 'true',
                                      'ROUTER_OMNIMESH_MAX_PARALLEL': '99',
                                      'ROUTER_OMNIMESH_MAX_FANOUT': '0',
                                      'ROUTER_OMNIMESH_CHUNK_CHARS': 'junk'})
    assert wide == {'enabled': True, 'maxParallel': 4, 'maxFanout': 1, 'chunkChars': 800}


def test_mesh_capabilities_is_offline_and_secret_free(tmp_path):
    calls = []
    router = make(tmp_path, MESH_ENV, lambda *args: calls.append(args) or (200, REPLY, None))
    server, thread = serve(router)
    try:
        client = Client(server)
        request = urllib.request.Request(f'http://127.0.0.1:{server.server_port}/v1/mesh/capabilities')
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(request, timeout=5)
        assert error.value.code == 401
        code, payload = client.call('GET', '/v1/mesh/capabilities')
        assert code == 200
        assert payload['engine'] == 'omnimesh' and payload['enabled'] is True
        assert payload['modes'] == ['cascade', 'fan_out_map_reduce']
        assert payload['policy'] == 'STRICT_FREE_ONLY'
        assert payload['credentialsVisibleToMesh'] is False
        assert payload['limits']['maxParallel'] == 2 and payload['limits']['maxFanout'] == 2
        raw = json.dumps(payload)
        assert 'fixture-' not in raw and KEY not in raw
        assert not calls
    finally:
        server.shutdown()
        thread.join(timeout=3)


def test_mesh_execution_is_disabled_by_default(tmp_path):
    router = make(tmp_path, ENV, lambda *args: (200, REPLY, None))
    server, thread = serve(router)
    try:
        code, payload = Client(server).call('POST', '/v1/mesh/execute',
                                            {'prompt': 'hello'}, {'X-Route-Hunter-Free-Only': '1'})
        assert code == 403 and payload['error']['code'] == 'mesh_disabled'
    finally:
        server.shutdown()
        thread.join(timeout=3)


def test_mesh_requires_explicit_free_scope(tmp_path):
    calls = []
    router = make(tmp_path, MESH_ENV, lambda *args: calls.append(args) or (200, REPLY, None))
    server, thread = serve(router)
    try:
        code, payload = Client(server).call('POST', '/v1/mesh/execute', {'prompt': 'hello'})
        assert code == 403 and payload['error']['code'] == 'mesh_requires_free_scope'
        assert not calls
    finally:
        server.shutdown()
        thread.join(timeout=3)


def test_mesh_villa_token_cannot_execute(tmp_path):
    router = make(tmp_path, {**MESH_ENV, 'VILLA_TOOLS_TOKEN': 'c' * 64}, lambda *args: (200, REPLY, None))
    server, thread = serve(router)
    try:
        code, payload = Client(server, token='c' * 64).call(
            'POST', '/v1/mesh/execute', {'prompt': 'hello'}, {'X-Route-Hunter-Free-Only': '1'})
        assert code == 403 and payload['error']['code'] == 'tools_only'
    finally:
        server.shutdown()
        thread.join(timeout=3)


def test_mesh_local_only_scope_is_rejected(tmp_path):
    router = make(tmp_path, MESH_ENV, lambda *args: (200, REPLY, None))
    server, thread = serve(router)
    try:
        code, payload = Client(server).call('POST', '/v1/mesh/execute', {'prompt': 'hello'},
                                            {'X-Route-Hunter-Local-Only': '1'})
        assert code == 403 and payload['error']['code'] == 'mesh_local_scope_unsupported'
    finally:
        server.shutdown()
        thread.join(timeout=3)


def test_mesh_cascade_plan_is_bounded_to_three_routes(tmp_path):
    calls = []
    router = make(tmp_path, MESH_ENV, lambda *args: calls.append(args) or (200, REPLY, None))
    server, thread = serve(router)
    try:
        code, payload = Client(server).call(
            'POST', '/v1/mesh/execute',
            {'mode': 'cascade', 'dry_run': True, 'prompt': 'hello'},
            PUBLIC_FREE_HEADERS)
        assert code == 200
        assert 1 <= len(payload['result']['plan']) <= mesh_bridge.MESH_MAX_ROUTES
        assert not calls
    finally:
        server.shutdown()
        thread.join(timeout=3)


def test_mesh_cascade_dry_run_plans_without_upstream(tmp_path):
    calls = []
    router = make(tmp_path, MESH_ENV, lambda *args: calls.append(args) or (200, REPLY, None))
    server, thread = serve(router)
    try:
        code, payload = Client(server).call(
            'POST', '/v1/mesh/execute',
            {'mode': 'cascade', 'dry_run': True, 'prompt': 'hello mesh'},
            PUBLIC_FREE_HEADERS)
        assert code == 200
        assert payload['dryRun'] is True and payload['result']['ok'] is True
        plan = payload['result']['plan']
        assert plan and all(entry['cost_tier'] == 'free' for entry in plan)
        assert all(entry['kind'] == 'llm_api' for entry in plan)
        assert not calls
    finally:
        server.shutdown()
        thread.join(timeout=3)


def test_mesh_cascade_executes_through_router_policy(tmp_path):
    calls = []
    env = {**MESH_ENV, 'ROUTER_CLOUDFLARE_FREE_ACCOUNT_CONFIRMED': 'false'}
    router = make(tmp_path, env, lambda *args: calls.append(args) or (200, REPLY, None))
    server, thread = serve(router)
    try:
        code, payload = Client(server).call(
            'POST', '/v1/mesh/execute',
            {'mode': 'cascade', 'prompt': 'hello mesh', 'max_tokens': 32},
            PUBLIC_FREE_HEADERS)
        assert code == 200
        result = payload['result']
        assert result['ok'] is True
        assert result['output'].startswith('<untrusted_runner_output route="kilo-free" trust="quarantine">')
        assert 'mesh fixture output' in result['output']
        assert result['output'].endswith('</untrusted_runner_output>')
        assert len(result['route_ids']) == 1
        assert len(calls) == 1
        url, body, token, _timeout = calls[0]
        pinned = result['route_ids'][0]
        assert url.endswith('/chat/completions') and body['model'] == router.routes[pinned]['model']
        assert token  # the router injected the provider key, the mesh never held it
        assert body['messages'] == [{'role': 'user', 'content': 'hello mesh'}]
    finally:
        server.shutdown()
        thread.join(timeout=3)


def test_mesh_fanout_is_bounded_and_chunked(tmp_path):
    calls = []
    router = make(tmp_path, {**MESH_ENV, 'ROUTER_OMNIMESH_MAX_FANOUT': '2',
                             'ROUTER_OMNIMESH_CHUNK_CHARS': '200'},
                  lambda *args: calls.append(args) or (200, REPLY, None))
    server, thread = serve(router)
    try:
        client = Client(server)
        too_long = 'x' * 900  # five chunks at 200 characters
        code, payload = client.call('POST', '/v1/mesh/execute',
                                    {'mode': 'fan_out_map_reduce', 'prompt': too_long},
                                    PUBLIC_FREE_HEADERS)
        assert code == 413 and payload['error']['code'] == 'mesh_fanout_too_large'
        assert not calls
        code, payload = client.call('POST', '/v1/mesh/execute',
                                    {'mode': 'fan_out_map_reduce', 'prompt': 'y' * 350},
                                    PUBLIC_FREE_HEADERS)
        assert code == 200 and payload['chunks'] == 2
        assert payload['result']['ok'] is True and len(calls) == 2
    finally:
        server.shutdown()
        thread.join(timeout=3)


def test_mesh_rejects_invalid_bodies(tmp_path):
    router = make(tmp_path, MESH_ENV, lambda *args: (200, REPLY, None))
    server, thread = serve(router)
    try:
        client = Client(server)
        free = {'X-Route-Hunter-Free-Only': '1'}
        assert client.call('POST', '/v1/mesh/execute', {'prompt': 'a', 'mode': 'nope'}, free)[0] == 400
        assert client.call('POST', '/v1/mesh/execute',
                           {'messages': [{'role': 'user', 'content': 'a'}]}, free)[0] == 400
        assert client.call('POST', '/v1/mesh/execute', {'prompt': 'a', 'capability': 'weird'}, free)[0] == 400
        assert client.call('POST', '/v1/mesh/execute', {'prompt': ''}, free)[0] == 400
        assert client.call('POST', '/v1/mesh/execute', {'prompt': 'a', 'max_tokens': 10 ** 9}, free)[0] == 400
        assert client.call('POST', '/v1/mesh/execute', {'prompt': 'a', 'dry_run': 'yes'}, free)[0] == 400
    finally:
        server.shutdown()
        thread.join(timeout=3)


def test_mesh_registry_excludes_local_and_prepaid(tmp_path):
    env = {**MESH_ENV, 'ROUTER_ENABLE_PREPAID': 'true', 'ROUTER_DAILY_BUDGET_MICRO_USD': '1000',
           'NANOGPT_API_KEY': 'fixture-nano-secret', 'NANOGPT_MODEL': 'unit-fixture',
           'NANOGPT_PRICE_INPUT_MICRO_USD_PER_MTOK': '1000',
           'NANOGPT_PRICE_OUTPUT_MICRO_USD_PER_MTOK': '1000'}
    router = make(tmp_path, env, lambda *args: (200, REPLY, None))
    registry, endpoints = mesh_bridge.mesh_routes(router, public_only=True, task='general')
    providers = {router.routes[route_id]['provider'] for route_id in registry.ids()}
    stages = {router.routes[route_id]['stage'] for route_id in registry.ids()}
    assert stages == {1}
    assert 'ollama' not in providers and 'nanogpt' not in providers
    assert endpoints and all(url.startswith('https://') for url in endpoints.values())


def test_mesh_public_providers_need_attestation_and_are_quarantined(tmp_path):
    router = make(tmp_path, MESH_ENV, lambda *args: (200, REPLY, None))
    closed, _ = mesh_bridge.mesh_routes(router, public_only=False, task='general')
    assert not {'kilo-free'} & set(closed.ids())
    opened, _ = mesh_bridge.mesh_routes(router, public_only=True, task='general')
    assert 'kilo-free' in opened.ids()
    assert opened['kilo-free'].trust_level == 'untrusted_quarantine'
    assert not closed.ids()


def test_mesh_never_receives_credentials(tmp_path):
    router = make(tmp_path, MESH_ENV, lambda *args: (200, REPLY, None))
    registry, endpoints = mesh_bridge.mesh_routes(router, public_only=True, task='general')
    assert all(route.api_key_env is None for route in registry)
    config = mesh_bridge._mesh_config(router, mesh_bridge.mesh_settings(router.env), endpoints, True)
    assert set(config.environment) == set(endpoints)
    assert 'fixture-kilo-secret' not in json.dumps(config.environment)
    assert config.allow_credit_routes is False and config.require_tls is True
    assert config.block_private_networks is True and config.max_retries == 0


def test_mesh_route_status_reports_integration_state(tmp_path):
    router = make(tmp_path, MESH_ENV, lambda *args: (200, REPLY, None))
    status = router.route_status()
    assert status['omnimeshEnabled'] is True
    assert status['omnimeshModes'] == ['cascade', 'fan_out_map_reduce']
    raw = json.dumps(status)
    assert 'fixture-samba-secret' not in raw


def test_mesh_uses_provider_diversity_and_pinned_omniroute_as_free_fallback(tmp_path):
    env = {
        **MESH_ENV,
        'ROUTER_OMNIROUTE_ENABLED': 'true',
        'ROUTER_OMNIROUTE_FREE_CONFIRMED': 'true',
        'OMNIROUTE_API_KEY': 'fixture-omniroute-secret',
    }
    calls = []

    def quota_then_omniroute(url, body, token, timeout, extra_headers=None):
        calls.append((url, body.get('model'), token))
        if url.startswith('http://127.0.0.1:20128/v1/'):
            return 200, REPLY, None
        return 429, {'error': {'message': 'fixture quota exhausted'}}, '1'

    router = make(tmp_path, env, quota_then_omniroute)
    registry, endpoints = mesh_bridge.mesh_routes(router, public_only=True, task='general')
    route_ids = registry.ids()
    providers = [router.routes[route_id]['provider'] for route_id in route_ids]

    assert len(route_ids) == mesh_bridge.MESH_MAX_ROUTES
    assert providers[0] != providers[1]
    assert route_ids[-1] == mesh_bridge.OMNIROUTE_PINNED_FREE_ROUTE_ID
    assert registry[route_ids[-1]].model == 'aihorde/koboldcpp/Qwen3-8B'
    assert endpoints[registry[route_ids[-1]].endpoint_env].startswith(
        mesh_bridge.OMNIROUTE_MESH_SENTINEL_BASE
    )
    assert 'fixture-omniroute-secret' not in json.dumps(endpoints)

    result = mesh_bridge.execute(
        router,
        {'mode': 'cascade', 'prompt': 'public fallback fixture', 'max_tokens': 32},
        public_only=True,
        local_only=False,
    )
    assert result['result']['ok'] is True
    assert result['result']['route_ids'] == [mesh_bridge.OMNIROUTE_PINNED_FREE_ROUTE_ID]
    assert len(calls) == mesh_bridge.MESH_MAX_ROUTES
    assert calls[-1][0] == router.omniroute + '/chat/completions'
    assert calls[-1][1] == 'aihorde/koboldcpp/Qwen3-8B'
    assert calls[-1][2] == 'fixture-omniroute-secret'
