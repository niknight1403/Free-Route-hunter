import concurrent.futures
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from jsonschema import validate

from route_hunter_runner import _resolve_env_placeholders
from unified_router import BASES, Budget, HTTPProblem, RouterHTTPServer, UnifiedRouter, valid_completion

ROOT = Path(__file__).resolve().parents[1]
CONFIG = json.loads((ROOT / 'routes.json').read_text())
PAYLOAD = {'model':'auto','messages':[{'role':'user','content':'hello'}], 'max_tokens':10}
REPLY = {'id':'chat-fixture','object':'chat.completion','created':1,'model':'test-fixture',
         'choices':[{'index':0,'message':{'role':'assistant','content':'real fixture output'},'finish_reason':'stop'}]}
BILLING = {'ROUTER_ENABLE_PREPAID':'true','ROUTER_DAILY_BUDGET_MICRO_USD':'2200','NANOGPT_API_KEY':'unit-fixture',
           'NANOGPT_PRICE_INPUT_MICRO_USD_PER_MTOK':'1000000','NANOGPT_PRICE_OUTPUT_MICRO_USD_PER_MTOK':'1000000'}


def router(tmp_path, monkeypatch, env, transport, clock=None):
    monkeypatch.setenv('NANOGPT_MODEL','unit-fixture')
    monkeypatch.setenv('VENICE_MODEL','unit-fixture')
    monkeypatch.setenv('OPENROUTER_PAID_MODEL','unit-fixture')
    return UnifiedRouter(_resolve_env_placeholders(CONFIG), tmp_path / 'ledger.db', env=env, transport=transport,
                         **({'monotonic':clock} if clock else {}))


def test_catalog_schema():
    validate(CONFIG, json.loads((ROOT/'config/unified-proxy.schema.json').read_text()))


def test_free_cloud_rate_limit_then_local_then_explicit_prepaid(tmp_path,monkeypatch):
    calls=[]
    def upstream(url, body, token, timeout):
        calls.append((url,token,body['model']))
        return (429,None,'30') if url.startswith(BASES['openrouter']) else (
            (503,None,None) if url.startswith('http://127.0.0.1') else (200,REPLY,None))
    r=router(tmp_path,monkeypatch,{**BILLING,'OPENROUTER_API_KEY':'cloud-fixture'},upstream)
    value,evidence,_=r.chat(PAYLOAD)
    assert value==REPLY and evidence['stage']==3 and evidence['costTier']=='prepaid_payg'
    assert [x[0] for x in calls]==[BASES['openrouter']+'/chat/completions',
        'http://127.0.0.1:11434/v1/chat/completions','http://127.0.0.1:11434/v1/chat/completions',
        BASES['nanogpt']+'/chat/completions']
    assert [x[1] for x in calls]==['cloud-fixture','','','unit-fixture']
    with pytest.raises(HTTPProblem,match='no_eligible_route'):
        r.chat(PAYLOAD)  # all free cooldowns; second prepaid admission exceeds daily budget
    assert len(calls)==4
    assert r.health()['activeRoute']['provider']=='nanogpt'


@pytest.mark.parametrize('alias,flag',[('auto',True),('free',False),('local',False),('nanogpt-prepaid',True)])
def test_never_use_paid_for_free_or_private_request(tmp_path,monkeypatch,alias,flag):
    urls=[]
    def upstream(url,*_):
        urls.append(url)
        return 503,None,None
    r=router(tmp_path,monkeypatch,{**BILLING,'OPENROUTER_API_KEY':'cloud-fixture'},upstream)
    with pytest.raises(HTTPProblem,match='no_eligible_route'):
        r.chat({**PAYLOAD,'model':alias},free_only=flag)
    assert not any(u.startswith(BASES['nanogpt']) for u in urls)
    if alias=='local':
        assert all(u.startswith('http://127.0.0.1') for u in urls)


def test_no_paid_default_and_unconfirmed_cloud_is_ineligible(tmp_path,monkeypatch):
    calls=[]
    def upstream(url,body,*_):
        calls.append((url,body))
        return 200,REPLY,None
    env={**BILLING,'ROUTER_ENABLE_PREPAID':'false','GROQ_API_KEY':'fixture','CEREBRAS_API_KEY':'fixture','GOOGLE_API_KEY':'fixture'}
    r=router(tmp_path,monkeypatch,env,upstream)
    evidence=r.chat(PAYLOAD)[1]
    assert evidence['local'] is True and len(calls)==1
    assert r.health()['stages'][0]['ready'] is False
    assert r.health()['stages'][1]['ready'] is True
    assert r.health()['stages'][1]['readyCount']==2
    assert r.health()['prepaidEnabled'] is False
    assert not any('prepaid' in row['id'] for row in r.models()['data'])


def test_discovery_accepts_only_free_text_and_cache(tmp_path,monkeypatch):
    calls=[]
    def upstream(url,*_):
        calls.append(url)
        rows=[('vendor/free:free','0','0','text'),('vendor/paid:free','0','1','text'),
              ('vendor/plain','0','0','text'),('vendor/audio:free','0','0','audio'),
              ('vendor/tiny-charge:free','0','1e-400','text')]
        return 200,{'data':[dict(id=m,pricing=dict(prompt=p,completion=c),architecture=dict(output_modalities=[a])) for m,p,c,a in rows]},None
    r=router(tmp_path,monkeypatch,{'OPENROUTER_API_KEY':'cloud-fixture'},upstream)
    for _ in range(2):
        names=[m['id'] for m in r.models(True)['data']]
        assert 'vendor/free:free' in names and not any('paid' in x or 'plain' in x or 'audio' in x or 'tiny-charge' in x for x in names)
    assert len(calls)==1


def test_atomic_paid_budget_across_instances(tmp_path):
    db=tmp_path/'ledger.db'
    stores=[Budget(db,200) for _ in range(12)]
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as executor:
        out=list(executor.map(lambda b:b.reserve(100),stores))
    assert sum(out)==2


def test_loopback_http_auth_headers_and_openai_sse(tmp_path,monkeypatch):
    r=router(tmp_path,monkeypatch,{'MASTER_ROUTER_KEY':'unit-fixture'},lambda *_:(200,REPLY,None))
    with RouterHTTPServer(('127.0.0.1',0),r) as server:
        t=threading.Thread(target=server.serve_forever)
        t.start()
        try:
            url=f'http://127.0.0.1:{server.server_port}'
            with pytest.raises(urllib.error.HTTPError) as denied:
                urllib.request.urlopen(url+'/health',timeout=3)
            assert denied.value.code==401
            headers={'Authorization':'Bearer unit-fixture','Content-Type':'application/json','X-Route-Hunter-Free-Only':'1'}
            with urllib.request.urlopen(urllib.request.Request(url+'/v1/models',headers=headers),timeout=3) as resp:
                assert 'local' in [item['id'] for item in json.load(resp)['data']]
            from scripts.sync_capabilities import synchronize
            target = tmp_path / 'capabilities.json'
            revision = synchronize(url, 'unit-fixture', target)
            manifest = json.loads(target.read_text())
            assert manifest['revision'] == revision
            assert manifest['live_verified'] is False
            assert len(manifest['routes']) == sum(len(v) for v in CONFIG['routes'].values())
            assert all(row['cost'] == 0 and row['free_only'] for row in manifest['routes'])
            before = target.read_bytes()
            with pytest.raises(urllib.error.HTTPError):
                synchronize(url, 'wrong-key', target)
            assert target.read_bytes() == before
            with urllib.request.urlopen(urllib.request.Request(url+'/v1/tools',headers=headers),timeout=3) as resp:
                assert {'context_chunk','json_check'} <= {row['id'] for row in json.load(resp)['tools']}
            def execute(tool, arguments, auth=headers):
                data=json.dumps({'tool':tool,'arguments':arguments}).encode()
                with urllib.request.urlopen(urllib.request.Request(url+'/v1/tools/execute',data=data,headers=auth),timeout=3) as resp:
                    return json.load(resp)
            assert execute('json_check',{'text':'{"ok":true}'})['result']['valid'] is True
            assert execute('json_check',{'text':'NaN'})['result']['valid'] is False
            chunks=execute('context_chunk',{'text':'hello '*100,'max_chars':128,'overlap_chars':10})
            assert chunks['cost']==0 and len(chunks['result']['chunks'])>1
            assert all(len(c)<=128 for c in chunks['result']['chunks'])
            for tool,args in [('shell',{'text':'echo hi'}),('context_chunk',{'text':'a','max_chars':1}),('json_check',{'text':'{}','schema':{}})]:
                with pytest.raises(urllib.error.HTTPError) as err:
                    execute(tool,args)
                assert err.value.code==400
            with pytest.raises(urllib.error.HTTPError) as err:
                execute('json_check',{'text':'{}'},{'Content-Type':'application/json'})
            assert err.value.code==401
            body=json.dumps({**PAYLOAD,'stream':True}).encode()
            with urllib.request.urlopen(urllib.request.Request(url+'/v1/chat/completions',data=body,headers=headers),timeout=3) as resp:
                assert resp.headers['X-Route-Hunter-Stage']=='2'
                assert resp.headers['X-Route-Hunter-Cost-Tier']=='free'
                assert resp.headers['X-Route-Hunter-Provider']=='ollama'
                assert resp.headers['X-Route-Hunter-Route-Id'] in r.routes
                assert r.routes[resp.headers['X-Route-Hunter-Route-Id']]['provider']=='ollama'
                assert 'text/event-stream' in resp.headers['Content-Type']
                assert b'data: [DONE]' in resp.read()
        finally:
            server.shutdown()
            t.join(timeout=3)


def test_keyless_bind_explicitly_loopback_only(tmp_path,monkeypatch):
    r=router(tmp_path,monkeypatch,{'ROUTER_ALLOW_UNAUTHENTICATED_LOCALHOST':'true'},lambda *_:(200,REPLY,None))
    assert r.authorized('', '127.0.0.1')
    assert not r.authorized('', '192.168.10.2')
    with pytest.raises(ValueError,match='loopback-only'):
        RouterHTTPServer(('0.0.0.0',0),r)


@pytest.mark.parametrize('route_id,provider,prefix,key_name',[
    ('openrouter-prepaid','openrouter','OPENROUTER_PAID','OPENROUTER_API_KEY'),
    ('nanogpt-prepaid','nanogpt','NANOGPT','NANOGPT_API_KEY'),
    ('venice-prepaid','venice','VENICE','VENICE_API_KEY'),
])
def test_prepaid_adapters_send_key_only_to_pinned_provider(tmp_path,monkeypatch,route_id,provider,prefix,key_name):
    calls=[]
    def upstream(url,body,key,_):
        calls.append((url,body,key))
        reply = json.loads(json.dumps(REPLY))
        reply['choices'][0]['message']['content'] = '{"ok":true}'
        return 200,reply,None
    env={'ROUTER_ENABLE_PREPAID':'true','ROUTER_DAILY_BUDGET_MICRO_USD':'2200',key_name:'unit-fixture',
        prefix+'_PRICE_INPUT_MICRO_USD_PER_MTOK':'1000000',prefix+'_PRICE_OUTPUT_MICRO_USD_PER_MTOK':'1000000'}
    r=router(tmp_path,monkeypatch,env,upstream)
    _,evidence,_=r.chat({**PAYLOAD,'model':route_id,'base_url':'https://example.invalid','max_tokens':10,
                       'response_format':{'type':'json_object'}})
    assert evidence['provider']==provider and calls[0][0]==BASES[provider]+'/chat/completions'
    assert calls[0][2]=='unit-fixture' and 'base_url' not in calls[0][1]
    assert calls[0][1]['max_tokens']==10
    assert calls[0][1]['response_format']=={'type':'json_object'}


def test_template_blanks_fail_closed_on_prepaid(tmp_path,monkeypatch):
    r=router(tmp_path,monkeypatch,{'VENICE_PRICE_OUTPUT_MICRO_USD_PER_MTOK':'','VENICE_API_KEY':'unit-fixture'},lambda *_:(200,REPLY,None))
    assert r.health()['prepaidEnabled'] is False
    assert 'venice-prepaid' not in [m['id'] for m in r.models()['data']]


def test_free_provider_cooldown_shared_across_http_router_instances(tmp_path, monkeypatch):
    calls = []
    def upstream(url, body, token, timeout):
        calls.append(url)
        if url.startswith(BASES['openrouter']):
            return 429, None, '120'
        return 200, REPLY, None
    env = {'OPENROUTER_API_KEY':'unit-fixture'}
    first = router(tmp_path, monkeypatch, env, upstream)
    second = router(tmp_path, monkeypatch, env, upstream)
    assert first.chat(PAYLOAD, free_only=True)[1]['local']
    assert second.chat(PAYLOAD, free_only=True)[1]['local']
    assert sum(url.startswith(BASES['openrouter']) for url in calls) == 1
    assert not second.quota_store.reserve('provider:openrouter', 20, 50)


def test_free_rpd_budget_survives_router_restart(tmp_path, monkeypatch):
    calls = []
    def upstream(url, body, token, timeout):
        calls.append(url)
        return 200, REPLY, None
    env = {'OPENROUTER_API_KEY':'unit-fixture', 'ROUTER_OPENROUTER_RPD':'2'}
    first = router(tmp_path, monkeypatch, env, upstream)
    assert first.chat(PAYLOAD, free_only=True)[1]['provider'] == 'openrouter'
    second = router(tmp_path, monkeypatch, env, upstream)
    assert second.chat(PAYLOAD, free_only=True)[1]['local']
    assert sum(url.startswith(BASES['openrouter']) for url in calls) == 1


def test_discovery_persists_and_expired_catalog_fails_closed(tmp_path, monkeypatch):
    import sqlite3
    calls = []
    def upstream(url, *_):
        calls.append(url)
        return 200, {'data': [
            {'id':'vendor/verified:free','pricing':{'prompt':'0','completion':'0'},
             'architecture':{'output_modalities':['text']}},
            {'id':'vendor/extra-charge:free','pricing':{'prompt':'0','completion':'0','request':'0.01'},
             'architecture':{'output_modalities':['text']}},
        ]}, None
    env = {'OPENROUTER_API_KEY':'unit-fixture'}
    first = router(tmp_path, monkeypatch, env, upstream)
    assert first._discovery() == ('vendor/verified:free',)
    second = router(tmp_path, monkeypatch, env, upstream)
    assert second._discovery() == ('vendor/verified:free',)
    assert len(calls) == 1
    with sqlite3.connect(tmp_path / 'ledger.db') as conn:
        conn.execute("UPDATE free_model_catalog SET fetched_at=0")
    third = router(tmp_path, monkeypatch, env, lambda *_: (503, None, None))
    assert third._discovery() == ()
    with pytest.raises(HTTPProblem, match='model_not_found'):
        third.chat({**PAYLOAD, 'model':'vendor/verified:free'}, free_only=True)


def test_discovery_successful_empty_catalog_removes_previous_models(tmp_path, monkeypatch):
    import sqlite3
    env = {'OPENROUTER_API_KEY':'unit-fixture'}
    initial = {'data':[{'id':'vendor/retired:free','pricing':{'prompt':'0','completion':'0'},
                       'architecture':{'output_modalities':['text']}}]}
    first = router(tmp_path, monkeypatch, env, lambda *_: (200, initial, None))
    assert first._discovery() == ('vendor/retired:free',)
    with sqlite3.connect(tmp_path / 'ledger.db') as conn:
        conn.execute("UPDATE free_model_catalog SET fetched_at=0")
    second = router(tmp_path, monkeypatch, env, lambda *_: (200, {'data':[]}, None))
    assert second._discovery() == ()
    third = router(tmp_path, monkeypatch, env, lambda *_: pytest.fail('fresh empty catalog must be cached'))
    assert third._discovery() == ()


@pytest.mark.parametrize('content,expected',[('{"ok":true}',True),('not json',False),('[]',False),('{"x":NaN}',False)])
def test_quality_json_object(content, expected):
    reply = json.loads(json.dumps(REPLY))
    reply['choices'][0]['message']['content'] = content
    assert valid_completion(reply, {'response_format':{'type':'json_object'}}) is expected


def test_quality_invalid_json_fails_over(tmp_path, monkeypatch):
    calls = []
    def upstream(url, *_):
        calls.append(url)
        reply = json.loads(json.dumps(REPLY))
        if not url.startswith(BASES['openrouter']):
            reply['choices'][0]['message']['content'] = '{"ok":true}'
        return 200, reply, None
    r = router(tmp_path, monkeypatch, {'OPENROUTER_API_KEY':'unit-fixture'}, upstream)
    result, evidence, _ = r.chat({**PAYLOAD,'response_format':{'type':'json_object'}}, free_only=True)
    assert evidence['local'] and len(calls) == 2
    assert json.loads(result['choices'][0]['message']['content']) == {'ok':True}


def test_quality_tool_calls():
    payload = {'tools':[{'type':'function','function':{'name':'lookup'}}], 'tool_choice':'required'}
    reply = json.loads(json.dumps(REPLY))
    msg = reply['choices'][0]['message']
    assert not valid_completion(reply, payload)
    msg['content'] = None
    msg['tool_calls'] = [{'id':'call_1','type':'function','function':{'name':'lookup','arguments':'{"q":"test"}'}}]
    assert valid_completion(reply, payload)
    assert not valid_completion(reply, {**payload,'tool_choice':'none'})
    msg['tool_calls'][0]['function']['arguments'] = '[]'
    assert not valid_completion(reply, payload)
    msg['tool_calls'][0]['function']['arguments'] = '{}'
    msg['tool_calls'][0]['function']['name'] = 'unlisted'
    assert not valid_completion(reply, payload)
    msg['tool_calls'][0]['function']['name'] = 'lookup'
    msg['tool_calls'].append(dict(msg['tool_calls'][0]))
    assert not valid_completion(reply, payload)


@pytest.mark.parametrize('cloud_env',[{'RENDER':'true'},{'ROUTER_REQUIRE_POSTGRES':'true'}])
def test_cloud_requires_persistent_state(tmp_path, monkeypatch, cloud_env):
    with pytest.raises(ValueError, match='Persistent PostgreSQL state is required'):
        router(tmp_path, monkeypatch, cloud_env, lambda *_: pytest.fail('upstream must not be called'))
    assert not (tmp_path / 'ledger.db').exists()


def test_strict_free_deployment_rejects_prepaid(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match='Prepaid must remain disabled'):
        router(tmp_path, monkeypatch, {**BILLING,'ROUTER_STRICT_FREE_ONLY':'true'},
               lambda *_: pytest.fail('upstream must not be called'))
    assert not (tmp_path / 'ledger.db').exists()


@pytest.mark.parametrize('auth_env',[
    {},
    {'MASTER_ROUTER_KEY':'short'},
    {'MASTER_ROUTER_KEY':'x'*32,'ROUTER_ALLOW_UNAUTHENTICATED_LOCALHOST':'true'},
    {'MASTER_ROUTER_KEY':' '+('x'*32)},
    {'MASTER_ROUTER_KEY':('x'*32)+' '},
])
def test_cloud_rejects_weak_auth_before_state(tmp_path, monkeypatch, auth_env):
    from unittest.mock import patch
    env = {'ROUTER_REQUIRE_POSTGRES':'true','ROUTER_STATE_DATABASE_URL':'postgresql://127.0.0.1:1/unreachable',**auth_env}
    with patch('unified_router.QuotaStore', side_effect=AssertionError('state must not initialize')):
        with pytest.raises(ValueError, match='non-keyless master key'):
            router(tmp_path, monkeypatch, env, lambda *_: pytest.fail('upstream must not be called'))
    assert not (tmp_path / 'ledger.db').exists()


def test_two_pass_gateway_acceptance_uses_real_http_without_inference(tmp_path, monkeypatch):
    from scripts.verify_gateway import verify
    key = "test-router-key-1234567890"
    def forbidden(*args):
        pytest.fail("tools-only smoke must not call any upstream model")
    r = router(tmp_path, monkeypatch, {"MASTER_ROUTER_KEY": key}, forbidden)
    with RouterHTTPServer(("127.0.0.1", 0), r) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}"
            result = verify(url, key, require_inference=False)
            assert result["tools_verified"] is True
            assert result["inference_verified"] is False
            assert len(result["passes"]) == 2
            assert all(p["tools_verified"] and not p["inference_verified"] for p in result["passes"])
            with pytest.raises(urllib.error.HTTPError):
                verify(url, "wrong-test-key-1234567890", require_inference=False)
        finally:
            server.shutdown()
            thread.join(timeout=3)


def test_named_route_acceptance_rejects_wrong_route_same_provider(tmp_path, monkeypatch):
    from scripts.verify_gateway import verify
    from unified_router import Handler
    key = "test-router-key-1234567890"
    env = {"MASTER_ROUTER_KEY": key, "OPENROUTER_API_KEY": "fixture",
           "ROUTER_CLOUD_FREE_ACCOUNT_CONFIRMED": "true"}
    def upstream(url, body, token, timeout):
        return 200, REPLY, None
    r = router(tmp_path, monkeypatch, env, upstream)
    route_id = next(x["id"] for x in r.routes.values()
                    if x["provider"] == "openrouter" and x["stage"] == 1)
    original = Handler.send_header
    def wrong_header(self, keyword, value):
        if keyword == "X-Route-Hunter-Route-Id":
            value = "different-route"
        return original(self, keyword, value)
    monkeypatch.setattr(Handler, "send_header", wrong_header)
    with RouterHTTPServer(("127.0.0.1", 0), r) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}"
            with pytest.raises(ValueError, match="Named route did not return valid free inference"):
                verify(url, key, route_ids=(route_id,))
        finally:
            server.shutdown()
            thread.join(timeout=3)


def test_villa_scoped_tools(tmp_path, monkeypatch):
    key = 'b' * 64
    r = router(tmp_path, monkeypatch, {'MASTER_ROUTER_KEY':'unit-fixture', 'VILLA_TOOLS_TOKEN':key}, None)
    with RouterHTTPServer(('127.0.0.1',0),r) as server:
        t = threading.Thread(target=server.serve_forever)
        t.start()
        try:
            def call(path, body=None):
                req = urllib.request.Request(f'http://127.0.0.1:{server.server_port}'+path,
                    headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'},
                    data=None if body is None else json.dumps(body).encode())
                with urllib.request.urlopen(req,timeout=3) as resp:
                    return json.load(resp)
            assert call('/v1/capabilities')['policy']=='STRICT_FREE_ONLY'
            assert {x['id'] for x in call('/v1/tools')['tools']}=={'context_chunk','json_check'}
            assert call('/v1/tools/execute',{'tool':'json_check','arguments':{'text':'{}'}})['result']['valid']
            for path,body in [('/v1/chat/completions',PAYLOAD),('/v1/routes/status',None),
                              ('/v1/tools/execute',{'tool':'tts','arguments':{}})]:
                with pytest.raises(urllib.error.HTTPError) as err:
                    call(path,body)
                assert err.value.code==403
        finally:
            server.shutdown()
            t.join()
def _catalog_entry(model, completion='0'):
    return {'id':model,'pricing':{'prompt':'0','completion':completion},
            'architecture':{'output_modalities':['text']}}

def test_public_dynamic_fallback_shares_quota_and_preserves_privacy(tmp_path,monkeypatch):
    calls=[]
    def upstream(url,body,key,timeout):
        calls.append((url,body,key))
        if '/models?' in url:
            assert body is None and key==''
            return 200,{'data':[_catalog_entry('vendor/coder:free'),
                                _catalog_entry('vendor/paid:free','0.001')]},None
        if url.startswith(BASES['openrouter']):
            assert body['provider']['max_price']=={'prompt':0,'completion':0}
            if body['model']=='openrouter/free':
                return 503,None,None
            assert body['model']=='vendor/coder:free'
            return 200,REPLY,None
        return 503,None,None
    env={'OPENROUTER_API_KEY':'fixture','ROUTER_DYNAMIC_FREE_FALLBACK':'true',
         'ROUTER_BALANCE_FREE_QUOTA':'true','ROUTER_SMART_TASKS':'true'}
    r=router(tmp_path,monkeypatch,env,upstream)
    assert 'vendor/coder:free' not in {x['id'] for x in r._candidates('free',True)}
    assert not calls
    assert all(x['stage']==2 for x in r._candidates('auto',True,local_only=True))
    assert not calls
    _,evidence,_=r.chat({**PAYLOAD,'model':'free','task_hint':'general'},public_only=True)
    assert evidence['id']=='vendor/coder:free'
    assert evidence['costTier']=='free'
    assert [b['model'] for _,b,_ in calls if b is not None]==['openrouter/free','vendor/coder:free']
    limit=r._free_quota(r._dynamic_row('vendor/coder:free'))
    quota=r.quota_store.snapshot([limit])[limit[0]]
    assert quota['rpdRemaining']==quota['localRpdLimit']-2

def test_dynamic_fallback_never_bypasses_provider_rate_limit(tmp_path,monkeypatch):
    calls=[]
    def upstream(url,body,key,timeout):
        calls.append(url)
        if '/models?' in url:
            return 200,{'data':[_catalog_entry('vendor/coder:free')]},None
        if url.startswith(BASES['openrouter']):
            return 429,None,'120'
        return 503,None,None
    r=router(tmp_path,monkeypatch,{'OPENROUTER_API_KEY':'fixture',
        'ROUTER_DYNAMIC_FREE_FALLBACK':'true','ROUTER_BALANCE_FREE_QUOTA':'true'},upstream)
    with pytest.raises(HTTPProblem,match='no_eligible_route'):
        r.chat(PAYLOAD,public_only=True)
    assert sum(u.startswith(BASES['openrouter']) and '/chat/completions' in u for u in calls)==1
    assert not r._dynamic_candidates('general')
    assert sum('/models?' in u for u in calls)==1

def test_dynamic_catalog_duplicate_prices_fail_closed(tmp_path,monkeypatch):
    def upstream(url,body,key,timeout):
        assert '/models?' in url
        return 200,{'data':[_catalog_entry('vendor/coder:free'),
                            _catalog_entry('vendor/coder:free','1')]},None
    r=router(tmp_path,monkeypatch,{'OPENROUTER_API_KEY':'fixture',
         'ROUTER_DYNAMIC_FREE_FALLBACK':'true'},upstream)
    assert r._dynamic_candidates('coding')==[]
    assert r._discovery()==()

def test_dynamic_fallback_limit_and_task_rank(tmp_path,monkeypatch):
    rows=[_catalog_entry('vendor/a:free'),_catalog_entry('vendor/z-coder:free'),
          _catalog_entry('vendor/b:free')]
    r=router(tmp_path,monkeypatch,{'OPENROUTER_API_KEY':'fixture','ROUTER_DYNAMIC_FREE_FALLBACK':'true',
        'ROUTER_DYNAMIC_FREE_LIMIT':'1','ROUTER_SMART_TASKS':'true'},lambda *_:(200,{'data':rows},None))
    assert [x['id'] for x in r._dynamic_candidates('coding')]==['vendor/z-coder:free']
