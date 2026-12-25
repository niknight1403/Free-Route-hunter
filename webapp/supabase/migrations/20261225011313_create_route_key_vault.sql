/*
# Route key vault

1. Plain-English explanation
   Stores provider API keys so the probe runner can authenticate real
   health-check calls. Keys are written by the app through an edge function
   and are never readable by browsers: row-level security blocks every
   direct read/write from the anon/authenticated roles. Only the server-side
   service role may touch this table.

2. New Tables
   - `frh_route_keys`: one row per secret name. Fields: secret_name (unique),
     key_ciphertext (text, base64 AES-GCM of the key), created_at,
     updated_at.

3. Security
   - RLS enabled, no policies for anon/authenticated -> deny-all for browsers.
   - Grant: SELECT, INSERT, UPDATE, DELETE only to service_role (the edge
     function). No anon/authenticated grants: the Data API cannot read or
     write this table.
   - Keys are encrypted at rest with AES-GCM using a server-side secret as
     the key-encryption key, so even a database read does not yield usable
     provider keys.

4. Important notes
   - `secret_name` values match the `key_secret_name` column on `frh_routes`
     (e.g. GROQ_API_KEY). One row per secret name; updates overwrite.
*/

CREATE TABLE IF NOT EXISTS frh_route_keys (
  secret_name text PRIMARY KEY,
  key_ciphertext text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE frh_route_keys ENABLE ROW LEVEL SECURITY;

GRANT SELECT, INSERT, UPDATE, DELETE ON frh_route_keys TO service_role;
