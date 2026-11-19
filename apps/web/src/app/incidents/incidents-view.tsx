"use client";

import Link from "next/link";
import { useState } from "react";

import { useApp, useResource } from "@/components/app-context";
import { dangerOutline, useAction } from "@/components/forms";
import { CheckIcon } from "@/components/icons";
import { RepairRail } from "@/components/rail";
import { ActionError, AppShell, ErrorBox } from "@/components/shell";
import { EmptyState, PageHeader, Skeleton, StatusBadge } from "@/components/ui";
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
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [refused, setRefused] = useState<{ id: string; reason: string }[]>([]);
  const action = useAction();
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
  // Sélection limitée aux incidents encore listés (une suppression ou un rechargement les retire).
  const chosen = incidents.filter((i) => selected.has(i.id)).map((i) => i.id);
  const all = incidents.length > 0 && chosen.length === incidents.length;
  const toggle = (id: string) => {
    const next = new Set(selected);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setSelected(next);
  };
  const remove = () => {
    if (!window.confirm(t.deleteIncidentsConfirm.replace("{n}", String(chosen.length)))) return;
    action.run(async () => {
      const result = unwrap(
        await api.POST("/v1/tenants/{tenant_id}/incidents/delete", {
          params: { path },
          body: { incident_ids: chosen },
        }),
      );
      setRefused(Object.entries(result.refused).map(([id, reason]) => ({ id, reason })));
      setSelected(new Set());
      reload();
    });
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title={t.incidents}
        actions={
          chosen.length > 0 ? (
            <button type="button" className={dangerOutline} disabled={action.busy} onClick={remove}>
              {t.deleteSelection.replace("{n}", String(chosen.length))}
            </button>
          ) : undefined
        }
      />
      {action.error !== null && <ActionError error={action.error} />}
      {refused.length > 0 && (
        <div role="status" className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:border-amber-900 dark:bg-amber-950/40 dark:text-amber-100">
          <p className="font-medium">{t.deleteRefused.replace("{n}", String(refused.length))}</p>
          <ul className="mt-1 list-disc pl-5">
            {refused.map((r) => (
              <li key={r.id}>
                <Link className="text-brand hover:underline" href={`/incidents/${r.id}`}>
                  {r.id.slice(0, 8)}
                </Link>{" "}
                : {r.reason}
              </li>
            ))}
          </ul>
        </div>
      )}
      {incidents.length === 0 ? (
        <EmptyState icon={CheckIcon} title={t.noIncidents}>
          {t.noIncidentsHelp}
        </EmptyState>
      ) : (
        <div className="overflow-x-auto rounded-xl border bg-surface shadow-sm">
          <table className="w-full text-left text-sm">
            <thead className="border-b bg-surface-muted/60 text-xs font-medium text-muted">
              <tr>
                <th className="w-10 px-4 py-3">
                  <input
                    type="checkbox"
                    aria-label={t.selectAll}
                    checked={all}
                    onChange={() => setSelected(all ? new Set() : new Set(incidents.map((i) => i.id)))}
                  />
                </th>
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
                  <td className="px-4 py-3">
                    <input
                      type="checkbox"
                      aria-label={t.selectIncident}
                      checked={selected.has(incident.id)}
                      onChange={() => toggle(incident.id)}
                    />
                  </td>
                  <td className="whitespace-nowrap px-4 py-3">
                    <Link className="font-medium text-brand hover:underline" href={`/incidents/${incident.id}`}>
                      {formatDate(locale, incident.created_at)}
                    </Link>
                  </td>
                  <td className="px-4 py-3 font-medium">{names.get(incident.pipeline_id) ?? "—"}</td>
                  <td className="px-4 py-3">
                    <span className="flex items-center gap-2">
                      <StatusBadge status={incident.status} />
                      <RepairRail incident={incident} />
                    </span>
                  </td>
                  <td className="px-4 py-3 font-mono text-xs text-muted">{incident.category ?? "—"}</td>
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
