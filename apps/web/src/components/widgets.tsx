"use client";

import { parseDiff } from "@/lib/diff";
import { riskLabel } from "@/lib/i18n";

import { useApp } from "./app-context";

const LINE_STYLE = {
  file: "text-zinc-500",
  hunk: "text-sky-700 dark:text-sky-400",
  added: "bg-emerald-50 text-emerald-900 dark:bg-emerald-950 dark:text-emerald-200",
  removed: "bg-red-50 text-red-900 dark:bg-red-950 dark:text-red-200",
  context: "",
} as const;

export function DiffView({ diff }: { diff: string }) {
  return (
    <pre className="overflow-x-auto rounded border border-zinc-200 text-xs leading-5 dark:border-zinc-800">
      {parseDiff(diff).map((line, index) => (
        <div key={index} className={`px-3 ${LINE_STYLE[line.kind]}`}>
          {line.text || " "}
        </div>
      ))}
    </pre>
  );
}

const RISK_STYLE: Record<string, string> = {
  low: "bg-emerald-100 text-emerald-900",
  medium: "bg-amber-100 text-amber-900",
  high: "bg-red-100 text-red-900",
};

export function RiskBadge({ level }: { level: string | null | undefined }) {
  const { t } = useApp();
  return (
    <span
      className={`rounded px-2 py-0.5 text-xs font-medium ${
        RISK_STYLE[level ?? ""] ?? "bg-zinc-100 text-zinc-700"
      }`}
    >
      {t.risk} {riskLabel(t, level)}
    </span>
  );
}

type Check = { name?: string; passed?: boolean | null; detail?: string };

export function ChecksTable({ checks }: { checks: Check[] }) {
  const { t } = useApp();
  return (
    <table className="w-full text-left text-sm">
      <tbody>
        {checks.map((check, index) => (
          <tr key={index} className="border-t border-zinc-100 dark:border-zinc-800">
            <td className="py-1 pr-3 font-mono text-xs">{check.name}</td>
            <td className="py-1 pr-3">
              {check.passed === true ? (
                <span className="text-emerald-700">✓ {t.checkPassed}</span>
              ) : check.passed === false ? (
                <span className="text-red-700">✗ {t.checkFailed}</span>
              ) : (
                <span className="text-zinc-500">{t.checkSkipped}</span>
              )}
            </td>
            <td className="py-1 text-zinc-600 dark:text-zinc-400">{check.detail}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

// Explication du diagnostic par le LLM (F-13), signalée comme telle : elle complète la cause des
// règles sans la remplacer.
export function Explanation({ text }: { text: string | null | undefined }) {
  const { t } = useApp();
  if (!text) return null;
  return (
    <figure className="border-l-2 border-sky-300 pl-3 text-sm dark:border-sky-700">
      <blockquote>{text}</blockquote>
      <figcaption className="mt-1 text-xs text-zinc-500">{t.explainedByModel}</figcaption>
    </figure>
  );
}

export function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="space-y-2">
      <h3 className="text-sm font-semibold uppercase tracking-wide text-zinc-500">{title}</h3>
      {children}
    </section>
  );
}
