"use client";

import { useState, type ReactNode } from "react";

import { ApiError, errorMessage } from "@/lib/api/client";

// Commandes : même hauteur (36 px), même rayon (10 px), sans ombre ; la couleur ne marque que
// l'action principale, une validation ou une destruction.
const CONTROL =
  "inline-flex h-9 items-center justify-center gap-1.5 whitespace-nowrap rounded-[10px] px-3.5 text-sm font-medium transition-colors disabled:pointer-events-none disabled:opacity-40";
export const button = `${CONTROL} border bg-surface hover:bg-surface-muted`;
export const primary = `${CONTROL} bg-brand text-white hover:bg-brand-strong dark:text-zinc-950`;
export const danger = `${CONTROL} bg-red-600 text-white hover:bg-red-700`;
// Action destructrice discrète d'une ligne de liste : du texte, pas un bouton du même poids
// que « Vérifier » ou « Modifier ».
export const quietDanger =
  "rounded-lg px-2 py-1 text-sm font-medium text-red-700 transition-colors hover:bg-red-500/10 disabled:opacity-40 dark:text-red-400";
export const dangerOutline = `${CONTROL} border border-red-200 bg-surface text-red-700 hover:bg-red-50 dark:border-red-900/70 dark:text-red-300 dark:hover:bg-red-950/60`;
export const approve = `${CONTROL} bg-emerald-600 text-white hover:bg-emerald-700`;
export const input =
  "h-9 rounded-[10px] border bg-surface px-3 text-sm outline-none transition-[border-color,box-shadow] placeholder:text-muted focus:border-brand focus:ring-3 focus:ring-brand/15";

// Tableaux des pages de réglages : en-tête discret, lignes séparées, survol.
export const thead = "bg-foreground/[0.02] text-xs font-medium text-muted";
export const th = "px-3 py-2.5 font-medium";
export const tr = "border-t transition-colors hover:bg-foreground/[0.02]";
export const td = "px-3 py-2.5 align-middle";

export function DataTable({ dense = false, children }: { dense?: boolean; children: ReactNode }) {
  return (
    <div className="-mx-5 overflow-x-auto border-y sm:mx-0 sm:rounded-xl sm:border">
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
    <section className="min-w-0 space-y-4 rounded-2xl border bg-surface p-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <h2 className="text-base font-medium">{title}</h2>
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
      <span className="block font-medium">{label}</span>
      {children}
    </label>
  );
}

// Interrupteur, à la place d'une case à cocher pour un réglage qui s'active ou se coupe.
export function Switch({
  checked,
  onChange,
  label,
  disabled = false,
}: {
  checked: boolean;
  onChange: (value: boolean) => void;
  label: string;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={`relative inline-flex h-6 w-10 shrink-0 items-center rounded-full transition-colors disabled:opacity-40 ${
        checked ? "bg-emerald-600 dark:bg-emerald-500" : "bg-zinc-300 dark:bg-zinc-700"
      }`}
    >
      <span
        aria-hidden="true"
        className={`absolute size-5 rounded-full bg-white shadow-sm transition-transform ${
          checked ? "translate-x-[18px]" : "translate-x-0.5"
        }`}
      />
    </button>
  );
}

// Liste groupée de réglages : des lignes séparées par un filet dans un même bloc.
export function SettingsGroup({ children }: { children: ReactNode }) {
  return <div className="divide-y overflow-hidden rounded-xl border">{children}</div>;
}

// Une ligne de réglage : le libellé et son aide à gauche, la commande à droite.
export function SettingRow({
  label,
  help,
  children,
}: {
  label: ReactNode;
  help?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="flex items-center justify-between gap-6 px-4 py-3">
      <div className="min-w-0 space-y-0.5">
        <div className="text-sm font-medium">{label}</div>
        {help && <div className="text-xs leading-5 text-muted">{help}</div>}
      </div>
      <div className="shrink-0">{children}</div>
    </div>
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
