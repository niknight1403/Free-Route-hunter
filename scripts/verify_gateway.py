"""Two-pass gateway acceptance; real HTTP only, never simulate provider success."""
import argparse
import base64
import io
import wave
import json
import os
import re
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, ProxyHandler
from scripts.sync_capabilities import NoRedirect, validate_manifest

MAX_BYTES = 2_000_000


def verify(base_url, key, *, require_inference=True, route_ids=(), require_tts=False, require_dev_tools=False, require_smart_runtime=False):
    cfg = json.loads((Path(__file__).resolve().parents[1] / 'routes.json').read_text())
    expected = {r['id']: r['provider'] for r in cfg['unified_proxy']['routes'] if r['stage'] == 1 and r['cost_tier'] == 'free'}
    if (len(route_ids) > 10 or len(set(route_ids)) != len(route_ids) or
            any(r not in expected for r in route_ids) or (route_ids and not require_inference)):
        raise ValueError('Invalid free route acceptance selection')
    base = urlsplit(base_url)
    if (not base.hostname or base.username or base.password or base.query or base.fragment
            or base.path not in ("", "/", "/v1", "/v1/")
            or not (base.scheme == "https" or (base.scheme == "http" and base.hostname in ("localhost", "127.0.0.1", "::1")))
            or not isinstance(key, str) or not re.fullmatch(r"[!-~]{16,512}", key)):
        raise ValueError("Invalid gateway configuration")
    origin = base.scheme + "://" + base.netloc
    opener = build_opener(ProxyHandler({}), NoRedirect())
    headers = {"Authorization": "Bearer " + key, "X-Route-Hunter-Free-Only": "1",
               "X-Route-Hunter-Public-Only": "1", "Content-Type": "application/json"}

    def get(path, payload=None, authenticated=True, scope_headers=None):
        request = Request(origin + path, headers=(scope_headers if scope_headers is not None else headers) if authenticated else {"Accept": "application/json"},
                          data=None if payload is None else json.dumps(payload, allow_nan=False).encode(),
                          method="GET" if payload is None else "POST")
        with opener.open(request, timeout=100 if path.endswith("/chat/completions") else 20) as response:
            raw = response.read(MAX_BYTES + 1)
            if response.status != 200 or len(raw) > MAX_BYTES:
                raise ValueError("Invalid HTTP response")
            return json.loads(raw), response.headers

    def tool(name, args):
        value, _ = get("/v1/tools/execute", {"tool": name, "arguments": args})
        if (not isinstance(value, dict) or value.get("tool") != name
                or type(value.get("cost")) is not int or value["cost"] != 0
                or value.get("free_only") is not True):
            raise ValueError("Missing tool cost evidence")
        return value.get("result")

    evidence = []
    for _ in range(2):
        try:
            get("/v1/tools", authenticated=False)
        except HTTPError as error:
            if error.code != 401:
                raise ValueError("Gateway authentication check failed") from None
        else:
            raise ValueError("Unauthenticated tool catalog exposed")
        health, _ = get("/health")
        if health.get("ok") is not True or health.get("prepaidEnabled") is not False:
            raise ValueError("Gateway strict free policy not confirmed")
        manifest = validate_manifest(get("/v1/capabilities")[0])
        catalog, _ = get("/v1/tools")
        if catalog.get("schema_version") != 1 or not isinstance(catalog.get("tools"), list):
            raise ValueError("Unsupported tools catalog")
        available = {r["id"] for r in catalog["tools"] if isinstance(r, dict)
                     and isinstance(r.get("id"), str) and type(r.get("cost")) is int
                     and r["cost"] == 0 and r.get("free_only") is True}
        if not {"context_chunk", "json_check"} <= available:
            raise ValueError("Expected free tools missing")
        if tool("json_check", {"text": '{"ok":true}'}) != {"valid": True} or tool("json_check", {"text": "NaN"}) != {"valid": False}:
            raise ValueError("JSON tool acceptance failed")
        result = tool("context_chunk", {"text": "x"*500, "max_chars": 128, "overlap_chars": 16})
        if result != {"chunks": ["x"*128]*4 + ["x"*52]}:
            raise ValueError("Chunk tool acceptance failed")
        row = {"catalog_revision": manifest["revision"], "tools_verified": True,
               "inference_verified": False}
        if require_dev_tools:
            if not {"python_check", "sha256_text", "text_diff"} <= available:
                raise ValueError("Development tools unavailable")
            if tool("python_check", {"text":"def add(a,b):\n    return a+b"}) != {"valid":True}:
                raise ValueError("Python syntax check failed")
            if tool("python_check", {"text":"if:"}).get("valid") is not False:
                raise ValueError("Invalid Python accepted")
            if tool("sha256_text", {"text":"abc"}).get("sha256") != "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad":
                raise ValueError("SHA-256 mismatch")
            diff=tool("text_diff", {"text":"before", "after":"after"})
            if "-before" not in diff.get("diff","") or "+after" not in diff.get("diff","") or diff.get("truncated") is not False:
                raise ValueError("Diff tool failed")
            row["dev_tools_verified"] = True
        if require_smart_runtime:
            state, _ = get("/v1/routes/status")
            resources = state.get("localResources")
            if (state.get("smartTaskRoutingEnabled") is not True or state.get("resourceGuardEnabled") is not True
                or state.get("quotaBalancingEnabled") is not True or not isinstance(resources,dict)
                or type(resources.get("cpuCount")) is not int or resources["cpuCount"]<1):
                raise ValueError("Required runtime flags or CPU evidence missing")
            sample={"model":"free","messages":[{"role":"user","content":"Public acceptance test."}],"max_tokens":16}
            try:
                get("/v1/chat/completions",{**sample,"task_hint":"invalid-acceptance-hint"})
            except HTTPError as e:
                if e.code!=400 or json.loads(e.read(4096)).get("error",{}).get("code")!="invalid_task_hint":
                    raise ValueError("Invalid task hint rejection failed") from None
            else:
                raise ValueError("Invalid task hint accepted")
            private_headers={"Authorization":"Bearer "+key,"X-Route-Hunter-Local-Only":"1","Content-Type":"application/json"}
            try:
                get("/v1/chat/completions",{**sample,"model":"kilo-free"},scope_headers=private_headers)
            except HTTPError as e:
                if e.code!=403 or json.loads(e.read(4096)).get("error",{}).get("code")!="local_only_route_required":
                    raise ValueError("Local-only isolation failed") from None
            else:
                raise ValueError("Local-only request accepted cloud route")
            row["smart_runtime_verified"] = True
        if require_tts:
            if "tts_wav" not in available:
                raise ValueError("TTS tool unavailable")
            speech = tool("tts_wav", {"text": "Guten Tag, Free Route Hunter.", "language": "de"})
            if not isinstance(speech, dict) or speech.get("mime_type") != "audio/wav":
                raise ValueError("Invalid TTS metadata")
            raw = base64.b64decode(speech["audio_base64"], validate=True)
            with wave.open(io.BytesIO(raw), "rb") as wav:
                if (wav.getnframes() <= 0 or wav.getnchannels() != 1
                        or wav.getframerate() != speech.get("sample_rate")
                        or not any(wav.readframes(wav.getnframes()))):
                    raise ValueError("Invalid or silent WAV")
            row["tts_verified"] = True
        if require_inference:
            models, _ = get("/v1/models")
            if not any(isinstance(m, dict) and m.get("id") == "free" for m in models.get("data", [])):
                raise ValueError("Free model alias unavailable")
            completion, meta = get("/v1/chat/completions", {"model": "free", "stream": False,
                "messages": [{"role": "user", "content": "Reply with a short greeting."}], "max_tokens": 256})
            choices = completion.get("choices", [])
            message = choices[0].get("message", {}) if choices else {}
            if (meta.get("X-Route-Hunter-Cost-Tier") != "free" or meta.get("X-Route-Hunter-Stage") not in ("1", "2")
                    or not meta.get("X-Route-Hunter-Route-Id") or not meta.get("X-Route-Hunter-Provider")
                    or not isinstance(message.get("content"), str) or not message["content"].strip()):
                raise ValueError("No verified free inference")
            row["inference_verified"] = True
            row["provider"] = meta.get("X-Route-Hunter-Provider")
            row["route_id"] = meta.get("X-Route-Hunter-Route-Id")
            row["routes_verified"] = []
            available_ids = {m.get("id") for m in models.get("data", []) if isinstance(m, dict)}
            for route_id in route_ids:
                if route_id not in available_ids:
                    raise ValueError("Selected route is not configured")
                reply, route_meta = get("/v1/chat/completions", {"model": route_id, "stream": False,
                    "messages": [{"role": "user", "content": "Reply with a short greeting."}], "max_tokens": 256 if expected[route_id] == "kilo" else 64})
                choices = reply.get("choices", [])
                msg = choices[0].get("message", {}) if choices else {}
                if (route_meta.get("X-Route-Hunter-Cost-Tier") != "free" or route_meta.get("X-Route-Hunter-Stage") != "1"
                        or route_meta.get("X-Route-Hunter-Provider") != expected[route_id]
                        or route_meta.get("X-Route-Hunter-Route-Id") != route_id
                        or not isinstance(msg.get("content"), str) or not msg["content"].strip()):
                    raise ValueError("Named route did not return valid free inference")
                row["routes_verified"].append(route_id)
        evidence.append(row)
    return {"passes": evidence, "tools_verified": True, "inference_verified": require_inference}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tools-only", action="store_true", help="Explicitly omit inference; not full live acceptance")
    parser.add_argument("--require-tts", action="store_true", help="Require real non-silent local WAV in both passes")
    parser.add_argument("--require-dev-tools", action="store_true")
    parser.add_argument("--require-smart-runtime", action="store_true")
    parser.add_argument("--route", action="append", default=[], help="Additionally require a configured free cloud route; repeat for multiple routes")
    args = parser.parse_args()
    try:
        result = verify(os.getenv("FREE_ROUTE_HUNTER_BASE_URL", ""), os.getenv("FREE_ROUTE_HUNTER_API_KEY", ""),
                        require_inference=not args.tools_only, route_ids=args.route, require_tts=args.require_tts,
                        require_dev_tools=args.require_dev_tools, require_smart_runtime=args.require_smart_runtime)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, RecursionError, wave.Error, EOFError):
        parser.exit(1, "Gateway acceptance failed; no success claim.\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
