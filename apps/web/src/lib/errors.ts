// Erreurs de l'interface vers Sentry (chapitre 11), sans SDK : une enveloppe HTTP par erreur.
// Rien ne part sans NEXT_PUBLIC_SENTRY_DSN. Aucune donnée client en clair : les messages sont
// masqués (adresses, jetons, longs nombres) et les adresses de page perdent requête et fragment,
// qui peuvent porter un jeton d'invitation ou de connexion.

export type Dsn = { endpoint: string; publicKey: string };

export type Frame = { function?: string; filename?: string; lineno?: number; colno?: number };

export type ErrorContext = {
  release?: string;
  environment?: string;
  tenantId?: string;
  url?: string;
};

// https://<clé>@<hôte>/<projet> -> point d'envoi des enveloppes.
export function parseDsn(dsn: string | undefined): Dsn | null {
  if (!dsn) return null;
  try {
    const url = new URL(dsn);
    const project = url.pathname.replace(/^\/+|\/+$/g, "");
    if (!url.username || !project || url.protocol !== "https:") return null;
    return { endpoint: `${url.origin}/api/${project}/envelope/`, publicKey: url.username };
  } catch {
    return null;
  }
}

const PATTERNS: [RegExp, string][] = [
  [/[\w.+-]+@[\w-]+(\.[\w-]+)+/g, "<EMAIL>"],
  [/\b(Bearer|token|password|secret|key)([=: ]+)\S+/gi, "$1$2<SECRET>"],
  [/\b(ar_live|sk|pk|ghp|ghs|glpat|eyJ)[\w.-]{8,}/g, "<SECRET>"],
  [/\b\d{6,}\b/g, "<NOMBRE>"],
];

export function mask(text: string): string {
  return PATTERNS.reduce((value, [pattern, replacement]) => value.replace(pattern, replacement), text);
}

export function stripUrl(url: string): string {
  return url.replace(/[?#].*$/, "");
}

// Piles V8 (« at f (url:1:2) ») et Firefox/Safari (« f@url:1:2 »), de l'appel le plus ancien au
// plus récent, comme l'attend Sentry.
export function parseStack(stack: string | undefined): Frame[] {
  if (!stack) return [];
  const frames: Frame[] = [];
  for (const line of stack.split("\n")) {
    const match =
      /^\s*at (?:(.+?) \()?(.+?):(\d+):(\d+)\)?\s*$/.exec(line) ?? /^(.*?)@(.+?):(\d+):(\d+)\s*$/.exec(line);
    if (!match) continue;
    frames.push({
      function: match[1] || "?",
      filename: stripUrl(match[2]),
      lineno: Number(match[3]),
      colno: Number(match[4]),
    });
  }
  return frames.reverse();
}

export function buildEnvelope(error: unknown, context: ErrorContext, eventId: string, now: Date): string {
  const err = error instanceof Error ? error : new Error(String(error));
  const tags: Record<string, string> = { service: "web" };
  if (context.tenantId) tags.tenant_id = context.tenantId;
  const event = {
    event_id: eventId,
    timestamp: now.getTime() / 1000,
    platform: "javascript",
    level: "error",
    release: context.release,
    environment: context.environment,
    tags,
    request: context.url ? { url: stripUrl(context.url) } : undefined,
    exception: {
      values: [
        {
          type: err.name || "Error",
          value: mask(err.message),
          stacktrace: { frames: parseStack(err.stack) },
        },
      ],
    },
  };
  const header = { event_id: eventId, sent_at: now.toISOString() };
  return [JSON.stringify(header), JSON.stringify({ type: "event" }), JSON.stringify(event)].join("\n");
}

const context: ErrorContext = {
  release: process.env.NEXT_PUBLIC_APP_RELEASE || undefined,
  environment: process.env.NEXT_PUBLIC_APP_ENV || undefined,
};
const dsn = parseDsn(process.env.NEXT_PUBLIC_SENTRY_DSN);
const reported = new Set<string>();

export function setErrorTenant(tenantId: string | undefined): void {
  context.tenantId = tenantId;
}

// Envoie l'erreur, une seule fois par message et par page ; ne lève jamais.
export function reportError(error: unknown): void {
  if (!dsn || typeof window === "undefined") return;
  const key = error instanceof Error ? `${error.name}:${error.message}` : String(error);
  if (reported.has(key)) return;
  reported.add(key);
  const eventId = crypto.randomUUID().replace(/-/g, "");
  const body = buildEnvelope(error, { ...context, url: window.location.href }, eventId, new Date());
  const url = `${dsn.endpoint}?sentry_key=${dsn.publicKey}&sentry_version=7`;
  fetch(url, { method: "POST", body, keepalive: true }).catch(() => undefined);
}
