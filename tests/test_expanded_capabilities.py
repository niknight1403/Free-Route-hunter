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

def test_real_mcp_stdio():
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    async def check():
        async with stdio_client(StdioServerParameters(command=sys.executable,args=['-m','scripts.mcp_server'])) as (read,write):
            async with ClientSession(read,write) as session:
                await session.initialize()
                tools=await session.list_tools()
                assert {x.name for x in tools.tools}=={'context_chunk','json_check','tts_wav'}
                result=await session.call_tool('json_check',{'text':'{"ok":true}'})
                assert not result.isError and result.structuredContent['result']['valid'] is True
                speech=await session.call_tool('tts_wav',{'text':'Hallo Welt'})
                assert not speech.isError
                with wave.open(io.BytesIO(base64.b64decode(speech.structuredContent['result']['audio_base64'])),'rb') as wav:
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
