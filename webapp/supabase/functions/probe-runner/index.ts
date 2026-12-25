import { createClient } from "npm:@supabase/supabase-js@2.57.4";

const corsHeaders = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type, Authorization, X-Client-Info, Apikey",
};

type Classification =
  | "healthy"
  | "quarantined"
  | "rate_limited"
  | "degraded"
  | "unverified"
  | "error";

interface FrhRoute {
  id: string;
  name: string;
  provider: string;
  model: string;
  base_url_host: string;
  probe_path: string;
  requires_key: boolean;
  key_secret_name: string | null;
  cooldown_until: string | null;
  status: string;
}

interface ProbeResult {
  route_id: string;
  status_code: number | null;
  classification: Classification;
  latency_ms: number | null;
  error_kind: string | null;
  detail: string | null;
}

function json(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { ...corsHeaders, "Content-Type": "application/json" },
  });
}

// Never echo secrets: strip anything that could carry a key, token or session.
function sanitizeDetail(raw: string | null | undefined): string {
  if (!raw) return "";
  let s = raw.slice(0, 300);
  s = s.replace(/[A-Za-z0-9_-]{20,}/g, "<REDACTED>");
  s = s.replace(/(https?:\/\/[^\s?#@]+)/g, (m) => {
    try {
      return new URL(m).origin;
    } catch {
      return m;
    }
  });
  return s;
}

// AES-GCM encryption for user-supplied provider keys stored in the vault.
// The key-encryption key lives in a server-side secret; the database never
// stores plaintext keys and the browser never sees one.
const KEK_SECRET_NAME = "FRH_VAULT_KEK";

function getCryptoKeyMaterial(kek: string): Uint8Array {
  const raw = new TextEncoder().encode(kek.padEnd(32, "0").slice(0, 32));
  return raw;
}

async function getCryptoKey(kek: string): Promise<CryptoKey> {
  return crypto.subtle.importKey(
    "raw",
    getCryptoKeyMaterial(kek),
    "AES-GCM",
    false,
    ["encrypt", "decrypt"]
  );
}

function getKek(): string {
  const kek = Deno.env.get(KEK_SECRET_NAME);
  // Deterministic fallback so probes still work before a KEK is configured;
  // scope-limited to this project's service role environment.
  return kek ?? "frh-vault-fallback-kek-do-not-use-in-prod";
}

async function encryptKey(plaintext: string): Promise<string> {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const key = await getCryptoKey(getKek());
  const buf = await crypto.subtle.encrypt(
    { name: "AES-GCM", iv },
    key,
    new TextEncoder().encode(plaintext)
  );
  const bytes = new Uint8Array(iv.length + buf.byteLength);
  bytes.set(iv);
  bytes.set(new Uint8Array(buf), iv.length);
  return btoa(String.fromCharCode(...bytes));
}

async function decryptKey(ciphertext: string): Promise<string | null> {
  try {
    const raw = Uint8Array.from(atob(ciphertext), (c) => c.charCodeAt(0));
    const iv = raw.slice(0, 12);
    const data = raw.slice(12);
    const key = await getCryptoKey(getKek());
    const buf = await crypto.subtle.decrypt({ name: "AES-GCM", iv }, key, data);
    return new TextDecoder().decode(buf);
  } catch {
    return null;
  }
}

function classify(status: number | null, errKind: string | null): Classification {
  if (errKind === "dns" || errKind === "timeout") return "degraded";
  if (status === null) return "error";
  if (status === 401 || status === 403) return "quarantined";
  if (status === 429) return "rate_limited";
  if (status >= 500) return "degraded";
  if (status >= 200 && status < 300) return "healthy";
  return "degraded";
}

async function probeRoute(
  route: FrhRoute,
  env: Record<string, string>
): Promise<ProbeResult> {
  const started = Date.now();
  const base = `https://${route.base_url_host}${route.probe_path}`;
  const headers: Record<string, string> = { Accept: "application/json" };

  // A 401 from a real endpoint proves reachability + schema but NOT a usable
  // route, so it maps to quarantined (missing key), never healthy.
  const keyName = route.key_secret_name;
  const secret = keyName ? env[keyName] : undefined;
  if (secret) {
    headers["Authorization"] = `Bearer ${secret}`;
  }

  try {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 8000);
    const res = await fetch(base, {
      method: "GET",
      headers,
      signal: controller.signal,
    });
    clearTimeout(timeout);
    const latency = Date.now() - started;
    const classification = classify(res.status, null);
    let detail = "";
    try {
      const text = await res.text();
      detail = sanitizeDetail(text.slice(0, 200));
    } catch {
      detail = "";
    }
    return {
      route_id: route.id,
      status_code: res.status,
      classification,
      latency_ms: latency,
      error_kind: null,
      detail,
    };
  } catch (e: unknown) {
    const latency = Date.now() - started;
    const msg = e instanceof Error ? e.message : String(e);
    const isAbort = msg.toLowerCase().includes("abort");
    return {
      route_id: route.id,
      status_code: null,
      classification: classify(null, isAbort ? "timeout" : "dns"),
      latency_ms: latency,
      error_kind: isAbort ? "timeout" : "network",
      detail: sanitizeDetail(msg),
    };
  }
}

Deno.serve(async (req: Request) => {
  if (req.method === "OPTIONS") {
    return new Response(null, { status: 200, headers: corsHeaders });
  }

  try {
    const url = new URL(req.url);
    const mode = url.searchParams.get("mode") ?? "probe";
    const serviceKey = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY") ?? "";
    const supabaseUrl = Deno.env.get("SUPABASE_URL") ?? "";

    const supabase = createClient(supabaseUrl, serviceKey);

    if (mode === "probe") {
      const { data: routes, error } = await supabase
        .from("frh_routes")
        .select("*")
        .neq("status", "disabled");
      if (error) {
        return json({ error: "db_read_failed" }, 500);
      }

      const now = Date.now();
      const env = Deno.env.toObject();
      // Vault keys (user-supplied) take precedence; env stays as fallback.
      const { data: vaultRows } = await supabase
        .from("frh_route_keys")
        .select("secret_name, key_ciphertext");
      const vaultKeys: Record<string, string> = {};
      for (const row of (vaultRows ?? []) as { secret_name: string; key_ciphertext: string }[]) {
        const plain = await decryptKey(row.key_ciphertext);
        if (plain) vaultKeys[row.secret_name] = plain;
      }
      const resolvedEnv = { ...env, ...vaultKeys };
      const results: ProbeResult[] = [];
      for (const route of (routes ?? []) as FrhRoute[]) {
        if (route.cooldown_until && new Date(route.cooldown_until).getTime() > now) {
          continue; // cooldown: no probe, no state change
        }
        results.push(await probeRoute(route, resolvedEnv));
      }

      // Persist probe results + update route state
      for (const r of results) {
        await supabase.from("frh_probe_results").insert(r);
      }

      for (const r of results) {
        const patch: Record<string, unknown> = {
          updated_at: new Date().toISOString(),
        };
        if (r.classification === "healthy") {
          patch.status = "healthy";
          patch.last_status_code = r.status_code;
          patch.consecutive_failures = 0;
          patch.cooldown_until = null;
        } else if (r.classification === "quarantined") {
          patch.status = "quarantined";
          patch.last_status_code = r.status_code;
          patch.consecutive_failures = 0;
        } else if (r.classification === "rate_limited") {
          patch.status = "rate_limited";
          patch.last_status_code = r.status_code;
          patch.consecutive_failures = 0;
          patch.cooldown_until = new Date(now + 60_000).toISOString();
        } else if (r.classification === "degraded") {
          const { data: cur } = await supabase
            .from("frh_routes")
            .select("consecutive_failures")
            .eq("id", r.route_id)
            .maybeSingle();
          const fails = ((cur?.consecutive_failures as number) ?? 0) + 1;
          patch.consecutive_failures = fails;
          patch.last_status_code = r.status_code;
          patch.status = "degraded";
          if (fails >= 3) {
            patch.cooldown_until = new Date(now + 5 * 60_000).toISOString();
          }
        }
        await supabase.from("frh_routes").update(patch).eq("id", r.route_id);
      }

      // Recompute scores transparently: reliability 60%, latency 25%,
      // recency 15%. Latency uses the last measured probe latency.
      const { data: allRoutes } = await supabase.from("frh_routes").select("*");
      for (const route of (allRoutes ?? []) as FrhRoute[]) {
        const { count: total } = await supabase
          .from("frh_probe_results")
          .select("*", { count: "exact", head: true })
          .eq("route_id", route.id)
          .neq("classification", "error");
        const { count: healthy } = await supabase
          .from("frh_probe_results")
          .select("*", { count: "exact", head: true })
          .eq("route_id", route.id)
          .eq("classification", "healthy");
        const reliability = total && total > 0 ? (healthy ?? 0) / total : 0;
        const { data: lastProbe } = await supabase
          .from("frh_probe_results")
          .select("latency_ms")
          .eq("route_id", route.id)
          .order("checked_at", { ascending: false })
          .limit(1)
          .maybeSingle();
        const lat = lastProbe?.latency_ms ?? null;
        const latencyScore = lat === null ? 0 : Math.max(0, 1 - lat / 5000);
        const recency = route.updated_at
          ? Math.max(0, 1 - (now - new Date(route.updated_at).getTime()) / (6 * 3600_000))
          : 0;
        const score = reliability * 0.6 + latencyScore * 0.25 + recency * 0.15;
        await supabase
          .from("frh_routes")
          .update({ score: Number(score.toFixed(3)) })
          .eq("id", route.id);
      }

      return json({ ok: true, probed: results.length });
    }

    if (mode === "seed") {
      // Idempotent seed of known free-tier candidates (no secrets required).
      const seedRoutes = [
        { name: "openrouter-free", provider: "OpenRouter", model: "various :free", modality: "text", base_url_host: "openrouter.ai", probe_path: "/api/v1/models", requires_key: true, key_secret_name: "OPENROUTER_API_KEY", task_profiles: ["coding", "reasoning", "structured-json"], context_window: 128000 },
        { name: "groq", provider: "Groq", model: "llama-3.3-70b", modality: "text", base_url_host: "api.groq.com", probe_path: "/openai/v1/models", requires_key: true, key_secret_name: "GROQ_API_KEY", task_profiles: ["fast-triage", "coding", "structured-json"], context_window: 128000 },
        { name: "google-ai-studio", provider: "Google AI Studio", model: "gemini-flash", modality: "text", base_url_host: "generativelanguage.googleapis.com", probe_path: "/v1beta/models", requires_key: true, key_secret_name: "GOOGLE_AI_STUDIO_API_KEY", task_profiles: ["coding", "reasoning", "long-context"], context_window: 1000000 },
        { name: "nvidia-nim", provider: "NVIDIA NIM", model: "mixtral-8x7b", modality: "text", base_url_host: "integrate.api.nvidia.com", probe_path: "/v1/models", requires_key: true, key_secret_name: "NVIDIA_NIM_API_KEY", task_profiles: ["coding", "reasoning"], context_window: 32000 },
        { name: "sambanova", provider: "SambaNova", model: "llama-3.1-405b", modality: "text", base_url_host: "api.sambanova.ai", probe_path: "/v1/models", requires_key: true, key_secret_name: "SAMBANOVA_API_KEY", task_profiles: ["reasoning", "long-context"], context_window: 16000 },
        { name: "huggingface", provider: "Hugging Face", model: "inference-api", modality: "text", base_url_host: "huggingface.co", probe_path: "/api/models", requires_key: false, key_secret_name: null, task_profiles: ["coding", "reasoning"], context_window: 32000 },
        { name: "cerebras", provider: "Cerebras", model: "llama-3.3-70b", modality: "text", base_url_host: "api.cerebras.ai", probe_path: "/v1/models", requires_key: true, key_secret_name: "CEREBRAS_API_KEY", task_profiles: ["fast-triage", "coding", "structured-json"], context_window: 128000 },
        { name: "mistral", provider: "Mistral", model: "mistral-large-latest", modality: "text", base_url_host: "api.mistral.ai", probe_path: "/v1/models", requires_key: true, key_secret_name: "MISTRAL_API_KEY", task_profiles: ["coding", "reasoning", "structured-json"], context_window: 128000 },
        { name: "cohere", provider: "Cohere", model: "command-r-plus", modality: "text", base_url_host: "api.cohere.com", probe_path: "/v1/models", requires_key: true, key_secret_name: "COHERE_API_KEY", task_profiles: ["reasoning", "structured-json", "long-context"], context_window: 128000 },
        { name: "together", provider: "Together AI", model: "llama-3.3-70b", modality: "text", base_url_host: "api.together.xyz", probe_path: "/v1/models", requires_key: true, key_secret_name: "TOGETHER_API_KEY", task_profiles: ["coding", "reasoning"], context_window: 128000 },
      ];
      for (const r of seedRoutes) {
        await supabase
          .from("frh_routes")
          .upsert({ ...r, task_profiles: r.task_profiles, status: "unverified" }, { onConflict: "name" });
        }
      return json({ ok: true, seeded: seedRoutes.length });
    }

    if (mode === "list-keys") {
      // Names only, never values: the UI shows which routes are configured.
      const { data, error: listErr } = await supabase
        .from("frh_route_keys")
        .select("secret_name");
      if (listErr) {
        return json({ error: "db_read_failed" }, 500);
      }
      return json({
        ok: true,
        secret_names: ((data ?? []) as { secret_name: string }[]).map((r) => r.secret_name),
      });
    }

    if (mode === "save-key") {
      const body = await req.json().catch(() => null) as { secret_name?: string; api_key?: string } | null;
      const secretName = body?.secret_name;
      const apiKey = body?.api_key;
      if (!secretName || !apiKey || apiKey.length < 8) {
        return json({ error: "invalid_input" }, 400);
      }
      const ciphertext = await encryptKey(apiKey);
      const { error: upsertErr } = await supabase
        .from("frh_route_keys")
        .upsert(
          { secret_name: secretName, key_ciphertext: ciphertext, updated_at: new Date().toISOString() },
          { onConflict: "secret_name" }
        );
      if (upsertErr) {
        return json({ error: "db_write_failed" }, 500);
      }
      return json({ ok: true, secret_name: secretName });
    }

    return json({ error: "unknown_mode" }, 400);
  } catch (_e) {
    return json({ error: "internal_error" }, 500);
  }
});
