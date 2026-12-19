"use client";

import {
  createContext,
  use,
  useCallback,
  useEffect,
  useMemo,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from "react";

import { api, type Schemas, unwrap } from "@/lib/api/client";
import { type Session, signOut as endSession } from "@/lib/auth";
import { LOCALES, type Locale, type Messages, pickLocale } from "@/lib/i18n";

type Me = Schemas["Me"];
type Membership = Schemas["TenantMembership"];

type AppState = {
  locale: Locale;
  setLocale: (locale: Locale) => void;
  t: Messages;
  // undefined tant que le navigateur n'a pas été lu (premier rendu, côté serveur).
  session: Session | null | undefined;
  me: Me | null;
  meError: string | null;
  membership: Membership | null;
  setTenantId: (tenantId: string) => void;
  // Recharge le profil : tenant créé, invitation acceptée, rôle ou arrêt d'urgence changé.
  reloadMe: () => void;
  signOut: () => Promise<void>;
};

const AppContext = createContext<AppState | null>(null);
const SESSION_KEY = "autorepair.session";
const LOCALE_KEY = "autorepair.locale";
const TENANT_KEY = "autorepair.tenant";
// Événement émis par `saveSession` et par `writeStored`, en plus de `storage` (autres onglets).
const CHANGE_EVENTS = ["autorepair:session", "autorepair:storage", "storage"] as const;

function subscribe(onChange: () => void): () => void {
  CHANGE_EVENTS.forEach((name) => window.addEventListener(name, onChange));
  return () => CHANGE_EVENTS.forEach((name) => window.removeEventListener(name, onChange));
}

function readStored(key: string): string | null {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeStored(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    // Stockage indisponible (navigation privée) : le choix ne survit pas au rechargement.
  }
  window.dispatchEvent(new Event("autorepair:storage"));
}

// Valeur du stockage du navigateur ; `undefined` au rendu serveur.
function useStored(key: string): string | null | undefined {
  return useSyncExternalStore(
    subscribe,
    () => readStored(key),
    () => undefined,
  );
}

export function AppProvider({ children }: { children: ReactNode }) {
  const rawSession = useStored(SESSION_KEY);
  const storedLocale = useStored(LOCALE_KEY);
  const tenantId = useStored(TENANT_KEY);
  const [profile, setProfile] = useState<{ token: string; me?: Me; error?: string } | null>(null);
  const [profileVersion, setProfileVersion] = useState(0);

  const session = useMemo<Session | null | undefined>(() => {
    if (rawSession === undefined) return undefined;
    try {
      return rawSession ? (JSON.parse(rawSession) as Session) : null;
    } catch {
      return null;
    }
  }, [rawSession]);

  const locale: Locale =
    storedLocale && storedLocale in LOCALES
      ? (storedLocale as Locale)
      : storedLocale === undefined
        ? "fr"
        : pickLocale(navigator.languages);

  useEffect(() => {
    document.documentElement.lang = locale;
  }, [locale]);

  // Profil chargé une fois par utilisateur connecté, et à chaque demande de rechargement.
  // Pas sur le jeton : Supabase le renouvelle, et la page ne doit pas se recharger pour autant.
  const userKey = session ? (session.email ?? "session") : null;
  const sessionKey = userKey ? `${userKey}:${profileVersion}` : null;
  useEffect(() => {
    if (!sessionKey) return;
    let cancelled = false;
    api
      .GET("/v1/me")
      .then(unwrap)
      .then((me) => !cancelled && setProfile({ token: sessionKey, me }))
      .catch((error: Error) => !cancelled && setProfile({ token: sessionKey, error: error.message }));
    return () => {
      cancelled = true;
    };
  }, [sessionKey]);

  // Pendant un rechargement, le profil précédent du même utilisateur reste affiché.
  const current = profile && userKey && profile.token.startsWith(`${userKey}:`) ? profile : null;
  const me = current?.me ?? null;
  const meError = current?.error ?? null;

  const setLocale = useCallback((value: Locale) => writeStored(LOCALE_KEY, value), []);
  const setTenantId = useCallback((value: string) => writeStored(TENANT_KEY, value), []);
  const reloadMe = useCallback(() => setProfileVersion((v) => v + 1), []);

  const membership = useMemo(() => {
    const tenants = me?.tenants ?? [];
    // Un tenant où l'adhésion est suspendue ne s'ouvre pas : on lui préfère un tenant actif.
    const chosen = tenants.find((m) => m.tenant.id === tenantId);
    if (chosen && !chosen.disabled) return chosen;
    return tenants.find((m) => !m.disabled) ?? chosen ?? tenants[0] ?? null;
  }, [me, tenantId]);

  const value = useMemo<AppState>(
    () => ({
      locale,
      setLocale,
      t: LOCALES[locale],
      session,
      me,
      meError,
      membership,
      setTenantId,
      reloadMe,
      signOut: endSession,
    }),
    [locale, setLocale, session, me, meError, membership, setTenantId, reloadMe],
  );

  return <AppContext value={value}>{children}</AppContext>;
}

export function useApp(): AppState {
  const state = use(AppContext);
  if (!state) throw new Error("useApp doit être utilisé dans AppProvider");
  return state;
}

// Chargement d'une ressource de l'API, rechargeable. Le résultat est rangé sous la clé de sa
// requête : changer de cible affiche le chargement, sans réinitialiser l'état dans un effet.
export function useResource<T>(load: () => Promise<T>, deps: readonly unknown[]) {
  const [version, setVersion] = useState(0);
  const key = JSON.stringify([...deps, version]);
  const [result, setResult] = useState<{ key: string; data?: T; error?: string } | null>(null);

  useEffect(() => {
    let cancelled = false;
    load()
      .then((data) => !cancelled && setResult({ key, data }))
      .catch((reason: Error) => !cancelled && setResult({ key, error: reason.message }));
    return () => {
      cancelled = true;
    };
    // `key` résume les dépendances : `load` change à chaque rendu sans changer de cible.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  const current = result?.key === key ? result : null;
  return {
    data: current?.data ?? null,
    error: current?.error ?? null,
    reload: () => setVersion((v) => v + 1),
  };
}

// Ressource rafraîchie à intervalle régulier, onglet visible seulement. Pendant un
// rechargement, les données précédentes restent affichées ; une erreur ne les efface pas.
// L'intervalle peut dépendre des dernières données (rapide tant qu'un travail est en cours).
export function useLiveResource<T>(
  load: () => Promise<T>,
  deps: readonly unknown[],
  intervalMs: number | ((data: T | null) => number),
) {
  const [version, setVersion] = useState(0);
  const target = JSON.stringify(deps);
  const [result, setResult] = useState<{
    target: string;
    version: number;
    data?: T;
    error?: string;
    at: number;
  } | null>(null);

  useEffect(() => {
    let cancelled = false;
    load()
      .then((data) => !cancelled && setResult({ target, version, data, at: Date.now() }))
      .catch(
        (reason: Error) =>
          !cancelled &&
          setResult((previous) => ({
            target,
            version,
            data: previous?.target === target ? previous.data : undefined,
            error: reason.message,
            at: previous?.at ?? Date.now(),
          })),
      );
    return () => {
      cancelled = true;
    };
    // `target` et `version` résument les dépendances, comme dans `useResource`.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target, version]);

  const current = result?.target === target ? result : null;
  const delay = typeof intervalMs === "function" ? intervalMs(current?.data ?? null) : intervalMs;
  useEffect(() => {
    const id = window.setInterval(() => {
      if (document.visibilityState === "visible") setVersion((v) => v + 1);
    }, delay);
    return () => window.clearInterval(id);
  }, [delay]);

  return {
    data: current?.data ?? null,
    error: current?.error ?? null,
    updatedAt: current?.at ?? null,
    refreshing: !current || current.version !== version,
    reload: () => setVersion((v) => v + 1),
  };
}
