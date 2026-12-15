"""Verify a downloaded Kaggle result; does not authenticate its origin."""
import argparse
import json
from pathlib import Path
def verify(data):
    if (not isinstance(data,dict) or not isinstance(data.get('device'),str) or not data['device'].strip()
        or not isinstance(data.get('cuda'),str) or not data['cuda']
        or not isinstance(data.get('model_device'),str) or not data['model_device'].startswith('cuda:')
        or type(data.get('peak_gpu_bytes')) is not int or data['peak_gpu_bytes']<=0
        or data.get('revision')!='71754d9e15bcc0c2223ad2854682b4ea58fd6f66'
        or data.get('model')!='Qwen/Qwen2.5-Coder-1.5B-Instruct'
        or type(data.get('passes')) is not int or data['passes']!=2
        or not isinstance(data.get('results'),list) or len(data['results'])!=2
        or not all(isinstance(r,dict) and isinstance(r.get('output'),str) and r['output'].strip() for r in data['results'])):
        raise ValueError('GPU evidence incomplete')
    return {'device':data['device'],'cuda':data['cuda'],'peak_gpu_bytes':data['peak_gpu_bytes'],
            'passes':2,'evidence_valid':True,'origin_verified':False}
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('file',type=Path)
    args=p.parse_args()
    if args.file.stat().st_size>100_000: p.error('Evidence too large')
    print(json.dumps(verify(json.loads(args.file.read_text()))))
