/*
# Free-Route-hunter: routes, probe results, cascade plans

1. Plain-English explanation
   Stores LLM/API/MCP/TTS routes, their live health status (only set by real
   probes, never assumed), the history of probe results, and cascade plans
   (primary + fallbacks) used for deterministic failover.

2. New Tables
   - `frh_routes`: one row per route. Fields: id, name, provider, model,
     modality, task_profiles (text array), context_window, base_url_host,
     probe_path, requires_key (bool), key_secret_name, tier, status
     (unverified|unknown|healthy|quarantined|rate_limited|degraded|disabled),
     last_status_code, cooldown_until, consecutive_failures, score,
     created_at, updated_at.
   - `frh_probe_results`: append-only probe log: route_id, status_code,
     classification, latency_ms, error_kind, detail (secret-free), checked_at.
   - `frh_cascade_plans`: named cascade plan: task_profile, ordered route ids
     (jsonb array), exhaustion_rule, created_at.

3. Security
   - RLS enabled on all three tables.
   - Single-tenant, no sign-in: policies TO anon, authenticated USING (true)
     for the app's normal operation. Documented as intentionally shared.
   - Grants: SELECT/INSERT/UPDATE/DELETE on routes, probe_results,
     cascade_plans for anon + authenticated. No service_role grants needed
     (probe runner uses its own service client but writes through
     service_role which bypasses RLS yet still needs grants).
   - Grant service_role the same privileges for the edge function writes.

4. Important notes
   - Status semantics: a route is ONLY `healthy` if a real probe passed.
     Seed rows start as `unverified`.
   - No secrets stored in the database. Only secret NAMES (references).
*/

CREATE TABLE IF NOT EXISTS frh_routes (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name text NOT NULL UNIQUE,
  provider text NOT NULL,
  model text NOT NULL,
  modality text NOT NULL DEFAULT 'text',
  task_profiles text[] NOT NULL DEFAULT '{}',
  context_window integer NOT NULL DEFAULT 8192,
  base_url_host text NOT NULL,
  probe_path text NOT NULL DEFAULT '/v1/models',
  requires_key boolean NOT NULL DEFAULT true,
  key_secret_name text,
  tier text NOT NULL DEFAULT 'free',
  status text NOT NULL DEFAULT 'unverified'
    CHECK (status IN ('unverified','unknown','healthy','quarantined','rate_limited','degraded','disabled')),
  last_status_code integer,
  cooldown_until timestamptz,
  consecutive_failures integer NOT NULL DEFAULT 0,
  score numeric NOT NULL DEFAULT 0,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS frh_probe_results (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  route_id uuid NOT NULL REFERENCES frh_routes(id) ON DELETE CASCADE,
  status_code integer,
  classification text NOT NULL
    CHECK (classification IN ('healthy','quarantined','rate_limited','degraded','unverified','error')),
  latency_ms integer,
  error_kind text,
  detail text,
  checked_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS frh_cascade_plans (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name text NOT NULL,
  task_profile text NOT NULL,
  ordered_route_ids jsonb NOT NULL DEFAULT '[]',
  exhaustion_rule text NOT NULL DEFAULT 'all_slots_failed',
  created_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE frh_routes ENABLE ROW LEVEL SECURITY;
ALTER TABLE frh_probe_results ENABLE ROW LEVEL SECURITY;
ALTER TABLE frh_cascade_plans ENABLE ROW LEVEL SECURITY;

GRANT SELECT, INSERT, UPDATE, DELETE ON frh_routes TO anon, authenticated, service_role;
GRANT SELECT, INSERT, UPDATE, DELETE ON frh_probe_results TO anon, authenticated, service_role;
GRANT SELECT, INSERT, UPDATE, DELETE ON frh_cascade_plans TO anon, authenticated, service_role;

DROP POLICY IF EXISTS "frh_routes_public_read" ON frh_routes;
CREATE POLICY "frh_routes_public_read" ON frh_routes FOR SELECT TO anon, authenticated USING (true);
DROP POLICY IF EXISTS "frh_routes_public_write" ON frh_routes;
CREATE POLICY "frh_routes_public_write" ON frh_routes FOR INSERT TO anon, authenticated WITH CHECK (true);
DROP POLICY IF EXISTS "frh_routes_public_update" ON frh_routes;
CREATE POLICY "frh_routes_public_update" ON frh_routes FOR UPDATE TO anon, authenticated USING (true) WITH CHECK (true);
DROP POLICY IF EXISTS "frh_routes_public_delete" ON frh_routes;
CREATE POLICY "frh_routes_public_delete" ON frh_routes FOR DELETE TO anon, authenticated USING (true);

DROP POLICY IF EXISTS "frh_probe_public_read" ON frh_probe_results;
CREATE POLICY "frh_probe_public_read" ON frh_probe_results FOR SELECT TO anon, authenticated USING (true);
DROP POLICY IF EXISTS "frh_probe_public_write" ON frh_probe_results;
CREATE POLICY "frh_probe_public_write" ON frh_probe_results FOR INSERT TO anon, authenticated WITH CHECK (true);

DROP POLICY IF EXISTS "frh_plans_public_read" ON frh_cascade_plans;
CREATE POLICY "frh_plans_public_read" ON frh_cascade_plans FOR SELECT TO anon, authenticated USING (true);
DROP POLICY IF EXISTS "frh_plans_public_write" ON frh_cascade_plans;
CREATE POLICY "frh_plans_public_write" ON frh_cascade_plans FOR INSERT TO anon, authenticated WITH CHECK (true);
DROP POLICY IF EXISTS "frh_plans_public_update" ON frh_cascade_plans;
CREATE POLICY "frh_plans_public_update" ON frh_cascade_plans FOR UPDATE TO anon, authenticated USING (true) WITH CHECK (true);
DROP POLICY IF EXISTS "frh_plans_public_delete" ON frh_cascade_plans;
CREATE POLICY "frh_plans_public_delete" ON frh_cascade_plans FOR DELETE TO anon, authenticated USING (true);
