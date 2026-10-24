"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";

import { api, ApiError, unwrap } from "@/lib/api/client";
import { LOCALES, type Locale } from "@/lib/i18n";

import { useApp } from "./app-context";

const NAV = [
  { href: "/", key: "dashboard" },
  { href: "/validations", key: "validations" },
  { href: "/incidents", key: "incidents" },
] as const;

// Permissions qui donnent accès aux intégrations : connecteurs, LLM, notifications, webhooks.
export const INTEGRATION_PERMISSIONS = [
  "connectors:manage",
  "llm:manage",
  "policies:manage",
] as const;

// Permissions qui donnent accès à l'administration (chapitre 2).
export const ADMIN_PERMISSIONS = [
  "policies:manage",
  "users:manage",
  "data:export",
  "tenant:delete",
] as const;

export function LocaleSelect() {
  const { locale, setLocale, t } = useApp();
  return (
    <label className="flex items-center gap-2 text-sm">
      <span className="sr-only">{t.language}</span>
      <select
        className="rounded border border-zinc-300 bg-transparent px-2 py-1 dark:border-zinc-700"
        value={locale}
        onChange={(event) => setLocale(event.target.value as Locale)}
      >
        {Object.keys(LOCALES).map((code) => (
          <option key={code} value={code}>
            {code.toUpperCase()}
          </option>
        ))}
      </select>
    </label>
  );
}

// Cadre des pages connectées : redirige vers la connexion sans session, puis attend le tenant.
export function AppShell({ children }: { children: (tenantId: string) => ReactNode }) {
  const { t, session, me, meError, membership, setTenantId, signOut } = useApp();
  const router = useRouter();
  const pathname = usePathname();

  useEffect(() => {
    if (session === null) router.replace("/login");
  }, [session, router]);

  let body: ReactNode;
  if (!session || (!me && !meError)) body = <p className="text-zinc-500">{t.loading}</p>;
  else if (meError) body = <ErrorBox message={meError} />;
  else if (!membership) body = <CreateTenant />;
  else body = children(membership.tenant.id);

  return (
    <div className="flex min-h-full flex-1 flex-col">
      <header className="border-b border-zinc-200 dark:border-zinc-800">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-4 px-4 py-3">
          <span className="font-semibold">{t.appName}</span>
          <nav className="flex gap-1 text-sm">
            {[
              ...NAV,
              ...(membership?.permissions.some((p) =>
                (INTEGRATION_PERMISSIONS as readonly string[]).includes(p),
              )
                ? [{ href: "/integrations", key: "integrations" } as const]
                : []),
              ...(membership?.permissions.some((p) =>
                (ADMIN_PERMISSIONS as readonly string[]).includes(p),
              )
                ? [{ href: "/admin", key: "administration" } as const]
                : []),
            ].map((item) => {
              const active =
                item.href === "/" ? pathname === "/" : pathname.startsWith(item.href);
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  aria-current={active ? "page" : undefined}
                  className={`rounded px-3 py-1.5 ${
                    active
                      ? "bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900"
                      : "hover:bg-zinc-100 dark:hover:bg-zinc-800"
                  }`}
                >
                  {t[item.key]}
                </Link>
              );
            })}
          </nav>
          <div className="ml-auto flex items-center gap-3 text-sm">
            {me && me.tenants.length > 1 && membership ? (
              <label className="flex items-center gap-2">
                <span className="text-zinc-500">{t.tenant}</span>
                <select
                  className="rounded border border-zinc-300 bg-transparent px-2 py-1 dark:border-zinc-700"
                  value={membership.tenant.id}
                  onChange={(event) => setTenantId(event.target.value)}
                >
                  {me.tenants.map((m) => (
                    <option key={m.tenant.id} value={m.tenant.id}>
                      {m.tenant.name}
                    </option>
                  ))}
                </select>
              </label>
            ) : (
              membership && <span className="text-zinc-500">{membership.tenant.name}</span>
            )}
            {membership?.tenant.agent_paused && (
              <span className="rounded bg-amber-100 px-2 py-0.5 text-amber-900">
                {t.agentPaused}
              </span>
            )}
            <LocaleSelect />
            <button
              type="button"
              className="rounded px-2 py-1 hover:bg-zinc-100 dark:hover:bg-zinc-800"
              onClick={() => signOut().then(() => router.replace("/login"))}
            >
              {t.signOut}
            </button>
          </div>
        </div>
      </header>
      <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-6">{body}</main>
    </div>
  );
}

export function ErrorBox({ message, onRetry }: { message: string; onRetry?: () => void }) {
  const { t } = useApp();
  return (
    <div role="alert" className="rounded border border-red-300 bg-red-50 p-3 text-sm text-red-900">
      {message}
      {onRetry && (
        <button type="button" className="ml-3 underline" onClick={onRetry}>
          {t.retry}
        </button>
      )}
    </div>
  );
}

// Erreur d'une action. Une action sensible refusée faute d'authentification récente propose de
// se reconnecter (chapitre 2).
export function ActionError({ error }: { error: unknown }) {
  const { t, signOut } = useApp();
  const router = useRouter();
  if (error instanceof ApiError && error.status === 401) {
    return (
      <div role="alert" className="rounded border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">
        {t.recentAuthRequired}
        <button
          type="button"
          className="ml-3 underline"
          onClick={() => signOut().then(() => router.replace("/login"))}
        >
          {t.signInAgain}
        </button>
      </div>
    );
  }
  return <ErrorBox message={error instanceof Error ? error.message : String(error)} />;
}

// Premier tenant de l'utilisateur (inscription, F-01).
function CreateTenant() {
  const { t, reloadMe, setTenantId } = useApp();
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [error, setError] = useState<unknown>(null);
  const input = "w-full rounded border border-zinc-300 bg-transparent px-3 py-2 dark:border-zinc-700";
  return (
    <form
      className="max-w-md space-y-3"
      onSubmit={async (event) => {
        event.preventDefault();
        setError(null);
        try {
          const created = unwrap(await api.POST("/v1/tenants", { body: { name, slug } }));
          setTenantId(created.tenant.id);
          reloadMe();
        } catch (reason) {
          setError(reason);
        }
      }}
    >
      <p>{t.noTenant}</p>
      <h1 className="text-xl font-semibold">{t.createTenant}</h1>
      <label className="block space-y-1 text-sm">
        <span>{t.tenantName}</span>
        <input className={input} required value={name} onChange={(e) => setName(e.target.value)} />
      </label>
      <label className="block space-y-1 text-sm">
        <span>{t.tenantSlug}</span>
        <input
          className={input}
          required
          pattern="[a-z0-9][a-z0-9-]{1,62}"
          value={slug}
          onChange={(e) => setSlug(e.target.value)}
        />
      </label>
      <button
        type="submit"
        className="rounded bg-zinc-900 px-3 py-2 text-white dark:bg-zinc-100 dark:text-zinc-900"
      >
        {t.create}
      </button>
      {error !== null && <ActionError error={error} />}
    </form>
  );
}
