import { createClient } from "@supabase/supabase-js";
import { ALLOWED_SECRET_NAMES, resolveProbeTarget } from "./security.ts";
import { decryptKey, encryptKey, getVaultKeyMaterial } from "./vault.ts";

const corsHeaders = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
  "Access-Control-Allow-Headers":
    "Content-Type, Authorization, X-Client-Info, Apikey",
  "Cache-Control": "no-store",
};
const MAX_BODY_BYTES = 16 * 1024;
const MAX_PROVIDER_KEY_BYTES = 8 * 1024;
const MAX_ROUTES_PER_PROBE = 100;
const PROBE_INTERVAL_SECONDS = 60;
const VAULT_KEK_ENV = "FRH_VAULT_KEK";

type Classification =
  | "healthy"
  | "quarantined"
  | "rate_limited"
  | "degraded"
  | "unverified"
  | "error";

interface FrhRoute {
  id: string;
  owner_id: string;
  name: string;
  provider: string;
  model: string;
  base_url_host: string;
  probe_path: string;
  requires_key: boolean;
  key_secret_name: string | null;
  cooldown_until: string | null;
  status: string;
  updated_at: string | null;
  consecutive_failures: number;
}

interface ProbeResult {
  route_id: string;
  owner_id: string;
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

async function readJsonBody(
  req: Request,
): Promise<
  { ok: true; value: unknown } | { ok: false; status: number; error: string }
> {
  if (!req.body) return { ok: true, value: {} };
  const reader = req.body.getReader();
  const chunks: Uint8Array[] = [];
  let total = 0;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    total += value.byteLength;
    if (total > MAX_BODY_BYTES) {
      await reader.cancel();
      return { ok: false, status: 413, error: "request_too_large" };
    }
    chunks.push(value);
  }
  if (total === 0) return { ok: true, value: {} };
  const bytes = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  try {
    return { ok: true, value: JSON.parse(new TextDecoder().decode(bytes)) };
  } catch {
    return { ok: false, status: 400, error: "invalid_json" };
  }
}

function classify(
  status: number | null,
  errorKind: string | null,
): Classification {
  if (errorKind === "timeout" || errorKind === "network") return "degraded";
  if (status === null) return "error";
  if (status === 401 || status === 403) return "quarantined";
  if (status === 429) return "rate_limited";
  if (status >= 500) return "degraded";
  if (status >= 200 && status < 300) return "healthy";
  return "degraded";
}

async function probeRoute(
  route: FrhRoute,
  userKeys: Readonly<Record<string, string>>,
): Promise<ProbeResult> {
  const target = resolveProbeTarget(route);
  if (!target) {
    return {
      route_id: route.id,
      owner_id: route.owner_id,
      status_code: null,
      classification: "error",
      latency_ms: null,
      error_kind: "route_rejected",
      detail: "route_target_rejected",
    };
  }

  const secret = target.secretName ? userKeys[target.secretName] : undefined;
  if (target.secretName && !secret) {
    return {
      route_id: route.id,
      owner_id: route.owner_id,
      status_code: null,
      classification: "quarantined",
      latency_ms: null,
      error_kind: "missing_key",
      detail: "provider_key_missing",
    };
  }

  const url = new URL(target.path, `https://${target.host}`);
  const headers: Record<string, string> = { Accept: "application/json" };
  if (secret) headers.Authorization = `Bearer ${secret}`;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 8000);
  const started = Date.now();
  try {
    const response = await fetch(url, {
      method: "GET",
      headers,
      signal: controller.signal,
      redirect: "error",
    });
    try {
      await response.body?.cancel();
    } catch {
      // The response status alone is enough for a health result.
    }
    return {
      route_id: route.id,
      owner_id: route.owner_id,
      status_code: response.status,
      classification: classify(response.status, null),
      latency_ms: Date.now() - started,
      error_kind: null,
      detail: null,
    };
  } catch (error: unknown) {
    const timedOut = error instanceof DOMException &&
      error.name === "AbortError";
    return {
      route_id: route.id,
      owner_id: route.owner_id,
      status_code: null,
      classification: "degraded",
      latency_ms: Date.now() - started,
      error_kind: timedOut ? "timeout" : "network",
      detail: timedOut ? "probe_timeout" : "probe_network_error",
    };
  } finally {
    clearTimeout(timeout);
  }
}

function asObject(value: unknown): Record<string, unknown> | null {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    return null;
  }
  return value as Record<string, unknown>;
}

function failOnDatabaseError(error: unknown): boolean {
  return error !== null && error !== undefined;
}

Deno.serve(async (req: Request) => {
  if (req.method === "OPTIONS") {
    return new Response(null, { status: 204, headers: corsHeaders });
  }
  if (req.method !== "POST") return json({ error: "method_not_allowed" }, 405);

  try {
    const url = new URL(req.url);
    const mode = url.searchParams.get("mode") ?? "probe";
    if (!["probe", "seed", "list-keys", "save-key"].includes(mode)) {
      return json({ error: "unknown_mode" }, 400);
    }

    const supabaseUrl = Deno.env.get("SUPABASE_URL") ?? "";
    const anonKey = Deno.env.get("SUPABASE_ANON_KEY") ?? "";
    const serviceKey = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY") ?? "";
    if (!supabaseUrl || !anonKey || !serviceKey) {
      return json({ error: "service_not_configured" }, 503);
    }

    const bearer = req.headers.get("authorization")?.match(/^Bearer\s+(.+)$/i)
      ?.[1];
    if (!bearer) return json({ error: "unauthorized" }, 401);
    const authClient = createClient(supabaseUrl, anonKey, {
      auth: {
        autoRefreshToken: false,
        persistSession: false,
        detectSessionInUrl: false,
      },
    });
    const { data: authData, error: authError } = await authClient.auth.getUser(
      bearer,
    );
    if (authError || !authData.user) {
      return json({ error: "unauthorized" }, 401);
    }
    const ownerId = authData.user.id;

    const serviceClient = createClient(supabaseUrl, serviceKey, {
      auth: {
        autoRefreshToken: false,
        persistSession: false,
        detectSessionInUrl: false,
      },
    });
    const parsed = await readJsonBody(req);
    if (!parsed.ok) return json({ error: parsed.error }, parsed.status);
    const body = asObject(parsed.value);

    if (mode === "probe") {
      const kek = Deno.env.get(VAULT_KEK_ENV);
      try {
        getVaultKeyMaterial(kek);
      } catch {
        return json({ error: "vault_not_configured" }, 503);
      }

      const { data: slotClaimed, error: rateLimitError } = await serviceClient
        .rpc(
          "frh_claim_probe_slot",
          { p_user_id: ownerId, p_interval_seconds: PROBE_INTERVAL_SECONDS },
        );
      if (failOnDatabaseError(rateLimitError)) {
        return json({ error: "probe_unavailable" }, 503);
      }
      if (slotClaimed !== true) {
        return new Response(JSON.stringify({ error: "probe_rate_limited" }), {
          status: 429,
          headers: {
            ...corsHeaders,
            "Content-Type": "application/json",
            "Retry-After": "60",
          },
        });
      }

      const { data: routes, error: routeError } = await serviceClient
        .from("frh_routes")
        .select("*")
        .eq("owner_id", ownerId)
        .neq("status", "disabled")
        .limit(MAX_ROUTES_PER_PROBE);
      if (failOnDatabaseError(routeError)) {
        return json({ error: "db_read_failed" }, 503);
      }

      const { data: vaultRows, error: vaultError } = await serviceClient
        .from("frh_route_keys")
        .select("secret_name, key_ciphertext")
        .eq("owner_id", ownerId)
        .in("secret_name", ALLOWED_SECRET_NAMES);
      if (failOnDatabaseError(vaultError)) {
        return json({ error: "vault_read_failed" }, 503);
      }

      const userKeys: Record<string, string> = {};
      for (
        const row of (vaultRows ?? []) as {
          secret_name: string;
          key_ciphertext: string;
        }[]
      ) {
        if (!ALLOWED_SECRET_NAMES.includes(row.secret_name)) continue;
        const plain = await decryptKey(row.key_ciphertext, kek);
        if (plain) userKeys[row.secret_name] = plain;
      }

      const now = Date.now();
      const results: ProbeResult[] = [];
      for (const route of (routes ?? []) as FrhRoute[]) {
        if (
          route.cooldown_until && new Date(route.cooldown_until).getTime() > now
        ) continue;
        results.push(await probeRoute(route, userKeys));
      }

      if (results.length > 0) {
        const { error: insertError } = await serviceClient.from(
          "frh_probe_results",
        ).insert(results);
        if (failOnDatabaseError(insertError)) {
          return json({ error: "probe_write_failed" }, 503);
        }
      }

      for (const result of results) {
        const { data: current, error: currentError } = await serviceClient
          .from("frh_routes")
          .select("consecutive_failures")
          .eq("id", result.route_id)
          .eq("owner_id", ownerId)
          .maybeSingle();
        if (failOnDatabaseError(currentError) || !current) {
          return json({ error: "route_update_failed" }, 503);
        }
        const patch: Record<string, unknown> = {
          updated_at: new Date().toISOString(),
        };
        if (result.classification === "healthy") {
          patch.status = "healthy";
          patch.last_status_code = result.status_code;
          patch.consecutive_failures = 0;
          patch.cooldown_until = null;
        } else if (result.classification === "quarantined") {
          patch.status = "quarantined";
          patch.last_status_code = result.status_code;
          patch.consecutive_failures = 0;
          patch.cooldown_until = null;
        } else if (result.classification === "rate_limited") {
          patch.status = "rate_limited";
          patch.last_status_code = result.status_code;
          patch.consecutive_failures = 0;
          patch.cooldown_until = new Date(now + 60_000).toISOString();
        } else {
          const failures = (current.consecutive_failures ?? 0) + 1;
          patch.status = "degraded";
          patch.last_status_code = result.status_code;
          patch.consecutive_failures = failures;
          if (failures >= 3) {
            patch.cooldown_until = new Date(now + 5 * 60_000).toISOString();
          }
        }
        const { error: updateError } = await serviceClient
          .from("frh_routes")
          .update(patch)
          .eq("id", result.route_id)
          .eq("owner_id", ownerId);
        if (failOnDatabaseError(updateError)) {
          return json({ error: "route_update_failed" }, 503);
        }
      }

      const { data: allRoutes, error: allRoutesError } = await serviceClient
        .from("frh_routes")
        .select("*")
        .eq("owner_id", ownerId)
        .limit(MAX_ROUTES_PER_PROBE);
      if (failOnDatabaseError(allRoutesError)) {
        return json({ error: "db_read_failed" }, 503);
      }

      for (const route of (allRoutes ?? []) as FrhRoute[]) {
        const { count: total, error: totalError } = await serviceClient
          .from("frh_probe_results")
          .select("id", { count: "exact", head: true })
          .eq("owner_id", ownerId)
          .eq("route_id", route.id)
          .neq("classification", "error");
        const { count: healthy, error: healthyError } = await serviceClient
          .from("frh_probe_results")
          .select("id", { count: "exact", head: true })
          .eq("owner_id", ownerId)
          .eq("route_id", route.id)
          .eq("classification", "healthy");
        if (
          failOnDatabaseError(totalError) || failOnDatabaseError(healthyError)
        ) {
          return json({ error: "score_read_failed" }, 503);
        }
        const reliability = total && total > 0 ? (healthy ?? 0) / total : 0;
        const { data: lastProbe, error: lastProbeError } = await serviceClient
          .from("frh_probe_results")
          .select("latency_ms")
          .eq("owner_id", ownerId)
          .eq("route_id", route.id)
          .order("checked_at", { ascending: false })
          .limit(1)
          .maybeSingle();
        if (failOnDatabaseError(lastProbeError)) {
          return json({ error: "score_read_failed" }, 503);
        }
        const latency = lastProbe?.latency_ms ?? null;
        const latencyScore = latency === null
          ? 0
          : Math.max(0, 1 - latency / 5000);
        const recency = route.updated_at
          ? Math.max(
            0,
            1 - (now - new Date(route.updated_at).getTime()) / (6 * 3600_000),
          )
          : 0;
        const score = reliability * 0.6 + latencyScore * 0.25 + recency * 0.15;
        const { error: scoreError } = await serviceClient
          .from("frh_routes")
          .update({ score: Number(score.toFixed(3)) })
          .eq("id", route.id)
          .eq("owner_id", ownerId);
        if (failOnDatabaseError(scoreError)) {
          return json({ error: "score_write_failed" }, 503);
        }
      }

      return json({ ok: true, probed: results.length });
    }

    if (mode === "seed") {
      const seedRoutes = [
        {
          name: "openrouter-free",
          provider: "OpenRouter",
          model: "various :free",
          modality: "text",
          base_url_host: "openrouter.ai",
          probe_path: "/api/v1/models",
          requires_key: true,
          key_secret_name: "OPENROUTER_API_KEY",
          task_profiles: ["coding", "reasoning", "structured-json"],
          context_window: 128000,
        },
        {
          name: "groq",
          provider: "Groq",
          model: "llama-3.3-70b",
          modality: "text",
          base_url_host: "api.groq.com",
          probe_path: "/openai/v1/models",
          requires_key: true,
          key_secret_name: "GROQ_API_KEY",
          task_profiles: ["fast-triage", "coding", "structured-json"],
          context_window: 128000,
        },
        {
          name: "google-ai-studio",
          provider: "Google AI Studio",
          model: "gemini-flash",
          modality: "text",
          base_url_host: "generativelanguage.googleapis.com",
          probe_path: "/v1beta/models",
          requires_key: true,
          key_secret_name: "GOOGLE_AI_STUDIO_API_KEY",
          task_profiles: ["coding", "reasoning", "long-context"],
          context_window: 1000000,
        },
        {
          name: "nvidia-nim",
          provider: "NVIDIA NIM",
          model: "mixtral-8x7b",
          modality: "text",
          base_url_host: "integrate.api.nvidia.com",
          probe_path: "/v1/models",
          requires_key: true,
          key_secret_name: "NVIDIA_NIM_API_KEY",
          task_profiles: ["coding", "reasoning"],
          context_window: 32000,
        },
        {
          name: "sambanova",
          provider: "SambaNova",
          model: "llama-3.1-405b",
          modality: "text",
          base_url_host: "api.sambanova.ai",
          probe_path: "/v1/models",
          requires_key: true,
          key_secret_name: "SAMBANOVA_API_KEY",
          task_profiles: ["reasoning", "long-context"],
          context_window: 16000,
        },
        {
          name: "huggingface",
          provider: "Hugging Face",
          model: "inference-api",
          modality: "text",
          base_url_host: "huggingface.co",
          probe_path: "/api/models",
          requires_key: false,
          key_secret_name: null,
          task_profiles: ["coding", "reasoning"],
          context_window: 32000,
        },
        {
          name: "cerebras",
          provider: "Cerebras",
          model: "llama-3.3-70b",
          modality: "text",
          base_url_host: "api.cerebras.ai",
          probe_path: "/v1/models",
          requires_key: true,
          key_secret_name: "CEREBRAS_API_KEY",
          task_profiles: ["fast-triage", "coding", "structured-json"],
          context_window: 128000,
        },
        {
          name: "mistral",
          provider: "Mistral",
          model: "mistral-large-latest",
          modality: "text",
          base_url_host: "api.mistral.ai",
          probe_path: "/v1/models",
          requires_key: true,
          key_secret_name: "MISTRAL_API_KEY",
          task_profiles: ["coding", "reasoning", "structured-json"],
          context_window: 128000,
        },
        {
          name: "cohere",
          provider: "Cohere",
          model: "command-r-plus",
          modality: "text",
          base_url_host: "api.cohere.com",
          probe_path: "/v1/models",
          requires_key: true,
          key_secret_name: "COHERE_API_KEY",
          task_profiles: ["reasoning", "structured-json", "long-context"],
          context_window: 128000,
        },
        {
          name: "together",
          provider: "Together AI",
          model: "llama-3.3-70b",
          modality: "text",
          base_url_host: "api.together.xyz",
          probe_path: "/v1/models",
          requires_key: true,
          key_secret_name: "TOGETHER_API_KEY",
          task_profiles: ["coding", "reasoning"],
          context_window: 128000,
        },
      ];
      const rows = seedRoutes.map((route) => ({
        ...route,
        owner_id: ownerId,
        status: "unverified",
      }));
      const { error } = await serviceClient
        .from("frh_routes")
        .upsert(rows, { onConflict: "owner_id,name" });
      if (failOnDatabaseError(error)) {
        return json({ error: "seed_failed" }, 503);
      }
      return json({ ok: true, seeded: rows.length });
    }

    if (mode === "list-keys") {
      const { data, error } = await serviceClient
        .from("frh_route_keys")
        .select("secret_name")
        .eq("owner_id", ownerId)
        .in("secret_name", ALLOWED_SECRET_NAMES);
      if (failOnDatabaseError(error)) {
        return json({ error: "vault_read_failed" }, 503);
      }
      return json({
        ok: true,
        secret_names: ((data ?? []) as { secret_name: string }[]).map((row) =>
          row.secret_name
        ),
      });
    }

    if (mode === "save-key") {
      const secretName = body?.secret_name;
      const candidateKey = body?.api_key;
      if (
        typeof secretName !== "string" ||
        !ALLOWED_SECRET_NAMES.includes(secretName) ||
        typeof candidateKey !== "string"
      ) {
        return json({ error: "invalid_input" }, 400);
      }
      const apiKey = candidateKey.trim();
      const keyBytes = new TextEncoder().encode(apiKey).byteLength;
      if (keyBytes < 8 || keyBytes > MAX_PROVIDER_KEY_BYTES) {
        return json({ error: "invalid_input" }, 400);
      }
      const { data: route, error: routeError } = await serviceClient
        .from("frh_routes")
        .select("id")
        .eq("owner_id", ownerId)
        .eq("requires_key", true)
        .eq("key_secret_name", secretName)
        .limit(1)
        .maybeSingle();
      if (failOnDatabaseError(routeError)) {
        return json({ error: "route_check_failed" }, 503);
      }
      if (!route) return json({ error: "provider_key_not_allowed" }, 400);

      const kek = Deno.env.get(VAULT_KEK_ENV);
      try {
        getVaultKeyMaterial(kek);
      } catch {
        return json({ error: "vault_not_configured" }, 503);
      }
      const ciphertext = await encryptKey(apiKey, kek);
      const { error } = await serviceClient
        .from("frh_route_keys")
        .upsert(
          {
            owner_id: ownerId,
            secret_name: secretName,
            key_ciphertext: ciphertext,
          },
          { onConflict: "owner_id,secret_name" },
        );
      if (failOnDatabaseError(error)) {
        return json({ error: "vault_write_failed" }, 503);
      }
      return json({ ok: true, secret_name: secretName });
    }

    return json({ error: "unknown_mode" }, 400);
  } catch {
    return json({ error: "internal_error" }, 500);
  }
});
