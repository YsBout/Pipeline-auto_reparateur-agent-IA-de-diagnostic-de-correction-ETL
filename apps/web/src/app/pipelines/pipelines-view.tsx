"use client";

import Link from "next/link";

import { useApp } from "@/components/app-context";
import { DataTable, td, th, thead, tr } from "@/components/forms";
import { PipelineIcon } from "@/components/icons";
import { RepairRail } from "@/components/rail";
import { AppShell, ErrorBox } from "@/components/shell";
import { CardSkeleton, EmptyState, PageHeader, StatusBadge } from "@/components/ui";
import { WiringDots } from "@/components/wiring";
import { NewPipeline } from "@/app/integrations/connectors";
import { timeAgo } from "@/lib/charts";

import { usePipelines } from "./data";

export function PipelinesView() {
  return <AppShell>{(tenantId) => <Pipelines tenantId={tenantId} />}</AppShell>;
}

function Pipelines({ tenantId }: { tenantId: string }) {
  const { t, locale } = useApp();
  const { data, error, reload, canConnect } = usePipelines(tenantId);
  const intl = locale === "fr" ? "fr-FR" : "en-GB";
  return (
    <div className="space-y-6">
      <PageHeader title={t.pipelines} description={t.pipelinesIntro} />
      {error && !data && <ErrorBox message={error} onRetry={reload} />}
      {!data && !error && <CardSkeleton />}
      {data && data.rows.length === 0 && (
        <EmptyState icon={PipelineIcon} title={t.noPipelines}>
          {t.newPipelineHelp}
        </EmptyState>
      )}
      {data && data.rows.length > 0 && (
        <div className="bg-surface sm:rounded-lg">
          <DataTable>
            <thead className={thead}>
              <tr>
                <th className={th}>{t.pipeline}</th>
                <th className={th}>{t.nodeOrchestrator}</th>
                <th className={th}>{t.wiringTitle}</th>
                <th className={th}>{t.nodeAgent}</th>
                <th className={th}>{t.lastIncident}</th>
              </tr>
            </thead>
            <tbody>
              {data.rows.map(({ pipeline, nodes, incidents }) => {
                const last = incidents[0];
                const agent = nodes[3];
                return (
                  <tr key={pipeline.id} className={tr}>
                    <td className={td}>
                      <Link className="font-medium text-brand hover:underline" href={`/pipelines/${pipeline.id}`}>
                        {pipeline.name}
                      </Link>
                    </td>
                    <td className={`${td} font-mono text-xs text-muted`}>
                      {pipeline.orchestrator} · {pipeline.external_id}
                    </td>
                    <td className={td}>
                      <WiringDots nodes={nodes} />
                    </td>
                    <td className={`${td} text-muted`}>
                      {agent.state === "paused" ? t.linkPaused : pipeline.autonomy_level === 0 ? t.autonomy0 : t.autonomy1}
                    </td>
                    <td className={td}>
                      {last ? (
                        <Link href={`/incidents/${last.id}`} className="inline-flex items-center gap-2 hover:underline">
                          <StatusBadge status={last.status} />
                          <RepairRail incident={last} />
                          <span className="text-xs text-muted">{timeAgo(last.created_at, intl)}</span>
                        </Link>
                      ) : (
                        <span className="text-muted">—</span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </DataTable>
        </div>
      )}
      {canConnect && <NewPipeline tenantId={tenantId} onCreated={reload} />}
    </div>
  );
}
