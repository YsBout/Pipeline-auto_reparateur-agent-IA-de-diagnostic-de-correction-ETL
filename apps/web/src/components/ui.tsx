"use client";

import Link from "next/link";
import { useSyncExternalStore, type ComponentType, type ReactNode, type SVGProps } from "react";

import { statusLabel } from "@/lib/i18n";

import { useApp } from "./app-context";

export type Tone = "neutral" | "brand" | "info" | "good" | "warning" | "critical";

const TONES: Record<Tone, string> = {
  neutral: "bg-zinc-100 text-zinc-700 ring-zinc-200 dark:bg-zinc-800 dark:text-zinc-300 dark:ring-zinc-700",
  brand: "bg-brand-soft text-brand-ink ring-brand/25",
  info: "bg-sky-50 text-sky-800 ring-sky-200 dark:bg-sky-950 dark:text-sky-200 dark:ring-sky-900",
  good: "bg-emerald-50 text-emerald-800 ring-emerald-200 dark:bg-emerald-950 dark:text-emerald-200 dark:ring-emerald-900",
  warning: "bg-amber-50 text-amber-900 ring-amber-200 dark:bg-amber-950/40 dark:text-amber-200 dark:ring-amber-900",
  critical: "bg-red-50 text-red-800 ring-red-200 dark:bg-red-950 dark:text-red-200 dark:ring-red-900",
};

const DOTS: Record<Tone, string> = {
  neutral: "bg-zinc-400",
  brand: "bg-brand",
  info: "bg-sky-500",
  good: "bg-emerald-500",
  warning: "bg-amber-500",
  critical: "bg-red-500",
};

// Pastille : le libellé porte le sens, la couleur ne fait que l'appuyer.
export function Badge({
  tone = "neutral",
  dot = false,
  children,
}: {
  tone?: Tone;
  dot?: boolean;
  children: ReactNode;
}) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${TONES[tone]}`}
    >
      {dot && <span className={`size-1.5 rounded-full ${DOTS[tone]}`} aria-hidden="true" />}
      {children}
    </span>
  );
}

export const STATUS_TONES: Record<string, Tone> = {
  open: "warning",
  diagnosed: "neutral",
  awaiting_validation: "brand",
  verifying: "neutral",
  resolved: "good",
  rejected: "neutral",
};

export function StatusBadge({ status }: { status: string }) {
  const { t } = useApp();
  return (
    <Badge tone={STATUS_TONES[status] ?? "neutral"} dot>
      {statusLabel(t, status)}
    </Badge>
  );
}

export function Skeleton({ className = "" }: { className?: string }) {
  return (
    <div
      aria-hidden="true"
      className={`animate-pulse rounded-md bg-zinc-200/70 dark:bg-zinc-800 ${className}`}
    />
  );
}

export function PageHeader({
  title,
  description,
  actions,
}: {
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0 space-y-1.5">
        <h1 className="text-[28px] font-semibold leading-tight tracking-tight">{title}</h1>
        {description && <p className="max-w-2xl text-sm leading-6 text-muted">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

// Bloc de contenu d'une page : titre, action éventuelle, puis le contenu.
export function Panel({
  title,
  description,
  action,
  children,
  className = "",
}: {
  title?: string;
  description?: string;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`min-w-0 rounded-2xl border bg-surface p-5 ${className}`}>
      {(title || action) && (
        <header className="mb-4 flex items-start justify-between gap-3">
          <div className="min-w-0">
            {title && <h2 className="text-[15px] font-medium">{title}</h2>}
            {description && <p className="mt-1 text-xs text-muted">{description}</p>}
          </div>
          {action}
        </header>
      )}
      {children}
    </section>
  );
}

export function EmptyState({
  icon: Icon,
  title,
  children,
}: {
  icon?: ComponentType<SVGProps<SVGSVGElement>>;
  title: string;
  children?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 rounded-xl bg-surface-muted/50 px-6 py-10 text-center">
      {Icon && (
        <span className="rounded-full bg-surface p-2.5 text-muted ring-1 ring-inset ring-line">
          <Icon className="size-5" />
        </span>
      )}
      <p className="text-sm font-medium">{title}</p>
      {children && <div className="max-w-sm text-sm text-muted">{children}</div>}
    </div>
  );
}

export function TextLink({ href, children }: { href: string; children: ReactNode }) {
  return (
    <Link
      href={href}
      className="inline-flex items-center gap-1 text-sm font-medium text-brand hover:underline"
    >
      {children}
    </Link>
  );
}

export type TabItem = {
  id: string;
  label: string;
  icon?: ComponentType<SVGProps<SVGSVGElement>>;
  content: ReactNode;
};

function subscribeHash(onChange: () => void): () => void {
  window.addEventListener("hashchange", onChange);
  return () => window.removeEventListener("hashchange", onChange);
}

// Onglets d'une page de réglages. L'onglet ouvert suit l'ancre de l'URL (#llm…) : un lien
// peut y mener directement, et le retour arrière du navigateur fonctionne.
export function Tabs({ items, label }: { items: TabItem[]; label: string }) {
  const hash = useSyncExternalStore(
    subscribeHash,
    () => window.location.hash.slice(1),
    () => "",
  );
  const current = items.find((item) => item.id === hash) ?? items[0];
  if (!current) return null;
  return (
    <div className="space-y-6">
      <div className="-mx-4 overflow-x-auto px-4 lg:mx-0 lg:px-0">
        <nav aria-label={label} className="flex w-max gap-1 border-b">
          {items.map(({ id, label: text, icon: Icon }) => {
            const active = id === current.id;
            return (
              <a
                key={id}
                href={`#${id}`}
                aria-current={active ? "page" : undefined}
                className={`-mb-px flex items-center gap-2 whitespace-nowrap border-b-2 px-3 py-2.5 text-sm font-medium transition-colors ${
                  active
                    ? "border-brand text-foreground"
                    : "border-transparent text-muted hover:border-line hover:text-foreground"
                }`}
              >
                {Icon && <Icon className={`size-4 ${active ? "text-brand" : ""}`} />}
                {text}
              </a>
            );
          })}
        </nav>
      </div>
      <div key={current.id} className="space-y-6">
        {current.content}
      </div>
    </div>
  );
}

export function CardSkeleton() {
  const { t } = useApp();
  return (
    <div className="space-y-3 rounded-2xl border bg-surface p-5" role="status" aria-label={t.loading}>
      <Skeleton className="h-5 w-48" />
      <Skeleton className="h-4 w-full" />
      <Skeleton className="h-4 w-5/6" />
      <Skeleton className="h-4 w-2/3" />
    </div>
  );
}
