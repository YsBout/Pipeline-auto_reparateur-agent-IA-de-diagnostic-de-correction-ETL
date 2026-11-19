"use client";

import { useState, type ReactNode } from "react";

import { ApiError, errorMessage } from "@/lib/api/client";

export const button =
  "inline-flex items-center justify-center gap-1.5 rounded-lg border bg-surface px-3 py-1.5 text-sm font-medium shadow-sm transition-colors hover:bg-surface-muted disabled:pointer-events-none disabled:opacity-50";
export const primary =
  "inline-flex items-center justify-center gap-1.5 rounded-lg bg-brand px-3 py-1.5 text-sm font-medium text-white shadow-sm transition-colors hover:bg-brand-strong disabled:pointer-events-none disabled:opacity-50 dark:text-zinc-950";
export const danger =
  "inline-flex items-center justify-center gap-1.5 rounded-lg bg-red-600 px-3 py-1.5 text-sm font-medium text-white shadow-sm transition-colors hover:bg-red-700 disabled:pointer-events-none disabled:opacity-50";
// Action destructrice discrète d'une ligne de liste : du texte, pas un bouton du même poids
// que « Vérifier » ou « Modifier ».
export const quietDanger =
  "rounded-md px-2 py-1 text-sm font-medium text-red-700 transition-colors hover:bg-red-500/10 disabled:opacity-50 dark:text-red-400";
export const dangerOutline =
  "inline-flex items-center justify-center gap-1.5 rounded-lg border border-red-200 bg-surface px-3 py-1.5 text-sm font-medium text-red-700 shadow-sm transition-colors hover:bg-red-50 disabled:pointer-events-none disabled:opacity-50 dark:border-red-900 dark:text-red-300 dark:hover:bg-red-950";
export const approve =
  "inline-flex items-center justify-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-sm font-medium text-white shadow-sm transition-colors hover:bg-emerald-700 disabled:pointer-events-none disabled:opacity-50";
export const input =
  "rounded-lg border bg-surface px-2.5 py-1.5 text-sm shadow-sm outline-none transition-shadow placeholder:text-muted focus:border-brand focus:ring-2 focus:ring-brand/20";

// Tableaux des pages de réglages : en-tête discret, lignes séparées, survol.
export const thead = "bg-surface-muted/60 text-xs font-medium text-muted";
export const th = "px-3 py-2.5 font-medium";
export const tr = "border-t transition-colors hover:bg-surface-muted/40";
export const td = "px-3 py-2.5 align-middle";

export function DataTable({ dense = false, children }: { dense?: boolean; children: ReactNode }) {
  return (
    <div className="-mx-5 overflow-x-auto border-y sm:mx-0 sm:rounded-lg sm:border">
      <table className={`w-full text-left ${dense ? "text-xs" : "text-sm"}`}>{children}</table>
    </div>
  );
}

export function Card({
  title,
  description,
  actions,
  children,
}: {
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="min-w-0 space-y-4 rounded-xl border bg-surface p-5 shadow-sm">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <h2 className="text-base font-semibold">{title}</h2>
          {description && <p className="text-sm text-muted">{description}</p>}
        </div>
        {actions}
      </header>
      {children}
    </section>
  );
}

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="block space-y-1 text-sm">
      <span className="block font-medium text-zinc-700 dark:text-zinc-300">{label}</span>
      {children}
    </label>
  );
}

// Action asynchrone avec son erreur ; `busy` empêche le double envoi.
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [done, setDone] = useState(false);
  async function run(action: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    setDone(false);
    try {
      await action();
      setDone(true);
    } catch (reason) {
      setError(reason);
    } finally {
      setBusy(false);
    }
  }
  return { busy, error, done, run };
}

// Réponse sans corps (204) : seule l'erreur éventuelle compte.
export function ensureOk(result: { error?: unknown; response: Response }): void {
  if (!result.response.ok) {
    throw new ApiError(result.response.status, errorMessage(result.error, result.response.status));
  }
}
