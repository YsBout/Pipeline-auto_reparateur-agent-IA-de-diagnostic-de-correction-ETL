// Supabase Auth par son API REST (GoTrue) : connexion par mot de passe ou lien magique,
// renouvellement du jeton, déconnexion. La session vit dans le navigateur ; l'API FastAPI
// vérifie le jeton à chaque appel et applique les permissions du tenant.

export const SUPABASE_URL = process.env.NEXT_PUBLIC_SUPABASE_URL ?? "http://127.0.0.1:54321";
const ANON_KEY = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY ?? "";
const STORAGE_KEY = "autorepair.session";
// Marge avant expiration : on renouvelle un peu avant que l'API ne refuse le jeton.
const REFRESH_MARGIN_SECONDS = 60;

export type Session = {
  accessToken: string;
  refreshToken: string;
  // Secondes depuis l'époque Unix.
  expiresAt: number;
  email: string | null;
};

export class AuthError extends Error {}

type TokenResponse = {
  access_token: string;
  refresh_token: string;
  expires_in?: number;
  expires_at?: number;
  user?: { email?: string | null };
};

export function sessionFromTokens(tokens: TokenResponse, now = Date.now() / 1000): Session {
  return {
    accessToken: tokens.access_token,
    refreshToken: tokens.refresh_token,
    expiresAt: tokens.expires_at ?? Math.floor(now) + (tokens.expires_in ?? 3600),
    email: tokens.user?.email ?? null,
  };
}

export function needsRefresh(session: Session, now = Date.now() / 1000): boolean {
  return session.expiresAt - REFRESH_MARGIN_SECONDS <= now;
}

function storage(): Storage | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage;
  } catch {
    return null;
  }
}

export function loadSession(): Session | null {
  const raw = storage()?.getItem(STORAGE_KEY);
  if (!raw) return null;
  try {
    return JSON.parse(raw) as Session;
  } catch {
    return null;
  }
}

export function saveSession(session: Session | null): void {
  const store = storage();
  if (!store) return;
  if (session) store.setItem(STORAGE_KEY, JSON.stringify(session));
  else store.removeItem(STORAGE_KEY);
  window.dispatchEvent(new Event("autorepair:session"));
}

async function auth(path: string, body: unknown, token?: string): Promise<Response> {
  return globalThis.fetch(`${SUPABASE_URL}/auth/v1/${path}`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      apikey: ANON_KEY,
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify(body),
  });
}

async function readTokens(response: Response): Promise<Session> {
  if (!response.ok) {
    const detail = (await response.json().catch(() => ({}))) as { error_description?: string; msg?: string };
    throw new AuthError(detail.error_description ?? detail.msg ?? `HTTP ${response.status}`);
  }
  return sessionFromTokens((await response.json()) as TokenResponse);
}

export async function signInWithPassword(email: string, password: string): Promise<Session> {
  const session = await readTokens(await auth("token?grant_type=password", { email, password }));
  saveSession(session);
  return session;
}

export async function sendMagicLink(email: string, redirectTo: string): Promise<void> {
  const response = await auth(`otp?redirect_to=${encodeURIComponent(redirectTo)}`, {
    email,
    create_user: true,
  });
  if (!response.ok) throw new AuthError(`HTTP ${response.status}`);
}

// Retour du lien magique : `#access_token=…&refresh_token=…&expires_in=…`.
export function sessionFromHash(hash: string): Session | null {
  const params = new URLSearchParams(hash.replace(/^#/, ""));
  const access = params.get("access_token");
  const refresh = params.get("refresh_token");
  if (!access || !refresh) return null;
  return sessionFromTokens({
    access_token: access,
    refresh_token: refresh,
    expires_in: Number(params.get("expires_in") ?? 3600),
    expires_at: params.get("expires_at") ? Number(params.get("expires_at")) : undefined,
  });
}

let refreshing: Promise<Session | null> | null = null;

// Jeton valide pour l'API, renouvelé si besoin ; null si la session a disparu.
export async function accessToken(): Promise<string | null> {
  const session = loadSession();
  if (!session) return null;
  if (!needsRefresh(session)) return session.accessToken;
  refreshing ??= auth("token?grant_type=refresh_token", { refresh_token: session.refreshToken })
    .then(readTokens)
    .then((fresh) => {
      saveSession({ ...fresh, email: fresh.email ?? session.email });
      return fresh;
    })
    .catch(() => {
      saveSession(null);
      return null;
    })
    .finally(() => {
      refreshing = null;
    });
  return (await refreshing)?.accessToken ?? null;
}

export async function signOut(): Promise<void> {
  const session = loadSession();
  saveSession(null);
  if (session) await auth("logout", {}, session.accessToken).catch(() => undefined);
}
