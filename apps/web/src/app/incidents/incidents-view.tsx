"use client";

import Link from "next/link";

import { useApp, useResource } from "@/components/app-context";
import { AppShell, ErrorBox } from "@/components/shell";
import { api, unwrap } from "@/lib/api/client";
import { formatDate, statusLabel } from "@/lib/i18n";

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
  if (!data) return <p className="text-zinc-500">{t.loading}</p>;
  const [incidents, pipelines] = data;
  const names = new Map(pipelines.map((p) => [p.id, p.name]));

  return (
    <div className="space-y-4">
      <h1 className="text-2xl font-semibold">{t.incidents}</h1>
      {incidents.length === 0 ? (
        <p className="text-zinc-500">{t.noIncidents}</p>
      ) : (
        <table className="w-full text-left text-sm">
          <thead className="text-xs text-zinc-500">
            <tr>
              <th className="py-2 pr-3">{t.openedAt}</th>
              <th className="py-2 pr-3">{t.pipeline}</th>
              <th className="py-2 pr-3">{t.status}</th>
              <th className="py-2 pr-3">{t.category}</th>
              <th className="py-2 pr-3">{t.error}</th>
              <th className="py-2 text-right">{t.occurrences}</th>
            </tr>
          </thead>
          <tbody>
            {incidents.map((incident) => (
              <tr key={incident.id} className="border-t border-zinc-100 dark:border-zinc-800">
                <td className="py-2 pr-3 whitespace-nowrap">
                  <Link className="underline" href={`/incidents/${incident.id}`}>
                    {formatDate(locale, incident.created_at)}
                  </Link>
                </td>
                <td className="py-2 pr-3">{names.get(incident.pipeline_id) ?? "—"}</td>
                <td className="py-2 pr-3">{statusLabel(t, incident.status)}</td>
                <td className="py-2 pr-3">{incident.category ?? "—"}</td>
                <td className="max-w-md truncate py-2 pr-3 font-mono text-xs">
                  {incident.error_message}
                </td>
                <td className="py-2 text-right tabular-nums">{incident.occurrences}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
