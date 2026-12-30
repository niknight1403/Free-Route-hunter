-- Replace the original shared/anonymous model with authenticated, isolated owners.
-- Legacy rows stay ownerless and therefore inaccessible until deliberately re-seeded.
-- Legacy vault ciphertext was created under an optional hard-coded KEK and is
-- unreadable safely; remove it and require affected users to re-enter provider keys.

ALTER TABLE public.frh_routes
  ADD COLUMN IF NOT EXISTS owner_id uuid REFERENCES auth.users(id) ON DELETE CASCADE DEFAULT auth.uid();
ALTER TABLE public.frh_probe_results
  ADD COLUMN IF NOT EXISTS owner_id uuid REFERENCES auth.users(id) ON DELETE CASCADE DEFAULT auth.uid();
ALTER TABLE public.frh_cascade_plans
  ADD COLUMN IF NOT EXISTS owner_id uuid REFERENCES auth.users(id) ON DELETE CASCADE DEFAULT auth.uid();
ALTER TABLE public.frh_route_keys
  ADD COLUMN IF NOT EXISTS owner_id uuid REFERENCES auth.users(id) ON DELETE CASCADE DEFAULT auth.uid();

ALTER TABLE public.frh_routes DROP CONSTRAINT IF EXISTS frh_routes_name_key;
CREATE UNIQUE INDEX IF NOT EXISTS frh_routes_owner_name_unique
  ON public.frh_routes(owner_id, name);

-- No safe user can be inferred for legacy ciphertext. Delete it rather than
-- retain keys encrypted by the publicly known fallback key.
DELETE FROM public.frh_route_keys WHERE owner_id IS NULL;
ALTER TABLE public.frh_route_keys DROP CONSTRAINT IF EXISTS frh_route_keys_pkey;
CREATE UNIQUE INDEX IF NOT EXISTS frh_route_keys_owner_secret_unique
  ON public.frh_route_keys(owner_id, secret_name);

ALTER TABLE public.frh_routes ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.frh_probe_results ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.frh_cascade_plans ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.frh_route_keys ENABLE ROW LEVEL SECURITY;

DO $$
DECLARE
  existing_policy record;
BEGIN
  FOR existing_policy IN
    SELECT policyname, tablename
    FROM pg_policies
    WHERE schemaname = 'public'
      AND tablename = ANY (ARRAY[
        'frh_routes', 'frh_probe_results', 'frh_cascade_plans', 'frh_route_keys'
      ])
  LOOP
    EXECUTE format(
      'DROP POLICY %I ON public.%I',
      existing_policy.policyname,
      existing_policy.tablename
    );
  END LOOP;
END;
$$;

DROP POLICY IF EXISTS "frh_routes_owner_read" ON public.frh_routes;
CREATE POLICY "frh_routes_owner_read" ON public.frh_routes
  FOR SELECT TO authenticated USING (owner_id = (SELECT auth.uid()));
DROP POLICY IF EXISTS "frh_probe_owner_read" ON public.frh_probe_results;
CREATE POLICY "frh_probe_owner_read" ON public.frh_probe_results
  FOR SELECT TO authenticated USING (owner_id = (SELECT auth.uid()));
DROP POLICY IF EXISTS "frh_plans_owner_read" ON public.frh_cascade_plans;
CREATE POLICY "frh_plans_owner_read" ON public.frh_cascade_plans
  FOR SELECT TO authenticated USING (owner_id = (SELECT auth.uid()));

REVOKE ALL ON TABLE public.frh_routes, public.frh_probe_results,
  public.frh_cascade_plans, public.frh_route_keys FROM PUBLIC, anon, authenticated;
GRANT SELECT ON TABLE public.frh_routes, public.frh_probe_results,
  public.frh_cascade_plans TO authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.frh_routes,
  public.frh_probe_results, public.frh_cascade_plans, public.frh_route_keys TO service_role;

CREATE TABLE IF NOT EXISTS public.frh_probe_run_limits (
  user_id uuid PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
  last_run_at timestamptz NOT NULL
);
ALTER TABLE public.frh_probe_run_limits ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.frh_probe_run_limits FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.frh_probe_run_limits TO service_role;

CREATE OR REPLACE FUNCTION public.frh_claim_probe_slot(p_user_id uuid, p_interval_seconds integer DEFAULT 60)
RETURNS boolean
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
  changed integer;
BEGIN
  IF p_user_id IS NULL OR p_interval_seconds < 1 OR p_interval_seconds > 3600 THEN
    RETURN false;
  END IF;

  INSERT INTO public.frh_probe_run_limits(user_id, last_run_at)
  VALUES (p_user_id, clock_timestamp())
  ON CONFLICT (user_id) DO UPDATE
    SET last_run_at = EXCLUDED.last_run_at
    WHERE public.frh_probe_run_limits.last_run_at <=
      EXCLUDED.last_run_at - make_interval(secs => p_interval_seconds);

  GET DIAGNOSTICS changed = ROW_COUNT;
  RETURN changed = 1;
END;
$$;
REVOKE ALL ON FUNCTION public.frh_claim_probe_slot(uuid, integer) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.frh_claim_probe_slot(uuid, integer) TO service_role;
