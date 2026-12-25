import { createClient } from "@supabase/supabase-js";

const supabaseUrl = import.meta.env.VITE_SUPABASE_URL as string;
const supabaseAnonKey = import.meta.env.VITE_SUPABASE_ANON_KEY as string;

export const supabase = createClient(supabaseUrl, supabaseAnonKey);

export async function callProbeRunner(mode: "probe" | "seed" | "save-key", body?: unknown) {
  const res = await fetch(
    `${supabaseUrl}/functions/v1/probe-runner?mode=${mode}`,
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${supabaseAnonKey}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify(body ?? {}),
    }
  );
  if (!res.ok) {
    const text = await res.text();
    throw new Error(`Probe-Runner Fehler (${res.status}): ${text.slice(0, 200)}`);
  }
  return res.json();
}

export async function listVaultSecretNames(): Promise<string[]> {
  const res = await fetch(
    `${supabaseUrl}/functions/v1/probe-runner?mode=list-keys`,
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${supabaseAnonKey}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({}),
    }
  );
  if (!res.ok) return [];
  const data = await res.json();
  return Array.isArray(data.secret_names) ? data.secret_names : [];
}
