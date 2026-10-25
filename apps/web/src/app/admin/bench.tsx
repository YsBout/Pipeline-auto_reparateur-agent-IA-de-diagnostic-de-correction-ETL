"use client";

import { useState } from "react";

import { useApp, useLiveResource } from "@/components/app-context";
import { Card, Field, input, primary, td, th, thead, tr, useAction } from "@/components/forms";
import { ActionError, ErrorBox } from "@/components/shell";
import { Badge, CardSkeleton, type Tone } from "@/components/ui";
import { api, unwrap } from "@/lib/api/client";
import { formatDate, formatPercent } from "@/lib/i18n";

const STATUS_TONES: Record<string, Tone> = { queued: "neutral", running: "brand", done: "good", failed: "critical" };
const OUTCOME_TONES: Record<string, Tone> = {
  repaired: "good",
  false_correction: "critical",
  rejected_by_sandbox: "warning",
  escalated: "neutral",
};

// Banc d'injection de pannes du client (F-36), lancé sur un pipeline de test.
export function Bench({ tenantId }: { tenantId: string }) {
  const { t, locale } = useApp();
  const path = { tenant_id: tenantId };
  const { data, error, reload } = useLiveResource(
    () =>
      Promise.all([
        api.GET("/v1/tenants/{tenant_id}/bench-runs", { params: { path } }).then(unwrap),
        api.GET("/v1/tenants/{tenant_id}/pipelines", { params: { path } }).then(unwrap),
      ]),
    [tenantId],
    // Rafraîchi toutes les 3 s tant qu'un banc tourne.
    (current) => (current?.[0].some((r) => r.status === "queued" || r.status === "running") ? 3_000 : 60_000),
  );
  const [pipelineId, setPipelineId] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const action = useAction();
  if (error && !data) return <ErrorBox message={error} onRetry={reload} />;
  if (!data) return <CardSkeleton />;
  const [runs, pipelines] = data;
  const candidates = pipelines.filter((p) => p.repository && p.source_connector_id);
  const names = new Map(pipelines.map((p) => [p.id, p.name]));
  const outcome = (key: string) =>
    ({
      repaired: t.benchRepaired,
      false_correction: t.benchFalseCorrection,
      rejected_by_sandbox: t.benchRejected,
      escalated: t.benchEscalated,
    })[key] ?? key;

  return (
    <Card title={t.benchTitle}>
      <p className="text-sm text-muted">{t.benchHelp}</p>
      {candidates.length === 0 ? (
        <p className="text-sm text-muted">{t.benchNoPipeline}</p>
      ) : (
        <form
          className="flex flex-wrap items-end gap-3"
          onSubmit={(event) => {
            event.preventDefault();
            action.run(async () => {
              unwrap(
                await api.POST("/v1/tenants/{tenant_id}/pipelines/{pipeline_id}/bench", {
                  params: { path: { ...path, pipeline_id: pipelineId || candidates[0].id } },
                }),
              );
              reload();
            });
          }}
        >
          <Field label={t.pipeline}>
            <select className={input} value={pipelineId || candidates[0].id} onChange={(e) => setPipelineId(e.target.value)}>
              {candidates.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </Field>
          <button type="submit" className={primary} disabled={action.busy}>
            {t.benchLaunch}
          </button>
        </form>
      )}
      {action.error !== null && <ActionError error={action.error} />}
      {runs.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className={thead}>
              <tr>
                <th className={th}>{t.pipeline}</th>
                <th className={th}>{t.status}</th>
                <th className={th}>{t.benchScenarios}</th>
                <th className={th}>{t.benchRepairRate}</th>
                <th className={th}>{t.benchFalseCorrections}</th>
                <th className={th}>{t.openedAt}</th>
              </tr>
            </thead>
            <tbody>
              {runs.map((run) => (
                <tr
                  key={run.id}
                  className={`${tr} cursor-pointer`}
                  onClick={() => setOpen(open === run.id ? null : run.id)}
                >
                  <td className={td}>{names.get(run.pipeline_id) ?? run.pipeline_id}</td>
                  <td className={td}>
                    <Badge tone={STATUS_TONES[run.status]} dot>
                      {run.status}
                    </Badge>
                    {run.error && <span className="block text-xs text-muted">{run.error}</span>}
                  </td>
                  <td className={td}>{run.summary?.count ?? "—"}</td>
                  <td className={td}>{run.summary ? formatPercent(locale, run.summary.repair_rate) : "—"}</td>
                  <td className={td}>
                    {run.summary ? formatPercent(locale, run.summary.false_correction_rate) : "—"}
                  </td>
                  <td className={td}>{formatDate(locale, run.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {open &&
        runs
          .filter((r) => r.id === open && r.summary)
          .map((run) => (
            <ul key={run.id} className="divide-y divide-line rounded-lg border border-line text-sm">
              {run.summary!.results.map((result) => (
                <li key={result.id} className="flex flex-wrap items-center gap-2 px-3 py-2">
                  <Badge tone={OUTCOME_TONES[result.outcome]} dot>
                    {outcome(result.outcome)}
                  </Badge>
                  <span className="font-mono text-xs">{result.id.split(":").slice(0, 1).join("")}</span>
                  <span className="min-w-0 flex-1 break-words text-xs text-muted">
                    {result.id.split(":").slice(2).join(":")} · {result.diagnosis}
                    {result.rule_id ? ` · ${result.rule_id}` : ""} · {result.detail}
                  </span>
                </li>
              ))}
            </ul>
          ))}
    </Card>
  );
}
