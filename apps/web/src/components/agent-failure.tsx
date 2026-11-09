"use client";

import Link from "next/link";

import { agentStepLabel, formatDate } from "@/lib/i18n";
import type { Schemas } from "@/lib/api/client";

import { useApp } from "./app-context";

type Incident = Schemas["Incident"];

export function hasAgentFailure(incident: Incident): boolean {
  return Boolean(incident.agent_error) && incident.status !== "resolved";
}

// Panne de l'agent pendant la réparation : l'étape, le message et la date.
export function AgentFailure({ incident, link = false }: { incident: Incident; link?: boolean }) {
  const { t, locale } = useApp();
  if (!hasAgentFailure(incident)) return null;
  return (
    <div role="alert" className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm dark:border-red-900 dark:bg-red-950/40">
      <p className="font-medium text-red-800 dark:text-red-200">
        {t.agentFailureTitle.replace("{step}", agentStepLabel(t, incident.agent_error_step))}
      </p>
      <p className="mt-1 break-words font-mono text-xs text-red-700 dark:text-red-300">{incident.agent_error}</p>
      <p className="mt-1 text-xs text-red-700/80 dark:text-red-300/80">
        {incident.agent_error_at ? `${formatDate(locale, incident.agent_error_at)} · ` : ""}
        {incident.agent_error_final ? t.agentStoppedHelp : t.agentFailureHelp}
      </p>
      {link && (
        <Link className="mt-1 inline-block text-xs font-medium text-brand hover:underline" href={`/incidents/${incident.id}`}>
          {t.seeIncident}
        </Link>
      )}
    </div>
  );
}
