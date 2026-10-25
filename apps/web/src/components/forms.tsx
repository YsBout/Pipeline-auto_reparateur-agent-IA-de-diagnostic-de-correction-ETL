"use client";

import { useState, type ReactNode } from "react";

import { ApiError, errorMessage } from "@/lib/api/client";

export const button =
  "inline-flex items-center justify-center gap-1.5 rounded-lg border bg-surface px-3 py-1.5 text-sm font-medium shadow-sm transition-colors hover:bg-surface-muted disabled:pointer-events-none disabled:opacity-50";
export const primary =
  "inline-flex items-center justify-center gap-1.5 rounded-lg bg-brand px-3 py-1.5 text-sm font-medium text-white shadow-sm transition-colors hover:bg-indigo-700 disabled:pointer-events-none disabled:opacity-50 dark:text-zinc-950 dark:hover:bg-indigo-300";
export const danger =
  "inline-flex items-center justify-center gap-1.5 rounded-lg bg-red-600 px-3 py-1.5 text-sm font-medium text-white shadow-sm transition-colors hover:bg-red-700 disabled:pointer-events-none disabled:opacity-50";
export const input =
  "rounded-lg border bg-surface px-2.5 py-1.5 text-sm shadow-sm outline-none transition-shadow placeholder:text-muted focus:border-brand focus:ring-2 focus:ring-brand/20";

export function Card({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-4 rounded-xl border bg-surface p-5 shadow-sm">
      <h2 className="text-base font-semibold">{title}</h2>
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
