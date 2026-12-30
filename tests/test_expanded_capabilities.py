import asyncio
import base64
import io
import json
import sys
import wave
import pytest
from plugins.tool_gateway import execute_tool, available_tools
from scripts.prepare_kaggle_gpu import prepare

def test_real_local_wav():
    assert 'tts_wav' in {x['id'] for x in available_tools()}
    reply=execute_tool({'tool':'tts_wav','arguments':{'text':'Hallo, Free Route Hunter.', 'language':'de'}})
    audio=base64.b64decode(reply['result']['audio_base64'],validate=True)
    with wave.open(io.BytesIO(audio),'rb') as wav:
        assert wav.getnframes()>0 and wav.getframerate()==reply['result']['sample_rate']
        assert any(wav.readframes(wav.getnframes()))
    assert reply['cost']==0
    for args in ({'text':'x'*241},{'text':'test','language':'--help'},{'text':'test','rate':500}):
        with pytest.raises(ValueError):
            execute_tool({'tool':'tts_wav','arguments':args})


def test_public_data_tools_are_fixed_and_public_only(monkeypatch):
    from plugins import public_data_tools
    monkeypatch.setattr(public_data_tools, '_pace', lambda _provider: None)
    def request(url, accept, timeout=8.0):
        if url.startswith(public_data_tools.WIKIDATA_ENDPOINT):
            assert accept == 'application/json' and 'language=de' in url
            return json.dumps({'search':[{'id':'Q42','label':'Douglas Adams','description':'writer'}]}).encode()
        if url.startswith(public_data_tools.ARXIV_ENDPOINT):
            assert accept == 'application/atom+xml'
            return b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>https://arxiv.org/abs/2601.12345</id><title>Bounded Search</title><summary>Public paper</summary><published>2026-01-01T00:00:00Z</published></entry></feed>'
        raise AssertionError('unexpected public-data endpoint')
    monkeypatch.setattr(public_data_tools, '_request_bytes', request)
    wiki = execute_tool({'tool':'wikidata_search','arguments':{'text':'Douglas Adams','public_only':True,'language':'de'}})
    paper = execute_tool({'tool':'arxiv_search','arguments':{'text':'bounded systems','public_only':True}})
    assert wiki['cost'] == 0 and wiki['result']['results'][0]['id'] == 'Q42'
    assert paper['cost'] == 0 and paper['result']['results'][0]['url'].startswith('https://arxiv.org/abs/')
    with pytest.raises(ValueError):
        execute_tool({'tool':'wikidata_search','arguments':{'text':'private','public_only':False}})
    with pytest.raises(ValueError):
        public_data_tools.wikidata_search('test', public_only=True, language=[])


def test_tts_auto_falls_back_from_piper_to_local(monkeypatch):
    from plugins import tts_local, tts_neural
    monkeypatch.setattr(tts_neural, 'available', lambda: True)
    monkeypatch.setattr(tts_neural, 'synthesize', lambda *_: (_ for _ in ()).throw(ValueError('piper unavailable')))
    monkeypatch.setattr(tts_local, 'available', lambda: True)
    monkeypatch.setattr(tts_local, 'synthesize', lambda text, language, rate: {'engine':'local-fallback','sample_rate':22050})
    result = execute_tool({'tool':'tts_auto_wav','arguments':{'text':'Hallo','language':'de'}})
    assert result['cost'] == 0 and result['result']['engine'] == 'local-fallback'


def test_real_mcp_stdio():
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    def is_error(result):
        # mcp 1.x exposes isError/structuredContent, mcp 2.x is_error/structured_content.
        return getattr(result, 'isError', getattr(result, 'is_error', False))

    def unpack(result):
        assert not is_error(result)
        structured = getattr(result, 'structuredContent', None)
        if structured is None:
            structured = getattr(result, 'structured_content', None)
        if structured is not None:
            return structured
        texts = [x.text for x in result.content if getattr(x, 'type', None) == 'text']
        assert len(texts) == 1
        return json.loads(texts[0])
    async def check():
        async with stdio_client(StdioServerParameters(command=sys.executable,args=['-m','scripts.mcp_server'])) as (read,write):
            async with ClientSession(read,write) as session:
                await session.initialize()
                tools=await session.list_tools()
                names={x.name for x in tools.tools}
                assert {'context_chunk','json_check','tts_wav','tts_auto_wav','python_check',
                        'sha256_text','text_diff','wikidata_search','arxiv_search'} <= names
                result=await session.call_tool('json_check',{'text':'{"ok":true}'})
                assert unpack(result)['result']['valid'] is True
                parsed=await session.call_tool('python_check',{'text':'x=1'})
                assert unpack(parsed)['result']['valid'] is True
                diff=await session.call_tool('text_diff',{'text':'a','after':'b'})
                assert '-a' in unpack(diff)['result']['diff']
                speech=await session.call_tool('tts_wav',{'text':'Hallo Welt'})
                assert not is_error(speech)
                with wave.open(io.BytesIO(base64.b64decode(unpack(speech)['result']['audio_base64'])),'rb') as wav:
                    assert wav.getnframes()>0
    asyncio.run(asyncio.wait_for(check(),timeout=30))

def test_kaggle_bundle_is_private_bounded_no_execution(tmp_path):
    p=prepare('test-user','frh-test',tmp_path/'bundle',['Write a Python function.'])
    meta=json.loads((p/'kernel-metadata.json').read_text())
    assert meta['is_private'] and meta['enable_gpu'] and not meta['enable_tpu']
    code=(p/'batch.py').read_text()
    compile(code,'batch.py','exec')
    assert 'trust_remote_code=False' in code and 'torch.cuda.is_available()' in code
    with pytest.raises(ValueError):
        prepare('test-user','frh-test',tmp_path/'bad',['x']*5)


def test_real_http_tts(tmp_path):
    import threading
    import urllib.request
    import urllib.error
    from pathlib import Path
    from route_hunter_runner import _resolve_env_placeholders
    from unified_router import UnifiedRouter, RouterHTTPServer
    config = _resolve_env_placeholders(json.loads(Path('routes.json').read_text()))
    router = UnifiedRouter(config, tmp_path/'ledger.db', env={'MASTER_ROUTER_KEY':'fixture-local-tts-key'},
                           transport=lambda *_:pytest.fail('TTS must not call a cloud provider'))
    with RouterHTTPServer(('127.0.0.1',0),router) as server:
        thread=threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            url=f'http://127.0.0.1:{server.server_port}/v1/tools/execute'
            body=json.dumps({'tool':'tts_wav','arguments':{'text':'Guten Tag'}}).encode()
            with pytest.raises(urllib.error.HTTPError) as err:
                urllib.request.urlopen(urllib.request.Request(url,data=body),timeout=10)
            assert err.value.code==401
            headers={'Authorization':'Bearer fixture-local-tts-key','Content-Type':'application/json'}
            with urllib.request.urlopen(urllib.request.Request(url,data=body,headers=headers),timeout=20) as response:
                payload=json.load(response)
            assert payload['cost']==0
            with wave.open(io.BytesIO(base64.b64decode(payload['result']['audio_base64'])),'rb') as audio:
                assert audio.getnframes()>0
        finally:
            server.shutdown()
            thread.join(timeout=3)


def test_two_pass_production_tools_acceptance(tmp_path, capsys):
    import threading
    from pathlib import Path
    from route_hunter_runner import _resolve_env_placeholders
    from unified_router import UnifiedRouter, RouterHTTPServer
    config = _resolve_env_placeholders(json.loads(Path('routes.json').read_text()))
    env = {'MASTER_ROUTER_KEY':'fixture-tools-key-not-for-production',
           'ROUTER_STARTUP_TOOL_ACCEPTANCE':'true', 'ROUTER_BALANCE_FREE_QUOTA':'true',
           'ROUTER_SMART_TASKS':'true','ROUTER_RESOURCE_GUARD':'true'}
    router = UnifiedRouter(config, tmp_path/'ledger.db', env=env,
                           transport=lambda *_:pytest.fail('tool acceptance must not call any upstream'))
    with RouterHTTPServer(('127.0.0.1',0),router) as server:
        thread=threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            result = router.run_tool_acceptance(server.server_port)
            assert result['passes']==2 and result['toolsVerified'] and result['ttsVerified']
            assert result['devToolsVerified'] and result['smartRuntimeVerified']
            assert not result['inferenceVerified']
            status=router.route_status()
            assert status['toolAcceptance']==result and status['quotaBalancingEnabled']
            assert 'fixture-tools-key-not-for-production' not in capsys.readouterr().out
            assert router.run_tool_acceptance(server.server_port)['state']=='quota_or_cooldown'
        finally:
            server.shutdown()
            thread.join(timeout=3)
    env['ROUTER_STARTUP_TOOL_ACCEPTANCE']='false'
    assert router.run_tool_acceptance(1) is None
