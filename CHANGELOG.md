## 2.7.0 (2027-01-02)
- Add strict read-only provider metadata inventory with explicit account gates, bounded responses and authenticated status.
- Metadata candidates are not granted inference or GPU execution; unverified costs and quotas remain blocked.
- Verified local Ollama and TLS PostgreSQL, plus real LiteLLM Docker smoke.

## 2.6.0 (2026-12-30)
- Add opt-in Groq Free routes for the exact `openai/gpt-oss-20b` and `openai/gpt-oss-120b` IDs, plus Cloudflare Workers AI Free `@cf/google/gemma-4-26b-a4b-it`; all require account-specific confirmation and per-request public-only scope. Cloudflare uses the documented 10,000-Neuron/day Workers Free allowance.
- Keep Kilo's `data_collection=deny`, `zdr=true`, Upstage-only routing and zero-price fallback limits; anonymous Kilo now uses its own explicit opt-in without falsely requiring an account flag. Retain fail-closed gates and quarantines for unverified or non-durable offers.
- Update reviewed runtime images to LiteLLM 1.113.7, Open WebUI v0.14.3 and Ollama 0.40.26; move the catalog workflow artifact action to v6.0.0 (Node 24 runtime). No dependency-manifest upgrade was justified in this review.
- Refresh provider and privacy documentation, sync frontend package metadata to 2.6.0, and add regression coverage for account gates, public-only enforcement, model allowlists and Groq/Cloudflare failover.

## 2.5.0 (2026-12-29)
- Integrate OmniMesh 1.0.0 (vendored, provenance in `omnimesh/VENDORED.md`) as an opt-in parallel planning layer: capability scoring, cascade ordering and chunked fan-out on stage-1 free routes only.
- New authenticated endpoints `GET /v1/mesh/capabilities` (offline) and `POST /v1/mesh/execute` (free scope required, `dry_run` supported, bounds on parallelism, fan-out, chunk size and prompt length).
- Every mesh model call is delegated to `UnifiedRouter.chat`, so quota, circuits, resource guard, budget, validation and telemetry stay authoritative; the mesh never receives credentials.
- Public-only providers enter the mesh only under `X-Route-Hunter-Public-Only: 1` and are marked untrusted, so outbound payloads are scrubbed.
- 165 vendored OmniMesh tests run in the normal suite (`omnimesh_tests/`).

## 2.4.1 (2026-12-25)
- Bounded dynamic public free model fallback for authenticated `auto`/`free` requests carrying the public-only attestation; catalog duplicates and expired catalogs fail closed and the shared provider quota stays authoritative.
- Dependency bumps: `mcp>=2.3.0,<3`, `piper-tts==1.9.2`, `PyYAML>=6.0.5,<7`.
- MCP stdio server and its test accept both mcp 1.x and mcp 2.x result/import shapes.
- Add two-pass free provider live probe workflow (`free-live-probe.yml`).

## 2.4.0 (2026-12-18)
- Smart task router, resource guard, MCP tools and Piper TTS (#30), two-pass production acceptance for development tools and smart runtime (#31), Villa-scoped stateless tool credential (#33).

## 2.3.0 (2026-12-14)
- Add four public-only cloud route definitions, two optional local models, quarantine trial-only Cerebras.
- Add optional LiteLLM and user-owned GPU overlays, bounded Kaggle batch submission, local eSpeak NG TTS and MCP stdio tools, daily free-catalog audit.
- Live GPU/provider/overlay acceptance remains separate from CI.

# Changelog
## 2.0.0 - 2026-11-29
- Free Route Hunter v2.0.0 release
