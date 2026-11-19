"use client";

import { diffFiles, parseDiff } from "@/lib/diff";
import { riskLabel } from "@/lib/i18n";

import { useApp } from "./app-context";
import { CheckIcon, XCircleIcon } from "./icons";
import { Badge, type Tone } from "./ui";

const ROW_STYLE = {
  added: "bg-emerald-500/10",
  removed: "bg-red-500/10",
  context: "",
} as const;

const SIGNS = { added: "+", removed: "−", context: " " } as const;

// Le correctif tel qu'on le relit : le fichier en tête, les numéros de ligne avant et après,
// un signe par ligne ; les blocs séparés par un filet discret.
export function DiffView({ diff }: { diff: string }) {
  const lines = parseDiff(diff);
  const files = diffFiles(lines);
  return (
    <div className="overflow-hidden rounded-lg border bg-surface">
      {files.length > 0 && (
        <p className="border-b bg-surface-muted/60 px-3 py-2 font-mono text-xs text-muted">{files.join(", ")}</p>
      )}
      <pre className="overflow-x-auto py-1 font-mono text-xs leading-5">
        {lines.map((line, index) => {
          if (line.kind === "file") return null;
          if (line.kind === "hunk")
            return index > 2 ? <div key={index} className="my-1 border-t border-dashed" aria-hidden="true" /> : null;
          return (
            <div key={index} className={`flex ${ROW_STYLE[line.kind]}`}>
              <span className="w-10 shrink-0 select-none pr-2 text-right tabular-nums text-muted/70">{line.oldLine ?? ""}</span>
              <span className="w-10 shrink-0 select-none pr-2 text-right tabular-nums text-muted/70">{line.newLine ?? ""}</span>
              <span
                className={`w-5 shrink-0 select-none text-center ${
                  line.kind === "added"
                    ? "text-emerald-700 dark:text-emerald-400"
                    : line.kind === "removed"
                      ? "text-red-700 dark:text-red-400"
                      : ""
                }`}
              >
                {SIGNS[line.kind]}
              </span>
              <span className="pr-3">{line.text.slice(1) || " "}</span>
            </div>
          );
        })}
      </pre>
    </div>
  );
}

const RISK_TONES: Record<string, Tone> = { low: "good", medium: "warning", high: "critical" };

export function RiskBadge({ level }: { level: string | null | undefined }) {
  const { t } = useApp();
  return (
    <Badge tone={RISK_TONES[level ?? ""] ?? "neutral"} dot>
      {t.risk} {riskLabel(t, level)}
    </Badge>
  );
}

type Check = { name?: string; passed?: boolean | null; detail?: string };

export function ChecksTable({ checks }: { checks: Check[] }) {
  const { t } = useApp();
  return (
    <table className="w-full text-left text-sm">
      <tbody>
        {checks.map((check, index) => (
          <tr key={index} className="border-t">
            <td className="py-1.5 pr-3 font-mono text-xs">{check.name}</td>
            <td className="whitespace-nowrap py-1.5 pr-3">
              {check.passed === true ? (
                <span className="inline-flex items-center gap-1.5 text-emerald-700 dark:text-emerald-400">
                  <CheckIcon className="size-4" />
                  {t.checkPassed}
                </span>
              ) : check.passed === false ? (
                <span className="inline-flex items-center gap-1.5 text-red-700 dark:text-red-400">
                  <XCircleIcon className="size-4" />
                  {t.checkFailed}
                </span>
              ) : (
                <span className="inline-flex items-center gap-1.5 text-muted">
                  <span className="grid size-4 place-items-center" aria-hidden="true">
                    <span className="h-px w-2.5 bg-current" />
                  </span>
                  {t.checkSkipped}
                </span>
              )}
            </td>
            <td className="py-1.5 text-muted">{check.detail}</td>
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
    <figure className="border-l-2 border-line pl-3 text-sm">
      <blockquote>{text}</blockquote>
      <figcaption className="mt-1 text-xs text-muted">{t.explainedByModel}</figcaption>
    </figure>
  );
}

export function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="space-y-2">
      <h3 className="text-sm font-medium text-foreground">{title}</h3>
      {children}
    </section>
  );
}
