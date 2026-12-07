"use client";

import { api, type Schemas, unwrap } from "@/lib/api/client";
import { formatDate, type Messages } from "@/lib/i18n";

import { useApp, useResource } from "./app-context";
import { ErrorBox } from "./shell";
import { Panel, Skeleton } from "./ui";

type Event = Schemas["TimelineEvent"];
type Tone = "neutral" | "good" | "bad" | "brand";

// Libellé et ton de chaque action du journal ; une action inconnue garde son nom technique.
const ACTIONS: Record<string, { label: keyof Messages; tone: Tone }> = {
  "incident.opened": { label: "tlOpened", tone: "neutral" },
  "incident.diagnosed": { label: "tlDiagnosed", tone: "neutral" },
  "fix.proposed": { label: "tlProposed", tone: "neutral" },
  "fix.not_found": { label: "tlNotFound", tone: "bad" },
  "fix.untestable": { label: "tlUntestable", tone: "bad" },
  "fix.submitted": { label: "tlSubmitted", tone: "brand" },
  "fix.held_by_policy": { label: "tlHeld", tone: "neutral" },
  "fix.validation_reminder": { label: "tlReminder", tone: "neutral" },
  "fix.approval_recorded": { label: "tlApprovalRecorded", tone: "neutral" },
  "fix.approved": { label: "tlApproved", tone: "good" },
  "fix.rejected": { label: "tlRejected", tone: "bad" },
  "fix.feedback": { label: "tlFeedback", tone: "neutral" },
  "pipeline.relaunched": { label: "tlRelaunched", tone: "neutral" },
  "fix.verification_failed": { label: "tlVerificationFailed", tone: "bad" },
  "fix.rollback_proposed": { label: "tlRollbackProposed", tone: "neutral" },
  "fix.rollback_merged": { label: "tlRollbackMerged", tone: "neutral" },
  "incident.resolved": { label: "tlResolved", tone: "good" },
  "incident.agent_paused": { label: "tlPaused", tone: "neutral" },
  "incident.agent_relaunched": { label: "tlRelaunchedAgent", tone: "neutral" },
  "agent.escalated": { label: "tlEscalated", tone: "bad" },
};

const DOTS: Record<Tone, string> = {
  neutral: "bg-[var(--neutral-1)]",
  good: "bg-emerald-500",
  bad: "bg-red-500",
  brand: "bg-brand",
};

function title(t: Messages, event: Event): { text: string; tone: Tone } {
  if (event.action === "incident.analyzed") {
    return event.data?.verdict === "confirmed"
      ? { text: t.tlAnalyzedConfirmed, tone: "good" }
      : { text: t.tlAnalyzedDoubtful, tone: "neutral" };
  }
  if (event.action === "fix.reviewed") {
    if (event.data?.verdict === "approve") return { text: t.tlReviewApproved, tone: "good" };
    return { text: event.data?.revised ? t.tlReviewRevised : t.tlReviewKept, tone: "neutral" };
  }
  if (event.action === "fix.tested") {
    return event.data?.passed ? { text: t.tlTestPassed, tone: "good" } : { text: t.tlTestFailed, tone: "bad" };
  }
  const known = ACTIONS[event.action];
  if (!known) return { text: event.action, tone: "neutral" };
  return { text: t[known.label].replace("{n}", String(event.data?.attempt ?? 1)), tone: known.tone };
}

// Le détail qui explique l'événement : règle appliquée, contrôles échoués, motif, commentaire.
function detail(event: Event): string | null {
  const d = (event.data ?? {}) as Record<string, unknown>;
  const list = (value: unknown) => (Array.isArray(value) ? value.map(String).join(", ") : null);
  switch (event.action) {
    case "incident.diagnosed":
      return [d.category, d.subcategory].filter(Boolean).join(" / ") || null;
    case "fix.proposed":
      return (d.rule_id as string | null) ?? (d.origin as string | null) ?? null;
    case "fix.tested":
      return list(d.failed_checks) || null;
    case "fix.held_by_policy":
      return list(d.reasons);
    case "incident.analyzed":
      return Array.isArray(d.observations) && d.observations.length
        ? d.observations.map(String).join("\n")
        : null;
    case "fix.reviewed":
      return Array.isArray(d.remarks) && d.remarks.length ? d.remarks.map(String).join("\n") : null;
    case "fix.untestable":
    case "agent.escalated":
      return (d.reason as string | null) ?? null;
    case "fix.rejected":
    case "fix.approved":
      return [d.login, d.comment].filter(Boolean).join(" : ") || null;
    default:
      return null;
  }
}

// La réparation racontée pas à pas : le rail de l'incident, déplié en journal horodaté.
export function Timeline({ tenantId, incidentId, version }: { tenantId: string; incidentId: string; version: string }) {
  const { t, locale } = useApp();
  const { data, error, reload } = useResource(
    () =>
      api
        .GET("/v1/tenants/{tenant_id}/incidents/{incident_id}/timeline", {
          params: { path: { tenant_id: tenantId, incident_id: incidentId } },
        })
        .then(unwrap),
    [tenantId, incidentId, version],
  );
  let body;
  if (error && !data) body = <ErrorBox message={error} onRetry={reload} />;
  else if (!data) body = <Skeleton className="h-24" />;
  else if (data.length === 0) body = <p className="text-sm text-muted">{t.timelineEmpty}</p>;
  else
    body = (
      <ol className="relative space-y-4 border-l pl-5">
        {data.map((event, index) => {
          const { text, tone } = title(t, event);
          const extra = detail(event);
          const pr = event.action === "fix.submitted" ? ((event.data?.pr_url as string | null | undefined) ?? null) : null;
          return (
            <li key={index} className="relative">
              <span
                className={`absolute -left-[25px] top-1.5 size-2 rounded-full ring-4 ring-surface ${DOTS[tone]}`}
                aria-hidden="true"
              />
              <p className="text-sm font-medium">{text}</p>
              <p className="text-xs tabular-nums text-muted">
                {formatDate(locale, event.at)}
                {event.actor_type === "user" ? ` · ${t.tlByUser}` : ""}
              </p>
              {extra && <p className="mt-1 whitespace-pre-line break-words font-mono text-xs text-muted">{extra}</p>}
              {pr && (
                <a className="mt-1 inline-block text-xs font-medium text-brand hover:underline" href={pr} target="_blank" rel="noreferrer">
                  {pr.replace(/^https:\/\/github\.com\//, "")}
                </a>
              )}
            </li>
          );
        })}
      </ol>
    );
  return <Panel title={t.timelineTitle}>{body}</Panel>;
}
