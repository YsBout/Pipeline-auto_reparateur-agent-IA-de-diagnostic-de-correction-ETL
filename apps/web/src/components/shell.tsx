"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, type ReactNode } from "react";

import { LOCALES, type Locale } from "@/lib/i18n";

import { useApp } from "./app-context";

const NAV = [
  { href: "/", key: "dashboard" },
  { href: "/validations", key: "validations" },
  { href: "/incidents", key: "incidents" },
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
  else if (!membership) body = <p>{t.noTenant}</p>;
  else body = children(membership.tenant.id);

  return (
    <div className="flex min-h-full flex-1 flex-col">
      <header className="border-b border-zinc-200 dark:border-zinc-800">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-4 px-4 py-3">
          <span className="font-semibold">{t.appName}</span>
          <nav className="flex gap-1 text-sm">
            {NAV.map((item) => {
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
