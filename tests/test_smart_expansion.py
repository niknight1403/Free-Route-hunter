import pytest
from plugins.task_router import classify,rank
from plugins.resource_guard import LocalGuard
from plugins.tool_gateway import execute_tool

def test_classification_and_rank():
    assert classify({'messages':[{'role':'user','content':'Python code debug'}]})=='coding'
    assert classify({'messages':[],'max_tokens':64})=='fast'
    assert classify({'tools':[{}]})=='structured'
    assert rank({'model':'qwen2.5-coder:7b'},'coding') < rank({'model':'gemma3:1b'},'coding')
    with pytest.raises(ValueError): classify({},'unknown')

def test_ram_and_parallel_guard():
    g=LocalGuard(1,1024,False)
    assert g.acquire(1024**3) is None
    assert g.acquire(None) is None
    ticket=g.acquire(100*1024**2)
    assert ticket==662
    assert g.acquire(1) is None
    g.release(ticket)
    assert g.status()['estimatedReservedMiB']==0

def test_dev_tools():
    assert execute_tool({'tool':'python_check','arguments':{'text':'x=1'}})['result']['valid']
    assert not execute_tool({'tool':'python_check','arguments':{'text':'if:'}})['result']['valid']
    assert execute_tool({'tool':'sha256_text','arguments':{'text':'abc'}})['result']['sha256']=='ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad'
    assert '+b' in execute_tool({'tool':'text_diff','arguments':{'text':'a','after':'b'}})['result']['diff']

def test_gpu_evidence_rejects_cpu():
    from scripts.verify_gpu_evidence import verify
    with pytest.raises(ValueError): verify({'device':'CPU','passes':2})


def test_router_prefers_coder_and_preserves_local_only(tmp_path):
    import json
    from pathlib import Path
    from route_hunter_runner import _resolve_env_placeholders
    from unified_router import UnifiedRouter
    config=_resolve_env_placeholders(json.loads(Path('routes.json').read_text()))
    calls=[]
    def upstream(url,body,token,timeout):
        calls.append((url,body))
        assert url.startswith('http://127.0.0.1:11434/')
        if url.endswith('/api/tags'):
            return 200,{'models':[{'name':'qwen2.5-coder:7b','size':100*1024**2},{'name':'qwen2.5:1.5b','size':80*1024**2}]},None
        if url.endswith('/api/ps'):
            return 200,{'models':[{'name':'qwen2.5-coder:7b','size_vram':0}]},None
        assert 'task_hint' not in body
        return 200,{'choices':[{'message':{'role':'assistant','content':'ok'},'finish_reason':'stop'}]},None
    r=UnifiedRouter(config,tmp_path/'ledger.db',env={'ROUTER_OLLAMA_REQUIRE_INSTALLED':'true',
        'ROUTER_SMART_TASKS':'true','ROUTER_RESOURCE_GUARD':'true','ROUTER_LOCAL_RAM_BUDGET_MIB':'1024',
        'OPENROUTER_API_KEY':'fixture'},transport=upstream)
    _,evidence,_=r.chat({'model':'auto','messages':[{'role':'user','content':'Implement Python code'}]},local_only=True)
    assert evidence['id']=='ollama-coder' and evidence['task']=='coding'
    assert r.route_status()['lastLocalGpuObservation']['residentVramBytes']==0
    assert len(calls)==3
