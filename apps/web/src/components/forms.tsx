"use client";

import { useState, type ReactNode } from "react";

import { ApiError, errorMessage } from "@/lib/api/client";

export const button =
  "rounded border border-zinc-300 px-3 py-1.5 text-sm disabled:opacity-50 dark:border-zinc-700";
export const primary =
  "rounded bg-zinc-900 px-3 py-1.5 text-sm text-white disabled:opacity-50 dark:bg-zinc-100 dark:text-zinc-900";
export const danger = "rounded bg-red-700 px-3 py-1.5 text-sm text-white disabled:opacity-50";
export const input = "rounded border border-zinc-300 bg-transparent px-2 py-1 dark:border-zinc-700";

export function Card({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-4 rounded border border-zinc-200 p-4 dark:border-zinc-800">
      <h2 className="text-lg font-semibold">{title}</h2>
      {children}
    </section>
  );
}

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="block space-y-1 text-sm">
      <span className="block text-zinc-600 dark:text-zinc-400">{label}</span>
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
