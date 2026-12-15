"""Prepare or explicitly submit one private, bounded free-quota Kaggle batch.
No server, tunnel, recurring scheduler, paid compute or account creation.
"""
import argparse
import json
import re
import subprocess
from pathlib import Path

BATCH = '''import json
import torch
from transformers import AutoModelForCausalLM, AutoTokenizer
from pathlib import Path
if not torch.cuda.is_available():
    raise RuntimeError("GPU unavailable; no CPU or paid fallback")
model_id = "Qwen/Qwen2.5-Coder-1.5B-Instruct"
revision = "71754d9e15bcc0c2223ad2854682b4ea58fd6f66"
tokenizer = AutoTokenizer.from_pretrained(model_id, revision=revision, trust_remote_code=False)
model = AutoModelForCausalLM.from_pretrained(model_id, revision=revision,
    trust_remote_code=False, use_safetensors=True, torch_dtype=torch.float16).to("cuda").eval()
tasks = json.loads(PROMPTS_JSON)
results = []
with torch.inference_mode():
    for prompt in tasks:
        text = tokenizer.apply_chat_template([{"role":"user","content":prompt}],
            tokenize=False, add_generation_prompt=True)
        inputs = tokenizer(text, return_tensors="pt", truncation=True, max_length=2048).to("cuda")
        output = model.generate(**inputs, max_new_tokens=128, do_sample=False)
        answer = tokenizer.decode(output[0, inputs["input_ids"].shape[1]:], skip_special_tokens=True)
        if not answer.strip():
            raise RuntimeError("Empty model completion")
        results.append({"output":answer})
Path("/kaggle/working/frh-results.json").write_text(json.dumps({
    "device":torch.cuda.get_device_name(0), "model":model_id, "revision":revision,
    "cuda":torch.version.cuda, "model_device":str(next(model.parameters()).device),
    "peak_gpu_bytes":torch.cuda.max_memory_allocated(), "passes":len(results), "results":results
}, ensure_ascii=False))
'''

def prepare(owner, slug, output, prompts):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{1,39}', owner):
        raise ValueError('invalid Kaggle owner')
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{4,49}', slug):
        raise ValueError('invalid notebook slug')
    if (not isinstance(prompts, list) or not 1 <= len(prompts) <= 4
            or any(not isinstance(p,str) or not p.strip() or len(p) > 4000 for p in prompts)):
        raise ValueError('one to four public prompts, up to 4000 chars each')
    path = Path(output)
    path.mkdir(parents=True, exist_ok=False)
    metadata = {'id':owner+'/'+slug, 'title':slug.replace('-', ' '),
                'code_file':'batch.py', 'language':'python', 'kernel_type':'script',
                'is_private':True, 'enable_gpu':True, 'enable_tpu':False,
                'enable_internet':True, 'dataset_sources':[], 'competition_sources':[], 'kernel_sources':[]}
    (path/'kernel-metadata.json').write_text(json.dumps(metadata, indent=2))
    (path/'batch.py').write_text('PROMPTS_JSON = '+repr(json.dumps(prompts, ensure_ascii=False))+'\n'+BATCH)
    return path

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--owner',required=True)
    parser.add_argument('--slug',default='frh-public-gpu-batch')
    parser.add_argument('--output',required=True)
    parser.add_argument('--prompts',type=Path,required=True,help='JSON list of public prompts only')
    parser.add_argument('--public-data-confirmed',action='store_true',required=True)
    parser.add_argument('--submit',action='store_true')
    parser.add_argument('--confirm-free-quota',action='store_true')
    args=parser.parse_args()
    if args.submit and not args.confirm_free_quota:
        parser.error('Confirm available free Kaggle quota and no paid upgrade before submission')
    path=prepare(args.owner,args.slug,args.output,json.loads(args.prompts.read_text()))
    if args.submit:
        subprocess.run(['kaggle','kernels','push','-p',str(path),'--timeout','1200','--accelerator','NvidiaTeslaT4'],
                       check=True,timeout=120)
    print(json.dumps({'bundle':str(path),'submitted':args.submit,'gpu_verified':False,
                      'note':'Check Kaggle job status/output; preparation is not GPU execution'}))

if __name__=='__main__':
    main()
