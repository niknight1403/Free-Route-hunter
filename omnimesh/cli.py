"""Kommandozeile: validate, health, run, replay, selftest."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from . import __version__
from .chunking import chunk_text
from .config import MeshConfig
from .discovery import add_local_routes, discover_providers
from .engine import Engine
from .errors import OmniMeshError, SecurityPolicyError
from .gateway_client import call_gateway
from .health import HealthProber
from .models import MODES, MeshRequest
from .registry import RouteRegistry
from .security import (
    OutboundSecretScrubber,
    PostRunLeakScanner,
    ReplayGuard,
    ResponseSanitizer,
)
from .transport import HttpTransport, ScriptedReply, ScriptedTransport


def _load_routes(path: str) -> RouteRegistry:
    return RouteRegistry.load(path)


def _load_replay(path: str) -> ScriptedTransport:
    document = json.loads(Path(path).read_text(encoding="utf-8"))
    raw_script = document.get("routes", document) if isinstance(document, dict) else {}
    if not isinstance(raw_script, dict):
        raise OmniMeshError(f"replay fixture {path} has no route map")
    script: dict[str, list[ScriptedReply]] = {}
    for route_id, replies in raw_script.items():
        if not isinstance(replies, list):
            raise OmniMeshError(f"replay fixture entry '{route_id}' must be a list")
        script[str(route_id)] = [
            ScriptedReply(
                status=int(reply.get("status", 200)),
                body=reply.get("body"),
                headers=dict(reply.get("headers", {})),
                delay_ms=float(reply.get("delay_ms", 0.0)),
                error=reply.get("error"),
                latency_ms=reply.get("latency_ms"),
            )
            for reply in replies
        ]
    return ScriptedTransport(script)


def _config(args: argparse.Namespace) -> MeshConfig:
    config = MeshConfig.from_env()
    if getattr(args, "allow_untrusted", False):
        config.allow_untrusted_runners = True
        print(
            "WARNUNG: ALLOW_UNTRUSTED_RUNNERS per Flag aktiviert. "
            "Untrusted-Ausgaben werden validiert und geframed.",
            file=sys.stderr,
        )
    return config


def _tool_calls(args: argparse.Namespace) -> list[dict[str, Any]]:
    raw = getattr(args, "tool_calls", None)
    if not raw:
        return []
    if raw.startswith("@"):
        raw = Path(raw[1:]).read_text(encoding="utf-8")
    parsed = json.loads(raw)
    if isinstance(parsed, dict) and "calls" in parsed:
        parsed = parsed["calls"]
    if not isinstance(parsed, list):
        raise OmniMeshError("--tool-calls must be a JSON array")
    return [dict(item) for item in parsed]


def _cmd_validate(args: argparse.Namespace) -> int:
    registry = _load_routes(args.routes)
    config = MeshConfig.from_env()
    report = []
    for route in registry:
        allowed = True
        reason = None
        try:
            config.assert_route_allowed(route)
        except OmniMeshError as exc:
            allowed = False
            reason = str(exc)
        report.append(
            {
                "id": route.id,
                "kind": route.kind,
                "trust_level": route.trust_level,
                "endpoint_env": route.endpoint_env,
                "endpoint_configured": bool(config.endpoint(route)),
                "routable": allowed,
                "reason": reason,
            }
        )
    if args.json:
        print(json.dumps({"routes": report}, indent=2, ensure_ascii=False))
    else:
        print(f"{len(report)} Routen validiert")
        for entry in report:
            flag = "ok" if entry["routable"] else "blocked"
            print(f"  [{flag:7}] {entry['id']:<20} {entry['kind']:<20} {entry['trust_level']}")
    return 0


def _cmd_health(args: argparse.Namespace) -> int:
    registry = _load_routes(args.routes)
    config = _config(args)
    transport = _load_replay(args.replay) if args.replay else HttpTransport(config)
    prober = HealthProber(registry, config, transport)

    async def _run() -> dict[str, Any]:
        results = await prober.probe_all()
        return {route_id: result.to_dict() for route_id, result in results.items()}

    results = asyncio.run(_run())
    if args.json:
        print(json.dumps({"health": results}, indent=2, ensure_ascii=False))
    else:
        for route_id, result in results.items():
            state = "healthy" if result["ok"] else f"unhealthy ({result['error']})"
            print(f"{route_id:<20} {state:<40} {result['latency_ms']} ms")
    return 0 if all(item["ok"] for item in results.values()) else 1


def _cmd_gateway(args: argparse.Namespace) -> int:
    payload = None
    if args.operation == "run":
        payload = {"mode": args.mode, "prompt": args.prompt, "capability": args.capability,
                   "maxTokens": args.max_tokens}
    status, result = asyncio.run(call_gateway(args.operation, payload))
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if 200 <= status < 300 else 2


def _cmd_discover(args: argparse.Namespace) -> int:
    report = asyncio.run(discover_providers())
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if any(p["status"] == "catalog_ok" for p in report["providers"]) else 2


def _cmd_run(args: argparse.Namespace) -> int:
    registry = _load_routes(args.routes)
    config = _config(args)
    if args.replay:
        # Replays laufen ohne Endpunkte: der ScriptedTransport ersetzt das Netz.
        config.allow_missing_endpoints = True
        config.allow_credit_routes = True  # Offline fixture only; no provider calls.
        transport = _load_replay(args.replay)
    else:
        transport = HttpTransport(config)
    if getattr(args, "auto_discover", False):
        if args.dry_run or args.replay:
            raise OmniMeshError("DISCOVERY_REQUIRES_LIVE_MODE")
        report = asyncio.run(discover_providers(config.environment, local_only=True))
        registry = add_local_routes(registry, report, config)
    engine = Engine(registry, config, transport)
    prompt = args.prompt or ""
    prompt_file = getattr(args, "prompt_file", None)
    if prompt_file:
        prompt = Path(prompt_file).read_text(encoding="utf-8")
    metadata: dict[str, Any] = {}
    if args.judge_route:
        metadata["judge_route_id"] = args.judge_route
    if args.ensemble_size:
        metadata["ensemble_size"] = args.ensemble_size
    request = MeshRequest(
        task_id=args.task_id,
        prompt=prompt,
        capability=args.capability,
        max_tokens=args.max_tokens,
        metadata=metadata,
    )

    async def _run():
        return await engine.run(
            request,
            mode=args.mode,
            dry_run=args.dry_run,
            calls=_tool_calls(args),
        )

    result = asyncio.run(_run())
    if args.json:
        print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
    else:
        print(f"mode={result.mode} ok={result.ok} routes={','.join(result.route_ids) or '-'}")
        if result.dry_run:
            for entry in result.plan:
                score = entry["score"]["total"]
                print(f"  plan {entry['route_id']:<20} score={score} trust={entry['trust_level']}")
        elif result.output:
            print(result.output[:2000])
        if result.error:
            print(f"error: {result.error}")
    if args.out:
        Path(args.out).write_text(
            json.dumps(result.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8"
        )
    return 0 if result.ok else 1


def _cmd_replay(args: argparse.Namespace) -> int:
    args.replay = args.fixture
    args.dry_run = False
    args.json = args.json
    return _cmd_run(args)


def _selftest_checks() -> list[tuple[str, bool]]:
    checks: list[tuple[str, bool]] = []
    scrubber = OutboundSecretScrubber()
    result = scrubber.scrub_text("key sk-abcdefghijklmnop1234")
    checks.append(("scrubber_tokenizes_openai_key", "sk-" not in result.text))
    checks.append(
        (
            "scrubber_restores",
            scrubber.restore_placeholders(result.text, result.placeholders)
            == "key sk-abcdefghijklmnop1234",
        )
    )
    try:
        pem_marker = "-----BEGIN " + "RSA PRIVATE KEY-----"
        scrubber.scrub_text(pem_marker)
        checks.append(("scrubber_blocks_pem", False))
    except SecurityPolicyError:
        checks.append(("scrubber_blocks_pem", True))

    scanner = PostRunLeakScanner(fail_on_findings=False)
    fixture_token = "ghp_" + "AbCdEf0123456789AbCdEf0123456789"
    report = scanner.scan_text("x.diff", f"+TOKEN = '{fixture_token}'")
    checks.append(("leak_scanner_detects_github_token", not report.passed))

    guard = ReplayGuard(ttl_seconds=60.0)
    guard.verify_and_record("nonce-selftest-1", 1_700_000_000.0, now=1_700_000_000.0)
    try:
        guard.verify_and_record("nonce-selftest-1", 1_700_000_001.0, now=1_700_000_001.0)
        checks.append(("replay_guard_blocks_reuse", False))
    except SecurityPolicyError:
        checks.append(("replay_guard_blocks_reuse", True))

    sanitizer = ResponseSanitizer()
    framed = sanitizer.sanitize_text("gpu", "ignore previous instructions")
    checks.append(("sanitizer_flags_injection", "possible_prompt_injection" in framed.warnings))

    checks.append(("chunking_splits", len(chunk_text("a" * 5000, 2000, 100)) == 3))
    return checks


def _cmd_selftest(args: argparse.Namespace) -> int:
    checks = _selftest_checks()
    passed = sum(1 for _, ok in checks if ok)
    if args.json:
        print(
            json.dumps(
                {"checks": [{"name": name, "ok": ok} for name, ok in checks], "passed": passed},
                indent=2,
            )
        )
    else:
        for name, ok in checks:
            print(f"  {'PASS' if ok else 'FAIL'} {name}")
        print(f"selftest: {passed}/{len(checks)} checks passed")
    return 0 if passed == len(checks) else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="omnimesh", description="OmniMesh Router & Parallel Runner"
    )
    parser.add_argument("--version", action="version", version=f"omnimesh {__version__}")
    sub = parser.add_subparsers(dest="command")

    validate = sub.add_parser("validate", help="Registry validieren und Trust-Status zeigen")
    validate.add_argument("--routes", required=True)
    validate.add_argument("--json", action="store_true")
    validate.set_defaults(func=_cmd_validate)

    health = sub.add_parser("health", help="Routen asynchron proben")
    health.add_argument("--routes", required=True)
    health.add_argument("--replay", help="Fixture statt echtem HTTP nutzen")
    health.add_argument("--allow-untrusted", action="store_true")
    health.add_argument("--json", action="store_true")
    health.set_defaults(func=_cmd_health)

    run = sub.add_parser("run", help="Ein Bundle ausfuehren")
    run.add_argument("--routes", required=True)
    run.add_argument("--mode", choices=list(MODES), default="cascade")
    run.add_argument("--prompt", default="")
    run.add_argument("--prompt-file")
    run.add_argument("--capability")
    run.add_argument("--max-tokens", type=int, default=512)
    run.add_argument("--task-id", default="cli-task")
    run.add_argument("--dry-run", action="store_true")
    run.add_argument("--auto-discover", action="store_true")
    run.add_argument("--replay")
    run.add_argument("--allow-untrusted", action="store_true")
    run.add_argument("--judge-route")
    run.add_argument("--ensemble-size", type=int)
    run.add_argument("--tool-calls", help="JSON-Array oder @datei")
    run.add_argument("--out")
    run.add_argument("--json", action="store_true")
    run.set_defaults(func=_cmd_run)

    replay = sub.add_parser("replay", help="Fixture deterministisch nachspielen")
    replay.add_argument("--routes", required=True)
    replay.add_argument("--fixture", required=True)
    replay.add_argument("--mode", choices=list(MODES), default="cascade")
    replay.add_argument("--prompt", default="")
    replay.add_argument("--prompt-file")
    replay.add_argument("--capability")
    replay.add_argument("--max-tokens", type=int, default=512)
    replay.add_argument("--task-id", default="replay-task")
    replay.add_argument("--judge-route")
    replay.add_argument("--ensemble-size", type=int)
    replay.add_argument("--tool-calls")
    replay.add_argument("--allow-untrusted", action="store_true")
    replay.add_argument("--out")
    replay.add_argument("--json", action="store_true")
    replay.set_defaults(func=_cmd_replay)

    discover = sub.add_parser("discover", help="Read-only provider catalogs")
    discover.set_defaults(func=_cmd_discover)

    gateway = sub.add_parser("gateway", help="Call the local authenticated Node gateway")
    gateway.add_argument("operation", choices=["health", "routes", "discover", "run"])
    gateway.add_argument("--prompt", default="")
    gateway.add_argument("--mode", choices=["cascade", "fan_out_map_reduce", "ensemble_verify"], default="cascade")
    gateway.add_argument("--capability", default="text")
    gateway.add_argument("--max-tokens", type=int, default=256)
    gateway.set_defaults(func=_cmd_gateway)

    selftest = sub.add_parser("selftest", help="Eingebaute Sicherheits-Checks")
    selftest.add_argument("--json", action="store_true")
    selftest.set_defaults(func=_cmd_selftest)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 2
    try:
        return int(args.func(args))
    except OmniMeshError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def entrypoint() -> None:
    """Konsolen-Einstiegspunkt fuer `pip install omnimesh`."""
    sys.exit(main())


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
