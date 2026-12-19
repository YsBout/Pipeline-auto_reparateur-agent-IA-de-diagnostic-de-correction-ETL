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

async function auth(path: string, body: unknown, token?: string, method = "POST"): Promise<Response> {
  return globalThis.fetch(`${SUPABASE_URL}/auth/v1/${path}`, {
    method,
    headers: {
      "Content-Type": "application/json",
      apikey: ANON_KEY,
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: method === "GET" || method === "DELETE" ? undefined : JSON.stringify(body),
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

// Double authentification (F-02) ---------------------------------------------------------

// Niveau d'assurance du jeton : « aal2 » une fois le code TOTP vérifié.
export function sessionAal(session: Session | null): string {
  if (!session) return "aal1";
  try {
    const payload = session.accessToken.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
    const claims = JSON.parse(atob(payload.padEnd(payload.length + ((4 - (payload.length % 4)) % 4), "="))) as {
      aal?: string;
    };
    return claims.aal ?? "aal1";
  } catch {
    return "aal1";
  }
}

export type Factor = { id: string; factor_type: string; status: string; friendly_name?: string | null };

async function readJson<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const detail = (await response.json().catch(() => ({}))) as { error_description?: string; msg?: string; message?: string };
    throw new AuthError(detail.error_description ?? detail.msg ?? detail.message ?? `HTTP ${response.status}`);
  }
  return (await response.json()) as T;
}

async function currentToken(): Promise<string> {
  const token = await accessToken();
  if (!token) throw new AuthError("session expirée");
  return token;
}

export async function listFactors(): Promise<Factor[]> {
  const user = await readJson<{ factors?: Factor[] }>(await auth("user", null, await currentToken(), "GET"));
  return (user.factors ?? []).filter((f) => f.factor_type === "totp");
}

// Facteur TOTP vérifié, s'il existe : la connexion doit alors être complétée par un code.
export async function verifiedFactor(): Promise<Factor | null> {
  return (await listFactors()).find((f) => f.status === "verified") ?? null;
}

export async function enrollTotp(name: string): Promise<{ id: string; qrCode: string; secret: string }> {
  const factor = await readJson<{ id: string; totp: { qr_code: string; secret: string } }>(
    await auth("factors", { factor_type: "totp", friendly_name: name }, await currentToken()),
  );
  return { id: factor.id, qrCode: qrCodeSource(factor.totp.qr_code), secret: factor.totp.secret };
}

// L'API d'authentification renvoie le QR code en SVG brut (« <svg… ») : la bibliothèque
// officielle ajoute elle-même le préfixe data:. Sans lui, l'image ne s'affiche pas.
export function qrCodeSource(qrCode: string): string {
  if (qrCode.startsWith("data:")) return qrCode;
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(qrCode)}`;
}

// Vérifie un code TOTP : la session passe au niveau aal2.
export async function verifyTotp(factorId: string, code: string): Promise<Session> {
  const token = await currentToken();
  const challenge = await readJson<{ id: string }>(await auth(`factors/${factorId}/challenge`, {}, token));
  const session = await readTokens(await auth(`factors/${factorId}/verify`, { challenge_id: challenge.id, code }, token));
  const previous = loadSession();
  saveSession({ ...session, email: session.email ?? previous?.email ?? null });
  return session;
}

export async function unenrollFactor(factorId: string): Promise<void> {
  await readJson<unknown>(await auth(`factors/${factorId}`, null, await currentToken(), "DELETE"));
}

// SSO (F-02) ------------------------------------------------------------------------------

// SAML : le domaine de l'adresse désigne le fournisseur d'identité de l'entreprise.
export async function signInWithSso(domain: string, redirectTo: string): Promise<string> {
  const { url } = await readJson<{ url: string }>(
    await auth("sso", { domain, redirect_to: redirectTo, skip_http_redirect: true }),
  );
  return url;
}

// OIDC : fournisseur configuré dans Supabase (azure, keycloak, google, workos…).
export function oauthUrl(provider: string, redirectTo: string): string {
  return `${SUPABASE_URL}/auth/v1/authorize?provider=${encodeURIComponent(provider)}&redirect_to=${encodeURIComponent(redirectTo)}`;
}

// Fournisseurs OIDC proposés sur la page de connexion (variable de build).
export const OAUTH_PROVIDERS = (process.env.NEXT_PUBLIC_AUTH_PROVIDERS ?? "")
  .split(",")
  .map((p) => p.trim())
  .filter(Boolean);
