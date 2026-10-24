"use client";

import { useApp, useResource } from "@/components/app-context";
import { AppShell, ErrorBox } from "@/components/shell";
import { api, unwrap } from "@/lib/api/client";
import { formatPercent, statusLabel } from "@/lib/i18n";

export function DashboardView() {
  return <AppShell>{(tenantId) => <Dashboard tenantId={tenantId} />}</AppShell>;
}

function Dashboard({ tenantId }: { tenantId: string }) {
  const { t, locale } = useApp();
  const { data, error, reload } = useResource(
    () =>
      api
        .GET("/v1/tenants/{tenant_id}/dashboard", { params: { path: { tenant_id: tenantId } } })
        .then(unwrap),
    [tenantId],
  );
  if (error) return <ErrorBox message={error} onRetry={reload} />;
  if (!data) return <p className="text-zinc-500">{t.loading}</p>;

  const minutes = (value: number | null | undefined) =>
    value === null || value === undefined ? t.notAvailable : `${Math.round(value)} ${t.minutes}`;
  const tiles = [
    [t.openIncidents, String(data.open_incidents)],
    [t.repairRate, formatPercent(locale, data.repair_rate)],
    [t.meanTimeToValidation, minutes(data.mean_time_to_validation_minutes)],
    [t.meanTimeToResolution, minutes(data.mean_time_to_resolution_minutes)],
    [t.falseCorrections, formatPercent(locale, data.false_correction_rate)],
    [t.appliedFixes, String(data.applied_fixes)],
    [t.escalations, String(data.escalations)],
    [t.llmCost, `${Number(data.llm_cost ?? 0).toFixed(2)} $`],
  ];

  return (
    <div className="space-y-6">
      <div className="flex items-baseline justify-between">
        <h1 className="text-2xl font-semibold">{t.dashboard}</h1>
        <span className="text-sm text-zinc-500">{t.last30Days}</span>
      </div>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        {tiles.map(([label, value]) => (
          <div key={label} className="rounded border border-zinc-200 p-4 dark:border-zinc-800">
            <div className="text-xs text-zinc-500">{label}</div>
            <div className="mt-1 text-2xl font-semibold tabular-nums">{value}</div>
          </div>
        ))}
      </div>
      <div className="flex flex-wrap gap-2 text-sm">
        {Object.entries(data.incidents_by_status).map(([status, count]) => (
          <span key={status} className="rounded bg-zinc-100 px-2 py-1 dark:bg-zinc-800">
            {statusLabel(t, status)} : {count}
          </span>
        ))}
      </div>
    </div>
  );
}
