import json
from datetime import datetime, timezone
from pathlib import Path
import pytest
from plugins.provider_inventory import ProviderInventory, PROVIDERS, ALL_PROVIDERS, read_snapshot, write_snapshot, _local_url, _strict_json, TTL_SECONDS


def row(report,p):
    return next(x for x in report['providers'] if x['provider']==p)


def free(id_='org/model:free',price='0'):
    return {'id':id_,'pricing':{'prompt':price,'completion':'0','request':'0'},'architecture':{'output_modalities':['text']}}


@pytest.mark.parametrize('provider',['google','groq','cerebras','sambanova','mistral','huggingface'])
def test_all_authenticated_get_adapters_are_fixed_and_never_eligible(provider):
    calls=[];url,names,auth=PROVIDERS[provider];key='fixture-key-00000000'
    def fetch(u,h,t,*,direct):
        calls.append((u,h,t,direct));return 200,{'models':[{'name':'models/gemini-unit','supportedGenerationMethods':['generateContent']}] } if provider=='google' else {'data':[{'id':'org/test-model'}]},None
    inventory=ProviderInventory({names[0]:key,'ROUTER_'+provider.upper()+'_METADATA_OPT_IN':'true','ROUTER_'+provider.upper()+'_METADATA_TERMS_CONFIRMED':'true'},fetch=fetch)
    report=inventory.scan(account_metadata=True,local=False)
    assert len(calls)==1 and calls[0][0]==url and calls[0][-1] is True
    assert calls[0][1]==({'x-goog-api-key':key} if auth=='google' else {'Authorization':'Bearer '+key})
    result=row(report,provider);assert result['metadataState']=='catalog_ok' and result['credentialState']=='metadata_authenticated'
    assert result['models'] and not result['models'][0]['catalogPriceZero'] and result['executionEligible'] is False
    assert result['quotaVerified'] is False and result['freeAccountVerified'] is False
    assert key not in json.dumps(report)


def test_no_opt_in_placeholder_and_conflicting_aliases_send_no_requests():
    def fetch(*a,**kw):pytest.fail('network not allowed')
    env={'GROQ_API_KEY':'gsk_...','GEMINI_API_KEY':'fixture-alpha-0001','GOOGLE_API_KEY':'fixture-beta-00001',
         'ROUTER_GROQ_METADATA_OPT_IN':'true','ROUTER_GROQ_METADATA_TERMS_CONFIRMED':'true','ROUTER_GOOGLE_METADATA_OPT_IN':'true','ROUTER_GOOGLE_METADATA_TERMS_CONFIRMED':'true','ROUTER_CEREBRAS_METADATA_OPT_IN':'true','ROUTER_CEREBRAS_METADATA_TERMS_CONFIRMED':'true',
         'MISTRAL_API_KEY':'fixture-key-0000000','GITHUB_TOKEN':'fixture-github-0000','ENABLE_GITHUB_MODELS':'true'}
    report=ProviderInventory(env,fetch=fetch).scan(account_metadata=True,local=False)
    assert row(report,'groq')['metadataState']=='placeholder_credential'
    assert row(report,'google')['metadataState']=='conflicting_credentials'
    assert row(report,'cerebras')['metadataState']=='missing_credential'
    assert row(report,'mistral')['metadataState']=='disabled'
    assert row(report,'github-models')['metadataState']=='service_retired'
    assert 'fixture-' not in json.dumps(report)


def test_openrouter_strict_filter_and_no_credentials():
    calls=[]
    def fetch(url,headers,timeout,*,direct):
        calls.append((url,headers,direct))
        return 200,{'data':[free(),free('paid/model:free','0.001'),free('paid/model'),free('~org/alias:free'),
                            {'id':'bad/missing:free','pricing':{'prompt':'0'},'architecture':{'output_modalities':['text']}}]},None
    report=ProviderInventory({'OPENROUTER_API_KEY':'fixture-or-key-000001'},fetch=fetch).scan(public_catalog=True,local=False)
    result=row(report,'openrouter');assert result['models']==[{'id':'org/model:free','catalogPriceZero':True,'installedLocally':False}]
    assert calls==[(PROVIDERS['openrouter'][0],{},False)]
    assert result['credentialState']=='present_unverified' and not result['executionEligible']


def test_duplicate_catalog_fails_closed():
    def fetch(*a,**kw):return 200,{'data':[free(),free(price='0.1')]},None
    assert row(ProviderInventory({},fetch=fetch).scan(public_catalog=True,local=False),'openrouter')['metadataState']=='malformed'


def test_local_inventory_filters_remote_and_cloud_and_endpoint_validation():
    calls=[]
    def fetch(url,headers,t,*,direct):
        calls.append((url,headers,direct))
        return 200,{'models':[{'name':'qwen2.5-coder:1.5b','size':100},{'name':'remote:cloud','size':100},
                              {'name':'other','remote_host':'example.invalid','size':1},{'name':'fake','size':0}]},None
    inv=ProviderInventory({'OLLAMA_BASE_URL':'http://127.0.0.1:12345/v1'},fetch=fetch)
    report=inv.scan();r=row(report,'ollama');assert r['metadataState']=='local_inventory_ok'
    assert r['models']==[{'id':'qwen2.5-coder:1.5b','catalogPriceZero':None,'installedLocally':True}]
    assert r['executionEligible'] is False and calls==[('http://127.0.0.1:12345/api/tags',{},True)]
    assert all(_local_url(url) is None for url in ('https://ollama.com','http://169.254.169.254','http://127.0.0.1/other','http://user:pass@127.0.0.1','http://127.0.0.1:12345?secret=x'))


@pytest.mark.parametrize('code,state',[(401,'auth_denied'),(403,'auth_denied'),(429,'rate_limited'),(503,'unavailable')])
def test_status_backoff(code,state):
    calls=[];clock=[1000]
    def fetch(*a,**kw):calls.append(1);return code,None,'120'
    inv=ProviderInventory({},fetch=fetch,clock=lambda:clock[0]); first=inv.scan(public_catalog=True,local=False)
    assert row(first,'openrouter')['metadataState']==state
    if code in (429,503):
        assert row(inv.scan(public_catalog=True,local=False),'openrouter')['metadataState']=='cooldown' and len(calls)==1
        clock[0]+=121;assert row(inv.scan(public_catalog=True,local=False),'openrouter')['metadataState']==state and len(calls)==2


def test_snapshot_validation_stale_and_symlink(tmp_path):
    current=datetime.now(timezone.utc).timestamp()
    inv=ProviderInventory({},fetch=lambda *a,**kw:(200,{'data':[free()]},None),clock=lambda:current)
    snapshot=inv.scan(public_catalog=True,local=False)
    p=tmp_path/'report.json';write_snapshot(p,snapshot)
    assert read_snapshot(p,now=current)==snapshot
    stale=read_snapshot(p,now=current+TTL_SECONDS+1)
    assert row(stale,'openrouter')['metadataState']=='stale' and not row(stale,'openrouter')['models']
    assert row(stale,'github-models')['metadataState']=='service_retired'
    link=tmp_path/'link';link.symlink_to(p)
    assert read_snapshot(link)['checkedAt'] is None
    assert read_snapshot(None)['checkedAt'] is None
    snapshot['providers'][0]['executionEligible']=True;p.write_text(json.dumps(snapshot))
    assert read_snapshot(p)['checkedAt'] is None


def test_strict_json_rejects_duplicate_and_nonfinite():
    for raw in ('{"x":1,"x":2}','{"x":NaN}'):
        with pytest.raises(ValueError):_strict_json(raw)


def test_mock_flag_and_missing_terms_confirmations_are_offline():
    def fetch(*a,**kw):pytest.fail('network not allowed')
    env={'USE_MOCK_SERVICES':'true','GROQ_API_KEY':'fixture-key-00000000','ROUTER_GROQ_METADATA_OPT_IN':'true','ROUTER_GROQ_METADATA_TERMS_CONFIRMED':'true'}
    report=ProviderInventory(env,fetch=fetch).scan(public_catalog=True,account_metadata=True,local=True)
    assert all(not x['models'] and not x['executionEligible'] for x in report['providers'])
    env.pop('USE_MOCK_SERVICES');env.pop('ROUTER_GROQ_METADATA_TERMS_CONFIRMED')
    assert row(ProviderInventory(env,fetch=fetch).scan(account_metadata=True,local=False),'groq')['metadataState']=='disabled'


def test_authenticated_endpoint_is_read_only_and_tools_token_cannot_access(tmp_path,monkeypatch):
    import threading,urllib.request,urllib.error
    from unified_router import UnifiedRouter,RouterHTTPServer
    from route_hunter_runner import _resolve_env_placeholders
    cfg=json.loads((Path(__file__).resolve().parents[1]/'routes.json').read_text())
    for key in ('NANOGPT_MODEL','VENICE_MODEL','OPENROUTER_PAID_MODEL'):
        monkeypatch.setenv(key,'fixture-model')
    p=tmp_path/'report.json'; report=ProviderInventory({},fetch=lambda *a,**kw:(200,{'data':[free()]},None)).scan(public_catalog=True,local=False)
    write_snapshot(p,report)
    def forbidden(*a,**kw):pytest.fail('GET inventory must not perform an upstream request')
    router=UnifiedRouter(_resolve_env_placeholders(cfg),tmp_path/'state.db',env={'MASTER_ROUTER_KEY':'unit-fixture','VILLA_TOOLS_TOKEN':'a'*64,'ROUTER_PROVIDER_INVENTORY_PATH':str(p)},transport=forbidden)
    with RouterHTTPServer(('127.0.0.1',0),router) as server:
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        url=f'http://127.0.0.1:{server.server_port}/v1/provider-inventory'
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with pytest.raises(urllib.error.HTTPError) as err:opener.open(url,timeout=3)
            assert err.value.code==401
            with pytest.raises(urllib.error.HTTPError) as err:opener.open(urllib.request.Request(url,headers={'Authorization':'Bearer '+'a'*64}),timeout=3)
            assert err.value.code==403
            with opener.open(urllib.request.Request(url,headers={'Authorization':'Bearer unit-fixture'}),timeout=3) as response:
                assert json.load(response)==report
            with pytest.raises(urllib.error.HTTPError) as err:
                opener.open(urllib.request.Request(url,method='POST',data=b'{}',headers={'Authorization':'Bearer unit-fixture'}),timeout=3)
            assert err.value.code==404
        finally:server.shutdown();thread.join()


def test_retry_after_date_and_longer_than_hour_are_honored():
    from email.utils import formatdate
    clock=[1000];calls=[]
    def fetch(*a,**kw):calls.append(1);return 429,None,formatdate(clock[0]+7200,usegmt=True)
    inv=ProviderInventory({},fetch=fetch,clock=lambda:clock[0]);inv.scan(public_catalog=True,local=False)
    clock[0]+=3601
    assert row(inv.scan(public_catalog=True,local=False),'openrouter')['metadataState']=='cooldown' and len(calls)==1
