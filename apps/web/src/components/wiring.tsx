"use client";

import { Fragment } from "react";

import type { Messages } from "@/lib/i18n";
import type { LinkState, NodeKey, WiringNode } from "@/lib/wiring";

import { useApp } from "./app-context";
import { ArrowRightIcon } from "./icons";

export const NODE_LABELS: Record<NodeKey, keyof Messages> = {
  orchestrator: "nodeOrchestrator",
  source: "nodeSource",
  repository: "nodeRepository",
  agent: "nodeAgent",
};

const STATE_LABELS: Record<LinkState, keyof Messages> = {
  ok: "linkOk",
  error: "linkError",
  unknown: "linkUnknown",
  paused: "linkPaused",
  missing: "linkMissing",
  hidden: "linkHidden",
};

// Point d'état : plein quand le maillon est connu, cerclé quand il manque ou reste à vérifier.
const DOTS: Record<LinkState, string> = {
  ok: "bg-emerald-500",
  error: "bg-red-500",
  paused: "bg-amber-500",
  unknown: "border border-[var(--neutral-1)]",
  missing: "border border-dashed border-[var(--neutral-1)]",
  hidden: "bg-line",
};

export function StateDot({ state, className = "" }: { state: LinkState; className?: string }) {
  return <span className={`inline-block size-2 shrink-0 rounded-full ${DOTS[state]} ${className}`} aria-hidden="true" />;
}

function nodeValue(t: Messages, node: WiringNode): string {
  if (node.key === "agent") return node.value === "0" ? t.autonomy0 : t.autonomy1;
  return node.value ?? (node.state === "missing" ? t.wireHint : "—");
}

// L'agent n'est pas « relié » : il est actif, en observation ou en pause.
function stateLabel(t: Messages, node: WiringNode): string {
  if (node.key === "agent") return node.state === "paused" ? t.paused : node.state === "ok" ? t.active : t.observation;
  return t[STATE_LABELS[node.state]];
}

function nodeDetail(t: Messages, node: WiringNode): string | null {
  if (node.key === "agent") return node.state === "paused" ? (node.detail === "tenant" ? t.tenantStopped : t.linkPaused) : null;
  if (node.key === "repository" && node.detail === "local") return t.localFolder;
  if (node.key === "repository" && node.state === "error") return t.repoNotInApp;
  return node.detail;
}

// Le raccordement du pipeline, maillon par maillon : ce qui est relié, ce qui est en panne,
// ce qui manque. Le moment de la fiche : on voit d'un coup d'œil ce qui empêche l'agent d'agir.
export function WiringDiagram({ nodes }: { nodes: WiringNode[] }) {
  const { t } = useApp();
  return (
    <ol className="grid gap-3 lg:grid-cols-[1fr_auto_1fr_auto_1fr_auto_1fr] lg:items-stretch">
      {nodes.map((node, index) => {
        const missing = node.state === "missing" || node.state === "hidden";
        return (
          <Fragment key={node.key}>
            {index > 0 && (
              <li aria-hidden="true" className="hidden items-center text-[var(--neutral-1)] lg:flex">
                <ArrowRightIcon className="size-4" />
              </li>
            )}
            <li
              className={`min-w-0 rounded-lg p-4 ${
                missing ? "border border-dashed" : "border bg-surface-muted/40"
              } ${node.state === "error" ? "border-red-500/40" : ""}`}
            >
              <p className="flex items-center gap-2 text-xs text-muted">
                <StateDot state={node.state} />
                {t[NODE_LABELS[node.key]]}
                <span className="ml-auto">{stateLabel(t, node)}</span>
              </p>
              <p className={`mt-2 truncate text-sm font-medium ${missing ? "text-muted" : ""}`} title={nodeValue(t, node)}>
                {nodeValue(t, node)}
              </p>
              {nodeDetail(t, node) && (
                <p
                  className={`mt-1 line-clamp-2 font-mono text-xs ${
                    node.state === "error" ? "text-red-700 dark:text-red-400" : "text-muted"
                  }`}
                >
                  {nodeDetail(t, node)}
                </p>
              )}
            </li>
          </Fragment>
        );
      })}
    </ol>
  );
}

// Version de liste : quatre points, dans l'ordre du schéma.
export function WiringDots({ nodes }: { nodes: WiringNode[] }) {
  const { t } = useApp();
  const label = nodes.map((n) => `${t[NODE_LABELS[n.key]]} : ${stateLabel(t, n)}`).join(" · ");
  return (
    <span className="inline-flex items-center gap-1.5" role="img" aria-label={label} title={label}>
      {nodes.map((node) => (
        <StateDot key={node.key} state={node.state} />
      ))}
    </span>
  );
}
