"""Read-only provider metadata inventory. No prompts, no billing calls, no activation.

A successful model-list GET proves only catalog access. It cannot prove the account
is on a free plan, has remaining quota, has privacy approval, or can infer at 0 EUR.
"""
from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import ipaddress
import json
import os
import re
import stat
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from plugins.catalog_audit import CATALOG_URL, eligible

SCHEMA_VERSION = 1
MAX_BODY = 2_000_000
MAX_MODELS = 100
TTL_SECONDS = 900
MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
# Fixed official endpoints; never accept an arbitrary cloud URL or credential name.
PROVIDERS = {
    'openrouter': (CATALOG_URL, ('OPENROUTER_API_KEY',), 'bearer'),
    'google': ('https://generativelanguage.googleapis.com/v1beta/models', ('GEMINI_API_KEY', 'GOOGLE_API_KEY'), 'google'),
    'groq': ('https://api.groq.com/openai/v1/models', ('GROQ_API_KEY',), 'bearer'),
    'cerebras': ('https://api.cerebras.ai/v1/models', ('CEREBRAS_API_KEY',), 'bearer'),
    'sambanova': ('https://api.sambanova.ai/v1/models', ('SAMBANOVA_API_KEY',), 'bearer'),
    'mistral': ('https://api.mistral.ai/v1/models', ('MISTRAL_API_KEY',), 'bearer'),
    'huggingface': ('https://router.huggingface.co/v1/models', ('HF_TOKEN',), 'bearer'),
}
ALL_PROVIDERS = tuple(PROVIDERS) + ('github-models', 'ollama')
STATES = frozenset({'catalog_ok','local_inventory_ok','disabled','missing_credential','placeholder_credential',
                    'conflicting_credentials','auth_denied','rate_limited','cooldown','unavailable','malformed',
                    'service_retired','not_scanned','stale'})
CREDS = frozenset({'missing','placeholder','conflict','present_unverified','metadata_authenticated','not_applicable'})
SECRET_LIKE = re.compile(r'(?:gh[pousr]_|github_pat_|sk-(?:[A-Za-z]+-)?|AIza|gsk_|csk_|hf_)[A-Za-z0-9_-]{12,}', re.I)


def _credential(env, names):
    values = [env.get(k, '') for k in names if env.get(k, '')]
    if not values:
        return 'missing', ''
    if any(not isinstance(v, str) or not re.fullmatch(r'[A-Za-z0-9_.\-]{16,512}', v) or
           '...' in v or v.lower().startswith(('placeholder','your-','your_','replace','change','example','dummy'))
           for v in values):
        return 'placeholder', ''
    if len(set(values)) != 1:
        return 'conflict', ''
    return 'present_unverified', values[0]


def _strict_json(raw):
    def pairs(items):
        out = {}
        for k, v in items:
            if k in out:
                raise ValueError('duplicate key')
            out[k] = v
        return out
    def reject(_):
        raise ValueError('nonfinite number')
    return json.loads(raw, object_pairs_hook=pairs, parse_constant=reject)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _fetch(url, headers, timeout, *, direct):
    # Authenticated and local metadata do not inherit ambient proxies.
    handlers = [_NoRedirect()]
    if direct:
        handlers.insert(0, urllib.request.ProxyHandler({}))
    opener = urllib.request.build_opener(*handlers)
    request = urllib.request.Request(url, headers={'Accept':'application/json','User-Agent':'Free-Route-Hunter/provider-inventory', **headers}, method='GET')
    try:
        with opener.open(request, timeout=timeout) as response:
            if response.geturl() != url:
                return 599, None, None
            raw = response.read(MAX_BODY + 1)
            if len(raw) > MAX_BODY:
                return 200, None, None
            return response.status, _strict_json(raw), response.headers.get('Retry-After')
    except urllib.error.HTTPError as error:
        # Never log or store response bodies, request headers, or exceptions.
        try:
            return error.code, None, error.headers.get('Retry-After')
        finally:
            error.close()
    except (OSError, ValueError, UnicodeError, RecursionError, urllib.error.URLError):
        return 599, None, None


def _local_url(raw):
    try:
        p = urllib.parse.urlsplit(raw)
        port = p.port
        if p.scheme not in ('http','https') or not p.hostname or p.username or p.password or p.query or p.fragment or p.path.rstrip('/') not in ('','/v1'):
            return None
        try:
            ip = ipaddress.ip_address(p.hostname)
            permitted = ip.is_loopback or (ip.is_private and not ip.is_unspecified and not ip.is_link_local)
        except ValueError:
            permitted = p.hostname in ('localhost','ollama','host.docker.internal')
        if not permitted or (port is not None and not 1 <= port <= 65535):
            return None
        return urllib.parse.urlunsplit((p.scheme,p.netloc,'/api/tags','',''))
    except (TypeError, ValueError):
        return None


def _safe_model(value, key=''):
    return isinstance(value,str) and MODEL_ID.fullmatch(value) and not SECRET_LIKE.search(value) and (not key or key not in value)


def _models(provider, payload, key):
    if not isinstance(payload,dict):
        raise ValueError('bad catalog')
    rows = payload.get('models' if provider in ('ollama','google') else 'data')
    if not isinstance(rows,list) or len(rows)>2000:
        raise ValueError('bad catalog')
    seen, out = set(), []
    for row in rows:
        if not isinstance(row,dict):
            raise ValueError('bad row')
        value = row.get('id') if provider not in ('ollama','google') else (row.get('name') or row.get('model'))
        if not isinstance(value,str) or not value or value in seen:
            raise ValueError('bad or duplicate model identifier')
        seen.add(value)
        # Official catalogs can include rolling aliases; never promote them to pinned model IDs.
        if provider=='openrouter' and value.startswith('~'):
            continue
        if not _safe_model(value,key):
            raise ValueError('bad model identifier')
        if provider == 'openrouter':
            # Both explicit :free and every price field zero. Exclude rolling router aliases.
            if not value.endswith(':free') or not eligible(row):
                continue
            out.append({'id':value,'catalogPriceZero':True,'installedLocally':False})
        elif provider == 'ollama':
            if row.get('remote_model') or row.get('remote_host') or 'cloud' in value.lower() or type(row.get('size')) is not int or row['size']<=0:
                continue
            out.append({'id':value,'catalogPriceZero':None,'installedLocally':True})
        elif provider == 'google':
            methods = row.get('supportedGenerationMethods')
            if not value.startswith('models/') or not isinstance(methods,list):
                raise ValueError('malformed Google model')
            if 'generateContent' in methods:
                out.append({'id':value,'catalogPriceZero':None,'installedLocally':False})
        else:
            out.append({'id':value,'catalogPriceZero':None,'installedLocally':False})
    return sorted(out,key=lambda item:item['id'])[:MAX_MODELS]


def _row(provider, state, credential, models=()):
    return {'provider':provider,'metadataState':state,'credentialState':credential,
            'executionEligible':False,'models':list(models),'quotaVerified':False,'freeAccountVerified':False}


class ProviderInventory:
    def __init__(self,env=None,*,fetch=_fetch,clock=time.time):
        self.env = os.environ if env is None else env
        self.fetch = fetch
        self.clock = clock
        self.cooldowns = {}

    def _probe(self,provider,url,headers,credential,key='',direct=True):
        now = self.clock()
        if now < self.cooldowns.get(provider,0):
            return _row(provider,'cooldown',credential)
        try:
            code, payload, retry_after = self.fetch(url,headers,5,direct=direct)
        except (OSError,ValueError,TypeError,RecursionError):
            return _row(provider,'unavailable',credential)
        if code == 429 or 500 <= code <= 599:
            delay = 60
            if isinstance(retry_after,str):
                if re.fullmatch(r'[0-9]{1,12}',retry_after):
                    delay = max(60,int(retry_after))
                else:
                    try:
                        stamp = parsedate_to_datetime(retry_after)
                        if stamp.tzinfo is not None:
                            delay = max(60,stamp.timestamp()-now)
                    except (ValueError,TypeError,OverflowError):
                        pass
            self.cooldowns[provider] = now + delay
        elif code in (401,403):
            self.cooldowns[provider] = now + 900
        if code != 200:
            return _row(provider,'auth_denied' if code in (401,403) else 'rate_limited' if code==429 else 'unavailable',credential)
        try:
            models = _models(provider,payload,key)
        except (ValueError,TypeError,RecursionError):
            return _row(provider,'malformed',credential)
        return _row(provider,'local_inventory_ok' if provider=='ollama' else 'catalog_ok',
                    'metadata_authenticated' if key else credential,models)

    def scan(self,*,public_catalog=False,account_metadata=False,local=True):
        # Mock mode never emits synthetic live evidence or touches the network.
        if self.env.get('USE_MOCK_SERVICES') == 'true':
            public_catalog = account_metadata = local = False
        rows = []
        for provider,(url,names,auth) in PROVIDERS.items():
            credential,key = _credential(self.env,names)
            if provider=='openrouter':
                if public_catalog:
                    rows.append(self._probe(provider,url,{},credential,direct=False))
                else:
                    rows.append(_row(provider,'disabled',credential))
                continue
            # Explicit, per-provider operator opt-in: GET only, no automatic key forwarding.
            if not account_metadata or self.env.get('ROUTER_'+provider.upper()+'_METADATA_OPT_IN') != 'true' or self.env.get('ROUTER_'+provider.upper()+'_METADATA_TERMS_CONFIRMED') != 'true':
                rows.append(_row(provider,'disabled',credential));continue
            if credential!='present_unverified':
                rows.append(_row(provider,{'missing':'missing_credential','placeholder':'placeholder_credential','conflict':'conflicting_credentials'}[credential],credential));continue
            headers = {'x-goog-api-key':key} if auth=='google' else {'Authorization':'Bearer '+key}
            rows.append(self._probe(provider,url,headers,credential,key))
        # GitHub Models fully retired 2026-07-30. Never forward GITHUB_TOKEN.
        rows.append(_row('github-models','service_retired','not_applicable'))
        raw = self.env.get('OLLAMA_BASE_URL') or 'http://127.0.0.1:11434'
        url = _local_url(raw)
        rows.append(self._probe('ollama',url,{},'not_applicable') if local and url else _row('ollama','malformed' if local else 'disabled','not_applicable'))
        return {'schemaVersion':SCHEMA_VERSION,'checkedAt':datetime.fromtimestamp(self.clock(),timezone.utc).isoformat(),
                'metadataOnly':True,'inferenceVerified':False,'providers':rows}


def _empty():
    return {'schemaVersion':SCHEMA_VERSION,'checkedAt':None,'metadataOnly':True,'inferenceVerified':False,
            'providers':[_row(p,'service_retired' if p=='github-models' else 'not_scanned','not_applicable') for p in ALL_PROVIDERS]}


def _project_snapshot(report,now):
    # Validate exactly the safe emitted projection. Reject unexpected data rather than leaking it.
    if not isinstance(report,dict) or set(report)!={'schemaVersion','checkedAt','metadataOnly','inferenceVerified','providers'} or type(report['schemaVersion']) is not int or report['schemaVersion']!=1 or report['metadataOnly'] is not True or report['inferenceVerified'] is not False:
        raise ValueError('invalid report')
    stamp = datetime.fromisoformat(report['checkedAt'])
    if stamp.tzinfo is None or stamp.timestamp()>now+30:
        raise ValueError('future or timezone-less report')
    rows = report['providers']
    if not isinstance(rows,list) or len(rows)!=len(ALL_PROVIDERS):
        raise ValueError('provider count')
    seen, projected = set(), []
    stale = now - stamp.timestamp() > TTL_SECONDS
    for row in rows:
        if not isinstance(row,dict) or set(row)!={'provider','metadataState','credentialState','executionEligible','models','quotaVerified','freeAccountVerified'}:
            raise ValueError('invalid row')
        p = row['provider']; state = row['metadataState']; credential = row['credentialState']; models = row['models']
        if p not in ALL_PROVIDERS or p in seen or state not in STATES or credential not in CREDS or any(row[k] is not False for k in ('executionEligible','quotaVerified','freeAccountVerified')) or not isinstance(models,list) or len(models)>MAX_MODELS:
            raise ValueError('invalid row fields')
        if p=='github-models' and (state!='service_retired' or credential!='not_applicable' or models):
            raise ValueError('retired service cannot have a catalog')
        if p=='ollama' and credential!='not_applicable':
            raise ValueError('local model cannot have cloud credentials')
        if credential=='metadata_authenticated' and (p in ('ollama','openrouter','github-models') or state!='catalog_ok'):
            raise ValueError('unexpected credential proof')
        seen.add(p); ids=set()
        for model in models:
            if not isinstance(model,dict) or set(model)!={'id','catalogPriceZero','installedLocally'} or not _safe_model(model['id']) or model['id'] in ids:
                raise ValueError('invalid model')
            ids.add(model['id'])
            if p=='openrouter':
                if model['catalogPriceZero'] is not True or model['installedLocally'] is not False or not model['id'].endswith(':free'):
                    raise ValueError('bad OpenRouter assertion')
            elif model['catalogPriceZero'] is not None or model['installedLocally'] is not (p=='ollama'):
                raise ValueError('bad inference claim')
        if models and state not in ('catalog_ok','local_inventory_ok'):
            raise ValueError('stale or failed catalog claim')
        projected.append(_row(p,'stale' if stale and state not in ('service_retired','disabled') else state,'present_unverified' if stale and credential=='metadata_authenticated' else credential,() if stale else models))
    return {'schemaVersion':1,'checkedAt':report['checkedAt'],'metadataOnly':True,'inferenceVerified':False,'providers':projected}


def read_snapshot(path,*,now=None):
    if not path:
        return _empty()
    fd = None
    try:
        fd = os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        st=os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size>MAX_BODY or st.st_mode & 0o022:
            raise ValueError('unsafe file')
        with os.fdopen(fd,'rb') as stream:
            fd=None;raw=stream.read(MAX_BODY+1)
        if len(raw)>MAX_BODY:
            raise ValueError('oversize file')
        return _project_snapshot(_strict_json(raw),time.time() if now is None else now)
    except (OSError,ValueError,TypeError,KeyError,RecursionError):
        return _empty()
    finally:
        if fd is not None: os.close(fd)


def write_snapshot(path,report):
    path=Path(path)
    _project_snapshot(report,time.time())
    fd,temp=tempfile.mkstemp(prefix='.provider-inventory-',dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as stream:
            json.dump(report,stream,allow_nan=False,sort_keys=True)
            stream.write('\n');stream.flush();os.fsync(stream.fileno())
        os.replace(temp,path)
    finally:
        if os.path.exists(temp): os.unlink(temp)
