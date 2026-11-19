"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useState } from "react";

import { useApp, useResource } from "@/components/app-context";
import { approve, button, danger, dangerOutline, input } from "@/components/forms";
import { ArrowRightIcon, CheckIcon, ExternalIcon, XCircleIcon } from "@/components/icons";
import { AgentFailure, hasAgentFailure } from "@/components/agent-failure";
import { AppShell, ErrorBox } from "@/components/shell";
import { Badge, EmptyState, PageHeader, Skeleton } from "@/components/ui";
import { ChecksTable, DiffView, Explanation, RiskBadge, Section } from "@/components/widgets";
import { api, type Schemas, unwrap } from "@/lib/api/client";
import { timeAgo } from "@/lib/charts";
import { formatDate, formatPercent, noPullRequestReason, originLabel, riskLabel } from "@/lib/i18n";

type PendingFix = Schemas["PendingFix"];
type RiskFilter = "low" | "medium" | "high";
type Exposure = { name: string; type?: string | null; owner?: string | null; url?: string | null };
type Risk = {
  level?: string;
  files?: string[];
  new_files?: string[];
  reasons?: string[];
  downstream_models?: string[];
  exposures?: Exposure[];
  sample_rows?: { before: number; after: number; quarantine?: number } | null;
};

type Channel = "web" | "email";

// Incidents dont la réparation est en panne : ils n'arriveront pas seuls dans la file.
function AgentFailures({ tenantId }: { tenantId: string }) {
  const { t } = useApp();
  const { data } = useResource(
    () =>
      api
        .GET("/v1/tenants/{tenant_id}/incidents", { params: { path: { tenant_id: tenantId } } })
        .then(unwrap),
    [tenantId],
  );
  const failing = (data ?? []).filter(hasAgentFailure);
  if (failing.length === 0) return null;
  return (
    <section aria-label={t.agentFailures} className="space-y-2">
      <h2 className="text-sm font-semibold">{t.agentFailures}</h2>
      {failing.map((incident) => (
        <AgentFailure key={incident.id} incident={incident} link />
      ))}
    </section>
  );
}

export function ValidationsView() {
  const params = useSearchParams();
  const linked = params.get("fix");
  // Arrivé par le lien de l'e-mail de notification : la décision est tracée comme telle.
  const channel: Channel = params.get("via") === "email" ? "email" : "web";
  return (
    <AppShell>
      {(tenantId) => <Queue tenantId={tenantId} linked={linked} channel={channel} />}
    </AppShell>
  );
}

function Queue({
  tenantId,
  linked,
  channel,
}: {
  tenantId: string;
  linked: string | null;
  channel: Channel;
}) {
  const { t, locale } = useApp();
  const [risk, setRisk] = useState<RiskFilter | "">("");
  const [selected, setSelected] = useState<string | null>(linked);
  const { data, error, reload } = useResource(
    () =>
      api
        .GET("/v1/tenants/{tenant_id}/validations/pending", {
          params: { path: { tenant_id: tenantId }, query: { risk: risk || undefined } },
        })
        .then(unwrap),
    [tenantId, risk],
  );
  if (error) return <ErrorBox message={error} onRetry={reload} />;
  if (!data)
    return (
      <div className="space-y-6" role="status" aria-label={t.loading}>
        <Skeleton className="h-8 w-72" />
        <div className="grid gap-6 lg:grid-cols-[22rem_1fr]">
          <Skeleton className="h-96 rounded-xl" />
          <Skeleton className="h-96 rounded-xl" />
        </div>
      </div>
    );

  const current = data.items.find((item) => item.fix_id === selected) ?? data.items[0] ?? null;
  const total = Object.values(data.by_risk).reduce((sum, n) => sum + (n ?? 0), 0);
  const filters: { value: RiskFilter | ""; label: string; count: number }[] = [
    { value: "", label: t.allRisks, count: total },
    ...(["high", "medium", "low"] as const).map((level) => ({
      value: level,
      label: riskLabel(t, level),
      count: data.by_risk[level] ?? 0,
    })),
  ];
  return (
    <div className="space-y-6">
      <PageHeader
        title={t.pendingFixes}
        description={t.validationsIntro}
        actions={
          <div role="radiogroup" aria-label={t.risk} className="inline-flex flex-wrap rounded-lg border bg-surface-muted p-0.5 text-sm">
            {filters.map((filter) => (
              <button
                key={filter.value || "all"}
                type="button"
                role="radio"
                aria-checked={risk === filter.value}
                onClick={() => setRisk(filter.value)}
                className={`flex items-center gap-1.5 rounded-md px-3 py-1 font-medium transition-colors ${
                  risk === filter.value ? "bg-surface text-foreground shadow-sm" : "text-muted hover:text-foreground"
                }`}
              >
                {filter.label}
                <span className="rounded-full bg-surface-muted px-1.5 text-xs tabular-nums">{filter.count}</span>
              </button>
            ))}
          </div>
        }
      />
      <AgentFailures tenantId={tenantId} />
      {!data.can_decide && (
        <p className="rounded-lg border bg-surface-muted/50 px-4 py-2.5 text-sm text-muted">{t.readOnly}</p>
      )}
      {data.items.length === 0 ? (
        <EmptyState icon={CheckIcon} title={t.queueEmpty}>
          {t.queueEmptyHelp}
        </EmptyState>
      ) : (
        <div className="grid items-start gap-6 lg:grid-cols-[22rem_1fr]">
          <ul className="space-y-2 lg:sticky lg:top-20 lg:max-h-[calc(100vh-6rem)] lg:overflow-y-auto lg:pr-1">
            {data.items.map((item) => {
              const active = current?.fix_id === item.fix_id;
              return (
                <li key={item.fix_id}>
                  <button
                    type="button"
                    onClick={() => setSelected(item.fix_id)}
                    aria-current={active ? "true" : undefined}
                    className={`w-full rounded-xl border p-4 text-left text-sm shadow-sm transition-colors ${
                      active
                        ? "border-brand bg-surface ring-1 ring-inset ring-brand"
                        : "bg-surface hover:border-zinc-300 dark:hover:border-zinc-600"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-medium">{item.pipeline_name}</span>
                      <RiskBadge level={(item.risk as Risk | null)?.level} />
                    </div>
                    <p className="mt-1.5 line-clamp-2 text-muted">{item.summary}</p>
                    <div className="mt-2 flex items-center justify-between text-xs text-muted">
                      <span>{timeAgo(item.submitted_at, locale === "fr" ? "fr-FR" : "en-GB")}</span>
                      <ConfidenceMeter value={item.confidence} />
                    </div>
                  </button>
                </li>
              );
            })}
          </ul>
          {current && (
            <FixDetail
              key={current.fix_id}
              tenantId={tenantId}
              item={current}
              canDecide={data.can_decide}
              channel={current.fix_id === linked ? channel : "web"}
              onDecided={reload}
            />
          )}
        </div>
      )}
    </div>
  );
}

// Confiance du correctif : jauge courte et pourcentage.
function ConfidenceMeter({ value }: { value: number }) {
  const { t, locale } = useApp();
  return (
    <span className="flex items-center gap-1.5" title={t.confidence}>
      <span className="h-1.5 w-12 rounded-full bg-surface-muted" aria-hidden="true">
        <span className="block h-full rounded-full bg-brand" style={{ width: `${Math.round(value * 100)}%` }} />
      </span>
      <span className="tabular-nums">{formatPercent(locale, value)}</span>
      <span className="sr-only">{t.confidence}</span>
    </span>
  );
}

function FixDetail({
  tenantId,
  item,
  canDecide,
  channel,
  onDecided,
}: {
  tenantId: string;
  item: PendingFix;
  canDecide: boolean;
  channel: Channel;
  onDecided: () => void;
}) {
  const { t, locale } = useApp();
  const [rejecting, setRejecting] = useState(false);
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const risk = (item.risk ?? {}) as Risk;
  const path = { tenant_id: tenantId, fix_id: item.fix_id };
  const approvals = item.approvals ?? [];
  const checks = item.checks as { passed?: boolean | null }[];
  const passed = checks.filter((c) => c.passed === true).length;

  async function decide(action: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await action();
      onDecided();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
      setBusy(false);
    }
  }

  return (
    <article className="min-w-0 overflow-hidden rounded-xl border bg-surface shadow-sm">
      <header className="space-y-3 border-b p-5">
        <div className="flex flex-wrap items-center gap-2">
          <RiskBadge level={risk.level} />
          {item.category && (
            <Badge>
              {item.category}
              {item.subcategory ? ` / ${item.subcategory}` : ""}
            </Badge>
          )}
          <Badge tone="brand">{originLabel(t, item.origin)}</Badge>
        </div>
        <h2 className="text-lg font-semibold leading-snug">{item.summary}</h2>
        <dl className="grid grid-cols-2 gap-x-6 gap-y-2 text-sm sm:grid-cols-4">
          <div>
            <dt className="text-xs text-muted">{t.pipeline}</dt>
            <dd className="font-medium">{item.pipeline_name}</dd>
          </div>
          <div>
            <dt className="text-xs text-muted">{t.confidence}</dt>
            <dd className="font-medium tabular-nums">{formatPercent(locale, item.confidence)}</dd>
          </div>
          <div>
            <dt className="text-xs text-muted">{t.proof}</dt>
            <dd className="font-medium tabular-nums">
              {checks.length ? `${passed}/${checks.length}` : t.notAvailable}
            </dd>
          </div>
          <div>
            <dt className="text-xs text-muted">{t.submittedAt}</dt>
            <dd className="font-medium">{formatDate(locale, item.submitted_at)}</dd>
          </div>
        </dl>
        <div className="flex flex-wrap gap-4 text-sm">
          {item.pr_url && (
            <a className="inline-flex items-center gap-1 font-medium text-brand hover:underline" href={item.pr_url} target="_blank" rel="noreferrer">
              {t.pullRequest}
              <ExternalIcon className="size-3.5" />
            </a>
          )}
          <Link className="inline-flex items-center gap-1 font-medium text-brand hover:underline" href={`/incidents/${item.incident_id}`}>
            {t.seeIncident}
            <ArrowRightIcon className="size-3.5" />
          </Link>
        </div>
        {!item.pr_url && (
          <p className="rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:bg-amber-950/40 dark:text-amber-100">
            {noPullRequestReason(t, item.pr_skipped_reason)}
          </p>
        )}
      </header>

      <div className="space-y-6 p-5">
        <Section title={t.cause}>
          <p className="text-sm">{item.cause}</p>
          <Explanation text={item.explanation} />
          <p className="rounded-lg bg-surface-muted/60 px-3 py-2 font-mono text-xs text-muted">
            {item.error_message}
          </p>
        </Section>

        <Section title={t.fix}>
          {item.notes.length > 0 && (
            <ul className="list-disc space-y-1 pl-5 text-sm">
              {item.notes.map((note) => (
                <li key={note}>{note}</li>
              ))}
            </ul>
          )}
          <DiffView diff={item.diff} />
        </Section>

        <Section title={t.proof}>
          <ChecksTable checks={item.checks} />
        </Section>

        <Section title={t.impact}>
          <dl className="grid gap-x-4 gap-y-2 text-sm sm:grid-cols-[12rem_1fr]">
            <dt className="text-muted">{t.filesChanged}</dt>
            <dd className="font-mono text-xs">{(risk.files ?? []).join(", ") || "—"}</dd>
            <dt className="text-muted">{t.newFiles}</dt>
            <dd className="font-mono text-xs">{(risk.new_files ?? []).join(", ") || "—"}</dd>
            <dt className="text-muted">{t.downstreamModels}</dt>
            <dd className="font-mono text-xs">{(risk.downstream_models ?? []).join(", ") || "—"}</dd>
            <dt className="text-muted">{t.exposures}</dt>
            <dd className="text-xs">
              {(risk.exposures ?? []).length === 0
                ? "—"
                : (risk.exposures ?? []).map((exposure, index) => (
                    <span key={exposure.name}>
                      {index > 0 && ", "}
                      {exposure.url?.startsWith("https://") ? (
                        <a className="text-brand underline" href={exposure.url} target="_blank" rel="noreferrer">
                          {exposure.name}
                        </a>
                      ) : (
                        exposure.name
                      )}
                      {exposure.owner && ` (${exposure.owner})`}
                    </span>
                  ))}
            </dd>
            {risk.sample_rows && (
              <>
                <dt className="text-muted">{t.sampleRows}</dt>
                <dd className="text-xs tabular-nums">
                  {risk.sample_rows.after}/{risk.sample_rows.before}
                </dd>
              </>
            )}
          </dl>
          {(risk.reasons ?? []).length > 0 && (
            <ul className="list-disc space-y-1 rounded-lg border border-amber-200 bg-amber-50 py-2 pl-8 pr-3 text-sm text-amber-900 dark:border-amber-900 dark:bg-amber-950/40 dark:text-amber-200">
              {risk.reasons?.map((reason) => (
                <li key={reason}>{reason}</li>
              ))}
            </ul>
          )}
        </Section>
      </div>

      {/* Barre de décision, toujours visible en bas du correctif. */}
      <footer className="sticky bottom-0 space-y-3 border-t bg-surface/95 p-4 backdrop-blur">
        <div className="flex flex-wrap items-center gap-3">
          {item.required_approvals > 1 && (
            <span className="flex items-center gap-2 text-sm text-muted">
              <span className="flex gap-1" aria-hidden="true">
                {Array.from({ length: item.required_approvals }, (_, i) => (
                  <span key={i} className={`size-2.5 rounded-full ${i < approvals.length ? "bg-emerald-500" : "bg-surface-muted ring-1 ring-line"}`} />
                ))}
              </span>
              {t.approvalsCount} {approvals.length}/{item.required_approvals}
              {approvals.length > 0 && ` · ${approvals.map((a) => a.email ?? a.actor_id).join(", ")}`}
            </span>
          )}
          {canDecide && item.approval_blocked && !rejecting && (
            <span className="text-sm text-amber-700 dark:text-amber-300">
              {item.approval_blocked === "four_eyes" ? t.fourEyesBlocked : t.alreadyApproved}
            </span>
          )}
          {canDecide && !rejecting && (
            <div className="ml-auto flex gap-2">
              <button type="button" disabled={busy} className={dangerOutline} onClick={() => setRejecting(true)}>
                <XCircleIcon className="size-4" />
                {t.reject}
              </button>
              <button
                type="button"
                disabled={busy || Boolean(item.approval_blocked)}
                className={approve}
                onClick={() =>
                  decide(() =>
                    api
                      .POST("/v1/tenants/{tenant_id}/fixes/{fix_id}/approve", {
                        params: { path, query: { channel } },
                      })
                      .then(unwrap),
                  )
                }
              >
                <CheckIcon className="size-4" />
                {t.approve}
              </button>
            </div>
          )}
        </div>
        {canDecide && rejecting && (
          <form
            className="space-y-2"
            onSubmit={(event) => {
              event.preventDefault();
              decide(() =>
                api
                  .POST("/v1/tenants/{tenant_id}/fixes/{fix_id}/reject", {
                    params: { path, query: { channel } },
                    body: { comment },
                  })
                  .then(unwrap),
              );
            }}
          >
            <label className="block space-y-1 text-sm">
              <span className="font-medium">{t.rejectComment}</span>
              <textarea
                required
                autoFocus
                className={`${input} w-full`}
                rows={3}
                value={comment}
                onChange={(event) => setComment(event.target.value)}
              />
            </label>
            <div className="flex justify-end gap-2">
              <button type="button" className={button} onClick={() => setRejecting(false)}>
                {t.cancel}
              </button>
              <button type="submit" disabled={busy || !comment.trim()} className={danger}>
                {t.confirmReject}
              </button>
            </div>
          </form>
        )}
        {error && <ErrorBox message={error} />}
      </footer>
    </article>
  );
}
