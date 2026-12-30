export function getVaultKeyMaterial(
  encodedKek: string | undefined,
): Uint8Array {
  const value = encodedKek?.trim();
  if (!value || !/^[A-Za-z0-9+/]{43}=$/.test(value)) {
    throw new Error("vault_key_missing_or_invalid");
  }

  let decoded: string;
  try {
    decoded = atob(value);
  } catch {
    throw new Error("vault_key_missing_or_invalid");
  }
  if (decoded.length !== 32) throw new Error("vault_key_missing_or_invalid");
  return Uint8Array.from(decoded, (character) => character.charCodeAt(0));
}

function importVaultKey(
  encodedKek: string | undefined,
): Promise<CryptoKey> {
  const material = getVaultKeyMaterial(encodedKek);
  const keyData = new ArrayBuffer(material.byteLength);
  new Uint8Array(keyData).set(material);
  return crypto.subtle.importKey(
    "raw",
    keyData,
    { name: "AES-GCM" },
    false,
    ["encrypt", "decrypt"],
  );
}

export async function encryptKey(
  plaintext: string,
  encodedKek: string | undefined,
): Promise<string> {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const key = await importVaultKey(encodedKek);
  const ciphertext = await crypto.subtle.encrypt(
    { name: "AES-GCM", iv },
    key,
    new TextEncoder().encode(plaintext),
  );
  const combined = new Uint8Array(iv.length + ciphertext.byteLength);
  combined.set(iv);
  combined.set(new Uint8Array(ciphertext), iv.length);
  return btoa(String.fromCharCode(...combined));
}

export async function decryptKey(
  ciphertext: string,
  encodedKek: string | undefined,
): Promise<string | null> {
  const key = await importVaultKey(encodedKek);
  try {
    const combined = Uint8Array.from(
      atob(ciphertext),
      (character) => character.charCodeAt(0),
    );
    if (combined.length <= 12) return null;
    const plaintext = await crypto.subtle.decrypt(
      { name: "AES-GCM", iv: combined.slice(0, 12) },
      key,
      combined.slice(12),
    );
    return new TextDecoder().decode(plaintext);
  } catch {
    return null;
  }
}
