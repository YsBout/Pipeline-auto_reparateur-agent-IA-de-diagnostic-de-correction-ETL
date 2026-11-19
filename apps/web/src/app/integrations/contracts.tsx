"use client";

import { useState } from "react";

import { useApp, useResource } from "@/components/app-context";
import { button, Card, ensureOk, Field, input, primary, useAction } from "@/components/forms";
import { ActionError, ErrorBox } from "@/components/shell";
import { Badge, CardSkeleton } from "@/components/ui";
import { api, type Schemas, unwrap } from "@/lib/api/client";
import { formatDate } from "@/lib/i18n";

// Écarts d'un contrat, en une ligne lisible.
export function driftSummary(drift: Schemas["Drift"], t: { contractTableMissing: string; contractMissing: string; contractAdded: string; contractChanged: string }): string {
  if (drift.table_missing) return t.contractTableMissing;
  const parts = [];
  if (drift.missing?.length) parts.push(`${t.contractMissing} : ${drift.missing.join(", ")}`);
  if (drift.changed?.length)
    parts.push(`${t.contractChanged} : ${drift.changed.map((c) => `${c.name} (${c.expected} → ${c.actual})`).join(", ")}`);
  if (drift.added?.length) parts.push(`${t.contractAdded} : ${drift.added.join(", ")}`);
  return parts.join(" · ");
}

// Contrats de données (F-10) : schéma attendu des tables lues, dérive signalée avant la panne.
// Sans `pipelineId`, tous les contrats du tenant ; avec, ceux d'un pipeline (sa fiche).
export function Contracts({ tenantId, pipelineId: only }: { tenantId: string; pipelineId?: string }) {
  const { t, locale } = useApp();
  const path = { tenant_id: tenantId };
  const { data, error, reload } = useResource(
    () =>
      Promise.all([
        api.GET("/v1/tenants/{tenant_id}/contracts", { params: { path } }).then(unwrap),
        api.GET("/v1/tenants/{tenant_id}/pipelines", { params: { path } }).then(unwrap),
      ]),
    [tenantId],
  );
  const [pipelineId, setPipelineId] = useState("");
  const [relations, setRelations] = useState("");
  const action = useAction();
  if (error) return <ErrorBox message={error} onRetry={reload} />;
  if (!data) return <CardSkeleton />;
  const [allContracts, pipelines] = data;
  const contracts = only ? allContracts.filter((c) => c.pipeline_id === only) : allContracts;
  const withSource = pipelines.filter((p) => p.source_connector_id && (!only || p.id === only));
  const names = new Map(pipelines.map((p) => [p.id, p.name]));

  return (
    <Card title={t.contractsTitle}>
      <p className="text-sm text-muted">{t.contractsHelp}</p>
      {contracts.length > 0 && (
        <ul className="divide-y divide-line rounded-lg border border-line text-sm">
          {contracts.map((contract) => (
            <li key={contract.id} className="flex flex-wrap items-center gap-3 px-3 py-2">
              <span className="min-w-0 flex-1">
                <strong>{contract.relation}</strong>
                <span className="text-muted">
                  {only ? "" : ` · ${names.get(contract.pipeline_id)}`} · {contract.columns.length} {t.contractColumns}
                </span>
                {contract.drift && (
                  <span className="block text-xs text-amber-800 dark:text-amber-200">{driftSummary(contract.drift, t)}</span>
                )}
              </span>
              {contract.drift ? (
                <Badge tone="warning" dot>
                  {t.contractDrift}
                </Badge>
              ) : (
                <Badge tone="good" dot>
                  {t.contractConform}
                </Badge>
              )}
              {contract.last_checked_at && (
                <span className="text-xs text-muted">{formatDate(locale, contract.last_checked_at)}</span>
              )}
              <button
                type="button"
                className={button}
                disabled={action.busy}
                onClick={() =>
                  action.run(async () => {
                    ensureOk(
                      await api.DELETE("/v1/tenants/{tenant_id}/contracts/{contract_id}", {
                        params: { path: { ...path, contract_id: contract.id } },
                      }),
                    );
                    reload();
                  })
                }
              >
                {t.remove}
              </button>
            </li>
          ))}
        </ul>
      )}
      {withSource.length === 0 ? (
        <p className="text-sm text-muted">{t.contractsNoSource}</p>
      ) : (
        <form
          className="grid gap-3 md:grid-cols-3"
          onSubmit={(event) => {
            event.preventDefault();
            action.run(async () => {
              unwrap(
                await api.PUT("/v1/tenants/{tenant_id}/pipelines/{pipeline_id}/contracts", {
                  params: { path: { ...path, pipeline_id: pipelineId || withSource[0].id } },
                  body: { relations: relations.split(/[\s,]+/).filter(Boolean) },
                }),
              );
              setRelations("");
              reload();
            });
          }}
        >
          {!only && (
          <Field label={t.pipeline}>
            <select className={`${input} w-full`} value={pipelineId || withSource[0].id} onChange={(e) => setPipelineId(e.target.value)}>
              {withSource.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </Field>
          )}
          <Field label={t.contractRelations}>
            <input
              className={`${input} w-full`}
              required
              placeholder="stg_orders, raw.customers"
              value={relations}
              onChange={(e) => setRelations(e.target.value)}
            />
          </Field>
          <div className="flex flex-wrap items-end gap-2">
            <button type="submit" className={primary} disabled={action.busy}>
              {t.contractCapture}
            </button>
            {contracts.length > 0 && (
              <button
                type="button"
                className={button}
                disabled={action.busy}
                onClick={() =>
                  action.run(async () => {
                    unwrap(await api.POST("/v1/tenants/{tenant_id}/contracts/check", { params: { path } }));
                    reload();
                  })
                }
              >
                {t.contractCheck}
              </button>
            )}
          </div>
        </form>
      )}
      {action.error !== null && <ActionError error={action.error} />}
    </Card>
  );
}
