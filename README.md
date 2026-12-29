# Free Route Hunter
[![CI](https://github.com/niknight1403/Free-Route-hunter/actions/workflows/ci.yml/badge.svg)](https://github.com/niknight1403/Free-Route-hunter/actions/workflows/ci.yml)
![Free Only](https://img.shields.io/badge/policy-STRICT__FREE__ONLY-brightgreen)
![Catalog 2026-11-29](https://img.shields.io/badge/catalog-2026--11--29-blue)

Ein Python-Runner für kostenlose Routenketten mit Failover, SQLite-TTL-Cache, JSON-Ausgabeprüfung und lokalem Telemetrie-Scoring.

## Schnellstart

Der Runner nutzt nur die Python-Standardbibliothek. Für die Tests wird `pytest` benötigt.

```bash
python route_hunter_runner.py --list-routes
python route_hunter_runner.py "Fasse die wichtigsten Punkte zusammen" --chain default_reasoning_chain
python route_hunter_runner.py "Recherchiere Ada Lovelace" --chain research_and_grounding_chain --api-params '{"title":"Ada Lovelace","q":"Ada Lovelace"}'
python route_hunter_runner.py "Fasse das Wetter kurz zusammen" --chain weather_briefing_chain --api-params '{"latitude":52.52,"longitude":13.41,"current":"temperature_2m,precipitation,wind_speed_10m"}'
python -m pytest -q
python scripts/validate_routes.py
```

OpenRouter ist optional und benötigt `OPENROUTER_API_KEY` in der lokalen Umgebung. Der Runner verwendet ausschließlich `openrouter/free` oder explizit mit `:free` markierte Modelle.

## CI & Katalog-Pflege

- **CI:** `.github/workflows/ci.yml` + `catalog-refresh.yml` (manuell im Web-UI importieren – App-Token blockiert `workflows`-Push, siehe `MANUAL_WORKFLOW_INSTALL.md`). Lokal läuft dieselbe Prüfung als `pre-push` Hook (`python scripts/validate_routes.py && unittest`).
- **Dependabot:** `.github/dependabot.yml` (pip weekly).
- **Katalog-Freshness:** `scripts/validate_routes.py` warnt bei `catalog_checked_at >30d`; `scripts/catalog_refresh.py` erzeugt `ISSUE_catalog_refresh.md` und kann als Cron laufen.

## Neue Werkzeuge (2.1.1)

- `python scripts/catalog_refresh.py --live`: öffentlicher OpenRouter-Katalogabgleich, prüft explizite Gratisvarianten, Preise und Textausgabe. Meldet neue Kandidaten und nicht bestätigte konfigurierte Modelle; ändert keine Konfiguration und benötigt keinen API-Key.
- `python scripts/catalog_refresh.py --catalog-file catalog.json`: derselbe Audit für zuvor bezogene Metadaten.
- `python route_hunter_runner.py "Fasse die Literatur zusammen" --chain scholarly_research_chain --api-params '{"query":"machine learning","rows":3,"select":"DOI,title"}'`: öffentliche Crossref-Metadaten mit kostenloser LLM-Synthese. Externe Dienste bleiben kontingentabhängig; keine kostenpflichtige Crossref-Option.

Der Katalogaudit ist keine authentifizierte Inferenzprüfung. Neue Kandidaten werden nicht automatisch freigeschaltet. Das vollständige Katalog-Prüfdatum bleibt bis zum bestätigten vollständigen Abgleich unverändert.

## Route-Sicherheit

- Routen müssen `cost: 0` und `free_only: true` setzen.
- Cache/Metriken in `./data/route_hunter_cache.db`.

## Tests

`pytest -v` ohne Netzwerk; externe Routen brauchen Provider-Kontingente.

## OpenAI-kompatibler Router (2.1)

`python route_hunter_runner.py --serve` startet das zentrale Routing für
Agentforge2 und BYOK-Frontends. Die [Anleitung](docs/unified-routing.md)
enthält den sicheren lokalen Start, Compose, LiteLLM, den Free-only-Header und
die ausdrücklich zu aktivierende Prepaid-Reserve. Die bestehenden CLI-Ketten
bleiben strikt kostenlos und verwenden keine Prepaid-Routen.

## Projektübergreifender Capability-Sync

`GET /v1/capabilities` liefert nach Router-Authentifizierung einen versionierten, geheimnisfreien Katalog der kostenlosen CLI-Routen. Die Revision identifiziert Inhaltsänderungen, nicht eine digitale Signatur. Der Katalog ist kein Live-Ausführungsnachweis und installiert keine Plugins.

`FREE_ROUTE_HUNTER_BASE_URL` und `FREE_ROUTE_HUNTER_API_KEY` serverseitig setzen und `python scripts/sync_capabilities.py --output data/capabilities.json` ausführen. Der Client akzeptiert nur HTTPS bzw. Loopback-HTTP, keine Redirects, prüft das Schema und ersetzt den lokalen Cache atomar erst nach erfolgreicher Validierung. Er kann in den bestehenden Projektstart oder Scheduler integriert werden; kein eigenständiger Scheduler wird gestartet. Für Gateway-Inferenz weiterhin `/v1/models` und `/v1/chat/completions` mit Free-Only-Header nutzen.

## Built-in tools (HTTP)
Authenticated `GET /v1/tools` lists the versioned allowlist. `POST /v1/tools/execute` accepts `{"tool":"json_check","arguments":{"text":"{}"}}` or `context_chunk` with bounded text and chunk settings. These are stateless, zero-provider-cost operations. No arbitrary code, file access, external schema references, shell, dynamic installation or network requests. The existing `/v1/capabilities` schema remains unchanged for older clients. A successful tool call is separate from LLM availability.

## Independent free fallback providers (2.2.0)

The OpenAI-compatible Unified Router (`/v1/chat/completions`, model `free`, `auto` with free-only header) supports five additional routes across three provider accounts. Legacy CLI chains remain unchanged. No new provider is active by default. Keep prepaid off, confirm each account really has a hard free limit/no payment method and set the matching confirmation flag plus credential. The existing global cloud confirmation is still required. Never turn on a confirmation for a paid account.

- Kilo: `kilo-auto/free` ([documentation](https://kilo.ai/docs/gateway/models-and-providers)). Explicit free model only. Auto Free may log prompts for improvement; enable `ROUTER_KILO_PUBLIC_PROMPTS_ONLY=true` only on a dedicated router handling public/non-confidential data. This is operator attestation, not automatic data classification.
- SambaNova: `gpt-oss-120b` and `Meta-Llama-3.3-70B-Instruct` ([limits](https://docs.sambanova.ai/docs/en/models/rate-limits)). Free-tier account without payment method; confirm current model entitlement and usage terms for development before enabling.
- Cloudflare Workers AI: `@cf/openai/gpt-oss-20b` and `@cf/mistralai/mistral-small-3.1-24b-instruct` ([pricing](https://developers.cloudflare.com/workers-ai/platform/pricing/), [API](https://developers.cloudflare.com/workers-ai/configuration/open-ai-compatibility/)). Workers Free plan only, 10,000 shared neurons/day; token plus 32-hex account ID required. Check current model eligibility; paid plan can bill overage and must not be used.

Provider-local ceilings are deliberately conservative (Kilo 5 RPM/30 RPD, SambaNova 10/20, Cloudflare 5/30, with existing safety margin). Models within a provider share the quota/cooldown. These are local request ceilings, not upstream entitlements or a neuron/token budget. Actual free limits and billing settings must be confirmed at the provider. The pinned endpoints and model/key allowlist prevent arbitrary model or endpoint injection. Existing response contract validation and circuit breaker apply. No authenticated inference was performed during documentation review. Run live acceptance with your own keys before deployment.

Kilo anonymous mode: on a dedicated public-data router only, set `ROUTER_KILO_ANONYMOUS_FREE=true` in addition to the existing global, provider and public-prompt confirmations. The gateway supports anonymous free-model requests, subject to upstream IP limits ([authentication](https://kilo.ai/docs/gateway/authentication)). No Kilo credential is required or transmitted in this mode. Do not rotate IPs or accounts to bypass upstream limits. Cloudflare requests use its documented reject-if-busy option to preserve fallback responsiveness.

## Two-pass gateway acceptance

Set `FREE_ROUTE_HUNTER_BASE_URL` and `FREE_ROUTE_HUNTER_API_KEY` in the server environment and run `python -m scripts.verify_gateway`. Two authenticated HTTP passes verify catalog revision, tools, free-tier inference and route headers. `--tools-only` deliberately omits inference. Use `--route kilo-free --route cloudflare-oss-free` to additionally require both named routes to pass twice; only configured, explicitly free cloud routes from the local catalog can be selected. A missing route, quota failure or invalid completion fails acceptance. The script prints no credentials or provider replies. CI loopback tests do not establish live upstream availability.

### Additional development and quota-saving routes

- NVIDIA NIM Developer API: `openai/gpt-oss-120b`, `meta/llama-3.3-70b-instruct`, `qwen/qwen3-coder-480b-a35b-instruct` via the pinned `https://integrate.api.nvidia.com/v1` endpoint. [Developer catalog](https://build.nvidia.com/openai/gpt-oss-120b). Set `NVIDIA_API_KEY`, `ROUTER_NVIDIA_FREE_ACCOUNT_CONFIRMED=true` and `ROUTER_NVIDIA_DEVELOPMENT_ONLY=true` only for an authorized development/testing instance with a confirmed no-billing entitlement, and the existing global confirmation. Preview availability is not a permanent or production entitlement. Local conservative shared limit: 5 RPM / 25 RPD before safety margin; not a provider quota guarantee.
- Cloudflare GPT-OSS 120B: `@cf/openai/gpt-oss-120b`; shares the existing Cloudflare quota. [API compatibility](https://developers.cloudflare.com/workers-ai/changelog/).
- `ROUTER_LOCAL_FIRST=true` prioritizes the existing private Ollama routes before cloud providers for automatic aliases; default remains cloud-first. Only installed local models should be configured, never Ollama cloud model tags. Local compute/electricity is not necessarily free.
- `ROUTER_CLOUD_TIMEOUT_S` (4–45, default 12) gives slower reasoning models a better chance to answer; overall request deadline is unchanged. Individual calls cannot exceed the remaining deadline. New provider availability requires authenticated live acceptance.

Not included as automatic free external routes: OpenCode free chat (officially restricted to OpenCode clients), Mistral Free (no inference API allowance), Hugging Face Inference Providers (paid credits/plan required for free accounts), and LLM7 (current free entitlement not sufficiently confirmed). Respect all provider terms and quotas.

## Free route readiness and quota diagnostics

Authenticated `GET /v1/routes/status` shows configured free/local routes, local eligibility, per-provider rolling RPM and RPD ceilings/remaining attempts (including the existing 15% safety reserve), persisted provider cooldowns, and the most recent response-contract outcome since process start. It never makes upstream requests, returns no credentials, and excludes prepaid routes. It is not a live health probe: configured/eligible is not proof of working inference, and local Ollama may be unreachable. Use `scripts.verify_gateway` for actual live acceptance. A free provider's HTTP 401/402 now pauses that provider for 15 minutes across models and processes; HTTP 403/451 still stops the request to respect explicit restrictions. Local quotas are not provider entitlements.

## Anonymous evaluation routes (OVH and Kilo)

OVHcloud documents anonymous AI Endpoints testing at 2 RPM per IP per model ([official guide](https://docs.ovhcloud.com/en/guides/public-cloud/ai-machine-learning/ai-endpoints-getting-started)). The three pinned evaluation IDs are `ovh-oss20-free`, `ovh-oss120-free` and `ovh-llama-free`. They are disabled by default, excluded from automatic aliases, and require global cloud confirmation plus `ROUTER_OVH_FREE_ACCOUNT_CONFIRMED=true` and `ROUTER_OVH_ANONYMOUS_TEST_ONLY=true`. These flags attest that the operator is using the anonymous test entitlement, not a production or paid account. No OVH credential is ever sent, even if set. The shared local cap of 2 RPM/30 RPD before safety margin is conservative across all three models. Use only explicit non-confidential test requests; not a production entitlement. The Kilo endpoint is updated to the documented `https://ai-gateway.kilo.ai/api/v1`.

For an explicit, real anonymous upstream test with a fixed public synthetic prompt, run `python -m scripts.probe_anonymous --provider kilo` or `--provider ovh`. It performs one request with no credentials, no redirects and no retry, reports only status and contract evidence, and fails if inference is not verified. Do not schedule aggressive probes or bypass provider limits. This is separate from the authenticated gateway acceptance checks.

### Anonymous live smoke workflow

The `Anonymous provider live smoke` workflow runs once when the initial smoke PR is opened and can subsequently be invoked manually from Actions. It runs one fixed public greeting per provider on a GitHub-hosted Ubuntu runner without credentials or repository contents in the prompt. Matrix jobs fail on non-200 or invalid inference; ordinary Router CI remains separate. It does not enable any provider or prove that Render itself can reach the endpoint. The Kilo URL follows the dedicated [Gateway API documentation](https://kilo.ai/docs/gateway/authentication), rather than the marketing example.

The second smoke attempt uses a bounded 256-token Kilo response budget (64 for OVH) and reports structural evidence only: choice count, allowlisted finish reason, text/reasoning presence and error flag. No response contents are printed. The initial workflow returned HTTP 200 with valid OVH inference, while Kilo HTTP 200 failed the unchanged response contract (run 49359786836). On the dedicated initial smoke branch, relevant code changes trigger a fresh test; other PRs do not send provider requests.

### Production-host public startup probe

For an explicit anonymous evaluation on the actual deployment host, set `ROUTER_STARTUP_PUBLIC_PROBE=true` before deployment. The opt-in starts a bounded worker after server binding; it sends one fixed public greeting to each of Kilo and OVH (no credentials, no arbitrary prompts, no retries). Each provider has a persisted one-attempt-per-rolling-day startup budget in addition to its ordinary shared provider quota. It never enables ordinary chat routes, and is suppressed if prepaid is enabled. Results are printed as `FRH_PUBLIC_PROBE` JSON and exposed separately in authenticated `/v1/routes/status` as `startupPublicProbes`; they are not ordinary chat observations. Set the flag back to false after the evaluation. A quota skip or network failure is not live success. The default remains false.

### Public-only request isolation (required for Kilo and OVH)

Kilo and OVH are excluded from ordinary model lists and ordinary fallback traffic even when the operator enables their account flags. An authenticated caller must explicitly add `X-Route-Hunter-Public-Only: 1` for each public/non-confidential request. This header forces free-only routing and enables Kilo in the free/auto cascade if configured. OVH remains explicit model-ID evaluation only. Direct selection without the header returns HTTP 403 before contacting the provider. A JSON field cannot set the policy. This is a caller attestation, not automatic detection or redaction; never set it globally on clients sending private code, personal data or secrets. `publicOnly` is exposed in authenticated route status. Existing live acceptance sends the header only with fixed synthetic greetings. No paid fallback in public mode.

### Independent anonymous Kilo opt-in and gateway acceptance

The pinned anonymous Kilo route can be enabled without globally attesting other cloud providers: set `ROUTER_KILO_FREE_ACCOUNT_CONFIRMED=true`, `ROUTER_KILO_PUBLIC_PROMPTS_ONLY=true`, and `ROUTER_KILO_ANONYMOUS_FREE=true`. The first two flags remain required and ordinary requests still cannot reach Kilo. Authenticated requests must individually carry `X-Route-Hunter-Public-Only: 1`; never use it with private code, personal data or secrets. Account-based Kilo and all other providers retain their existing gates. For an explicit production-host end-to-end check, set `ROUTER_STARTUP_GATEWAY_ACCEPTANCE=true` for a deployment. The local HTTP ingress checks 401 without auth, 403 without public attestation, then two real Kilo completions with fixed public greetings and verifies the returned free route metadata. The existing master key stays in process and is sent only to loopback; redirects and ambient proxies are disabled. The attempt is persisted once per rolling day, and normal provider quota applies to both completions. No retries on failures, no prepaid fallback. Evidence is logged as `FRH_GATEWAY_ACCEPTANCE` and shown in authenticated route status. Disable the flag after the evaluation. This checks local ingress on the deployment host, not external TLS connectivity.

## 2.3 capability expansion

- Z.AI: `glm-4.7-flash` and `glm-4.5-flash` only ([pricing](https://docs.z.ai/guides/overview/pricing)); do not use the paid GLM-5.3-Flash. Typhoon: `typhoon-v2.5-30b-a3b-instruct` and `typhoon-v2.1-12b-instruct` ([free tier and limits](https://docs.opentyphoon.ai/en/), [data use](https://docs.opentyphoon.ai/en/faq/)). Both require provider-specific free-account flags, global free-account confirmation, keys and per-request public-only attestation. No live verification yet. Cerebras is quarantined because [current pricing](https://www.cerebras.ai/pricing) describes an expiring trial, not a standing free tier. Existing route ID is retained for compatibility but cannot dispatch.
- Optional local lightweight coder models: `ollama-coder-tiny` and `ollama-coder-light`, only when `ROUTER_OLLAMA_EXTRA_MODELS=true`. Install models in the local Ollama host. Never configure a paid/cloud Ollama backend.
- LiteLLM 1.113.4 optional overlay: `docker compose -f compose.yaml -f compose.litellm.yaml up -d`. Supply separate master keys. Only routes through Free Route Hunter, no direct provider models, no paid fallback. It does not forward the public-only opt-in by default; use the gateway directly for public-only providers. Local-only port 4000, offline metadata mode. Not deployed on the small Render instance.
- GPU host: `docker compose -f compose.yaml -f compose.gpu.yaml up -d` on an existing NVIDIA host with the NVIDIA Container Toolkit, then `docker compose -f compose.yaml -f compose.gpu.yaml exec ollama ollama pull qwen2.5-coder:0.5b` (also pull 1.5b/7b as needed). No GPU provisioning; hardware/electricity/hosting are not inherently free. Model inference does not incur API fees.
- Free cloud GPU batch: Kaggle supports quota-limited notebooks, not a guaranteed always-on inference service. Prepare a private batch with `python -m scripts.prepare_kaggle_gpu --owner YOUR_KAGGLE_OWNER --output ./gpu-bundle --prompts public-prompts.json --public-data-confirmed`; JSON contains one to four public strings. Review the bundle, use Kaggle free quota only; optional `--submit --confirm-free-quota` invokes the installed authenticated Kaggle CLI once. No account creation, tunneling, paid upgrades or retry. Check actual run output; GPU is not verified by preparing a bundle. Colab is interactive-only for free use; do not turn it into a remote worker.
- Local TTS: authenticated `/v1/tools/execute` with `{"tool":"tts_wav","arguments":{"text":"Hallo Welt","language":"de"}}` returns actual base64 WAV if eSpeak NG is installed. No external API or user text logging; length, voice, rate and concurrency bounded. Docker installs the binary. Install `requirements-mcp.txt` and run `python -m scripts.mcp_server` from repo root to expose the same local tools over real MCP stdio. This does not auto-install untrusted external MCP servers.
- OpenRouter model list already refreshes dynamically with a 15-minute TTL and zero-price filtering. Daily read-only catalog audit writes evidence in GitHub Actions; no automatic commit, price changes, paid routes or account actions. Failed audits remain failed.

The optional local-integration CI runs real LiteLLM HTTP inference through FRH to a downloaded small Ollama CPU model; it does not claim GPU verification. MCP consumers may receive either structuredContent or JSON text depending on negotiated protocol/version. The dev requirements include the v1 SDK; install eSpeak NG before running the full tests.

## 2.3.1 current-model and quota scheduling update

Groq's old Llama 3.1 8B default was shut down for free/developer accounts in August 2026 ([deprecations](https://console.groq.com/docs/deprecations)). `groq-free` now defaults to GPT-OSS 20B; GPT-OSS 120B and Qwen 3.8 27B are additional pinned alternatives. Google defaults to Gemini 3.5 Flash-Lite, with Gemini 3.8 Flash as another route ([pricing](https://ai.google.dev/gemini-api/docs/pricing)). Existing supported explicit Google overrides are retained; retired/unknown model overrides or unexpected key names cannot dispatch. Google free-tier content may be used for product improvement, so all Google routes now require the explicit public-only header. Do not send private source code via these routes. The documented free tiers require account entitlement; no keys or paid plans are enabled here.

Set `ROUTER_BALANCE_FREE_QUOTA=true` for optional quota-aware alias scheduling. Providers with exhausted rolling allowance or cooldown are filtered, and remaining free providers are ranked by remaining daily/minute quota fractions. Different provider groups are tried before additional models sharing a quota. Explicit route IDs, local-first ordering, atomic reservation, privacy policy and paid-stage restrictions are unchanged. This distributes available quota; it cannot increase upstream allowances or guarantee continuous inference.

### Production tool acceptance

`python -m scripts.verify_gateway --tools-only --require-tts` checks the authenticated gateway twice, including invalid/valid JSON, context chunking, a real non-silent WAV and catalog revision. To verify the deployed container without exposing its key, temporarily set `ROUTER_STARTUP_TOOL_ACCEPTANCE=true`. The startup diagnostic uses only loopback, disables ambient proxy and redirects, consumes no provider inference quota and persists a once-per-day attempt limit. Logs `FRH_TOOL_ACCEPTANCE` and authenticated `/v1/routes/status` report sanitized results, never audio or keys. `quotaBalancingEnabled` in route status distinguishes enabled scheduling from actual upstream availability. Disable the flag after verification. This test is not a GPU, external TLS or LLM-inference test.

## 2.3.2 local-only request isolation

For confidential source code, set `model: local` or send `X-Route-Hunter-Local-Only: 1` directly to the gateway. The header restricts `auto` and `free` to Ollama, rejects named cloud routes (including dynamic OpenRouter model IDs) before discovery/dispatch, and limits `/v1/models` to local entries without remote discovery. Malformed or repeated local headers and conflicting public-only headers fail closed. No paid fallback. Use a user-controlled Ollama host with cloud features disabled; a remote gateway still receives the request itself, so for sensitive work prefer self-hosting FRH as well. LiteLLM clients can choose the existing `local` alias (do not assume arbitrary client headers are forwarded). This is a dispatch restriction, not automatic detection of secrets or verification of a third-party Ollama installation.

Five optional local definitions: `ollama-qwen3-tiny` (qwen3:0.6b), `ollama-qwen3-light` (qwen3:1.7b), `ollama-qwen3-4b`, `ollama-gemma3-light` (gemma3:1b), `ollama-deepseek-light` (deepseek-r1:1.5b). Enable `ROUTER_OLLAMA_EXTRA_MODELS=true` only after pulling the models appropriate to your machine. Model definitions do not certify installed models or successful inference. See https://ollama.com/library/qwen3, https://ollama.com/library/gemma3 and https://ollama.com/library/deepseek-r1.

Provider review 2026-12-15: GitHub Models inference is retired (https://docs.github.com/en/github-models); Mistral Free mode does not include API usage (https://docs.mistral.ai/admin/billing-usage/usage-limits/); OpenCode free-tier chat models require OpenCode itself (https://opencode.ai/docs/console/models/). None is added as a free gateway route. Do not impersonate a client or bypass service restrictions.

## 2.3.3 installed Ollama inventory

With `ROUTER_OLLAMA_REQUIRE_INSTALLED=true` (default in Compose, recommended for Render), the router checks only the configured private Ollama host's `/api/tags` endpoint. Only configured, installed names are eligible; unknown, missing, cloud-tagged, remote-marked and unavailable inventory entries never authorize dispatch. Successful inventories expire after 60 seconds; failed inventories retry after 10 seconds on demand. No model is downloaded automatically. Authenticated route status separates `configured`, `installedLocally`, `eligibleLocally` and `localInventoryState`. Inventory metadata is not evidence of inference or proof that a custom Ollama server is trusted. The direct Python router retains legacy behavior unless the flag is enabled. The real CPU smoke checks exclusion of an uninstalled local route and then performs LiteLLM inference. See https://docs.ollama.com/api/tags.

## 2.4.0 task routing, resources, MCP and optional neural voices

`ROUTER_SMART_TASKS=true` enables deterministic coding/reasoning/fast/structured/general hints. Request `task_hint` explicitly or use automatic heuristics. The hint is stripped before upstream dispatch; existing stage/privacy/quota ordering remains authoritative. Heuristics are preferences, not benchmarks. `ROUTER_RESOURCE_GUARD=true` limits concurrent local dispatch (default 1), optionally enforces a configured RAM estimate (`ROUTER_LOCAL_RAM_BUDGET_MIB`), and can inspect actual router CPU/cgroup RAM only when explicitly colocated. Weight size plus overhead is an estimate, not precise model memory. Ollama `/api/ps` reports resident VRAM after successful local inference, not free GPU capacity or CUDA proof. GPU overlay bounds parallel/loaded models. For best GPU performance configure the inference host itself.

New MCP/HTTP tools `python_check` (AST syntax only, never executes), `sha256_text`, `text_diff`. Optional neural TTS: install `requirements-neural-tts.txt` in a dedicated local environment, run `python -m scripts.install_piper_voices --dir /path/to/voices`, set `FRH_PIPER_VOICE_DIR` and start router/MCP using that environment. German Thorsten and English Lessac voices are pinned to Piper voices v1.0.0 with SHA-256 weights, voice cards included. Piper GPL-3.0 and each voice's license apply; consult cards before redistribution. No automatic download at runtime, no cloud TTS fallback. Render remains on lightweight eSpeak by default to avoid RAM pressure. Optional CI validates both real voices.

Kaggle GPU acceptance: explicitly confirm free quota, add KAGGLE_API_TOKEN securely as a repository Actions secret, then manually dispatch the private notebook workflow with account name. It runs two public prompts on actual CUDA, requires a CUDA device, model revision, peak allocated VRAM and two nonempty outputs. Downloaded evidence is checked, not cryptographically attested. No paid GPU runner, no automated recurring submissions. Without credentials or quota the GPU is not verified. See https://github.com/Kaggle/kaggle-cli/blob/main/docs/kernels.md.

Piper subprocess uses the pinned Python API in isolated mode; install in a virtual environment or system interpreter, not only in a user-site directory. Activate the same environment for gateway and MCP. The CI uses Python 3.11 with the dependency installed in the runner interpreter.

### Extended production acceptance (2.4.0)

The opt-in startup tool check tests Python syntax (positive/negative), SHA-256, text diff and eSpeak via authenticated HTTP in two passes. When smart routing, resource guard and quota balancing are enabled it checks all three runtime flags, CPU metadata and real 400/403 rejection of invalid task hints and cloud dispatch under local-only scope. The diagnostic sends no LLM completion to upstream providers; it may query local Ollama inventory metadata. Log `FRH_TOOL_ACCEPTANCE` records `devToolsVerified` and `smartRuntimeVerified` separately. It does not certify positive cloud inference or GPU performance. Use `--tools-only --require-tts --require-dev-tools --require-smart-runtime` for an explicit CLI run.

## 2.4.1 dynamic public free fallback

With `ROUTER_DYNAMIC_FREE_FALLBACK=true`, authenticated `auto`/`free` requests carrying `X-Route-Hunter-Public-Only: 1` can automatically use up to eight additional verified-catalog `:free` OpenRouter models (limit 1–16). They are selected by existing task and health preferences, use the same pinned upstream URL, zero-price constraints, and shared atomic provider quota as the original OpenRouter route. The model catalog must have been fetched within 15 minutes; duplicate/malformed catalogs are rejected, and an exhausted provider quota skips discovery. No expansion for private or local-only requests, no additional accounts or quota multiplication. Explicit model IDs retain existing behavior. Compose and Render blueprint enable public-only fallback by default; direct Python remains opt-in. A key is required; catalog eligibility alone is not proof of actual model inference. `/v1/routes/status` exposes enabled state and cap, not an inference claim.

## 2.5.0 OmniMesh integration

`omnimesh` (vendored 1.0.0, see `omnimesh/VENDORED.md`) adds capability scoring, cascade ordering and chunked fan-out on top of the existing router. It never replaces the router's policy path: every individual model call is delegated back to `UnifiedRouter.chat`, so provider quota, circuit state, resource guard, budget, response validation and telemetry stay owned by Free Route Hunter.

- `GET /v1/mesh/capabilities` (authenticated, offline): engine version, modes, limits and policy. Never probes an upstream provider.
- `POST /v1/mesh/execute` (authenticated, free scope required): `{"mode": "cascade"|"fan_out_map_reduce", "prompt": "...", "dry_run": false, "capability": null, "max_tokens": 256}`. `dry_run: true` returns only the ranked plan and makes no upstream call.
- Scope: stage-1 cloud-free routes only. Local Ollama and prepaid routes stay outside the mesh. Public-only providers (Kilo, OVH, Z.AI, Typhoon, Google) enter only with `X-Route-Hunter-Public-Only: 1` and are then marked `untrusted_quarantine`, so OmniMesh scrubs the outbound payload.
- Credentials never reach the mesh: mesh routes carry no `api_key_env`, and the router injects provider keys inside its own transport.
- Bounds: `ROUTER_OMNIMESH_MAX_PARALLEL` (1-4, default 2), `ROUTER_OMNIMESH_MAX_FANOUT` (1-4, default 2), `ROUTER_OMNIMESH_CHUNK_CHARS` (200-2000, default 800), prompt at most 20,000 characters, at most three routes per bundle. A fan-out whose chunk count exceeds the limit is rejected with `413 mesh_fanout_too_large`; a local-only request is rejected with `403 mesh_local_scope_unsupported`.
- Default is off: without `ROUTER_OMNIMESH_ENABLED=true` the endpoint answers `403 mesh_disabled`. The villa tools token cannot execute mesh bundles. Mesh results are orchestration evidence only, not proof of live provider inference.
