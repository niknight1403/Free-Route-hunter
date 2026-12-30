"""OmniMesh integration: bounded parallel planning on Free Route Hunter's own policy path.

The vendored ``omnimesh`` package (see ``omnimesh/VENDORED.md``) contributes capability
scoring, cascade ordering, chunked fan-out and circuit-aware planning. Every individual
model call is delegated back to ``UnifiedRouter.chat``, so provider quota, circuit state,
resource guard, budget, response validation and telemetry stay owned by Free Route Hunter.

Boundaries this module keeps on purpose:

* Only stage-1 cloud-free routes enter the mesh. Local and prepaid routes stay outside.
* Public-only providers are excluded unless the request carries the public attestation,
  and they are then marked ``untrusted_quarantine`` so OmniMesh scrubs outbound payloads.
* The mesh never receives a credential: mesh routes carry no ``api_key_env`` and the
  transport calls back into the router, which injects the key inside its own transport.
* Execution is opt-in (``ROUTER_OMNIMESH_ENABLED=true``), bounded in parallelism, fan-out
  and chunk size, and reachable only with an explicit free-scope request.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import replace
from urllib.parse import urlsplit

from omnimesh import Engine, MeshConfig, MeshRequest, Route, RouteRegistry
from omnimesh import __version__ as OMNIMESH_VERSION
from omnimesh.chunking import chunk_text
from omnimesh.models import RawResponse

from plugins.task_router import TASKS, rank

MESH_MODES = ('cascade', 'fan_out_map_reduce')
MESH_TASKS = tuple(sorted(TASKS - {'auto'}))
MAX_PROMPT_CHARS = 20_000
# A cascade attempt costs one router deadline per route; three keeps one bundle well
# inside the request timeout even when every provider times out.
MESH_MAX_ROUTES = 3
MESH_SCHEMA_VERSION = 1
OMNIROUTE_PINNED_FREE_ROUTE_ID = 'omniroute-aihorde-qwen3-8b-free'
OMNIROUTE_MESH_SENTINEL_BASE = 'https://omniroute.mesh.invalid/v1'


class MeshError(Exception):
    """Bounded request or policy failure; the HTTP layer maps it to an error code."""

    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code


def _bounded(env, name, default, low, high):
    try:
        value = int(str(env.get(name, '')).strip())
    except (TypeError, ValueError):
        return default
    return min(max(value, low), high)


def mesh_settings(env):
    """Bounded mesh limits; everything is off unless explicitly enabled."""
    return {
        'enabled': env.get('ROUTER_OMNIMESH_ENABLED') == 'true',
        'maxParallel': _bounded(env, 'ROUTER_OMNIMESH_MAX_PARALLEL', 2, 1, 4),
        'maxFanout': _bounded(env, 'ROUTER_OMNIMESH_MAX_FANOUT', 2, 1, 4),
        'chunkChars': _bounded(env, 'ROUTER_OMNIMESH_CHUNK_CHARS', 800, 200, 2000),
    }


def mesh_capabilities(router):
    """Offline description of the integration; never probes an upstream provider."""
    settings = mesh_settings(router.env)
    return {
        'schema_version': MESH_SCHEMA_VERSION,
        'engine': 'omnimesh',
        'engineVersion': OMNIMESH_VERSION,
        'enabled': settings['enabled'],
        'modes': list(MESH_MODES),
        'capabilities': list(MESH_TASKS),
        'limits': {
            'maxParallel': settings['maxParallel'],
            'maxFanout': settings['maxFanout'],
            'chunkChars': settings['chunkChars'],
            'maxPromptChars': MAX_PROMPT_CHARS,
        },
        'policy': 'STRICT_FREE_ONLY',
        'routeScope': 'stage-1 cloud-free routes only; local and prepaid routes stay outside the mesh',
        'credentialsVisibleToMesh': False,
        'executionEndpoint': '/v1/mesh/execute',
        'liveVerified': False,
    }


def _router_constants():
    """Local import keeps the router import cycle out of module load time."""
    from unified_router import BASES, PUBLIC_ONLY_PROVIDERS

    return BASES, PUBLIC_ONLY_PROVIDERS


def _endpoint_env(route_id):
    return 'MESH_ENDPOINT_' + route_id.upper().replace('-', '_').replace('.', '_').replace(':', '_')


def _select_fallback_rows(rows):
    """Keep one route per independent provider before adding same-provider backups."""
    ranked = sorted(rows, key=lambda item: (item[0].priority, item[0].id))
    pinned = next(
        (item for item in ranked if item[0].id == OMNIROUTE_PINNED_FREE_ROUTE_ID), None
    )
    pool = [item for item in ranked if item is not pinned]
    slots = MESH_MAX_ROUTES - (1 if pinned is not None else 0)
    chosen = []
    seen_providers = set()
    for item in pool:
        provider = item[1]
        if provider in seen_providers:
            continue
        chosen.append(item)
        seen_providers.add(provider)
        if len(chosen) == slots:
            break
    if len(chosen) < slots:
        for item in pool:
            if item not in chosen:
                chosen.append(item)
                if len(chosen) == slots:
                    break
    if pinned is not None:
        chosen.append(pinned)
    return [replace(route, priority=index) for index, (route, _provider) in enumerate(chosen)]


def mesh_routes(router, *, public_only, task):
    """Build the mesh registry from the router's own eligible stage-1 routes."""
    bases, public_only_providers = _router_constants()
    endpoints = {}
    rows = []
    for row in router.routes.values():
        if row['stage'] != 1:
            continue
        public_provider = row['provider'] in public_only_providers
        if public_provider and not public_only:
            continue
        # The local gateway base is configured and validated by UnifiedRouter. The mesh
        # uses a non-routable HTTPS sentinel because RouterTransport always re-enters that
        # router; OmniMesh must never connect to the gateway directly.
        base = (OMNIROUTE_MESH_SENTINEL_BASE if row['provider'] == 'omniroute'
                else bases.get(row['provider']))
        if not base:
            continue
        if not router._configured(row) or not router._available(row):
            continue
        endpoint_env = _endpoint_env(row['id'])
        endpoints[endpoint_env] = base + '/chat/completions'
        route = Route(
            id=row['id'],
            kind='llm_api',
            endpoint_env=endpoint_env,
            # Task suitability is a preference, not a hard capability gate: retaining
            # every task lets another free provider take over if the best-ranked one fails.
            capabilities=MESH_TASKS,
            max_concurrency=1,
            timeout_ms=max(1, int(router.cloud_timeout * 1000)),
            cost_tier='free',
            trust_level='untrusted_quarantine' if public_provider else 'trusted',
            priority=rank(row, task) if task in MESH_TASKS else 0,
            model=row['model'],
            api_key_env=None,
        )
        rows.append((route, row['provider']))
    selected = _select_fallback_rows(rows)
    registry = RouteRegistry(selected)
    selected_endpoints = {route.endpoint_env: endpoints[route.endpoint_env] for route in registry}
    return registry, selected_endpoints


def _mesh_config(router, settings, endpoints, public_only):
    allowed_hosts = tuple(sorted({
        host for endpoint in endpoints.values()
        if (host := urlsplit(endpoint).hostname)
    }))
    return MeshConfig(
        allow_untrusted_runners=public_only,
        quarantine_all=False,
        allow_credit_routes=False,
        max_parallel=settings['maxParallel'],
        default_timeout_ms=max(1, int(router.cloud_timeout * 1000)),
        max_outbound_bytes=64_000,
        max_response_bytes=2_000_000,
        block_private_networks=True,
        require_tls=True,
        allowed_hosts=allowed_hosts,
        max_retries=0,
        allow_local_endpoints=False,
        allow_missing_endpoints=False,
        max_chunk_chars=settings['chunkChars'],
        chunk_overlap_chars=0,
        environment=dict(endpoints),
    )


def _error(status, code):
    payload = {'error': {'code': code, 'type': 'mesh_error'}}
    return RawResponse(status=status, headers={}, body=json.dumps(payload).encode())


class RouterTransport:
    """OmniMesh transport that re-enters the router's own policy-safe chat path."""

    def __init__(self, router, *, public_only, local_only, max_tokens):
        self.router = router
        self.public_only = public_only
        self.local_only = local_only
        self.max_tokens = max_tokens

    async def execute(self, route, spec, timeout_ms):
        from unified_router import HTTPProblem

        try:
            body = spec.json_body()
        except ValueError:
            return _error(400, 'invalid_mesh_spec')
        messages = body.get('messages')
        if not isinstance(messages, list) or not messages:
            return _error(400, 'invalid_mesh_spec')
        request = {'model': route.id, 'messages': messages,
                   'max_tokens': body.get('max_tokens') or self.max_tokens}
        try:
            response, _evidence, _stream = await asyncio.to_thread(
                self.router.chat, request, True,
                public_only=self.public_only, local_only=self.local_only)
        except HTTPProblem as problem:
            return _error(problem.status, problem.code)
        except (TimeoutError, OSError):
            return _error(599, 'transport_timeout')
        return RawResponse(status=200, headers={},
                           body=json.dumps(response, ensure_ascii=False).encode())


def _parse(body, settings, router):
    if not isinstance(body, dict):
        raise MeshError(400, 'invalid_mesh_request')
    mode = body.get('mode', 'cascade')
    if mode not in MESH_MODES:
        raise MeshError(400, 'invalid_mesh_mode')
    dry_run = body.get('dry_run', False)
    if not isinstance(dry_run, bool):
        raise MeshError(400, 'invalid_mesh_request')
    if 'messages' in body:
        # One prompt string per bundle keeps chunk boundaries and the audit path explicit.
        raise MeshError(400, 'invalid_mesh_request')
    prompt = body.get('prompt')
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > MAX_PROMPT_CHARS:
        raise MeshError(400, 'invalid_mesh_request')
    capability = body.get('capability')
    if capability is not None and capability not in MESH_TASKS:
        raise MeshError(400, 'invalid_mesh_capability')
    max_tokens = body.get('max_tokens', 256)
    if type(max_tokens) is not int or not 1 <= max_tokens <= router.max_output:
        raise MeshError(400, 'invalid_mesh_request')
    return mode, dry_run, prompt, capability, max_tokens


def execute(router, body, *, public_only, local_only):
    """Run one bounded mesh bundle; raises MeshError for every policy or request failure."""
    settings = mesh_settings(router.env)
    if not settings['enabled']:
        raise MeshError(403, 'mesh_disabled')
    if local_only:
        # The mesh covers stage-1 cloud-free routes only; a local-only request must never
        # enter it, and the router would reject every cloud route anyway.
        raise MeshError(403, 'mesh_local_scope_unsupported')
    mode, dry_run, prompt, capability, max_tokens = _parse(body, settings, router)
    chunks = len(chunk_text(prompt, settings['chunkChars'], 0))
    if mode == 'fan_out_map_reduce' and chunks > settings['maxFanout']:
        raise MeshError(413, 'mesh_fanout_too_large')
    registry, endpoints = mesh_routes(router, public_only=public_only, task=capability or 'general')
    if not len(registry):
        raise MeshError(503, 'mesh_no_routes')
    if len(registry) > MESH_MAX_ROUTES:
        keep = set(registry.ids()[:MESH_MAX_ROUTES])
        registry = RouteRegistry([registry[route_id] for route_id in sorted(keep)])
        endpoints = {name: url for name, url in endpoints.items()
                     if name in {route.endpoint_env for route in registry}}
    engine = Engine(
        registry,
        _mesh_config(router, settings, endpoints, public_only),
        RouterTransport(router, public_only=public_only, local_only=local_only, max_tokens=max_tokens),
    )
    request = MeshRequest(task_id='mesh-' + uuid.uuid4().hex, prompt=prompt,
                          capability=capability, max_tokens=max_tokens)
    result = asyncio.run(engine.run(request, mode, dry_run=dry_run))
    payload = result.to_dict()
    payload['output'] = (payload.get('output') or '')[:2000]
    return {
        'schema_version': MESH_SCHEMA_VERSION,
        'engineVersion': OMNIMESH_VERSION,
        'mode': mode,
        'dryRun': dry_run,
        'chunks': chunks,
        'limits': {'maxParallel': settings['maxParallel'], 'maxFanout': settings['maxFanout']},
        'result': payload,
    }
