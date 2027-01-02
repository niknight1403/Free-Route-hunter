"""Bounded OpenAI-compatible ingress; the legacy free-only CLI stays independent."""
from __future__ import annotations

import hmac
import json
import ipaddress
import logging
import math
import os
import re
import sqlite3
from state_db import connect, StateUnavailable
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from quota_store import QuotaStore
from plugins.task_router import classify, rank
from plugins.resource_guard import LocalGuard
from circuit_store import CircuitStore
from plugins.catalog_audit import eligible
from plugins.capability_manifest import capability_manifest
from plugins.tool_gateway import TOOLS, execute_tool, available_tools
from plugins import mesh_bridge
from plugins import ovh_catalog
from plugins import kilo_catalog
from plugins.provider_inventory import read_snapshot

BASES = {
    'groq': 'https://api.groq.com/openai/v1',
    'zai': 'https://api.z.ai/api/paas/v4',
    'typhoon': 'https://api.opentyphoon.ai/v1',
    'cerebras': 'https://api.cerebras.ai/v1',
    'google': 'https://generativelanguage.googleapis.com/v1beta/openai',
    'openrouter': 'https://openrouter.ai/api/v1',
    'kilo': 'https://ai-gateway.kilo.ai/api/v1',
    'ovh': 'https://oai.endpoints.kepler.ai.cloud.ovh.net/v1',
    'nvidia': 'https://integrate.api.nvidia.com/v1',
    'sambanova': 'https://api.sambanova.ai/v1',
    'cloudflare': 'https://api.cloudflare.com/client/v4/accounts',
    'nanogpt': 'https://api.nano-gpt.com/api/v1',
    'venice': 'https://api.venice.ai/api/v1',
}
TYPE_STAGE = {
    1: {'groq': 'free_tier', 'cerebras': 'free_tier', 'google': 'free_tier', 'openrouter': 'aggregator',
        'kilo': 'aggregator', 'sambanova': 'free_tier', 'cloudflare': 'free_tier', 'nvidia': 'free_tier', 'ovh': 'free_tier', 'zai': 'free_tier', 'typhoon': 'free_tier', 'omniroute': 'aggregator'},
    2: {'ollama': 'ollama_local'},
    3: {'openrouter': 'aggregator', 'nanogpt': 'aggregator', 'venice': 'aggregator', 'omniroute': 'aggregator'},
}
ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$')
ADDITIONAL_FREE = {
    'groq': ('GROQ_API_KEY', frozenset({'openai/gpt-oss-20b', 'openai/gpt-oss-120b'})),
    'zai': ('ZAI_API_KEY', frozenset({'glm-4.7-flash', 'glm-4.5-flash'})),
    'typhoon': ('TYPHOON_API_KEY', frozenset({'typhoon-v2.5-30b-a3b-instruct', 'typhoon-v2.1-12b-instruct'})),
    'kilo': ('KILO_API_KEY', frozenset({kilo_catalog.MODEL})),
    'nvidia': ('NVIDIA_API_KEY', frozenset({'openai/gpt-oss-120b', 'meta/llama-3.3-70b-instruct', 'qwen/qwen3-coder-480b-a35b-instruct'})),
    'sambanova': ('SAMBANOVA_API_KEY', frozenset({'gpt-oss-120b'})),
    'cloudflare': ('CLOUDFLARE_API_TOKEN', frozenset({'@cf/google/gemma-4-26b-a4b-it'})),
}
OVH_FREE_MODELS = frozenset(ovh_catalog.MODEL_DETAILS)
ENV = re.compile(r'^[A-Z][A-Z0-9_]{0,95}$')
MAX_BODY = 262_144
MAX_RESPONSE = 2_000_000
ALIASES = ('auto', 'free', 'local')
PUBLIC_ONLY_PROVIDERS = frozenset({'openrouter', 'kilo', 'ovh', 'zai', 'typhoon', 'google', 'omniroute', 'groq', 'cloudflare'})
CURRENT_FREE_MODELS = {
    'groq': ('GROQ_API_KEY', frozenset({'openai/gpt-oss-20b', 'openai/gpt-oss-120b'})),
    'google': ('GOOGLE_API_KEY', frozenset({'gemini-3.5-flash-lite', 'gemini-3.8-flash'})),
}
OMNIROUTE_FREE_MODELS = frozenset({'aihorde/koboldcpp/Qwen3-8B'})
QUARANTINED_PROVIDERS = frozenset({
    'cerebras', 'google', 'sambanova', 'nvidia', 'zai', 'typhoon',
})


def requires_public_scope(route):
    """Return whether this route requires the caller's public-data attestation."""
    provider = route.get('provider')
    return provider in PUBLIC_ONLY_PROVIDERS and (provider != 'openrouter' or route.get('stage') == 1)


class HTTPProblem(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status, self.code = status, code


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _loopback(host):
    if host == 'localhost':
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _limit(env, name, default, low, high):
    raw = env.get(name) or str(default)
    if not isinstance(raw, str) or not re.fullmatch(r'[0-9]{1,14}', raw):
        raise ValueError(f'Invalid integer: {name}')
    n = int(raw)
    if not low <= n <= high:
        raise ValueError(f'Out of range: {name}')
    return n


def _ollama_base(raw):
    p = urllib.parse.urlsplit(raw)
    if p.scheme not in ('http', 'https') or not p.hostname or p.username or p.password or p.query or p.fragment:
        raise ValueError('Invalid OLLAMA_BASE_URL')
    if not (_loopback(p.hostname) or p.hostname in ('ollama', 'host.docker.internal')):
        # Local or explicitly private numeric host; do not send private-scope prompts to public DNS.
        try:
            ip = ipaddress.ip_address(p.hostname)
        except ValueError:
            raise ValueError('Ollama host must be loopback, a private IP, ollama or host.docker.internal') from None
        if not ip.is_private or ip.is_unspecified or ip.is_link_local:
            raise ValueError('Ollama host must be private')
    if p.path.rstrip('/') not in ('', '/v1'):
        raise ValueError('OLLAMA_BASE_URL path must be empty or /v1')
    return urllib.parse.urlunsplit((p.scheme, p.netloc, '/v1', '', ''))


def _omniroute_base(raw):
    try:
        p = urllib.parse.urlsplit(raw)
        port = p.port
    except (TypeError, ValueError):
        raise ValueError('Invalid OMNIROUTE_BASE_URL') from None
    if p.scheme not in ('http', 'https') or not p.hostname or p.username or p.password or p.query or p.fragment:
        raise ValueError('Invalid OMNIROUTE_BASE_URL')
    if p.path.rstrip('/') not in ('', '/v1'):
        raise ValueError('OMNIROUTE_BASE_URL path must be empty or /v1')
    if p.scheme == 'http' and p.hostname not in ('localhost', 'omniroute', 'host.docker.internal'):
        try:
            ip = ipaddress.ip_address(p.hostname)
        except ValueError:
            raise ValueError('Public OmniRoute endpoints require HTTPS') from None
        if not (ip.is_loopback or (ip.is_private and not ip.is_unspecified and not ip.is_link_local)):
            raise ValueError('Public OmniRoute endpoints require HTTPS')
    if port is not None and not 1 <= port <= 65535:
        raise ValueError('Invalid OMNIROUTE_BASE_URL port')
    return urllib.parse.urlunsplit((p.scheme, p.netloc, '/v1', '', ''))


def _reject_constant(_):
    raise ValueError('Non-JSON numeric constant')


def http_json(url, payload, token, timeout, extra_headers=None):
    # No redirect and no ambient proxy for private Ollama requests (or BYOK traffic).
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    headers = {'Accept': 'application/json', 'User-Agent': 'FreeRouteHunter/2.1'}
    if extra_headers:
        headers.update(extra_headers)
    if token:
        headers['Authorization'] = 'Bearer ' + token
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode()
        headers['Content-Type'] = 'application/json'
    try:
        with opener.open(urllib.request.Request(url, data=data, headers=headers), timeout=timeout) as response:
            raw = response.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE:
                return 502, None, None
            try:
                return response.status, json.loads(raw, parse_constant=_reject_constant), None
            except (ValueError, UnicodeError, RecursionError):
                return 502, None, None
    except urllib.error.HTTPError as error:
        return error.code, None, error.headers.get('Retry-After') if error.headers else None
    except (OSError, ValueError):
        return 599, None, None


def _retry_after(raw):
    try:
        seconds = float(raw)
    except (TypeError, ValueError):
        try:
            seconds = (parsedate_to_datetime(raw) - datetime.now(timezone.utc)).total_seconds()
        except (TypeError, ValueError, OverflowError):
            seconds = 0
    return min(3600, max(0, seconds)) if math.isfinite(seconds) else 0


def valid_local_schema(value, schema):
    """Bounded local Draft 2020-12 validation; never resolve remote references."""
    try:
        from jsonschema import Draft202012Validator
        from referencing import Registry
        if not isinstance(schema, (dict, bool)):
            return False
        if len(json.dumps(schema).encode()) > 32768:
            return False
        stack = [(schema, 0)]
        count = 0
        while stack:
            node, depth = stack.pop()
            count += 1
            if count > 2048 or depth > 32:
                return False
            if isinstance(node, dict):
                # Reject external references and resource identifiers; keep local pointers.
                if any(k in node for k in ('$id', '$dynamicRef', '$recursiveRef', '$schema')):
                    return False
                if '$ref' in node and (not isinstance(node['$ref'], str) or not node['$ref'].startswith('#/')):
                    return False
                # Avoid unbounded regex evaluation on untrusted output.
                if any(k in node for k in ('pattern', 'patternProperties')):
                    return False
                stack.extend((v, depth+1) for v in node.values())
            elif isinstance(node, list):
                stack.extend((v, depth+1) for v in node)
        Draft202012Validator.check_schema(schema)
        return Draft202012Validator(schema, registry=Registry()).is_valid(value)
    except Exception:
        # Missing dependency, invalid schema, unresolved reference or recursion:
        # do not report an unverified response as valid.
        return False


def valid_completion(response, payload):
    """Validate observable response contracts, not subjective factual quality."""
    if not isinstance(response, dict) or response.get('error'):
        return False
    choices = response.get('choices')
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
        return False
    choice = choices[0]
    message = choice.get('message')
    if not isinstance(message, dict) or message.get('role', 'assistant') != 'assistant':
        return False
    if choice.get('finish_reason') in ('content_filter', 'error'):
        return False
    content = message.get('content')
    calls = message.get('tool_calls')
    requested = payload.get('tools') or []
    tool_choice = payload.get('tool_choice')
    allowed = {t['function'].get('name') for t in requested
               if isinstance(t, dict) and isinstance(t.get('function'), dict)
               and isinstance(t['function'].get('name'), str)}
    if calls:
        if not isinstance(calls, list) or not allowed or tool_choice == 'none':
            return False
        ids = set()
        for call in calls:
            if not isinstance(call, dict) or call.get('type') != 'function':
                return False
            id_, fn = call.get('id'), call.get('function')
            if not isinstance(id_, str) or not id_ or id_ in ids or not isinstance(fn, dict):
                return False
            ids.add(id_)
            name, args = fn.get('name'), fn.get('arguments')
            if not isinstance(name, str) or name not in allowed or not isinstance(args, str):
                return False
            if isinstance(tool_choice, dict) and name != (tool_choice.get('function') or {}).get('name'):
                return False
            try:
                parsed_args = json.loads(args, parse_constant=_reject_constant)
                if not isinstance(parsed_args, dict):
                    return False
                spec = next(t['function'] for t in requested if isinstance(t, dict) and isinstance(t.get('function'), dict) and t['function'].get('name') == name)
                if 'parameters' in spec and not valid_local_schema(parsed_args, spec['parameters']):
                    return False
            except (ValueError, RecursionError):
                return False
        return True
    if tool_choice == 'required' or isinstance(tool_choice, dict):
        return False
    if not isinstance(content, str) or not content.strip():
        return False
    fmt = payload.get('response_format')
    if isinstance(fmt, dict) and fmt.get('type') in ('json_object', 'json_schema'):
        if choice.get('finish_reason') == 'length':
            return False
        try:
            parsed = json.loads(content, parse_constant=_reject_constant)
        except (ValueError, RecursionError):
            return False
        if fmt['type'] == 'json_object' and not isinstance(parsed, dict):
            return False
        if fmt['type'] == 'json_schema':
            contract = fmt.get('json_schema')
            if not isinstance(contract, dict) or 'schema' not in contract:
                return False
            if not valid_local_schema(parsed, contract['schema']):
                return False
    return True


class Budget:
    """Atomic daily upper-bound reservations. No refund on retry or ambiguous delivery."""
    def __init__(self, path, limit, *, dsn=None):
        self.dsn = dsn
        self.path, self.limit = path, limit
        with connect(path, timeout=5, dsn=self.dsn) as conn:
            conn.execute('CREATE TABLE IF NOT EXISTS router_reservations (day TEXT PRIMARY KEY, micro_usd INTEGER NOT NULL)')

    def reserve(self, amount):
        if not 0 < amount <= self.limit:
            return False
        day = datetime.now(timezone.utc).date().isoformat()
        with connect(self.path, timeout=5, dsn=self.dsn) as conn:
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute('SELECT micro_usd FROM router_reservations WHERE day=?', (day,)).fetchone()
            if (row[0] if row else 0) + amount > self.limit:
                return False
            conn.execute('INSERT INTO router_reservations VALUES (?,?) ON CONFLICT(day) DO UPDATE SET micro_usd=micro_usd+excluded.micro_usd',
                         (day, amount))
            return True


class UnifiedRouter:
    def __init__(self, config, db_path, *, env=None, transport=http_json, monotonic=time.monotonic):
        self.capabilities = capability_manifest(config)
        self.env = os.environ if env is None else env
        self.transport, self.mono = transport, monotonic
        self.key = self.env.get('MASTER_ROUTER_KEY', '')
        self.keyless = self.env.get('ROUTER_ALLOW_UNAUTHENTICATED_LOCALHOST') == 'true'
        self.prepaid = self.env.get('ROUTER_ENABLE_PREPAID') == 'true'
        self.confirmed_cloud = self.env.get('ROUTER_CLOUD_FREE_ACCOUNT_CONFIRMED') == 'true'
        self.openrouter_free_confirmed = self.env.get('ROUTER_OPENROUTER_FREE_CONFIRMED') == 'true'
        self.ollama = _ollama_base(self.env.get('OLLAMA_BASE_URL') or 'http://127.0.0.1:11434')
        self.omniroute = _omniroute_base(self.env.get('OMNIROUTE_BASE_URL') or 'http://127.0.0.1:20128/v1')
        self.deadline = _limit(self.env, 'ROUTER_REQUEST_DEADLINE_S', 75, 4, 240)
        self.cloud_timeout = _limit(self.env, 'ROUTER_CLOUD_TIMEOUT_S', 12, 4, 45)
        self.omniroute_timeout = _limit(self.env, 'ROUTER_OMNIROUTE_TIMEOUT_S', 45, 4, 45)
        self.local_first = self.env.get('ROUTER_LOCAL_FIRST') == 'true'
        self.balance_free = self.env.get('ROUTER_BALANCE_FREE_QUOTA') == 'true'
        self.ovh_catalog_lock = threading.Lock()
        self.ovh_catalog_checked_at = float('-inf')
        self.ovh_catalog_verified = None
        self.ovh_catalog_bases = {}
        self.require_local_inventory = self.env.get('ROUTER_OLLAMA_REQUIRE_INSTALLED') == 'true'
        self.inventory_lock = threading.Lock()
        self.inventory_at = float('-inf')
        self.inventory_state = 'unknown'
        self.inventory_models = frozenset()
        self.inventory_sizes = {}
        self.smart_tasks = self.env.get('ROUTER_SMART_TASKS') == 'true'
        self.local_guard = LocalGuard(_limit(self.env,'ROUTER_LOCAL_MAX_PARALLEL',1,1,8),
                                      _limit(self.env,'ROUTER_LOCAL_RAM_BUDGET_MIB',0,0,1048576),
                                      self.env.get('ROUTER_OLLAMA_COLOCATED') == 'true')
        self.resource_guard_enabled = self.env.get('ROUTER_RESOURCE_GUARD') == 'true'
        self.last_local_gpu = None
        self.max_output = _limit(self.env, 'ROUTER_MAX_OUTPUT_TOKENS', 2048, 1, 32768)
        self.max_paid_input = _limit(self.env, 'ROUTER_PAID_MAX_INPUT_TOKENS', 8192, 1, 131072)
        self.state_dsn = self.env.get('ROUTER_STATE_DATABASE_URL', '')
        if self.env.get('RENDER') == 'true' or self.env.get('ROUTER_REQUIRE_POSTGRES') == 'true':
            if not self.state_dsn.strip():
                raise ValueError('Persistent PostgreSQL state is required for cloud deployment')
        if self.env.get('ROUTER_STRICT_FREE_ONLY') == 'true' and self.prepaid:
            raise ValueError('Prepaid must remain disabled in strict free-only deployment')
        if self.env.get('RENDER') == 'true' or self.env.get('ROUTER_REQUIRE_POSTGRES') == 'true':
            if self.keyless or len(self.key.strip()) < 32 or self.key != self.key.strip():
                raise ValueError('Cloud deployment requires a non-keyless master key of at least 32 characters')
        self.quota_store = QuotaStore(db_path, dsn=self.state_dsn)
        self.circuits = CircuitStore(db_path, dsn=self.state_dsn)
        self.budget = Budget(db_path, _limit(self.env, 'ROUTER_DAILY_BUDGET_MICRO_USD', 0, 0, 1_000_000_000), dsn=self.state_dsn)
        if self.prepaid and self.budget.limit == 0:
            raise ValueError('Prepaid requires a positive ROUTER_DAILY_BUDGET_MICRO_USD')
        self.routes = {}
        self.states = {}
        self.active = None
        self.observed = {}
        self.startup_probes = {}
        self.gateway_acceptance = None
        self.tool_acceptance = None
        self.catalog = ()
        self.catalog_lock = threading.Lock()
        self.dynamic_free = self.env.get('ROUTER_DYNAMIC_FREE_FALLBACK') == 'true'
        self.dynamic_limit = _limit(self.env, 'ROUTER_DYNAMIC_FREE_LIMIT', 8, 1, 16)
        self.catalog_at = float('-inf')
        self.catalog_db = str(db_path)
        with connect(self.catalog_db, timeout=5, dsn=self.state_dsn) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS free_model_catalog (provider TEXT PRIMARY KEY, fetched_at REAL NOT NULL, models TEXT NOT NULL)")
        self.lock = threading.RLock()
        self.slots = threading.BoundedSemaphore(_limit(self.env, 'ROUTER_MAX_INFLIGHT', 4, 1, 32))
        rows = config.get('unified_proxy', {}).get('routes', [])
        if not isinstance(rows, list) or not rows or len(rows) > 40:
            raise ValueError('unified_proxy.routes must contain 1–40 routes')
        for src in rows:
            if not isinstance(src, dict):
                raise ValueError('Proxy route must be an object')
            r = dict(src)
            id_, p, stage, model = (r.get(k) for k in ('id', 'provider', 'stage', 'model'))
            if (not isinstance(id_, str) or not ID.fullmatch(id_) or id_ in self.routes or id_ in ALIASES or
                    type(stage) is not int or stage not in TYPE_STAGE or not isinstance(p, str) or p not in TYPE_STAGE[stage] or
                    TYPE_STAGE[stage][p] != r.get('provider_type') or
                    r.get('cost_tier') != ('prepaid_payg' if stage == 3 else 'free') or
                    not isinstance(model, str) or (model and not (ID.fullmatch(model) or (p == 'cloudflare' and model in ADDITIONAL_FREE['cloudflare'][1])))):
                raise ValueError('Invalid proxy route metadata')
            if p != 'ollama' and not ENV.fullmatch(str(r.get('key_env', ''))):
                raise ValueError('Invalid BYOK environment name')
            if p in ADDITIONAL_FREE:
                expected_key, allowed_models = ADDITIONAL_FREE[p]
                if r.get('key_env') != expected_key or model not in allowed_models:
                    raise ValueError('Additional free provider model or key is not allowlisted')
            if p == 'ovh' and (r.get('key_env') != 'OVH_ANONYMOUS_UNUSED' or model not in OVH_FREE_MODELS):
                raise ValueError('OVH anonymous model is not allowlisted')
            if stage == 1 and p == 'openrouter' and not (model == 'openrouter/free' or model.endswith(':free')):
                raise ValueError('OpenRouter free stage must use an explicitly free model')
            if stage < 3 and not model:
                raise ValueError('A zero-cost route needs a model')
            if stage == 3:
                prefix = str(r.get('price_env_prefix', ''))
                if not ENV.fullmatch(prefix):
                    raise ValueError('Invalid price environment prefix')
                r['input_price'] = _limit(self.env, prefix+'_PRICE_INPUT_MICRO_USD_PER_MTOK', 0, 0, 10**12)
                r['output_price'] = _limit(self.env, prefix+'_PRICE_OUTPUT_MICRO_USD_PER_MTOK', 0, 0, 10**12)
            self.routes[id_] = r

    def _ovh_catalog_allows(self, model):
        if model not in OVH_FREE_MODELS:
            return False
        with self.ovh_catalog_lock:
            now = self.mono()
            ttl = 300 if self.ovh_catalog_verified else 30
            if now - self.ovh_catalog_checked_at < ttl:
                return model in (self.ovh_catalog_verified or ())
            verified = ovh_catalog.available_free_models()
            if not isinstance(verified, dict):
                verified = {}
            self.ovh_catalog_verified = frozenset(
                candidate for candidate, base in verified.items()
                if candidate in OVH_FREE_MODELS and base == ovh_catalog.base_url_for(candidate)
            )
            self.ovh_catalog_bases = {candidate: ovh_catalog.base_url_for(candidate)
                                      for candidate in self.ovh_catalog_verified}
            self.ovh_catalog_checked_at = self.mono()
            return model in self.ovh_catalog_verified

    def _configured(self, r):
        if r['stage'] == 3 and not (self.prepaid and r['input_price'] and r['output_price']):
            return False
        provider = r['provider']
        if provider == 'openrouter' and r['stage'] == 1 and not self.openrouter_free_confirmed:
            return False
        if provider == 'omniroute':
            if self.env.get('ROUTER_OMNIROUTE_ENABLED') != 'true' or not self.env.get('OMNIROUTE_API_KEY'):
                return False
            if r['stage'] == 3 and r['model'].lower() == 'auto':
                return False
            if r['stage'] == 1 and (
                self.env.get('ROUTER_OMNIROUTE_FREE_CONFIRMED') != 'true' or
                r['model'] not in OMNIROUTE_FREE_MODELS
            ):
                return False
        if provider in QUARANTINED_PROVIDERS:
            return False
        if provider in CURRENT_FREE_MODELS:
            key, models = CURRENT_FREE_MODELS[provider]
            if r.get('key_env') != key or r['model'] not in models:
                return False
        if r['id'] in ('ollama-coder-tiny', 'ollama-coder-light',
                       'ollama-qwen3-tiny', 'ollama-qwen3-light', 'ollama-qwen3-4b',
                       'ollama-gemma3-light', 'ollama-deepseek-light') and self.env.get('ROUTER_OLLAMA_EXTRA_MODELS') != 'true':
            return False
        if provider == 'ollama' and 'cloud' in r['model'].lower():
            return False
        # These pinned anonymous public routes have independent opt-ins; they do not
        # unlock account-based providers or remove the public-only request gate.
        anonymous_kilo = (provider == 'kilo' and self.env.get('ROUTER_KILO_ANONYMOUS_FREE') == 'true')
        anonymous_ovh = (provider == 'ovh' and self.env.get('ROUTER_OVH_ANONYMOUS_TEST_ONLY') == 'true')
        # The pinned OmniRoute no-auth model is gated separately above; it does not
        # need a provider-account confirmation and must not enable unrelated routes.
        if r['stage'] == 1 and provider not in ('openrouter', 'omniroute') and not (self.confirmed_cloud or anonymous_kilo or anonymous_ovh):
            return False
        if provider in ADDITIONAL_FREE:
            if provider == 'kilo' and anonymous_kilo:
                if self.env.get('ROUTER_KILO_PUBLIC_PROMPTS_ONLY') != 'true':
                    return False
            else:
                if self.env.get('ROUTER_' + provider.upper() + '_FREE_ACCOUNT_CONFIRMED') != 'true':
                    return False
                if provider == 'nvidia' and self.env.get('ROUTER_NVIDIA_DEVELOPMENT_ONLY') != 'true':
                    return False
                if provider == 'kilo' and self.env.get('ROUTER_KILO_PUBLIC_PROMPTS_ONLY') != 'true':
                    return False
            if provider == 'cloudflare' and not re.fullmatch(r'[0-9a-fA-F]{32}', self.env.get('CLOUDFLARE_ACCOUNT_ID', '')):
                return False
        if provider == 'ovh':
            return (anonymous_ovh and r.get('key_env') == 'OVH_ANONYMOUS_UNUSED' and
                    r['model'] in OVH_FREE_MODELS and self._ovh_catalog_allows(r['model']))
        if provider == 'kilo' and not kilo_catalog.is_zero_cost_available(r['model']):
            return False
        if provider == 'kilo' and self.env.get('ROUTER_KILO_ANONYMOUS_FREE') == 'true':
            return bool(r['model'])
        return bool(r['model'] and (provider == 'ollama' or self.env.get(r['key_env'])))

    def authorized(self, value, peer):
        if self.key:
            return hmac.compare_digest(str(value).encode(), ('Bearer '+self.key).encode())
        return self.keyless and _loopback(peer)

    def _public(self, r, latency=None):
        return {'id': r['id'], 'provider': r['provider'], 'stage': r['stage'], 'costTier': r['cost_tier'],
                'local': r['stage'] == 2, 'latencyMs': latency}

    def route_status(self):
        """Authenticated configuration/attempt evidence, not an upstream health probe."""
        free = [r for r in self.routes.values() if r['stage'] < 3]
        limits = {r['provider']: self._free_quota(r) for r in free if r['stage'] == 1}
        quotas = self.quota_store.snapshot(limits.values())
        inventory = self._local_inventory()
        with self.lock:
            rows = []
            for r in free:
                quota = quotas.get('provider:' + r['provider'])
                configured = self._configured(r)
                observed = self.observed.get(r['id'])
                rows.append({**self._public(r), 'configured': configured,
                             'installedLocally': (self._local_model_id(r['model']) in inventory[1]
                                                  if r['stage'] == 2 and inventory[0] == 'ok' else None),
                             'eligibleLocally': bool(configured and self._inventory_allows(r, inventory) and self._available(r) and
                                                     (quota is None or quota['eligible'])),
                             'publicOnly': r['provider'] in PUBLIC_ONLY_PROVIDERS,
                             'quarantined': r['provider'] in QUARANTINED_PROVIDERS,
                             'lastObserved': dict(observed) if observed else None})
            return {'schemaVersion': 1, 'liveProbePerformed': False,
                    'observationsSinceProcessStart': True,
                    'startupPublicProbes': [dict(self.startup_probes[p]) for p in sorted(self.startup_probes)],
                    'gatewayAcceptance': dict(self.gateway_acceptance) if self.gateway_acceptance else None,
                    'toolAcceptance': dict(self.tool_acceptance) if self.tool_acceptance else None,
                    'quotaBalancingEnabled': self.balance_free,
                    'dynamicPublicFallbackEnabled': self.dynamic_free,
                    'dynamicPublicFallbackLimit': self.dynamic_limit,
                    'omnimeshEnabled': mesh_bridge.mesh_settings(self.env)['enabled'],
                    'omnimeshModes': list(mesh_bridge.MESH_MODES),
                    'localInventoryState': inventory[0],
                    'smartTaskRoutingEnabled': self.smart_tasks,
                    'resourceGuardEnabled': self.resource_guard_enabled,
                    'localResources': self.local_guard.status() if self.resource_guard_enabled else None,
                    'lastLocalGpuObservation': self.last_local_gpu,
                    'prepaidEnabled': self.prepaid,
                    'providers': [{'provider': p, **quotas[limits[p][0]]} for p in sorted(limits)],
                    'routes': rows}

    def run_startup_public_probes(self):
        """Opt-in fixed public tests; never enable ordinary traffic or accept prompt input."""
        if self.env.get('ROUTER_STARTUP_PUBLIC_PROBE') != 'true' or self.prepaid:
            return []
        from scripts.probe_anonymous import probe
        results = []
        for provider, route_id in (('kilo', 'kilo-free'), ('ovh', 'ovh-olala-free')):
            row = self.routes.get(route_id)
            if row is None or row['provider'] != provider or row['stage'] != 1:
                continue
            result = {'provider': provider, 'inferenceVerified': False, 'credentialsSent': False}
            try:
                # One startup attempt per rolling day, persisted across restarts and replicas.
                scope, rpm, rpd = self._free_quota(row)
                if (not self.quota_store.reserve('startup-probe:' + provider, 1, 1, 0)
                        or not self.quota_store.reserve(scope, rpm, rpd, .15)):
                    result['state'] = 'quota_or_cooldown'
                else:
                    result = {**probe(provider, transport=self.transport), 'state': 'attempted'}
                    status = result['httpStatus']
                    if status == 429:
                        self.quota_store.cooldown(scope, max(60, result['retryAfterSeconds']))
                    elif status in (401, 402, 403, 451):
                        self.quota_store.cooldown(scope, 900)
            except (OSError, ValueError, sqlite3.Error, StateUnavailable, TimeoutError):
                result['state'] = 'state_or_transport_unavailable'
            result['at'] = datetime.now(timezone.utc).isoformat()
            with self.lock:
                self.startup_probes[provider] = result.copy()
            print('FRH_PUBLIC_PROBE ' + json.dumps(result, sort_keys=True, allow_nan=False), flush=True)
            results.append(result)
        return results

    def run_gateway_acceptance(self, port):
        """One opt-in, quota-bounded real HTTP acceptance on the local ingress."""
        if self.env.get('ROUTER_STARTUP_GATEWAY_ACCEPTANCE') != 'true' or self.prepaid:
            return None
        result = {'provider': 'kilo', 'route': 'kilo-free', 'authRejected': False,
                  'privateRejected': False, 'passes': 0, 'inferenceVerified': False}
        try:
            row = self.routes.get('kilo-free')
            if not self.key or not row or not self._configured(row):
                result['state'] = 'not_configured'
            elif not self.quota_store.reserve('startup-gateway-acceptance:kilo', 1, 1, 0):
                result['state'] = 'quota_or_cooldown'
            else:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
                url = 'http://127.0.0.1:' + str(port) + '/v1/chat/completions'
                payload = {'model': 'kilo-free', 'messages': [
                    {'role': 'user', 'content': 'Reply with a short greeting.'}],
                    'max_tokens': 256, 'stream': False}
                def request(auth, public):
                    headers = {'Content-Type': 'application/json'}
                    if auth:
                        headers['Authorization'] = 'Bearer ' + self.key
                    if public:
                        headers['X-Route-Hunter-Public-Only'] = '1'
                    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                                 headers=headers, method='POST')
                    try:
                        with opener.open(req, timeout=60) as response:
                            raw = response.read(MAX_RESPONSE + 1)
                            reply = json.loads(raw) if len(raw) <= MAX_RESPONSE else None
                            return response.status, reply, response.headers
                    except urllib.error.HTTPError as error:
                        with error:
                            return error.code, None, {}
                result['authRejected'] = request(False, True)[0] == 401
                result['privateRejected'] = request(True, False)[0] == 403
                result['state'] = 'attempted'
                if result['authRejected'] and result['privateRejected']:
                    for _ in range(2):
                        status, reply, meta = request(True, True)
                        result['httpStatus'] = status
                        if (status != 200 or meta.get('X-Route-Hunter-Provider') != 'kilo'
                                or meta.get('X-Route-Hunter-Cost-Tier') != 'free'
                                or meta.get('X-Route-Hunter-Route-Id') != 'kilo-free'
                                or meta.get('X-Route-Hunter-Stage') != '1'
                                or not valid_completion(reply, payload)):
                            break
                        result['passes'] += 1
                    result['inferenceVerified'] = result['passes'] == 2
        except (OSError, ValueError, sqlite3.Error, StateUnavailable, TimeoutError):
            result['state'] = 'state_or_transport_unavailable'
        result['at'] = datetime.now(timezone.utc).isoformat()
        with self.lock:
            self.gateway_acceptance = result.copy()
        print('FRH_GATEWAY_ACCEPTANCE ' + json.dumps(result, sort_keys=True, allow_nan=False), flush=True)
        return result

    def run_tool_acceptance(self, port):
        """One explicit, persisted, two-pass production tools-only HTTP check."""
        if self.env.get('ROUTER_STARTUP_TOOL_ACCEPTANCE') != 'true' or self.prepaid:
            return None
        result = {'passes': 0, 'toolsVerified': False, 'ttsVerified': False,
                  'inferenceVerified': False, 'devToolsVerified': False, 'smartRuntimeVerified': False}
        try:
            if not self.key or self.keyless:
                result['state'] = 'not_configured'
            elif not self.quota_store.reserve('startup-tool-acceptance:v2', 1, 1, 0):
                result['state'] = 'quota_or_cooldown'
            else:
                from scripts.verify_gateway import verify
                evidence = verify('http://127.0.0.1:' + str(port), self.key,
                                  require_inference=False, require_tts=True, require_dev_tools=True,
                                  require_smart_runtime=self.smart_tasks and self.resource_guard_enabled and self.balance_free)
                passes = evidence['passes']
                result.update(state='attempted', passes=len(passes),
                              toolsVerified=len(passes)==2 and all(p['tools_verified'] for p in passes),
                              ttsVerified=len(passes)==2 and all(p['tts_verified'] for p in passes),
                              devToolsVerified=len(passes)==2 and all(p['dev_tools_verified'] for p in passes),
                              smartRuntimeVerified=len(passes)==2 and all(p.get('smart_runtime_verified',False) for p in passes))
        except Exception:
            # This diagnostic must never expose an exception containing a secret,
            # request content, or generated audio; no automatic retry.
            result['state'] = 'verification_failed'
        result['at'] = datetime.now(timezone.utc).isoformat()
        with self.lock:
            self.tool_acceptance = result.copy()
        print('FRH_TOOL_ACCEPTANCE ' + json.dumps(result, sort_keys=True, allow_nan=False), flush=True)
        return result

    def health(self):
        inventory = self._local_inventory()
        with self.lock:
            stages = []
            for stage, name in ((1,'cloud_free'),(2,'ollama_local'),(3,'prepaid')):
                count = sum(self._configured(r) and self._inventory_allows(r, inventory) and self._available(r) for r in self.routes.values() if r['stage'] == stage)
                stages.append({'stage': stage, 'name': name, 'ready': bool(count), 'readyCount': count})
            return {'ok': True, 'activeRoute': self.active, 'stages': stages, 'prepaidEnabled': self.prepaid}

    @staticmethod
    def _local_model_id(model):
        if not isinstance(model, str) or not ID.fullmatch(model) or 'cloud' in model.lower():
            return None
        return model if ':' in model.rsplit('/', 1)[-1] else model + ':latest'

    def _local_inventory(self):
        """Read installed model metadata from the configured private Ollama host."""
        if not self.require_local_inventory:
            return 'disabled', frozenset()
        # Separate lock; do not hold general router lock during network I/O.
        if not self.inventory_lock.acquire(blocking=False):
            return 'refreshing', frozenset()
        try:
            now = self.mono()
            ttl = 60 if self.inventory_state == 'ok' else 10
            if 0 <= now - self.inventory_at < ttl:
                return self.inventory_state, self.inventory_models
            self.inventory_models = frozenset()
            self.inventory_sizes = {}
            self.inventory_state = 'unavailable'
            try:
                status, response, _ = self.transport(self.ollama[:-3] + '/api/tags', None, '', 2)
                if status == 200 and isinstance(response, dict) and isinstance(response.get('models'), list):
                    installed = set()
                    for row in response['models'][:2000]:
                        if not isinstance(row, dict) or row.get('remote_model') or row.get('remote_host'):
                            continue
                        model = self._local_model_id(row.get('name') or row.get('model'))
                        if model:
                            installed.add(model)
                            size = row.get('size')
                            if type(size) is int and 0 < size < 2**50:
                                self.inventory_sizes[model] = size
                    self.inventory_models = frozenset(installed)
                    self.inventory_state = 'ok'
            except (OSError, ValueError, TypeError):
                pass
            finally:
                self.inventory_at = self.mono()
            return self.inventory_state, self.inventory_models
        finally:
            self.inventory_lock.release()

    def _inventory_allows(self, r, inventory):
        return (r['stage'] != 2 or not self.require_local_inventory or
                (inventory[0] == 'ok' and self._local_model_id(r['model']) in inventory[1]))

    def _observe_gpu(self, r):
        # Ollama reports resident VRAM, not available VRAM or proof of GPU execution.
        try:
            status, data, _ = self.transport(self.ollama[:-3]+'/api/ps',None,'',2)
            models = data.get('models') if isinstance(data,dict) else None
            if status==200 and isinstance(models,list):
                for row in models[:100]:
                    if not isinstance(row,dict): continue
                    if self._local_model_id(row.get('name') or row.get('model')) != self._local_model_id(r['model']): continue
                    size=row.get('size_vram')
                    if type(size) is int and 0<=size<2**50:
                        self.last_local_gpu={'route':r['id'],'residentVramBytes':size,
                                             'at':datetime.now(timezone.utc).isoformat()}
                        return
        except (OSError,ValueError,TypeError):
            pass

    def _available(self, r):
        return self.mono() >= self.states.get(r['id'], (0, 0, 0))[1]

    def _discovery(self):
        if not self.openrouter_free_confirmed or not self.env.get('OPENROUTER_API_KEY'):
            return ()
        # Serialize discovery separately from inference and route status.
        # Never authorize expired catalog entries.
        with self.catalog_lock:
            now = time.time()
            with connect(self.catalog_db, timeout=5, dsn=self.state_dsn) as conn:
                row = conn.execute("SELECT fetched_at, models FROM free_model_catalog WHERE provider='openrouter'").fetchone()
            if row and 0 <= now-row[0] < 900:
                try:
                    models = json.loads(row[1])
                    if isinstance(models, list) and all(isinstance(m, str) and ID.fullmatch(m) and m.endswith(':free') for m in models):
                        return tuple(models[:50])
                except (ValueError, TypeError):
                    pass
            if self.mono() - self.catalog_at < 60:
                return ()
            self.catalog_at = self.mono()
            status, response, _ = self.transport(BASES['openrouter']+'/models?max_price=0', None, '', 4)
            if status != 200 or not isinstance(response, dict) or not isinstance(response.get('data'), list):
                return ()
            ids = []
            seen = set()
            if len(response['data']) > 2000:
                return ()
            for m in response['data']:
                if not isinstance(m,dict) or not isinstance(m.get('id'),str):
                    return ()
                if m['id'] in seen:
                    return ()  # contradictory duplicate prices must fail closed
                seen.add(m['id'])
                if not eligible(m):
                    continue
                model = m['id']
                if ID.fullmatch(model) and model.endswith(':free'):
                    ids.append(model)
            self.catalog = tuple(sorted(set(ids))[:50])
            with connect(self.catalog_db, timeout=5, dsn=self.state_dsn) as conn:
                conn.execute("INSERT INTO free_model_catalog VALUES ('openrouter', ?, ?) ON CONFLICT(provider) DO UPDATE SET fetched_at=excluded.fetched_at, models=excluded.models", (time.time(), json.dumps(self.catalog)))
            return self.catalog

    @staticmethod
    def _dynamic_row(model):
        return {'id':model, 'model':model, 'provider':'openrouter',
                'key_env':'OPENROUTER_API_KEY', 'stage':1, 'cost_tier':'free'}

    def _dynamic_candidates(self, task):
        if (not self.dynamic_free or not self.openrouter_free_confirmed or
                not self.env.get('OPENROUTER_API_KEY')):
            return []
        limit = self._free_quota(self._dynamic_row('openrouter/free'))
        if not self.quota_store.snapshot([limit])[limit[0]]['eligible']:
            return []
        known = {r['model'] for r in self.routes.values() if r['provider']=='openrouter' and r['stage']==1}
        rows = [self._dynamic_row(m) for m in self._discovery()
                if m not in self.routes and m not in known]
        with self.lock:
            rows = [r for r in rows if self._available(r)]
            rows.sort(key=lambda r: (self.states.get(r['id'], (0,0,0))[0],
                                     rank(r,task) if self.smart_tasks else 0,
                                     self.states.get(r['id'], (0,0,0))[2] or 2_000, r['id']))
        return rows[:self.dynamic_limit]

    def models(self, free_only=False, *, public_only=False, local_only=False):
        if local_only and public_only:
            raise HTTPProblem(400, 'conflicting_data_scope')
        explicit_free_only = free_only or local_only
        inventory = self._local_inventory()
        items = [(i, 'route-hunter') for i in (('local',) if local_only else ALIASES)]
        items += [(r['id'], r['provider']) for r in self.routes.values()
                  if self._configured(r) and self._inventory_allows(r, inventory) and
                  (r['stage'] != 3 or not explicit_free_only or
                   (public_only and not free_only and r['provider'] == 'omniroute'))
                  and (public_only or not requires_public_scope(r))
                  and (not local_only or r['stage'] == 2)]
        if public_only and not local_only:
            items += [(model, 'openrouter') for model in self._discovery()]
        return {'object':'list','data':[{'id':i,'object':'model','created':0,'owned_by':p} for i,p in items]}

    def _candidates(self, alias, free_only, *, public_only=False, local_only=False, task='general'):
        if local_only and public_only:
            raise HTTPProblem(400, 'conflicting_data_scope')
        if local_only:
            # Never discover a remote model or send a prompt to a cloud route.
            if alias in ALIASES:
                alias = 'local'
            elif alias not in self.routes or self.routes[alias]['stage'] != 2:
                raise HTTPProblem(403, 'local_only_route_required')
        free_only = free_only or local_only
        if alias in ALIASES:
            rows = list(self.routes.values())
            # Automatic dynamic dispatch is intentionally restricted to explicitly public requests.
            if alias in ('auto','free') and public_only:
                rows += self._dynamic_candidates(task)
        elif alias in self.routes:
            row = self.routes[alias]
            if requires_public_scope(row) and not public_only:
                raise HTTPProblem(403, 'public_data_attestation_required')
            rows = [row]
        elif alias.endswith(':free') and alias in self._discovery():
            rows = [self._dynamic_row(alias)]
        else:
            raise HTTPProblem(404,'model_not_found')
        with self.lock:
            def paid_blocked(r):
                if r['stage'] != 3:
                    return False
                if public_only:
                    return not (r['provider'] == 'omniroute' and not free_only and
                                alias not in ('free', 'local') and
                                self.env.get('ROUTER_OMNIROUTE_ENABLED') == 'true')
                return free_only or alias in ('free', 'local')
            rows = [r for r in rows if self._configured(r) and
                    (public_only or not requires_public_scope(r)) and
                    (alias != 'local' or r['stage']==2) and
                    not paid_blocked(r)]
            ordered = sorted(rows, key=lambda r: (0 if self.local_first and r['stage'] == 2 else r['stage'], self.states.get(r['id'], (0,0,0))[0],
                                                rank(r, task) if self.smart_tasks else 0,
                                                self.states.get(r['id'], (0,0,0))[2] or 2_000))
        if self.require_local_inventory and any(r['stage'] == 2 for r in ordered):
            inventory = self._local_inventory()
            ordered = [r for r in ordered if self._inventory_allows(r, inventory)]
        if not self.balance_free or alias not in ('auto', 'free'):
            return ordered
        # Read-only snapshot for ranking; atomic reserve remains authoritative.
        limits = {r['provider']: self._free_quota(r) for r in ordered if r['stage'] == 1}
        quota = self.quota_store.snapshot(limits.values())
        groups = {}
        for r in ordered:
            if r['stage'] == 1:
                q = quota[limits[r['provider']][0]]
                if q['eligible']:
                    groups.setdefault(r['provider'], []).append(r)
        # Keep independent providers ahead of additional models sharing a quota.
        # Rank by the remaining fraction rather than absolute plan size.
        providers = sorted(groups, key=lambda p: (
            -quota[limits[p][0]]['rpdRemaining'] / max(1, quota[limits[p][0]]['localRpdLimit']),
            -quota[limits[p][0]]['rpmRemaining'] / quota[limits[p][0]]['localRpmLimit']))
        cloud = [groups[p][i] for i in range(max((len(v) for v in groups.values()), default=0))
                 for p in providers if i < len(groups[p])]
        local = [r for r in ordered if r['stage'] == 2]
        paid = [r for r in ordered if r['stage'] == 3]
        return (local + cloud if self.local_first else cloud + local) + paid

    def _record(self, r, success, latency, status=200, retry=None):
        id_ = r['id']
        with self.lock:
            fails, cooldown, ema = self.states.get(id_,(0,0,0))
            self.observed[id_] = {'success': bool(success), 'httpStatus': int(status),
                                  'at': datetime.now(timezone.utc).isoformat()}
            if success:
                self.states[id_] = (0, 0, ema*.7+latency*.3 if ema else latency)
                self.active=self._public(r, round(latency))
            else:
                fails += 1
                cooldown_s = max(60, _retry_after(retry)) if status == 429 else (
                    max(20, _retry_after(retry)) if status == 503 else (min(180, 2**min(fails,7)) if fails>=2 else 0))
                self.states[id_] = (fails, max(cooldown,self.mono()+cooldown_s), ema)

    def _payload(self, request):
        if not isinstance(request, dict):
            raise HTTPProblem(400, 'invalid_request')
        alias = request.get('model','auto')
        messages = request.get('messages')
        stream = request.get('stream', False)
        if not isinstance(alias,str) or not ID.fullmatch(alias) or type(stream) is not bool:
            raise HTTPProblem(400,'invalid_model_or_stream')
        if not isinstance(messages,list) or not 1<=len(messages)<=100 or not all(
            isinstance(m,dict) and m.get('role') in ('system','developer','user','assistant','tool') and
            (m.get('content') is None or isinstance(m.get('content'),(str,list))) for m in messages):
            raise HTTPProblem(400, 'invalid_messages')
        # Strip arbitrary user-selected endpoints, provider overrides, routing plugins, and pricing options.
        allowed = ('messages','tools','tool_choice','response_format','temperature','top_p','stop','seed','parallel_tool_calls')
        payload = {k:request[k] for k in allowed if k in request}
        if 'tools' in payload and (not isinstance(payload['tools'],list) or len(payload['tools'])>30 or not all(
                isinstance(t,dict) and t.get('type')=='function' and isinstance(t.get('function'),dict)
                for t in payload['tools'])):
            raise HTTPProblem(400, 'only_function_tools_supported')
        if 'n' in request and request['n'] != 1:
            raise HTTPProblem(400, 'one_choice_required')
        size = request.get('max_completion_tokens',request.get('max_tokens',self.max_output))
        if type(size) is not int or size < 1:
            raise HTTPProblem(400,'invalid_max_tokens')
        payload['max_tokens'] = min(size,self.max_output)
        payload['stream'] = False
        return alias, payload, stream

    def _reserve(self, r, payload):
        # Conservative UTF-8 byte upper bound + protocol allowance; no media/tool calls on prepaid.
        if payload.get('response_format', {'type':'text'}) not in ({'type':'text'}, {'type':'json_object'}):
            return False
        if set(payload)-{'messages','temperature','top_p','stop','seed','max_tokens','stream','response_format'} or any(
                not isinstance(m.get('content'),str) or set(m)-{'role','content'} for m in payload['messages']):
            return False
        bound = 1024 + len(json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode('utf-8')) + 64*len(payload['messages'])
        if bound > self.max_paid_input:
            return False
        charge = (bound*r['input_price'] + payload['max_tokens']*r['output_price'] + 999_999)//1_000_000
        return self.budget.reserve(charge)

    def _free_quota(self, r):
        provider = r['provider']
        # Conservative local ceilings, not a claim about upstream entitlements.
        defaults = {'openrouter': (20, 50), 'groq': (10, 100), 'omniroute': (2, 20),
                    'cerebras': (10, 100), 'google': (5, 50),
                    'kilo': (5, 30), 'sambanova': (10, 20), 'cloudflare': (5, 30), 'nvidia': (5, 25), 'ovh': (2, 30), 'zai': (5, 50), 'typhoon': (5, 40)}
        rpm, rpd = defaults.get(provider, (10, 50))
        prefix = 'ROUTER_' + provider.upper()
        return ('provider:' + provider,
                _limit(self.env, prefix+'_RPM', rpm, 1, rpm),
                _limit(self.env, prefix+'_RPD', rpd, 1, rpd))

    def chat(self, request, free_only=False, *, public_only=False, local_only=False):
        free_only = free_only or local_only
        alias, payload, stream = self._payload(request)
        try:
            task = classify(payload, request.get('task_hint','auto')) if self.smart_tasks else 'general'
        except (ValueError, AttributeError):
            raise HTTPProblem(400, 'invalid_task_hint') from None
        if not self.slots.acquire(blocking=False):
            raise HTTPProblem(503,'router_busy')
        try:
            deadline=self.mono()+self.deadline
            for r in self._candidates(alias,free_only,public_only=public_only,local_only=local_only,task=task):
                remaining=deadline-self.mono()
                if remaining<=0:
                    break
                with self.lock:
                    if not self._available(r):
                        continue
                if r['provider'] == 'omniroute' and r['model'] in OMNIROUTE_FREE_MODELS:
                    if len(json.dumps(payload['messages'], ensure_ascii=False,
                                      separators=(',', ':')).encode('utf-8')) > 4096:
                        continue
                stage = r['stage']
                circuit_id = r['provider'] + ':' + r['model'] + ':' + str(stage)
                ticket = self.circuits.admit(circuit_id)
                if ticket is None:
                    continue
                if stage == 1:
                    scope, rpm, rpd = self._free_quota(r)
                    if not self.quota_store.reserve(scope, rpm, rpd, .15):
                        self.circuits.abandon(circuit_id, ticket)
                        continue
                if stage==3 and not self._reserve(r,payload):
                    self.circuits.abandon(circuit_id, ticket)
                    continue
                base = (self.ollama if stage == 2 else self.omniroute if r['provider'] == 'omniroute'
                        else self.ovh_catalog_bases.get(r['model'], ovh_catalog.base_url_for(r['model']))
                        if r['provider'] == 'ovh' else BASES[r['provider']])
                if r['provider'] == 'cloudflare':
                    base += '/' + self.env['CLOUDFLARE_ACCOUNT_ID'] + '/ai/v1'
                anonymous_kilo = r['provider'] == 'kilo' and self.env.get('ROUTER_KILO_ANONYMOUS_FREE') == 'true'
                token = '' if stage == 2 or anonymous_kilo or r['provider'] == 'ovh' else self.env[r['key_env']]
                if r['provider'] == 'cloudflare':
                    wire_options = {'rejectIfBusy': True}
                else:
                    wire_options = None
                wire = {**payload,'model':r['model']}
                if r['provider'] == 'kilo':
                    wire['provider'] = {
                        'only': ['upstage'],
                        'data_collection': 'deny',
                        'zdr': True,
                        'allow_fallbacks': False,
                        'max_price': {'prompt': 0, 'completion': 0},
                    }
                if r['provider'] == 'ovh':
                    wire['reasoning_effort'] = 'low'
                if r['provider'] == 'omniroute' and r['model'] in OMNIROUTE_FREE_MODELS:
                    wire['max_tokens'] = min(wire['max_tokens'], 512)
                if wire_options is not None:
                    wire['options'] = wire_options
                if r['provider']=='openrouter' and stage==1:
                    wire['provider']={'max_price': {'prompt':0, 'completion':0, 'request':0},
                                      'allow_fallbacks': False}
                local_ticket = None
                if stage == 2 and self.resource_guard_enabled:
                    local_ticket = self.local_guard.acquire(self.inventory_sizes.get(self._local_model_id(r['model'])))
                    if local_ticket is None:
                        self.circuits.abandon(circuit_id,ticket)
                        continue
                start=self.mono()
                try:
                    upstream_timeout = (18 if stage == 2 else
                                        self.omniroute_timeout if stage == 1 and r['provider'] == 'omniroute' else
                                        self.cloud_timeout if stage == 1 else 9)
                    args = (base+'/chat/completions', wire, token,
                            min(remaining, upstream_timeout))
                    if r['provider'] == 'omniroute':
                        status, response, retry = self.transport(*args, {
                            'X-OmniRoute-No-Cache': 'true',
                            'x-omniroute-no-memory': 'true',
                            'x-omniroute-no-log': 'true',
                        })
                    else:
                        status, response, retry = self.transport(*args)
                except (TimeoutError, OSError):
                    status, response, retry = 599, None, None
                except Exception as exc:
                    logging.getLogger(__name__).warning(
                        'Provider transport failed (%s)', type(exc).__name__
                    )
                    status, response, retry = 599, None, None
                finally:
                    if local_ticket is not None:
                        self.local_guard.release(local_ticket)
                if stage == 1 and status == 429:
                    self.quota_store.cooldown(scope, max(60, _retry_after(retry)))
                elif stage == 1 and status in (401, 402):
                    # An invalid credential or exhausted free/billing entitlement is shared
                    # by this provider's models. Do not spend remaining quota on each model.
                    self.quota_store.cooldown(scope, 900)
                if status in (403,451) or (status==402 and stage==3):
                    # Do not retry a possibly billed/blocked request or evade an explicit upstream restriction.
                    self._record(r,False,(self.mono()-start)*1000,status,retry)
                    self.circuits.complete(circuit_id, ticket, False, status, _retry_after(retry))
                    raise HTTPProblem(status,'upstream_denied_request')
                if status == 200 and valid_completion(response, payload):
                    elapsed=(self.mono()-start)*1000
                    self.circuits.complete(circuit_id, ticket, True)
                    self._record(r,True,elapsed)
                    if stage == 2 and self.resource_guard_enabled and deadline-self.mono()>2:
                        self._observe_gpu(r)
                    return response,{**self._public(r,round(elapsed)), 'task':task},stream
                self.circuits.complete(circuit_id, ticket, False, status, _retry_after(retry))
                self._record(r,False,(self.mono()-start)*1000,status,retry)
            raise HTTPProblem(503,'no_eligible_route')
        finally:
            self.slots.release()


class RouterHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    def __init__(self, address, router):
        host, _ = address
        if not router.key and (not router.keyless or not _loopback(host)):
            raise ValueError('Set MASTER_ROUTER_KEY or explicitly allow loopback-only mode')
        self.router = router
        super().__init__(address, Handler)


class Handler(BaseHTTPRequestHandler):
    server_version = 'FreeRouteHunter/2.1'
    def setup(self):
        super().setup()
        self.connection.settimeout(20)

    def log_message(self, *_):
        # No request paths, messages, credentials, or raw provider errors in logs.
        pass

    def _headers(self,status,size,content_type='application/json',route=None):
        self.send_response(status)
        self.send_header('Content-Type',content_type)
        self.send_header('Content-Length',str(size))
        self.send_header('Cache-Control','no-store')
        if route:
            self.send_header('X-Route-Hunter-Route-Id',route['id'])
            self.send_header('X-Route-Hunter-Provider',route['provider'])
            self.send_header('X-Route-Hunter-Cost-Tier',route['costTier'])
            self.send_header('X-Route-Hunter-Stage',str(route['stage']))
            if 'task' in route:
                self.send_header('X-Route-Hunter-Task',route['task'])
        self.end_headers()

    def _json(self, status, payload, route=None):
        b=json.dumps(payload,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()
        self._headers(status,len(b),route=route)
        self.wfile.write(b)

    def _sse(self, response, route, include_usage):
        choice=response['choices'][0]
        msg=choice['message']
        root={k:response[k] for k in ('id','created','model') if k in response}
        root['object']='chat.completion.chunk'
        deltas=[{'role':'assistant'}]
        if msg.get('content') is not None:
            deltas.append({'content':msg['content']})
        if msg.get('tool_calls'):
            deltas.append({'tool_calls':[dict(t,index=i) for i,t in enumerate(msg['tool_calls']) if isinstance(t,dict)]})
        chunks=[{**root,'choices':[{'index':0,'delta':d,'finish_reason':None}]} for d in deltas]
        chunks.append({**root,'choices':[{'index':0,'delta':{},'finish_reason':choice.get('finish_reason') or 'stop'}]})
        if include_usage and isinstance(response.get('usage'),dict):
            chunks.append({**root,'choices':[],'usage':response['usage']})
        body=(''.join('data: '+json.dumps(c,ensure_ascii=False,separators=(',',':'),allow_nan=False)+'\n\n' for c in chunks)+'data: [DONE]\n\n').encode()
        self._headers(200,len(body),'text/event-stream; charset=utf-8',route)
        self.wfile.write(body)

    def _run(self, method):
        try:
            router=self.server.router
            auth = self.headers.get('Authorization', '')
            limited = not router.authorized(auth, self.client_address[0])
            if limited:
                key = router.env.get('VILLA_TOOLS_TOKEN', '')
                if (not re.fullmatch(r'[a-f0-9]{64}', key) or
                        not hmac.compare_digest(auth.encode(), ('Bearer '+key).encode())):
                    raise HTTPProblem(401,'unauthorized')
                if (method, self.path) not in {
                    ('GET','/v1/capabilities'), ('GET','/v1/tools'), ('POST','/v1/tools/execute')
                }:
                    raise HTTPProblem(403,'tools_only')
            public_only=self.headers.get_all('X-Route-Hunter-Public-Only') == ['1']
            local_header = self.headers.get_all('X-Route-Hunter-Local-Only')
            if local_header is not None and local_header != ['1']:
                raise HTTPProblem(400, 'invalid_local_only_header')
            local_only = local_header == ['1']
            if local_only and self.headers.get_all('X-Route-Hunter-Public-Only') is not None:
                raise HTTPProblem(400, 'conflicting_data_scope')
            free_only=local_only or self.headers.get('X-Route-Hunter-Free-Only')=='1'
            if method=='GET' and self.path=='/health':
                self._json(200,router.health())
            elif method=='GET' and self.path=='/v1/routes/status':
                self._json(200,router.route_status())
            elif method=='GET' and self.path=='/v1/provider-inventory':
                self._json(200,read_snapshot(router.env.get('ROUTER_PROVIDER_INVENTORY_PATH','')))
            elif method=='GET' and self.path=='/v1/capabilities':
                self._json(200,router.capabilities)
            elif method=='GET' and self.path=='/v1/mesh/capabilities':
                self._json(200,mesh_bridge.mesh_capabilities(router))
            elif method=='GET' and self.path=='/v1/tools':
                tools = available_tools()
                if limited:
                    tools = [t for t in tools if t['id'] in ('json_check','context_chunk')]
                self._json(200,{'schema_version':1,'tools':tools})
            elif method=='GET' and self.path=='/v1/models':
                self._json(200,router.models(free_only,public_only=public_only,local_only=local_only))
            elif method=='POST' and self.path in ('/v1/chat/completions','/v1/tools/execute','/v1/mesh/execute'):
                n=self.headers.get('Content-Length','')
                if self.headers.get('Transfer-Encoding') or not re.fullmatch(r'[0-9]{1,8}',n):
                    raise HTTPProblem(411,'content_length_required')
                if int(n)>MAX_BODY:
                    raise HTTPProblem(413,'request_too_large')
                try:
                    body=json.loads(self.rfile.read(int(n)),parse_constant=_reject_constant)
                except (ValueError, UnicodeError, RecursionError):
                    raise HTTPProblem(400,'invalid_json') from None
                if self.path=='/v1/tools/execute':
                    if limited and (not isinstance(body,dict) or body.get('tool') not in ('json_check','context_chunk')):
                        raise HTTPProblem(403,'tools_only')
                    try:
                        result=execute_tool(body)
                    except ValueError:
                        raise HTTPProblem(400,'invalid_tool_request') from None
                    self._json(200,result)
                    return
                if self.path=='/v1/mesh/execute':
                    # The mesh must never reach a prepaid or unconfirmed route.
                    if not free_only:
                        raise HTTPProblem(403,'mesh_requires_free_scope')
                    # A bounded mesh bundle may use up to three router deadlines.
                    self.connection.settimeout(45)
                    try:
                        self._json(200,mesh_bridge.execute(router,body,public_only=public_only,local_only=local_only))
                    except mesh_bridge.MeshError as problem:
                        raise HTTPProblem(problem.status,problem.code) from None
                    return
                payload,route,stream=router.chat(body,free_only,public_only=public_only,local_only=local_only)
                opts=body.get('stream_options')
                if stream:
                    self._sse(payload,route,isinstance(opts,dict) and opts.get('include_usage') is True)
                else:
                    self._json(200,payload,route)
            else:
                raise HTTPProblem(404,'not_found')
        except HTTPProblem as e:
            self._json(e.status,{'error':{'message':e.code,'type':'router_error','code':e.code}})
        except (TimeoutError, BrokenPipeError, ConnectionResetError):
            return
        except (ValueError, sqlite3.Error, StateUnavailable, RecursionError):
            self._json(503,{'error':{'message':'router_unavailable','type':'router_error','code':'router_unavailable'}})
        except Exception as exc:
            logging.getLogger(__name__).error(
                'Unhandled router request failure (%s)', type(exc).__name__
            )
            self._json(503,{'error':{'message':'router_unavailable','type':'router_error','code':'router_unavailable'}})

    def do_GET(self):
        self._run('GET')

    def do_POST(self):
        self._run('POST')


def serve(config, db_path):
    router=UnifiedRouter(config,db_path)
    port=_limit(router.env,'ROUTER_PORT',8787,1,65535)
    with RouterHTTPServer((router.env.get('ROUTER_HOST','127.0.0.1'),port),router) as server:
        if router.env.get('ROUTER_STARTUP_PUBLIC_PROBE') == 'true' and not router.prepaid:
            threading.Thread(target=router.run_startup_public_probes, daemon=True,
                             name='public-provider-startup-probe').start()
        if router.env.get('ROUTER_STARTUP_GATEWAY_ACCEPTANCE') == 'true' and not router.prepaid:
            threading.Thread(target=router.run_gateway_acceptance, args=(server.server_port,), daemon=True,
                             name='local-gateway-acceptance').start()
        if router.env.get('ROUTER_STARTUP_TOOL_ACCEPTANCE') == 'true' and not router.prepaid:
            threading.Thread(target=router.run_tool_acceptance, args=(server.server_port,), daemon=True,
                             name='local-tool-acceptance').start()
        server.serve_forever()
