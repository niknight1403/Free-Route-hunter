import copy
import json
from pathlib import Path

import pytest

from route_hunter_runner import _resolve_env_placeholders
from unified_router import BASES, UnifiedRouter, HTTPProblem

CONFIG = json.loads((Path(__file__).resolve().parents[1] / 'routes.json').read_text())
PAYLOAD = {'model': 'free', 'messages': [{'role': 'user', 'content': 'public test'}]}
REPLY = {'choices': [{'message': {'role': 'assistant', 'content': 'ok'}, 'finish_reason': 'stop'}]}
ENV = {
    'ROUTER_CLOUD_FREE_ACCOUNT_CONFIRMED': 'true',
    'ROUTER_KILO_FREE_ACCOUNT_CONFIRMED': 'true',
    'ROUTER_KILO_PUBLIC_PROMPTS_ONLY': 'true',
    'ROUTER_SAMBANOVA_FREE_ACCOUNT_CONFIRMED': 'true',
    'GROQ_API_KEY': 'fixture-groq',
    'KILO_API_KEY': 'fixture-kilo',
    'SAMBANOVA_API_KEY': 'fixture-samba',
    'CLOUDFLARE_API_TOKEN': 'fixture-cf',
    'CLOUDFLARE_ACCOUNT_ID': 'a' * 32,
}


def make(tmp_path, env, transport, config=CONFIG):
    return UnifiedRouter(_resolve_env_placeholders(copy.deepcopy(config)), tmp_path / 'ledger.db',
                         env=env, transport=transport)


@pytest.fixture(autouse=True)
def mock_public_model_catalogs(monkeypatch):
    from plugins import kilo_catalog, ovh_catalog
    monkeypatch.setattr(kilo_catalog, 'is_zero_cost_available',
                        lambda model=kilo_catalog.MODEL: model == kilo_catalog.MODEL)
    monkeypatch.setattr(ovh_catalog, 'available_free_models',
                        lambda timeout=4.0: {model: ovh_catalog.base_url_for(model)
                                             for model in ovh_catalog.MODEL_DETAILS})


@pytest.mark.parametrize('route,provider,key,extra_env', [
    ('kilo-free', 'kilo', 'KILO_API_KEY', {}),
    ('cloudflare-gemma4-free', 'cloudflare', 'CLOUDFLARE_API_TOKEN',
     {'ROUTER_CLOUDFLARE_FREE_ACCOUNT_CONFIRMED': 'true'}),
])
def test_pinned_routes(tmp_path, route, provider, key, extra_env):
    calls = []
    def upstream(url, body, token, timeout):
        calls.append((url, body, token))
        return 200, REPLY, None
    r = make(tmp_path, {**ENV, **extra_env}, upstream)
    _, evidence, _ = r.chat({**PAYLOAD, 'model': route, 'base_url': 'https://invalid.example'}, free_only=True, public_only=True)
    suffix = '/' + ENV['CLOUDFLARE_ACCOUNT_ID'] + '/ai/v1' if provider == 'cloudflare' else ''
    assert calls[0][0] == BASES[provider] + suffix + '/chat/completions'
    assert calls[0][2] == ENV[key]
    assert 'base_url' not in calls[0][1]
    assert evidence['costTier'] == 'free'
    assert calls[0][1]['model'] == r.routes[route]['model']
    if provider == 'kilo':
        assert calls[0][1]['provider'] == {'only': ['upstage'], 'data_collection': 'deny',
            'zdr': True, 'allow_fallbacks': False, 'max_price': {'prompt': 0, 'completion': 0}}
    if provider == 'cloudflare':
        assert calls[0][1]['model'] == '@cf/google/gemma-4-26b-a4b-it'
        assert calls[0][1]['options'] == {'rejectIfBusy': True}


@pytest.mark.parametrize('flag', ['ROUTER_KILO_PUBLIC_PROMPTS_ONLY', 'ROUTER_KILO_FREE_ACCOUNT_CONFIRMED',
                                  'ROUTER_SAMBANOVA_FREE_ACCOUNT_CONFIRMED', 'ROUTER_CLOUDFLARE_FREE_ACCOUNT_CONFIRMED',
                                  'ROUTER_GROQ_FREE_ACCOUNT_CONFIRMED',
                                  'ROUTER_CLOUD_FREE_ACCOUNT_CONFIRMED', 'CLOUDFLARE_ACCOUNT_ID'])
def test_opt_in_required(tmp_path, flag):
    r = make(tmp_path, {**ENV, flag: 'false'}, lambda *_: pytest.fail('unexpected upstream'))
    provider = ('kilo' if 'KILO' in flag else 'sambanova' if 'SAMBANOVA' in flag else
                'groq' if 'GROQ' in flag else 'cloudflare')
    if flag == 'ROUTER_CLOUD_FREE_ACCOUNT_CONFIRMED':
        assert not any(r._configured(row) for row in r.routes.values() if row['stage'] == 1)
    else:
        assert not any(r._configured(row) for row in r.routes.values() if row['provider'] == provider)


def test_groq_requires_confirmed_free_tier_and_public_scope(tmp_path):
    calls = []
    def upstream(url, body, token, timeout):
        calls.append((url, body, token))
        return 200, REPLY, None
    env = {**ENV, 'ROUTER_GROQ_FREE_ACCOUNT_CONFIRMED': 'true'}
    r = make(tmp_path, env, upstream)
    with pytest.raises(HTTPProblem) as denied:
        r.chat({**PAYLOAD, 'model': 'groq-free'}, free_only=True)
    assert denied.value.status == 403 and not calls
    assert r.chat({**PAYLOAD, 'model': 'groq-free'}, free_only=True, public_only=True)[1]['provider'] == 'groq'
    assert calls[0][0] == BASES['groq'] + '/chat/completions'
    assert calls[0][1]['model'] == 'openai/gpt-oss-20b' and calls[0][2] == ENV['GROQ_API_KEY']


def test_shared_cooldown_and_cross_provider_fallback(tmp_path):
    calls = []
    def upstream(url, body, token, timeout):
        calls.append(url)
        if url.startswith(BASES['kilo']):
            return 429, None, '120'
        return 200, REPLY, None
    env = {**ENV, 'ROUTER_OVH_ANONYMOUS_TEST_ONLY': 'true'}
    r = make(tmp_path, env, upstream)
    assert r.chat(PAYLOAD, free_only=True, public_only=True)[1]['provider'] == 'ovh'
    assert len(calls) == 2
    r2 = make(tmp_path, env, upstream)
    assert r2.chat(PAYLOAD, free_only=True, public_only=True)[1]['provider'] == 'ovh'
    assert len(calls) == 3


def test_reject_unlisted_model_or_wrong_key(tmp_path):
    for field, value in [('model', 'paid-model'), ('key_env', 'MASTER_ROUTER_KEY')]:
        cfg = copy.deepcopy(CONFIG)
        row = next(r for r in cfg['unified_proxy']['routes'] if r['id'] == 'kilo-free')
        row[field] = value
        with pytest.raises(ValueError, match='not allowlisted'):
            make(tmp_path, ENV, lambda *_: pytest.fail('unexpected upstream'), cfg)


def test_anonymous_kilo_never_sends_credentials(tmp_path):
    calls = []
    def upstream(url, body, token, timeout):
        calls.append((url, body, token))
        return 200, REPLY, None
    r = make(tmp_path, {**ENV, 'ROUTER_KILO_ANONYMOUS_FREE': 'true', 'KILO_API_KEY': ''}, upstream)
    assert r.chat({**PAYLOAD, 'model': 'kilo-free'}, free_only=True, public_only=True)[1]['provider'] == 'kilo'
    assert calls[0][2] == ''
    r2 = make(tmp_path, {**ENV, 'ROUTER_KILO_ANONYMOUS_FREE': 'true'}, upstream)
    r2.chat({**PAYLOAD, 'model': 'kilo-free'}, free_only=True, public_only=True)
    assert calls[1][2] == ''
    r3 = make(tmp_path, {**ENV, 'ROUTER_KILO_ANONYMOUS_FREE': 'true',
                          'ROUTER_KILO_PUBLIC_PROMPTS_ONLY': 'false'}, upstream)
    assert not r3._configured(r3.routes['kilo-free'])


def test_cloudflare_exact_free_model_requires_account_gate(tmp_path):
    calls = []
    r = make(tmp_path, ENV, lambda *args: calls.append(args) or (200, REPLY, None))
    assert not r._configured(r.routes['cloudflare-gemma4-free'])
    with pytest.raises(HTTPProblem, match='no_eligible_route'):
        r.chat({**PAYLOAD, 'model': 'cloudflare-gemma4-free'}, free_only=True, public_only=True)
    assert calls == []
    enabled = make(tmp_path, {**ENV, 'ROUTER_CLOUDFLARE_FREE_ACCOUNT_CONFIRMED': 'true'},
                   lambda *args: calls.append(args) or (200, REPLY, None))
    assert enabled._configured(enabled.routes['cloudflare-gemma4-free'])
    with pytest.raises(HTTPProblem) as denied:
        enabled.chat({**PAYLOAD, 'model': 'cloudflare-gemma4-free'}, free_only=True)
    assert denied.value.status == 403 and not calls
    assert enabled.chat({**PAYLOAD, 'model': 'cloudflare-gemma4-free'}, free_only=True,
                        public_only=True)[1]['provider'] == 'cloudflare'
    assert calls[0][0].endswith('/' + ENV['CLOUDFLARE_ACCOUNT_ID'] + '/ai/v1/chat/completions')


def test_acceptance_rejects_paid_or_tools_only_selection():
    from scripts.verify_gateway import verify
    for route_ids, inference in [(('nanogpt-prepaid',), True), (('kilo-free',), False)]:
        with pytest.raises(ValueError, match='Invalid free route'):
            verify('http://127.0.0.1:1', 'test-router-key-1234567890',
                   require_inference=inference, route_ids=route_ids)


@pytest.mark.parametrize('route,model', [('nvidia-oss-free','openai/gpt-oss-120b'),
    ('nvidia-llama-free','meta/llama-3.3-70b-instruct'),
    ('nvidia-qwen-coder-free','qwen/qwen3-coder-480b-a35b-instruct')])
def test_nvidia_development_only_pinned_route(tmp_path, route, model):
    calls = []
    env = {**ENV, 'NVIDIA_API_KEY': 'fixture-nvidia', 'ROUTER_NVIDIA_FREE_ACCOUNT_CONFIRMED': 'true',
           'ROUTER_NVIDIA_DEVELOPMENT_ONLY': 'true'}
    r = make(tmp_path, env, lambda *args: calls.append(args) or (200, REPLY, None))
    assert not r._configured(r.routes[route])
    with pytest.raises(HTTPProblem, match='no_eligible_route'):
        r.chat({**PAYLOAD, 'model': route}, free_only=True, public_only=True)
    assert calls == [] and r.routes[route]['model'] == model
    for flag in ('ROUTER_NVIDIA_DEVELOPMENT_ONLY', 'ROUTER_NVIDIA_FREE_ACCOUNT_CONFIRMED'):
        disabled = make(tmp_path, {**env, flag: 'false'}, lambda *_: pytest.fail('disabled provider'))
        assert not disabled._configured(disabled.routes[route])


def test_local_first_preserves_cloud_quota(tmp_path):
    calls = []
    def upstream(url, body, token, timeout):
        calls.append(url)
        return 200, REPLY, None
    r = make(tmp_path, {**ENV, 'ROUTER_LOCAL_FIRST': 'true'}, upstream)
    assert r.chat(PAYLOAD, free_only=True)[1]['local'] is True
    assert calls == ['http://127.0.0.1:11434/v1/chat/completions']


def test_cloudflare_route_catalog_has_only_confirmed_gemma_model(tmp_path):
    r = make(tmp_path, ENV, lambda *_: (200, REPLY, None))
    cloudflare = [route for route in r.routes.values() if route['provider'] == 'cloudflare']
    assert [route['id'] for route in cloudflare] == ['cloudflare-gemma4-free']
    assert cloudflare[0]['model'] == '@cf/google/gemma-4-26b-a4b-it'
    assert r._free_quota(cloudflare[0]) == ('provider:cloudflare', 5, 30)
    assert not r._configured(cloudflare[0])


def test_groq_and_cloudflare_fallback_work_in_both_directions(tmp_path):
    routes = CONFIG['unified_proxy']['routes']
    by_provider = {row['provider']: row for row in routes if row['provider'] in ('groq', 'cloudflare')}
    env = {'ROUTER_CLOUD_FREE_ACCOUNT_CONFIRMED': 'true',
           'ROUTER_GROQ_FREE_ACCOUNT_CONFIRMED': 'true', 'GROQ_API_KEY': 'fixture-groq',
           'ROUTER_CLOUDFLARE_FREE_ACCOUNT_CONFIRMED': 'true',
           'CLOUDFLARE_API_TOKEN': 'fixture-cf', 'CLOUDFLARE_ACCOUNT_ID': 'a' * 32}
    for first, second in (('groq', 'cloudflare'), ('cloudflare', 'groq')):
        calls = []
        def upstream(url, body, token, timeout):
            calls.append((url, token))
            if url.startswith(BASES[first]):
                return 429, None, '60'
            return 200, REPLY, None
        cfg = copy.deepcopy(CONFIG)
        cfg['unified_proxy']['routes'] = [copy.deepcopy(by_provider[first]), copy.deepcopy(by_provider[second])]
        case_dir = tmp_path / first
        case_dir.mkdir()
        r = make(case_dir, env, upstream, cfg)
        assert r.chat(PAYLOAD, free_only=True, public_only=True)[1]['provider'] == second
        assert len(calls) == 2
        assert calls[0][0].startswith(BASES[first])
        assert calls[1][0].startswith(BASES[second])


@pytest.mark.parametrize('status', [401, 402])
def test_provider_account_failure_skips_other_models(tmp_path, status):
    calls = []
    def upstream(url, body, token, timeout):
        calls.append(url)
        if url.startswith(BASES['kilo']):
            return status, None, None
        return 200, REPLY, None
    env = {**ENV, 'ROUTER_OVH_ANONYMOUS_TEST_ONLY': 'true'}
    r = make(tmp_path, env, upstream)
    assert r.chat(PAYLOAD, free_only=True, public_only=True)[1]['provider'] == 'ovh'
    assert len(calls) == 2
    r2 = make(tmp_path, env, upstream)
    assert r2.chat(PAYLOAD, free_only=True, public_only=True)[1]['provider'] == 'ovh'
    assert len(calls) == 3
    status_data = r2.route_status()
    kilo = next(p for p in status_data['providers'] if p['provider'] == 'kilo')
    assert kilo['cooldownSeconds'] > 0 and not kilo['eligible']
    assert not status_data['liveProbePerformed']


def test_route_status_real_http_auth_and_no_secret(tmp_path):
    import threading
    import urllib.request
    import urllib.error
    from unified_router import RouterHTTPServer
    calls = []
    def upstream(*args):
        calls.append(args)
        return 200, REPLY, None
    r = make(tmp_path, {**ENV, 'MASTER_ROUTER_KEY': 'route-status-test-key'}, upstream)
    with RouterHTTPServer(('127.0.0.1', 0), r) as server:
        t = threading.Thread(target=server.serve_forever)
        t.start()
        try:
            url = f'http://127.0.0.1:{server.server_port}/v1/routes/status'
            with pytest.raises(urllib.error.HTTPError) as err:
                urllib.request.urlopen(url, timeout=3)
            assert err.value.code == 401
            req = urllib.request.Request(url, headers={'Authorization': 'Bearer route-status-test-key'})
            with urllib.request.urlopen(req, timeout=3) as response:
                raw = response.read().decode()
                data = json.loads(raw)
            assert not calls and 'fixture-' not in raw and 'route-status-test-key' not in raw
            assert len(data['providers']) == 12
            assert any(row['provider'] == 'omniroute' for row in data['providers'])
            assert all(row['lastObserved'] is None for row in data['routes'])
            assert all(row['costTier'] == 'free' for row in data['routes'])
            r.chat({**PAYLOAD, 'model': 'kilo-free'}, free_only=True, public_only=True)
            with urllib.request.urlopen(req, timeout=3) as response:
                data = json.load(response)
            row = next(row for row in data['routes'] if row['id'] == 'kilo-free')
            assert row['lastObserved']['success'] is True
            assert len(calls) == 1
        finally:
            server.shutdown()
            t.join(timeout=3)


def test_ovh_exact_model_is_zero_catalog_gated_and_public_only(tmp_path, monkeypatch):
    from plugins import ovh_catalog
    monkeypatch.setattr(ovh_catalog, 'available_free_models',
                        lambda timeout=4.0: {model: ovh_catalog.base_url_for(model)
                                             for model in ovh_catalog.MODEL_DETAILS})
    calls = []
    def upstream(url, body, token, timeout):
        calls.append((url, body, token))
        return 200, REPLY, None
    env = {**ENV, 'ROUTER_OVH_ANONYMOUS_TEST_ONLY': 'true',
           'OVH_ANONYMOUS_UNUSED': 'fixture-must-not-send', 'OVH_API_KEY': 'fixture-must-not-send'}
    r = make(tmp_path, env, upstream)
    route = 'ovh-olala-free'
    assert not any(row['provider'] == 'ovh' for row in r._candidates('free', True))
    assert not {'ovh-oss20-free', 'ovh-oss120-free', 'ovh-llama-free'} & set(r.routes)
    with pytest.raises(HTTPProblem) as denied:
        r.chat({**PAYLOAD, 'model': route}, free_only=True)
    assert denied.value.status == 403 and not calls
    assert r.chat({**PAYLOAD, 'model': route}, free_only=True, public_only=True)[1]['provider'] == 'ovh'
    assert calls[0][0] == 'https://oai.endpoints.kepler.ai.cloud.ovh.net/v1/chat/completions'
    assert calls[0][1]['model'] == ovh_catalog.API_MODEL and calls[0][2] == ''
    assert calls[0][1]['reasoning_effort'] == 'low'


def test_ovh_catalog_failure_fails_closed(tmp_path, monkeypatch):
    from plugins import ovh_catalog
    monkeypatch.setattr(ovh_catalog, 'available_free_models', lambda timeout=4.0: {})
    calls = []
    r = make(tmp_path, {**ENV, 'ROUTER_OVH_ANONYMOUS_TEST_ONLY': 'true'},
             lambda *args: calls.append(args) or (200, REPLY, None))
    assert not r._configured(r.routes['ovh-olala-free'])
    with pytest.raises(HTTPProblem, match='no_eligible_route'):
        r.chat({**PAYLOAD, 'model': 'ovh-olala-free'}, free_only=True, public_only=True)
    assert calls == []


def test_ovh_catalog_parser_requires_zero_prices_and_exact_anonymous_limit():
    from plugins.ovh_catalog import MODEL_DETAILS, record_is_verified_free
    for model, details in MODEL_DETAILS.items():
        record = {'id':details['catalog_id'],'name':model,'available':True,'metadata':{
            'model_base_url':details['route_base_url'],'usage_information':{
                'status':'live','statuses':['live'],
                'pricing':[{'price_unit':'million_input_tokens','price':0,'price_usd':0},
                           {'price_unit':'million_output_tokens','price':0,'price_usd':0}],
                'rate_limit':{'rate_limit_api_anonymous':[{'rate_limit_unit':'req/m','rate_limit_value':2}]}}}}
        assert record_is_verified_free(record)
    record = {'id':'olala-v1-0-mini-7a1b','name':'Olala-v1.0-mini-7A1B','available':True,'metadata':{
        'model_base_url':'https://oai.endpoints.kepler.ai.cloud.ovh.net/v1','usage_information':{
            'status':'live','statuses':['live'],
            'pricing':[{'price_unit':'million_input_tokens','price':0,'price_usd':0},
                       {'price_unit':'million_output_tokens','price':0,'price_usd':0}],
            'rate_limit':{'rate_limit_api_anonymous':[{'rate_limit_unit':'req/m','rate_limit_value':2}]}}}}
    assert record_is_verified_free(record)
    paid = copy.deepcopy(record)
    paid['metadata']['usage_information']['pricing'][0]['price'] = 0.01
    assert not record_is_verified_free(paid)
    changed_limit = copy.deepcopy(record)
    changed_limit['metadata']['usage_information']['rate_limit']['rate_limit_api_anonymous'][0]['rate_limit_value'] = 3
    assert not record_is_verified_free(changed_limit)


@pytest.mark.parametrize('route,model', [
    ('ovh-olala-summarise-free', 'Olala-v1.0-summarise'),
    ('ovh-olala-translate-free', 'Olala-v1.0-translate'),
])
def test_additional_ovh_routes_are_fixed_public_and_use_their_official_hosts(tmp_path, route, model):
    from plugins import ovh_catalog
    calls = []
    def upstream(url, body, token, timeout):
        calls.append((url, body, token))
        return 200, REPLY, None
    r = make(tmp_path, {'ROUTER_OVH_ANONYMOUS_TEST_ONLY': 'true'}, upstream)
    with pytest.raises(HTTPProblem) as denied:
        r.chat({**PAYLOAD, 'model': route}, free_only=True)
    assert denied.value.status == 403 and not calls
    assert r.chat({**PAYLOAD, 'model': route}, free_only=True, public_only=True)[1]['provider'] == 'ovh'
    assert calls[0][0] == ovh_catalog.base_url_for(model) + '/chat/completions'
    assert calls[0][1]['model'] == model and calls[0][2] == ''


def test_free_quota_failure_falls_through_to_ovh_public_route(tmp_path, monkeypatch):
    from plugins import ovh_catalog
    monkeypatch.setattr(ovh_catalog, 'available_free_models',
                        lambda timeout=4.0: {model: ovh_catalog.base_url_for(model)
                                             for model in ovh_catalog.MODEL_DETAILS})
    calls = []
    def upstream(url, body, token, timeout):
        calls.append((url, body, token))
        return (200, REPLY, None) if url.startswith(BASES['ovh']) else (429, None, '30')
    r = make(tmp_path, {**ENV, 'ROUTER_OVH_ANONYMOUS_TEST_ONLY':'true'}, upstream)
    _, evidence, _ = r.chat(PAYLOAD, free_only=True, public_only=True)
    assert evidence['provider'] == 'ovh'
    providers = [provider for provider, base in BASES.items() if any(url.startswith(base) for url, _, _ in calls)]
    assert {'kilo','ovh'} <= set(providers)
    assert calls[-1][0].startswith(BASES['ovh']) and calls[-1][2] == ''


def test_anonymous_probe_uses_fixed_public_input(monkeypatch):
    from scripts import probe_anonymous
    from plugins import kilo_catalog
    monkeypatch.setattr(probe_anonymous.ovh_catalog, 'is_zero_cost_available', lambda: True)
    monkeypatch.setattr(kilo_catalog, 'is_zero_cost_available', lambda model=kilo_catalog.MODEL: True)
    calls = []
    def upstream(url, body, token, timeout):
        calls.append((url, body, token))
        return 200, REPLY, None
    monkeypatch.setattr(probe_anonymous, 'http_json', upstream)
    assert probe_anonymous.probe('kilo')['inferenceVerified'] is True
    assert calls[0][0] == 'https://ai-gateway.kilo.ai/api/v1/chat/completions'
    assert calls[0][2] == ''
    assert calls[0][1]['model'] == 'upstage/solar-mini-4-5-free'
    assert calls[0][1]['provider']['only'] == ['upstage']
    assert calls[0][1]['provider']['max_price'] == {'prompt': 0, 'completion': 0}
    assert calls[0][1]['messages'] == [{'role': 'user', 'content': 'Reply with the single word OK and no explanation.'}]
    monkeypatch.setattr(probe_anonymous, 'http_json', lambda *_: (429, None, None))
    assert not probe_anonymous.probe('ovh')['inferenceVerified']


def test_probe_shape_does_not_expose_provider_text():
    from scripts.probe_anonymous import response_shape
    secret = 'fixture-private-text'
    reply = {'choices': [{'finish_reason': 'length', 'message': {'content': '',
             'reasoning_content': secret}}], 'error': {'message': secret}}
    shape = response_shape(reply)
    assert shape == {'choiceCount': 1, 'finishReason': 'length', 'hasText': False,
                     'hasReasoning': True, 'hasError': True}
    assert secret not in json.dumps(shape)
    assert response_shape({'choices': [{'finish_reason': secret}]})['finishReason'] is None


def test_production_public_probe_is_opt_in_and_restart_bounded(tmp_path, monkeypatch):
    from plugins import ovh_catalog
    monkeypatch.setattr(ovh_catalog, 'is_zero_cost_available', lambda: True)
    calls = []
    def upstream(url, body, token, timeout):
        calls.append((url, body, token))
        return 200, REPLY, None
    disabled = make(tmp_path, {}, upstream)
    assert disabled.run_startup_public_probes() == []
    env = {'ROUTER_STARTUP_PUBLIC_PROBE': 'true', 'KILO_API_KEY': 'fixture-not-sent',
           'OVH_API_KEY': 'fixture-not-sent'}
    r = make(tmp_path, env, upstream)
    results = r.run_startup_public_probes()
    assert len(results) == 2 and all(x['inferenceVerified'] for x in results)
    assert all(not x[2] and x[1]['messages'] == [{'role': 'user', 'content': 'Reply with the single word OK and no explanation.'}]
               for x in calls)
    assert not r._configured(r.routes['kilo-free'])
    assert not r._configured(r.routes['ovh-olala-free'])
    assert len(r.route_status()['startupPublicProbes']) == 2
    assert all(row['lastObserved'] is None for row in r.route_status()['routes'])
    restarted = make(tmp_path, env, upstream)
    assert all(x['state'] == 'quota_or_cooldown' and not x['inferenceVerified']
               for x in restarted.run_startup_public_probes())
    assert len(calls) == 2


def test_production_probe_honors_shared_cooldown(tmp_path, monkeypatch):
    from plugins import ovh_catalog
    monkeypatch.setattr(ovh_catalog, 'is_zero_cost_available', lambda: True)
    calls = []
    def upstream(url, body, token, timeout):
        calls.append(url)
        return (429, None, '180') if url.startswith(BASES['kilo']) else (200, REPLY, None)
    r = make(tmp_path, {'ROUTER_STARTUP_PUBLIC_PROBE': 'true'}, upstream)
    results = r.run_startup_public_probes()
    assert not results[0]['inferenceVerified'] and results[1]['inferenceVerified']
    assert not r.quota_store.reserve('provider:kilo', 5, 30)
    assert len(calls) == 2


def test_public_routes_require_explicit_request_attestation(tmp_path, monkeypatch):
    from plugins import ovh_catalog
    monkeypatch.setattr(ovh_catalog, 'is_zero_cost_available', lambda: True)
    calls = []
    def upstream(url, body, token, timeout):
        calls.append((url, body, token))
        return 200, REPLY, None
    env = {**ENV, 'ROUTER_KILO_ANONYMOUS_FREE': 'true',
           'ROUTER_OVH_ANONYMOUS_TEST_ONLY': 'true'}
    r = make(tmp_path, env, upstream)
    for route in ('kilo-free', 'ovh-olala-free'):
        with pytest.raises(HTTPProblem) as err:
            r.chat({**PAYLOAD, 'model': route})
        assert err.value.status == 403
    assert not calls
    assert not any(row['provider'] in ('kilo','ovh') for row in r._candidates('auto', False))
    assert any(row['provider'] == 'kilo' for row in r._candidates('free', True, public_only=True))
    assert any(row['provider'] == 'ovh' for row in r._candidates('free', True, public_only=True))
    assert 'kilo-free' not in {m['id'] for m in r.models()['data']}
    assert 'kilo-free' in {m['id'] for m in r.models(public_only=True)['data']}
    assert r.chat({**PAYLOAD, 'model':'kilo-free'}, public_only=True)[1]['provider'] == 'kilo'
    assert r.chat({**PAYLOAD, 'model':'ovh-olala-free'}, public_only=True)[1]['provider'] == 'ovh'
    assert len(calls) == 2 and all(call[2] == '' for call in calls)


def test_http_public_attestation_cannot_be_set_in_payload(tmp_path):
    import threading
    import urllib.request
    import urllib.error
    from unified_router import RouterHTTPServer
    calls = []
    def upstream(url, body, token, timeout):
        calls.append(url)
        return 200, REPLY, None
    env = {**ENV, 'MASTER_ROUTER_KEY': 'fixture-public-test-key',
           'ROUTER_KILO_ANONYMOUS_FREE': 'true'}
    r = make(tmp_path, env, upstream)
    with RouterHTTPServer(('127.0.0.1', 0), r) as server:
        t = threading.Thread(target=server.serve_forever)
        t.start()
        try:
            url = f'http://127.0.0.1:{server.server_port}/v1/chat/completions'
            headers = {'Authorization': 'Bearer fixture-public-test-key', 'Content-Type': 'application/json'}
            body = json.dumps({**PAYLOAD, 'model':'kilo-free', 'public_only': True}).encode()
            with pytest.raises(urllib.error.HTTPError) as err:
                urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers), timeout=3)
            assert err.value.code == 403 and not calls
            headers['X-Route-Hunter-Public-Only'] = '1'
            with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers), timeout=3) as response:
                assert response.headers['X-Route-Hunter-Provider'] == 'kilo'
                assert response.headers['X-Route-Hunter-Cost-Tier'] == 'free'
            assert len(calls) == 1
        finally:
            server.shutdown()
            t.join(timeout=3)


def test_anonymous_kilo_independent_opt_in_does_not_unlock_others(tmp_path):
    env = {**ENV, 'ROUTER_CLOUD_FREE_ACCOUNT_CONFIRMED': 'false',
           'ROUTER_KILO_FREE_ACCOUNT_CONFIRMED': 'false',
           'ROUTER_KILO_PUBLIC_PROMPTS_ONLY': 'true',
           'ROUTER_KILO_ANONYMOUS_FREE': 'true'}
    r = make(tmp_path, env, lambda *_: pytest.fail('unexpected upstream'))
    assert [row['provider'] for row in r.routes.values() if row['stage'] == 1 and r._configured(row)] == ['kilo']
    assert r._configured(r.routes['kilo-free'])
    for flag in ('ROUTER_KILO_PUBLIC_PROMPTS_ONLY', 'ROUTER_KILO_ANONYMOUS_FREE'):
        disabled = make(tmp_path, {**env, flag: 'false'}, lambda *_: pytest.fail('unexpected upstream'))
        assert not disabled._configured(disabled.routes['kilo-free'])


def test_gateway_acceptance_uses_real_http_and_no_upstream_credentials(tmp_path, capsys):
    import threading
    from unified_router import RouterHTTPServer
    calls = []
    def upstream(url, body, token, timeout):
        calls.append((url, body, token))
        return 200, REPLY, None
    env = {**ENV, 'ROUTER_CLOUD_FREE_ACCOUNT_CONFIRMED': 'false',
           'ROUTER_KILO_ANONYMOUS_FREE': 'true', 'MASTER_ROUTER_KEY': 'fixture-gateway-key',
           'ROUTER_STARTUP_GATEWAY_ACCEPTANCE': 'true'}
    r = make(tmp_path, env, upstream)
    with RouterHTTPServer(('127.0.0.1', 0), r) as server:
        t = threading.Thread(target=server.serve_forever)
        t.start()
        try:
            evidence = r.run_gateway_acceptance(server.server_port)
            assert evidence['authRejected'] and evidence['privateRejected']
            assert evidence['passes'] == 2 and evidence['inferenceVerified']
            assert len(calls) == 2 and all(not c[2] for c in calls)
            assert all(c[1]['messages'] == [{'role': 'user', 'content': 'Reply with a short greeting.'}] for c in calls)
            assert r.route_status()['gatewayAcceptance']['passes'] == 2
            assert 'fixture-gateway-key' not in capsys.readouterr().out
            assert r.run_gateway_acceptance(server.server_port)['state'] == 'quota_or_cooldown'
            assert len(calls) == 2
        finally:
            server.shutdown()
            t.join(timeout=3)


@pytest.mark.parametrize('route,provider,key', [
    ('zai-glm47-flash-free','zai','ZAI_API_KEY'),
    ('zai-glm45-flash-free','zai','ZAI_API_KEY'),
    ('typhoon-30b-free','typhoon','TYPHOON_API_KEY'),
    ('typhoon-12b-free','typhoon','TYPHOON_API_KEY')])
def test_new_public_cloud_routes(tmp_path,route,provider,key):
    calls=[]
    def upstream(url,body,token,timeout):
        calls.append((url,body,token))
        return 200,REPLY,None
    env={'ROUTER_CLOUD_FREE_ACCOUNT_CONFIRMED':'true',key:'fixture',
         'ROUTER_'+provider.upper()+'_FREE_ACCOUNT_CONFIRMED':'true'}
    r=make(tmp_path,env,upstream)
    with pytest.raises(HTTPProblem) as denied:
        r.chat({**PAYLOAD,'model':route})
    assert denied.value.status==403 and not calls
    with pytest.raises(HTTPProblem, match='no_eligible_route'):
        r.chat({**PAYLOAD,'model':route},public_only=True)
    assert not r._configured(r.routes[route]) and calls == []

def test_trial_quarantine_and_optional_local_models(tmp_path):
    r=make(tmp_path,{'CEREBRAS_API_KEY':'fixture','ROUTER_CLOUD_FREE_ACCOUNT_CONFIRMED':'true'},
           lambda *_:pytest.fail('unexpected upstream'))
    assert not r._configured(r.routes['cerebras-free'])
    assert not r._configured(r.routes['ollama-coder-tiny'])
    assert next(x for x in r.route_status()['routes'] if x['id']=='cerebras-free')['quarantined']
    r2=make(tmp_path,{'ROUTER_OLLAMA_EXTRA_MODELS':'true'},lambda *_:(200,REPLY,None))
    assert r2._configured(r2.routes['ollama-coder-tiny'])


@pytest.mark.parametrize('route,provider,model',[
    ('groq-free','groq','openai/gpt-oss-20b'),
    ('groq-oss120-free','groq','openai/gpt-oss-120b'),
    ('google-free','google','gemini-3.5-flash-lite'),
    ('google-flash38-free','google','gemini-3.8-flash')])
def test_current_models_and_google_public_policy(tmp_path,route,provider,model):
    calls=[]
    def upstream(url,body,token,timeout):
        calls.append((url,body,token))
        return 200,REPLY,None
    env={'ROUTER_CLOUD_FREE_ACCOUNT_CONFIRMED':'true',provider.upper()+'_API_KEY':'fixture'}
    r=make(tmp_path,env,upstream)
    with pytest.raises(HTTPProblem, match='no_eligible_route'):
        r.chat({**PAYLOAD,'model':route},public_only=True)
    assert not r._configured(r.routes[route]) and not calls
    assert r.routes[route]['model'] == model

def test_obsolete_or_preview_groq_models_are_rejected(tmp_path):
    cfg=copy.deepcopy(CONFIG)
    for model in ('llama-3.1-8b-instant', 'qwen/qwen3.8-27b'):
        next(r for r in cfg['unified_proxy']['routes'] if r['id']=='groq-free')['model']=model
        with pytest.raises(ValueError, match='not allowlisted'):
            make(tmp_path, {'ROUTER_CLOUD_FREE_ACCOUNT_CONFIRMED':'true',
                            'ROUTER_GROQ_FREE_ACCOUNT_CONFIRMED':'true', 'GROQ_API_KEY':'fixture'},
                 lambda *_:pytest.fail('unverified route dispatched'),cfg)

def test_quota_balancing_spreads_provider_groups(tmp_path):
    env={**ENV,'ROUTER_BALANCE_FREE_QUOTA':'true','ROUTER_OVH_ANONYMOUS_TEST_ONLY':'true'}
    r=make(tmp_path,env,lambda *_:(200,REPLY,None))
    assert r.quota_store.reserve('provider:kilo',5,30)
    cloud=[x for x in r._candidates('free',True,public_only=True) if x['stage']==1]
    assert {x['provider'] for x in cloud} == {'kilo','ovh'}
    r.quota_store.cooldown('provider:kilo',300)
    assert not any(x['provider']=='kilo' for x in r._candidates('free',True,public_only=True))
    assert not r._candidates('sambanova-oss-free',True,public_only=True)
    assert not any(x['provider']=='kilo' for x in r._candidates('free',True))


def test_local_only_never_discovers_or_dispatches_cloud(tmp_path):
    calls=[]
    def upstream(url,body,token,timeout):
        calls.append((url,token))
        assert url.startswith('http://127.0.0.1:11434/')
        assert token==''
        return 200,REPLY,None
    r=make(tmp_path,{**ENV,'OPENROUTER_API_KEY':'fixture','ROUTER_OLLAMA_EXTRA_MODELS':'true'},upstream)
    assert r.chat({**PAYLOAD,'model':'auto'},local_only=True)[1]['provider']=='ollama'
    for route in ('kilo-free','vendor/free:free','openrouter-prepaid'):
        with pytest.raises(HTTPProblem) as denied:
            r.chat({**PAYLOAD,'model':route},local_only=True)
        assert denied.value.status==403
    rows=r.models(local_only=True)['data']
    assert all(x['owned_by']=='ollama' or x['id']=='local' for x in rows)
    assert 'ollama-qwen3-tiny' in {x['id'] for x in rows}
    assert len(calls)==1
    with pytest.raises(HTTPProblem) as conflict:
        r.chat(PAYLOAD,local_only=True,public_only=True)
    assert conflict.value.status==400

def test_local_only_failure_never_falls_back_to_cloud(tmp_path):
    calls=[]
    def upstream(url,*_):
        calls.append(url)
        assert url.startswith('http://127.0.0.1:11434/')
        return 503,None,None
    r=make(tmp_path,{**ENV,'OPENROUTER_API_KEY':'fixture','ROUTER_BALANCE_FREE_QUOTA':'true'},upstream)
    with pytest.raises(HTTPProblem,match='no_eligible_route'):
        r.chat(PAYLOAD,local_only=True)
    assert calls

def test_local_only_http_headers_fail_closed(tmp_path):
    import threading
    import urllib.request
    import urllib.error
    import http.client
    from unified_router import RouterHTTPServer
    key='fixture-local-only-key'
    calls=[]
    def upstream(url,body,token,timeout):
        calls.append(url)
        assert url.startswith('http://127.0.0.1:11434/')
        return 200,REPLY,None
    r=make(tmp_path,{**ENV,'MASTER_ROUTER_KEY':key,'OPENROUTER_API_KEY':'fixture'},upstream)
    with RouterHTTPServer(('127.0.0.1',0),r) as server:
        thread=threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            def request(path,headers,body=None):
                conn=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=10)
                try:
                    conn.putrequest('POST' if body else 'GET',path)
                    conn.putheader('Authorization','Bearer '+key)
                    for name,value in headers:
                        conn.putheader(name,value)
                    if body:
                        conn.putheader('Content-Type','application/json')
                        conn.putheader('Content-Length',str(len(body)))
                    conn.endheaders(body)
                    resp=conn.getresponse()
                    return resp.status,json.loads(resp.read())
                finally:
                    conn.close()
            local=[('X-Route-Hunter-Local-Only','1')]
            assert request('/v1/models',local)[0]==200
            assert not calls
            body=json.dumps({**PAYLOAD,'model':'auto'}).encode()
            assert request('/v1/chat/completions',local,body)[0]==200
            assert len(calls)==1
            for bad in (local+local,[('X-Route-Hunter-Local-Only','0')],local+[('X-Route-Hunter-Public-Only','1')]):
                assert request('/v1/chat/completions',bad,body)[0]==400
            assert len(calls)==1
        finally:
            server.shutdown()
            thread.join(timeout=3)


def test_installed_inventory_excludes_missing_and_cloud_entries(tmp_path):
    calls=[]
    def upstream(url,body,token,timeout):
        calls.append((url,body,token))
        if url.endswith('/api/tags'):
            assert body is None and not token
            return 200,{'models':[{'name':'qwen2.5-coder:0.5b'},
                                  {'name':'qwen2.5:1.5b','remote_host':'example.invalid'},
                                  {'name':'qwen3:cloud'}]},None
        assert body['model']=='qwen2.5-coder:0.5b'
        return 200,REPLY,None
    env={'ROUTER_OLLAMA_REQUIRE_INSTALLED':'true','ROUTER_OLLAMA_EXTRA_MODELS':'true'}
    r=make(tmp_path,env,upstream)
    assert {m['id'] for m in r.models(local_only=True)['data']}=={'local','ollama-coder-tiny'}
    assert r.chat(PAYLOAD,local_only=True)[1]['id']=='ollama-coder-tiny'
    assert sum(url.endswith('/api/tags') for url,_,_ in calls)==1
    status=r.route_status()
    assert status['localInventoryState']=='ok'
    entries={x['id']:x for x in status['routes']}
    assert entries['ollama-coder-tiny']['installedLocally'] is True
    assert entries['ollama-small']['installedLocally'] is False
    assert not entries['ollama-small']['eligibleLocally']

def test_stale_local_inventory_fails_closed(tmp_path):
    now=[100.]
    calls=[]
    def upstream(url,body,token,timeout):
        calls.append(url)
        assert url.endswith('/api/tags')
        if len(calls)==1:
            return 200,{'models':[{'model':'qwen2.5:1.5b'}]},None
        return 503,None,None
    r=UnifiedRouter(_resolve_env_placeholders(copy.deepcopy(CONFIG)),tmp_path/'ledger.db',
                    env={'ROUTER_OLLAMA_REQUIRE_INSTALLED':'true'},transport=upstream,
                    monotonic=lambda:now[0])
    assert 'ollama-small' in {x['id'] for x in r.models(local_only=True)['data']}
    now[0]+=61
    assert r.models(local_only=True)['data']==[{'id':'local','object':'model','created':0,'owned_by':'route-hunter'}]
    with pytest.raises(HTTPProblem,match='no_eligible_route'):
        r.chat(PAYLOAD,local_only=True)
    assert r.route_status()['localInventoryState']=='unavailable'
    assert len(calls)==2
