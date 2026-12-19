"use client";

import { type Messages, statusLabel } from "@/lib/i18n";
import { railFromStatus, type StepKey, type StepState } from "@/lib/progress";

import { useApp } from "./app-context";

const LABELS: Record<StepKey, keyof Messages> = {
  received: "stepReceived",
  diagnosed: "stepDiagnosed",
  fixed: "stepFixed",
  tested: "stepTested",
  review: "stepReview",
};

const SEGMENTS: Record<StepState, string> = {
  done: "bg-[var(--neutral-1)]",
  current: "bg-brand",
  failed: "bg-red-500/80",
  pending: "bg-line",
};

// Rail de réparation en miniature : panne reçue, diagnostic, correctif, sandbox, validation.
// Le même rail que sur la page de l'incident, réduit à cinq traits pour les listes.
export function RepairRail({ incident }: { incident: { status: string; escalated_at?: string | null } }) {
  const { t } = useApp();
  const steps = railFromStatus(incident);
  const label = steps.map((s) => `${t[LABELS[s.key]]} : ${t[STATES[s.state]]}`).join(" · ");
  return (
    <span className="inline-flex items-center gap-0.5" role="img" aria-label={label} title={label}>
      {steps.map((step) => (
        <span key={step.key} className={`h-1 w-3 rounded-sm ${SEGMENTS[step.state]}`} />
      ))}
    </span>
  );
}

const STATES: Record<StepState, keyof Messages> = {
  done: "railDone",
  current: "railCurrent",
  failed: "railFailed",
  pending: "railPending",
};

// État d'un incident dans une liste : le rail puis le libellé, en un seul élément. Le rail dit
// où en est la réparation, le libellé le dit en mots ; plus de pastille en double.
export function RepairState({ incident }: { incident: { status: string; escalated_at?: string | null } }) {
  const { t } = useApp();
  return (
    <span className="inline-flex items-center gap-2 whitespace-nowrap text-xs font-medium">
      <RepairRail incident={incident} />
      <span className={incident.status === "awaiting_validation" ? "text-brand" : "text-muted"}>
        {statusLabel(t, incident.status)}
      </span>
    </span>
  );
}
