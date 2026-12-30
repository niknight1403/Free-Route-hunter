-- The Supabase-managed event trigger remains enabled for automatic RLS on new
-- public tables. Direct execution is unnecessary for clients and exposes a
-- SECURITY DEFINER function through the public schema.
DO $$
BEGIN
  IF to_regprocedure('public.rls_auto_enable()') IS NOT NULL THEN
    EXECUTE 'REVOKE EXECUTE ON FUNCTION public.rls_auto_enable() FROM PUBLIC, anon, authenticated';
  END IF;
END;
$$;
