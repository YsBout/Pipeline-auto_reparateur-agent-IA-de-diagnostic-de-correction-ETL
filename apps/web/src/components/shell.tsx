"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState, type ComponentType, type ReactNode, type SVGProps } from "react";

import { api, ApiError, unwrap } from "@/lib/api/client";
import { sessionAal, verifiedFactor } from "@/lib/auth";
import { LOCALES, type Locale, type Messages } from "@/lib/i18n";

import { useApp } from "./app-context";
import { button, input, primary } from "./forms";
import {
  ChevronsUpDownIcon,
  CloseIcon,
  DashboardIcon,
  IncidentIcon,
  LockIcon,
  LogOutIcon,
  MenuIcon,
  PipelineIcon,
  PlugIcon,
  ShieldIcon,
  ValidationIcon,
} from "./icons";
import { ThemeToggle } from "./theme";
import { Skeleton } from "./ui";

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

type NavItem = {
  href: string;
  key: keyof Messages;
  icon: ComponentType<SVGProps<SVGSVGElement>>;
};

// Pilotage au quotidien, puis configuration (selon les permissions).
const OPERATE: NavItem[] = [
  { href: "/", key: "dashboard", icon: DashboardIcon },
  { href: "/validations", key: "validations", icon: ValidationIcon },
  { href: "/incidents", key: "incidents", icon: IncidentIcon },
  { href: "/pipelines", key: "pipelines", icon: PipelineIcon },
];

export function LocaleSelect() {
  const { locale, setLocale, t } = useApp();
  return (
    <label className="flex items-center gap-2 text-sm">
      <span className="sr-only">{t.language}</span>
      <select
        className={`${input} h-8 px-2`}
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

export function Logo() {
  return (
    <span
      aria-hidden="true"
      className="grid size-8 shrink-0 place-items-center rounded-lg bg-foreground text-background"
    >
      <svg viewBox="0 0 24 24" className="size-4" fill="none" stroke="currentColor" strokeWidth={2.25} strokeLinecap="round" strokeLinejoin="round">
        <path d="M4 12h4l2-5 4 10 2-5h4" />
      </svg>
    </span>
  );
}

function NavLinks({ onNavigate }: { onNavigate?: () => void }) {
  const { t, membership } = useApp();
  const pathname = usePathname();
  const permissions = membership?.permissions ?? [];
  const configure: NavItem[] = [
    ...(permissions.some((p) => (INTEGRATION_PERMISSIONS as readonly string[]).includes(p))
      ? [{ href: "/integrations", key: "integrations", icon: PlugIcon } as const]
      : []),
    ...(permissions.some((p) => (ADMIN_PERMISSIONS as readonly string[]).includes(p))
      ? [{ href: "/admin", key: "administration", icon: ShieldIcon } as const]
      : []),
  ];
  const group = (title: string, items: NavItem[]) =>
    items.length > 0 && (
      <div className="space-y-0.5">
        <p className="px-3 pb-2 text-xs font-medium text-muted">{title}</p>
        {items.map(({ href, key, icon: Icon }) => {
          const active = href === "/" ? pathname === "/" : pathname.startsWith(href);
          return (
            <Link
              key={href}
              href={href}
              onClick={onNavigate}
              aria-current={active ? "page" : undefined}
              className={`group flex h-9 items-center gap-2.5 rounded-[10px] px-3 text-sm transition-colors ${
                active
                  ? "bg-foreground/[0.06] font-medium text-foreground dark:bg-foreground/[0.08]"
                  : "text-muted hover:bg-foreground/[0.04] hover:text-foreground"
              }`}
            >
              <Icon className={`size-4 ${active ? "text-foreground" : "text-muted group-hover:text-foreground"}`} />
              {t[key]}
            </Link>
          );
        })}
      </div>
    );
  return (
    <nav aria-label={t.mainNavigation} className="space-y-6">
      {group(t.navOperate, OPERATE)}
      {group(t.navConfigure, configure)}
    </nav>
  );
}

function TenantSwitcher() {
  const { t, me, membership, setTenantId } = useApp();
  if (!membership) return null;
  const initials = membership.tenant.name.slice(0, 2).toUpperCase();
  const several = (me?.tenants.length ?? 0) > 1;
  return (
    <div className="relative flex items-center gap-3 rounded-xl px-2 py-2 transition-colors hover:bg-foreground/[0.04]">
      <span className="grid size-8 shrink-0 place-items-center rounded-lg bg-foreground/[0.07] text-xs font-medium">
        {initials}
      </span>
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm font-medium">{membership.tenant.name}</p>
        <p className="truncate text-xs text-muted">{t.workspace}</p>
      </div>
      {several && me && (
        <>
          <ChevronsUpDownIcon className="size-4 shrink-0 text-muted" />
          <label className="absolute inset-0 cursor-pointer">
            <span className="sr-only">{t.workspace}</span>
            <select
              className="size-full cursor-pointer opacity-0"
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
        </>
      )}
    </div>
  );
}

function Sidebar({ onNavigate }: { onNavigate?: () => void }) {
  const { t } = useApp();
  return (
    <div className="flex h-full flex-col gap-8 p-3">
      <Link href="/" onClick={onNavigate} className="flex h-10 items-center gap-2.5 px-2">
        <Logo />
        <span className="text-sm font-medium leading-tight">{t.appName}</span>
      </Link>
      <div className="flex-1 overflow-y-auto">
        <NavLinks onNavigate={onNavigate} />
      </div>
      <div className="border-t pt-3">
        <TenantSwitcher />
      </div>
    </div>
  );
}

// État de l'agent pour tout le tenant : l'arrêt d'urgence doit se voir partout. Le point d'état
// est la signature de la plateforme : vert, l'agent travaille ; ambre, il est arrêté.
function AgentStatus() {
  const { t, membership } = useApp();
  if (!membership) return null;
  const paused = membership.tenant.agent_paused;
  return (
    <span
      role="status"
      className={`inline-flex h-8 items-center gap-2 px-2 text-xs font-medium ${
        paused ? "text-amber-800 dark:text-amber-300" : "text-muted"
      }`}
    >
      <span
        className={`size-2 rounded-full ${paused ? "bg-amber-500" : "bg-emerald-500"}`}
        aria-hidden="true"
      />
      <span className={paused ? "whitespace-nowrap" : "sr-only whitespace-nowrap sm:not-sr-only"}>
        {paused ? t.agentPaused : t.agentActive}
      </span>
    </span>
  );
}

// Menu du compte, derrière l'avatar : identité, apparence, langue, sécurité et déconnexion.
// Un seul point d'entrée au lieu de cinq commandes dans la barre.
function AccountMenu() {
  const { t, session, signOut } = useApp();
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && setOpen(false);
    const onClick = (event: MouseEvent) => {
      if (ref.current && !ref.current.contains(event.target as Node)) setOpen(false);
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("mousedown", onClick);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("mousedown", onClick);
    };
  }, [open]);
  const email = session?.email ?? "";
  const initial = (email[0] ?? "?").toUpperCase();
  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        title={t.accountMenu}
        onClick={() => setOpen((value) => !value)}
        className="grid size-8 place-items-center rounded-full bg-brand text-sm font-medium text-white transition-opacity hover:opacity-90 dark:text-zinc-950"
      >
        {initial}
        <span className="sr-only">{t.accountMenu}</span>
      </button>
      {open && (
        <div
          role="menu"
          className="absolute right-0 top-10 z-40 w-72 origin-top-right rounded-2xl border bg-surface p-2 shadow-xl shadow-zinc-950/10 dark:shadow-black/40"
        >
          <div className="flex items-center gap-3 px-2 py-2">
            <span className="grid size-9 shrink-0 place-items-center rounded-full bg-brand text-sm font-medium text-white dark:text-zinc-950">
              {initial}
            </span>
            <p className="min-w-0 truncate text-sm font-medium">{email}</p>
          </div>
          <div className="my-2 border-t" />
          <div className="flex items-center justify-between gap-3 px-2 py-1.5 text-sm">
            <span className="text-muted">{t.appearance}</span>
            <ThemeToggle />
          </div>
          <div className="flex items-center justify-between gap-3 px-2 py-1.5 text-sm">
            <span className="text-muted">{t.language}</span>
            <LocaleSelect />
          </div>
          <div className="my-2 border-t" />
          <Link
            href="/account"
            role="menuitem"
            onClick={() => setOpen(false)}
            className="flex h-9 items-center gap-2.5 rounded-[10px] px-2 text-sm transition-colors hover:bg-foreground/[0.05]"
          >
            <LockIcon className="size-4 text-muted" />
            {t.accountSecurity}
          </Link>
          <button
            type="button"
            role="menuitem"
            onClick={() => signOut().then(() => router.replace("/login"))}
            className="flex h-9 w-full items-center gap-2.5 rounded-[10px] px-2 text-sm transition-colors hover:bg-foreground/[0.05]"
          >
            <LogOutIcon className="size-4 text-muted" />
            {t.signOut}
          </button>
        </div>
      )}
    </div>
  );
}

// Cadre des pages connectées : redirige vers la connexion sans session, puis attend le tenant.
export function AppShell({
  children,
  allowUnmet = false,
}: {
  children: (tenantId: string) => ReactNode;
  // Page accessible même si la connexion ne remplit pas les exigences du tenant (F-02).
  allowUnmet?: boolean;
}) {
  const { t, session, me, meError, membership } = useApp();
  const router = useRouter();
  const [menuOpen, setMenuOpen] = useState(false);

  useEffect(() => {
    if (session === null) router.replace("/login");
  }, [session, router]);

  // Double authentification activée par l'utilisateur : la session doit être complétée par
  // un code avant d'aller plus loin (connexion par lien magique ou SSO comprise).
  const aal = sessionAal(session ?? null);
  useEffect(() => {
    if (!session || aal === "aal2") return;
    let cancelled = false;
    verifiedFactor()
      .then((factor) => {
        if (factor && !cancelled) router.replace("/login");
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [session, aal, router]);
  const unmet = !membership
    ? null
    : membership.require_mfa && aal !== "aal2"
      ? "mfa"
      : membership.require_sso && !me?.assurance.sso
        ? "sso"
        : null;

  // Le tiroir mobile se ferme avec Échap.
  useEffect(() => {
    if (!menuOpen) return;
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && setMenuOpen(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [menuOpen]);

  let body: ReactNode;
  if (!session || (!me && !meError)) body = <ShellSkeleton />;
  else if (meError) body = <ErrorBox message={meError} />;
  else if (!membership) body = <CreateTenant />;
  else if (membership.disabled) body = <SuspendedAccess />;
  else if (unmet && !allowUnmet) body = <UnmetRequirement kind={unmet} />;
  else body = children(membership.tenant.id);

  return (
    <div className="flex min-h-full flex-1">
      <a
        href="#contenu"
        className="sr-only z-50 rounded-lg bg-surface px-3 py-2 text-sm shadow focus:not-sr-only focus:fixed focus:left-3 focus:top-3"
      >
        {t.skipToContent}
      </a>
      <aside className="sticky top-0 hidden h-screen w-64 shrink-0 border-r bg-surface/70 lg:block">
        <Sidebar />
      </aside>
      {menuOpen && (
        <div className="fixed inset-0 z-40 lg:hidden" role="dialog" aria-modal="true" aria-label={t.mainNavigation}>
          <button
            type="button"
            className="absolute inset-0 bg-zinc-950/40 backdrop-blur-sm"
            aria-label={t.closeMenu}
            onClick={() => setMenuOpen(false)}
          />
          <div className="absolute inset-y-0 left-0 w-72 max-w-[85vw] border-r bg-surface shadow-xl">
            <button
              type="button"
              className="absolute right-3 top-4 rounded-md p-1.5 text-muted hover:bg-surface-muted"
              aria-label={t.closeMenu}
              onClick={() => setMenuOpen(false)}
            >
              <CloseIcon className="size-5" />
            </button>
            <Sidebar onNavigate={() => setMenuOpen(false)} />
          </div>
        </div>
      )}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 bg-background/80 backdrop-blur-md">
          <div className="flex h-14 items-center gap-3 px-4 lg:px-8">
            <button
              type="button"
              className="-ml-1 rounded-md p-1.5 text-muted hover:bg-surface-muted lg:hidden"
              aria-label={t.openMenu}
              aria-expanded={menuOpen}
              onClick={() => setMenuOpen(true)}
            >
              <MenuIcon className="size-5" />
            </button>
            <span className="truncate text-sm font-medium lg:hidden">{t.appName}</span>
            <div className="ml-auto flex items-center gap-2">
              <AgentStatus />
              <AccountMenu />
            </div>
          </div>
        </header>
        <main id="contenu" className="mx-auto w-full max-w-7xl flex-1 px-4 pb-12 pt-4 lg:px-10 lg:pt-6">
          {body}
        </main>
      </div>
    </div>
  );
}

// Adhésion suspendue (par un administrateur ou par l'utilisateur lui-même) : le membre garde son
// rôle, mais n'entre plus tant qu'un administrateur du tenant ne l'a pas réactivé.
function SuspendedAccess() {
  const { t, signOut } = useApp();
  const router = useRouter();
  return (
    <section className="mx-auto mt-8 max-w-lg space-y-3 rounded-2xl border bg-surface p-6 text-sm">
      <h1 className="flex items-center gap-2 text-base font-medium">
        <span className="size-2 rounded-full bg-amber-500" aria-hidden="true" />
        {t.accessSuspendedTitle}
      </h1>
      <p className="text-muted">{t.accessSuspendedHelp}</p>
      <button
        type="button"
        className={button}
        onClick={() => signOut().then(() => router.replace("/login"))}
      >
        {t.signOut}
      </button>
    </section>
  );
}

// Le tenant exige une connexion plus forte que celle en cours (F-02).
function UnmetRequirement({ kind }: { kind: "mfa" | "sso" }) {
  const { t, signOut } = useApp();
  const router = useRouter();
  return (
    <section className="mx-auto max-w-lg space-y-3 rounded-xl border border-amber-200 bg-amber-50 p-6 text-sm text-amber-950 dark:border-amber-900 dark:bg-amber-950/40 dark:text-amber-100">
      <h1 className="text-base font-semibold">{kind === "mfa" ? t.mfaRequiredTitle : t.ssoRequiredTitle}</h1>
      <p>{kind === "mfa" ? t.mfaRequiredHelp : t.ssoRequiredHelp}</p>
      {kind === "mfa" ? (
        <Link href="/account" className="inline-block font-medium underline">
          {t.mfaEnable}
        </Link>
      ) : (
        <button
          type="button"
          className="font-medium underline"
          onClick={() => signOut().then(() => router.replace("/login"))}
        >
          {t.ssoSignInAgain}
        </button>
      )}
    </section>
  );
}

function ShellSkeleton() {
  const { t } = useApp();
  return (
    <div className="space-y-6" role="status" aria-label={t.loading}>
      <Skeleton className="h-8 w-56" />
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {[0, 1, 2, 3].map((i) => (
          <Skeleton key={i} className="h-28" />
        ))}
      </div>
      <Skeleton className="h-72" />
    </div>
  );
}

// Erreurs réseau du navigateur (« Failed to fetch »…) : un message lisible plutôt que le texte
// technique, propre à chaque navigateur.
const NETWORK_ERRORS = /^(Failed to fetch|NetworkError|Load failed|network error)/i;

export function ErrorBox({ message, onRetry }: { message: string; onRetry?: () => void }) {
  const { t } = useApp();
  if (NETWORK_ERRORS.test(message)) message = t.networkError;
  return (
    <div
      role="alert"
      className="rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-900 dark:border-red-900 dark:bg-red-950 dark:text-red-200"
    >
      {message}
      {onRetry && (
        <button type="button" className="ml-3 font-medium underline" onClick={onRetry}>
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
      <div
        role="alert"
        className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-900 dark:bg-amber-950/40 dark:text-amber-200"
      >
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
  return (
    <form
      className="mx-auto mt-8 max-w-md space-y-4 rounded-2xl border bg-surface p-6"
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
      <div className="space-y-1">
        <h1 className="text-xl font-semibold tracking-tight">{t.createTenant}</h1>
        <p className="text-sm text-muted">{t.noTenant}</p>
      </div>
      <label className="block space-y-1 text-sm">
        <span>{t.tenantName}</span>
        <input className={`${input} w-full`} required value={name} onChange={(e) => setName(e.target.value)} />
      </label>
      <label className="block space-y-1 text-sm">
        <span>{t.tenantSlug}</span>
        <input
          className={`${input} w-full`}
          required
          pattern="[a-z0-9][a-z0-9-]{1,62}"
          value={slug}
          onChange={(e) => setSlug(e.target.value)}
        />
      </label>
      <button type="submit" className={`${primary} w-full`}>
        {t.create}
      </button>
      {error !== null && <ActionError error={error} />}
    </form>
  );
}
