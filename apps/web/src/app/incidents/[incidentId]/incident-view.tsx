"use client";

import Link from "next/link";
import { use } from "react";

import { useApp, useResource } from "@/components/app-context";
import { AppShell, ErrorBox } from "@/components/shell";
import { DiffView, Explanation, RiskBadge, Section } from "@/components/widgets";
import { api, unwrap } from "@/lib/api/client";
import { fixStatusLabel, formatDate, formatPercent, methodLabel, statusLabel } from "@/lib/i18n";

export function IncidentView({ params }: { params: Promise<{ incidentId: string }> }) {
  const { incidentId } = use(params);
  return (
    <AppShell>{(tenantId) => <Incident tenantId={tenantId} incidentId={incidentId} />}</AppShell>
  );
}

function Incident({ tenantId, incidentId }: { tenantId: string; incidentId: string }) {
  const { t, locale } = useApp();
  const { data, error, reload } = useResource(
    () =>
      api
        .GET("/v1/tenants/{tenant_id}/incidents/{incident_id}", {
          params: { path: { tenant_id: tenantId, incident_id: incidentId } },
        })
        .then(unwrap),
    [tenantId, incidentId],
  );
  if (error) return <ErrorBox message={error} onRetry={reload} />;
  if (!data) return <p className="text-zinc-500">{t.loading}</p>;
  const { incident, diagnosis, fixes } = data;

  return (
    <div className="space-y-6">
      <Link className="text-sm underline" href="/incidents">
        ← {t.backToIncidents}
      </Link>
      <header className="space-y-1">
        <h1 className="text-xl font-semibold">{incident.error_message}</h1>
        <p className="text-sm text-zinc-500">
          {statusLabel(t, incident.status)} · {t.openedAt} {formatDate(locale, incident.created_at)}{" "}
          · {t.occurrences} {incident.occurrences}
        </p>
      </header>

      <Section title={t.diagnosis}>
        {diagnosis ? (
          <div className="space-y-2 text-sm">
            <p>{diagnosis.cause}</p>
            <Explanation text={diagnosis.explanation} />
            <p className="text-zinc-500">
              {diagnosis.category}/{diagnosis.subcategory} · {t.confidence}{" "}
              {formatPercent(locale, diagnosis.confidence)} · {methodLabel(t, diagnosis.method)}
            </p>
            {Object.keys(diagnosis.evidence).length > 0 && (
              <details>
                <summary className="cursor-pointer text-zinc-500">{t.evidence}</summary>
                <pre className="mt-1 overflow-x-auto rounded bg-zinc-50 p-2 text-xs dark:bg-zinc-900">
                  {JSON.stringify(diagnosis.evidence, null, 2)}
                </pre>
              </details>
            )}
          </div>
        ) : (
          <p className="text-sm text-zinc-500">{t.noDiagnosis}</p>
        )}
      </Section>

      {incident.traceback && (
        <details className="text-sm">
          <summary className="cursor-pointer text-zinc-500">{t.traceback}</summary>
          <pre className="mt-1 overflow-x-auto rounded bg-zinc-50 p-2 text-xs dark:bg-zinc-900">
            {incident.traceback}
          </pre>
        </details>
      )}

      <Section title={t.fixes}>
        {fixes.length === 0 ? (
          <p className="text-sm text-zinc-500">{t.noFixes}</p>
        ) : (
          fixes.map((fix) => (
            <article
              key={fix.id}
              className="space-y-2 rounded border border-zinc-200 p-3 dark:border-zinc-800"
            >
              <div className="flex flex-wrap items-center gap-2 text-sm">
                <span className="font-medium">
                  {t.attempt} {fix.attempt}
                </span>
                <span>{fix.summary}</span>
                <span className="rounded bg-zinc-100 px-2 py-0.5 text-xs dark:bg-zinc-800">
                  {fixStatusLabel(t, fix.status)}
                </span>
                {fix.risk && <RiskBadge level={(fix.risk as { level?: string }).level} />}
                {fix.pr_url && (
                  <a className="ml-auto underline" href={fix.pr_url} target="_blank" rel="noreferrer">
                    {t.pullRequest}
                  </a>
                )}
              </div>
              <DiffView diff={fix.diff} />
            </article>
          ))
        )}
      </Section>
    </div>
  );
}
