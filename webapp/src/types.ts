export type RouteStatus =
  | "unverified"
  | "unknown"
  | "healthy"
  | "quarantined"
  | "rate_limited"
  | "degraded"
  | "disabled";

export interface FrhRoute {
  id: string;
  name: string;
  provider: string;
  model: string;
  modality: string;
  task_profiles: string[];
  context_window: number;
  base_url_host: string;
  probe_path: string;
  requires_key: boolean;
  key_secret_name: string | null;
  tier: string;
  status: RouteStatus;
  last_status_code: number | null;
  cooldown_until: string | null;
  consecutive_failures: number;
  score: number;
  updated_at: string;
}

export interface ProbeResult {
  id: string;
  route_id: string;
  status_code: number | null;
  classification: RouteStatus | "error";
  latency_ms: number | null;
  error_kind: string | null;
  detail: string | null;
  checked_at: string;
}

export const TASK_PROFILES = [
  "coding",
  "reasoning",
  "fast-triage",
  "structured-json",
  "long-context",
] as const;

export type TaskProfile = (typeof TASK_PROFILES)[number];

export const STATUS_LABELS: Record<RouteStatus, string> = {
  unverified: "Unverifiziert",
  unknown: "Unbekannt",
  healthy: "Gesund",
  quarantined: "Quarantäne (401/403)",
  rate_limited: "Rate-Limited (429)",
  degraded: "Degraded (5xx/Timeout)",
  disabled: "Deaktiviert",
};

export const STATUS_COLORS: Record<RouteStatus, string> = {
  unverified: "bg-slate-500/15 text-slate-300 border-slate-500/30",
  unknown: "bg-slate-500/15 text-slate-300 border-slate-500/30",
  healthy: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  quarantined: "bg-rose-500/15 text-rose-300 border-rose-500/30",
  rate_limited: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  degraded: "bg-orange-500/15 text-orange-300 border-orange-500/30",
  disabled: "bg-zinc-500/15 text-zinc-400 border-zinc-500/30",
};
