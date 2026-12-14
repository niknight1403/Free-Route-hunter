"""Real local LiteLLM->Free Route Hunter->Ollama inference, no provider keys."""
import json
import os
import urllib.request
import urllib.error
import time

def main():
    key=os.environ['LITELLM_MASTER_KEY']
    base='http://127.0.0.1:4000'
    headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'}
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(30):
        try:
            with opener.open(urllib.request.Request(base+'/v1/models',headers=headers),timeout=5) as response:
                models=json.load(response)
            if 'local' in {x['id'] for x in models['data']}:
                break
        except (OSError,ValueError,KeyError):
            time.sleep(2)
    else:
        raise RuntimeError('LiteLLM model catalog unavailable')
    try:
        opener.open(base+'/v1/models',timeout=5).close()
    except urllib.error.HTTPError as error:
        if error.code not in (401,403):
            raise
    else:
        raise RuntimeError('LiteLLM catalog did not require authentication')
    payload={'model':'local','messages':[{'role':'user','content':'Say hello in one short sentence.'}],
             'max_tokens':128,'stream':False}
    with opener.open(urllib.request.Request(base+'/v1/chat/completions',
            data=json.dumps(payload).encode(),headers=headers),timeout=90) as response:
        reply=json.load(response)
    if not reply['choices'][0]['message']['content'].strip():
        raise RuntimeError('No valid local completion')
    print(json.dumps({'litellm_http_verified':True,'local_cpu_inference_verified':True,'gpu_verified':False}))

if __name__=='__main__':
    main()
