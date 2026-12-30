#!/usr/bin/env python3
"""Stdlib-only routes.json v2.0.0 validator – fallback when jsonschema not available."""
import json, sys, re
from pathlib import Path

def fail(msg): print(f"FAIL: {msg}", file=sys.stderr); sys.exit(1)
def ok(msg): print(f"OK: {msg}")

path = Path(sys.argv[1] if len(sys.argv)>1 else "routes.json")
cfg = json.loads(path.read_text(encoding="utf-8"))

# meta
assert cfg["meta"]["policy"]=="STRICT_FREE_ONLY", "policy"
assert cfg["meta"]["max_cost_per_request"]==0, "max_cost"
assert re.match(r"\d{4}-\d{2}-\d{2}", cfg["meta"]["catalog_checked_at"]), "catalog_checked_at"
ok(f"meta v{cfg['meta']['version']} policy STRICT_FREE_ONLY")

# all routes cost=0 free_only=true
route_ids=set()
for cat, routes in cfg["routes"].items():
    for r in routes:
        if r["cost"]!=0: fail(f"{r['id']} cost!=0")
        if r["free_only"]!=True: fail(f"{r['id']} free_only!=true")
        if r["id"] in route_ids: fail(f"duplicate {r['id']}")
        route_ids.add(r["id"])
ok(f"{len(route_ids)} routes cost=0 free_only=true")

# Unified Router stage-1/2 routes are free-only; stage 3 is separately prepaid-gated.
proxy_rows = cfg.get("unified_proxy", {}).get("routes", [])
if not isinstance(proxy_rows, list) or not proxy_rows:
    fail("unified_proxy.routes missing")
proxy_ids = set()
for r in proxy_rows:
    if not isinstance(r, dict): fail("proxy route must be an object")
    rid, provider, stage, model = r.get("id"), r.get("provider"), r.get("stage"), r.get("model")
    if not isinstance(rid, str) or rid in proxy_ids: fail(f"duplicate or invalid proxy route {rid}")
    proxy_ids.add(rid)
    if type(stage) is not int or stage not in (1, 2, 3): fail(f"{rid} invalid stage")
    expected_tier = "prepaid_payg" if stage == 3 else "free"
    if r.get("cost_tier") != expected_tier: fail(f"{rid} cost_tier must be {expected_tier}")
    if stage < 3 and (not isinstance(model, str) or not model): fail(f"{rid} free route needs a fixed model")
    if provider == "kilo" and model != "upstage/solar-mini-4-5-free":
        fail(f"{rid} Kilo model is not the fixed free Upstage model")
    if provider == "ovh" and model not in {
        "Olala-v1.0-mini-7A1B", "Olala-v1.0-summarise", "Olala-v1.0-translate"
    }:
        fail(f"{rid} OVH model is not allowlisted")
ok(f"{len(proxy_ids)} Unified Router routes have valid cost tiers and pinned Kilo/OVH IDs")

# openrouter models must be :free or openrouter/free
for r in cfg["routes"].get("llm",[]):
    if r.get("provider")=="openrouter":
        m=r.get("model","")
        if not (m=="openrouter/free" or m.endswith(":free")): fail(f"{r['id']} model {m} not :free")

# fallback_chains refs resolve
for chain_name, chain in cfg.get("fallback_chains",{}).items():
    for step in chain.get("steps",[]):
        if step.get("route_id"): 
            if step["route_id"] not in route_ids: fail(f"chain {chain_name} missing {step['route_id']}")
        for rid in step.get("route_ids",[]):
            if rid not in route_ids: fail(f"chain {chain_name} missing {rid}")
ok(f"{len(cfg.get('fallback_chains',{}))} chains refs resolve")

# jsonschema extended check if available
try:
    import jsonschema
    schema=json.loads(Path("schemas/routes-v1.json").read_text()) if Path("schemas/routes-v1.json").exists() else None
    if schema:
        jsonschema.validate(cfg, schema)
        ok("jsonschema validation passed")
    else:
        ok("jsonschema available but no schemas/routes-v1.json – stdlib checks passed")
except ImportError:
    ok("jsonschema not installed – stdlib checks sufficient")
except Exception as e:
    fail(f"jsonschema: {e}")

# catalog freshness warn (no fail, just notice)
from datetime import date, datetime
try:
    checked = datetime.strptime(cfg["meta"]["catalog_checked_at"], "%Y-%m-%d").date()
    age = (date.today() - checked).days
    if age > 30:
        print(f"WARN: catalog_checked_at {age} Tage alt – Katalog neu prüfen (https://openrouter.ai/api/v1/models)")
    else:
        ok(f"Katalog aktuell ({age} Tage)")
except Exception:
    pass

print("routes.json validation SUCCESS")
