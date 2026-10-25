"use client";

import Link from "next/link";

import { useApp, useResource } from "@/components/app-context";
import { CheckIcon } from "@/components/icons";
import { AppShell, ErrorBox } from "@/components/shell";
import { Badge, EmptyState, PageHeader, Skeleton, StatusBadge } from "@/components/ui";
import { api, unwrap } from "@/lib/api/client";
import { formatDate } from "@/lib/i18n";

export function IncidentsView() {
  return <AppShell>{(tenantId) => <Incidents tenantId={tenantId} />}</AppShell>;
}

function Incidents({ tenantId }: { tenantId: string }) {
  const { t, locale } = useApp();
  const path = { tenant_id: tenantId };
  const { data, error, reload } = useResource(
    () =>
      Promise.all([
        api.GET("/v1/tenants/{tenant_id}/incidents", { params: { path } }).then(unwrap),
        api.GET("/v1/tenants/{tenant_id}/pipelines", { params: { path } }).then(unwrap),
      ]),
    [tenantId],
  );
  if (error) return <ErrorBox message={error} onRetry={reload} />;
  if (!data)
    return (
      <div className="space-y-3" role="status" aria-label={t.loading}>
        <Skeleton className="h-8 w-40" />
        <Skeleton className="h-80 rounded-xl" />
      </div>
    );
  const [incidents, pipelines] = data;
  const names = new Map(pipelines.map((p) => [p.id, p.name]));

  return (
    <div className="space-y-6">
      <PageHeader title={t.incidents} />
      {incidents.length === 0 ? (
        <EmptyState icon={CheckIcon} title={t.noIncidents}>
          {t.noIncidentsHelp}
        </EmptyState>
      ) : (
        <div className="overflow-x-auto rounded-xl border bg-surface shadow-sm">
          <table className="w-full text-left text-sm">
            <thead className="border-b bg-surface-muted/60 text-xs font-medium text-muted">
              <tr>
                <th className="px-4 py-3">{t.openedAt}</th>
                <th className="px-4 py-3">{t.pipeline}</th>
                <th className="px-4 py-3">{t.status}</th>
                <th className="px-4 py-3">{t.category}</th>
                <th className="px-4 py-3">{t.error}</th>
                <th className="px-4 py-3 text-right">{t.occurrences}</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {incidents.map((incident) => (
                <tr key={incident.id} className="transition-colors hover:bg-surface-muted/60">
                  <td className="whitespace-nowrap px-4 py-3">
                    <Link className="font-medium text-brand hover:underline" href={`/incidents/${incident.id}`}>
                      {formatDate(locale, incident.created_at)}
                    </Link>
                  </td>
                  <td className="px-4 py-3 font-medium">{names.get(incident.pipeline_id) ?? "—"}</td>
                  <td className="px-4 py-3">
                    <StatusBadge status={incident.status} />
                  </td>
                  <td className="px-4 py-3">{incident.category ? <Badge>{incident.category}</Badge> : "—"}</td>
                  <td className="max-w-md truncate px-4 py-3 font-mono text-xs text-muted">
                    {incident.error_message}
                  </td>
                  <td className="px-4 py-3 text-right tabular-nums">{incident.occurrences}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
