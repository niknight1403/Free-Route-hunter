import {
  ALLOWED_SECRET_NAMES,
  isAllowedSecretName,
  resolveProbeTarget,
} from "./security.ts";
import { decryptKey, encryptKey, getVaultKeyMaterial } from "./vault.ts";

function assert(condition: unknown, message: string): asserts condition {
  if (!condition) throw new Error(message);
}

function makeKek(): string {
  return btoa(
    String.fromCharCode(...crypto.getRandomValues(new Uint8Array(32))),
  );
}

Deno.test("approved provider route resolves to a code-owned HTTPS target", () => {
  const target = resolveProbeTarget({
    base_url_host: "api.groq.com",
    probe_path: "/openai/v1/models",
    requires_key: true,
    key_secret_name: "GROQ_API_KEY",
  });
  assert(target?.host === "api.groq.com", "approved host should resolve");
  assert(target.path === "/openai/v1/models", "approved path should be fixed");
  assert(target.secretName === "GROQ_API_KEY", "secret name should be fixed");
});

Deno.test("arbitrary hosts, paths, and secret names are rejected", () => {
  const base = {
    base_url_host: "api.groq.com",
    probe_path: "/openai/v1/models",
    requires_key: true,
    key_secret_name: "GROQ_API_KEY",
  };
  assert(
    resolveProbeTarget({ ...base, base_url_host: "attacker.example" }) === null,
    "host rejected",
  );
  assert(
    resolveProbeTarget({ ...base, probe_path: "/admin" }) === null,
    "path rejected",
  );
  assert(
    resolveProbeTarget({
      ...base,
      key_secret_name: "SUPABASE_SERVICE_ROLE_KEY",
    }) === null,
    "secret name rejected",
  );
  assert(
    resolveProbeTarget({ ...base, requires_key: false }) === null,
    "key requirement mismatch rejected",
  );
});

Deno.test("only provider-key identifiers from the catalog are accepted", () => {
  assert(
    isAllowedSecretName("GROQ_API_KEY"),
    "known provider key should be accepted",
  );
  assert(
    !isAllowedSecretName("SUPABASE_SERVICE_ROLE_KEY"),
    "service key must not be accepted",
  );
  assert(
    !ALLOWED_SECRET_NAMES.includes("FRH_VAULT_KEK"),
    "vault KEK must not be a provider key",
  );
});

Deno.test("vault requires an encoded random 32-byte key", () => {
  const kek = makeKek();
  assert(
    getVaultKeyMaterial(kek).length === 32,
    "valid KEK should decode to 32 bytes",
  );
  for (
    const invalid of [
      undefined,
      "",
      "too-short",
      "frh-vault-fallback-kek-do-not-use-in-prod",
    ]
  ) {
    let rejected = false;
    try {
      getVaultKeyMaterial(invalid);
    } catch {
      rejected = true;
    }
    assert(rejected, "missing or weak KEK should be rejected");
  }
});

Deno.test("vault AES-GCM round-trips and rejects ciphertext under a different key", async () => {
  const kek = makeKek();
  const otherKek = makeKek();
  const ciphertext = await encryptKey("provider-secret-for-test", kek);
  assert(
    await decryptKey(ciphertext, kek) === "provider-secret-for-test",
    "round-trip failed",
  );
  assert(
    await decryptKey(ciphertext, otherKek) === null,
    "wrong KEK must not decrypt",
  );
});
