import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import type { Session } from "@supabase/supabase-js";
import {
  Activity,
  AlertTriangle,
  ArrowDown,
  CheckCircle2,
  Clock,
  KeyRound,
  Layers,
  LogOut,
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
        r.status === "healthy" &&
        r.last_status_code !== null &&
        r.last_status_code >= 200 &&
        r.last_status_code < 300 &&
        r.context_window >= taskContextTokens &&
        !isCoolingDown(r)
    )
    .sort((a, b) => b.score - a.score);
  const primary = eligible[0] ?? null;
  const fallbacks = eligible.slice(1, 3);
  return { primary, fallbacks, exhausted: eligible.length === 0, reason: "" };
}

function KeyDialog({
  route,
  onClose,
  onSaved,
}: {
  route: FrhRoute | null;
  onClose: () => void;
  onSaved: () => void | Promise<void>;
}) {
  const [apiKey, setApiKey] = useState("");
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  if (!route) return null;
  const secretName = route.key_secret_name ?? `${route.name.toUpperCase()}_API_KEY`;
  const close = () => {
    setApiKey("");
    setErr(null);
    onClose();
  };

  const save = async () => {
    setSaving(true);
    setErr(null);
    try {
      await callProbeRunner("save-key", { secret_name: secretName, api_key: apiKey });
      setApiKey("");
      await onSaved();
      close();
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
          <button onClick={close} className="text-zinc-500 hover:text-zinc-300">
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
          <button onClick={close} className="rounded-lg px-3 py-2 text-sm text-zinc-400 hover:text-zinc-200">
            Abbrechen
          </button>
          <button
            onClick={save}
            disabled={saving || apiKey.length < 8}
            className="rounded-lg bg-emerald-600 hover:bg-emerald-500 px-4 py-2 text-sm font-medium disabled:opacity-50"
          >
            {saving ? "Speichern…" : "Sicher speichern"}
          </button>
        </div>
      </div>
    </div>
  );
}

function AuthScreen() {
  const [mode, setMode] = useState<"sign-in" | "sign-up">("sign-in");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setBusy(true);
    setMessage(null);
    setError(null);
    try {
      if (mode === "sign-up") {
        if (password.length < 12) {
          setError("Für ein neues Konto muss das Passwort mindestens 12 Zeichen lang sein.");
          return;
        }
        const { data, error: signUpError } = await supabase.auth.signUp({
          email: email.trim(),
          password,
          options: { emailRedirectTo: window.location.origin },
        });
        if (signUpError) throw signUpError;
        if (!data.session) {
          setMessage("Konto angelegt. Bestätige die E-Mail-Adresse und melde dich danach an.");
        }
      } else {
        const { error: signInError } = await supabase.auth.signInWithPassword({
          email: email.trim(),
          password,
        });
        if (signInError) throw signInError;
      }
    } catch {
      setError("Anmeldung nicht möglich. Prüfe deine Eingaben und die E-Mail-Bestätigung.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="min-h-screen bg-zinc-950 text-zinc-100 flex items-center justify-center p-4">
      <section className="w-full max-w-md rounded-xl border border-zinc-800 bg-zinc-900/70 p-6 shadow-xl">
        <div className="mb-6 flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-lg border border-emerald-500/30 bg-emerald-500/15">
            <Activity className="h-5 w-5 text-emerald-400" />
          </div>
          <div>
            <h1 className="text-lg font-semibold">Free-Route-hunter</h1>
            <p className="text-xs text-zinc-500">Privater Zugriff auf deine Routen und Keys</p>
          </div>
        </div>
        <div className="mb-5 flex rounded-lg bg-zinc-950 p-1">
          <button
            type="button"
            onClick={() => { setMode("sign-in"); setError(null); setMessage(null); }}
            className={`flex-1 rounded-md px-3 py-2 text-sm ${mode === "sign-in" ? "bg-zinc-800 text-white" : "text-zinc-400"}`}
          >
            Anmelden
          </button>
          <button
            type="button"
            onClick={() => { setMode("sign-up"); setError(null); setMessage(null); }}
            className={`flex-1 rounded-md px-3 py-2 text-sm ${mode === "sign-up" ? "bg-zinc-800 text-white" : "text-zinc-400"}`}
          >
            Konto erstellen
          </button>
        </div>
        <form onSubmit={submit} className="space-y-4">
          <label className="block text-sm text-zinc-300">
            E-Mail-Adresse
            <input
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              className="mt-1.5 w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-600/50"
            />
          </label>
          <label className="block text-sm text-zinc-300">
            Passwort
            <input
              type="password"
              autoComplete={mode === "sign-in" ? "current-password" : "new-password"}
              required
              minLength={mode === "sign-up" ? 12 : undefined}
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              className="mt-1.5 w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-600/50"
            />
            {mode === "sign-up" && <span className="mt-1 block text-xs text-zinc-500">Mindestens 12 Zeichen.</span>}
          </label>
          {error && <p role="alert" className="text-sm text-rose-400">{error}</p>}
          {message && <p role="status" className="text-sm text-emerald-300">{message}</p>}
          <button
            type="submit"
            disabled={busy}
            className="w-full rounded-lg bg-emerald-600 px-4 py-2.5 text-sm font-medium hover:bg-emerald-500 disabled:opacity-50"
          >
            {busy ? "Bitte warten…" : mode === "sign-in" ? "Anmelden" : "Konto erstellen"}
          </button>
        </form>
        <p className="mt-4 text-xs leading-relaxed text-zinc-500">
          Deine Routen, Probe-Ergebnisse und Provider-Keys sind deinem Konto zugeordnet und
          für andere Konten nicht sichtbar.
        </p>
      </section>
    </main>
  );
}

export default function App() {
  const [routes, setRoutes] = useState<FrhRoute[]>([]);
  const [probes, setProbes] = useState<ProbeResult[]>([]);
  const [session, setSession] = useState<Session | null>(null);
  const [authLoading, setAuthLoading] = useState(true);
  const [loading, setLoading] = useState(true);
  const [probing, setProbing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedProfile, setSelectedProfile] = useState<TaskProfile>("coding");
  const [lastRun, setLastRun] = useState<string | null>(null);
  const [configuredSecrets, setConfiguredSecrets] = useState<string[]>([]);
  const [keyDialogRoute, setKeyDialogRoute] = useState<FrhRoute | null>(null);
  const [taskContextTokens, setTaskContextTokens] = useState(32000);
  const activeUserId = useRef<string | null>(null);

  const loadData = useCallback(async (userId: string) => {
    const [{ data: routeData, error: routeErr }, { data: probeData, error: probeErr }] =
      await Promise.all([
        supabase.from("frh_routes").select("*").order("score", { ascending: false }),
        supabase
          .from("frh_probe_results")
          .select("*")
          .order("checked_at", { ascending: false })
          .limit(100),
      ]);
    if (activeUserId.current !== userId) return;
    if (routeErr || probeErr) {
      setError(routeErr?.message ?? probeErr?.message ?? "Ladefehler");
      return;
    }
    setRoutes((routeData ?? []) as FrhRoute[]);
    setProbes((probeData ?? []) as ProbeResult[]);
    setError(null);
    try {
      const secretNames = await listVaultSecretNames();
      if (activeUserId.current === userId) setConfiguredSecrets(secretNames);
    } catch {
      if (activeUserId.current === userId) setConfiguredSecrets([]);
    }
  }, []);

  useEffect(() => {
    let mounted = true;
    let authEventReceived = false;
    const applySession = (nextSession: Session | null) => {
      const nextUserId = nextSession?.user.id ?? null;
      const userChanged = activeUserId.current !== nextUserId;
      if (userChanged) {
        setRoutes([]);
        setProbes([]);
        setConfiguredSecrets([]);
        setKeyDialogRoute(null);
        setError(null);
      }
      activeUserId.current = nextUserId;
      setSession(nextSession);
      if (userChanged && nextSession) {
        const userId = nextSession.user.id;
        setLoading(true);
        queueMicrotask(() => {
          if (activeUserId.current !== userId) return;
          void loadData(userId).finally(() => {
            if (activeUserId.current === userId) setLoading(false);
          });
        });
      } else if (!nextSession) {
        setLoading(false);
      }
      setAuthLoading(false);
    };
    const { data: { subscription } } = supabase.auth.onAuthStateChange((_event, nextSession) => {
      if (!mounted) return;
      authEventReceived = true;
      applySession(nextSession);
    });
    void supabase.auth.getSession().then(({ data, error: sessionError }) => {
      if (!mounted || authEventReceived) return;
      applySession(sessionError ? null : data.session);
    });
    return () => {
      mounted = false;
      subscription.unsubscribe();
    };
  }, [loadData]);

  const runSeed = async () => {
    setProbing(true);
    setError(null);
    try {
      await callProbeRunner("seed");
      setLastRun(new Date().toLocaleTimeString("de-DE"));
      await loadData(session!.user.id);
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
      await loadData(session!.user.id);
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

  if (authLoading || (session && loading)) {
    return (
      <div className="min-h-screen bg-zinc-950 text-zinc-100 flex items-center justify-center">
        <RefreshCw className="h-6 w-6 animate-spin text-zinc-500" />
      </div>
    );
  }
  if (!session) return <AuthScreen />;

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
            <span className="hidden md:inline text-xs text-zinc-500 mr-2">
              {session.user.email}
            </span>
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
            <button
              onClick={() => { void supabase.auth.signOut(); }}
              className="inline-flex items-center gap-2 rounded-lg border border-zinc-700 px-3 py-2 text-sm text-zinc-400 hover:bg-zinc-800 hover:text-zinc-200"
            >
              <LogOut className="h-4 w-4" />
              Abmelden
            </button>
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
                  <strong>Keine passende verifizierte Route:</strong> Für Profil „
                  {selectedProfile}" gibt es keine gesunde, erfolgreich geprüfte Route mit
                  mindestens {taskContextTokens.toLocaleString("de-DE")} Kontext-Tokens.
                  Starte einen Health-Check oder wähle ein kleineres Kontextfenster.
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
          await loadData(session.user.id);
        }}
      />
    </div>
  );
}
