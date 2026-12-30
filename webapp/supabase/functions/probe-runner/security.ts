export interface RouteProbeConfig {
  base_url_host: string;
  probe_path: string;
  requires_key: boolean;
  key_secret_name: string | null;
}

export interface ProbeTarget {
  host: string;
  path: string;
  secretName: string | null;
}

const TARGETS: Readonly<Record<string, Omit<ProbeTarget, "host">>> = {
  "openrouter.ai": { path: "/api/v1/models", secretName: "OPENROUTER_API_KEY" },
  "api.groq.com": { path: "/openai/v1/models", secretName: "GROQ_API_KEY" },
  "generativelanguage.googleapis.com": {
    path: "/v1beta/models",
    secretName: "GOOGLE_AI_STUDIO_API_KEY",
  },
  "integrate.api.nvidia.com": {
    path: "/v1/models",
    secretName: "NVIDIA_NIM_API_KEY",
  },
  "api.sambanova.ai": { path: "/v1/models", secretName: "SAMBANOVA_API_KEY" },
  "huggingface.co": { path: "/api/models", secretName: null },
  "api.cerebras.ai": { path: "/v1/models", secretName: "CEREBRAS_API_KEY" },
  "api.mistral.ai": { path: "/v1/models", secretName: "MISTRAL_API_KEY" },
  "api.cohere.com": { path: "/v1/models", secretName: "COHERE_API_KEY" },
  "api.together.xyz": { path: "/v1/models", secretName: "TOGETHER_API_KEY" },
};

export const ALLOWED_SECRET_NAMES = Object.freeze(
  [
    ...new Set(
      Object.values(TARGETS).flatMap((target) => target.secretName ?? []),
    ),
  ].sort(),
);

export function resolveProbeTarget(
  route: RouteProbeConfig,
): ProbeTarget | null {
  const target = TARGETS[route.base_url_host.toLowerCase()];
  if (!target) return null;
  if (route.base_url_host !== route.base_url_host.toLowerCase()) return null;
  if (route.probe_path !== target.path) return null;
  if (route.key_secret_name !== target.secretName) return null;
  if (route.requires_key !== (target.secretName !== null)) return null;
  return {
    host: route.base_url_host,
    path: target.path,
    secretName: target.secretName,
  };
}

export function isAllowedSecretName(secretName: string): boolean {
  return ALLOWED_SECRET_NAMES.includes(secretName);
}
