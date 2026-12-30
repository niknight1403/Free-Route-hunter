import { createClient } from "@supabase/supabase-js";

const supabaseUrl = import.meta.env.VITE_SUPABASE_URL as string;
const supabaseAnonKey = import.meta.env.VITE_SUPABASE_ANON_KEY as string;

export const supabase = createClient(supabaseUrl, supabaseAnonKey);

type ProbeRunnerMode = "probe" | "seed" | "save-key" | "list-keys";

export async function callProbeRunner(mode: ProbeRunnerMode, body?: unknown) {
  const { data, error } = await supabase.auth.getSession();
  const accessToken = data.session?.access_token;
  if (error || !accessToken) throw new Error("Bitte zuerst anmelden.");

  const response = await fetch(`${supabaseUrl}/functions/v1/probe-runner?mode=${mode}`, {
    method: "POST",
    headers: {
      apikey: supabaseAnonKey,
      Authorization: `Bearer ${accessToken}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(body ?? {}),
  });
  const result = await response.json().catch(() => null) as { error?: unknown } | null;
  if (!response.ok) {
    const code = typeof result?.error === "string" ? result.error : "request_failed";
    throw new Error(`Probe-Runner: ${code} (${response.status})`);
  }
  return result;
}

export async function listVaultSecretNames(): Promise<string[]> {
  const result = await callProbeRunner("list-keys") as { secret_names?: unknown } | null;
  return Array.isArray(result?.secret_names)
    ? result.secret_names.filter((name): name is string => typeof name === "string")
    : [];
}
