"""Deterministic task hints; no separate LLM, prompts are never logged."""
import re
TASKS = frozenset({'auto','coding','reasoning','fast','structured','general'})
def classify(payload, hint='auto'):
    if not isinstance(hint,str) or hint not in TASKS:
        raise ValueError('invalid_task_hint')
    if hint != 'auto':
        return hint
    if payload.get('tools') or payload.get('response_format',{}).get('type') in ('json_object','json_schema'):
        return 'structured'
    text=' '.join(m['content'][:4000] for m in payload.get('messages',[]) if m.get('role')=='user' and isinstance(m.get('content'),str))[-12000:].lower()
    if re.search(r'\b(code|coding|python|typescript|javascript|kotlin|debug|refactor|quellcode|programmier\w*|implementier\w*|bugfix)\b|\x60\x60\x60',text):
        return 'coding'
    if re.search(r'\b(reasoning|proof|beweis|algorithm\w*|mathemat\w*|analyse|architecture|architektur)\b',text):
        return 'reasoning'
    if payload.get('max_tokens',2048)<=128:
        return 'fast'
    return 'general'

def rank(route, task):
    model=route['model'].lower()
    coding='coder' in model or 'codestral' in model
    reasoning=any(x in model for x in ('deepseek-r1','gpt-oss','qwen3','glm-4.7'))
    fast=any(x in model for x in ('flash','mini','0.5b','0.6b','1b','1.5b','1.7b','8b','20b'))
    if task=='coding': return 0 if coding else 1 if reasoning else 2
    if task=='reasoning': return 0 if reasoning else 1
    if task=='fast': return 0 if fast else 1
    if task=='structured': return 0 if reasoning or coding else 1
    return 0
