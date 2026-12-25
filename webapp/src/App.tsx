import { useEffect, useMemo, useState } from "react";
import {
  Activity,
  AlertTriangle,
  ArrowDown,
  CheckCircle2,
  Clock,
  KeyRound,
  Layers,
  RefreshCw,
  ShieldOff,
  Timer,
  X,
  Zap,
} from "lucide-react";
import { supabase, callProbeRunner, listVaultSecretNames } from "@/lib/supabase";
import {
  type FrhRoute,
  type ProbeResult,
  type RouteStatus,
  type TaskProfile,
  TASK_PROFILES,
  STATUS_COLORS,
  STATUS_LABELS,
} from "@/types";

function StatusBadge({ status }: { status: RouteStatus }) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs font-medium ${STATUS_COLORS[status]}`}
    >
      {status === "healthy" && <CheckCircle2 className="h-3 w-3" />}
      {status === "quarantined" && <ShieldOff className="h-3 w-3" />}
      {(status === "rate_limited" || status === "degraded") && (
        <AlertTriangle className="h-3 w-3" />
      )}
      {(status === "unverified" || status === "unknown") && (
        <Clock className="h-3 w-3" />
      )}
      {STATUS_LABELS[status]}
    </span>
  );
}

function isCoolingDown(route: FrhRoute): boolean {
  return !!route.cooldown_until && new Date(route.cooldown_until).getTime() > Date.now();
}

function cascadeFor(
  routes: FrhRoute[],
  profile: TaskProfile,
  taskContextTokens: number
): { primary: FrhRoute | null; fallbacks: FrhRoute[]; exhausted: boolean; reason: string } {
  const eligible = routes
    .filter(
      (r) =>
        r.task_profiles.includes(profile) &&
        r.status !== "disabled" &&
        !isCoolingDown(r)
    )
    // Context fit: a route whose window cannot hold the task context is
    // deprioritized (locked per task-type, not globally killed).
    .map((r) => ({
      route: r,
      contextFit: r.context_window >= taskContextTokens ? 1 : r.context_window / taskContextTokens,
    }))
    .sort(
      (a, b) =>
        (b.route.score * 0.7 + b.contextFit * 0.3) -
        (a.route.score * 0.7 + a.contextFit * 0.3)
    );
  const primary = eligible[0]?.route ?? null;
  const fallbacks = eligible.slice(1, 3).map((e) => e.route);
  return { primary, fallbacks, exhausted: eligible.length === 0, reason: "" };
}

function KeyDialog({
  route,
  onClose,
  onSaved,
}: {
  route: FrhRoute | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [apiKey, setApiKey] = useState("");
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  if (!route) return null;
  const secretName = route.key_secret_name ?? `${route.name.toUpperCase()}_API_KEY`;

  const save = async () => {
    setSaving(true);
    setErr(null);
    try {
      await callProbeRunner("save-key", { secret_name: secretName, api_key: apiKey });
      onSaved();
      onClose();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Speichern fehlgeschlagen");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
      <div className="w-full max-w-md rounded-xl border border-zinc-800 bg-zinc-900 p-6">
        <div className="flex items-start justify-between mb-4">
          <div className="flex items-center gap-3">
            <div className="h-9 w-9 rounded-lg bg-amber-500/15 border border-amber-500/30 flex items-center justify-center">
              <KeyRound className="h-4 w-4 text-amber-400" />
            </div>
            <div>
              <h3 className="font-semibold">Key hinterlegen: {route.provider}</h3>
              <p className="text-xs text-zinc-500">Wird verschlüsselt serverseitig gespeichert, nie im Klartext angezeigt.</p>
            </div>
          </div>
          <button onClick={onClose} className="text-zinc-500 hover:text-zinc-300">
            <X className="h-4 w-4" />
          </button>
        </div>
        <label className="text-xs text-zinc-400 block mb-1.5">API-Key für {secretName}</label>
        <input
          type="password"
          value={apiKey}
          onChange={(e) => setApiKey(e.target.value)}
          placeholder="Key wird maskiert · <REDACTED>"
          className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-600/50"
        />
        {err && <p className="text-xs text-rose-400 mt-2">{err}</p>}
        <div className="flex justify-end gap-2 mt-4">
          <button onClick={onClose} className="rounded-lg px-3 py-2 text-sm text-zinc-400 hover:text-zinc-200">
            Abbrechen
          </button>
          <button
            onClick={save}
            disabled={saving || apiKey.length < 8}
            className="rounded-lg bg-emerald-600 hover:bg-emerald-500 px-4 py-2 text-sm font-medium disabled:opacity-50"
          >
            {saving ? "Speichern…" : "Speichern & neu prüfen"}
          </button>
        </div>
      </div>
    </div>
  );
}

export default function App() {
  const [routes, setRoutes] = useState<FrhRoute[]>([]);
  const [probes, setProbes] = useState<ProbeResult[]>([]);
  const [loading, setLoading] = useState(true);
  const [probing, setProbing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedProfile, setSelectedProfile] = useState<TaskProfile>("coding");
  const [lastRun, setLastRun] = useState<string | null>(null);
  const [configuredSecrets, setConfiguredSecrets] = useState<string[]>([]);
  const [keyDialogRoute, setKeyDialogRoute] = useState<FrhRoute | null>(null);
  const [taskContextTokens, setTaskContextTokens] = useState(32000);

  const loadData = async () => {
    const [{ data: routeData, error: routeErr }, { data: probeData, error: probeErr }] =
      await Promise.all([
        supabase.from("frh_routes").select("*").order("score", { ascending: false }),
        supabase
          .from("frh_probe_results")
          .select("*")
          .order("checked_at", { ascending: false })
          .limit(100),
      ]);
    if (routeErr || probeErr) {
      setError(routeErr?.message ?? probeErr?.message ?? "Ladefehler");
      return;
    }
    setRoutes((routeData ?? []) as FrhRoute[]);
    setProbes((probeData ?? []) as ProbeResult[]);
    setError(null);
    listVaultSecretNames().then(setConfiguredSecrets).catch(() => setConfiguredSecrets([]));
  };

  useEffect(() => {
    loadData().finally(() => setLoading(false));
  }, []);

  const runSeed = async () => {
    setProbing(true);
    setError(null);
    try {
      await callProbeRunner("seed");
      await callProbeRunner("probe");
      setLastRun(new Date().toLocaleTimeString("de-DE"));
      await loadData();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unbekannter Fehler");
    } finally {
      setProbing(false);
    }
  };

  const runProbe = async () => {
    setProbing(true);
    setError(null);
    try {
      await callProbeRunner("probe");
      setLastRun(new Date().toLocaleTimeString("de-DE"));
      await loadData();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unbekannter Fehler");
    } finally {
      setProbing(false);
    }
  };

  const cascade = useMemo(
    () => cascadeFor(routes, selectedProfile, taskContextTokens),
    [routes, selectedProfile, taskContextTokens]
  );

  const lastProbeByRoute = useMemo(() => {
    const map = new Map<string, ProbeResult>();
    for (const p of probes) {
      if (!map.has(p.route_id)) map.set(p.route_id, p);
    }
    return map;
  }, [probes]);

  const healthyCount = routes.filter((r) => r.status === "healthy").length;
  const problemCount = routes.filter(
    (r) => r.status === "quarantined" || r.status === "rate_limited" || r.status === "degraded"
  ).length;

  if (loading) {
    return (
      <div className="min-h-screen bg-zinc-950 text-zinc-100 flex items-center justify-center">
        <RefreshCw className="h-6 w-6 animate-spin text-zinc-500" />
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-zinc-950 text-zinc-100">
      <header className="border-b border-zinc-800 bg-zinc-900/60 backdrop-blur sticky top-0 z-10">
        <div className="max-w-6xl mx-auto px-6 py-5 flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="h-10 w-10 rounded-lg bg-emerald-500/15 border border-emerald-500/30 flex items-center justify-center">
              <Activity className="h-5 w-5 text-emerald-400" />
            </div>
            <div>
              <h1 className="text-lg font-semibold tracking-tight">Free-Route-hunter</h1>
              <p className="text-xs text-zinc-500">
                Route-Discovery, Health-Probes &amp; Failover-Kaskaden
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            {lastRun && (
              <span className="text-xs text-zinc-500 mr-2">
                Letzter Lauf: {lastRun}
              </span>
            )}
            {routes.length === 0 && (
              <button
                onClick={runSeed}
                disabled={probing}
                className="inline-flex items-center gap-2 rounded-lg bg-zinc-800 hover:bg-zinc-700 px-4 py-2 text-sm font-medium transition-colors disabled:opacity-50"
              >
                <Layers className="h-4 w-4" />
                Katalog laden
              </button>
            )}
            {routes.length > 0 && (
              <button
                onClick={runProbe}
                disabled={probing}
                className="inline-flex items-center gap-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 px-4 py-2 text-sm font-medium transition-colors disabled:opacity-50"
              >
                <RefreshCw className={`h-4 w-4 ${probing ? "animate-spin" : ""}`} />
                {probing ? "Probe läuft…" : "Health-Check starten"}
              </button>
            )}
          </div>
        </div>
      </header>

      <main className="max-w-6xl mx-auto px-6 py-8 space-y-8">
        {error && (
          <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-300">
            {error}
          </div>
        )}

        {routes.length === 0 ? (
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-10 text-center">
            <Layers className="h-10 w-10 text-zinc-600 mx-auto mb-4" />
            <h2 className="text-lg font-semibold mb-2">Noch keine Routen</h2>
            <p className="text-sm text-zinc-400 max-w-md mx-auto">
              Lade den Katalog bekannter Free-Tier-Anbieter (OpenRouter, Groq, Google AI
              Studio, NVIDIA NIM, SambaNova, Hugging Face) und starte anschließend einen
              echten Health-Check. Ohne hinterlegten Provider-Key bleibt eine Route
              ehrlich „quarantined" – es gibt keine simulierten Status.
            </p>
          </div>
        ) : (
          <>
            {/* Summary */}
            <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
              {[
                { label: "Routen gesamt", value: routes.length, icon: Layers },
                { label: "Verifiziert gesund", value: healthyCount, icon: CheckCircle2 },
                { label: "Probleme", value: problemCount, icon: AlertTriangle },
                {
                  label: "Letzte Latenz",
                  value:
                    probes.find((p) => p.latency_ms)?.latency_ms != null
                      ? `${probes.find((p) => p.latency_ms)!.latency_ms} ms`
                      : "–",
                  icon: Timer,
                },
              ].map(({ label, value, icon: Icon }) => (
                <div
                  key={label}
                  className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-4"
                >
                  <div className="flex items-center gap-2 text-xs text-zinc-500 mb-1">
                    <Icon className="h-3.5 w-3.5" />
                    {label}
                  </div>
                  <div className="text-2xl font-semibold tabular-nums">{value}</div>
                </div>
              ))}
            </div>

            {/* Cascade plan */}
            <section className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-6">
              <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
                <h2 className="text-sm font-semibold text-zinc-300 flex items-center gap-2">
                  <Zap className="h-4 w-4 text-emerald-400" />
                  Kaskaden-Plan (Task-aware)
                </h2>
                <div className="flex flex-wrap items-center gap-1.5">
                  {TASK_PROFILES.map((p) => (
                    <button
                      key={p}
                      onClick={() => setSelectedProfile(p)}
                      className={`rounded-md px-3 py-1 text-xs font-medium transition-colors ${
                        selectedProfile === p
                          ? "bg-emerald-600 text-white"
                          : "bg-zinc-800 text-zinc-400 hover:bg-zinc-700 hover:text-zinc-200"
                      }`}
                    >
                      {p}
                    </button>
                  ))}
                  <select
                    value={taskContextTokens}
                    onChange={(e) => setTaskContextTokens(Number(e.target.value))}
                    className="rounded-md bg-zinc-800 border border-zinc-700 px-2 py-1 text-xs text-zinc-300 ml-2"
                  >
                    <option value={8000}>Kontext ~8k</option>
                    <option value={32000}>Kontext ~32k</option>
                    <option value={128000}>Kontext ~128k</option>
                    <option value={1000000}>Kontext ~1M</option>
                  </select>
                </div>
              </div>
              {cascade.exhausted ? (
                <div className="text-sm text-rose-300 border border-rose-500/30 bg-rose-500/10 rounded-lg px-4 py-3">
                  <strong>exhausted:</strong> Keine verfügbare Route für Profil „
                  {selectedProfile}". Alle Slots sind gesperrt oder im Cooldown.
                </div>
              ) : (
                <div className="space-y-2">
                  {[
                    { role: "Primary", route: cascade.primary },
                    { role: "Fallback 1", route: cascade.fallbacks[0] ?? null },
                    { role: "Fallback 2", route: cascade.fallbacks[1] ?? null },
                  ].map(({ role, route }) =>
                    route ? (
                      <div
                        key={`${role}-${route.id}`}
                        className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-zinc-800 bg-zinc-950/60 px-4 py-3"
                      >
                        <div className="flex items-center gap-3">
                          <span className="text-xs font-medium text-zinc-500 w-20">
                            {role}
                          </span>
                          <span className="text-sm font-medium">{route.provider}</span>
                          <span className="text-xs text-zinc-500">{route.model}</span>
                        </div>
                        <div className="flex items-center gap-3">
                          <span className="text-xs text-zinc-500 tabular-nums">
                            Score {route.score.toFixed(3)}
                          </span>
                          <StatusBadge status={route.status} />
                        </div>
                      </div>
                    ) : (
                      <div
                        key={role}
                        className="flex items-center gap-3 rounded-lg border border-dashed border-zinc-800 px-4 py-3 text-sm text-zinc-600"
                      >
                        <ArrowDown className="h-3.5 w-3.5" />
                        {role}: kein weiterer Slot verfügbar
                      </div>
                    )
                  )}
                  <p className="text-xs text-zinc-500 pt-2">
                    Abbruchbedingung: Der Lauf gilt als <code>exhausted</code>, wenn
                    Primary und beide Fallbacks fehlschlagen oder im Cooldown sind.
                    429-Routen weichen sofort aus, 401/403-Routen bleiben in Quarantäne
                    bis ein Key hinterlegt ist.
                  </p>
                </div>
              )}
            </section>

            {/* Route matrix */}
            <section className="rounded-xl border border-zinc-800 bg-zinc-900/50 overflow-hidden">
              <div className="px-6 py-4 border-b border-zinc-800">
                <h2 className="text-sm font-semibold text-zinc-300">Route-Matrix</h2>
                <p className="text-xs text-zinc-500 mt-0.5">
                  Status entsteht ausschließlich durch echte Probes – nie durch Annahme.
                </p>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="text-left text-xs text-zinc-500 border-b border-zinc-800">
                      <th className="px-6 py-3 font-medium">Route</th>
                      <th className="px-4 py-3 font-medium">Task-Profile</th>
                      <th className="px-4 py-3 font-medium">Kontext</th>
                      <th className="px-4 py-3 font-medium">Status</th>
                      <th className="px-4 py-3 font-medium">HTTP</th>
                      <th className="px-4 py-3 font-medium">Latenz</th>
                      <th className="px-4 py-3 font-medium">Score</th>
                      <th className="px-6 py-3 font-medium">Grund</th>
                    </tr>
                  </thead>
                  <tbody>
                    {routes.map((r) => {
                      const last = lastProbeByRoute.get(r.id);
                      return (
                        <tr
                          key={r.id}
                          className="border-b border-zinc-800/50 last:border-0 hover:bg-zinc-900/60 transition-colors"
                        >
                          <td className="px-6 py-3">
                            <div className="flex items-center gap-2">
                              <div>
                                <div className="font-medium">{r.provider}</div>
                                <div className="text-xs text-zinc-500">{r.name}</div>
                              </div>
                              {r.key_secret_name && (
                                <button
                                  onClick={() => setKeyDialogRoute(r)}
                                  title={configuredSecrets.includes(r.key_secret_name!) ? "Key konfiguriert – klicken zum Ersetzen" : "Kein Key – klicken zum Hinterlegen"}
                                  className={`rounded p-1 transition-colors ${
                                    configuredSecrets.includes(r.key_secret_name!)
                                      ? "text-emerald-400 hover:bg-emerald-500/10"
                                      : "text-amber-500 hover:bg-amber-500/10"
                                  }`}
                                >
                                  <KeyRound className="h-3.5 w-3.5" />
                                </button>
                              )}
                            </div>
                          </td>
                          <td className="px-4 py-3">
                            <div className="flex flex-wrap gap-1">
                              {r.task_profiles.map((p) => (
                                <span
                                  key={p}
                                  className="rounded bg-zinc-800 px-1.5 py-0.5 text-[10px] text-zinc-400"
                                >
                                  {p}
                                </span>
                              ))}
                            </div>
                          </td>
                          <td className="px-4 py-3 tabular-nums text-zinc-400">
                            {r.context_window >= 1000
                              ? `${Math.round(r.context_window / 1000)}k`
                              : r.context_window}
                          </td>
                          <td className="px-4 py-3">
                            <StatusBadge status={r.status} />
                            {isCoolingDown(r) && (
                              <div className="text-[10px] text-amber-400 mt-1">
                                Cooldown bis {" "}
                                {new Date(r.cooldown_until!).toLocaleTimeString("de-DE")}
                              </div>
                            )}
                          </td>
                          <td className="px-4 py-3 tabular-nums text-zinc-400">
                            {r.last_status_code ?? "–"}
                          </td>
                          <td className="px-4 py-3 tabular-nums text-zinc-400">
                            {last?.latency_ms != null ? `${last.latency_ms} ms` : "–"}
                          </td>
                          <td className="px-4 py-3 tabular-nums">
                            {r.score.toFixed(3)}
                          </td>
                          <td className="px-6 py-3 text-xs text-zinc-500 max-w-[220px]">
                            {r.status === "quarantined"
                              ? "Kein Key hinterlegt – Route nutzbar erst nach Secret-Konfiguration"
                              : last?.detail
                                ? last.detail
                                : r.status === "unverified"
                                  ? "Noch kein Probe gelaufen"
                                  : "–"}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>

            {/* Probe log */}
            <section className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-6">
              <h2 className="text-sm font-semibold text-zinc-300 mb-3">
                Probe-Verlauf (letzte 100)
              </h2>
              {probes.length === 0 ? (
                <p className="text-sm text-zinc-500">Noch keine Probes.</p>
              ) : (
                <div className="space-y-1.5 max-h-72 overflow-y-auto">
                  {probes.map((p) => {
                    const route = routes.find((r) => r.id === p.route_id);
                    return (
                      <div
                        key={p.id}
                        className="flex flex-wrap items-center gap-2 text-xs text-zinc-400"
                      >
                        <span className="text-zinc-600 tabular-nums">
                          {new Date(p.checked_at).toLocaleTimeString("de-DE")}
                        </span>
                        <span className="font-medium text-zinc-300">
                          {route?.provider ?? p.route_id.slice(0, 8)}
                        </span>
                        <span
                          className={`rounded px-1.5 py-0.5 ${
                            p.classification === "healthy"
                              ? "bg-emerald-500/15 text-emerald-300"
                              : p.classification === "quarantined"
                                ? "bg-rose-500/15 text-rose-300"
                                : "bg-amber-500/15 text-amber-300"
                          }`}
                        >
                          {p.classification}
                        </span>
                        {p.status_code != null && <span>HTTP {p.status_code}</span>}
                        {p.latency_ms != null && <span>{p.latency_ms} ms</span>}
                        {p.error_kind && <span className="text-orange-400">{p.error_kind}</span>}
                      </div>
                    );
                  })}
                </div>
              )}
            </section>
          </>
        )}
      </main>
      <KeyDialog
        route={keyDialogRoute}
        onClose={() => setKeyDialogRoute(null)}
        onSaved={async () => {
          await callProbeRunner("probe");
          setLastRun(new Date().toLocaleTimeString("de-DE"));
          await loadData();
        }}
      />
    </div>
  );
}
