"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { use, useState, type ReactNode } from "react";

import { useApp, useLiveResource, useResource } from "@/components/app-context";
import { button, dangerOutline, ensureOk, input, useAction } from "@/components/forms";
import {
  ArrowLeftIcon,
  CheckIcon,
  ClockIcon,
  ExternalIcon,
  WrenchIcon,
  XCircleIcon,
} from "@/components/icons";
import { AgentFailure } from "@/components/agent-failure";
import { Timeline } from "@/components/timeline";
import { ActionError, AppShell, ErrorBox } from "@/components/shell";
import { Badge, EmptyState, Panel, Skeleton, StatusBadge, type Tone } from "@/components/ui";
import { DiffView, Explanation, RiskBadge } from "@/components/widgets";
import { api, type Schemas, unwrap } from "@/lib/api/client";
import { fixStatusLabel, formatDate, formatPercent, type Messages, methodLabel, noPullRequestReason } from "@/lib/i18n";
import { agentWorking, repairProgress, type Step, type StepKey } from "@/lib/progress";

export function IncidentView({ params }: { params: Promise<{ incidentId: string }> }) {
  const { incidentId } = use(params);
  const demo = useSearchParams().get("demo") === "1";
  return (
    <AppShell>
      {(tenantId) => <Incident tenantId={tenantId} incidentId={incidentId} demo={demo} />}
    </AppShell>
  );
}

// Rafraîchissement : toutes les 3 s tant que l'agent travaille, puis toutes les 30 s.
const FAST_MS = 3_000;
const SLOW_MS = 30_000;

function Incident({ tenantId, incidentId, demo }: { tenantId: string; incidentId: string; demo: boolean }) {
  const { t, locale } = useApp();
  const path = { tenant_id: tenantId };
  const { data, error, reload } = useLiveResource(
    () =>
      Promise.all([
        api
          .GET("/v1/tenants/{tenant_id}/incidents/{incident_id}", {
            params: { path: { ...path, incident_id: incidentId } },
          })
          .then(unwrap),
        // Le nom du pipeline est un plus : son absence (droits) n'empêche pas la page.
        api
          .GET("/v1/tenants/{tenant_id}/pipelines", { params: { path } })
          .then(unwrap)
          .catch(() => []),
      ]),
    [tenantId, incidentId],
    (current) => {
      if (!current) return FAST_MS;
      const [detail] = current;
      const steps = repairProgress(detail.incident, detail.diagnosis, detail.fixes);
      return agentWorking(detail.incident, steps) ? FAST_MS : SLOW_MS;
    },
  );
  if (error && !data) return <ErrorBox message={error} onRetry={reload} />;
  if (!data)
    return (
      <div className="space-y-6" role="status" aria-label={t.loading}>
        <Skeleton className="h-5 w-32" />
        <Skeleton className="h-10 w-3/4" />
        <div className="grid gap-6 xl:grid-cols-[1fr_20rem]">
          <Skeleton className="h-96 rounded-xl" />
          <Skeleton className="h-64 rounded-xl" />
        </div>
      </div>
    );
  const [{ incident, diagnosis, fixes }, pipelines] = data;
  const pipeline = pipelines.find((p) => p.id === incident.pipeline_id);
  const facts: [string, ReactNode][] = [
    [t.status, <StatusBadge key="s" status={incident.status} />],
    [t.pipeline, pipeline?.name ?? t.notAvailable],
    [t.openedAt, formatDate(locale, incident.created_at)],
    [t.updatedAt, formatDate(locale, incident.updated_at)],
    [t.occurrences, String(incident.occurrences)],
    [t.category, incident.category ?? t.notAvailable],
    [t.errorType, incident.error_type ?? t.notAvailable],
    [t.task, incident.task_id ?? t.notAvailable],
    [t.dataset, incident.dataset ?? t.notAvailable],
  ];

  return (
    <div className="space-y-6">
      <Link className="inline-flex items-center gap-1.5 text-sm font-medium text-muted hover:text-foreground" href="/incidents">
        <ArrowLeftIcon className="size-4" />
        {t.backToIncidents}
      </Link>
      <header className="space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge status={incident.status} />
          {pipeline && (
            <Link className="text-sm text-muted hover:text-foreground hover:underline" href={`/pipelines/${pipeline.id}`}>
              {pipeline.name}
            </Link>
          )}
          {incident.category && <span className="font-mono text-xs text-muted">{incident.category}</span>}
          <DeleteIncident tenantId={tenantId} incident={incident} />
        </div>
        <h1 className="break-words font-mono text-lg font-semibold leading-relaxed">{incident.error_message}</h1>
      </header>

      <RepairProgress
        tenantId={tenantId}
        incident={incident}
        diagnosis={diagnosis}
        fixes={fixes}
        demo={demo}
        onChange={reload}
      />

      <div className="grid items-start gap-6 xl:grid-cols-[1fr_20rem]">
        <div className="min-w-0 space-y-6">
          <Panel title={t.diagnosis}>
            {diagnosis ? (
              <div className="space-y-4 text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone="brand">
                    {diagnosis.category}
                    {diagnosis.subcategory ? ` / ${diagnosis.subcategory}` : ""}
                  </Badge>
                  <Badge>{methodLabel(t, diagnosis.method)}</Badge>
                  <span className="text-xs text-muted">
                    {t.confidence} {formatPercent(locale, diagnosis.confidence)}
                  </span>
                </div>
                <p className="text-base leading-relaxed">{diagnosis.cause}</p>
                <Explanation text={diagnosis.explanation} />
                {Object.keys(diagnosis.evidence).length > 0 && (
                  <Disclosure title={t.evidence}>{JSON.stringify(diagnosis.evidence, null, 2)}</Disclosure>
                )}
              </div>
            ) : (
              <EmptyState icon={ClockIcon} title={t.noDiagnosis} />
            )}
          </Panel>

          <Panel title={t.fixes} description={fixes.length ? t.fixesCount.replace("{n}", String(fixes.length)) : undefined}>
            {fixes.length === 0 ? (
              <EmptyState icon={WrenchIcon} title={t.noFixes} />
            ) : (
              <ol className="relative space-y-6 border-l pl-6">
                {fixes.map((fix) => (
                  <li key={fix.id} className="relative space-y-3">
                    <span className="absolute -left-[1.95rem] top-0.5 grid size-5 place-items-center rounded-full bg-surface text-[10px] font-semibold ring-2 ring-line">
                      {fix.attempt}
                    </span>
                    <div className="flex flex-wrap items-center gap-2 text-sm">
                      <span className="font-medium">{fix.summary}</span>
                      <Badge tone={FIX_TONES[fix.status] ?? "neutral"} dot>
                        {fixStatusLabel(t, fix.status)}
                      </Badge>
                      {fix.risk && <RiskBadge level={(fix.risk as { level?: string }).level} />}
                      <span className="text-xs text-muted">{formatDate(locale, fix.created_at)}</span>
                      {fix.pr_url && (
                        <a
                          className="ml-auto inline-flex items-center gap-1 font-medium text-brand hover:underline"
                          href={fix.pr_url}
                          target="_blank"
                          rel="noreferrer"
                        >
                          {t.pullRequest}
                          <ExternalIcon className="size-3.5" />
                        </a>
                      )}
                    </div>
                    <DiffView diff={fix.diff} />
                    <FixFeedback tenantId={tenantId} fix={fix} onSaved={reload} />
                  </li>
                ))}
              </ol>
            )}
          </Panel>

          {incident.traceback && (
            <Panel title={t.traceback}>
              <Disclosure title={t.showTraceback}>{incident.traceback}</Disclosure>
            </Panel>
          )}
          <Timeline
            tenantId={tenantId}
            incidentId={incidentId}
            version={`${incident.updated_at}-${fixes.map((f) => f.status).join(",")}`}
          />
        </div>

        <aside className="space-y-6 xl:sticky xl:top-20">
          <Panel title={t.details}>
            <dl className="space-y-3 text-sm">
              {facts.map(([label, value]) => (
                <div key={label} className="flex items-start justify-between gap-3">
                  <dt className="text-muted">{label}</dt>
                  <dd className="min-w-0 break-words text-right font-medium">{value}</dd>
                </div>
              ))}
            </dl>
          </Panel>
          <Lineage tenantId={tenantId} incidentId={incidentId} pipelines={pipelines} />
        </aside>
      </div>
    </div>
  );
}

// Impact en aval d'après la lignée OpenLineage (F-31) ; rien n'est affiché sans lignée reçue.
function Lineage({
  tenantId,
  incidentId,
  pipelines,
}: {
  tenantId: string;
  incidentId: string;
  pipelines: Schemas["Pipeline"][];
}) {
  const { t } = useApp();
  const { data } = useResource(
    () =>
      api
        .GET("/v1/tenants/{tenant_id}/incidents/{incident_id}/lineage", {
          params: { path: { tenant_id: tenantId, incident_id: incidentId } },
        })
        .then(unwrap),
    [tenantId, incidentId],
  );
  if (!data?.job || (data.datasets.length === 0 && data.jobs.length === 0)) return null;
  const names = new Map(pipelines.map((p) => [p.id, p.name]));
  return (
    <Panel title={t.lineageTitle} description={t.lineageHelp}>
      <div className="space-y-3 text-sm">
        <div>
          <p className="text-xs font-medium text-muted">{t.lineageDatasets}</p>
          <ul className="mt-1 space-y-1">
            {data.datasets.map((d) => (
              <li key={`${d.namespace}/${d.name}`} className="break-words font-mono text-xs">
                {d.name} <span className="text-muted">· {t.lineageDepth.replace("{n}", String(d.depth))}</span>
              </li>
            ))}
          </ul>
        </div>
        {data.jobs.length > 0 && (
          <div>
            <p className="text-xs font-medium text-muted">{t.lineageJobs}</p>
            <ul className="mt-1 space-y-1">
              {data.jobs.map((j) => (
                <li key={`${j.namespace}/${j.name}`} className="break-words">
                  {(j.pipeline_id && names.get(j.pipeline_id)) || j.name}{" "}
                  <span className="text-xs text-muted">· {t.lineageDepth.replace("{n}", String(j.depth))}</span>
                </li>
              ))}
            </ul>
          </div>
        )}
        {data.truncated && <p className="text-xs text-muted">{t.lineageTruncated}</p>}
      </div>
    </Panel>
  );
}

const STEP_LABELS: Record<StepKey, keyof Messages> = {
  received: "stepReceived",
  diagnosed: "stepDiagnosed",
  fixed: "stepFixed",
  tested: "stepTested",
  review: "stepReview",
};

// L'agent au travail : chaque étape de la réparation, mise à jour en direct.
// Correctif soumis ou en vérification : la suppression attendrait une Pull Request orpheline.
const UNDELETABLE = new Set(["awaiting_validation", "verifying"]);

function DeleteIncident({ tenantId, incident }: { tenantId: string; incident: Schemas["Incident"] }) {
  const { t } = useApp();
  const router = useRouter();
  const action = useAction();
  const blocked = UNDELETABLE.has(incident.status);
  return (
    <span className="ml-auto inline-flex flex-col items-end gap-1">
      <button
        type="button"
        className={dangerOutline}
        disabled={action.busy || blocked}
        title={blocked ? t.deleteIncidentBlocked : undefined}
        onClick={() => {
          if (!window.confirm(t.deleteIncidentConfirm)) return;
          action.run(async () => {
            ensureOk(
              await api.DELETE("/v1/tenants/{tenant_id}/incidents/{incident_id}", {
                params: { path: { tenant_id: tenantId, incident_id: incident.id } },
              }),
            );
            router.push("/incidents");
          });
        }}
      >
        {t.deleteIncident}
      </button>
      {action.error !== null && <ActionError error={action.error} />}
    </span>
  );
}

// Pause et relance de l'agent sur cet incident seul, tant qu'il y travaille.
const AGENT_STATUSES = new Set(["open", "diagnosed"]);

function AgentControls({
  tenantId,
  incident,
  onChange,
}: {
  tenantId: string;
  incident: Schemas["Incident"];
  onChange: () => void;
}) {
  const { t } = useApp();
  const action = useAction();
  if (!AGENT_STATUSES.has(incident.status)) return null;
  const params = { params: { path: { tenant_id: tenantId, incident_id: incident.id } } };
  return (
    <div className="mt-4 space-y-2">
      {incident.agent_paused_at && (
        <p className="rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:bg-amber-950/40 dark:text-amber-100">
          {t.incidentPausedHelp}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        {!incident.agent_paused_at && (
          <button
            type="button"
            className={button}
            disabled={action.busy}
            onClick={() =>
              action.run(async () => {
                unwrap(await api.POST("/v1/tenants/{tenant_id}/incidents/{incident_id}/pause", params));
                onChange();
              })
            }
          >
            {t.pauseIncident}
          </button>
        )}
        <button
          type="button"
          className={button}
          disabled={action.busy}
          onClick={() =>
            action.run(async () => {
              unwrap(await api.POST("/v1/tenants/{tenant_id}/incidents/{incident_id}/relaunch", params));
              onChange();
            })
          }
        >
          {incident.agent_paused_at ? t.resumeIncident : t.relaunchAgent}
        </button>
      </div>
      {action.error !== null && <ActionError error={action.error} />}
    </div>
  );
}

function RepairProgress({
  tenantId,
  incident,
  diagnosis,
  fixes,
  demo,
  onChange,
}: {
  tenantId: string;
  incident: Schemas["Incident"];
  diagnosis: Schemas["Diagnosis"] | null;
  fixes: Schemas["Fix"][];
  demo: boolean;
  onChange: () => void;
}) {
  const { t } = useApp();
  const steps = repairProgress(incident, diagnosis, fixes);
  const working = agentWorking(incident, steps) && !incident.agent_paused_at;
  const latest = [...fixes].sort((a, b) => b.attempt - a.attempt)[0];
  const testedLocally = steps[3].state === "done" && latest?.status === "tested" && !latest.pr_url;
  // Sans Pull Request (dépôt local, politique du tenant), le correctif attend dans la file.
  const queuedWithoutPr = latest?.status === "submitted" && !latest.pr_url;
  return (
    <Panel
      title={t.repairProgress}
      action={
        working ? (
          <Badge tone="brand" dot>
            {t.agentWorking}
          </Badge>
        ) : incident.agent_paused_at && AGENT_STATUSES.has(incident.status) ? (
          <Badge tone="warning" dot>
            {t.agentPausedBadge}
          </Badge>
        ) : undefined
      }
    >
      <ol className="grid gap-3 sm:grid-cols-5">
        {steps.map((step: Step, index) => (
          <li key={step.key} className="flex items-center gap-2.5 sm:flex-col sm:items-start">
            <StepDot state={step.state} index={index + 1} />
            <span
              className={`text-sm ${step.state === "pending" ? "text-muted" : "font-medium"} ${
                step.state === "failed" ? "text-red-700 dark:text-red-300" : ""
              }`}
            >
              {t[STEP_LABELS[step.key]]}
              {step.key === "tested" && latest && latest.attempt > 1 && (
                <span className="block text-xs font-normal text-muted">
                  {t.attemptOf.replace("{n}", String(latest.attempt))}
                </span>
              )}
            </span>
          </li>
        ))}
      </ol>
      <div className="mt-4 empty:hidden">
        <AgentFailure incident={incident} />
      </div>
      <AgentControls tenantId={tenantId} incident={incident} onChange={onChange} />
      {incident.escalated_at && incident.status !== "resolved" && (
        <div className="mt-4 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm dark:border-red-900 dark:bg-red-950/40">
          <p className="font-medium text-red-800 dark:text-red-200">{t.escalatedTitle}</p>
          <p className="text-red-700 dark:text-red-300">{t[ESCALATION_LABELS[incident.escalation_reason ?? "attempts"]]}</p>
        </div>
      )}
      {incident.status === "rejected" && (
        <p className="mt-4 rounded-lg bg-surface-muted/60 px-3 py-2 text-sm text-muted">{t.rejectedHelp}</p>
      )}
      {queuedWithoutPr && (
        <p className="mt-4 rounded-lg bg-brand-soft/60 px-3 py-2 text-sm">
          {noPullRequestReason(t, latest.pr_skipped_reason)}{" "}
          <Link className="font-medium text-brand hover:underline" href={`/validations?fix=${latest.id}`}>
            {t.openValidationQueue}
          </Link>
        </p>
      )}
      {(demo || testedLocally) && !queuedWithoutPr && (
        <p className="mt-4 rounded-lg bg-surface-muted/60 px-3 py-2 text-sm text-muted">
          {testedLocally ? t.testedLocallyHelp : t.demoWatchHelp}
        </p>
      )}
    </Panel>
  );
}

const ESCALATION_LABELS = {
  attempts: "escalationAttempts",
  tokens: "escalationTokens",
  duration: "escalationDuration",
} as const;

function StepDot({ state, index }: { state: Step["state"]; index: number }) {
  if (state === "done")
    return (
      <span className="grid size-7 place-items-center rounded-full bg-emerald-500 text-white">
        <CheckIcon className="size-4" />
      </span>
    );
  if (state === "failed")
    return (
      <span className="grid size-7 place-items-center rounded-full bg-red-500 text-white">
        <XCircleIcon className="size-4" />
      </span>
    );
  if (state === "current")
    return (
      <span className="relative grid size-7 place-items-center rounded-full bg-brand text-xs font-semibold text-white dark:text-zinc-950">
        <span className="absolute inset-0 animate-ping rounded-full bg-brand opacity-30" aria-hidden="true" />
        {index}
      </span>
    );
  return (
    <span className="grid size-7 place-items-center rounded-full bg-surface-muted text-xs font-semibold text-muted ring-1 ring-line">
      {index}
    </span>
  );
}

const FIX_TONES: Record<string, Tone> = {
  proposed: "neutral",
  tested: "info",
  test_failed: "critical",
  submitted: "brand",
  approved: "good",
  applied: "good",
  rejected: "neutral",
  rolled_back: "warning",
};

// Bloc repliable pour un contenu technique long (preuves, trace d'exécution).
function Disclosure({ title, children }: { title: string; children: string }) {
  return (
    <details className="group rounded-lg border">
      <summary className="cursor-pointer select-none px-3 py-2 text-sm font-medium text-muted hover:text-foreground">
        {title}
      </summary>
      <pre className="max-h-96 overflow-auto border-t bg-surface-muted/50 p-3 font-mono text-xs leading-5">{children}</pre>
    </details>
  );
}

const JUDGEABLE = new Set(["applied", "rejected", "rolled_back"]);

// Retour humain sur un correctif décidé (F-30) : il réordonne la mémoire et la confiance des
// règles du catalogue. Un avis négatif demande ce qui n'allait pas.
function FixFeedback({
  tenantId,
  fix,
  onSaved,
}: {
  tenantId: string;
  fix: Schemas["Fix"];
  onSaved: () => void;
}) {
  const { t, membership } = useApp();
  const [writing, setWriting] = useState(false);
  const [comment, setComment] = useState("");
  const action = useAction();
  const canJudge = membership?.permissions.includes("fixes:approve") ?? false;
  if (!canJudge || !JUDGEABLE.has(fix.status)) return null;

  const send = (verdict: "good" | "bad") =>
    action.run(async () => {
      ensureOk(
        await api.PUT("/v1/tenants/{tenant_id}/fixes/{fix_id}/feedback", {
          params: { path: { tenant_id: tenantId, fix_id: fix.id } },
          body: { verdict, comment: verdict === "bad" ? comment : null },
        }),
      );
      setWriting(false);
      setComment("");
      onSaved();
    });

  return (
    <div className="space-y-2 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-muted">
          {fix.feedback === "good"
            ? t.feedbackGood
            : fix.feedback === "bad"
              ? t.feedbackBad
              : t.feedbackAsk}
        </span>
        <button type="button" className={button} disabled={action.busy} onClick={() => send("good")}>
          {t.feedbackGoodButton}
        </button>
        <button type="button" className={button} disabled={action.busy} onClick={() => setWriting(true)}>
          {t.feedbackBadButton}
        </button>
      </div>
      {writing && (
        <form
          className="flex flex-wrap gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            send("bad");
          }}
        >
          <input
            className={`${input} min-w-64 flex-1`}
            required
            placeholder={t.feedbackWhy}
            aria-label={t.feedbackWhy}
            value={comment}
            onChange={(e) => setComment(e.target.value)}
          />
          <button type="submit" className={button} disabled={action.busy || !comment.trim()}>
            {t.save}
          </button>
        </form>
      )}
      {action.error !== null && <ActionError error={action.error} />}
    </div>
  );
}
