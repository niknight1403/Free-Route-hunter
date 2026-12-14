"""Small release guard: validates supported wiring and flags credential literals."""
import json
import re
import subprocess
from pathlib import Path

import yaml

root = Path(__file__).resolve().parents[1]
compose = yaml.safe_load((root/'compose.yaml').read_text())
lite = yaml.safe_load((root/'config/litellm_config.yaml').read_text())
assert isinstance(compose['services'],dict)
assert all(model['litellm_params']['api_base']=='os.environ/FREE_ROUTE_HUNTER_API_BASE'
           for model in lite['model_list'])
assert {model['model_name'] for model in lite['model_list']}=={'auto','free','local'}
gpu = yaml.safe_load((root/'compose.gpu.yaml').read_text())
lite_overlay = yaml.safe_load((root/'compose.litellm.yaml').read_text())
assert gpu['services']['router']['environment']['ROUTER_ENABLE_PREPAID']=='false'
assert gpu['services']['ollama']['environment']['OLLAMA_NO_CLOUD']=='1'
assert 'ports' not in gpu['services']['ollama']
assert lite_overlay['services']['router']['environment']['ROUTER_ENABLE_PREPAID']=='false'
assert lite_overlay['services']['litellm']['environment']['FREE_ROUTE_HUNTER_API_BASE']=='http://router:8787/v1'
assert lite_overlay['services']['litellm']['ports']==['127.0.0.1:4000:4000']
assert lite['router_settings']['num_retries']==0
json.loads((root/'routes.json').read_text())
tracked = subprocess.check_output(['git','ls-files','-z'],cwd=root).decode().split('\0')
secrets = re.compile(r'(?:sk-or-v1-[a-f0-9]{64}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}|gsk_[A-Za-z0-9]{35,}|AIza[A-Za-z0-9_-]{35}|-----BEGIN [A-Z ]*PRIVATE KEY-----)')
for name in tracked:
    if name and (root/name).is_file() and secrets.search((root/name).read_bytes().decode('utf-8','replace')):
        raise SystemExit(f'Credential-like literal detected in {name}')
print('Compose/LiteLLM routing and credential patterns validated.')
