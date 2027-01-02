# Free Route Hunter
[![CI](https://github.com/niknight1403/Free-Route-hunter/actions/workflows/ci.yml/badge.svg)](https://github.com/niknight1403/Free-Route-hunter/actions/workflows/ci.yml)
![Free Only](https://img.shields.io/badge/policy-STRICT__FREE__ONLY-brightgreen)
![Catalog 2026-12-30](https://img.shields.io/badge/catalog-2026--12--30-blue)

Ein Python-Runner für kostenlose Routenketten mit Failover, SQLite-TTL-Cache, JSON-Ausgabeprüfung und lokalem Telemetrie-Scoring.

Die optionale React-/Supabase-Web-App benötigt eine eigene Supabase-Konfiguration. Sie verwendet echte Konto-Sessions, private RLS-Daten und eine abgesicherte Probe-Function; siehe [`webapp/SUPABASE_SECURITY.md`](webapp/SUPABASE_SECURITY.md).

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

OpenRouter ist optional. Stage-1-Free-Routen benötigen zusätzlich zur API-Umgebung `ROUTER_OPENROUTER_FREE_CONFIRMED=true` und pro Anfrage `X-Route-Hunter-Public-Only: 1`. OpenRouter-Free-Dokumentation und Terms widersprechen sich bei der Guthabenpflicht; deshalb bleiben Nullpreisgrenzen und der Ausschluss kostenpflichtiger Provider-Fallbacks aktiv, und die Route ist standardmäßig gesperrt.

## CI & Katalog-Pflege

- **CI:** `.github/workflows/ci.yml` + `.github/workflows/free-catalog-refresh.yml` (manuell im Web-UI importieren – App-Token blockiert `workflows`-Push, siehe `MANUAL_WORKFLOW_INSTALL.md`). Lokal laufen Validierung und Tests mit `make validate && make test`.
- **Dependabot:** `.github/dependabot.yml` (pip weekly).
- **Katalog-Freshness:** `scripts/validate_routes.py` warnt bei `catalog_checked_at >30d`; `scripts/catalog_refresh.py` erzeugt `ISSUE_catalog_refresh.md` und kann als Cron laufen.

## Neue Werkzeuge (2.1.1)

- `python scripts/catalog_refresh.py --live`: öffentlicher OpenRouter-Katalogabgleich, prüft explizite Gratisvarianten, Preise und Textausgabe. Meldet neue Kandidaten und nicht bestätigte konfigurierte Modelle; ändert keine Konfiguration und benötigt keinen API-Key.
- `python scripts/catalog_refresh.py --catalog-file catalog.json`: derselbe Audit für zuvor bezogene Metadaten.
- `python route_hunter_runner.py "Fasse die Literatur zusammen" --chain scholarly_research_chain --api-params '{"query":"machine learning","rows":3,"select":"DOI,title"}'`: öffentliche Crossref-Metadaten mit kostenloser LLM-Synthese. Externe Dienste bleiben kontingentabhängig; keine kostenpflichtige Crossref-Option.

Der Katalogaudit bestätigt öffentliche Modellmetadaten, nicht authentifizierte Inferenz. Neue Kandidaten werden nicht automatisch freigeschaltet. `openrouter/free` ist ein dynamischer Aggregator-Alias und wird getrennt von konkreten Modell-IDs ausgewiesen.

## Route-Sicherheit

- Routen müssen `cost: 0` und `free_only: true` setzen.
- Cache/Metriken in `./data/route_hunter_cache.db`.

## Tests

`pytest -v` ohne Netzwerk; externe Routen brauchen Provider-Kontingente.

## OpenAI-kompatibler Router (2.1)

`python route_hunter_runner.py --serve` startet das zentrale Routing für
Agentforge2 und BYOK-Frontends. Die [Anleitung](docs/unified-routing.md)
enthält den sicheren lokalen Start, Compose, LiteLLM, das optionale OmniRoute-
Gateway, den Free-only-Header und die ausdrücklich zu aktivierende Prepaid-Reserve.
Die bestehenden CLI-Ketten
bleiben strikt kostenlos und verwenden keine Prepaid-Routen.

## Projektübergreifender Capability-Sync

`GET /v1/capabilities` liefert nach Router-Authentifizierung einen versionierten, geheimnisfreien Katalog der kostenlosen CLI-Routen. Die Revision identifiziert Inhaltsänderungen, nicht eine digitale Signatur. Der Katalog ist kein Live-Ausführungsnachweis und installiert keine Plugins.

`FREE_ROUTE_HUNTER_BASE_URL` und `FREE_ROUTE_HUNTER_API_KEY` serverseitig setzen und `python scripts/sync_capabilities.py --output data/capabilities.json` ausführen. Der Client akzeptiert nur HTTPS bzw. Loopback-HTTP, keine Redirects, prüft das Schema und ersetzt den lokalen Cache atomar erst nach erfolgreicher Validierung. Er kann in den bestehenden Projektstart oder Scheduler integriert werden; kein eigenständiger Scheduler wird gestartet. Für Gateway-Inferenz weiterhin `/v1/models` und `/v1/chat/completions` mit Free-Only-Header nutzen.

## Built-in tools (HTTP)
Authenticated `GET /v1/tools` lists the versioned allowlist. `POST /v1/tools/execute` accepts `{"tool":"json_check","arguments":{"text":"{}"}}` or `context_chunk` with bounded text and chunk settings. These are stateless, zero-provider-cost operations. No arbitrary code, file access, external schema references, shell, dynamic installation or network requests. The existing `/v1/capabilities` schema remains unchanged for older clients. A successful tool call is separate from LLM availability.

## Free provider routes: current review (2026-12-30)

Kilo, OVHcloud, Groq and Cloudflare Workers AI have narrowly defined independent routes, but a listed model or documented free allocation does not establish an account's entitlement or successful live inference. Account-backed routes remain disabled until both the global cloud flag and provider-specific confirmation are set; every route listed here requires per-request `X-Route-Hunter-Public-Only: 1`. OVH remains test-only because its anonymous catalog allowance conflicts with key/payment setup guidance. No paid fallback is allowed. Existing OpenRouter routes remain `gated_terms_review` because its official free-variant guide and API Terms conflict about whether credits are required.

- **Kilo:** fixed model `upstage/solar-mini-4-5-free`. The [official catalog](https://api.kilo.ai/api/openrouter/models) lists zero prompt, completion and request prices, text input/output, and only the Upstage provider. FRH verifies the exact record and sends `only=upstage`, `data_collection=deny`, `zdr=true`, zero-price caps and `allow_fallbacks=false`. The model metadata indicates prompts may be used for training, so route only public, non-confidential data. Account-backed use requires global and Kilo account confirmation; anonymous use instead requires `ROUTER_KILO_ANONYMOUS_FREE=true` plus `ROUTER_KILO_PUBLIC_PROMPTS_ONLY=true`, sends no Kilo credential, and does not assert an account. Both modes stay public-only. FRH's local cap is 5 RPM/30 RPD before safety margin, not a Kilo entitlement; upstream limits still apply. See [Kilo gateway docs](https://kilo.ai/docs/gateway/models-and-providers).
- **OVHcloud:** exact catalog IDs `Olala-v1.0-mini-7A1B`, `Olala-v1.0-summarise` and `Olala-v1.0-translate`. The [official catalog](https://catalog.endpoints.ai.ovh.net/rest/v1/models_v2) must freshly confirm availability, `live` status, zero input/output prices, a pinned endpoint host and the documented anonymous limit of 2 requests/minute/IP/model. `ROUTER_OVH_ANONYMOUS_TEST_ONLY=true` is required; no provider credential is sent. The router adds a shared local cap of 2 RPM/30 RPD before safety margin. Catalog eligibility is not an inference test; no successful OVH inference was established in this review, and a known 429 cooldown must be respected.
- **Groq:** exact production models `openai/gpt-oss-20b` and `openai/gpt-oss-120b` from the [official model list](https://console.groq.com/docs/models) and [Free-tier docs](https://console.groq.com/docs/rate-limits). Requires a Groq API key, the global cloud flag and `ROUTER_GROQ_FREE_ACCOUNT_CONFIRMED=true` after verifying that the account remains on the Free tier with paid billing off. The route is public-only; account-specific limits apply and inference has not been live-verified by this project.
- **Cloudflare Workers AI:** exact Chat Completions model `@cf/google/gemma-4-26b-a4b-it`; the [Workers Free allowance](https://developers.cloudflare.com/workers-ai/platform/pricing/) is 10,000 Neurons/day. Requires a Cloudflare account ID and API token, global cloud confirmation and `ROUTER_CLOUDFLARE_FREE_ACCOUNT_CONFIRMED=true`. The route is public-only and must fail closed when the free allowance is exhausted; live inference has not been verified here.

Groq and Cloudflare are no longer unconditionally quarantined, but remain unavailable until their exact account gates are explicitly enabled. Cerebras, Google, SambaNova, NVIDIA, Z.ai and Typhoon remain quarantined because current public evidence does not establish eligible durable zero-cost access under the applicable terms, or exact route eligibility is unresolved. Do not use expiring trials or paid credits as free capacity. Provider caps and cooldowns are shared across models where configured, and are local safeguards rather than provider guarantees.

## Two-pass gateway acceptance

Set `FREE_ROUTE_HUNTER_BASE_URL` and `FREE_ROUTE_HUNTER_API_KEY` in the server environment and run `python -m scripts.verify_gateway`. Two authenticated HTTP passes verify catalog revision, tools, route headers and—unless `--tools-only` is set—live inference. `--tools-only` deliberately omits inference. `--route kilo-free` can require that exact route to pass twice when its key or anonymous mode is configured and its current catalog/quota permits a public synthetic request. A missing route, quota failure or invalid completion fails acceptance. The script prints no credentials or provider replies; CI loopback tests do not establish live upstream availability.

### Local-first and quota-aware routing

- `ROUTER_LOCAL_FIRST=true` prioritizes the existing private Ollama routes before cloud providers for automatic aliases; default remains cloud-first. Only installed local models should be configured, never Ollama cloud model tags. Local compute/electricity is not necessarily free.
- `ROUTER_CLOUD_TIMEOUT_S` (4–45, default 12) gives slower reasoning models a better chance to answer; overall request deadline is unchanged. Individual calls cannot exceed the remaining deadline. New provider availability requires authenticated live acceptance.
`ROUTER_BALANCE_FREE_QUOTA=true` (see below) can spread eligible traffic across available free provider groups, but it cannot raise provider limits. OpenCode free chat is restricted to OpenCode clients, Mistral Free has no inference API allowance, and Hugging Face Inference Providers require paid credits/plan for free accounts; none is an automatic FRH route.

## Free route readiness and quota diagnostics

Authenticated `GET /v1/routes/status` shows configured free/local routes, local eligibility, per-provider rolling RPM and RPD ceilings/remaining attempts (including the existing 15% safety reserve), persisted provider cooldowns, and the most recent response-contract outcome since process start. It never makes upstream requests, returns no credentials, and excludes prepaid routes. It is not a live health probe: configured/eligible is not proof of working inference, and local Ollama may be unreachable. Use `scripts.verify_gateway` for actual live acceptance. A free provider's HTTP 401/402 now pauses that provider for 15 minutes across models and processes; HTTP 403/451 still stops the request to respect explicit restrictions. Local quotas are not provider entitlements.

## Anonymous evaluation route behavior

OVHcloud's three exact `Olala-v1.0-*` model IDs and the 2 RPM/IP/model anonymous limit are described above. Every request also performs a fail-closed read-only catalog preflight; it never treats a catalog match as proof of successful inference. `ROUTER_OVH_ANONYMOUS_TEST_ONLY=true` is the opt-in, and the route is limited to public-only requests. No OVH credential is transmitted, even if one is configured. Kilo uses a separate exact model and catalog check; its optional anonymous mode also stays public-only and must not rotate IPs or accounts to bypass upstream limits.

For an explicit, real anonymous upstream test with a fixed public synthetic prompt, run `python -m scripts.probe_anonymous --provider kilo` or `--provider ovh`. It performs one request with no credentials, no redirects and no retry, reports only status and contract evidence, and fails if inference is not verified. Do not schedule aggressive probes or bypass provider limits. This is separate from the authenticated gateway acceptance checks.

### Anonymous live smoke workflow

The `Anonymous provider live smoke` workflow runs one fixed public greeting per provider on a GitHub-hosted Ubuntu runner without credentials or repository contents in the prompt. Matrix jobs fail on non-200 or invalid inference; ordinary Router CI remains separate. It does not enable a provider or prove that Render can reach the endpoint. A workflow result is time-specific and must be checked afresh before claiming live availability. The Kilo URL follows the dedicated [Gateway API documentation](https://kilo.ai/docs/gateway/authentication), rather than the marketing example.

Smoke checks use bounded output budgets and report structural evidence only: choice count, allowlisted finish reason, text/reasoning presence and error flag. No response contents are printed. A prior run returned valid OVH inference while a Kilo HTTP 200 failed the response contract; that historical result is not current proof of either route's availability. Do not repeat a probe during an active provider cooldown.

### Production-host public startup probe

For an explicit anonymous evaluation on the actual deployment host, set `ROUTER_STARTUP_PUBLIC_PROBE=true` before deployment. The opt-in starts a bounded worker after server binding; it sends one fixed public greeting to each of Kilo and OVH (no credentials, no arbitrary prompts, no retries). Each provider has a persisted one-attempt-per-rolling-day startup budget in addition to its ordinary shared provider quota. It never enables ordinary chat routes, and is suppressed if prepaid is enabled. Results are printed as `FRH_PUBLIC_PROBE` JSON and exposed separately in authenticated `/v1/routes/status` as `startupPublicProbes`; they are not ordinary chat observations. Set the flag back to false after the evaluation. A quota skip or network failure is not live success. The default remains false.

### Public-only request isolation (required for Kilo, OVH, Groq and Cloudflare)

Kilo, OVH, Groq and Cloudflare are excluded from ordinary model lists and ordinary fallback traffic even when their account flags are enabled. An authenticated caller must explicitly add `X-Route-Hunter-Public-Only: 1` for each public/non-confidential request. This header forces free-only routing and enables configured public routes in the free/auto cascade; OVH remains explicit model-ID evaluation only. Direct selection without the header returns HTTP 403 before contacting the provider. A JSON field cannot set the policy. This is a caller attestation, not automatic detection or redaction; never set it globally on clients sending private code, personal data or secrets. `publicOnly` is exposed in authenticated route status. Existing live acceptance sends the header only with fixed synthetic greetings. No paid fallback in public mode.

### Independent anonymous Kilo opt-in and gateway acceptance

The pinned anonymous Kilo route can be enabled without a Kilo account-confirmation flag or global cloud flag: set `ROUTER_KILO_PUBLIC_PROMPTS_ONLY=true` and `ROUTER_KILO_ANONYMOUS_FREE=true`. The route sends no Kilo credential. Ordinary requests still cannot reach it; each authenticated request must carry `X-Route-Hunter-Public-Only: 1`. Never use that attestation with private code, personal data or secrets. Account-based Kilo still requires its provider and global cloud confirmations. For an explicit production-host end-to-end check, set `ROUTER_STARTUP_GATEWAY_ACCEPTANCE=true` for a deployment. The local HTTP ingress checks 401 without auth, 403 without public attestation, then two real Kilo completions with fixed public greetings and verifies the returned free route metadata. The existing master key stays in process and is sent only to loopback; redirects and ambient proxies are disabled. The attempt is persisted once per rolling day, and normal provider quota applies to both completions. No retries on failures, no prepaid fallback. Evidence is logged as `FRH_GATEWAY_ACCEPTANCE` and shown in authenticated route status. Disable the flag after the evaluation. This checks local ingress on the deployment host, not external TLS connectivity.

## 2.3 capability expansion

Z.ai and Typhoon route IDs remain in the compatibility catalog but are quarantined from dispatch: Z.ai's public pricing names free models while its documented chat endpoint's accepted-model list does not establish those exact IDs ([pricing](https://docs.z.ai/guides/overview/pricing), [chat API](https://docs.z.ai/api-reference/llm/chat-completion)); Typhoon's hosted API describes “light usage” without a durable numeric entitlement, and its terms restrict sensitive data and permit broad use of inputs ([rate limits](https://docs.opentyphoon.ai/en/rate-limits/), [terms](https://opentyphoon.ai/tac), [privacy](https://opentyphoon.ai/privacy)). Cerebras is also quarantined: its [pricing](https://inference-docs.cerebras.ai/support/pricing) describes a payment-method-backed, expiring promotional credit rather than a standing free tier. None of these route IDs is an automatic fallback.
- Optional local lightweight coder models: `ollama-coder-tiny` and `ollama-coder-light`, only when `ROUTER_OLLAMA_EXTRA_MODELS=true`. Install models in the local Ollama host. Never configure a paid/cloud Ollama backend.
- LiteLLM 1.113.7 optional overlay: `docker compose -f compose.yaml -f compose.litellm.yaml up -d`. Supply separate master keys. Only routes through Free Route Hunter, no direct provider models, no paid fallback. It does not forward the public-only opt-in by default; use the gateway directly for public-only providers. Local-only port 4000, offline metadata mode. Not deployed on the small Render instance.
- GPU host: `docker compose -f compose.yaml -f compose.gpu.yaml up -d` on an existing NVIDIA host with the NVIDIA Container Toolkit, then `docker compose -f compose.yaml -f compose.gpu.yaml exec ollama ollama pull qwen2.5-coder:0.5b` (also pull 1.5b/7b as needed). No GPU provisioning; hardware/electricity/hosting are not inherently free. Model inference does not incur API fees.
- Free cloud GPU batch: Kaggle supports quota-limited notebooks, not a guaranteed always-on inference service. Prepare a private batch with `python -m scripts.prepare_kaggle_gpu --owner YOUR_KAGGLE_OWNER --output ./gpu-bundle --prompts public-prompts.json --public-data-confirmed`; JSON contains one to four public strings. Review the bundle, use Kaggle free quota only; optional `--submit --confirm-free-quota` invokes the installed authenticated Kaggle CLI once. No account creation, tunneling, paid upgrades or retry. Check actual run output; GPU is not verified by preparing a bundle. Colab is interactive-only for free use; do not turn it into a remote worker.
- Local TTS: authenticated `/v1/tools/execute` with `{"tool":"tts_wav","arguments":{"text":"Hallo Welt","language":"de"}}` returns actual base64 WAV if eSpeak NG is installed. No external API or user text logging; length, voice, rate and concurrency bounded. Docker installs the binary. Install `requirements-mcp.txt` and run `python -m scripts.mcp_server` from repo root to expose the same local tools over real MCP stdio. This does not auto-install untrusted external MCP servers.
- OpenRouter model list already refreshes dynamically with a 15-minute TTL and zero-price filtering. Daily read-only catalog audit writes evidence in GitHub Actions; no automatic commit, price changes, paid routes or account actions. Failed audits remain failed.

The optional local-integration CI runs real LiteLLM HTTP inference through FRH to a downloaded small Ollama CPU model; it does not claim GPU verification. MCP consumers may receive either structuredContent or JSON text depending on negotiated protocol/version. The dev requirements include the v1 SDK; install eSpeak NG before running the full tests.

## 2.3.1 current-model and quota scheduling update

The current review adds Groq only for exact GPT OSS IDs under an explicit account-level Free-tier confirmation and public-only gate. Google's pricing page lists a zero-priced Free Tier, but its terms limit EEA API clients to Paid Services; those listings do not authorize an FRH route for this German deployment ([pricing](https://ai.google.dev/gemini-api/docs/pricing), [terms](https://ai.google.dev/gemini-api/terms), [data-use policy](https://ai.google.dev/gemini-api/docs/logs-policy)). Provider model IDs in the configuration are compatibility metadata, not a claim of availability or permission to dispatch.

Set `ROUTER_BALANCE_FREE_QUOTA=true` for optional quota-aware alias scheduling. Providers with exhausted rolling allowance or cooldown are filtered, and remaining free providers are ranked by remaining daily/minute quota fractions. Different provider groups are tried before additional models sharing a quota. Explicit route IDs, local-first ordering, atomic reservation, privacy policy and paid-stage restrictions are unchanged. This distributes available quota; it cannot increase upstream allowances or guarantee continuous inference.

### Production tool acceptance

`python -m scripts.verify_gateway --tools-only --require-tts` checks the authenticated gateway twice, including invalid/valid JSON, context chunking, a real non-silent WAV and catalog revision. To verify the deployed container without exposing its key, temporarily set `ROUTER_STARTUP_TOOL_ACCEPTANCE=true`. The startup diagnostic uses only loopback, disables ambient proxy and redirects, consumes no provider inference quota and persists a once-per-day attempt limit. Logs `FRH_TOOL_ACCEPTANCE` and authenticated `/v1/routes/status` report sanitized results, never audio or keys. `quotaBalancingEnabled` in route status distinguishes enabled scheduling from actual upstream availability. Disable the flag after verification. This test is not a GPU, external TLS or LLM-inference test.

## 2.3.2 local-only request isolation

For confidential source code, set `model: local` or send `X-Route-Hunter-Local-Only: 1` directly to the gateway. The header restricts `auto` and `free` to Ollama, rejects named cloud routes (including dynamic OpenRouter model IDs) before discovery/dispatch, and limits `/v1/models` to local entries without remote discovery. Malformed or repeated local headers and conflicting public-only headers fail closed. No paid fallback. Use a user-controlled Ollama host with cloud features disabled; a remote gateway still receives the request itself, so for sensitive work prefer self-hosting FRH as well. LiteLLM clients can choose the existing `local` alias (do not assume arbitrary client headers are forwarded). This is a dispatch restriction, not automatic detection of secrets or verification of a third-party Ollama installation.

Five optional local definitions: `ollama-qwen3-tiny` (qwen3:0.6b), `ollama-qwen3-light` (qwen3:1.7b), `ollama-qwen3-4b`, `ollama-gemma3-light` (gemma3:1b), `ollama-deepseek-light` (deepseek-r1:1.5b). Enable `ROUTER_OLLAMA_EXTRA_MODELS=true` only after pulling the models appropriate to your machine. Model definitions do not certify installed models or successful inference. See https://ollama.com/library/qwen3, https://ollama.com/library/gemma3 and https://ollama.com/library/deepseek-r1.

Provider review 2026-12-30: GitHub Models inference is retired (https://docs.github.com/en/github-models); Mistral Free mode does not include API usage (https://docs.mistral.ai/admin/billing-usage/usage-limits/); OpenCode free-tier chat models require OpenCode itself (https://opencode.ai/docs/console/models/). None is added as a free gateway route. Do not impersonate a client or bypass service restrictions.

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
- Scope: stage-1 cloud-free routes only. Local Ollama and prepaid routes stay outside the mesh. A public-only request must carry `X-Route-Hunter-Public-Only: 1`; OmniMesh scrubs untrusted route payloads but does not override provider quarantine, account gates or route eligibility.
- Credentials never reach the mesh: mesh routes carry no `api_key_env`, and the router injects provider keys inside its own transport.
- Bounds: `ROUTER_OMNIMESH_MAX_PARALLEL` (1-4, default 2), `ROUTER_OMNIMESH_MAX_FANOUT` (1-4, default 2), `ROUTER_OMNIMESH_CHUNK_CHARS` (200-2000, default 800), prompt at most 20,000 characters, at most three routes per bundle. A fan-out whose chunk count exceeds the limit is rejected with `413 mesh_fanout_too_large`; a local-only request is rejected with `403 mesh_local_scope_unsupported`.
- Default is off: without `ROUTER_OMNIMESH_ENABLED=true` the endpoint answers `403 mesh_disabled`. The villa tools token cannot execute mesh bundles. Mesh results are orchestration evidence only, not proof of live provider inference.

## Read-only multi-provider inventory (2027-01-02)

The metadata scanner is an independent operator process, not a route activator. It
supports public OpenRouter model metadata and private/local Ollama inventory, plus
fixed official authenticated model-list GET endpoints for Gemini, Groq, Cerebras,
SambaNova, Mistral and Hugging Face when explicitly enabled. **No prompts, completion
POSTs, cloud GPU calls, billing changes, credential writes or paid fallback.**

```sh
mkdir -p data
python -m scripts.provider_inventory --public-catalog --output data/provider-inventory.json
# Optional regular refresh (single operator process, 60–3600 s):
python -m scripts.provider_inventory --public-catalog --watch-seconds 300 --output data/provider-inventory.json
# Optional: add --account-metadata ONLY after reviewing and explicitly setting
# ROUTER_<PROVIDER>_METADATA_OPT_IN=true and ROUTER_<PROVIDER>_METADATA_TERMS_CONFIRMED=true.
```

Inject actual provider keys via environment variables or GitHub Actions Secrets in a
trusted server execution context. Nothing reads a `.env` file or a GitHub secret
value through GitHub APIs; `.env` stays gitignored. Google's `GEMINI_API_KEY` and
legacy `GOOGLE_API_KEY` are aliases; conflicting values fail closed. Placeholder
values are never transmitted. GitHub Models was fully retired on 2026-07-30
([official GitHub Docs](https://docs.github.com/en/github-models)); the scanner reports
`service_retired` and never reads or forwards `GITHUB_TOKEN` to inference providers.
Google's [Gemini API terms](https://ai.google.dev/gemini-api/terms) require Paid Services
when making API clients available in EEA/Switzerland/UK, and personal quotas are in
[AI Studio](https://ai.google.dev/gemini-api/docs/rate-limits). Do not enable this
German 0 EUR deployment on that basis. Hugging Face credits may become PAYG
([pricing](https://huggingface.co/docs/inference-providers/en/pricing)); model metadata
must not be used as evidence for free inference or quota. Other model-list responses
likewise cannot prove free-plan entitlement.

Official metadata references: [OpenRouter](https://openrouter.ai/docs/api_reference/models),
[Google](https://ai.google.dev/api/models), [Groq](https://console.groq.com/docs/models),
[Cerebras](https://inference-docs.cerebras.ai/api-reference/models/list-models),
[SambaNova](https://docs.sambanova.ai/docs/en/integrations/assemblyai),
[Mistral](https://docs.mistral.ai/api/endpoint/models),
[Hugging Face](https://huggingface.co/docs/inference-providers/en/providers),
[Ollama](https://docs.ollama.com/api/tags).

The public OpenRouter scanner retains only explicit `:free` IDs with zero for
**all** listed price components and text support; rolling aliases, contradictory
model IDs, malformed prices, and nonzero prices never become candidates. A successful
200 catalog is not verified inference. A local Ollama tag must have positive local
size and no cloud or remote host/model marker. Local electricity is not necessarily
free. Authenticated catalog GETs use no ambient proxy and never follow redirects.
HTTP 429 and 5xx back off for at least 60 seconds in this scanner process (respecting longer numeric/HTTP-date Retry-After); authentication failures cool down 15 minutes; no retries
or provider quota claims. `USE_MOCK_SERVICES=true` suppresses every network probe,
including local, and produces only disabled states. Unit tests use explicit fixtures
and never assert them as live health.

Set `ROUTER_PROVIDER_INVENTORY_PATH` to the operator-owned snapshot file for the
master-authenticated read-only `GET /v1/provider-inventory` endpoint. A bounded,
non-symlink snapshot is validated and projected; stale (>15 min), missing, or invalid
reports cannot be execution evidence. Each row gives `metadataState`,
`credentialState` (never the key), `models`, `executionEligible:false`,
`quotaVerified:false` and `freeAccountVerified:false`. Ollama's installed metadata
is distinct from actual local inference. `ROUTER_STRICT_FREE_ONLY=true` is the FRH configuration name; the user-facing
`STRICT_FREE_TIER_ONLY` is not a switch for the existing gateway. No route/auth/budget/quota policy is changed;
existing `GET /v1/routes/status` remains separate. GitHub Secrets may inject the named
variables in an authorized workflow; this change adds no workflows, secrets or
remote configuration. Do not enable inference until fresh account/Terms/privacy and
hard-zero-cost provider evidence is available and the actual inference gates pass.
